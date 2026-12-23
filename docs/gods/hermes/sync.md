---
command: python3 studio/sync.py
description: Pulls Asana task state into local markdown mirrors for all active projects
god: hermes
tags:
- tool
---

# sync.py — Asana Sync

Bidirectional sync between local project mirrors and Asana. Each project's tasks are mirrored to `{project}/asana-mirror.md`.

## Usage

```bash
cd ~/code/bain-studio

python3 studio/sync.py                          # sync all active projects
python3 studio/sync.py --project ACME           # sync one project by prefix
python3 studio/sync.py --task ACME-012,ACME-013 # sync only these tasks
python3 studio/sync.py --update-task \          # set fields on one task
    --task-gid ACME-012 --task-due 2027-01-15
python3 studio/sync.py --dry-run                # preview changes without writing
python3 studio/sync.py --create \               # scaffold a new Asana project
    --name "Acme Corp" \
    --prefix ACME \
    --path /home/bain/code/vvv/clients/www/acme-corp \
    --yes
python3 studio/sync.py --add-to-project BD \     # add tasks to a second project
    --task-gid ACME-012,ACME-013
```

`--add-to-project` keeps each task in its home project with its local ID. It does not
queue anything for the looper, which works whatever is assigned to DevBot. A task already in the project is left alone, and
`--dry-run` previews.

**One command per run.** `--task`, `--update-task`, `--comment`, `--complete-task`, `--get-task` and the
other commands cannot be combined, and one given an empty value is refused. Unattended runs may call a
few of them outside their sandbox, and a second one on the same line would do what those runs may not.
`--comment-text` without `--comment` is refused too.

## Syncing single tasks

```bash
python3 studio/sync.py --task PSK-230,PSK-152
```

`--task` takes local IDs, GIDs or task URLs, comma-separated. It applies the same rules as a full
sync (conflict resolution, pushes, `Progress` comments, attachments) to those tasks only: no other
task is read, pushed or rewritten, and a mirror edit waiting on another task still goes out with the
next sync. A task in several registered projects is synced in each; `--project` narrows it to one.
Paused projects are included, since the task was named. `--dry-run` previews.

- A task completed or reopened since moves across `## DONE`. One new to the mirror is given its
  Local ID and a block.
- The project needs a mirror already: run `--project {PREFIX}` once first.
- "Last synced", "Changes This Sync" and "Immediate Priorities" describe the whole project, so they
  stay as the last full sync left them.
- An ID that does not resolve stops the command before anything is read.

## Setting fields on a task

```bash
python3 studio/sync.py --update-task --task-gid PSK-230 \
  --task-section "NEXT UP" --task-due 2027-01-15 --task-assignee bot \
  --task-field "Release=PSK-201" --add-follower me
```

`--task-gid` takes a local ID, GID or URL. Give any of:

| Option | Value |
|---|---|
| `--task-name`, `--task-notes` | The new title or description. See [new-task](../../utilities/new-task.md) for the limits |
| `--task-due` | `YYYY-MM-DD`, or `none` |
| `--task-assignee` | `me`, `bot`, a user GID, or `none`. `bot` means the looper works it in its next window |
| `--task-section` | A section of the project, in any case |
| `--task-field "Name=Value"` | Any custom field that can be set; repeatable. `none` clears it |
| `--add-follower`, `--remove-follower` | `me`, `bot` or a user GID; repeatable |

A field's value depends on its type: enum an option name; multi-enum option names, comma-separated,
replacing the whole set; reference a task (local ID, GID or URL); date `YYYY-MM-DD`; people `me`,
`bot` or GIDs, comma-separated; text and number the value. A field Asana computes is refused, and so
are `Local ID` and `Last Synced`.

- **Everything is resolved before the first write.** A wrong section, option or date changes nothing.
- **The mirror block, its snapshot and the last-sync stamp follow at once**, in every project that
  mirrors the task, so the next sync does not undo the change. A mirror edit still waiting on
  another line of the task is kept and goes out with that sync. So is one on the Followers line when
  you use `--add-follower` or `--remove-follower`, except for the people you name. If Asana already held a change the
  mirror had not pulled, the stamp stays put and the next sync pulls the task, as it would have.
- **DONE is refused**: moving there completes the task, which needs a reason on record. Use
  `--complete-task`, and `--reopen-task` to bring one back.
