import datetime

import pytest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

from looper_logic import (
    BotTask,
    order_queue,
    task_skip_reason,
    thread_skip_reason,
    WINDOW_EXIT_DEADLINE,
    WINDOW_EXIT_MAX_ITERATIONS,
    WINDOW_EXIT_NO_PROGRESS,
    _cli_concurrency,
    _cli_live_tasks,
    classify_concurrency,
    classify_single_file,
    capped_deadline,
    compute_deadline,
    max_plan_env,
    parse_state_frontmatter,
    window_summary,
)


# ---------------------------------------------------------------------------
# parse_state_frontmatter
# ---------------------------------------------------------------------------

def test_parse_state_frontmatter_basic():
    text = """---
session_id: abc123
current_task: SL-001
deadline: 2026-07-22T15:00:00
target_prefix: SL
---
SL-002
SL-003
"""
    fm = parse_state_frontmatter(text)
    assert fm["session_id"] == "abc123"
    assert fm["current_task"] == "SL-001"
    assert fm["target_prefix"] == "SL"


def test_parse_state_frontmatter_no_fences_returns_empty():
    assert parse_state_frontmatter("just some text, no frontmatter") == {}


def test_parse_state_frontmatter_blank_value_does_not_swallow_next_key():
    # Regression: a bare `\s*` separator matches newlines too, so a blank value
    # ("stop_at_pct:" with nothing after it — the normal case when --use isn't
    # passed) greedily consumed the line break and the next key/value ended up
    # captured as this key's value. Real production state files hit this on
    # every run without --use, silently breaking target_prefix (and therefore
    # the whole concurrency guard).
    text = """---
session_id: abc123
current_task: SL-001
deadline: 2026-07-22T15:00:00
stop_at_pct:
target_prefix: SL
---
"""
    fm = parse_state_frontmatter(text)
    assert fm["stop_at_pct"] == ""
    assert fm["target_prefix"] == "SL"


# ---------------------------------------------------------------------------
# classify_concurrency
# ---------------------------------------------------------------------------

def _state_text(session_id, current_task, deadline, target_prefix="SL"):
    return f"""---
session_id: {session_id}
current_task: {current_task}
deadline: {deadline}
target_prefix: {target_prefix}
---
"""


def test_concurrency_live_when_deadline_future_and_recently_touched():
    now = datetime.datetime(2026, 7, 22, 14, 0, 0)
    future_deadline = "2026-07-22T15:00:00"
    text = _state_text("sess-a", "SL-001", future_deadline)
    state_files = [("/tmp/x.md", text, now - datetime.timedelta(minutes=2))]

    results = classify_concurrency(state_files, "SL", now)
    assert len(results) == 1
    assert results[0].status == "LIVE"
    assert results[0].session == "sess-a"
    assert results[0].current_task == "SL-001"


def test_concurrency_stale_when_deadline_passed():
    now = datetime.datetime(2026, 7, 22, 15, 5, 0)
    past_deadline = "2026-07-22T15:00:00"
    text = _state_text("sess-b", "SL-002", past_deadline)
    state_files = [("/tmp/y.md", text, now - datetime.timedelta(minutes=1))]

    results = classify_concurrency(state_files, "SL", now)
    assert results[0].status == "STALE"
    assert results[0].reason == "deadline"


def test_concurrency_stale_when_inactive_even_if_deadline_future():
    now = datetime.datetime(2026, 7, 22, 14, 0, 0)
    future_deadline = "2026-07-22T20:00:00"
    text = _state_text("sess-c", "SL-003", future_deadline)
    state_files = [("/tmp/z.md", text, now - datetime.timedelta(minutes=20))]

    results = classify_concurrency(state_files, "SL", now)
    assert results[0].status == "STALE"
    assert "inactive-20m" in results[0].reason


