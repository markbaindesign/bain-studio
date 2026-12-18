#!/usr/bin/env python3
"""Pure logic extracted from the studio-looper skill (.claude/skills/studio-looper/SKILL.md).

The skill previously embedded this logic as inline Python heredocs, which meant it was
never unit-tested and could silently drift from what the SKILL.md doc described. This
module is the single source of truth; SKILL.md invokes it via the CLI at the bottom of
this file instead of re-embedding the logic.

Covers:
  - Step 1a concurrency guard (LIVE / STALE state-file classification)
  - Which tasks assigned to the bot the runner works, and in what order
  - Deadline calculation (earlier of quota reset / --for duration)

See studio/tests/test_looper_logic.py for unit tests.
"""

from __future__ import annotations

import datetime
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

PRIORITY_ORDER = {"high": 0, "medium": 1, "low": 2}
DEFAULT_INACTIVITY_MINUTES = 15


# ---------------------------------------------------------------------------
# State-file parsing
# ---------------------------------------------------------------------------

def parse_state_frontmatter(text: str) -> dict:
    """Parse the YAML-ish frontmatter of a studio-looper state file."""
    if text.count("---") < 2:
        return {}
    fm = text.split("---")[1]
    out = {}
    # [ \t]*, not \s* — \s matches newlines too, so on an empty value ("key:\n")
    # a greedy \s* swallows the line break and bleeds into the next key's value.
    for m in re.finditer(r"^(\w+):[ \t]*(.*)$", fm, re.MULTILINE):
        out[m.group(1)] = m.group(2).strip()
    return out


@dataclass
class ConcurrencyResult:
    status: str  # "LIVE" or "STALE"
    path: str
    deadline: str
    session: str
    current_task: str
    reason: str = ""  # "deadline" or "inactive-{N}m", only for STALE


def classify_concurrency(
    state_files: list[tuple[str, str, datetime.datetime]],
    target_prefix: str,
    now: datetime.datetime,
    inactivity_minutes: int = DEFAULT_INACTIVITY_MINUTES,
) -> list[ConcurrencyResult]:
    """Classify each state file as LIVE or STALE for the given target queue.

    state_files: list of (path, file_text, mtime) tuples — the caller reads these from
    disk so this function stays pure and testable.
    Files whose target_prefix doesn't match are silently skipped (different queue,
    no conflict).
    """
    results = []
    for path, text, mtime in state_files:
        fm = parse_state_frontmatter(text)
        file_target = fm.get("target_prefix") or "SL"
        if file_target != target_prefix:
            continue

        deadline_s = fm.get("deadline", "")
        session = fm.get("session_id", "")
        current_task = fm.get("current_task", "")

        deadline = None
        if deadline_s:
            try:
                deadline = datetime.datetime.fromisoformat(deadline_s)
            except ValueError:
                pass

        idle_minutes = (now - mtime).total_seconds() / 60

        if deadline and now >= deadline:
            results.append(ConcurrencyResult("STALE", path, deadline_s, session, current_task, "deadline"))
        elif idle_minutes >= inactivity_minutes:
            results.append(ConcurrencyResult(
                "STALE", path, deadline_s, session, current_task, f"inactive-{idle_minutes:.0f}m"
            ))
        else:
            results.append(ConcurrencyResult("LIVE", path, deadline_s, session, current_task))
    return results


def classify_single_file(path: str, text: str, mtime: datetime.datetime, now: datetime.datetime,
                          inactivity_minutes: int = DEFAULT_INACTIVITY_MINUTES) -> ConcurrencyResult:
    """Classify one state file against its OWN target_prefix (read from its own
    frontmatter) — used by the PreToolUse hook to mechanically verify a specific file's
    LIVE/STALE status before allowing it to be deleted, independent of whatever an agent
    claims about it."""
    fm = parse_state_frontmatter(text)
    target_prefix = fm.get("target_prefix") or "SL"
    results = classify_concurrency([(path, text, mtime)], target_prefix, now, inactivity_minutes)
    return results[0]


