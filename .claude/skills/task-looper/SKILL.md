---
name: task-looper
description: "DEPRECATED, superseded by /studio-looper (ADR 009). Do not start a run; redirect to /studio-looper."
allowed-tools:
  - Read
---

# task-looper — DEPRECATED

This skill is retired. The studio has one looper: **studio-looper** (see ADR 009).

Do not run the old per-project loop. Instead:

1. Tell the user: "task-looper is deprecated — the studio looper now works all projects
   through the tasks assigned to DevBot."
2. If they want tasks worked, point them at the replacement:
   - Assign the task(s) to DevBot in Asana. Nothing else is needed.
   - Run `/studio-looper` (or let the nightly runner window pick them up:
     `studio/scripts/looper_runner.py`, cron 02:00).
3. Stop. Do not build a queue, write state files, or work any task from this skill.

Why it was retired, and what replaced each behaviour, is recorded in
`docs/adr/009-studio-looper-canonical.md`. Key differences to be aware of:

- Work happens on a local `looper/{run_id}` branch, **never pushed**
  (ADR 008's push-and-PR flow is superseded).
- In the studio's own repos, completed work is reviewed, tested, merged into `develop` and ticked off
  without Mark (`/media/data/dev/bain-studio/docs/utilities/auto-review.md`). Elsewhere it comes back
  to him with a `Review:` note, never merged or marked done.
- Logging conventions from ADR 007 (`~/logs/task-looper.log`, sync.log format) are
  inherited unchanged by studio-looper.