def test_concurrency_ignores_different_target_prefix():
    now = datetime.datetime(2026, 7, 22, 14, 0, 0)
    text = _state_text("sess-d", "SLT-001", "2026-07-22T20:00:00", target_prefix="SLT")
    state_files = [("/tmp/w.md", text, now)]

    results = classify_concurrency(state_files, "SL", now)
    assert results == []


def test_concurrency_no_state_files_no_conflict():
    now = datetime.datetime(2026, 7, 22, 14, 0, 0)
    assert classify_concurrency([], "SL", now) == []


def test_concurrency_defaults_target_prefix_to_SL_when_absent():
    now = datetime.datetime(2026, 7, 22, 14, 0, 0)
    text = """---
session_id: sess-e
current_task: SL-005
deadline: 2026-07-22T20:00:00
---
"""
    state_files = [("/tmp/v.md", text, now)]
    results = classify_concurrency(state_files, "SL", now)
    assert len(results) == 1
    assert results[0].status == "LIVE"


# ---------------------------------------------------------------------------
# Which assigned tasks the looper works
# ---------------------------------------------------------------------------

BOT, MARK, PM, CLIENT = "9", "1", "2", "7"
NOW = datetime.datetime(2026, 12, 16, 2, 0, tzinfo=datetime.timezone.utc)


def comment(who, at, text="hello", html=""):
    return {"resource_subtype": "comment_added", "created_by": {"gid": who},
            "created_at": at, "text": text, "html_text": html}


def assigned(who, at):
    return {"resource_subtype": "assigned", "created_by": {"gid": who}, "created_at": at}


def thread(stories, creator=BOT, created="2026-12-01T09:00:00.000Z", status="", **kw):
    t = {"created_by": {"gid": creator}, "created_at": created,
         "custom_fields": [{"name": "Looper Status", "display_value": status}]}
    return thread_skip_reason(t, stories, {MARK, PM}, BOT, MARK, NOW, **kw)


def test_assigning_a_task_to_the_bot_is_enough():
    assert thread([assigned(MARK, "2026-12-15T10:00:00.000Z")]) == ""
    assert thread([assigned(BOT, "2026-12-15T10:00:00.000Z")]) == ""   # a session gave it over
    assert thread([]) == ""                                            # created already assigned


def test_a_client_never_starts_a_run():
    assert thread([], creator=CLIENT) == "not assigned by Mark or the studio"
    assert thread([assigned(CLIENT, "2026-12-15T10:00:00.000Z")]) == "not assigned by Mark or the studio"
    # An old comment of Mark's does not vouch for a client's later assignment.
    asked = comment(MARK, "2026-10-05T10:00:00.000Z", "Could you send the photos?")
    theirs = assigned(CLIENT, "2026-12-15T10:00:00.000Z")
    assert thread([asked, theirs]) == "not assigned by Mark or the studio"
    assert thread([asked, theirs, comment(MARK, "2026-12-15T11:00:00.000Z")]) == ""
    given = assigned(MARK, "2026-12-10T10:00:00.000Z")
    review = comment(BOT, "2026-12-11T10:00:00.000Z", "Review: look")
    assert thread([given, review, comment(CLIENT, "2026-12-12T10:00:00.000Z")]) == "handed back to Mark"


def test_a_task_waiting_with_the_listener_is_left_to_it():
    given = assigned(MARK, "2026-12-15T10:00:00.000Z")
    assert thread([given], listener_queued=True) == "waiting its turn with the listener"


def test_a_comment_made_during_the_run_is_not_answered_by_its_closing_note():
    given = assigned(MARK, "2026-12-14T10:00:00.000Z")
    during = comment(MARK, "2026-12-15T10:10:00.000Z", "do the footer as well")
    note = comment(BOT, "2026-12-15T10:20:00.000Z", "Review: look")
    run = dict(attempted="2026-12-15T10:00:00Z", finished="2026-12-15T10:21:00Z")
    assert thread([given, during, note], **run) == ""
    assert thread([given, during, note], status="Review", **run) == ""
    assert thread([given, note], **run) == "handed back to Mark"
    assert thread([given, during, note], listener_wake="2026-12-15T10:11:00Z", **run) == "handed back to Mark"


