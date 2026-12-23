---
tags: [utility, terminal, tmux, claude]
command: studio/scripts/session-status
invoke: tmux window `sessions`, or the pinned conky panel on the first monitor (`--conky`)
description: Dense always-on list of every Claude Code session on the machine, sorted by which one needs Mark first, under a column legend, showing each one's tmux target, model, context size and what it is working on, over a quota header for every account - and ends a session under the cursor
---

# session-status

One screen showing every Claude Code session running on this machine, **across every Claude
account**: its status, which tmux pane it is in, its project, the model it is on, how much
context it is holding, how long it has been in that state, and what it is working on - under a
header giving each account's five-hour and weekly quota, over a legend naming each column.
Sorted blocked first, then finished turns nobody has answered, then the parked sessions, then
the ones working - `waiting`, `done`, `shell`, `idle`, `working` - and within a status, most
recently active first. Working sits last because a session mid-turn is asking for nothing.
A session can also be ended from the list with `x`.

```
12 sessions   1 waiting · 1 done · 1 shell · 3 idle · 1 working   bain 10 · kf 2     1s ago
bain  5h ████░░░░░░   42% →22:20    wk ██████▒░░░   64% →Tue
kf    5h ▒░░░░░░░░░    4% →23:40    wk █░░░░░░░░░   11% →Sun
  status   acct  where         project                  model   ctx ctx%   last  title
● waiting  bain  lan:1.1       lanternaschools        o5.5  118k  12%    12m  Lanterna project setup
◑ shell    bain  studio:1.0    Work                      o5.5  282k  28%    54m  Invoices bookkeeping
◉ done     bain  infra:0.1     bain-studio (bg)          s5.5   31k   3%     7m  -
◌ idle     kf    tbt:0.0        thornbury-21                       o5   82k   8%    49m  Ticket reply directly
◌ idle     kf    TBT:1.0        thornbury-21                     o5.5  168k  17%    49m  Budget update
◌ idle     bain  hrw:0.0      harrow-digital               s5.5  103k  10%    53m  EBiz Japan email migration
◴ working  bain  infra:0.0     bain-studio                 o5  159k  16%     3s  Session dashboard rebuild
```

The legend is laid out by the same code as the rows, so it names only the columns that fit and
breaks where they break at every width.

Columns are given up as the pane narrows, in order of what can be done without: the title
first, then the context percentage, then the model, then the context size, then the project is
squeezed. Status, tmux target and time in state always survive. Every row keeps the same column
widths whether or not it has a model and a percentage to show, so a session that has not
reported one does not pull the rest of its row out of line. The account column appears only
when more than one Claude account has sessions running; on a single-account machine it would be
dead space. Each account is named after the domain of the signed-in email - `bain`, `kf` - the
same names the status line shows, so a row here and a prompt there are obviously the same
account.

## The quota header

Under the header sits **one line per account**: the five-hour window with the clock time it
resets, and the weekly window with the day it resets, each behind a ten-cell gauge. It is the
figure that decides whether to start something or finish what is open, and it belongs next to
the sessions that are spending it.

```
bain  5h ████░░░░░░   42% →22:20    wk ██████▒░░░   64% →Tue
kf    5h ▒░░░░░░░░░    4% →23:40    wk █░░░░░░░░░   11% →Sun
```

Each account gets its own line so the gauge starts in the same column every time, which is the
whole of what makes it readable without reading. **Each line is coloured by its own worst
window** - dim until it matters, amber from 70%, red from 90% - because an account at 90% is
what stops work whatever the other one is doing. Three accounts' lines fit at most; beyond that
the rows win, since they are what the app is for.

The gauge is coarse on purpose: ten cells, one per ten per cent, so the two thresholds land on
a cell boundary. A part-filled cell is shaded by how full it is - `▓` from seven tenths of a
cell, `▒` from three - and under three per cent of a cell it reads as empty, because a sliver
drawn as a full block would overstate a figure that is nearly nothing. The number is on the
line regardless; the bar is only there to be read at a glance.

On a pane too narrow for the bars, the line is rebuilt without them rather than clipped - the
percentage is the fact, the bar is the glance:

```
bain  5h  42% →22:20    wk  64% →Tue
```

A window that has already reset gets no bar either: drawing one for a dead figure would state
it at a glance, which is worse than stating it in words.

