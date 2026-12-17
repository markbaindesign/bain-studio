---
tags: [skill, tool]
god: hermes
invoke: /studio-looper
description: Works every task assigned to DevBot, in any studio project, and has completed work reviewed and merged, or hands it to Mark
---

# studio-looper

Works the tasks assigned to DevBot, whichever project they are in. **Assigning a task to DevBot is
the whole instruction**: it needs no second project and no status. In the studio's own
repos completed work is reviewed, tested and merged without Mark ([auto-review](auto-review.md)).
Everywhere else it comes back as a `Review:` note, and he approves before marking it done.

| How the task reaches the bot | When it starts |
|---|---|
| Mark or PmBot assigns it in Asana, or comments on it | within minutes, by the [webhook listener](asana-webhook.md); the looper takes it if the listener never answers |
| A session gives it over (`sync.py --create-task --task-assignee bot`) | the next looper window |

## Invoke

```bash
/studio-looper                    # start a window now (launches the runner)
/studio-looper --for 2h           # start no new task after 2 hours
/studio-looper --use 10%          # stop once 10 more points of the 5-hour quota are used
/studio-looper --at 20:00         # the runner sleeps until 20:00, then runs a window
/studio-looper --dry-run          # show the queue, launch nothing
/studio-looper --health-check     # verify the chain, touch nothing
/studio-looper --test             # the sandbox SLT queue instead of SL
```

The skill is a trigger: it checks for a competing run, shows the queue and launches
`studio/scripts/looper_runner.py` in the background. The runner does the work, and is what cron
runs nightly:

```bash
python3 studio/scripts/looper_runner.py --now [--target SLT] [--until ISO] [--stop-at-pct N]
python3 studio/scripts/looper_runner.py --at 02:00
python3 studio/scripts/looper_runner.py --list   # the queue, and why other bot tasks are left out
```

Must be invoked from `/media/data/dev/bain-studio`.

## Scheduled windows

Cron runs the queue headless through `studio/scripts/looper_runner.py`, from the ops worktree:

| Window | Cron | Length |
|---|---|---|
| Nightly | `0 2 * * *` `looper_runner.py --now` | until the queue drains or the quota window ends |
| Lunch hour | `0 15 * * 1-5` `looper_runner.py --now --minutes 60` | one hour, weekdays, while Mark is away from the keyboard |

`--minutes N` stops the runner starting a new task N minutes after the window opens. A task
already running finishes rather than being killed halfway, so a window can overrun by one
task. Both windows run on the Max login (`max_plan_env`), never the API key.

## How it works

1. The runner reads every open task assigned to DevBot from Asana and drops the ones that are not
   its turn (next section).
2. It takes the top one: Priority, then due date, then oldest. The queue is read again before each
   task, so unassigning one during a window takes it out.