@pytest.mark.parametrize("note", [
    dict(text="Review: try it"), dict(text="Blocked: which one?"),
    dict(text="https://app.asana.com/0/512/ Review: try the button"),   # how Asana returns a mention
    dict(text="It is the second one.", html='<a data-asana-gid="1">@Mark</a> It is the second one.')])
def test_a_handed_back_task_is_not_worked_again(note):
    given = assigned(MARK, "2026-12-10T10:00:00.000Z")
    back = comment(BOT, "2026-12-11T10:00:00.000Z", note["text"], note.get("html", ""))
    assert thread([given, back]) == "handed back to Mark"
    # Until Mark says something new, or gives it to the bot again.
    assert thread([given, back, comment(MARK, "2026-12-12T10:00:00.000Z")]) == ""
    assert thread([given, back, assigned(MARK, "2026-12-12T10:00:00.000Z")]) == ""


def test_a_pmbot_note_to_mark_is_not_an_instruction_to_the_bot():
    given = assigned(MARK, "2026-12-10T10:00:00.000Z")
    to_mark = comment(PM, "2026-12-11T10:00:00.000Z", html='<a data-asana-gid="1">@Mark</a> check DNS')
    to_bot = comment(PM, "2026-12-12T10:00:00.000Z", html='<a data-asana-gid="9">@DevBot</a> from '
                                                          '<a data-asana-gid="1">@Mark</a>: go ahead')
    assert thread([given, to_mark]) == "handed back to Mark"
    assert thread([given, to_mark, to_bot]) == ""


def test_a_silent_progress_comment_does_not_hand_a_task_back():
    assert thread([assigned(MARK, "2026-12-10T10:00:00.000Z"),
                   comment(BOT, "2026-12-11T10:00:00.000Z", "Half the pages are moved.")]) == ""


def test_a_status_mark_set_holds_after_the_bot_spoke():
    s = [assigned(MARK, "2026-12-10T10:00:00.000Z"),
         comment(BOT, "2026-12-11T10:00:00.000Z", "Moved the pages.")]
    assert thread(s, status="Review") == "handed back to Mark"
    assert thread(s, status="In progress") == ""   # a stranded run, not a finished one


def test_a_tried_task_waits_for_something_new():
    given = [assigned(MARK, "2026-12-10T10:00:00.000Z")]
    assert thread(given, attempted="2026-12-11T02:00:00Z") == "already tried"
    again = given + [comment(MARK, "2026-12-12T10:00:00.000Z")]
    assert thread(again, attempted="2026-12-11T02:00:00Z") == ""


def test_the_looper_leaves_the_listeners_work_to_it():
    assert "listener" in thread([assigned(MARK, "2026-12-16T01:55:00.000Z")])
    old = [assigned(MARK, "2026-12-15T10:00:00.000Z")]
    assert "listener" in thread(old, listener_wake="2026-12-16T01:30:00Z")
    # Woken, but it never answered: the looper picks it up.
    assert thread(old, listener_wake="2026-12-15T10:01:00Z") == ""
    # The listener ignores the bot's own assignments, so there is nothing to wait for.
    assert thread([assigned(BOT, "2026-12-16T01:55:00.000Z")]) == ""


@pytest.mark.parametrize("extra,reason", [
    ({}, ""),
    ({"completed": True}, "completed"),
    ({"tags": [{"name": "Waiting on Mark"}]}, "tagged waiting on mark"),
    ({"tags": [{"name": "no-ai"}]}, "tagged no-ai"),
    ({"memberships": [{"section": {"name": "SOMEDAY/MAYBE"}}]}, "in someday/maybe"),
    ({"dependencies": [{"completed": True}, {"completed": False}]}, "waiting on another task"),
    ({"dependencies": [{"completed": True}]}, "")])