Where a window has already reset since the figure was taken, the percentage is a dead number
from a window that is gone, so the line says `5h reset` or `wk reset` rather than quoting it,
and that figure is left out of the colour. The weekly one is the likelier of the two: an
account left unused past its reset keeps last week's percentage in the file. A weekly reset
less than a day out is given a clock time rather than a weekday, because "→Fri" on a Friday
reads as next Friday.

## What moves on screen

Each status moves in its own way, so a glance tells you the kind of thing you are looking at
before you read a word:

| Status | Motion | Colour |
|---|---|---|
| `waiting` | pulses every tick - glyph swaps with `◦` | red |
| `done` | pulses every second tick, `◉` | magenta |
| `shell` | pulses every third tick, a slower breath | cyan |
| `idle` | still, `◌` - the one parked status that never moves | grey, dimmed |
| `working` | spins clockwise, `◴ ◷ ◶ ◵` | green |

Pulsing is reserved for the three statuses that want a human, and its rate is how much they
want one: `waiting` flips every tick, `done` every second, `shell` every third. `idle` alone is still, so
the only motionless rows are the ones asking for nothing. `working` spins rather than pulses,
so work in progress is visibly alive without imitating a status that wants a human. The spinner's quadrants are deliberately
distinct from `◐` (working at rest) and `◑` (shell) so no status can impersonate another
mid-cycle - a unit test asserts it.

Magenta on `done` and green on `working` say which rows need reading: a turn nobody has
answered is the next move, a session mid-turn needs nothing. `idle` is grey and dimmed,
because a parked session with nothing unanswered is not asking for anything. Green is index 71, a muted one rather than
the basic green. The quota lines keep their own amber on colour pair 2, so recolouring the rows
does not touch them.

Redrawing is decoupled from polling. The screen ticks every 0.5s while anything is moving,
while `claude agents --json` is still only called every 4s - and with every session parked the
loop drops back to the poll interval rather than waking twice a second to redraw an unchanged
screen. The "Ns ago" stamp ticks smoothly as a side effect.

`curses.A_BLINK` is not used: VTE and tmux render it inconsistently or drop it altogether, so
the pulse is driven by the redraw loop instead.

| Key | Action |
|---|---|
| `j` / `k` / arrows | move - and summon the cursor, which is hidden until first used |
| `r` | refresh now |
| `g` / `G` | top / bottom |
| `x` | end the session under the cursor - `y` to confirm, `K` to force, anything else cancels |
| `q` | quit |

There is no cursor on launch. It appears on the first `j`/`k` and brings the selected
session's working directory up on the bottom line; until then nothing is highlighted, because a
reversed top row reads as a selection on a screen that is almost always only read.

## Ending a session

`x` ends the session under the cursor. It asks first, on the bottom line, naming the session,
its status and its project - ending a `working` one throws away the turn in progress, so the
status belongs in the question:

```
end nore-b6 - idle, nore?   y · K to force · n to cancel
```

`y` sends **SIGTERM**, which lets Claude Code shut down on its own. `K` sends SIGKILL, for a
session that will not go. Anything else cancels, Esc included. The prompt takes the bottom line
over a row if it has to: a question has to be readable to be answered.

The pid is read from the row that was on screen when the key was pressed, never looked up again
after the answer - the list re-sorts on every poll, and a session that finished its turn in
between would move under the cursor. The signal is then refused unless the target still checks
out, immediately before it is sent:

| Refused when | Why |
|---|---|
| `/proc/<pid>` is gone | the session ended between the poll and the keypress |
| `argv[0]` of `/proc/<pid>/cmdline` is not `claude` | the pid was recycled in that window. The basename of `argv[0]` decides it, not the word appearing anywhere on the line: the busiest short-lived processes here are Claude's own hooks, whose paths hold it, and one of those is what a recycled pid would most likely be |
| another row reports the same pid | background agents can report their parent's pid, and whether this one has a process of its own is not knowable from here - the parent must not be taken down by a key aimed at its agent |
| the pid is this app's own session or an ancestor of it | launched from inside a Claude session, ending it would end the app mid-keystroke |

The refusal is reported on the bottom line, where the confirmation was. Nothing is signalled
twice and no state is kept between keypresses, so the force option is a second answer rather
than a second press.

**Ending a session does not lose it.** The transcript stays, so `claude --resume` in that
directory brings it back; a session on the second account needs
`CLAUDE_CONFIG_DIR=~/.claude-kf claude --resume`.

