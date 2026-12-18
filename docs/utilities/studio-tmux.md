---
tags: [utility, terminal, tmux]
command: studio/scripts/studio-tmux
invoke: /open
description: Opens (or reattaches to) the studio tmux session, one window per studio area, each opening in that area's directory
---

# studio-tmux

One tmux session, `studio`, with a window per area of the studio: tooling, finance, biz dev, HR,
and whatever else is added later. Each window opens a shell in that area's directory. A window can
run a command instead, such as `claude`, and drops to a shell when it exits, so the window stays open.

```bash
studio-tmux                     # create the session if missing, add any configured windows it lacks, attach
studio-tmux --no-attach         # same, without attaching
studio-tmux open NORE ~/code/vvv/clients/www/nore claude   # add one window running claude, select it
studio-tmux open logs ~/logs                                # no command: a plain shell
```

Running `studio-tmux` again is safe: it reattaches, and adds back any configured window that has
been closed. Inside tmux it switches the current client rather than nesting a second attach.

`open` reuses a window that already has that name. When the session does not exist yet, `open`
creates it with the configured windows first; in a running session it never revives windows that
were closed on purpose. The [/open](../../.claude/skills/open/SKILL.md) skill calls `open` with a
project's prefix and path, and `claude` as the command.

## Config

The window list is local config, not code, so client paths stay out of this public repo:
`~/.config/bain-studio/tmux.json` (override with `--config` or `STUDIO_TMUX_CONFIG`).

```json
{
  "session": "studio",
  "windows": [
    {"name": "tooling", "dir": "/media/data/dev/bain-studio"},
    {"name": "finance", "dir": "/media/data/dev/bain-studio", "cmd": "claude"}
  ]
}
```

- `session` defaults to `studio`.
- `cmd` is optional. Without it the window is a plain shell.
- `dir` accepts `~`. A window whose directory does not exist is skipped with a warning.

### Panes

A window can be split into panes, for example a monitor window with `htop` beside the sync log
and the dashboard's log:

```json
{"name": "monitor", "dir": "~/ops/bain-studio", "layout": "main-vertical", "panes": [
  {"cmd": "htop"},
  {"cmd": "tail -n 30 -F studio/sync.log"},
  {"cmd": "journalctl --user -fu studio-dashboard -n 20"}
]}
```

- `panes` is a list of `{"cmd", "dir"}`. Both are optional, and `dir` defaults to the window's.
  Each pane drops to a shell when its command exits, like a window does.
- `layout` is any tmux layout name: `tiled` (the default), `main-vertical`, `main-horizontal`,
  `even-horizontal`, `even-vertical`.
- Panes are created in the order listed. In `main-vertical` the first one is the large pane.
- With `panes` set, the window's own `cmd` is ignored.
- A new session is sized to the terminal `studio-tmux` runs in, so the layout fits on first
  attach. tmux's detached default (80x24) would squeeze the side panes to one column.

To add an area, add a line to `windows` and run `studio-tmux` again. A starting point is
`studio/scripts/studio-tmux.example.json`.

## Notes

- Session and window targets use tmux's `=` exact-match prefix. Without it, a session called
  `studio` would also match `studio-old`.
- Tested on tmux 3.0a; panes tested on tmux 3.8.

## See also

- [terminator-layouts](terminator-layouts.md): the Terminator tabs these sessions run in, and saving a tab as a layout