def test_task_skip_reason(extra, reason):
    assert task_skip_reason(dict({"name": "t"}, **extra)) == reason


def test_queue_order_is_priority_then_due_then_oldest():
    t = lambda lid, p="none", due="", created="2026-12-01": BotTask(lid, lid, lid, "BD", p, due, created)
    q = [t("old"), t("due", due="2026-12-20"), t("new", created="2026-12-05"), t("low", "Low"),
         t("high", "High")]
    assert [x.local_id for x in order_queue(q)] == ["high", "low", "due", "old", "new"]


# ---------------------------------------------------------------------------
# compute_deadline
# ---------------------------------------------------------------------------

def test_compute_deadline_picks_earlier_of_reset_and_for():
    reset_ts = datetime.datetime(2026, 7, 22, 15, 20, 0).timestamp()
    for_deadline = datetime.datetime(2026, 7, 22, 15, 0, 0)
    result = compute_deadline(reset_ts, for_deadline)
    assert result == for_deadline


def test_compute_deadline_picks_reset_when_earlier():
    reset_ts = datetime.datetime(2026, 7, 22, 14, 30, 0).timestamp()
    for_deadline = datetime.datetime(2026, 7, 22, 15, 0, 0)
    result = compute_deadline(reset_ts, for_deadline)
    assert result == datetime.datetime.fromtimestamp(reset_ts)


def test_compute_deadline_handles_only_reset():
    reset_ts = datetime.datetime(2026, 7, 22, 14, 30, 0).timestamp()
    result = compute_deadline(reset_ts, None)
    assert result == datetime.datetime.fromtimestamp(reset_ts)


def test_compute_deadline_handles_only_for():
    for_deadline = datetime.datetime(2026, 7, 22, 15, 0, 0)
    result = compute_deadline(None, for_deadline)
    assert result == for_deadline


def test_compute_deadline_none_when_neither_set():
    assert compute_deadline(None, None) is None


# ---------------------------------------------------------------------------
# classify_single_file — used by the PreToolUse hook to mechanically verify a
# specific file's status before allowing an agent to delete it (see
# .claude/hooks/looper-concurrency-guard.sh)
# ---------------------------------------------------------------------------

def test_classify_single_file_live():
    now = datetime.datetime(2026, 7, 22, 14, 0, 0)
    text = _state_text("sess-hook-1", "SLT-001", "2026-07-22T20:00:00", target_prefix="SLT")
    result = classify_single_file("/tmp/f.md", text, now, now)
    assert result.status == "LIVE"


def test_classify_single_file_stale_by_deadline():
    now = datetime.datetime(2026, 7, 22, 15, 5, 0)
    text = _state_text("sess-hook-2", "SLT-001", "2026-07-22T15:00:00", target_prefix="SLT")
    result = classify_single_file("/tmp/f.md", text, now, now)
    assert result.status == "STALE"
    assert result.reason == "deadline"


def test_classify_single_file_stale_by_inactivity():
    now = datetime.datetime(2026, 7, 22, 14, 0, 0)
    mtime = now - datetime.timedelta(minutes=20)
    text = _state_text("sess-hook-3", "SLT-001", "2026-07-22T20:00:00", target_prefix="SLT")
    result = classify_single_file("/tmp/f.md", text, mtime, now)
    assert result.status == "STALE"
    assert "inactive-20m" in result.reason


# ---------------------------------------------------------------------------
# _cli_concurrency output contract
#
# The CLEAR line exists because silence is a weak signal. On 2026-11-05 a
# headless run read empty output as "the guard is broken", went looking at
# processes, found the runner's own lock and its own `claude -p` child, and
# refused to start — ending the nightly window after 1 of 6 tasks.
# ---------------------------------------------------------------------------