3. It has the task [sorted](#who-does-the-task). The coding bot's work goes on below; research goes to
   the [research agent](bot-research.md), in the same window and under the same limits.
4. It resolves the task's home project through the registry, makes a git
   worktree for it outside the project, and starts a **confined** `claude -p` session there
   (below). The session does the work, commits code once on the task's branch, hands over any
   document ([below](#documents)), and leaves **one** `@mark` note: `Review:` or `Blocked:`.
5. The runner records the task as tried and, where the project has the field, sets Looper Status to
   **Review** or **Blocked**. The task stays assigned to
   DevBot (since 2026-11-25): the `@mark` note and the "Waiting on Mark" tag reach Mark, and his
   reply wakes the bot, which continues on the looper branch the note named. The task is never
   marked done by the runner.
6. Next task, until the queue is empty, the deadline or usage cap is reached, or a session stops
   at the Max usage limit.
7. Mark reviews tasks in Review and marks them done himself.

### Who does the task

Before any work starts, `studio/bot_sorting.py` asks a short session who should do the task. The
listener and the nightly sweep go through the same step.

| Sorted as | What it covers | What happens |
|---|---|---|
| Coding bot | code, documents written from files it can read (an audit, page text), and questions or corrections about its own work | it starts, as before |
| Research | anything that needs the web | the [research agent](bot-research.md) does it in the looper's windows. Sorted by the listener, it gets one silent note saying so |
| Mark | money, client emails, decisions, live sites and hosting, design | a `Blocked:` note with the reason, and the task is assigned to him |
| Unclear | it cannot tell who, and one answer would settle it | one question in a `Blocked:` note; his comment sorts it |

- **It also records** whether the result is code, a document or both, which the coding session is told,
  and whether the public will read it, which calls the [copywriter](#text-for-the-public).
- **The session has no tools** and an empty folder. It reads the title, description and comments and
  nothing else, on the project's own Claude account.
- **Remembered** in `$XDG_STATE_HOME/bain-studio/looper/sorted.json`, and sorted again only when Mark or
  PmBot comments. Editing the description does not sort it again.
- **Mark assigning a task back to the bot without a comment is an answer too:** the bot then works it.
  It still cannot send, pay or deploy anything. Anyone else assigning it back gets it returned to him.
- **It asks once.** When the thread is still unclear after his answer, the coding bot takes it and can
  ask a question of its own.
- **A sort that fails** (no whole answer, a timeout, Asana out of reach) starts nothing and records
  nothing, and the next window tries again. One that failed in the listener is left for the looper.
- A mention of the bot on a task somebody else has is only a question, so it is answered unsorted.
- Output in `~/logs/studio-looper-sort-*.log`, verdicts in `task-looper.log` and `webhook.log`
  (`SORTED`). `BOT_SORTING_MODEL` in `studio/.env` picks the model (Opus).

### Which assigned tasks are left out

| Left out | Until |
|---|---|
| Handed back: a `Review:`, `Blocked:`, `Done:` or `Answer:` note, or any bot comment mentioning Mark, PmBot's included | Mark or PmBot comments, or it is assigned to the bot again |
| Already tried by the looper | the same |
| Tagged "Waiting on Mark" or `no-ai` | the tag goes |
| Waiting on an open dependency | that task is completed |
| In DONE or SOMEDAY/MAYBE | it is moved |
| Given to the bot by Mark in the last 15 minutes, woken by the listener in the last 90, or waiting for a free slot with it | the listener has had its turn |
| Assigned by anyone but Mark, PmBot or the bot, with no comment from Mark or PmBot since | Mark or PmBot comments or assigns it |
| Not in a registered project, or a subtask with no project | never |

A task in a registered project with no repository of its own gets a `Blocked:` note saying so.

**Backlog limit.** Over 40 ready tasks (`LOOPER_MAX_QUEUE` in `studio/.env`), the window starts no
more, whether they were there at the start or arrived during it, and notifies at high priority.

**State.** `$XDG_STATE_HOME/bain-studio/looper/attempts.json` holds each task's last start and whether
it finished. A run that died is taken again once; after a second, the task gets a `Blocked:` note.

**Beside the listener.** The two never work one task at once. The listener writes the tasks waiting
for a free slot to `pending.json` in its state folder, and the looper leaves them alone. While the
looper works a task, the listener holds anything new on it until the run ends, then answers it. With
the listener down, the looper takes such a comment in its next window.

The note's template, the `@mark` mention that reaches his filtered inbox, and the
one-task-one-comment rule are in [asana-comments](asana-comments.md).

## Review and merge

In the studio's own repos, finished work gets no `Review:` note. A separate session reviews it, the
tests run, and it merges into `develop`: see [auto-review](auto-review.md). Everywhere else it goes to
Mark as before.

## Worktrees and confinement

Since BSTD-893 every task runs in a worktree of its own and the project's checkout is never
switched or written to. Before, the session switched the project's own checkout to the looper
branch and back: Mark's uncommitted work rode along, overlap was caught only by an instruction,
a failed switch-back left the folder on the looper branch, and the session ran with
`--dangerously-skip-permissions`.

| | |
|---|---|
| Worktree | `~/.local/share/bain-bot-worktrees/{PREFIX}/looper-{run}-{TASK}` |
| Branch | `looper/{run}/{TASK}` from `develop` (else `main`). One per task: git checks a branch out in one worktree only. |
| Session | `bot_worktree.confined_argv`, shared with the webhook runs (ADR 025): `--restricted`, `Edit` only inside the worktree and denied in the checkout, git limited to status/diff/log/show/add/commit, `sync.py --get-task`/`--comment`, no network, no outward tools, credential files unreadable |
| Documents | `{worktree}--documents`, writable; emptied into Dropbox by the runner when the session ends |
| Read-only | the studio's `docs/` (ADRs), the registry, the project's `DROPBOX_FOLDER` |
| Sandbox | SLT tasks work in `studio/looper-test/` inside a worktree of the studio repo; SL-native tasks have no repo and are blocked |
| Account | the project's `.envrc` `CLAUDE_CONFIG_DIR`, so a client on its own Claude account is billed there (ADR 017) |
| No commits | worktree and branch removed |
| Commits | kept for review; in a repo with the commit guard installed, checked against the client-data denylist (runs commit with hooks off); a hit notifies at high priority |
| No result | the runner blocks the task with its own note naming the run log |

A session can run `python3`, `pytest` and the project's `BOT_TEST_COMMAND`, in the same OS sandbox as
a listener run: no network, no credentials, writes only inside its worktree. `sandbox_probe.py
--looper` tests that for real. Where the sandbox cannot start, the session cannot run code and is told
so. It cannot run a build, PHP or WordPress. Those come back as a `Blocked:` or a `Gaps:` line rather
than a failure.

A repo that already has a `looper/{run}` branch from an older run cannot also hold
`looper/{run}/{TASK}` (git refs are paths). Run ids are minute stamps, so this only bites a
re-run within the same minute as an old-style run.

The task prompt is `TASK_PROMPT` in `looper_runner.py`. It carries what used to be the skill's
Step 4: the duplicate-work guard, the documented-answer gate, the note format.

## Documents

Only code is committed (ADR 027). Page text, research, audits and reports are documents, and a
session cannot write to Dropbox. So it leaves them in a folder beside its worktree, with its comment
in `note.txt`, and when it ends `studio/bot_documents.py` saves each one as a new file:

```
{project's DROPBOX_FOLDER}/Bot drafts/2026-12-17-BD-211-hidden-income-page.html
```

- **Never over an existing file.** A revision of the same document for the same task is saved beside
  the old one as `-v2`, `-v3`. Nothing in Dropbox is changed or deleted.
- **The note is posted after the save**, with the real path in `Where:`. One note per task, also when
  it produced code too. In a repo whose work merges by itself the code is reviewed and merged as
  usual, but the task stays open: ticking it off is Mark's approval of the document.
- **Plain documents only:** the types in `TYPES`, at most 20 files of 20 MB, no links, no subfolders.
  The save runs outside the sandbox, and a link to a key file must not end up in a synced folder.
- **When it cannot save** (no `DROPBOX_FOLDER` in the project's `CLAUDE.md`, a refused file, a write
  error) the note says `Blocked:` and the document stays in its folder, which the note names. Code in
  the same task is still reviewed and merged. A
  session that ended without a result has nothing saved, since it may be half a document.

### Text for the public

When a client or the public will read what a task produces, in a document or in the code, the
copywriter edits it. [Sorting](#who-does-the-task) decides that, and the **Public text** tag on a task
says so whatever sorting thinks. After the coding session, and before the save, the review and the note,
`studio/bot_copywriter.py` starts a second session with the copywriter's instructions
(`.claude/agents/copywriter.md`).

- **It works on copies** in a folder of its own: the texts, `brand-voice.md` and `word-choice.md`. It
  has file tools only, and sees no repo, Dropbox or task. The edited copies are taken back only when
  it finished, all or none. Page text in the code gets a commit of its own on the task's branch.
- **What it edits:** documents as `.md`, `.txt` or `.html`, and files of the kinds in `CODE_TYPES`
  that this session committed, in the project or a factory product's repo, without `docs/`, tests,
  changelogs and the like. CSV, JSON, SVG and PDF documents are not opened, and the note says so.
- **The note** says whether the text was edited and lists up to three claims to check. If the step
  fails (no voice document, time or usage limit, a spoiled file) the text goes on as it was and the
  note says it has not been edited. The report of every change is in `~/logs/studio-looper-copy-*.log`.
- **The task stays open** for Mark, also where code merges by itself.
- A fix the reviewer asks for afterwards is not edited again.

`ASANA_PUBLIC_TEXT_TAG` in `studio/.env` renames the tag.

When you write a task whose result is a document, its "Where" never names a path in a repo.

## Looper Status field values

| Value | Meaning |
|---|---|
| Queue | Stopped at the usage limit; the next window takes it again |
| In Progress | BainBot is currently working this |
| Blocked | Blocker found; waiting on Mark |
| Review | Work done; Mark to review and close |
| Done | Mark confirmed; task complete |

The field shows people where a task stands; it does not put a task in the queue. Most projects do not
have it, and the runner skips it there. `sync.set_looper_status` writes it straight to the task and
checks Asana's reply, without a project sync.

## Documented-answer gate

Before blocking a task on a question, the looper must look for the answer in the task (notes,
comments, linked tasks), the project's CLAUDE.md and ADRs, the studio/dev-root/global CLAUDE.md
files, and the studio ADRs. Standing answers such as "where does research output go" (Dropbox,
never the repo) and "what format" (markdown) are spelled out in the skill. Title-only tasks with
one clearly most likely reading get worked, with what was built named plainly in the review
note's first line so a wrong reading is obvious at a glance. A blocker
that survives must say what was checked and ask one specific question.

Added 2026-09-17 after a run blocked six tasks on questions CLAUDE.md already answered.

## Linked Asana tasks

The looper works from local mirrors, but it is not limited to them. When a task links to another
Asana task, the looper reads it with:

```bash
python3 studio/sync.py --get-task <url|gid|LOCAL-ID>
```

Read-only, via bainbot. Accepts a task URL, a bare GID, or a local ID (resolved through every
registered project's `asana-ids.json`, including paused and archived ones). Prints the task's
local ID, completion state, projects, Looper Status, notes and all comments (bainbot's included).
Exits non-zero with a specific error if the reference can't be resolved or Asana refuses it
(404/403 usually means bainbot isn't a member of that project).

Before this existed (SL-133) the looper blocked every task that pointed at another task.

## State file

> The runner writes no state file and never launches this skill. What follows describes the
> interactive concurrency guard, which still reads state files left by older builds; the runner's
> per-queue lock (`/tmp/studio-looper/runner.lock`, `runner-SLT.lock`) is the live signal.

`/tmp/studio-looper/studio-looper.{session_id}.local.md` — **session-scoped**, named
from `$CLAUDE_CODE_SESSION_ID` at creation time (Step 3 of the skill). Written by the skill,
read and advanced by the hook. Queue entries are bare task IDs (`MCF-007`, `NORE-029`). The hook
resolves project paths at runtime via `studio/projects.json`.

State moved out of `.claude/` on 2026-07-18: Claude Code hard-prompts on any write to the
project root's `.claude/` directory ("sensitive file"), regardless of allow rules or permission
mode, which broke unattended runs. `/tmp` writes never prompt. Loss of state on reboot is
acceptable — a rebooted machine has no live loop to resume, and the concurrency guard treats a
missing file as no conflict. The hook auto-migrates any old-location state file it finds.

Session-scoping exists because two Claude Code sessions can share the same working directory
(e.g. one interactive, one headless `--dangerously-skip-permissions` run). Before the fix, both
wrote to the same fixed filename (`.claude/studio-looper.local.md`), and whichever session's Stop
hook fired first "claimed" it via a `session_id: __pending__` race — silently hijacking the queue
from whichever session actually started it. Naming the file after the session that created it
removes the race entirely: each session's hook only ever reads/writes its own file.

A **concurrency guard** (Step 1a) additionally refuses to start a second live run against the
same `target_prefix` even under this scheme — it globs `/tmp/studio-looper/studio-looper.*.local.md`,
and if it finds another file targeting the same queue with a still-future deadline AND recent
activity (touched within 15 minutes), it stops and reports rather than proceeding. Stale files
(deadline passed, or 15+ minutes inactive, task never advanced past Queue) are auto-cleaned
without confirmation.

When nothing competes, the guard prints a positive `CLEAR:no other session targets {PREFIX}` line
rather than staying silent, and names the runner (`— launched by runner {id}`) when
`LOOPER_RUN_ID` is set in the environment. Silence turned out to be too weak a signal: on
2026-11-05 a headless iteration read empty output as "the guard is broken", went looking at
processes, found `looper_runner.py` holding `/tmp/studio-looper/runner.lock` along with its own
`claude -p /studio-looper` child, concluded a rival run was already working the queue, and refused
to start. The nightly window ended after 1 of 6 tasks. Nothing was actually wrong — the runner
holds that lock for the whole window by design and had launched the very session that then read it
as a competitor.

Step 1a is therefore explicit that `looper_logic.py concurrency` is the **only** concurrency
signal. A session must not weigh `ps`, `pgrep`, `runner.lock`, or `Session started` lines in
`~/logs/task-looper.log`, because under the runner every one of those shows the session its own
run. The model was left on `haiku` — chosen deliberately on cost in commit `7aef8e1` ("looper runs on
cheapest model with advisor escalation ladder"), and recorded in ADR-009's invocation. Note that
haiku had in fact been told the right thing: Step 1a already said "no output — no conflict, proceed
normally", and it did the opposite. (Moved to Opus on 2026-11-18, once runs billed to the Max
plan rather than API credits; see ADR 009.) This is being treated as a signal problem first because a
positive `CLEAR` line is cheaper than a nightly model upgrade and the same iteration completed its
code task correctly. If it misjudges again after this change, move the runner to sonnet.

Note where each piece runs from. Cron invokes `looper_runner.py` out of the ops worktree
(`/home/bain/ops/bain-studio`), but `_resolve_studio()` resolves `STUDIO` to the **dev** checkout:
the mirrors and `sync.py` it drives live there. The runner imports `looper_logic` and
`bot_worktree` relative to `__file__`, so its code, the task prompt and the confinement rules all
come from the ops deploy and change only with `ops-deploy.sh`.

The runner also distinguishes an early stop from a drained queue. At window end it reads the queue again and names any tasks left, with the reason the window stopped.

The old "one unavoidable prompt per session" limitation is gone: it was caused by the state file
living under `.claude/`, which Claude Code treats as sensitive and always prompts on. With state
in `/tmp` and correctly-written allow rules (`Edit(**)` globs, `//`-prefixed absolute paths),
interactive runs are fully prompt-free.

## Test mode

`/studio-looper --test` runs the entire pipeline against a sandbox Asana project (prefix `SLT`)
instead of the real `SL` queue, routing to `studio/looper-test/` instead
of `studio/looper/`. Use it to safely test skill/hook changes, headless invocation, or the
concurrency guard without any risk to the real queue or a client repo. Setup is documented in
`studio/looper-test/CLAUDE.md` — it needs a one-time manual step from Mark (adding bainbot as a
member and attaching the shared **Looper Status** field), since Asana project membership changes
require human OAuth, not the bainbot PAT.

## Stop hook

`~/.claude/hooks/studio-task-looper-stop-hook.sh` re-injected the next task into an interactive
session from its state file. Nothing writes one any more, so it no longer fires for the looper.

## Mirror location

`asana-mirror.md` and `asana-ids.json` live at each project's **root**, not `.claude/` — moved
2026-07-22 for the same reason the state file moved to `/tmp`: Claude Code hard-prompts on any
Edit/Write inside `.claude/`, and the looper edits the target mirror on every task it works
(Looper Status, Progress). A mirror under `.claude/` meant at least one blocking prompt per task,
fatal for unattended runs. See [ADR 011](../adr/011-mirrors-at-project-root.md). Symlinks were
left at the old `.claude/asana-mirror.md` / `.claude/asana-ids.json` paths for anything not yet
updated — read/write the root path, never the symlink.

## Evals and tests

Two layers, in `studio/scripts/looper_logic.py`:

- **Unit tests** — `studio/tests/test_looper_logic.py` (pytest, part of the normal suite, free).
  Cover the concurrency guard's LIVE/STALE classification, which
  assigned tasks are worked and in what order, and deadline calculation — logic that used to be duplicated as
  inline Python heredocs inside SKILL.md and was never tested. SKILL.md's Step 1a
  calls this module via CLI (`python3 studio/scripts/looper_logic.py concurrency`)
  instead of re-embedding the logic, so the doc and the tested code can't drift apart.
- **Behavioral evals** — `studio/evals/studio_looper/run_evals.py`. Invoke the actual skill
  headless against the `SLT` sandbox to check an agent reading SKILL.md really behaves the way it's
  documented to, not just that the extracted functions are correct in isolation. Costs real tokens
  and touches real SLT Asana data — never run automatically, never part of CI. See
  `studio/evals/studio_looper/README.md`.

These evals caught a real bug on first use: `parse_state_frontmatter`'s field regex used `\s*`
between key and value, which matches newlines — on the common case of an empty field followed by
another key (`stop_at_pct:\ntarget_prefix: SL`), it silently swallowed the next line into the
current key's value, corrupting `target_prefix` and making the concurrency guard blind to real
conflicts. Fixed to `[ \t]*` (same line only); covered by a regression test.

## Local ID handling

Tasks multi-homed into Studio Looper keep their original project ID (e.g. MCF-007) via the
workspace-level Local ID custom field. sync.py's `PRESERVE_FOREIGN_IDS: true` flag in
`studio/looper/CLAUDE.md` prevents re-homing them to SL-NNN IDs.

## Setup (one-time)

1. Create "Studio Looper" project in Asana with sections: Queue, In Progress, Blocked, Review, Done
2. Add bainbot as a project member
3. Copy the project GID into `studio/looper/CLAUDE.md` (replace the placeholder)
4. `python3 studio/sync.py --setup --project SL`
5. Assign a task to DevBot and run `/studio-looper`

## Per-project looper

`/task-looper` is **deprecated** (ADR 009) — its SKILL.md is a redirect stub. For a
targeted single-project run, assign only that project's tasks to DevBot.

## Source files

- `studio/looper/CLAUDE.md` — project config (GID, prefix, preserve flag)
- `.claude/skills/studio-looper/SKILL.md` — skill definition (a trigger for the runner)
- `studio/scripts/looper_runner.py` — the runner: queue, worktree, confined session, status
- `studio/bot_worktree.py` — worktrees and the confined command line, shared with the webhook
- `studio/bot_research.py` — research tasks, see [bot-research](bot-research.md)
- `studio/bot_sorting.py` — who does a task, shared with the webhook
- `studio/bot_copywriter.py` — the copywriter's pass over public text, shared with the webhook
- `studio/bot_documents.py` — the documents a session hands over, shared with the webhook
- `studio/scripts/looper_logic.py` — which tasks are worked, outcome parsing (unit-tested)
- `studio/tests/test_looper_runner.py` — temp-repo tests with a fake `claude`
- `studio/sync.py` — `preserve_foreign_ids` flag in ProjectConfig

## See also

- [task-looper](../gods/hermes/task-looper.md) — per-project predecessor, deprecated (ADR 009)
- [Hermes](../gods/hermes/) — session orchestration