Killing the tmux pane or the tmux session instead would be the obvious alternative and is
worse: a pane often holds a dev server or a shell beside the Claude process, and
`tmux kill-session` would take those with it. Sending the signal to the pid touches only the
session. `tmux send-keys "/exit"` was also rejected - any half-typed prompt in the input gets
the text appended to it instead.

The app does not switch windows for you. The `where` column is the tmux target, so
`studio:3.0` is reached with `tmux select-window -t studio:3`, or by its number from the
tmux prefix.

## The pinned panel on the first monitor

`session-status --conky` prints the same sessions once as conky markup and exits - as a column
of cards rather than a table, which is what fits. It is what feeds
`~/.config/conky/studio-claude.conf`, a 480px panel on the first (left, primary) monitor, directly
left of the GNOME dock.

**The reason is focus, not space.** Running the app in its own terminal window made it a
second Terminator window, and getting back to the one holding the tmux sessions meant cycling
*within* the app: `switch-windows` is disabled and `switch-applications` is `<Super>Tab`, which
groups both windows under Terminator. Clicking the Terminator launcher icon had the same
problem - it raised whichever of the two it felt like. A dash is read, not typed into, so the
fix is to stop it being a window at all.

Conky's `panel` window type is `_NET_WM_WINDOW_TYPE_DOCK` with `SKIP_TASKBAR`, `SKIP_PAGER`
and `STICKY` set (verified with `xprop` on the running panel), which keeps it out of
`Super+Tab` and out of the launcher icon's reach - that icon now has only the working terminal
to raise.

### The reserved band

A dock also publishes `_NET_WM_STRUT_PARTIAL`, which asks the window manager to keep that band
free, and mutter takes it out of the work area that maximize uses. **That is deliberate**: a
maximised window on this monitor stops at the panel's left edge.

The panel sits at x=1394 to 1874 and y=27 to 1080. The GNOME dock takes the last 46px of the
monitor and the top bar the first 27px. The dock's width follows its icon size (22px), so a
change there means changing `gap_x` in `studio-claude.conf`. A change to the panel's height
means changing `CONKY_PANEL_HEIGHT` in the script too, which decides how many cards fit.

Mutter's work area for each monitor, read with `xprop -root _GTK_WORKAREAS_D0`:

| | Monitor 1 | Monitors 2 and 3 |
|---|---|---|
| Work area | **1394x1053** | 1920x1080 |

Read that property rather than `_NET_WORKAREA`, which holds one rectangle for all the monitors
and leaves the first one out when the panel is on it.

If the monitors are re-detected the window can land on another one. `studio-claude-dash restart`
puts it back.

**Struts do not block fullscreen.** They constrain maximize. The two were confused once here,
and the dash was briefly rebuilt as a `normal` window to fix a problem it did not have; a
probe window, which went to 1920x1080 over the panel, is what settled it. A fullscreen window still covers the whole monitor,
panel included.

The dash fills its band - full height, no gutter, square corners - because a reserved column
is not a card floating on the desktop. It is opaque for the same reason: nothing can sit under
it, so the translucency it had was only ever letting the wallpaper through. `ALPHA` in
`studio-claude-bg.lua` is the one place to change that.

## One card a session

The column is 480px wide, which is about 51 characters: a table does not fit, so each session
is a card instead - a rounded surface a shade lighter than the panel, with its status colour
as a bar down the left edge.

```
CLAUDE                              5 sessions
1 waiting · 1 shell · 2 idle · 1 working
bain 5h 42% →22:20 · wk 64% →Tue
kf 5h 4% →23:40 · wk 11% →Sun

┃ ● waiting      lan:1.1                  12m
┃ lanternaschools       o5.5 · 118k · 12%
┃ Lanterna project setup

┃ ◑ shell        studio:1.0               54m
┃ bain-studio              o5.5 · 282k · 28%
┃ Invoices bookkeeping
```

**Three lines a card**, because the card's height is what decides how many sessions the column
holds: three fits 13, four fits 10, and 12 sessions have been seen running at once. The
padding and the gap were tightened from 6 and 8 to 5 and 6 for exactly that - at the first
numbers the count came out at 12, which would have pushed the twelfth session into an
overflow line.