def test_cli_concurrency_prints_clear_when_no_state_files(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("LOOPER_RUN_ID", raising=False)
    _cli_concurrency("SL", str(tmp_path))
    assert capsys.readouterr().out.strip() == "CLEAR:no other session targets SL"


def test_cli_concurrency_clear_names_runner_when_launched_by_it(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("LOOPER_RUN_ID", "20261105-0200")
    _cli_concurrency("SL", str(tmp_path))
    out = capsys.readouterr().out.strip()
    assert out.startswith("CLEAR:no other session targets SL")
    assert "launched by runner 20261105-0200" in out


def test_cli_concurrency_no_clear_line_when_a_run_is_live(tmp_path, capsys, monkeypatch):
    """CLEAR must never co-exist with LIVE — that would be contradictory output."""
    monkeypatch.delenv("LOOPER_RUN_ID", raising=False)
    state = tmp_path / "studio-looper.sess-live.local.md"
    state.write_text(_state_text("sess-live", "SL-001", "2099-01-01T00:00:00"))
    _cli_concurrency("SL", str(tmp_path))
    out = capsys.readouterr().out
    assert "LIVE:" in out
    assert "CLEAR:" not in out


def test_cli_concurrency_ignores_other_queues_and_still_reports_clear(tmp_path, capsys, monkeypatch):
    """A live SLT sandbox run is not a conflict for SL — SL must still read CLEAR."""
    monkeypatch.delenv("LOOPER_RUN_ID", raising=False)
    state = tmp_path / "studio-looper.sess-slt.local.md"
    state.write_text(_state_text("sess-slt", "SLT-001", "2099-01-01T00:00:00", target_prefix="SLT"))
    _cli_concurrency("SL", str(tmp_path))
    assert capsys.readouterr().out.strip() == "CLEAR:no other session targets SL"


# ---------------------------------------------------------------------------
# window_summary
#
# The runner infers progress from task-looper.log growing, so a session that
# declines to start looks exactly like a drained queue. Only no-progress with
# work still queued is anomalous; the deadline and iteration-cap exits are
# ordinary and must not be reported as a refusal.
# ---------------------------------------------------------------------------

def test_window_summary_drained_queue_is_normal():
    log_line, msg, priority = window_summary("immediate", 6, [], WINDOW_EXIT_NO_PROGRESS)
    assert priority == "normal"
    assert "queue drained" in log_line
    assert "queue drained" in msg
    assert "ended early" not in msg


def test_window_summary_drained_but_nothing_done_is_high():
    """Zero productive iterations and an empty queue still warrants a look."""
    _, _, priority = window_summary("immediate", 0, [], WINDOW_EXIT_NO_PROGRESS)
    assert priority == "high"


def test_window_summary_no_progress_with_work_left_flags_early_stop():
    """The 2026-11-05 case: 1 of 6 done, iteration 2 refused, window closed."""
    log_line, msg, priority = window_summary(
        "immediate", 1, ["BD-190", "BD-192", "BD-183", "BD-185", "BD-172"],
        WINDOW_EXIT_NO_PROGRESS,
    )
    assert priority == "high"
    assert "ENDED EARLY" in log_line
    assert "5 task(s) still queued" in msg
    assert "BD-190" in msg and "BD-172" in msg
    assert "refused to start" in msg


def test_window_summary_deadline_with_work_left_is_not_an_early_stop():
    """Hitting the quota deadline with work queued is ordinary — don't cry refusal."""
    log_line, msg, priority = window_summary(
        "immediate", 12, ["BD-190", "BD-192"], WINDOW_EXIT_DEADLINE
    )
    assert priority == "normal"
    assert "ENDED EARLY" not in log_line
    assert "deadline" in log_line
    assert "carry over" in msg
    assert "refused to start" not in msg


def test_window_summary_iteration_cap_with_work_left_is_not_an_early_stop():
    log_line, msg, priority = window_summary(
        "immediate", 30, ["BD-190"], WINDOW_EXIT_MAX_ITERATIONS
    )
    assert priority == "normal"
    assert "cap" in log_line
    assert "refused to start" not in msg
    # tasks_done is PRODUCTIVE iterations, never the cap value — "hit the
    # 30-iteration cap" would be a lie whenever some iteration made no progress.
    assert "30-iteration cap" not in msg
    assert "after 30 productive iteration(s)" in msg


def test_window_summary_truncates_a_long_remaining_list():
    remaining = [f"BD-{n}" for n in range(100, 110)]
    log_line, msg, _ = window_summary("immediate", 1, remaining, WINDOW_EXIT_NO_PROGRESS)
    assert "10 task(s) still queued" in msg
    assert "…" in log_line
    assert "BD-109" not in msg


# ---------------------------------------------------------------------------
# _cli_live_tasks
#
# Replaces SKILL.md Step 2's `concurrency | grep '^LIVE:' | cut -d: -f5`. The
# deadline is an ISO timestamp, so its colons shifted every later field and -f5
# returned "00" instead of the task ID — orphan recovery's live set was always
# wrong, and could reset an in-flight task back to Queue.
# ---------------------------------------------------------------------------

def test_cli_live_tasks_prints_current_task_not_a_timestamp_fragment(tmp_path, capsys):
    state = tmp_path / "studio-looper.sess-x.local.md"
    state.write_text(_state_text("sess-x", "SL-042", "2099-01-01T20:00:00"))
    _cli_live_tasks("SL", str(tmp_path))
    assert capsys.readouterr().out.split() == ["SL-042"]


def test_cli_live_tasks_excludes_stale_sessions(tmp_path, capsys):
    """A stale file's task is an orphan candidate, so it must not count as live."""
    stale = tmp_path / "studio-looper.sess-old.local.md"
    stale.write_text(_state_text("sess-old", "SL-099", "2000-01-01T00:00:00"))
    _cli_live_tasks("SL", str(tmp_path))
    assert capsys.readouterr().out.strip() == ""


def test_cli_live_tasks_excludes_other_queues(tmp_path, capsys):
    state = tmp_path / "studio-looper.sess-slt.local.md"
    state.write_text(_state_text("sess-slt", "SLT-001", "2099-01-01T20:00:00", target_prefix="SLT"))
    _cli_live_tasks("SL", str(tmp_path))
    assert capsys.readouterr().out.strip() == ""


def test_cli_live_tasks_lists_every_live_session_one_per_line(tmp_path, capsys):
    for sess, task in (("a", "SL-001"), ("b", "SL-002")):
        (tmp_path / f"studio-looper.sess-{sess}.local.md").write_text(
            _state_text(f"sess-{sess}", task, "2099-01-01T20:00:00")
        )
    _cli_live_tasks("SL", str(tmp_path))
    assert sorted(capsys.readouterr().out.split()) == ["SL-001", "SL-002"]


def test_max_plan_env_drops_api_auth_and_keeps_the_rest():
    env = max_plan_env({"ANTHROPIC_API_KEY": "k", "ANTHROPIC_AUTH_TOKEN": "t", "PATH": "/bin"},
                       LOOPER_RUN_ID="r1")
    assert env == {"PATH": "/bin", "LOOPER_RUN_ID": "r1"}


def test_capped_deadline_brings_a_late_deadline_forward():
    now = datetime.datetime(2026, 11, 24, 15, 0)
    assert capped_deadline(now + datetime.timedelta(hours=5), now, 60) == datetime.datetime(2026, 11, 24, 16, 0)


def test_capped_deadline_keeps_an_earlier_quota_deadline():
    now = datetime.datetime(2026, 11, 24, 15, 0)
    early = now + datetime.timedelta(minutes=20)
    assert capped_deadline(early, now, 60) == early


def test_capped_deadline_without_a_cap_is_unchanged():
    now = datetime.datetime(2026, 11, 24, 15, 0)
    late = now + datetime.timedelta(hours=5)
    assert capped_deadline(late, now, None) == late
