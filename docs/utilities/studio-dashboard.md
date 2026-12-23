---
tags: [tool, dashboard, ops]
god: hermes
command: studio/scripts/dashboard-app.sh
description: Studio dashboard on port 5555 - Home, Money (accounts, cashflow, income and projects, configs), Time (retainer hours), Upwork pipeline and Ops, in day or night colours. Not the Upwork pipeline dashboard on 5050.
---

# Studio dashboard

Flask server plus a single-page frontend in `studio/dashboard/`. See ADR 004. Not to be confused
with the Upwork [[pipeline-dashboard]], which is a separate service on port 5050 (this one proxies
its API for the Pipeline tab).

```bash
studio/scripts/dashboard-app.sh        # starts the server if needed, opens a standalone Chromium app window
studio/scripts/dashboard-app.sh --split    # one window on each monitor instead
python3 studio/dashboard/server.py     # server only, http://localhost:5555
```

`dashboard-app.sh` is also installed as a "Studio Dashboard" desktop entry
(`~/.local/share/applications/studio-dashboard.desktop`).

The server reads the finance config files once, when it starts. **Restart it after editing
`recurring-transactions.yaml`**, or the forecast keeps using the old bills.

## Tabs and screens

The tabs are the icon menu down the left side, with Refresh, the monitor split and the day and night
switch at its foot. On a phone the menu is a bar across the top.

A screen's address is `#<tab>/<screen>` (e.g. `#finance/cashflow`); a bare `#<tab>` is its first
screen. Addresses from before the redesign (`#highlights`, `#finance/overview`) still work.

| Tab | Screen | Source | Shows |
|---|---|---|---|
| **Home** `#home` | | every source below, plus `/api/claude` | Available cash, the combined forecast with its first shortfall marked, account cards, what needs attention, what is coming up, and this month so far |
| **Money** `#finance` | Accounts | `/api/data`, `/api/cashflow` | Each account's forecast on one chart (30 or 90 days), now / in 30 days / lowest, the next 30 days in and out, and every other balance |
| | Cashflow | `/api/data`, `/api/cashflow` | A 40-day timeline of money in and out, which accounts run short and when, expected income by kind, and every movement by account, with its own-currency amount and any price change |
| | Income and projects | `/api/data` | Open invoices, work left to invoice, income and outgoings against break-even, active projects, spending by category |
| | Configs | `/api/configs` | Every `FINANCE_CONFIG_DIR/*.yaml` file as tables, in the file's own key order. Read-only: edit the YAML to change anything |
| **Time** `#time` | | `/api/time`: the `harvest_kf_collector` snapshot, and Harvest for the rest | Every retainer client, with hours used and left, and one of them in full (`#time?c=ID`) |
| **Pipeline** `#pipeline` | | Upwork pipeline API on 5050 | Funnel, outcomes, and all briefs with filters. Click a connects figure to correct it |
| **Agents** `#agents` | | `/api/agents` | The open Claude sessions, to read and answer |
| **Ops** `#ops` | | `/api/ops` | Scheduled jobs against their log files, Tailscale and SSH |

**Base** counts invoices sent, unbilled hours and fixed income. **With upside** adds predicted
income and milestones; in the base view those are dashed on the timeline and marked "If paid".
BBVA and Wise EUR deficits are covered from Wise USD. The forecast comes from
`studio/dashboard/cashflow.py`, the same projection as the daily Slack forecast
(`account_forecast_report.py`), so the two agree. Shortfalls dated after the forecast window are not
shown. Income comes from [[income-forecast]].

The Money screens state the USD and GBP rates used and their source (`/api/fx`: frankfurter.app,
cached for an hour). The source turns red when the live fetch failed and the rates are cached or
hardcoded.

### Needs you

Red: a Claude session waiting for you, cron stopped, missed jobs, an account running short, a BBVA
top-up needed, overdue invoices, KF more than 10 hours behind, a
retainer client who has used more than was paid for, the weekly Claude quota burning too
fast. Grey: payments due within 7
days, time ready to invoice, a smaller KF catch-up, briefs scored 8 or more, and any source that did
not load.

**Claude usage** reads `~/.claude/ratelimit-current.json`, which `~/.claude/hooks/statusline.py`
rewrites on every status line refresh (scoped to the active `CLAUDE_CONFIG_DIR`). Figures go stale
when no Claude session is open. The pace rules are in `studio/claude_pace.py`:

- **Weekly:** 5 work days at 20% each (Mon-Fri), weekends budget nothing; the window opens 7 days
  before the reset time.
- **5-hour:** straight-line, 20% per hour from when the window opened.

Over by more than 5 points is amber, more than 15 is red.

### Agents

Lists the Claude sessions open on this machine, on every account: waiting for you, finished, working,
idle. The list is `session-status`'s own (`collect()`, see [session-status](session-status.md)), so
the page and the terminal panel agree. The number on the menu icon counts the ones waiting, and each
is also under Needs you on Home.