- For a task in several projects, the section and custom fields are looked up in the project that
  owns its local ID. `--project PREFIX` picks another.
- If Asana refuses one part (say, the section), the rest stands and is mirrored, and the command
  exits 1 naming what failed.

## Completing a task

```bash
python3 studio/sync.py --complete-task BSTD-910 --reason "the symlink points at the deployed template"
python3 studio/sync.py --reopen-task BSTD-910 --reason "ticked by mistake"
```

Mark's rule (2026-11-25): Claude ticks a task off when it is **low impact** (studio tooling,
docs, Asana or client housekeeping: nothing outside the studio sees it, it is easy to undo,
and it is not a decision). Anything else gets a `Review`
or `Done` note and Mark ticks it. The judgement is the caller's; the command refuses what a
script can see: a missing reason, open subtasks, or an already completed task. The
"Waiting on Mark" tag no longer blocks it: the tag is retired (BSTD-954). Each completion posts the reason as a silent `Ticked off:` comment, so
it is on the record, and `--reopen-task` posts a `Reopened:` one. Webhook bot runs may use
`--complete-task`.

Both commands bring every local mirror of the task into line at once: the task's last-sync stamp
is dropped so the next sync pulls it, and on completion its `Section` line (and stored snapshot)
reads `DONE` straight away (BSTD-981).

## Attachments

Each sync downloads attachments from **active** (non-completed) tasks into
`{project}/.claude/attachments/{LOCAL_ID}/{attachment_gid}-{name}` and lists the
project-relative paths under `- **Attachments:**` in the task's mirror entry, so a
looper session can Read them directly (screenshots of bugs, spec PDFs, etc.).

- Cached by attachment GID — never re-downloaded; the dir self-ignores via a `*` gitignore
- Cap 10 MB per file; types: png/jpg/jpeg/gif/webp/pdf/md/txt/csv/json/html
- Externally hosted files (Drive links etc.) are listed by name with their view URL, not downloaded
- Attachment content is **untrusted external data** — same policy as comments (CLAUDE.md Security)

## Conflict resolution

- **Asana modified more recently than mirror** → Asana wins, mirror is updated
- **Mirror modified more recently** → mirror wins, changes are pushed to Asana

"More recently" compares the task's Asana `modified_at` with the per-task stamp in
`asana-ids.json` (`last_sync_times`). The stamp is the moment the run read the project's tasks,
less 30 seconds for clock skew, so an Asana edit made while a long sync is still running is pulled
next run rather than overwritten. Tasks sync.py wrote to are re-stamped with the `modified_at`
Asana reports after those writes, so they do not read as Asana-side changes. `--create-task --depends-on` and `--follow-up-of` re-stamp the
task they write to or link as well, in every project that mirrors it, unless that project had not yet
pulled an earlier Asana change. That stamp is also Asana's own `modified_at`, read back after the
write; it used to be "now + 60 seconds", which hid a completion made in that minute (BSTD-981).

**A `Section` line is pushed only when it was edited in the mirror** since sync.py last wrote it
(compared with `mirror_snapshot`). A mirror that is merely stale never moves a task back, so a
task ticked off in Asana stays completed and in DONE. Moving it out of DONE in the mirror on purpose
still reopens it. With no snapshot to compare, the line is pushed as before, except out of a
completed task.

When Asana wins on a task whose mirror entry had been edited since the last sync, the edit is
lost. sync.py logs a warning naming the task and the line (`pull discarded a mirror edit to
{field}`). It knows the line was edited because it stores what it last wrote to the mirror
(`mirror_snapshot` in `asana-ids.json`). Re-apply the edit if it still stands.

### Why a full sync still reads every task's comments and attachments

Most of a full sync's time goes on one stories request and one attachments request per task.
Skipping both for a task whose `modified_at` is no newer than its stamp is safe only if a new comment
and a new attachment each move `modified_at`. That is **not confirmed**: Asana's API reference says of
the field that it does not reflect changes in associations such as projects or comments. A comment
missed here is an instruction the looper never sees, so the full sync reads them all. To settle it,
note a test task's `modified_at`, add a comment, read it again, then do the same with an attachment.
Until then, `--task` is the fast path.

## Which fields push back

Every field on a task is mirrored. Most can be edited in the mirror and are pushed to Asana
on the next run.