# ---------------------------------------------------------------------------
# Window summary (looper_runner.py)
# ---------------------------------------------------------------------------

WINDOW_EXIT_NO_PROGRESS = "no-progress"
WINDOW_EXIT_DRAINED = "drained"
WINDOW_EXIT_DEADLINE = "deadline"
WINDOW_EXIT_MAX_ITERATIONS = "max-iterations"


def window_summary(label: str, tasks_done: int, remaining: list[str],
                   exit_reason: str) -> tuple[str, str, str]:
    """Describe how a runner window ended. Returns (log_line, notify_msg, priority).

    The runner infers progress from task-looper.log growing, so a session that
    declines to start is indistinguishable from a drained queue at that level —
    which is how the 2026-11-05 window came to end after 1 of 6 tasks with no
    signal. Only `no-progress` with work still queued is anomalous; hitting the
    window deadline or the iteration cap with work left is ordinary, and must not
    be reported as a refusal.
    """
    left = ", ".join(remaining[:6]) + (" …" if len(remaining) > 6 else "")
    n = len(remaining)
    base = f"looper window '{label}'"

    if not remaining:
        return (
            f"window {label}: done — {tasks_done} productive iteration(s), queue drained",
            f"{base} finished: {tasks_done} productive iteration(s), queue drained. "
            f"Details in ~/logs/studio-looper.log",
            "normal" if tasks_done else "high",
        )

    if exit_reason == WINDOW_EXIT_NO_PROGRESS:
        return (
            f"window {label}: ENDED EARLY — {n} task(s) still queued: {left}",
            f"{base} ended early: {tasks_done} productive iteration(s), {n} task(s) still "
            f"queued ({left}). The last iteration made no progress while work remained — "
            f"check the final studio-looper-run-*.log for whether the session refused to "
            f"start.",
            "high",
        )

    if exit_reason == WINDOW_EXIT_DEADLINE:
        return (
            f"window {label}: deadline reached — {n} task(s) still queued: {left}",
            f"{base} hit its quota deadline after {tasks_done} productive iteration(s); "
            f"{n} task(s) still queued ({left}). They carry over to the next window.",
            "normal",
        )

    return (
        f"window {label}: iteration cap reached — {n} task(s) still queued: {left}",
        f"{base} hit its iteration cap after {tasks_done} productive iteration(s); "
        f"{n} task(s) still queued ({left}). They carry over to the next window.",
        "normal",
    )


# ---------------------------------------------------------------------------
# The queue: tasks assigned to the bot (ADR 009, addendum 2026-12-16)
# ---------------------------------------------------------------------------

@dataclass
class BotTask:
    local_id: str
    title: str
    asana_id: str
    prefix: str
    priority: str = "none"
    due: str = ""
    created: str = ""
    public: bool = False  # its text is for the public: the copywriter edits it
    who: str = "code"    # or research, from sorting
    kind: str = ""       # code, document or both, from sorting
    read_at: str = ""    # when its history was read, so a later listener run shows


# A mention opens the plain text as a bare profile link ("https://app.asana.com/0/1/ Review: ...").
HANDOVER_RE = re.compile(r"^\s*(?:(?:@|https://)\S+\s+)?(?:Review|Blocked|Done|Answer)\s*:",
                         re.IGNORECASE)
PARKED_SECTIONS = {"done", "completed", "someday/maybe", "someday"}
SKIP_TAGS = {"waiting on mark", "no-ai"}
HANDED_OVER_STATUSES = {"review", "blocked", "done"}
# A task Mark has just assigned or commented on is the webhook listener's: it
# polls every 3 minutes. Within this long of his action the looper leaves it.
LISTENER_GRACE_S = 15 * 60
# A listener run lasts an hour at most, after five minutes of sorting and before a
# quarter for the copywriter, plus its start-up and tidying.
LISTENER_RUN_S = 90 * 60


