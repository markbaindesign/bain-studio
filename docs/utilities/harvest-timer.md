---
description: List, start, stop, switch and split Harvest timers by Asana task
command: python3 studio/tools/harvest-timer/harvest_timer.py {list|start|switch|stop|split}
role: Finance
tags:
- utility
---

# harvest-timer

Works the Harvest timer from the command line, by studio task ID. An agent uses it to put time on
the right task without reading the Harvest token itself.

```bash
python3 studio/tools/harvest-timer/harvest_timer.py list [--days N]
python3 studio/tools/harvest-timer/harvest_timer.py start TASK [--project ID --harvest-task ID]
python3 studio/tools/harvest-timer/harvest_timer.py switch TASK
python3 studio/tools/harvest-timer/harvest_timer.py stop
python3 studio/tools/harvest-timer/harvest_timer.py split ENTRY_ID TASK=MINUTES TASK=MINUTES... [--apply]
```

`TASK` is a local ID (`KF-WEB-123`), found in the project's `asana-ids.json` and `asana-mirror.md`.
Needs `HARVEST_TOKEN` and `HARVEST_ACCOUNT_ID` in `studio/.env`. Reuses
`studio/dashboard/harvest_client.py`.

- **list**: the last 7 days of entries, newest first, with the entry ID that `split` takes.
- **start** and **switch** are the same command: stop any running timer, then start one on the
  task. If the task already has an entry today, that entry resumes.
- **stop**: stop the running timer.
- **split**: divide a stopped entry between two or more tasks. The minutes must add up to the
  entry. It previews; `--apply` makes the change.

The Harvest project and task are copied from the latest entry for the same Asana project in the
last 90 days. If there is none, pass `--project` and `--harvest-task`.

## Limits

- It works on the token owner's entries only and never deletes one.
- `split` refuses an entry that is running, locked or on an invoice, and an account set to record
  start and end times instead of durations.
- `split` makes the new entries before it shortens the original. If it fails part way, time is
  counted twice rather than lost, and the error names the entries it made.
