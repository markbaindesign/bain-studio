import json
from datetime import date, datetime, timedelta

import project_log as pl

DAY = date(2026, 3, 10)


def at(hhmm, sec=0):
    h, m = hhmm.split(":")
    return datetime(2026, 3, 10, int(h), int(m), sec).astimezone()


def rec(when, kind, n, cwd="/work/acme"):
    r = {"timestamp": when.isoformat(), "uuid": n, "cwd": cwd, "type": "assistant"}
    if kind == "human":
        r.update(type="user", origin={"kind": "human"})
    elif kind == "queued":
        r.update(type="attachment",
                 attachment={"type": "queued_command", "origin": {"kind": "human"}})
    elif kind == "system-queued":
        r.update(type="attachment", attachment={"type": "queued_command"})
    return r


def write(tmp_path, account, sid, events, cwd="/work/acme"):
    folder = tmp_path / account / "projects" / "x"
    folder.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(rec(at(w), k, "{}-{}".format(sid, i), cwd))
             for i, (w, k) in enumerate(events)]
    (folder / (sid + ".jsonl")).write_text("\n".join(lines + ["not json"]))
    return folder.parent


def mins(delta):
    return delta.total_seconds() / 60


def test_attention_runs_from_claudes_reply_to_the_next_message(tmp_path):
    root = write(tmp_path, ".claude", "a", [
        ("10:00", "human"), ("10:04", "out"), ("10:06", "human"), ("10:07", "out")])
    t = pl.timings(pl.load_sessions(DAY, [root]), "a")
    assert mins(t.attention) == 2
    assert mins(t.length) == 7
    assert t.messages == 2 and t.others == 0


def test_parallel_sessions_in_two_accounts_never_count_a_minute_twice(tmp_path):
    one = write(tmp_path, ".claude", "a", [
        ("10:00", "human"), ("10:01", "out"), ("10:05", "human"), ("10:06", "out")])
    two = write(tmp_path, ".claude-second", "b", [("10:03", "human"), ("10:04", "out")])
    s = pl.load_sessions(DAY, [one, two])
    a, b = pl.timings(s, "a"), pl.timings(s, "b")
    assert mins(a.attention) == 2 and mins(a.taken_out) == 2 and a.others == 1
    assert mins(b.attention) == 3
    assert mins(a.attention + b.attention) <= 5


def test_long_wait_is_a_break_and_counts_for_the_cap(tmp_path):
    root = write(tmp_path, ".claude", "a", [
        ("10:00", "human"), ("10:01", "out"), ("11:01", "human"), ("11:02", "out")])
    t = pl.timings(pl.load_sessions(DAY, [root]), "a")
    assert mins(t.breaks) == 60 and mins(t.length) == 2 and mins(t.attention) == 5


def test_long_claude_run_is_not_a_break(tmp_path):
    root = write(tmp_path, ".claude", "a", [
        ("10:00", "human"), ("10:40", "out"), ("10:41", "human")])
    t = pl.timings(pl.load_sessions(DAY, [root]), "a")
    assert not t.breaks and mins(t.length) == 41
    assert pl.level(t) == "Low"


def test_message_sent_mid_turn_is_counted_once(tmp_path):
    root = write(tmp_path, ".claude", "a", [
        ("10:00", "human"), ("10:02", "out"), ("10:03", "queued"),
        ("10:04", "system-queued"), ("10:05", "out")])
    t = pl.timings(pl.load_sessions(DAY, [root]), "a")
    assert t.messages == 2 and mins(t.attention) == 3


def test_until_leaves_out_later_work(tmp_path):
    root = write(tmp_path, ".claude", "a", [
        ("10:00", "human"), ("10:01", "out"), ("10:03", "human"), ("10:04", "out"),
        ("10:06", "human"), ("10:09", "out")])
    t = pl.timings(pl.load_sessions(DAY, [root]), "a", until=at("10:05"))
    assert t.messages == 2 and t.end == at("10:04")


def test_unattended_session_has_no_timings(tmp_path):
    root = write(tmp_path, ".claude", "a", [("02:00", "out"), ("02:05", "out")])
    assert pl.timings(pl.load_sessions(DAY, [root]), "a") is None


def entry(sid, likely, day=DAY, attention=30):
    t = pl.Timings(at("10:00"), at("11:00"), timedelta(hours=1), timedelta(0),
                   timedelta(minutes=attention), 4, 0, timedelta(0))
    return pl.render_entry(sid, day, "admin session: emails", "- Did a thing.", t,
                           (1, likely, 4))


def test_entries_total_per_month_and_rerun_replaces():
    text = pl.HEADER.format(name="Acme")
    text = pl.insert_entry(text, "a", DAY, entry("a", 2))
    text = pl.insert_entry(text, "b", DAY, entry("b", 1.5))
    assert "| March 2026 | 2 | 1.0 h | 3.5 h | at month end |  |" in text
    text = pl.insert_entry(text, "a", DAY, entry("a", 3))
    assert text.count("### 10 March") == 2
    assert "| March 2026 | 2 | 1.0 h | 4.5 h |" in text


def test_hand_written_cells_survive_and_newest_month_is_first():
    text = pl.insert_entry(pl.HEADER.format(name="Acme"), "a", DAY, entry("a", 2))
    text = text.replace("| at month end |  |", "| 12.5 h | checked |")
    april = date(2026, 4, 2)
    text = pl.insert_entry(text, "c", april, entry("c", 1, april))
    assert "| 12.5 h | checked |" in text
    assert text.index("## April 2026") < text.index("## March 2026")
    assert text.startswith("# Acme: project log")


def test_missing_skips_unattended_logged_and_earlier_sessions(tmp_path, monkeypatch):
    acme = tmp_path / "acme"
    (acme / "sub").mkdir(parents=True)
    docs = tmp_path / "docs"
    docs.mkdir()
    (acme / "CLAUDE.md").write_text("DROPBOX_FOLDER: {}\n".format(docs))
    entries = {"acme": {"prefix": "ACME", "kind": "client", "name": "Acme",
                        "path": str(acme)}}
    chat = [("10:00", "human"), ("10:01", "out")]
    write(tmp_path, ".claude", "done", chat, str(acme))
    write(tmp_path, ".claude", "open", chat, str(acme / "sub"))
    root = write(tmp_path, ".claude", "bot", [("02:00", "out")], str(acme))

    assert pl.find_missing(1, DAY, entries, [root]) == []   # no log yet
    log = pl.log_path(entries["acme"])
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    pl.add_entry(log, "Acme", "done", DAY, entry("done", 1))
    assert [r[2] for r in pl.find_missing(1, DAY, entries, [root])] == ["open"]


def test_blank_dropbox_folder_falls_back_to_the_content_dir(tmp_path, monkeypatch):
    (tmp_path / "CLAUDE.md").write_text("DROPBOX_FOLDER:\n\n/etc\n")
    monkeypatch.setenv("STUDIO_CONTENT_DIR", str(tmp_path))
    e = {"prefix": "ACME", "kind": "client", "path": str(tmp_path)}
    assert pl.log_path(e) == tmp_path / "projects" / "acme-project-log.md"
