import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import postman


def _msg(inbox, name, extra=""):
    p = inbox / f"{name}.md"
    p.write_text(f"---\nid: {name}\nfrom: claude\nto: studio\ntype: note\nsubject: Hello\npriority: normal\n{extra}---\n\nBody text\n")
    return p


def _setup(tmp_path, monkeypatch, result=True):
    inbox = tmp_path / "studio" / "inbox"
    inbox.mkdir(parents=True)
    monkeypatch.setattr(postman, "STUDIO_ROOT", tmp_path)
    monkeypatch.setattr(postman, "SCAN_ROOTS", [])
    monkeypatch.setattr(postman, "LOG_FILE", tmp_path / "postman.log")
    monkeypatch.setenv("POSTMAN_NO_PING", "1")
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "cli")
    # Identity now resolves through studio/registry.py, which reads a registry
    # outside this repo. Point it away so these tests exercise the fallback
    # against tmp_path rather than being answered from the real registry.
    monkeypatch.setenv("BAIN_REGISTRY", str(tmp_path / "no-registry.json"))
    monkeypatch.setenv("BAIN_PROJECTS_JSON", str(tmp_path / "no-projects.json"))
    calls = []
    import types
    fake = types.ModuleType("notifier")
    fake.notify = lambda *a, **k: calls.append(k.get("subject")) or result
    monkeypatch.setitem(sys.modules, "notifier", fake)
    return inbox, calls


def test_send_accepts_note_and_stamps_high_priority_after_posting(tmp_path, monkeypatch):
    inbox, calls = _setup(tmp_path, monkeypatch)
    normal = postman.send(to="studio", subject="n", msg_type="note")
    high = postman.send(to="studio", subject="h", priority="high")
    assert "notified_at" not in postman._parse_message(normal)[0]
    assert postman._parse_message(high)[0]["notified_at"]
    assert calls == ["h"]


