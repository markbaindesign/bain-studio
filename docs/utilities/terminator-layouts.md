---
tags: [utility, terminal, tmux, terminator]
command: terminator -l {layout}
description: How the desktop terminal is arranged (Terminator tabs with a colour profile each, tmux sessions inside them) and how to save a tab as a layout to reopen later
---

# Terminator layouts

The desktop terminal is Terminator, with one tab per area of work: **PERSONAL**, **CLIENTS** and
**STUDIO**. Each tab, or each split inside it, uses its own colour profile, so the area is
recognisable at a glance. The work itself runs in tmux sessions inside those terminals.

The two layers keep different things:

| Layer | Keeps | Survives |
|---|---|---|
| tmux session | windows, panes, working directories, running programs | closing Terminator; a reboot via tmux-resurrect |
| Terminator layout | tabs, splits, colour profile and start command of each terminal | everything: it is config in `~/.config/terminator/config` |

A layout is a template: it recreates the tabs and runs each terminal's start command. It does not
record what was happening inside them. That is tmux's job.

## Invoke

```bash
terminator -l studio      # open the layout named "studio"
```

Layouts live under `[layouts]` in `~/.config/terminator/config` and can be edited by hand.

## tmux persistence

`~/.tmux.conf` loads tmux-resurrect and tmux-continuum through TPM. Every tmux session is saved
every 5 minutes and restored when the tmux server starts. `prefix Ctrl-s` saves now,
`prefix Ctrl-r` restores.

A program running in a Terminator terminal **outside** tmux, such as a bare `claude`, is not kept by
anything. Either run it inside a tmux session or give the layout a start command that relaunches
it (below).

## Saving a tab as a layout

Terminator has no command to save a single tab, so:

1. Right-click in the window → Preferences → Layouts → **Add**, and name it. This saves the whole
   window: every tab, with its splits and the profile of each terminal.
2. In `~/.config/terminator/config`, delete the other tabs from that layout: their `HPaned` /
   `VPaned` / `Terminal` entries and their names in the `Notebook`'s `labels`. With one tab left,
   the `Notebook` can go too, with its child reparented to the `Window`.
3. Give each `Terminal` entry a start command:

   ```ini
   command = "tmux new-session -A -s accounts"
   command = "bash -c 'cd /path/to/project && claude --continue'"
   ```

   `-A` attaches to the session if it exists and creates it if not, so the layout works both
   before and after a reboot. `claude --continue` resumes the last conversation in that directory.

## Finding what is in a tab

Terminator's DBus interface says which terminal is in which tab, but not how the tab is split or
which profile a terminal uses. The bus name is in `$TERMINATOR_DBUS_NAME` in any Terminator shell,
and the object path in `$TERMINATOR_DBUS_PATH`.

```python
import os, dbus
name, path = os.environ["TERMINATOR_DBUS_NAME"], os.environ["TERMINATOR_DBUS_PATH"]
t = dbus.Interface(dbus.SessionBus().get_object(name, path), name)
for uuid in t.get_terminals():
    print(uuid, t.get_tab_title(uuid))
```

Each shell carries its own terminal's id in `$TERMINATOR_UUID`, so reading
`/proc/{pid}/environ` matches a running program to its terminal and tab. `tmux list-clients`
gives the client pids, which leads from a tmux session to the tab showing it.

## Notes

- `remotinator` is not installed with Terminator 1.91 on this machine; use DBus directly.
- `always_split_with_profile = True` is set, so a split keeps the profile of the terminal it was
  split from.

## See also

- [studio-tmux](studio-tmux.md): the `studio` tmux session, one window per area of the studio
