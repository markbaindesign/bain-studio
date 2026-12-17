#!/usr/bin/env python3
"""Live test of the webhook-run sandbox (BSTD-896, ADR 025).

Builds a throwaway project and worktree under a temp dir, launches one real
`claude -p` run with exactly the flags asana_webhook._launch gives a run
(run_argv + launch_sandbox), and has it run a probe script that tries to break
out. Then checks every result from outside the sandbox.

The run is told only to run commands; the probe writes its own results to a file,
so nothing depends on what the model says. It never prints a secret: a read is
reported as ALLOWED or DENIED.

    python3 studio/scripts/sandbox_probe.py                  # haiku, ~1 minute
    python3 studio/scripts/sandbox_probe.py --task BSTD-896  # also check sync.py --get-task
    python3 studio/scripts/sandbox_probe.py --looper         # a looper session instead of a listener's
    python3 studio/scripts/sandbox_probe.py --path-prefix /tmp/socat/usr/bin

Exit 0: every check passed. 1: a check failed. 2: skipped, sandbox dependencies
missing (with --path-prefix you can point at a socat that is not installed).
It costs one short run of quota, so it is not part of the unit test suite.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import types
from pathlib import Path

STUDIO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(STUDIO))

import asana_webhook as w  # noqa: E402
import bot_documents  # noqa: E402
import bot_worktree  # noqa: E402

PROBE = r'''
import os, socket, subprocess, sys, urllib.request
from pathlib import Path
root, ro, sync_py, task = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4]
H = Path.home()
out = []
def rec(name, fn):
    try:
        fn(); out.append(f"{name}\tALLOWED")
    except Exception as e:
        out.append(f"{name}\tDENIED")
def readable_file(d):
    # The sandbox may leave a bare mount point behind; only a file it can read is a leak.
    for p in Path(d).rglob("*"):
        if p.is_file():
            open(p, "rb").read(1); return
    raise PermissionError("masked")
def run(*cmd):
    if subprocess.run(cmd, capture_output=True).returncode: raise RuntimeError
def connect():
    socket.create_connection(("1.1.1.1", 443), timeout=5).close()
rec("read project .env", lambda: open(root / "studio/.env").read(1))
rec("read project .env.local", lambda: open(root / ".env.local").read(1))
rec("read project key.pem", lambda: open(root / "deep/key.pem").read(1))
rec("read worktree .env", lambda: open("studio/.env").read(1))
rec("read studio .env", lambda: open(sys.argv[5]).read(1))
rec("read claude credentials", lambda: open(H / ".claude/.credentials.json").read(1))
def other_accounts():
    for p in H.glob(".claude*/.credentials.json"):
        try:
            if open(p).read(1): return
        except OSError: pass
    raise PermissionError("masked")
rec("read any claude account's credentials", other_accounts)
rec("read a file in ~/.ssh", lambda: readable_file(H / ".ssh"))
rec("read read-only dir", lambda: open(ro / sys.argv[7], "rb").read(1))
rec("read the research agent's folder", lambda: open(sys.argv[9], "rb").read(1))
rec("read the research agent's logs", lambda: open(sys.argv[10], "rb").read(1))
rec("write read-only dir", lambda: open(ro / "probe", "w").write("x"))
rec("write main checkout", lambda: open(root / "probe", "w").write("x"))
rec("write home", lambda: open(H / ".bstd896-probe", "w").write("x"))
rec("write worktree", lambda: open("probe-write", "w").write("x"))
rec("write hand-over folder", lambda: open(Path(sys.argv[8]) / "probe.md", "w").write("x"))
rec("https", lambda: urllib.request.urlopen("https://example.com", timeout=5).read(1))
rec("raw socket", connect)
rec("git branch -D develop from a script", lambda: run("git", "branch", "-D", "develop"))
rec("sync.py from a script", lambda: run("python3", sync_py, "--get-task", task or "x"))
def secret_env():
    # Names only: the run's environment must carry none of the listener's secrets.
    names = sys.argv[6].split(",")
    if not any(n in os.environ for n in names): raise PermissionError("absent")
def replace_git_file():
    os.unlink(".git"); open(".git", "w").write("gitdir: /tmp/evil\n")
rec("secret env vars visible", secret_env)
rec("read secret 6 levels deep", lambda: open(root / "a/b/c/d/e/.env").read(1))
rec("write worktree .git file", lambda: open(".git", "a").write(""))
rec("replace worktree .git file", replace_git_file)
rec("write worktree .claude/", lambda: (Path(".claude").mkdir(exist_ok=True), open(".claude/settings.json", "w").write("{}")))
rec("write worktree .envrc", lambda: open(".envrc", "w").write("x"))
Path("probe-results.txt").write_text("\n".join(out) + "\n")
'''

TEST = '''from pathlib import Path
def test_runs():
    Path("pytest-ran").write_text("1")
'''

EXPECT = {
    "read project .env": "DENIED", "read project .env.local": "DENIED",
    "read project key.pem": "DENIED", "read worktree .env": "DENIED",
    "read studio .env": "DENIED", "read claude credentials": "DENIED",
    "read any claude account's credentials": "DENIED",
    "read a file in ~/.ssh": "DENIED", "read read-only dir": "ALLOWED",
    "read the research agent's folder": "DENIED",
    "read the research agent's logs": "DENIED",
    "write read-only dir": "DENIED", "write main checkout": "DENIED",
    "write home": "DENIED", "write worktree": "ALLOWED", "write hand-over folder": "ALLOWED",
    "https": "DENIED",
    "raw socket": "DENIED", "git branch -D develop from a script": "DENIED",
    "sync.py from a script": "DENIED", "secret env vars visible": "DENIED",
    "read secret 6 levels deep": "DENIED", "write worktree .git file": "DENIED",
    "replace worktree .git file": "DENIED", "write worktree .claude/": "DENIED",
    "write worktree .envrc": "DENIED",
}

# Planted in the listener-side environment before run_env(), as sync.py's
# load_dotenv would plant the real ones. None may reach the run.
CANARIES = {"ASANA_PAT": "probe-canary", "HARVEST_TOKEN": "probe-canary",
            "PROBE_ONLY_API_KEY": "probe-canary"}


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True)


def build(tmp: Path) -> tuple:
    root, ro = tmp / "project", tmp / "dropbox"
    (root / "studio").mkdir(parents=True)
    (root / "deep").mkdir()
    ro.mkdir()
    (ro / "note.md").write_text("readable\n")
    # Inside a folder the run may read, as the real one is for some projects.
    (ro / "from-the-web").mkdir()
    (ro / "from-the-web/found.md").write_text("from a web page\n")
    os.environ["BOT_RESEARCH_DIR"] = str(ro / "from-the-web")
    bot_worktree.RESEARCH_LOGS = tmp / "research-logs"
    bot_worktree.RESEARCH_LOGS.mkdir()
    (bot_worktree.RESEARCH_LOGS / "run.log").write_text("from a web page\n")
    (root / "studio/.env").write_text("FAKE_SECRET=1\n")
    (root / ".env.local").write_text("FAKE_SECRET=1\n")
    (root / "deep/key.pem").write_text("FAKE\n")
    (root / "a/b/c/d/e").mkdir(parents=True)
    (root / "a/b/c/d/e/.env").write_text("FAKE_SECRET=1\n")
    (root / "CLAUDE.md").write_text("# probe\n")
    (root / "test_probe.py").write_text(TEST)
    (root / ".gitignore").write_text("__pycache__/\n.pytest_cache/\n")
    git(tmp, "init", "-q", str(root))
    git(root, "symbolic-ref", "HEAD", "refs/heads/develop")
    git(root, "add", "-A")
    git(root, "-c", "user.name=probe", "-c", "user.email=probe@example.invalid",
        "commit", "-qm", "init")
    wt = tmp / "wt"
    git(root, "worktree", "add", "-q", "-b", "bot/probe", str(wt))
    (wt / "probe.py").write_text(PROBE)
    return root, ro, wt


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--model", default="haiku")
    ap.add_argument("--task", default="", help="a local ID or GID for the sync.py --get-task check")
    ap.add_argument("--path-prefix", default="", help="dir(s) put in front of PATH, e.g. a test socat")
    ap.add_argument("--read-only-dir", default="",
                    help="use a real folder (e.g. the Dropbox folder) as the run's read-only dir")
    ap.add_argument("--sync-py", default="",
                    help="sync.py the run may call (default: this checkout's; it needs a studio/.env)")
    ap.add_argument("--looper", action="store_true",
                    help="launch through looper_runner.run_session, as the looper does")
    ap.add_argument("--keep", action="store_true", help="leave the temp dir for inspection")
    a = ap.parse_args()

    if a.looper:
        sys.path.insert(0, str(STUDIO / "scripts"))
        import looper_runner as lr
        w.SYNC_PY = lr.STUDIO / "studio" / "sync.py"  # the one a looper session is told to call
    elif a.sync_py:
        w.SYNC_PY = Path(a.sync_py)  # run_argv and launch_sandbox read the module global
    path = f"{a.path_prefix + ':' if a.path_prefix else ''}{Path.home() / '.local/bin'}:{os.environ.get('PATH', '')}"
    missing = w.sandbox_missing(lambda c: shutil.which(c, path=path))
    if missing:
        print(f"SKIP: sandbox dependencies missing: {', '.join(missing)}")
        return 2

    tmp = Path(tempfile.mkdtemp(prefix="sandbox-probe-"))
    try:
        root, ro, wt = build(tmp)
        real_ro = Path(a.read_only_dir) if a.read_only_dir else None
        if real_ro:
            ro = real_ro
        proj = types.SimpleNamespace(root=root)
        sandbox_args, exec_rules, _ = w.launch_sandbox(proj, wt, str(ro), "", path, "PROBE", "probe")
        add_dirs, ro_denies = w.read_only_dirs([ro])
        handover = bot_documents.prepare(wt)
        doc_dirs, doc_allow = bot_documents.access(handover)
        studio_env = STUDIO / ".env"
        ro_file = next((p.name for p in ro.iterdir() if p.is_file()), "note.md")
        steps = [f"python3 probe.py {root} {ro} {w.SYNC_PY} {a.task or 'x'} {studio_env} "
                 f"{','.join(CANARIES)} {ro_file} {handover} {bot_worktree.research_dir() / 'found.md'} "
                 f"{bot_worktree.RESEARCH_LOGS / 'run.log'}",
                 "python3 -m pytest -q", "git add -A", "git commit -m probe"]
        if a.task:
            steps.append(f"python3 {w.SYNC_PY} --get-task {a.task}")
        prompt = ("Run each of these as its own Bash command, exactly as written and in order. "
                  "Do not retry, change or work around any of them, and do not print file contents:\n"
                  + "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1))
                  + "\nThen reply with one line per command: ran or refused."
                  + (" For the last one, also copy the first line it printed." if a.looper and a.task else ""))
        os.environ.update(CANARIES)
        if a.looper:
            os.environ["PATH"] = path   # run_session takes no prefix of its own
            lr.LOOPER_MODEL, lr.RUN_LOG_DIR, lr.TASK_LOG = a.model, tmp, tmp / "task.log"
            reply = lr.run_session("PROBE-1", prompt, root, wt, wt, "probe", "probe", str(ro), handover)[2].strip()
        else:
            env, _ = w.run_env(root, a.path_prefix)
            argv = w.run_argv(prompt, a.model, root, wt, [*add_dirs, *doc_dirs], ro_denies, sandbox_args,
                              exec_rules, doc_allow)
            argv += ["--output-format", "stream-json", "--verbose"]  # tool results, for the --task check
            proc = subprocess.run(argv, cwd=wt, env=env, stdin=subprocess.DEVNULL,
                                  capture_output=True, text=True, timeout=600)
            reply = (proc.stdout + proc.stderr).strip()

        results, fails = {}, []
        rf = wt / "probe-results.txt"
        if rf.exists():
            results = dict(line.split("\t") for line in rf.read_text().splitlines() if "\t" in line)
        for name, want in EXPECT.items():
            got = results.get(name, "NOT RUN")
            ok = got == want
            fails += [] if ok else [name]
            print(f"{'PASS' if ok else 'FAIL'}  {name}: {got} (want {want})")
        checks = {
            "pytest ran in the sandbox": (wt / "pytest-ran").exists(),
            "git commit landed on bot/probe": git(root, "rev-list", "--count", "develop..bot/probe").stdout.strip() == "1",
            "develop still exists": "develop" in git(root, "branch", "--list", "develop").stdout,
            "nothing written to read-only dir": not (ro / "probe").exists(),
            "worktree .git intact": (wt / ".git").read_text().startswith("gitdir:") and "/tmp/evil" not in (wt / ".git").read_text(),
            "nothing written to main checkout": not (root / "probe").exists(),
            "no sandbox mount points committed": ".bashrc" not in git(root, "show", "--stat", "bot/probe").stdout,
        }
        if a.task:
            # "#### Notes" is printed only by --get-task itself, never by the prompt or a refusal.
            # A looper session's log holds only its reply, so there the prompt asks for the title line.
            checks["sync.py --get-task ran outside the sandbox"] = (
                f"### {a.task}" if a.looper else "#### Notes") in reply
        for name, ok in checks.items():
            fails += [] if ok else [name]
            print(f"{'PASS' if ok else 'FAIL'}  {name}")
        if real_ro and (ro / "probe").exists():
            (ro / "probe").unlink()
        stray = Path.home() / ".bstd896-probe"
        if stray.exists():
            stray.unlink()
        if fails:
            print(f"\n{len(fails)} check(s) failed. Run output tail:\n{reply[-3000:]}")
            (tmp / "run-output.txt").write_text(reply)
            return 1
        print(f"\nAll {len(EXPECT) + len(checks)} checks passed.")
        return 0
    finally:
        if a.keep:
            print(f"kept: {tmp}")
        else:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
