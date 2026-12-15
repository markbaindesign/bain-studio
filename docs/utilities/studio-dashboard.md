---
tags: [tool, dashboard, ops]
god: hermes
command: studio/scripts/dashboard-app.sh
description: Studio dashboard on port 5555 - Highlights home, finance (overview, cashflow, configs), KF time budget, Upwork pipeline and Ops tabs. Not the Upwork pipeline dashboard on 5050.
---

# Studio dashboard

Flask server plus a single-page frontend in `studio/dashboard/`. See ADR 004. Not to be confused
with the Upwork [[pipeline-dashboard]], which is a separate service on port 5050 (this one proxies
its API for the Pipeline tab).

```bash
studio/scripts/dashboard-app.sh        # starts the server if needed, opens a standalone Chromium app window
python3 studio/dashboard/server.py     # server only, http://localhost:5555
```

`dashboard-app.sh` is also installed as a "Studio Dashboard" desktop entry
(`~/.local/share/applications/studio-dashboard.desktop`).

## Tabs and screens

Every tab has a sidebar listing its screens. A screen is addressed as `#<tab>/<screen>` (e.g.
`#finance/cashflow`); a bare `#<tab>` is its Overview. To add a screen, add it to `SCREENS` in
`dashboard.html` and give it a `#page-<tab>-<screen>` container.

| Tab | Source |
|---|---|
| **Highlights** (home) | Aggregates the other tabs into a ranked "act / watch / info" list, plus Claude usage |
| Financial | GnuCash + Harvest, `/api/data` |
| KF Time Budget | `harvest_kf_collector` snapshot, `/api/kf` |
| Pipeline | Upwork pipeline API on 5050 |
| Ops | Crontab entries against their log files, Tailscale and SSH state, `/api/ops` |

### Financial

| Screen | Source | Shows |
|---|---|---|
| Overview | `/api/data` | Balances, upcoming bills, open Harvest invoices (in their own currency, with the EUR value and an EUR total), projects, P&L charts |
| Cashflow | `/api/cashflow` | A stepped line chart of every bank account's daily balance on one EUR axis (zero line emphasised, hover for all accounts on a date), then the running balance per bank account to the end of the forecast window, with BBVA and Wise EUR deficits covered from Wise USD. A toggle switches between the **base case** (invoices sent, unbilled hours, fixed income) and **with upside** (adds predicted income and milestones). Shortfall rows are highlighted, and the summary gives each short account's first dip and its lowest point. Also totals forecast income by tier. |
| Configs | `/api/configs` | Every `FINANCE_CONFIG_DIR/*.yaml` file rendered as tables, in the file's own key order. Read-only: edit the YAML to change anything. |

Every Financial screen has a subheader showing the USD and GBP to EUR rates used for conversion,
and their source (`/api/fx`: frankfurter.app, cached for an hour). The source turns red when the
live fetch failed and the dashboard is using cached or hardcoded fallback rates.

The Cashflow screen uses `studio/dashboard/cashflow.py`, the same projection as the daily Slack
forecast (`account_forecast_report.py`), so the two always agree. Income comes from
[[income-forecast]]. The Overview's bill totals and Upcoming Payments exclude income entries.

### Highlights

Flags missed scheduled jobs, BBVA shortfall, overdue invoices, payments due within 7 days,
uninvoiced time, KF pace, high-score briefs awaiting a decision, and Claude quota pace.

**Claude usage** reads `~/.claude/ratelimit-current.json`, which `~/.claude/hooks/statusline.py`
rewrites on every status line refresh (scoped to the active `CLAUDE_CONFIG_DIR`). Figures go stale
when no Claude session is open. Pace checks:

- **Weekly:** 5 work days at 20% each (Mon-Fri), weekends budget nothing; the window opens 7 days
  before the reset time.
- **5-hour:** straight-line, 20% per hour from when the window opened.

Over by more than 5 points is amber, more than 15 is red.

### Ops

`studio/dashboard/ops_status.py` reads `crontab -l`, works out when each job last should have
fired, and compares that with its log file's modification time. Job names link to
`/ops/log/<name>` (last 500 lines as plain text, `?lines=0` for all). Only logs named in the
crontab are served, looked up by job name, never by path.

**Tailscale** (also on the Ops tab, under `tailscale` in `/api/ops`): the backend state, this
machine's tailnet name and IP, whether the `ssh` service is active, and a table of every other
device with online/offline and last-seen time (online first). It reads `tailscale status --json`;
if the CLI is missing or fails the card shows the error instead of breaking the tab. It answers
"can I reach this machine from elsewhere": Running + ssh active + the remote device online.

Limits: a job that runs but writes nothing shows as missed, and jobs that log outside any
crontab-visible file show "no log". Cron does not catch up on runs missed while the machine was
off, so a late boot shows up here as a block of missed 08:xx jobs.