Anything beyond the thirteenth is counted on a `+N more` line rather than dropped. A session
that is not on screen still has to be accounted for; the app exists because one can otherwise
go unnoticed.

The quota is one line an account. It runs to about 60 characters for two accounts and the
column holds 51, so they are stacked rather than compressed: the reset times are half of what
the header is for. Each account colours on its own worst window, so one going red does not
drag the other with it.

### Account usage, as bars

Under each account's quota line sit two bars - the five-hour window and the week - each
filled to its percentage with a **marker where the budget says it should be by now**. Where
the fill has passed the marker, that account is spending faster than the window allows for.

The pace rules come from the studio dashboard's Claude usage card, and now live in
`studio/claude_pace.py` so they exist once:

| | Budget | |
|---|---|---|
| Weekly | 20% a work day, Monday to Friday | a weekend budgets nothing, so a quiet Sunday does not make Monday look frugal |
| Five-hour | 20% an hour, linear | no weekend in five hours |

Over budget by more than 5 points colours amber, more than 15 red. **Plus one rule the
dashboard does not have**: a window at 90% or more is red whatever its pace. Pace alone
reports green at 95% on a Friday afternoon, because spending the last of the week on the last
day is exactly on budget - and that is the moment the warning is most wanted.
`claude_pace.colour_state` is where that floor lives.

`server.py` now serves `five_pace` and `weekly_pace` from the same module and the
dashboard's `static/js/home.js` renders them, so the two displays cannot drift apart. The port was checked against the
JavaScript it replaced on 40 randomised cases before the JavaScript was deleted: no
disagreement in either `expected` or `state`.

A window whose reset time has already passed gets **no bar**. Its figure belongs to a window
that is gone - the text says `reset` rather than quoting it, and a bar would be drawn against
a budget that no longer applies.

### Who owns the measurements

`session-status --conky` owns every pixel on the panel and `studio-claude-bg.lua` owns none.
The script lays out the lines, so it is the only thing that can know where a card's three
lines fall; it computes every rectangle and writes them to
`~/.cache/bain-studio/claude-dash-cards.txt`, one a line, typed by its first word:

```
card <y> <height> <colour> <pulse>
bar  <y> <x> <width> <height> <fill> <colour> <marker>
```

The hook paints what it is told. A marker of `-1` means the window has no known budget.

**A bar's height exists twice** - once as a `${voffset}` in the text and once in the pixel
total the cards are placed from - because a painted bar takes no space in the text and has to
have space made for it. If those two disagree, every card below the header is wrong, so a
test adds up the voffsets in the header and asserts they come to the header's stated height.
The same holds for the gap between cards.

**A line is 17px, or 18px if it switches to the glyph font.** Conky uses the taller of the two
ascents, so a card's status line and a quota line with an arrow in it are 1px taller than the
rest. Counting every line as 18px moved the text up 2px a card against its background. The
numbers belong to Roboto Mono 10 with DejaVu Sans Mono 11: change either font and they have to
be measured again, with a throwaway conky window and `xwininfo`, and updated in
`CONKY_LINE_HEIGHT` and `CONKY_GLYPH_LINE_HEIGHT`.

A read of that file can be one refresh behind the text, and only in the moment a session
appears or disappears: conky builds its text before it draws.

### The pulse is on the bar, not the glyph

`waiting` and `done` pulse once a second, and they are the only things on the panel that move - a thing in
the corner of the eye all day has to spend movement carefully, or the eye learns to ignore all
of it. The pulse is drawn by the hook, dimming that card's status bar on alternate seconds.

conky's `${blink}` was tried on the glyph first. **In its off phase it does not occupy the
width of the glyph it hides**, so the rest of the line jumped sideways every tick. A bar
cannot move anything.

Because the hook redraws every second while `execpi` only reruns the script every five, the
panel's `update_interval` is 1 and its `execpi` interval is 5.

### Two traps in the cairo background

Both cost an hour, and both look like "nothing is drawing":

1. **A background PNG cannot work.** `${image}` does render, alpha and all, but conky draws
   Imlib2 images **after** the text, so a full-window background covers every row.
   `lua_draw_hook_pre` is the only layer that lands behind it.
2. **`CAIRO_OPERATOR_SOURCE` fills the whole window, not the path.** It is one of cairo's
   *unbounded* operators: it paints the entire clip region regardless of the path, so the
   rounded corners it was meant to cut come out square. The default `OVER` is bounded, and
   over a transparent destination it keeps the source's alpha anyway, which is all `SOURCE`
   was wanted for.