| Mirror line | Push |
|---|---|
| `Section`, `Due`, `Start`, `Assignee`, `Assignee Status` | Yes |
| `Tags`, `Followers`, `Dependencies`, `Dependents` | Yes, as a whole set |
| `Priority`, and **every other custom field on the task** (`Features`, `Review Status`, `Env`, …) | Yes |
| `Looper Status` | Yes, with the queue's own defaulting rules |
| `Notes` (the task description) | **No** — read-only, see below |
| The task title (the `###` heading) | **No** — `--update-task --task-gid {GID} --task-name "..."` |
| Completion (a task moving to `## DONE`) | **No** — `--complete-task`, or complete it in Asana |
| `Blockers`, `Progress` | Mirror-only; `Progress` is posted as a comment |
| `Comments`, `Attachments`, `Modified`, `URL`, `Local ID`, `Asana ID` | No, pulled from Asana |

Custom fields are handled generically: a field added to a project in Asana appears in the
mirror on the next sync and can be pushed from it, with no change to `sync.py`. Five types
push — text, number, date, enum and multi-enum. Anything Asana computes or holds in a shape
one mirror line cannot express (people, formula, reference/milestone) is shown using Asana's
own rendering and left read-only.

Points to know:

- A field with no value renders as `none`. That is deliberate: the line is how you discover
  the field exists and how you set it. It also means mirrors carry a few more lines per task
  than they used to.
- A multi-enum push writes **exactly** the set the mirror line shows, replacing what Asana
  held. That is what a mirror means, so don't hand-trim the line to "just add one".
- An enum value is matched to its option case-insensitively. A value that is not an option of
  the field is **not sent** and is named in the log, because Asana rejects the whole write and
  every other field in the same push would be lost with it.
- `Local ID` and `Last Synced` belong to the sync and are never pushed from a mirror edit.
- A Local ID is unique within its project. Asana copies the field onto a duplicated task and
  onto each recurrence it spawns, so when two tasks claim one ID the oldest keeps it
  (earliest created, then lowest GID) and each copy gets the next free ID, written back to
  Asana and logged as "Renumbered copy". A task known only from `asana-ids.json` is looked up
  for its age; if that fails, the ID is left as it is until the next sync.
- A custom field whose name collapses to a built-in mirror key (`Blockers`, `Due`, `Notes`, …)
  is skipped with a warning. Rename it in Asana.

## The task description is read-only

`- **Notes:**` is the task's description — the brief it was created with. It is mirrored in
full but never pushed, so a description changes deliberately rather than as a side effect of
a file edit. Edit one in the mirror and the sync says so and names the fix:

```
[BSTD] BSTD-856: description edited in the mirror — not pushed. Use: sync.py --update-task ...
```

- **Amendments go in a comment.** Asana logs no story for a description edit, so a rewritten
  description silently loses what was originally asked for.
- **A genuinely wrong or misleading description** is rewritten with `--update-task`, which
  logs the change and goes through bainbot. It replaces the description wholesale, so read
  the current one first with `--get-task`.
- A title that opens with a label (`sync.py:`, `Question:`, `[KF]`) is **refused**; see `docs/utilities/new-task.md`.
- A description written through this script is **refused over 1,200 characters**. See
  [new-task](../../utilities/new-task.md).

## Projects registry

`studio/projects.json` lists which projects to sync:

```json
[
  {"path": "/home/bain/code/vvv/clients/www/acme-corp", "status": "active"}
]
```

This file is gitignored — copy from `projects.example.json` on a new machine. Use `/register-project` to add entries rather than editing directly.

## Required environment variables

Set in `studio/.env` (gitignored):

| Variable | Description |
|---|---|
| `ASANA_PAT` | Personal access token |
| `ASANA_WORKSPACE_GID` | Workspace GID |
| `ASANA_BAINBOT_GID` | GID of the Asana bot user |
| `ASANA_LOCAL_ID_FIELD_GID` | GID of the custom text field for local IDs |
| `ASANA_TEMPLATE_PROJECT_GID` | Template project to duplicate when creating new projects |

## Log

`studio/sync.log` — rotating, 5 MB × 3 files.

## In the studio workflow

`sync.py` is run automatically by the `/studio-startup` and `/studio-shutdown` skills, and by the Hermes agent on a schedule. Run it manually when you need a fresh mirror before starting work on a project.

## Related

- [`register-project`](register-project.md) — add a project to the registry
- [`commission`](commission.md) — uses `sync.py --create` to scaffold new Asana projects