def test_project_prefix_resolves_through_registry(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    project = tmp_path / "ddev" / "algolia-search"
    project.mkdir(parents=True)
    docs = tmp_path / "docs" / "projects"
    docs.mkdir(parents=True)
    (docs / "asp.md").write_text(f"---\nprefix: ASP\npath: {project}\n---\n")
    assert postman.send(to="asp", subject="s").parent == project / ".claude" / "inbox"
    # An agent name has no inbox of its own, so the message goes to the project's
    assert postman.send(to="hephaestus", subject="s", project="ASP").parent == project / ".claude" / "inbox"


def test_to_studio_wins_over_the_project_it_is_about(tmp_path, monkeypatch, capsys):
    inbox, _ = _setup(tmp_path, monkeypatch)
    _register(tmp_path, monkeypatch, WPTR="theme-review")
    assert postman.send(to="studio", subject="s", project="WPTR").parent == inbox
    assert "use --to WPTR" in capsys.readouterr().err


def test_unknown_recipient_is_refused_and_partial_names_do_not_match(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    _register(tmp_path, monkeypatch, BDS="bd-search")
    monkeypatch.setattr(postman, "SCAN_ROOTS", [tmp_path])
    with pytest.raises(ValueError, match="BDS"):
        postman.send(to="bd", subject="s")


def test_unregistered_project_is_found_by_exact_folder_name(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(postman, "SCAN_ROOTS", [tmp_path])
    tools = tmp_path / "bain-tools"
    (tools / ".git").mkdir(parents=True)
    assert postman.send(to="bain-tools", subject="s").parent == tools / ".claude" / "inbox"


def test_unknown_project_falls_back_to_studio_inbox(tmp_path, monkeypatch):
    inbox, _ = _setup(tmp_path, monkeypatch)
    assert postman.send(to="studio", subject="s", project="NOPE").parent == inbox


def _register(tmp_path, monkeypatch, **projects):
    """Write a registry of {PREFIX: folder} and create the folders."""
    entries = {}
    for prefix, folder in projects.items():
        path = tmp_path / folder
        path.mkdir(exist_ok=True)
        entries[folder] = {"prefix": prefix, "path": str(path)}
    reg = tmp_path / "registry.json"
    reg.write_text(json.dumps(entries))
    monkeypatch.setenv("BAIN_REGISTRY", str(reg))


def _ago(hours):
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds")


# --- digest ---------------------------------------------------------------

def test_nothing_to_say_posts_nothing(tmp_path, monkeypatch):
    inbox, calls = _setup(tmp_path, monkeypatch)
    _msg(inbox, "msg-1", extra=f"sent_at: {_ago(2)}\n")
    assert postman.sweep() == 0
    assert calls == []


def test_digest_lists_unread_messages_every_day_until_archived(tmp_path, monkeypatch):
    inbox, calls = _setup(tmp_path, monkeypatch)
    msg = _msg(inbox, "msg-1", extra=f"sent_at: {_ago(30)}\n")
    assert postman.sweep() == 1
    assert postman.sweep() == 1
    assert calls == ["Studio inbox: 1 message unread for over a day"] * 2
    postman.archive("msg-1", done="Read; nothing asked")
    assert not msg.exists()
    assert postman.sweep() == 0


def test_digest_is_sent_at_a_priority_the_slack_floor_lets_through(tmp_path, monkeypatch):
    inbox, _ = _setup(tmp_path, monkeypatch)
    seen = []
    sys.modules["notifier"].notify = lambda *a, **k: seen.append(k["priority"]) or True
    _msg(inbox, "msg-1", extra=f"sent_at: {_ago(30)}\n")
    postman.sweep()
    assert seen == ["high"]


def test_failed_high_priority_post_is_retried_once_it_succeeds_no_more(tmp_path, monkeypatch):
    inbox, calls = _setup(tmp_path, monkeypatch, result=False)
    msg = postman.send(to="studio", subject="h", priority="high")
    assert postman.sweep() == 0
    assert "notified_at" not in postman._parse_message(msg)[0]
    sys.modules["notifier"].notify = lambda *a, **k: True
    assert postman.sweep() == 1
    assert postman.sweep() == 0


def test_message_archived_by_hand_is_put_back(tmp_path, monkeypatch):
    inbox, calls = _setup(tmp_path, monkeypatch)
    done = inbox / "processed"
    done.mkdir()
    monkeypatch.setattr(postman, "OUTCOME_REQUIRED_SINCE", "2026-12-16")
    _msg(done, "msg-old", extra="sent_at: 2026-12-03T10:00:00+00:00\n")
    _msg(done, "msg-hand", extra="sent_at: 2026-12-17T10:00:00+00:00\n")
    _msg(done, "msg-ok", extra="sent_at: 2026-12-17T10:00:00+00:00\noutcome: done: x\n")
    assert postman.sweep(dry_run=True) == 1
    assert (done / "msg-hand.md").exists()
    assert postman.sweep() == 1
    assert [p.name for p in inbox.glob("msg-*.md")] == ["msg-hand.md"]
    assert calls == ["Studio inbox: 1 message put back in the inbox"]


def test_long_digest_is_cut_to_fit_a_slack_block(tmp_path, monkeypatch):
    inbox, _ = _setup(tmp_path, monkeypatch)
    bodies = []
    sys.modules["notifier"].notify = lambda body, **k: bodies.append(body) or True
    for i in range(80):
        postman._log("REQUEST", id=f"BSTD-{i}", gid="1", from_="WPTR", type="bug", subject="x" * 400)
    assert postman.sweep() == 1
    shown = bodies[0].count("•")
    assert len(bodies[0]) < 3000
    assert bodies[0].endswith(f"…and {80 - shown} more")
    assert postman.sweep() == 0


# --- archive --------------------------------------------------------------

def test_archive_records_the_task_and_moves_the_message(tmp_path, monkeypatch):
    inbox, _ = _setup(tmp_path, monkeypatch)
    _register(tmp_path, monkeypatch, ACME="acme")
    (tmp_path / "acme" / "asana-ids.json").write_text(json.dumps({"tasks": {"1": "ACME-001"}}))
    _msg(inbox, "msg-1")
    path = postman.archive("msg-1", task="acme-001")
    meta, body = postman._parse_message(path)
    assert path == inbox / "processed" / "msg-1.md"
    assert meta["outcome"] == "task ACME-001"
    assert "Body text" in body


@pytest.mark.parametrize("outcome", [{}, {"done": " "}, {"done": "x", "declined": "y"}, {"task": "ACME-999"}])
def test_archive_refuses_a_missing_double_or_unknown_outcome(tmp_path, monkeypatch, outcome):
    inbox, _ = _setup(tmp_path, monkeypatch)
    _register(tmp_path, monkeypatch, ACME="acme")
    (tmp_path / "acme" / "asana-ids.json").write_text(json.dumps({"tasks": {"1": "ACME-001"}}))
    msg = _msg(inbox, "msg-1")
    with pytest.raises(ValueError):
        postman.archive("msg-1", **outcome)
    assert msg.exists()


def test_automated_run_cannot_archive(tmp_path, monkeypatch):
    inbox, _ = _setup(tmp_path, monkeypatch)
    msg = _msg(inbox, "msg-1")
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "sdk-cli")
    with pytest.raises(PermissionError):
        postman.archive("msg-1", done="x")
    assert msg.exists()


# --- request --------------------------------------------------------------

SYNC_OK = "  Task created in Asana: 'A (b)' (12345)\n\n  Created: BSTD-960 — A (b)\nBSTD-960\n"


def test_request_creates_a_task_and_appears_in_one_digest(tmp_path, monkeypatch):
    _, calls = _setup(tmp_path, monkeypatch)
    cmds, bodies = [], []
    monkeypatch.setattr(postman.subprocess, "run",
                        lambda cmd, **k: cmds.append(cmd) or SimpleNamespace(stdout=SYNC_OK, stderr=""))
    assert postman.request("Stop A <b>", "It breaks.", sender="WPTR", req_type="bug") == "BSTD-960"
    assert "--task-notes=Requested by WPTR (bug).\n\nIt breaks." in cmds[0]
    assert "--task-assignee=me" not in cmds[0]
    sys.modules["notifier"].notify = lambda body, **k: bodies.append(body) or True
    assert postman.sweep() == 1
    assert "<https://app.asana.com/0/0/12345|BSTD-960> Stop A &lt;b&gt; (bug, from WPTR)" in bodies[0]
    assert postman.sweep() == 0


def test_request_is_listed_again_when_the_digest_failed(tmp_path, monkeypatch):
    _, calls = _setup(tmp_path, monkeypatch, result=False)
    postman._log("REQUEST", id="BSTD-960", gid="1", from_="WPTR", type="bug", subject="s")
    assert postman.sweep() == 0
    assert len(postman._requests_since_last_digest()) == 1


def test_decision_is_assigned_to_mark(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    cmds = []
    monkeypatch.setattr(postman.subprocess, "run",
                        lambda cmd, **k: cmds.append(cmd) or SimpleNamespace(stdout=SYNC_OK, stderr=""))
    postman.request("Choose A or B", "Why", sender="WPTR", req_type="decision")
    assert "--task-assignee=me" in cmds[0]


def test_request_passes_on_a_refusal_and_logs_nothing(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(postman.subprocess, "run",
                        lambda cmd, **k: SimpleNamespace(stdout="", stderr="ERROR description is 3510 chars"))
    with pytest.raises(RuntimeError, match="3510 chars"):
        postman.request("S", "B", sender="WPTR", req_type="bug")
    assert postman._requests_since_last_digest() == []


def _fake_tmux(monkeypatch, panes_out):
    calls = []
    def fake(*args):
        calls.append(args)
        if args[0] == "list-panes":
            return panes_out
        if args[0] == "display-message" and "-p" in args:
            return "algolia\t1\n"
        if args[0] == "list-clients":
            return "/dev/pts/1\n"
        return ""
    monkeypatch.setattr(postman, "_tmux", fake)
    monkeypatch.setattr(postman.subprocess, "run", lambda *a, **k: None)
    return calls


def test_ping_alerts_only_claude_panes_in_the_project(tmp_path, monkeypatch):
    project = tmp_path / "proj"
    (project / "sub").mkdir(parents=True)
    other = tmp_path / "other"
    other.mkdir()
    tty = tmp_path / "tty"
    tty.write_text("")
    calls = _fake_tmux(monkeypatch, "\n".join([
        f"%1\t{tty}\tclaude\t{project / 'sub'}\t@1",
        f"%2\t{tty}\tzsh\t{project}\t@2",
        f"%3\t{tty}\tclaude\t{other}\t@3",
    ]))
    panes = postman.ping(project / ".claude" / "inbox", subject="hi", sender="claude-kf")
    assert panes == ["%1"]
    assert tty.read_text() == "\a"
    assert ("rename-window", "-t", "@1", "📬 algolia") in calls
    assert any(c[0] == "display-message" and "-c" in c for c in calls)


def test_ping_finds_nothing_when_tmux_is_missing(tmp_path, monkeypatch):
    def missing(*args):
        raise FileNotFoundError("tmux")
    monkeypatch.setattr(postman, "_tmux", missing)
    monkeypatch.setattr(postman.subprocess, "run", lambda *a, **k: None)
    assert postman.ping(tmp_path / ".claude" / "inbox", subject="hi") == []