def field_value(task: dict, name: str) -> str:
    for cf in task.get("custom_fields") or []:
        if ((cf or {}).get("name") or "").strip().lower() == name.lower():
            return (cf.get("display_value") or "").strip()
    return ""


def parse_at(stamp: str) -> datetime.datetime | None:
    """An Asana timestamp (or the listener's) as an aware UTC datetime."""
    try:
        at = datetime.datetime.fromisoformat((stamp or "")[:19])
    except ValueError:
        return None
    return at.replace(tzinfo=datetime.timezone.utc)


def task_skip_reason(task: dict) -> str:
    """Why a task assigned to the bot is not ready to work, from the task alone.
    "" when nothing about it stands in the way."""
    if task.get("completed"):
        return "completed"
    tags = {(t.get("name") or "").strip().lower() for t in task.get("tags") or []}
    for tag in sorted(tags & SKIP_TAGS):
        return f"tagged {tag}"
    sections = [((m.get("section") or {}).get("name") or "").strip().lower()
                for m in task.get("memberships") or []]
    for sec in sections:
        if sec in PARKED_SECTIONS:
            return f"in {sec}"
    if any(not d.get("completed") for d in task.get("dependencies") or []):
        return "waiting on another task"
    return ""


def mentions(story: dict, gid: str) -> bool:
    return bool(gid) and f'data-asana-gid="{gid}"' in (story.get("html_text") or "")


def is_handover(story: dict, user_gid: str) -> bool:
    """Is this bot comment one that handed the task to Mark (a Review, Blocked,
    Done or Answer note, or any comment that @-mentions him)? A silent progress
    comment is not: work may still be open after it."""
    if HANDOVER_RE.match(story.get("text") or ""):
        return True
    return mentions(story, user_gid)


def thread_skip_reason(task: dict, stories: list, trigger_users: set, bot_gid: str,
                       user_gid: str, now: datetime.datetime,
                       attempted: str = "", listener_wake: str = "",
                       finished: str = "", listener_queued: bool = False,
                       awaits_research: bool = False) -> str:
    """Why the looper leaves this task alone, from its history. "" means work it.

    One rule: work a task when nothing has been handed back since it was last
    given to the bot. "Given" is a comment from Mark or PmBot, an assignment by
    either or by the bot itself (a session handing a task over), or its creation
    by one of them. Anybody else, a client included, never starts a run. A note
    from PmBot that is addressed to Mark is a handover, not an instruction. Once
    somebody else assigns the task, only a comment made after that counts: an
    older one was about something else.

    attempted/finished: the looper's last run on it. listener_wake: when the
    listener last started a run on it; listener_queued: it is waiting to.
    awaits_research: the listener's last comment only said that this window does it,
    so a Looper Status from the round before does not mean the bot has answered.
    """
    trusted = set(trigger_users) | {bot_gid}
    given = human = handed = last_bot = ""
    assigned_seen = False
    last_assigner = last_assigned = ""
    for s in stories or []:
        at = s.get("created_at") or ""
        who = (s.get("created_by") or {}).get("gid")
        kind = s.get("resource_subtype")
        if kind == "assigned":
            assigned_seen = True
            if at >= last_assigned:
                last_assigned, last_assigner = at, who
        if kind == "comment_added":
            if who == bot_gid:
                last_bot = max(last_bot, at)
                if is_handover(s, user_gid):
                    handed = max(handed, at)
            elif who in trigger_users and who != user_gid and mentions(s, user_gid) and not mentions(s, bot_gid):
                handed = max(handed, at)
            elif who in trigger_users:
                human = max(human, at)
    if assigned_seen:
        if last_assigner in trusted:
            given = last_assigned
            if last_assigner in trigger_users:
                human = max(human, last_assigned)
    elif (task.get("created_by") or {}).get("gid") in trusted:
        given = task.get("created_at") or ""
        if (task.get("created_by") or {}).get("gid") in trigger_users:
            human = max(human, given)
    if assigned_seen and last_assigner not in trusted and human <= last_assigned:
        human = ""
    given = max(given, human)
    if not given:
        return "not assigned by Mark or the studio"
    if listener_queued:
        return "waiting its turn with the listener"
    # Said while the looper was working it, so its closing note is no answer.
    during = bool(attempted and finished and attempted[:19] < human[:19] <= finished[:19]
                  and listener_wake[:19] < human[:19])
    if during:
        handed = ""
    if handed >= given:
        return "handed back to Mark"
    if not during and not awaits_research and field_value(task, "Looper Status").lower() in HANDED_OVER_STATUSES and last_bot and human <= last_bot:
        return "handed back to Mark"
    if attempted and attempted[:19] >= given[:19]:
        return "already tried"
    human_at, wake_at = parse_at(human), parse_at(listener_wake)
    if human_at and (now - human_at).total_seconds() < LISTENER_GRACE_S:
        return "just given to the bot: the listener has it"
    if wake_at and (now - wake_at).total_seconds() < LISTENER_RUN_S:
        return "the listener is working it"
    return ""