**Check the result with `gnome-screenshot`, not `import -window root`.** Under mutter's
compositor the root window does not reliably hold what is on screen for a translucent window,
and `import` returned images that disagreed with each other and with the screen - which is
what made the first two diagnoses of this wrong.

One more, in the text rather than the paint: **`${goto}` measures from the window's left edge,
not from the text area**, so a card's body lines have to repeat the 20px inner margin or they
slide under the status bar. A unit test pins `CARD_BODY_X` to the margin.

## The `done` status: a turn nobody has answered

`idle` alone cannot say whether a session stopped a minute ago with an answer waiting or has
sat parked since yesterday. `done` can: it is an `idle` or `shell` session whose last turn
ended **after Mark's last prompt to it**. It sorts directly under `waiting`, in magenta, and
its card pulses.

The marks come from three hooks, all `studio/scripts/session-unseen`, kept in
`$XDG_STATE_HOME/bain-studio/claude-unseen/` by `studio/claude_unseen.py`:

| Hook | Argument | Does |
|---|---|---|
| `Stop` | `stop` | marks the session unseen; if the turn ran 60s or more, a desktop notification (project, tmux target, session title) and a soft drip (GNOME `drip.ogg`, `paplay --volume=30000`) |
| `UserPromptSubmit` | `prompt` | clears the mark and notes when the new turn started |
| `SessionEnd` | `end` | drops the session's files |

Sending a prompt is the only proof of having looked: the panel cannot take focus or a click.
A short turn is marked but not announced, because in a live back-and-forth Mark is already
looking at the session. `claude -p` runs and studio-looper sessions are neither marked nor
announced: nobody is waiting on them. Marks older than three days are swept.

The hooks are in `~/.claude/settings.json` **and** `~/.claude-kf/settings.json`, pointing at
the ops worktree and guarded by `[ -f ... ]`, so they do nothing until a release carrying the
script is deployed:

```json
{"type": "command",
 "command": "[ -f /home/bain/ops/bain-studio/studio/scripts/session-unseen ] && python3 /home/bain/ops/bain-studio/studio/scripts/session-unseen stop; exit 0"}
```

## The `shell` status, and why the CLI cannot be trusted alone

`claude agents --json` reports `busy` while **any background shell the session spawned is still
alive** - even when the model finished its turn an hour ago and ended by asking a question.
Found in the wild on 2026-10-30: a session had been sitting on "how should this deposit clear?"
for 54 minutes, reported `busy`, and therefore sorted *last*, under the heading that means
"working, needs nothing". That is the exact case this app exists to surface.

The transcript settles it. A session has finished its turn when its newest user-or-assistant
entry is an **assistant** entry whose `stop_reason` is `end_turn` with no outstanding
`tool_use`. Where the CLI says `busy` and the transcript says finished, the status shown is
`shell`. Everywhere else the CLI's `busy` is shown as `working`, which is what it means to a
reader; `busy` below is always the CLI's own word, never a status on screen.

It sits in the attention group, directly under `waiting`, and deliberately not merged into
either neighbour: the model is not working, so `busy` is wrong, but a live background shell may
yet wake the session, so it is not simply parked either. The two cases are indistinguishable from the
transcript - a turn that ended with a question and a turn that ended pending a job look
identical - so the label states what is known and leaves the judgement to the reader.

**The newest entry has to be checked, not just the newest `stop_reason`.** At the start of a
turn - prompt in, model still thinking, nothing written yet - the previous turn's `end_turn` is
still the last one in the file. Replaying one real transcript line by line, reading
`stop_reason` alone called **13 of 145 turn-starts** "finished". Every user entry (a prompt or a
tool result) resets it; `test_session_status.py` guards this.

## Where the data comes from

`claude agents --json`, polled every 4 seconds (each call costs about 0.3s of CPU), plus a tail
read of each session's transcript. **No hooks and no database.** Three facts make that possible,
all verified against Claude Code 2.1.314 on 2026-10-30:

1. `claude agents --json` enumerates every session on the machine across all projects -
   interactive and background - with `pid`, `cwd`, `sessionId`, `name`, `startedAt` and `status`.
2. `status` is `busy`, `idle` or `waiting`, where **`waiting` means the session is sitting on a
   permission prompt**. Confirmed by direct test: a session prompted to run an un-allowlisted
   command reports `waiting` while the prompt is on screen.
