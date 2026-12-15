---
tags: [utility, claude, time, reporting]
command: studio/scripts/project-log
invoke: /end-session, or by hand
description: One entry per Claude session in a per-project log - what was done, how much of Mark's attention it took, and how long it would have taken without Claude
---

# project-log

A record kept apart from Asana (tasks) and Harvest (hours). It feeds the monthly report, and the
monthly comparison with Harvest that sets time budgets and prices.

`/end-session` writes the entry. Claude supplies the description and the estimate; the script
measures the rest from Claude Code's transcripts, so nothing runs while a session is open.

```bash
project-log timings                 # this session so far today
project-log add --title "admin session: client emails" \
  --estimate 1.5 2.25 3 --body entry.md
project-log missing --days 7        # sessions that ended without an entry
project-log path --prefix TSTY
```

`timings` and `add` take `--session ID`, `--date YYYY-MM-DD`, and `--from` / `--until HH:MM` to leave
out work that belonged to another project.

## What is measured

| Measure | How |
|---|---|
| Session length | First message to last activity, less any wait for Mark of over 5 minutes. A long run by Claude is not a break. |
| Attention | For each message Mark sends: the time since Claude's last output in that session, or Mark's last message in any session if later. At most 5 minutes a message. |
| Attention level | High at half the session length or more, Medium at a fifth, Low below that. |
| Time without Claude | Claude's estimate, as a range. Not measured, and never entered in Harvest. |

Attention is worked out on one timeline across every `~/.claude*` account and every project, so it
can be added up across parallel sessions. Session lengths overlap and cannot. It shows when Mark
typed, not what he was looking at, and misses work done away from the sessions.

## Where the log is

- **Client projects:** `Admin/Hours/project-log.md` under the `DROPBOX_FOLDER` in the project's
  `CLAUDE.md`.
- **Everything else:** `$STUDIO_CONTENT_DIR/projects/{prefix}-project-log.md`.

Never in a repo. The first entry creates the file.

## Editing by hand

Edit the text freely, and fill in the **Harvest** and **Notes** cells of the monthly summary: they
are kept. The other cells are rebuilt from the hidden `project-log` comment under each heading, so
to change an estimate, change `likely=` there too. Running `add` again for the same session and day
replaces that entry, hand edits included.

`missing` ignores sessions Mark sent nothing to (looper and scheduled runs), projects that have no
log yet, and anything before a project's first entry.