def order_queue(tasks: list) -> list:
    """Priority (High, Medium, Low, none), then due date (none last), then oldest."""
    return sorted(tasks, key=lambda t: (PRIORITY_ORDER.get(t.priority.strip().lower(), 3),
                                        t.due or "9999", t.created, t.asana_id))


OUTCOME_COMPLETE = "COMPLETE"
OUTCOME_BLOCKED = "BLOCKED"


def parse_outcome(output: str, local_id: str) -> str:
    """COMPLETE, BLOCKED or "" from a confined run's output: the last
    `<promise>{ID}_COMPLETE|BLOCKED</promise>` naming this task. A promise for
    another task (quoted from a comment, say) does not count."""
    found = re.findall(r"<promise>" + re.escape(local_id) + r"_(COMPLETE|BLOCKED)</promise>",
                       output or "")
    return found[-1] if found else ""


def looper_names(run_id: str, local_id: str) -> tuple[str, str]:
    """(worktree folder name, branch) for one task in one run. One branch per
    task: git checks a branch out in only one worktree, and tidy_worktree counts
    a branch's own commits to decide whether to keep it."""
    safe = re.sub(r"[^A-Za-z0-9._-]", "-", local_id)
    return f"looper-{run_id}-{safe}", f"looper/{run_id}/{safe}"


# ---------------------------------------------------------------------------
# Deadline calculation
# ---------------------------------------------------------------------------

def compute_deadline(
    reset_ts: float | None,
    for_deadline: datetime.datetime | None,
) -> datetime.datetime | None:
    """Earlier of the quota-reset time and a --for duration deadline. Either may be absent."""
    candidates = []
    if reset_ts:
        candidates.append(datetime.datetime.fromtimestamp(reset_ts))
    if for_deadline:
        candidates.append(for_deadline)
    return min(candidates) if candidates else None


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _read_state_files(state_dir: str) -> list:
    state_files = []
    for p in sorted(Path(state_dir).glob("studio-looper.*.local.md")):
        try:
            text = p.read_text()
            mtime = datetime.datetime.fromtimestamp(p.stat().st_mtime)
            state_files.append((str(p), text, mtime))
        except OSError:
            continue
    return state_files