3. A session that is closed drops out of the list (observed). A *crashed* session was not
   tested, so the app does not rely on it: `collect()` skips any session whose `/proc/<pid>`
   no longer exists. Either way nothing can sit at "busy" forever, and no timer is needed.

### When the call fails

The CLI refuses to run in a directory that has been deleted. The panel keeps the directory it was
started from for as long as it runs, so one started from a git worktree went blank when the
worktree was removed (BSTD-957). The call is therefore always made from the home folder.

An account with nothing running prints `[]`, so no output means the read failed. The tally line
then says `cannot read sessions: <account>` in the waiting colour, and the count is `?` if no
other account returned any. "no sessions" is shown only when every account was read.

### One call per account

`claude agents --json` reports **only the config directory it is invoked with**. Mark runs KF
under a second Claude account (`CLAUDE_CONFIG_DIR=~/.claude-kf`), and a single call from the
default account silently omitted both of its sessions - 10 reported where 12 were running. This
is a quiet failure: the missing sessions look like sessions that do not exist, which is exactly
the thing the app is meant to prevent.

So every `~/.claude*` directory that contains a `projects/` folder is queried, each in its own
subprocess, run in parallel so the redraw is not stalled by ~0.3s per account. The `projects/`
test is what distinguishes a real config directory from `~/.claude.json` or a backup folder. A
third account needs no code change: create it and it is picked up on the next poll.

Last-activity time is the mtime of the session transcript at
`<config dir>/projects/<slug>/<sessionId>.jsonl`, falling back to `startedAt`. It is resolved
per account, so a KF session's transcript is looked for under `~/.claude-kf`, not `~/.claude`.

The account name comes from `oauthAccount.emailAddress` in that account's `.claude.json` -
inside the config directory for a second account, but `~/.claude.json` for the default one,
which is where Claude Code itself keeps it. The domain is mapped to the short label
(`bain.design` -> `bain`, and client domains from
`$XDG_CONFIG_HOME/bain-studio/account-labels.json` — never listed here), unmapped domains falling back to
their first label. The map is a copy of the one in `~/.claude/hooks/statusline.py`: that file
is outside this repo, and the app runs from the ops worktree, so it cannot be imported. A read
is cached once it succeeds, because Claude Code rewrites `.claude.json` often enough that a
4-second poll catches it mid-write. Signing out and into a different account in a config
directory therefore needs the pane respawned before the name catches up.

### What the transcript gives, in the same read

That file is already located for its mtime, so the turn state above, the context size and the
title come out of one tail read of it. **Reparsed only when the mtime moves** - these files
reach megabytes and the poll is every 4 seconds. A full cold collect of 12 sessions takes
0.3s, all of it the `claude agents` subprocesses; the parsing does not register.

- **Context size** is the last assistant `usage`, summing `input_tokens`,
  `cache_read_input_tokens`, `cache_creation_input_tokens` and `output_tokens`. Checked against
  what a session reports in its own footer: 282,746 against its "283.2k".
- **Title** is the newest `aiTitle` entry - Claude Code's own name for what the session is
  doing, and usually the most useful column on the screen.
- The tail read is 256KB, retried at 4MB when it holds no user or assistant entry at all. One
  session needed the wider read: its last 256KB were entirely `api-request-blob` lines.

### Quota and context percentage, from the status line's own files

Two things neither the CLI nor the transcript can give are read from files
`~/.claude/hooks/statusline.py` already writes on every render:

- **The quota**, from `<config dir>/ratelimit-current.json` - `current_pct`, `reset_ts`,
  `weekly_pct`, `weekly_reset_ts`. One file per account, written to the config directory the
  session is running under, so the two accounts' quotas never overwrite each other.
- **The model and context percentage**, from `~/.claude/logs/sessions/<sessionId>.json`,
  which joins to a row on the `sessionId` the CLI already reports. That path is hardcoded in
  the hook rather than resolved per account, so a KF session's snapshot lands there too -
  one directory to read, not one per account.

The transcript gives a token count; the percentage needs the size of the context window, which
only the status line is told. Both figures are therefore snapshots **taken at the last
status-line render**, not live readings - fresh for anything that has been working, and as old
as its last turn for a session that has been parked for a day. That is why a five-hour window
whose reset time has passed is shown as `reset`: the file is not wrong, it is just describing a
window that has since rolled over.

