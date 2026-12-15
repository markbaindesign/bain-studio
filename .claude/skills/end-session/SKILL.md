---
name: end-session
description: "Wrap up this project's session: commit, sync this mirror only, write a handoff note. Lighter than /studio-shutdown (end-of-day, all projects)."
allowed-tools: [Read, Write, Edit, Bash]
---

# End Session

Wrap up the current project session cleanly. Scoped to the project in the current working directory.

## Steps

### 1. Identify the project

Read `CLAUDE.md` in the current directory. Extract:
- `ASANA_TASK_PREFIX` (e.g. `NORE`)
- `ASANA_PROJECT_NAME`

If no `CLAUDE.md`, abort: "Not in a recognised project directory. cd into the project first."

### 2. Summarise what happened this session

Before touching anything, write a brief internal summary of what was done this session. Draw from:
- The conversation so far (tasks discussed, code changed, decisions made)
- Any tasks mentioned as complete or in-progress

This becomes the handoff note. Keep it to 3-5 bullet points.

### 3. Check git status

```bash
git status --short
git diff --stat
```

If there are uncommitted changes:
- Stage and commit them with a message that summarises the session work
- Use the standard commit format: `type: short description`
- Examples: `feat: add cloudways ADR`, `docs: update BSTD-039 progress notes`, `fix: correct staging workflow`
- Do NOT use `--no-verify`

If working tree is clean, note it.

### 4. Update mirror progress notes

For each task that was actively worked on this session, update its `Progress:` line in `asana-mirror.md`:

```
- **Progress:** {What was done today}.
```

Be specific - "Research complete, ADR written" not "Worked on task".

Only update tasks that were actually touched. Do not modify tasks that weren't part of this session.

### 5. Sync the mirror

Push the updated mirror to Asana for this project only:

```bash
cd /media/data/dev/bain-studio && python3 studio/sync.py --project {PREFIX}
```

If sync fails, note it but do not block - the mirror edit is the source of truth.

### 6. Write the handoff note

Append to `.claude/pm-log.md` in the **current project directory**. Create the file if it doesn't exist.

Format:

```markdown
## {YYYY-MM-DD HH:MM} — {PROJECT_NAME} session

**Done:**
- {bullet 1}
- {bullet 2}
- {bullet 3}

**Next action:** {single most important next step}

**Blockers:** {any blockers, or "None"}
```

### 7. Add this session to the project log

The project log feeds Mark's monthly report and his check of time against Harvest. The script
measures the session and writes the entry; you supply the description and one estimate.

Write the description to a file in the scratchpad (or `mktemp`), in this shape:

```markdown
**For the report**

- {What was done or achieved, in plain words a client would follow. No task IDs or file names.}

**Status:** {what is finished, what is waiting and on whom}

| Work, done by hand | Likely |
|---|---|
| {piece of work} | {hours} h |
| **Total** | **{hours} h** |

**Not counted:** {work in this session that was not for this project. Leave the line out if none.}
```

Then:

```bash
/media/data/dev/bain-studio/studio/scripts/project-log add \
  --title "{type} session: {what it was about}" \
  --estimate {LOW} {LIKELY} {HIGH} --body {FILE}
```

- **Type** tells parallel sessions apart: admin, DevOps, release, build, content.
- **The estimate** is the hours a competent freelancer who knows the project would need to do the
  same work by hand, without Claude. LIKELY equals the table's total. Leave out false starts and
  anything redone because Claude got it wrong. Never put it in Harvest: it is not time worked.
- If the session moved on to work for another project, cut that off with `--until HH:MM` (or
  `--from HH:MM`), and say so under "Not counted".
- Running it again the same day replaces the entry, so the description must cover the whole session.

If the script finds no log location or no messages from Mark, skip this step and say so in the report.

Then list sessions that ended without an entry:

```bash
/media/data/dev/bain-studio/studio/scripts/project-log missing --prefix {PREFIX}
```

Report any it finds. Do not write their entries: this session does not know what they did. One that
is still open will log itself when it ends.

### 8. Output the end-session report

```
## End Session — {PROJECT_NAME} — {YYYY-MM-DD HH:MM}

### Committed
{commit hash + message, or "Working tree was clean"}

### Mirror
{which tasks were updated, or "No changes"}

### Sync
{synced OK / failed / skipped}

### Project log
{attention and time without Claude, or why it was skipped; sessions with no entry}

### Handoff
{paste the handoff note content}
```

Keep it under 20 lines. The handoff note is the most important part — make it useful for a cold re-entry.
