---
command: python3 studio/postman.py
description: Messages between projects, requests to the studio that become Asana tasks, and the morning digest of what is still waiting
god: hermes
tags:
- tool
---

# postman.py — Inter-Agent Messaging

Async message passing between agents and projects. Messages are written to inbox directories as markdown files. Work for the studio skips the inbox and becomes a BSTD task.

## Which command

| You have | Use |
|---|---|
| A bug, feature request or decision for the studio | `postman.py request` |
| Information, a reply or a handoff for a project | `postman.py send` |
| A quick question to a session that is open now | a direct session message: it leaves no record, so never a request |

## Requests

```bash
python3 /media/data/dev/bain-studio/studio/postman.py request --sender WPTR --type bug \
    --subject "Stop the review gate passing an empty table" \
    --body "What is wrong, what done looks like, where it is"
```

Creates the task through `sync.py --create-task`, so its title and 1,200-character description
limits apply; a refusal is printed and nothing is created. The description opens "Requested by
WPTR (bug)." `--type` is `bug`, `feature` or `decision`; a decision is assigned to Mark, the rest
to nobody until someone gives them to DevBot. The request is logged in `postman.log` and listed in the next morning digest.

## Python API

```python
from studio.postman import send

send(
    to='studio',
    subject='Build failed on ACME',
    body='Details of the failure here.',
    sender='hephaestus',
    project='acme',
    priority='high',
)
```

## CLI

```bash
# Send a message
python3 studio/postman.py send \
    --to studio \
    --subject "Build failed" \
    --body "Details here" \
    --sender hephaestus \
    --project acme \
    --priority high

# Archive a message with its outcome
python3 studio/postman.py archive MSG_ID --task BSTD-960

# Post the morning digest
python3 studio/postman.py sweep
python3 studio/postman.py sweep --dry-run
```

## Parameters

| Parameter | Values | Description |
|---|---|---|
| `to` | `studio`, project prefix, folder name, agent name | Recipient. Decides where the message goes |
| `subject` | string | Message subject |
| `body` | markdown string | Message body |
| `sender` | agent name | Who sent it |
| `project` | prefix string | What the message is about. Only routes when `to` is an agent name |
| `type` | `event` `handoff` `alert` `report` `note` | Message classification |
| `priority` | `low` `normal` `high` `urgent` | Dispatch urgency |

## Inbox locations

- **Studio inbox:** `studio/inbox/` in the bain-studio repo, for `--to studio`, `mark` or `BSTD`.
- **Project inbox:** `{project}/.claude/inbox/`. The name is looked up as a registered prefix
  (through `studio/registry.py`), then as the exact folder name of a registered project, then as
  a repo folder within two levels of a `STUDIO_SCAN_ROOTS` root, which is how unregistered
  projects such as bain-tools are found.

An unknown recipient is refused with the list of prefixes. `--to studio --project WPTR` goes to
the studio: until December 2026 `--project` won, and those messages landed in WPTR's own inbox.

`STUDIO_SCAN_ROOTS` is set in `studio/.env` as a colon-separated list of directory roots.

## Message lifecycle

1. `send()` writes a `msg-{timestamp}-{id}.md` file to the recipient's inbox
2. `send()` pings every live Claude session working in the receiving project (see below)
3. High/urgent messages go to Slack at once, and are stamped `notified_at` when the post succeeds
4. `/check-inbox` acts on the message in a Claude session and archives it with an outcome
5. Until then, the morning digest lists it every day once it is over 24 hours old

## Archiving

`postman.py archive` needs exactly one of `--task ID` (must exist in a registered project),
`--done "what"` or `--declined "why"`. It writes `outcome` and `archived_at` into the message and
moves it to `processed/`. Headless runs (`CLAUDE_CODE_ENTRYPOINT` starting `sdk`) are refused, and
the inbox hook does not mention mail to them.

A message moved by hand has no outcome, so the next sweep puts it back in the inbox and says so in
the digest. This applies to messages sent from 16 December 2026 (`OUTCOME_REQUIRED_SINCE`).

## Ping

`send()` finds tmux panes running `claude` whose working directory is inside the receiving
project (for the studio inbox, bain-studio) and, for each one:

- rings the pane's bell, so tmux flags the window
- prefixes the window name with 📬 (the original name is kept in the `@postman_name` window option)
- flashes the subject on every attached tmux client for 8 seconds

It also sends a desktop notification that clears itself after 8 seconds. If no session is open on that project, it says
so on stderr and logs `PING ... panes=none`; the message waits for `/check-inbox` as before.
Set `POSTMAN_NO_PING=1` to skip all of this (the tests do).

Claude itself learns about the mail from the `inbox-alert.py` hook
(`.claude/hooks/inbox-alert.py`, wired into both Claude accounts' `settings.json` on
`UserPromptSubmit`, `SessionStart` and `Stop`). On each prompt and at session start it lists
unread messages in Claude's context and asks it to tell Mark and run `/check-inbox`. Headless
runs are told nothing. Once the
inbox is empty, the next hook run removes the 📬 marker. The hook never types into a pane, so an
idle session acts on the mail at your next prompt, not on its own. To clear a marker by hand:
`python3 studio/postman.py unmark [--pane %41]`.

The status line (`~/.claude/hooks/statusline.py`) shows the same count as `📬 N unread`.

## Sending from another session or Claude account

Always use `postman.py send` rather than writing a message file by hand. A hand-written file
has no log entry, and a high-priority one gets no immediate Slack alert (the sweep still posts
it the next morning). Sessions on the KF Claude account (`~/.claude-kf`) share this machine and
filesystem, so they can run it like any other session:

```bash
python3 /media/data/dev/bain-studio/studio/postman.py send --to studio --project BSTD \
    --type note --sender claude-kf --subject "One-line summary" --body "$(cat /tmp/body.md)"
```

## Morning digest

`postman.py sweep`, run by Hermes (cron, 08:05). One Slack post, and none when there is nothing to
say:

- requests created since the last digest, linked to their tasks
- messages in any inbox unread for over 24 hours
- messages put back because they were archived with no outcome

It is sent as `high`, because `notifier.py` drops anything lower by default. A high/urgent message
whose own post failed, or that was written by hand, is also posted here.

```bash
python3 studio/postman.py sweep --dry-run    # prints the digest, posts and moves nothing
```

## Related

- [notifier.md](notifier.md) — Slack dispatch used internally by postman