There is a second writer of `ratelimit-current.json`, `~/.claude/hooks/save-ratelimit.sh`,
which writes only the two five-hour fields and would blank the weekly ones. Nothing calls it:
no `settings.json` under `~/.claude*` or any project in `/media/data/dev`, no crontab, no user
systemd unit. If it is ever hooked up, the weekly half of this header goes with it.

The seven fields in `claude agents --json` (`pid`, `cwd`, `kind`, `startedAt`, `sessionId`,
`name`, `status`) are all it offers - there is no background-shell count and no context figure
in it, which is why the transcript is read at all.

The tmux location is resolved by taking the session `pid`, walking `/proc/<pid>/stat` ancestors,
and matching against `#{pane_pid}` from `tmux list-panes -a`. On a 13-session sample this
resolved 12; the unresolved one had no `TMUX` variable in `/proc/<pid>/environ`, so it was
genuinely outside tmux, and shows as `-`.

Rows marked `(bg)` are background agents dispatched from another session. They resolve to the
pane of the session that spawned them, so two of them can share a target.

## Why not `claude agents`

The built-in `claude agents` TUI is **scoped to the current project and lists background agents
only**. Launched from `/media/data/dev/bain-studio` it showed 2 background agents and none of
the 12 live interactive sessions. Only the `--json` form is global. That is the entire reason
this script exists.

## Setup

Add a window to `~/.config/bain-studio/tmux.json`:

```json
{"name": "sessions", "dir": "/home/bain/ops/bain-studio",
 "cmd": "studio/scripts/session-status"}
```

It points at the ops worktree, not the development checkout, for the same reason the
`monitor` window does: an always-on window should run a released tag, not whatever branch
is checked out.

**Deploying is not enough to update it.** The running process holds the old script in memory,
so `ops-deploy.sh` changes the file under it and nothing on screen changes. Restart the pane
after a deploy, which reruns its original command in its original directory:

```bash
tmux respawn-pane -k -t "=studio:sessions"
```

See [ops-worktree](ops-worktree.md).

`studio-tmux` creates the window on the next full run, but it also selects the first window
and switches the client, which moves the view of anyone attached. To add it to a running
session without that, use `tmux new-window -d -t "=studio:" -n sessions -c /home/bain/ops/bain-studio
studio/scripts/session-status`. See [studio-tmux](studio-tmux.md).

Run it directly with `studio/scripts/session-status`. Pure stdlib, no dependencies.

For the pinned panel instead of a tmux window, see [the panel section](#the-pinned-panel-on-the-first-monitor): `studio-claude-dash start`.

## Limits

- Linux only (reads `/proc`).
- The quota, model and context percentage are **as fresh as the last status-line render of
  that session or account**, not live. A session that has been parked all day reports the
  context it had when it stopped.
- The quota header depends on `~/.claude/hooks/statusline.py`, which lives outside this repo.
  Replace the status line and the header goes blank - the sessions list carries on.
- **Context is shown in tokens, not as a percentage.** The denominator is unsettled: the
  cached model table in the `claude-api` skill gives Opus 5 a 1M window, but that is a single
  source (the Models API's `max_input_tokens` needs API credentials this machine does not
  have), transcripts show Claude Code marking a distinct `claude-opus-5-5[1m]` variant, and a
  session on plain `claude-opus-5` was observed holding 283k - so the unsuffixed ceiling is not
  200K either. Whether Claude Code compacts below the model ceiling is also unknown, which
  would make any percentage flatter than the truth. The absolute figure is verified; a
  percentage would not be.
- A session with no transcript file shows `-` for context and title. Observed once: a live
  session whose `sessionId` had no `.jsonl` anywhere under `~/.claude*`.
- Local machine only. Cloud sessions are not covered.
- One Unix user. Sessions belonging to another OS user are not visible, and `/proc` and
  `tmux list-panes` would not reach them anyway.
- It shows where a session is; it does not switch to it. Jumping by key was dropped
  deliberately - `tmux switch-client` moves whichever client the app runs in, which with
  several attached clients is not reliably the one in front of you. Ending a session with `x`
  is the one thing it does other than read.
- `x` reaches only sessions owned by this Unix user, like the rest of the app, and only local
  ones. A cloud session is not listed and cannot be ended from here.