| You do | What happens |
|---|---|
| Open a session | The conversation, read from its transcript every 2 seconds. Tool calls show as one line each; what they returned is never shown |
| Send a message | It is typed into the session's tmux pane. A working session reads it at its next step |
| Press an answer | The matching key is sent, for a permission request or a question |
| Reply while it waits | It answers the question in your own words, or says no to the permission request and tells it what to do instead |
| Interrupt | Escape, only while it is working |
| Show in terminal | Switches tmux to that session, in the terminal you used last |

**When it will not send.** It checks the pane again first and refuses, saying why, when the question on
screen is no longer the one you saw, when there is unsent text in the terminal's own input box, or when
the terminal shows something it does not know. A request too long for the terminal's screen has no
answer buttons, because part of the command would be missing. A session outside tmux, a background agent and a session
started by another one can only be read.

**Who can use it.** Typing into a session can run anything as you, so every `/api/agents` request needs a
key that is made when the server starts, and must be addressed to `localhost`. No page may show the
dashboard in a frame. That keeps other websites out. It does not keep out programs on this machine: any of them can ask for the key, and one running as
you could type into tmux without it. Do not put this server behind a proxy or on the network.

**What can break.** Questions are read off the terminal screen, so a Claude Code update that redraws them
can stop the answer buttons. The page then says to answer in the terminal. `read_prompt()` and `draft()`
in `studio/dashboard/agent_sessions.py` are the parts to fix; the screens they expect are in
`studio/tests/test_agent_sessions.py`. Last checked against Claude Code 2.1.357.

### Time

Three kinds of retainer (`studio/dashboard/retainers.py`):

| Kind | Client list | What it shows |
|---|---|---|
| Yearly | KF, from `harvest_kf_collector`'s daily snapshot | Hours still to work this month and this year, against the pace |
| Bank | `~/.config/bain-studio/retainer-clients.yaml` | Hours added each cycle, used, and carried over. The same cycles and balances as the [[retainer-report]] |
| Prepaid | the same file, `kind: prepaid` | What is left of a block paid for once |

To add a client, add them to that file; no restart is needed. Harvest is asked at most every five
minutes. "Free Gratis Work" and hours from before a retainer started are named but not counted.

### Day and night

The switch is at the foot of the menu (top right on a phone). The choice is kept in the browser; until one is made, the computer's
own setting decides. Every colour is a token in `static/dashboard.css` with a day and a night value,
so a screen never names a colour itself.

### Several monitors

The three-panel button beside Refresh opens a window on every monitor, up to three, left to right:
Home, Accounts and Cashflow to begin with. Any window can move to any screen, and each remembers what
it was showing. The colour switch changes them all. The same button in a split window goes back to
one window.

`studio/scripts/dashboard_screens.py split` (or `join`) does the work; the button calls it through
`/api/windows/<action>`, which only the dashboard page may use. Each window is `/screen/<n>`, and
Chromium names a window after its address, so the script finds them again by that name. It needs X11
and the system packages for `gi` and `Wnck`.

### Changing the frontend

No build step: `dashboard.html` is the page frame and `static/js/` holds plain ES modules.

| File | Holds |
|---|---|
| `app.js` | The tabs, their icons and screens (`TABS`), addresses, loading, errors, the five-minute refresh |
| `home.js`, `accounts.js`, `cashflow.js`, `income.js`, `configs.js`, `time.js`, `pipeline.js`, `agents.js`, `ops.js` | One screen each: `load(params)` fetches, `render(el, data, params)` draws |
| `charts.js` | The charts, drawn as SVG with no library |
| `util.js` | Formatting, dates, account names and colours, daily balances |

To add a screen, write a module with `load` and `render` and list it in `TABS`. Put every value from
an API through `esc()`: brief titles are written by strangers on Upwork.

### Ops

`studio/dashboard/ops_status.py` reads `crontab -l`, works out when each job last should have
fired, and compares that with its log file's modification time. Job names link to
`/ops/log/<name>` (last 500 lines as plain text, `?lines=0` for all). Only logs named in the
crontab are served, looked up by job name, never by path.

**Tailscale** (also on the Ops tab, under `tailscale` in `/api/ops`; Tailscale's own Funnel relays are counted but not listed): the backend state, this
machine's tailnet name and IP, whether the `ssh` service is active, and a table of every other
device with online/offline and last-seen time (online first). It reads `tailscale status --json`;
if the CLI is missing or fails the card shows the error instead of breaking the tab. It answers
"can I reach this machine from elsewhere": Running + ssh active + the remote device online.

Limits: a job that runs but writes nothing shows as missed, and jobs that log outside any
crontab-visible file show "no log". Cron does not catch up on runs missed while the machine was
off, so a late boot shows up here as a block of missed 08:xx jobs.
