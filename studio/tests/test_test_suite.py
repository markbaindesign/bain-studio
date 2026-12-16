"""The sealed test runner: what a test can reach, and what counts as a pass."""

import shutil
import subprocess
from pathlib import Path

import pytest

import test_suite

pytestmark = pytest.mark.skipif(
    not shutil.which("bwrap") or subprocess.run(
        ["bwrap", "--ro-bind", "/", "/", "--unshare-net", "true"], capture_output=True).returncode != 0,
    reason="no bubblewrap here, or already inside the sealed run")


def tree(tmp_path, body):
    (tmp_path / "test_x.py").write_text(body)
    return tmp_path


def test_a_test_reaches_no_network_and_no_home(tmp_path):
    canary = Path.home() / ".bain-test-suite-canary"
    canary.write_text("secret")
    try:
        r = test_suite.run(tree(tmp_path, f'''
import os, socket, pytest
def test_network():
    with pytest.raises(OSError):
        socket.create_connection(("1.1.1.1", 443), timeout=3)
def test_home():
    assert not os.path.exists({str(canary)!r})
    assert os.listdir(os.path.expanduser("~")) in ([], [".local"])
def test_repository_is_read_only_outside_the_copy():
    with pytest.raises(OSError):
        open("/usr/x", "w")
'''), "python3 -m pytest -q")
    finally:
        canary.unlink()
    assert r.ok and r.passed == 3, r.tail


def test_the_callers_environment_does_not_leak(tmp_path, monkeypatch):
    monkeypatch.setenv("SEALED_CANARY", "secret")
    r = test_suite.run(tree(tmp_path, "import os\ndef test_e(): assert 'SEALED_CANARY' not in os.environ\n"),
                       "python3 -m pytest -q")
    assert r.ok, r.tail


@pytest.mark.parametrize("body", ["def test_f(): assert False\n", "x = 1\n", "import nothing_here\n"])
def test_a_failure_no_tests_or_a_broken_import_is_not_a_pass(tmp_path, body):
    assert not test_suite.run(tree(tmp_path, body), "python3 -m pytest -q").ok


def test_a_suite_that_hangs_is_stopped(tmp_path):
    r = test_suite.run(tree(tmp_path, "import time\ndef test_h(): time.sleep(60)\n"),
                       "python3 -m pytest -q", timeout=3)
    assert not r.ok


def test_a_commit_is_checked_as_staged_not_as_it_lies_on_disk(tmp_path):
    git = lambda *a: subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True)
    git("init", "-q")
    (tmp_path / "CLAUDE.md").write_text("BOT_TEST_COMMAND: python3 -m pytest -q\n")
    (tmp_path / "test_x.py").write_text("def test_x(): assert False\n")
    git("add", ".")
    (tmp_path / "test_x.py").write_text("def test_x(): assert True\n")   # fixed, not staged
    assert not test_suite.check_staged(tmp_path).ok
    git("add", ".")
    assert test_suite.check_staged(tmp_path).ok


def test_a_repo_with_no_suite_named_is_not_checked(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    assert test_suite.check_staged(tmp_path) is None
