---
name: check-inbox
description: "Read and act on pending messages in the current project's .claude/inbox/, then archive each with its outcome."
allowed-tools: [Read, Bash, Edit]
---

# Check Inbox

Process all pending messages for the current project.

## Steps

### 1. Find the inbox

Check both of these, relative to the current project root (the directory containing `CLAUDE.md`):

- `.claude/inbox/` — project inboxes
- `studio/inbox/` — the studio inbox. Only exists in bain-studio; messages sent `to: studio`
  land here, not in `.claude/inbox/`.

```bash
ls .claude/inbox/msg-*.md studio/inbox/msg-*.md 2>/dev/null
```

Hermes' morning digest lists every message unread for over a day until it is archived.

If neither inbox has any `msg-*.md` files, report "Inbox empty." and stop.

### 2. Read each message

For each `msg-*.md` file across both inboxes (oldest first — sort by filename):

Parse the frontmatter:
- `from` — sending agent or system
- `type` — `event`, `handoff`, `alert`, `report`, or `note`
- `subject` — one-line summary
- `priority` — `low`, `normal`, `high`, or `urgent`
- `sent_at` — when it was sent

Read the body below the `---` closing fence.

### 3. Act on the message

**alert / urgent or high priority:**
Surface immediately and prominently. If it describes a broken build, failed deploy, or blocking error — investigate now before continuing.

**handoff:**
The sending agent is passing work to this session. Read the body carefully — it will describe what was done, what is next, and any open questions. Treat it as a briefing for the current session.

**event / report:**
Informational. No action unless the body asks for something.

**note:**
Something another session wants Mark to know or decide. Summarise it and surface any suggested
next step; don't act on it without Mark.

Whatever its type, a message that asks for work or a decision and is not dealt with now becomes a
task: `sync.py --create-task` (`--task-assignee me` when Mark has to decide). Telling Mark about
it in a reply does not count as dealing with it.

### 4. Archive each message with its outcome

```bash
P=/media/data/dev/bain-studio/studio/postman.py
python3 $P archive MSG_ID --task BSTD-960            # a task now carries it
python3 $P archive MSG_ID --done "what was done"     # finished, or information only: say so
python3 $P archive MSG_ID --declined "why"           # only when Mark said no
```

One message at a time, once its outcome is real. Never `mv` a message into `processed/`: the next
morning's sweep puts back any message without an outcome and tells Mark. An automated run
(`claude -p`, looper, evals) is refused; it leaves messages where they are.

### 5. Report

Output a summary:

```
## Inbox — {N} message(s)

- [{priority}] {subject} (from: {from}, {sent_at})
  {Outcome: task ID, what was done, or why declined}

{If inbox was empty:}
Inbox empty.
```

If any message was `urgent` or described a blocker, flag it clearly at the top of the report before the list.
