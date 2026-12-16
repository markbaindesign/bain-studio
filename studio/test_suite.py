"""Run a repo's test suite in a sealed copy: no network, no credentials, no home folder.

Used by the pre-commit hook (studio/hooks/pre-commit) and by the reviewer that
merges the bot's work (studio/scripts/auto_review.py). One runner for both, so a
commit and a merge are held to the same suite, and code a bot wrote is never run
with Mark's files or keys in reach: a planted conftest.py would otherwise get
both (BSTD-963).

The suite to run is the `BOT_TEST_COMMAND:` line of the repo's CLAUDE.md, the
same line the webhook reads. Stdlib plus asana_webhook_logic only.
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

from asana_webhook_logic import bot_test_command  # noqa: E402

TIMEOUT_S = 15 * 60
# Everything a user, a mounted disk or a running service owns. /etc and /usr stay
# readable: Python and its system packages live there.
HIDDEN = ("/tmp", "/run", "/home", "/media", "/mnt", "/root", "/srv")
PASSED_RE = re.compile(r"\b(\d+) passed\b")


class Result(NamedTuple):
    ok: bool        # the suite ran, something passed and nothing failed
    passed: int
    tail: str       # end of the output, for whoever has to fix it
    ran: bool = True


def sealed_argv(tree: Path, command: str, home: Path, bwrap: str) -> list:
    """The bubblewrap command line that runs `command` in `tree` and nowhere else."""
    argv = [bwrap, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc"]
    for d in HIDDEN:
        if os.path.isdir(d):
            argv += ["--tmpfs", d]
    argv += ["--dir", str(home)]
    lib = home / ".local/lib"       # pip --user packages, pytest among them
    if lib.is_dir():
        argv += ["--ro-bind", str(lib), str(lib)]
    env = {"HOME": home, "PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8",
           "PYTHONDONTWRITEBYTECODE": "1"}
    argv += ["--bind", str(tree), str(tree), "--unshare-net", "--unshare-pid", "--unshare-ipc",
             "--die-with-parent", "--new-session", "--clearenv"]
    for k, v in env.items():
        argv += ["--setenv", k, str(v)]
    return argv + ["--chdir", str(tree), "bash", "-c", command]


def run(tree: Path, command: str, timeout: int = TIMEOUT_S) -> Result:
    """Run the suite. Refuses, rather than running unsealed, when bwrap is missing."""
    bwrap = shutil.which("bwrap")
    if not bwrap:
        return Result(False, 0, "bubblewrap (bwrap) is not installed, so the tests cannot be "
                                "run safely", ran=False)
    proc = subprocess.Popen(sealed_argv(Path(tree), command, Path.home(), bwrap),
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, errors="replace",
                            start_new_session=True)
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        out, _ = proc.communicate()
        return Result(False, 0, (out or "")[-3000:] + f"\n(stopped after {timeout // 60} minutes)")
    counts = PASSED_RE.findall(out)
    passed = int(counts[-1]) if counts else 0
    return Result(proc.returncode == 0 and passed > 0, passed, out[-3000:])


def command_for(claude_md_text: str) -> str:
    return bot_test_command(claude_md_text)


def _git(root: Path, *args, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, **kw)


def export_commit(root: Path, rev: str, dest: Path) -> None:
    """The files of one commit, with no link back to the repository."""
    dest.mkdir(parents=True, exist_ok=True)
    tar = subprocess.Popen(["git", "archive", rev], cwd=root, stdout=subprocess.PIPE)
    subprocess.run(["tar", "x", "-C", str(dest)], stdin=tar.stdout, check=True)
    tar.stdout.close()
    if tar.wait() != 0:
        raise RuntimeError(f"git archive {rev} failed in {root}")


def check_staged(root: Path) -> Result | None:
    """The suite on exactly what is staged. None when the repo names no suite."""
    tmp = Path(tempfile.mkdtemp(prefix="pre-commit-"))
    try:
        r = _git(root, "checkout-index", "-a", f"--prefix={tmp}/")
        if r.returncode != 0:
            return Result(False, 0, r.stderr, ran=False)
        md = tmp / "CLAUDE.md"
        command = command_for(md.read_text() if md.is_file() else "")
        return run(tmp, command) if command else None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