def _cli_concurrency(target_prefix: str, state_dir: str = "/tmp/studio-looper") -> None:
    now = datetime.datetime.now()
    state_files = _read_state_files(state_dir)
    results = classify_concurrency(state_files, target_prefix, now)
    for r in results:
        if r.status == "STALE":
            print(f"STALE:{r.path}:{r.deadline}:{r.session}:{r.current_task}:{r.reason}")
        else:
            print(f"LIVE:{r.path}:{r.deadline}:{r.session}:{r.current_task}")

    # A positive all-clear, not silence. Silence is a weak signal: a session that
    # sees no output has three louder cues pointing the other way (the runner's
    # own lock file, its own `claude -p` process, and its own unterminated
    # "Session started" line in task-looper.log) and has in practice gone process
    # -hunting and refused to start against an empty queue. Say it outright.
    if not results:
        run_id = os.getenv("LOOPER_RUN_ID")
        suffix = f" — launched by runner {run_id}" if run_id else ""
        print(f"CLEAR:no other session targets {target_prefix}{suffix}")


def _cli_check_path(path: str) -> None:
    """Print LIVE, STALE, or MISSING for a single state file — used by the
    PreToolUse concurrency-guard hook (.claude/hooks/looper-concurrency-guard.sh) to
    mechanically verify a file before allowing it to be deleted."""
    p = Path(path)
    if not p.exists():
        print("MISSING")
        return
    now = datetime.datetime.now()
    text = p.read_text()
    mtime = datetime.datetime.fromtimestamp(p.stat().st_mtime)
    print(classify_single_file(str(p), text, mtime, now).status)


def _cli_live_tasks(target_prefix: str, state_dir: str = "/tmp/studio-looper") -> None:
    """Local IDs claimed as current_task by a LIVE session, one per line.

    Exists so callers never field-split the `concurrency` lines. SKILL.md Step 2
    used to do `concurrency | grep '^LIVE:' | cut -d: -f5`, but the deadline is an
    ISO timestamp whose own colons shift every later field — f5 landed on "00"
    instead of the task ID, so orphan recovery's live set was always wrong and
    could reset a genuinely in-flight task back to Queue.
    """
    now = datetime.datetime.now()
    for r in classify_concurrency(_read_state_files(state_dir), target_prefix, now):
        if r.status == "LIVE" and r.current_task:
            print(r.current_task)


def _cli_deadline(reset_ts: str, for_deadline: str) -> None:
    rt = float(reset_ts) if reset_ts else None
    fd = datetime.datetime.fromisoformat(for_deadline) if for_deadline else None
    result = compute_deadline(rt, fd)
    print(result.isoformat() if result else "")


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("usage: looper_logic.py {concurrency|live-tasks|deadline|check-path} ...",
              file=sys.stderr)
        sys.exit(2)

    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "concurrency":
        _cli_concurrency(*args)
    elif cmd == "live-tasks":
        _cli_live_tasks(*args)
    elif cmd == "check-path":
        _cli_check_path(*args)
    elif cmd == "deadline":
        _cli_deadline(*args)
    else:
        print(f"unknown command: {cmd}", file=sys.stderr)
        sys.exit(2)


# load_dotenv(studio/.env) puts the Hermes collectors' API key into this process.
# Inherited by `claude`, an API key outranks the claude.ai login, so every looper
# session was billed to API credits instead of Mark's Max plan. Found 2026-11-17
# when the webhook listener's first live run warned about it.
API_AUTH_VARS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")


def max_plan_env(environ, **extra) -> dict:
    """Environment for a `claude` session that must run on the Max login."""
    env = {k: v for k, v in environ.items() if k not in API_AUTH_VARS}
    env.update(extra)
    return env


def capped_deadline(deadline: datetime.datetime, now: datetime.datetime,
                    max_minutes: int | None) -> datetime.datetime:
    """The window deadline, brought forward to now + max_minutes when that is sooner.

    A short window (the lunch-hour run) must stop starting tasks when Mark is back
    at the keyboard, even though the quota window runs for hours longer. The cap
    only stops new iterations: a task already running finishes rather than being
    killed halfway.
    """
    if max_minutes is None:
        return deadline
    return min(deadline, now + datetime.timedelta(minutes=max_minutes))
