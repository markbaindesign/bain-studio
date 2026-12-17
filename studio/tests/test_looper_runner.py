"""The looper works each task in a worktree of its own, never in the project's checkout.

BSTD-893. Real git in a temp repo; `claude` is a fake script, so no tokens and no
Asana: the runner's Asana side (set_status, post_note, notify) is stubbed.
"""

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import bot_worktree  # noqa: E402
from looper_logic import (  # noqa: E402
    BotTask,
    looper_names,
    parse_outcome,
)

def test_parse_outcome_takes_the_last_promise_for_this_task_only():
    assert parse_outcome("x <promise>BD-7_BLOCKED</promise> <promise>BD-7_COMPLETE</promise>",
                         "BD-7") == "COMPLETE"
    assert parse_outcome("<promise>BD-8_COMPLETE</promise>", "BD-7") == ""
    assert parse_outcome("", "BD-7") == ""


def test_looper_names_give_each_task_its_own_branch():
    assert looper_names("20261119-0200", "KF-WEB-12") == (
        "looper-20261119-0200-KF-WEB-12", "looper/20261119-0200/KF-WEB-12")


# ---------------------------------------------------------------------------
# The run itself: temp repo, fake claude
# ---------------------------------------------------------------------------

FAKE_CLAUDE = """#!/bin/sh
# Stands in for `claude -p`: records its argv, maybe commits, prints a promise.
printf '%s\\n' "$@" > "$FAKE_ARGV"
if [ "$FAKE_WORK" = "commit" ]; then
  echo work > work.txt && git add work.txt && git commit -qm "work ($FAKE_LID)"
fi
[ -n "$FAKE_OUTCOME" ] && echo "<promise>${FAKE_LID}_${FAKE_OUTCOME}</promise>"
exit 0
"""


