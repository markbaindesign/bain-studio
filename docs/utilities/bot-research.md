---
tags: [utility, tool]
god: hermes
command: studio/bot_research.py
description: Does the research tasks given to the bot with an agent that can search the web and nothing else, and saves its document where the coding bots cannot read it
---

# bot-research

Give a task that needs the web to DevBot like any other. [Sorting](studio-looper.md#who-does-the-task)
sees that it is research, and the next looper window does it. The coding bot never gets web access: a
page can carry instructions aimed at an AI, so what reads the web must hold nothing worth taking.

## What happens

1. **The brief.** A session with no tools rewrites the task and its comments without client names,
   contacts, addresses and private links. Search queries leave the studio. A script then removes what it
   missed: every name and domain in the registry, email addresses, phone numbers, local paths and
   Asana links. Without the registry's list nothing goes out and the task is Blocked.
2. **The research.** A second session gets the brief and nothing else. It has `WebSearch` and
   `WebFetch`, and no other tool: no files, commands, Asana or accounts. This machine's own services
   are denied. It answers with one document, each claim beside a link to its source, and says which
   claims rest on a single one.
3. **The document** is saved by the runner as a new file, never over another:
   `$STUDIO_CONTENT_DIR/research/from-the-web/2026-12-17-what-it-costs.md`.
4. **One note** on the task: the answer in a line, then where the document is. Comment to have more
   looked up; that makes a new document. Tick the task off when it is enough.

A task that needs private files, a login, the client's name or a decision goes back to Mark with the
reason, from either session. A document with no link in it does not count as a result.

## Who can read the documents

You can. The coding bots cannot, though the studio's own Dropbox folder is one they may read: a Read
deny for their file tools and a sandbox rule for the scripts they run, in the looper and the listener
alike (`bot_worktree.research_places`). The sessions' logs hold the same text and are denied too, and
the web session keeps no transcript. To use a finding in a coding task, put it in that task in your
own words. `sandbox_probe.py` (and `--looper`) tests the script side for real.

## Limits

| | |
|---|---|
| When | looper windows only, with their deadline, usage cap and backlog limit |
| Length | 5 minutes for the brief, 45 for the research |
| Model | `BOT_RESEARCH_MODEL` in `studio/.env`, default Opus |
| Folder | `BOT_RESEARCH_DIR` overrides it |
| Logs | `~/logs/bot-research/` |

It runs as DevBot. A user of its own, so the assignee shows who has a task, needs an Asana guest
account first (BSTD-983).
