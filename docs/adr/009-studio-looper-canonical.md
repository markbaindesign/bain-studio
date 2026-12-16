# ADR 009 — studio-looper is the canonical looper; task-looper deprecated

**Date:** 2026-07-22
**Status:** Accepted
**Supersedes:** ADR 008. ADR 007 (logging) is inherited unchanged.

## Decision

The studio runs **one** looper: `studio-looper`, working the cross-project **Studio Looper**
Asana project (SL) via the workspace-level **Looper Status** enum field. The per-project
`task-looper` skill is deprecated - its SKILL.md is now a redirect stub and it must not be
used to work tasks.

## Architecture (as built, 2026-07)

- **Queue:** tasks from any studio project are multi-homed into SL by Mark. sync.py preserves
  foreign Local IDs (`PRESERVE_FOREIGN_IDS`), so the looper routes each task to its home
  project directory by prefix. Tasks with no Looper Status default to Queue on next sync.
- **Statuses:** Queue → In Progress → Review | Blocked. The looper never marks a task done;
  Review and Done are Mark's. Blocked reassigns to Mark with a comment.
- **Driver:** `studio/scripts/looper_runner.py` ralph-loops
  `claude --dangerously-skip-permissions --model haiku -p '/studio-looper --yes'` until the
  queue is empty, no progress is made, or the quota window ends. The runner (not a stop hook)
  owns the iteration loop because `-p` mode exits after one result regardless of hook block
  decisions. A nightly cron window runs at 02:00; an empty queue is detected after pre-sync
  and skips the claude session entirely.
- **Git:** all work lands on a local `looper/{LOOPER_RUN_ID}` branch, one commit per task,
  base branch restored afterwards. **Never pushed, never merged** - review and merge are
  Mark's decisions at the Review gate. This supersedes ADR 008 (git flow feature branch,
  push, PR), whose flow produced unreviewed pushes to shared branches.
- **State:** session-scoped state files in `/tmp/studio-looper/`, disposable - the queue
  always rebuilds from Looper Status. A concurrency guard refuses a second live run against
  the same queue.
- **Logging:** ADR 007 conventions carried over verbatim - `~/logs/task-looper.log`
  (name kept for log continuity), sync.log line format, `[PREFIX]` tags.

## Context

task-looper (June 2026) proved the loop concept per-project but split the studio's attention:
two skills, two queue semantics, and **conflicting git rules** - ADR 008 said "push the
feature branch and raise a PR" while studio-looper's hardening (session-scoped state,
re-stamp gate, no-push enforcement hook, run review branch) settled on local-only branches.
Both rulebooks stayed live, and on 2026-07-22 a manually launched looper run pushed
`develop` directly - the old behaviour surfacing through the deprecated path.

## Known gap (closed 2026-07-22)

The no-git-push PreToolUse hook was originally armed only by `LOOPER_RUN_ID`, which the
runner sets - a manually launched `/studio-looper` ran **without** push enforcement and
relied on the skill text alone, which is how the 2026-07-22 `pushed develop` violation
happened. The hook (now versioned at `.claude/hooks/looper-no-push.sh`, symlinked into
`~/.claude/hooks/`) additionally arms when the calling session owns a looper state file
in `/tmp/studio-looper/` - written at Step 3 of every looper run, manual or scheduled -
so all looper sessions are enforced and interactive sessions remain unaffected.

**2026-11-18:** the runner now starts `--model opus` (`LOOPER_MODEL` overrides it). Haiku was
chosen on API cost; since 2.3.0 looper runs bill to the Max plan, so that reason is gone, and the
haiku run that misread a live concurrency state (2026-07-22) was the cost of keeping it.

**2026-11-19 (BSTD-893): each task in its own worktree, confined.** The runner no longer launches
`claude --dangerously-skip-permissions -p '/studio-looper --yes'` in the studio checkout. It drives
the queue itself: per task it resolves the home project through the registry, makes a git worktree
outside the project on `looper/{run}/{TASK}` (one branch per task, since git checks a branch out in
one worktree only), and starts a `claude -p` session confined exactly like a webhook run (ADR 025,
`studio/bot_worktree.py`): `--restricted`, edits only in the worktree, every edit in the checkout
denied. The session posts its own note through `sync.py --comment`; the runner moves Looper Status.
A worktree with no commits is removed; one with commits is kept and checked against the
client-data denylist. The project's checkout is never switched or written to, so Mark's
uncommitted work can no longer reach a looper commit, and a failed switch-back can no longer
strand his folder on a looper branch. `/studio-looper` becomes a trigger for the runner and never
works a task in its own session. This supersedes the **Driver** and **Git** bullets above (the
branch is now per task, and nothing is checked out in the project) and makes the stop hook and
the state file's role in driving the loop obsolete.

**2026-12-16 (BSTD-959): the queue is whatever is assigned to the bot.** Mark's decision. Tasks
assigned to DevBot were never worked: the looper read only the SL project, and a task had to be
added to it by hand. Sessions also assigned every new task to the bot by default, so 663 open tasks
sat with it, and an assignment meant nothing. Now:

- The runner reads DevBot's open tasks from Asana, in every registered project. No second project,
  and no status to set. This supersedes the **Queue** bullet above. SL still exists, but being in it
  has no effect.
- A task is worked when nothing has been handed back since it was last given to the bot. It is given
  by an assignment from Mark, PmBot or the bot itself (a session handing it over), or by a comment
  from Mark or PmBot. An assignment or comment by anyone else, a client included, starts nothing,
  and a comment made before such an assignment does not vouch for it.
- The listener and the looper never work one task at once: each can see what the other holds.
- What the looper has tried is kept in `$XDG_STATE_HOME/bain-studio/looper/attempts.json`. Looper
  Status cannot hold it: 595 of the 663 tasks were in projects without the field.
- Looper Status is for people to read. The runner writes it straight to the task and checks Asana's
  reply. Through the mirror it was lost whenever the task had changed in Asana shortly before, by the
  session's comment or the runner's own previous write: the sync took Asana's copy as newer, and the
  task was worked again in the next window.
- `sync.py --create-task` leaves a task unassigned unless told otherwise; `--task-assignee bot` gives
  it to the bot on purpose.
- More than 40 ready tasks (`LOOPER_MAX_QUEUE`) starts none and notifies Mark: that is a backlog
  assigned in bulk, not 40 requests.

**2026-12-16 (BSTD-963): the studio's own code merges without Mark.** His decision: his reviews were
the bottleneck. A separate session reviews the looper's finished work, the suite runs on the merged
result, and a script merges it into `develop` and ticks the task off.

- The reviewer never sees the coder's reasoning and runs on another model. It can only read.
- The script decides, not the reviewer's words: its checks default to asking Mark.
- A bot's change to its own limits always goes to him, reviewed and tested.
- No pull requests: he works alone, and they would be one more inbox.
- Nothing is pushed or released. The looper and listener run from the ops checkout, so a merge
  reaches them only at a release. `sync.py` and the hooks are used from the development checkout, so a
  merge reaches those at once.

How it works: [auto-review](../utilities/auto-review.md).

## Consequences

- One queue, one set of rules, one place to harden.
- `/task-looper` still resolves but only redirects - muscle memory gets a pointer, not a run.
- Per-project targeted runs are expressed by assigning only that project's tasks to the bot,
  not by a separate skill.