@pytest.fixture
def env(tmp_path, monkeypatch):
    import looper_runner as lr

    root = tmp_path / "proj"
    root.mkdir()
    for k, v in {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
                 "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}.items():
        monkeypatch.setenv(k, v)
    git = lambda *a, cwd=root: subprocess.run(["git", *a], cwd=cwd, check=True,
                                              capture_output=True, text=True).stdout
    git("init", "-q")
    git("checkout", "-q", "-b", "develop")
    (root / "f.txt").write_text("x")
    git("add", ".")
    git("commit", "-qm", "init")
    # Mark is mid-edit in his checkout: a staged change and an untracked file.
    (root / "f.txt").write_text("marks wip")
    git("add", "f.txt")
    (root / "notes.txt").write_text("marks untracked")

    fake = tmp_path / "claude"
    fake.write_text(FAKE_CLAUDE)
    fake.chmod(0o755)
    argv_file = tmp_path / "argv"
    monkeypatch.setenv("FAKE_ARGV", str(argv_file))

    calls = {"status": [], "notes": []}
    monkeypatch.setattr(lr, "CLAUDE_BIN", str(fake))
    monkeypatch.setattr(lr, "RUN_LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(lr, "TASK_LOG", tmp_path / "logs" / "task-looper.log")
    monkeypatch.setattr(lr, "LOG", tmp_path / "logs" / "studio-looper.log")
    monkeypatch.setattr(bot_worktree, "WORKTREES", tmp_path / "wts")
    monkeypatch.setattr(lr, "project_root", lambda prefix: (root, ""))
    monkeypatch.setattr(lr, "set_status", lambda t, s:
                        calls["status"].append((t.local_id, s)) or True)
    monkeypatch.setattr(lr, "ATTEMPTS", tmp_path / "state" / "attempts.json")
    monkeypatch.setattr(lr, "post_note", lambda gid, text: calls["notes"].append((gid, text)) or True)
    monkeypatch.setattr(lr, "notify", lambda msg, priority="normal": None)
    monkeypatch.setattr(lr, "sort_task", lambda t: "")      # test_bot_sorting.py has the real one
    (tmp_path / "logs").mkdir()
    return lr, root, git, argv_file, calls, tmp_path


def task(lid, gid="1001"):
    return BotTask(local_id=lid, title="t", asana_id=gid, prefix=lid.rsplit("-", 1)[0])


def test_checkout_is_untouched_and_each_task_gets_its_own_worktree(env, monkeypatch):
    lr, root, git, argv_file, calls, tmp = env
    before = (git("rev-parse", "--abbrev-ref", "HEAD"), git("status", "--porcelain"))
    monkeypatch.setenv("FAKE_WORK", "commit")
    monkeypatch.setenv("FAKE_OUTCOME", "COMPLETE")
    for lid in ("BD-7", "BD-8"):
        monkeypatch.setenv("FAKE_LID", lid)
        assert lr.work_task(task(lid), "RUN") == "COMPLETE"

    assert (git("rev-parse", "--abbrev-ref", "HEAD"), git("status", "--porcelain")) == before
    # Mark's staged change is in neither looper commit.
    for lid in ("BD-7", "BD-8"):
        files = git("show", "--name-only", "--format=", f"looper/RUN/{lid}").split()
        assert files == ["work.txt"]
        assert (tmp / "wts" / "BD" / f"looper-RUN-{lid}").is_dir()   # kept: it has a commit
    assert ("BD-7", "Review") in calls["status"]
    assert calls["notes"] == []   # the session posts its own note


def test_a_worktree_with_no_commits_is_removed(env, monkeypatch):
    lr, root, git, argv_file, calls, tmp = env
    monkeypatch.setenv("FAKE_LID", "BD-7")
    monkeypatch.setenv("FAKE_OUTCOME", "BLOCKED")
    assert lr.work_task(task("BD-7"), "RUN") == "BLOCKED"
    assert not (tmp / "wts" / "BD" / "looper-RUN-BD-7").exists()
    assert "looper/RUN/BD-7" not in git("branch")
    assert ("BD-7", "Blocked") in calls["status"]


def test_no_result_blocks_with_the_runners_own_note(env, monkeypatch):
    lr, root, git, argv_file, calls, tmp = env
    monkeypatch.setenv("FAKE_LID", "BD-7")
    monkeypatch.delenv("FAKE_OUTCOME", raising=False)
    assert lr.work_task(task("BD-7"), "RUN") == "BLOCKED"
    assert calls["notes"] and calls["notes"][0][1].startswith("@mark Blocked:")


def test_the_runners_own_notes_are_ones_sync_accepts(env, monkeypatch):
    """Every one was refused for its "Need:" block, so a blocked task said nothing."""
    lr, root, git, argv_file, calls, tmp = env
    monkeypatch.setenv("FAKE_LID", "BD-7")
    monkeypatch.delenv("FAKE_OUTCOME", raising=False)
    lr.work_task(task("BD-7"), "RUN")
    monkeypatch.setattr(lr, "project_root", lambda prefix: None)
    lr.work_task(task("WPTR-7", "1002"), "RUN")
    monkeypatch.setattr(lr, "dead_runs", lambda a: ["1003"])
    monkeypatch.setattr(lr, "finish_pending", lambda run_id: False)
    lr.run_window("t")
    assert len(calls["notes"]) == 3
    for _, note in calls["notes"]:
        assert lr.sync.validate_progress_note(note) == ""


def test_the_session_is_confined(env, monkeypatch):
    lr, root, git, argv_file, calls, tmp = env
    monkeypatch.setenv("FAKE_LID", "BD-7")
    monkeypatch.setenv("FAKE_OUTCOME", "COMPLETE")
    lr.work_task(task("BD-7"), "RUN")
    argv = argv_file.read_text().splitlines()
    assert "--dangerously-skip-permissions" not in argv
    assert "--restricted" in argv
    wt = tmp / "wts" / "BD" / "looper-RUN-BD-7"
    assert f"Edit(/{wt}/**)" in argv              # edits only in its own worktree
    assert f"Edit(/{root}/**)" in argv            # and never in the checkout
    assert not any(a.startswith("Bash(git checkout") or a == "Bash" for a in argv)


def test_a_kept_branch_with_client_data_is_reported(env, monkeypatch):
    lr, root, git, argv_file, calls, tmp = env
    monkeypatch.setattr(bot_worktree, "guard_hits", lambda r, base, branch: ["Acme"])
    sent = []
    monkeypatch.setattr(lr, "notify", lambda msg, priority="normal": sent.append((msg, priority)))
    monkeypatch.setenv("FAKE_LID", "BD-7")
    monkeypatch.setenv("FAKE_WORK", "commit")
    monkeypatch.setenv("FAKE_OUTCOME", "COMPLETE")
    lr.work_task(task("BD-7"), "RUN")
    assert any("client data" in m and p == "high" for m, p in sent)


def test_an_unregistered_prefix_is_blocked_without_a_session(env, monkeypatch):
    lr, root, git, argv_file, calls, tmp = env
    monkeypatch.setattr(lr, "project_root", lambda prefix: None)
    assert lr.work_task(task("SL-3"), "RUN") == "BLOCKED"
    assert not argv_file.exists()


def test_the_sandbox_works_in_its_subfolder_of_the_repo(env, monkeypatch):
    lr, root, git, argv_file, calls, tmp = env
    (root / "sub").mkdir()
    (root / "sub" / "keep.txt").write_text("k")
    git("add", "sub")
    git("commit", "-qm", "sub")
    monkeypatch.setattr(lr, "project_root", lambda prefix: (root, "sub"))
    monkeypatch.setenv("FAKE_LID", "SLT-1")
    monkeypatch.setenv("FAKE_OUTCOME", "COMPLETE")
    assert lr.work_task(task("SLT-1"), "RUN") == "COMPLETE"
    prompt = argv_file.read_text().split("\n--model")[0]
    assert str(tmp / "wts" / "SLT" / "looper-RUN-SLT-1" / "sub") in prompt


def test_runner_notes_keep_locations_in_where(env, monkeypatch):
    lr, root, git, argv_file, calls, tmp = env
    monkeypatch.setenv("FAKE_LID", "BD-7")
    monkeypatch.delenv("FAKE_OUTCOME", raising=False)
    lr.work_task(task("BD-7"), "RUN")
    summary, _, where = calls["notes"][0][1].partition(" || Where: ")
    assert "/" not in summary and "~" not in summary and ".log" not in summary
    assert where.startswith("~/logs/studio-looper-run-")


# ---------------------------------------------------------------------------
# Status pushes and the window loop
# ---------------------------------------------------------------------------

def test_a_lost_status_is_logged_and_does_not_stop_the_run(tmp_path, monkeypatch):
    import looper_runner as lr
    monkeypatch.setattr(lr, "TASK_LOG", tmp_path / "task.log")

    def refuse(gid, status):
        raise RuntimeError("Asana still shows another value")
    monkeypatch.setattr(lr.sync, "set_looper_status", refuse)
    assert not lr.set_status(task("BD-7"), "Review")
    assert "Review not set" in (tmp_path / "task.log").read_text()


def test_a_finished_task_is_recorded_and_a_usage_stop_is_not(env, monkeypatch):
    lr, root, git, argv_file, calls, tmp = env
    monkeypatch.setattr(lr, "run_task", lambda t, r: "COMPLETE")
    lr.work_task(task("BD-7", "1001"), "RUN")
    assert lr.read_attempts()["1001"]["done"] is True
    monkeypatch.setattr(lr, "run_task", lambda t, r: "usage-limit")
    lr.work_task(task("BD-8", "1002"), "RUN")
    assert "1002" not in lr.read_attempts()


def test_a_run_that_dies_twice_is_reported(env, monkeypatch):
    lr, root, git, argv_file, calls, tmp = env
    lr.record_attempt("1001", False)
    assert lr.dead_runs(lr.read_attempts()) == []      # taken again once
    lr.record_attempt("1001", False)
    monkeypatch.setattr(lr, "bot_queue", lambda: ([], []))
    lr.run_window("test")
    assert calls["notes"][0][0] == "1001" and "Blocked:" in calls["notes"][0][1]
    assert lr.dead_runs(lr.read_attempts()) == []


# ---------------------------------------------------------------------------
# The queue, read from Asana
# ---------------------------------------------------------------------------

def asana_task(gid, project="P1", **kw):
    return dict({"gid": gid, "name": f"task {gid}", "created_by": {"gid": "1"},
                 "created_at": "2026-12-01T09:00:00.000Z",
                 "memberships": [{"project": {"gid": project}}],
                 "custom_fields": [{"gid": "lid_f", "name": "Local ID", "display_value": f"BD-{gid}"}]}, **kw)


@pytest.fixture
def asana(env, monkeypatch):
    lr = env[0]
    from types import SimpleNamespace as NS
    board = {"tasks": [], "stories": {}}

    def get(path, params=None):
        if path == "/tasks":
            assert params["assignee"] == "9"
            i = int(params.get("offset") or 0)      # one task a page
            more = i + 1 < len(board["tasks"])
            return {"data": board["tasks"][i:i + 1], "next_page": {"offset": str(i + 1)} if more else None}
        return {"data": board["stories"].get(path.split("/")[2], [])}
    monkeypatch.setattr(lr.sync, "_get", get)
    monkeypatch.setattr(lr.sync, "BAINBOT_GID", "9")
    monkeypatch.setattr(lr.sync, "SHARED_FIELD_GID", "lid_f")
    monkeypatch.setattr(lr, "USER_GID", "1")
    monkeypatch.setattr(lr.listener, "TRIGGER_USERS", {"1"})
    monkeypatch.setattr(lr.listener, "STATE", env[5])
    monkeypatch.setattr(lr.listener, "HISTORY", env[5] / "history.json")
    monkeypatch.setattr(lr.listener, "PENDING", env[5] / "pending.json")
    monkeypatch.setattr(lr.listener, "project_map", lambda: {
        p: NS(gid=g, ids_file=env[5] / "none.json")
        for p, g in {"BD": "P1", "SL": "Q", "SLT": "T"}.items()})
    monkeypatch.setattr(lr, "TARGET", "SL")
    return lr, board


def test_queue_is_the_bots_tasks_in_registered_projects(asana):
    lr, board = asana
    board["tasks"] = [
        asana_task("1"),
        asana_task("2", memberships=[{"project": {"gid": "Q"}}, {"project": {"gid": "P1"}}]),
        asana_task("3", project="elsewhere"),
        asana_task("4", project="T"),
        asana_task("5", tags=[{"name": "Waiting on Mark"}])]
    ready, skipped = lr.bot_queue()
    assert [(t.local_id, t.prefix) for t in ready] == [("BD-1", "BD"), ("BD-2", "BD")]
    assert dict(skipped)["BD-5"] == "tagged waiting on mark"
    assert dict(skipped)["3"] == "not in a registered project"


def test_a_task_in_two_projects_goes_to_the_one_that_issued_its_id(asana, monkeypatch):
    lr, board = asana
    from types import SimpleNamespace as NS
    monkeypatch.setattr(lr.listener, "project_map", lambda: {"KF": NS(gid="P2"), "BD": NS(gid="P1")})
    board["tasks"] = [asana_task("1", memberships=[{"project": {"gid": "P2"}}, {"project": {"gid": "P1"}}])]
    ready, _ = lr.bot_queue()
    assert [(t.local_id, t.prefix) for t in ready] == [("BD-1", "BD")]


def test_the_sandbox_queue_holds_only_its_own_tasks(asana, monkeypatch):
    lr, board = asana
    monkeypatch.setattr(lr, "TARGET", "SLT")
    board["tasks"] = [asana_task("1"), asana_task("4", project="T")]
    ready, _ = lr.bot_queue()
    assert [(t.local_id, t.prefix) for t in ready] == [("SLT-4", "SLT")]


def test_a_task_the_looper_finished_leaves_the_queue(asana):
    lr, board = asana
    board["tasks"] = [asana_task("1")]
    lr.record_attempt("1", False)
    lr.record_attempt("1", True)
    ready, skipped = lr.bot_queue()
    assert ready == [] and skipped == [("BD-1", "already tried")]


def window(lr, monkeypatch, queue, outcome=lambda t: "COMPLETE", pct=0):
    worked, left = [], list(queue)
    monkeypatch.setattr(lr, "LOCK_DIR", lr.LOG.parent)
    monkeypatch.setattr(lr, "usage_pct", lambda: pct)
    monkeypatch.setattr(lr, "bot_queue", lambda: (list(left), []))

    def work(t, run_id):
        worked.append(t.local_id)
        out = outcome(t)
        if out != "usage-limit":
            left.remove(t)
        return out
    monkeypatch.setattr(lr, "work_task", work)
    return worked


def test_window_works_the_queue_in_order_and_drains(env, monkeypatch):
    lr = env[0]
    worked = window(lr, monkeypatch, [task("BD-7", "1"), task("BD-8", "2")])
    lr.run_window("test")
    assert worked == ["BD-7", "BD-8"] and "queue drained" in lr.LOG.read_text()


def test_window_stops_at_the_usage_limit_and_names_what_is_left(env, monkeypatch):
    lr = env[0]
    worked = window(lr, monkeypatch, [task("BD-7", "1"), task("BD-8", "2")],
                    lambda t: "usage-limit")
    lr.run_window("test")
    assert worked == ["BD-7"]
    assert "2 task(s) still queued: BD-7, BD-8" in lr.LOG.read_text()


def test_window_respects_the_usage_cap(env, monkeypatch):
    lr = env[0]
    worked = window(lr, monkeypatch, [task("BD-7")], pct=80)
    lr.run_window("test", stop_at_pct=60)
    assert worked == []


def test_a_backlog_assigned_to_the_bot_starts_nothing(env, monkeypatch):
    lr = env[0]
    worked = window(lr, monkeypatch, [task(f"BD-{i}", str(i)) for i in range(lr.MAX_QUEUE + 1)])
    sent = []
    monkeypatch.setattr(lr, "notify", lambda msg, priority="normal": sent.append(priority))
    lr.run_window("test")
    assert worked == [] and sent == ["high"]


def test_a_backlog_given_to_the_bot_mid_window_stops_it(env, monkeypatch):
    lr = env[0]
    reads = [[task("BD-1", "1")], [task(f"BD-{i}", str(i)) for i in range(2, lr.MAX_QUEUE + 4)]]
    worked = window(lr, monkeypatch, [])
    monkeypatch.setattr(lr, "bot_queue", lambda: (reads.pop(0), []))
    monkeypatch.setattr(lr, "work_task", lambda t, r: worked.append(t.local_id) or "COMPLETE")
    lr.run_window("test")
    assert worked == ["BD-1"]


def test_one_slow_answer_from_asana_does_not_end_the_window(env, monkeypatch):
    lr = env[0]
    answers = [TimeoutError("slow"), {"data": []}]

    def get(path, params=None):
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a
    monkeypatch.setattr(lr.sync, "_get", get)
    monkeypatch.setattr(lr.time, "sleep", lambda s: None)
    assert lr.assigned_tasks() == []


def test_the_sandbox_runner_does_not_bury_the_other_queues_live_task(env, monkeypatch):
    lr = env[0]
    lr.record_attempt("1001", False)
    lr.record_attempt("1001", False)
    monkeypatch.setattr(lr, "TARGET", "SLT")
    assert lr.dead_runs(lr.read_attempts()) == []


def test_worktree_starts_from_a_named_branch(tmp_path):
    import subprocess
    import bot_worktree
    repo = tmp_path / "repo"
    repo.mkdir()
    g = lambda *a: subprocess.run(["git", *a], cwd=repo, capture_output=True, text=True, check=True)
    g("init", "-q"); g("checkout", "-qb", "develop"); g("config", "user.email", "t@example.test"); g("config", "user.name", "T")
    (repo / "a").write_text("1"); g("add", "a"); g("commit", "-qm", "base")
    g("checkout", "-qb", "looper/x"); (repo / "b").write_text("2"); g("add", "b"); g("commit", "-qm", "looper work")
    g("checkout", "-q", "develop")
    wt, _ = bot_worktree.ensure_worktree(repo, tmp_path / "wt", "bot/T-1", start="looper/x")
    assert (wt / "b").exists()
    wt2, _ = bot_worktree.ensure_worktree(repo, tmp_path / "wt2", "bot/T-2", start="looper/missing")
    assert not (wt2 / "b").exists()


# ---------------------------------------------------------------------------
# Review and merge of the studio's own work (BSTD-963)
# ---------------------------------------------------------------------------

@pytest.fixture
def reviewed(env, monkeypatch):
    """The env repo as one whose work merges itself, with a scripted reviewer."""
    lr, root, git, argv_file, calls, tmp = env
    git("stash", "-q")      # Mark's edit in the fixture is not the point here
    ar = lr.auto_review
    monkeypatch.setattr(ar, "AUTO_REPOS", {root.name})
    monkeypatch.setattr(ar, "task_text", lambda gid: "task")
    monkeypatch.setattr(lr, "PENDING", tmp / "state" / "pending.json")
    monkeypatch.setattr(lr, "STUDIO", tmp)
    done = []
    monkeypatch.setattr(lr.sync, "complete_task", lambda gid, reason: done.append((gid, reason)))
    decisions, merged, approvals = [], [], []
    monkeypatch.setattr(lr, "USER_GID", "1")
    monkeypatch.setattr(lr.sync, "clear_action_pending", lambda gid: None)
    board = {"task": {"completed": False, "assignee": {"gid": "9"}}, "stories": []}
    monkeypatch.setattr(lr.sync, "BAINBOT_GID", "9")
    monkeypatch.setattr(lr.listener, "TRIGGER_USERS", {"1"})
    monkeypatch.setattr(lr.sync, "_get", lambda path, params=None: {
        "data": board["stories"] if path.endswith("/stories") else board["task"]})

    def evaluate(root, branch, lid, text, bot_written, approved=None):
        assert bot_written
        approvals.append(approved)
        return ar.Decision(*decisions.pop(0))
    monkeypatch.setattr(ar, "evaluate", evaluate)
    monkeypatch.setattr(ar, "merge", lambda root, branch, d: merged.append(branch) or "")
    for k, v in {"FAKE_WORK": "commit", "FAKE_OUTCOME": "COMPLETE", "FAKE_LID": "BD-7"}.items():
        monkeypatch.setenv(k, v)
    return type("R", (), dict(lr=lr, ar=ar, calls=calls, done=done, decisions=decisions, merged=merged, board=board, approvals=approvals,
                              argv=argv_file, git=staticmethod(git)))


def test_passing_work_is_merged_and_ticked_off_without_mark(reviewed):
    r = reviewed
    r.decisions += [(r.ar.MERGE, "ok")]
    assert r.lr.work_task(task("BD-7"), "RUN") == "COMPLETE"
    assert r.merged and r.done[0][0] == "1001" and r.calls["notes"] == []
    assert r.calls["status"][-1] == ("BD-7", "Done")


def test_the_coder_is_told_to_post_nothing_only_where_work_is_reviewed(reviewed, monkeypatch):
    r = reviewed
    r.decisions += [(r.ar.MERGE, "ok")]
    r.lr.work_task(task("BD-7"), "RUN")
    assert "post NO comment" in r.argv.read_text()
    monkeypatch.setattr(r.ar, "AUTO_REPOS", set())
    r.lr.work_task(task("BD-7", "1002"), "RUN2")
    assert "post NO comment" not in r.argv.read_text() and len(r.merged) == 1


def test_sent_back_once_then_merged(reviewed):
    r = reviewed
    r.decisions += [(r.ar.FIX, "bad", ("f.py: breaks on empty",)), (r.ar.MERGE, "ok")]
    r.lr.work_task(task("BD-7"), "RUN")
    assert "f.py: breaks on empty" in r.argv.read_text()      # the second session got the findings
    assert r.merged and r.calls["notes"] == []


def test_sent_back_twice_becomes_one_question(reviewed):
    r = reviewed
    r.decisions += [(r.ar.FIX, "bad", ("x",)), (r.ar.FIX, "still bad", ("y",))]
    r.lr.work_task(task("BD-7"), "RUN")
    assert not r.merged and not r.done and len(r.calls["notes"]) == 1
    assert r.calls["notes"][0][1].startswith("@mark Review:")


@pytest.mark.parametrize("reason", ["it deletes tests", "Should this send email?",
                                    "Is studio/x.py on feature/y right at https://example.com?"])
def test_a_question_for_mark_always_fits_the_comment_rules(reviewed, reason):
    r = reviewed
    kw = dict(question=reason) if reason.endswith("?") else {}
    r.decisions += [r.ar.Decision(r.ar.ASK, reason, reasons=("it deletes tests", "it changes the rules that keep the bots in check"), **kw)]
    r.lr.work_task(task("BD-7"), "RUN")
    note = r.calls["notes"][0][1]
    if r.lr.read_pending():             # his yes would count: he must have seen what it is to
        assert reason in note or not kw
        assert "keep the bots in check" in note
    assert r.lr.sync.validate_progress_note(note) == "" and not r.merged


def test_a_review_that_cannot_finish_waits_for_the_next_window(reviewed, monkeypatch):
    r = reviewed
    r.decisions += [(r.ar.LATER, "the reviewer hit the usage limit")]
    assert r.lr.work_task(task("BD-7"), "RUN") == "usage-limit"
    assert r.lr.read_attempts()["1001"]["done"] is True       # the coding is not done twice
    assert list(r.lr.read_pending()) == ["1001"] and r.calls["notes"] == []
    r.decisions += [(r.ar.MERGE, "ok")]
    assert r.lr.finish_pending("RUN2") and r.merged and r.lr.read_pending() == {}


def test_a_review_that_keeps_failing_is_reported(reviewed):
    r = reviewed
    r.decisions += [(r.ar.LATER, "no verdict")] * 3
    r.lr.work_task(task("BD-7"), "RUN")
    r.lr.finish_pending("RUN2")
    r.lr.finish_pending("RUN3")
    assert len(r.calls["notes"]) == 1 and r.lr.read_pending() == {}


def test_a_crash_in_the_review_keeps_the_work(reviewed, monkeypatch):
    r = reviewed
    monkeypatch.setattr(r.ar, "evaluate", lambda *a, **k: 1 / 0)
    r.lr.work_task(task("BD-7"), "RUN")
    assert list(r.lr.read_pending()) == ["1001"]


def test_the_sandbox_reviews_but_never_merges(reviewed, monkeypatch):
    r = reviewed
    monkeypatch.setattr(r.lr, "TARGET", "SLT")
    r.decisions += [(r.ar.MERGE, "ok")]
    r.lr.work_task(task("BD-7"), "RUN")
    assert r.merged == [] and r.done and "practice run" in r.done[0][1]
    assert "looper/" not in r.git("branch")


@pytest.mark.parametrize("change", [
    dict(task={"completed": True, "assignee": {"gid": "9"}}),
    dict(task={"completed": False, "assignee": None}),
    dict(stories=[{"resource_subtype": "comment_added", "created_by": {"gid": "1"},
                   "created_at": "2099-01-01T00:00:00.000Z", "text": "stop, do it differently"}])])
def test_nothing_merges_over_a_newer_word_from_mark(reviewed, change):
    r = reviewed
    r.decisions += [(r.ar.LATER, "develop was busy")]
    r.lr.work_task(task("BD-7"), "RUN")
    r.board.update(change)
    r.decisions += [(r.ar.MERGE, "ok")]
    r.lr.finish_pending("RUN2")
    assert r.merged == [] and r.done == [] and r.lr.read_pending() == {}
    assert "Where: looper/RUN/BD-7" in r.calls["notes"][0][1] and "@mark" not in r.calls["notes"][0][1]


def test_an_old_comment_does_not_stop_the_merge(reviewed):
    r = reviewed
    r.board["stories"] = [{"resource_subtype": "comment_added", "created_by": {"gid": "1"},
                           "created_at": "2020-01-01T00:00:00.000Z", "text": "please do this"}]
    r.decisions += [(r.ar.MERGE, "ok")]
    r.lr.work_task(task("BD-7"), "RUN")
    assert r.merged


def test_one_fix_try_even_when_the_review_is_put_off(reviewed):
    r = reviewed
    r.decisions += [(r.ar.FIX, "bad", ("x",)), (r.ar.LATER, "develop was busy")]
    r.lr.work_task(task("BD-7"), "RUN")
    assert r.lr.read_pending()["1001"]["fix_used"] is True
    r.argv.write_text("")
    r.decisions += [(r.ar.FIX, "still bad", ("y",))]
    r.lr.finish_pending("RUN2")
    assert r.argv.read_text() == "" and len(r.calls["notes"]) == 1 and r.lr.read_pending() == {}


def test_a_runner_killed_during_the_review_leaves_it_to_be_taken_up(reviewed, monkeypatch):
    r = reviewed
    real = r.ar.evaluate

    def killed(*a, **k):
        raise SystemExit(143)       # what SIGTERM does to the runner
    monkeypatch.setattr(r.ar, "evaluate", killed)
    with pytest.raises(SystemExit):
        r.lr.work_task(task("BD-7"), "RUN")
    assert list(r.lr.read_pending()) == ["1001"]
    for _ in range(2):
        with pytest.raises(SystemExit):
            r.lr.finish_pending("RUN2")
    r.lr.finish_pending("RUN3")             # three died: say so instead of a fourth
    assert len(r.calls["notes"]) == 1 and r.lr.read_pending() == {}


def test_both_runners_can_put_a_review_off_at_once(reviewed):
    import threading
    lr = reviewed.lr
    ts = [threading.Thread(target=lr.set_pending, args=(str(i), {"target": "SL"})) for i in range(20)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(lr.read_pending()) == 20


# ---------------------------------------------------------------------------
# Beside the listener: what bot_queue and work_task pass on
# ---------------------------------------------------------------------------

def said(at, who="1", text="do the footer too"):
    return {"resource_subtype": "comment_added", "created_by": {"gid": who}, "created_at": at,
            "text": text, "html_text": ""}


def test_the_queue_leaves_out_what_the_listener_holds_or_runs(asana):
    lr, board = asana
    board["tasks"] = [asana_task("1"), asana_task("2"), asana_task("3")]
    lr.listener._locked_json(lr.listener.PENDING, lambda d: d.update({"1": lr.time.time()}))
    lr.listener._locked_json(lr.listener.HISTORY, lambda d: d.update(
        {"2": {"last_wake": lr.utc_now().strftime("%Y-%m-%dT%H:%M:%SZ")}}))
    ready, skipped = lr.bot_queue()
    assert [t.local_id for t in ready] == ["BD-3"]
    assert dict(skipped) == {"BD-1": "waiting its turn with the listener",
                             "BD-2": "the listener is working it"}


def attempts(lr, entry):
    import json
    lr.ATTEMPTS.parent.mkdir(parents=True, exist_ok=True)
    lr.ATTEMPTS.write_text(json.dumps({"1": entry}))


RUN = {"starts": 1, "at": "2026-12-02T10:00:00Z", "end": "2026-12-02T10:30:00Z", "done": True}


@pytest.mark.parametrize("after", [None, "dies", "usage limit"])
def test_a_comment_made_during_a_run_stays_owed_until_it_is_worked(asana, after):
    lr, board = asana
    board["tasks"] = [asana_task("1")]
    board["stories"] = {"1": [said("2026-12-02T10:10:00.000Z"),
                              said("2026-12-02T10:29:00.000Z", who="9", text="Review: look")]}
    attempts(lr, RUN)
    if after:
        lr.record_attempt("1", False)
        if after == "usage limit":
            lr.record_attempt("1", None)
    assert [t.local_id for t in lr.bot_queue()[0]] == ["BD-1"]
    lr.record_attempt("1", False)
    lr.record_attempt("1", True)
    assert lr.bot_queue()[0] == []          # and it is worked once, not for ever


def test_a_task_the_listener_took_after_the_queue_was_read_is_left_to_it(asana, monkeypatch):
    lr, board = asana
    board["tasks"] = [asana_task("1")]
    (t,), _ = lr.bot_queue()
    monkeypatch.setattr(lr, "run_task", lambda *a: pytest.fail("two sessions on one task"))
    lr.listener._locked_json(lr.listener.PENDING, lambda d: d.update({"1": lr.time.time()}))
    assert lr.work_task(t, "RUN") == "listener" and lr.read_attempts() == {}


def test_a_refusal_from_asana_is_not_retried(env, monkeypatch):
    lr = env[0]
    from types import SimpleNamespace as NS
    tries = []

    def get(path, params=None):
        tries.append(path)
        e = RuntimeError("404")
        e.response = NS(status_code=404)
        raise e
    monkeypatch.setattr(lr.sync, "_get", get)
    monkeypatch.setattr(lr.time, "sleep", lambda s: None)
    with pytest.raises(RuntimeError):
        lr.asana_get("/tasks/1", {})
    assert len(tries) == 1


def test_the_listener_keeps_off_a_task_whose_review_is_taken_up(reviewed, monkeypatch):
    r = reviewed
    r.decisions += [(r.ar.LATER, "busy")]
    r.lr.work_task(task("BD-7"), "RUN")
    before = r.lr.read_attempts()["1001"]
    seen = []

    def evaluate(*a, **k):
        seen.append(r.lr.read_attempts()["1001"]["done"])
        return r.ar.Decision(r.ar.MERGE, "ok")
    monkeypatch.setattr(r.ar, "evaluate", evaluate)
    r.lr.finish_pending("RUN2")
    after = r.lr.read_attempts()["1001"]
    assert seen == [False] and after["done"]
    assert (after["at"], after["end"]) == (before["at"], before["end"])


def test_a_repo_without_develop_hands_over_to_mark_as_before(reviewed):
    r = reviewed
    r.git("branch", "-m", "develop", "main")
    r.lr.work_task(task("BD-7"), "RUN")
    assert "post NO comment" not in r.argv.read_text()
    assert not r.merged and r.calls["status"][-1] == ("BD-7", "Review")


def test_work_whose_review_was_killed_is_never_coded_again(reviewed, monkeypatch):
    r = reviewed
    real = r.ar.evaluate
    monkeypatch.setattr(r.ar, "evaluate", lambda *a, **k: sys.exit(143))
    with pytest.raises(SystemExit):
        r.lr.work_task(task("BD-7"), "RUN")
    monkeypatch.setattr(r.ar, "evaluate", real)
    r.decisions += [(r.ar.LATER, "busy")]
    r.lr.finish_pending("RUN2")
    assert r.lr.read_attempts()["1001"]["done"] is True and list(r.lr.read_pending()) == ["1001"]


def answer(text, who="1"):
    return {"resource_subtype": "comment_added", "created_by": {"gid": who}, "text": text,
            "created_at": "2099-01-01T00:00:00.000Z"}


def ask(r, reason="it deletes tests", **kw):
    r.decisions += [r.ar.Decision(r.ar.ASK, reason, **dict(dict(sha="abc", reasons=(reason,)), **kw))]
    r.lr.work_task(task("BD-7"), "RUN")


def test_marks_yes_merges_the_same_branch_without_coding_it_again(reviewed):
    r = reviewed
    ask(r)
    assert "answer yes" in r.calls["notes"][0][1]
    r.lr.finish_pending("RUN2")                     # no answer yet: nothing happens
    assert r.approvals == [None] and list(r.lr.read_pending()) == ["1001"]
    r.board["stories"] = [answer("yes")]
    r.argv.write_text("")
    r.decisions += [(r.ar.MERGE, "ok")]
    r.lr.finish_pending("RUN3")
    assert r.merged == ["looper/RUN/BD-7"] and r.done
    assert r.approvals[-1] == r.ar.Approval("yes", "", "abc", ("it deletes tests",))
    assert r.argv.read_text() == "" and r.lr.read_pending() == {}


@pytest.mark.parametrize("said", [answer("no"), answer("yes, but make it blue"), answer("yes", who="7")])
def test_anything_but_marks_yes_merges_nothing(reviewed, said):
    r = reviewed
    ask(r)
    r.board["stories"] = [said]
    r.lr.finish_pending("RUN2")
    assert r.merged == [] and len(r.approvals) == 1
    assert list(r.lr.read_pending()) == (["1001"] if said["created_by"]["gid"] == "7" else [])


def test_pmbots_yes_is_not_marks(reviewed, monkeypatch):
    r = reviewed
    monkeypatch.setattr(r.lr.listener, "TRIGGER_USERS", {"1", "2"})
    ask(r)
    r.board["stories"] = [answer("yes", who="2")]
    r.lr.finish_pending("RUN2")
    assert r.merged == []


def test_a_yes_to_a_looper_change_still_needs_the_practice_run(reviewed, monkeypatch):
    r = reviewed
    ran = []
    monkeypatch.setattr(r.ar, "practice", lambda root, commit: ran.append(1) or "it broke")
    ask(r, "it changes how the bots run")
    r.board["stories"] = [answer("yes")]
    r.decisions += [r.ar.Decision(r.ar.MERGE, "ok", paths=("studio/sync.py",))]
    r.lr.finish_pending("RUN2")
    assert ran and r.merged == [] and "did not pass" in r.calls["notes"][-1][1]


def test_mark_is_not_asked_for_a_yes_that_could_not_merge(reviewed):
    r = reviewed
    ask(r, "this repository has no tests to run", mergeable=False)
    assert "yes" not in r.calls["notes"][0][1] and r.lr.read_pending() == {}


def test_a_note_that_could_not_be_posted_is_posted_later(reviewed, monkeypatch):
    r = reviewed
    works = r.lr.post_note
    monkeypatch.setattr(r.lr, "post_note", lambda gid, text: False)
    ask(r)
    assert r.lr.read_pending()["1001"]["note"].startswith("@mark Review:")
    monkeypatch.setattr(r.lr, "post_note", works)
    r.lr.finish_pending("RUN2")
    assert len(r.calls["notes"]) == 1 and len(r.approvals) == 1     # not reviewed or coded again
    assert r.lr.read_pending()["1001"]["asked"]                     # and his answer is awaited


def test_the_queue_leaves_out_work_whose_review_is_not_finished(asana, monkeypatch):
    lr, board = asana
    monkeypatch.setattr(lr, "PENDING", lr.ATTEMPTS.with_name("p.json"))
    board["tasks"] = [asana_task("1")]
    lr.set_pending("1", {"target": "SL"})
    assert lr.bot_queue() == ([], [("BD-1", "its review is not finished")])


@pytest.mark.parametrize("status,kept", [(404, []), (500, ["1001"])])
def test_one_unreadable_task_does_not_stop_the_window(reviewed, monkeypatch, status, kept):
    from types import SimpleNamespace as NS
    r = reviewed
    ask(r)

    def get(path, params=None):
        e = RuntimeError(str(status))
        e.response = NS(status_code=status)
        raise e
    monkeypatch.setattr(r.lr.sync, "_get", get)
    monkeypatch.setattr(r.lr.time, "sleep", lambda s: None)
    assert r.lr.finish_pending("RUN2") is True
    assert list(r.lr.read_pending()) == kept and r.merged == []


def test_a_yes_never_covers_a_question_that_was_not_shown(reviewed):
    r = reviewed
    ask(r, "Is studio/x.py right at https://example.com?", question="Is studio/x.py right at https://example.com?")
    assert "yes" not in r.calls["notes"][0][1] and r.lr.read_pending() == {}
    r.board["stories"] = [answer("yes")]
    r.lr.finish_pending("RUN2")
    assert r.merged == []


def test_an_awkward_summary_does_not_cost_the_question(reviewed):
    r = reviewed
    ask(r, summary="Changes studio/x.py and https://example.com")
    assert "it deletes tests" in r.calls["notes"][0][1] and r.lr.read_pending()["1001"]["asked"]


# ---------------------------------------------------------------------------
# Looper sessions run their own tests, inside the sandbox
# ---------------------------------------------------------------------------

def session_argv(env, monkeypatch, missing=()):
    lr, root, git, argv_file, calls, tmp = env
    monkeypatch.setattr(lr.listener, "sandbox_missing", lambda which: list(missing))
    (root / "CLAUDE.md").write_text("BOT_TEST_COMMAND: make check\n")
    monkeypatch.setenv("FAKE_LID", "BD-7")
    monkeypatch.setenv("FAKE_OUTCOME", "COMPLETE")
    assert lr.work_task(task("BD-7"), "RUN") == "COMPLETE"
    return argv_file.read_text()


def test_a_session_may_run_tests_only_inside_the_sandbox(env, monkeypatch):
    import json
    lr = env[0]
    argv = session_argv(env, monkeypatch)
    lines = argv.splitlines()
    box = json.loads(lines[lines.index("--settings") + 1])["sandbox"]
    assert box["enabled"] and box["failIfUnavailable"] and not box["allowUnsandboxedCommands"]
    assert box["network"] == {"allowedDomains": []}
    sync_py = lr.STUDIO / "studio" / "sync.py"
    assert str(sync_py.parent / ".env") in box["filesystem"]["denyRead"]
    assert f"python3 {sync_py} --get-task *" in box["excludedCommands"]
    assert "Bash(python3 *)" in lines and "Bash(make check)" in lines
    assert "You can run python3 and pytest and make check" in argv and "{exec_note}" not in argv
    assert "Run each sync.py command by itself" in argv


def test_without_the_sandbox_a_session_cannot_run_code(env, monkeypatch):
    argv = session_argv(env, monkeypatch, missing=["socat"])
    assert "--settings" not in argv.splitlines() and "Bash(python3 *)" not in argv.splitlines()
    assert "You cannot run code this time" in argv


def test_a_session_inherits_no_credentials(env, monkeypatch):
    lr, root, git, argv_file, calls, tmp = env
    seen = tmp / "seen"
    fake = tmp / "claude"
    fake.write_text(f'#!/bin/sh\nenv > {seen}\necho "<promise>BD-7_COMPLETE</promise>"\n')
    for k in ("ASANA_PAT", "HARVEST_TOKEN", "ANTHROPIC_API_KEY"):
        monkeypatch.setenv(k, "canary")
    lr.work_task(task("BD-7"), "RUN")
    assert "canary" not in seen.read_text() and "LOOPER_RUN_ID=RUN" in seen.read_text()


def test_the_fix_session_is_told_what_it_can_run(reviewed):
    r = reviewed
    r.decisions += [(r.ar.FIX, "x", ("y",)), (r.ar.MERGE, "ok")]
    r.lr.work_task(task("BD-7"), "RUN")
    assert "sent it back" in r.argv.read_text() and "{exec_note}" not in r.argv.read_text()
