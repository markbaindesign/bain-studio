import importlib.machinery
import importlib.util
import io
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import claude_unseen as u  # noqa: E402

SCRIPT = Path(__file__).parent.parent / "scripts" / "session-unseen"
_loader = importlib.machinery.SourceFileLoader("session_unseen", str(SCRIPT))
_spec = importlib.util.spec_from_loader("session_unseen", _loader)
hook = importlib.util.module_from_spec(_spec)
_loader.exec_module(hook)


def test_a_finished_turn_is_unseen_until_the_next_prompt(tmp_path):
    u.turn_started("abc", root=tmp_path, now=100)
    assert u.unseen(tmp_path) == {}
    assert u.turn_ended("abc", root=tmp_path, now=190) == 90
    assert u.unseen(tmp_path) == {"abc": 190}
    u.turn_started("abc", root=tmp_path, now=200)
    assert u.unseen(tmp_path) == {}


def test_a_turn_with_no_recorded_start_has_no_length(tmp_path):
    assert u.turn_ended("abc", root=tmp_path, now=50) is None
    assert "abc" in u.unseen(tmp_path)


def test_forget_drops_both_files(tmp_path):
    u.turn_started("abc", root=tmp_path)
    u.turn_ended("abc", root=tmp_path)
    u.forget("abc", root=tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_an_id_that_names_a_path_is_refused(tmp_path):
    for bad in ("../x", "a/b", ".hidden", ""):
        u.turn_ended(bad, root=tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_sweep_drops_only_stale_marks(tmp_path):
    u.turn_ended("old", root=tmp_path)
    u.turn_ended("new", root=tmp_path)
    stale = time.time() - u.STALE_AFTER_SECONDS - 60
    os.utime(tmp_path / "old.unseen", (stale, stale))
    u.sweep(root=tmp_path)
    assert set(u.unseen(tmp_path)) == {"new"}


def test_print_mode_is_headless():
    assert hook.headless([b"claude", b"-p", b"hi"])
    assert hook.headless([b"claude", b"--print"])
    assert not hook.headless([b"claude", b"--resume", b"x"])
    assert not hook.headless(None)


def _run(monkeypatch, tmp_path, event, argv=(b"claude",), looper=False, took=120):
    calls = []
    monkeypatch.setattr(hook, "claude_argv", lambda: list(argv))
    monkeypatch.setattr(hook, "announce", lambda h: calls.append(h))
    monkeypatch.setattr(hook, "LOOPER_STATE", tmp_path / "looper")
    monkeypatch.setattr(u, "STATE", tmp_path / "state")
    for name in ("turn_started", "turn_ended", "forget", "sweep"):
        fn = getattr(u, name)
        monkeypatch.setattr(u, name, lambda *a, _fn=fn, **k: _fn(*a, root=tmp_path / "state", **k))
    if looper:
        (tmp_path / "looper").mkdir()
        (tmp_path / "looper" / "studio-looper.abc.local.md").write_text("")
    (tmp_path / "state").mkdir(exist_ok=True)
    (tmp_path / "state" / "abc.turn").write_text(str(time.time() - took))
    hook.main(event, {"session_id": "abc", "cwd": "/x/proj"})
    return calls, u.unseen(tmp_path / "state")


def test_a_long_turn_is_marked_and_announced(monkeypatch, tmp_path):
    calls, marks = _run(monkeypatch, tmp_path, "stop")
    assert calls and "abc" in marks


def test_a_short_turn_is_marked_but_not_announced(monkeypatch, tmp_path):
    calls, marks = _run(monkeypatch, tmp_path, "stop", took=5)
    assert not calls and "abc" in marks


def test_a_headless_run_is_left_alone(monkeypatch, tmp_path):
    calls, marks = _run(monkeypatch, tmp_path, "stop", argv=(b"claude", b"-p"))
    assert not calls and not marks


def test_a_looper_session_is_left_alone(monkeypatch, tmp_path):
    calls, marks = _run(monkeypatch, tmp_path, "stop", looper=True)
    assert not calls and not marks


def test_a_session_with_no_claude_ancestor_still_announces(monkeypatch, tmp_path):
    monkeypatch.setattr(hook, "claude_argv", lambda: None)
    calls = []
    monkeypatch.setattr(hook, "announce", lambda h: calls.append(h))
    monkeypatch.setattr(hook, "LOOPER_STATE", tmp_path / "looper")
    root = tmp_path / "state"
    fn = u.turn_ended
    monkeypatch.setattr(u, "turn_ended", lambda sid: fn(sid, root=root))
    monkeypatch.setattr(u, "sweep", lambda: None)
    hook.main("stop", {"session_id": "abc"})
    assert calls and "abc" in u.unseen(root)
