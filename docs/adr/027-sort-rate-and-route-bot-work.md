---
tags: [adr, agents, asana, looper, security]
god: hermes
description: Plan, partly built. Only code goes in a repo and every other result is saved to Dropbox (built). Every task given to a bot is sorted before work starts (built). Finished code will be rated for risk, low-risk work merged after review on internal and chosen client projects, and web research sent to a separate agent that sees no code or client files.
---

# ADR 027 — Sort, rate and route the bots' work

Date: 2026-12-16, amended 2026-12-17 (where results go)
Status: Accepted. Stage 1, "Where a result goes" and section 3 are built (BSTD-975, BSTD-978, BSTD-977, BSTD-974), and section 5 without the agent's own Asana user and the check of its sources (BSTD-972); the rest is not.
Related: [ADR 009](009-studio-looper-canonical.md), [ADR 017](017-per-client-looper-queues.md),
[ADR 022](022-asana-tasks-carry-their-own-context.md), [ADR 025](025-asana-webhooks-wake-project-agents.md)

## Context

Assigning a task to DevBot queues it (BSTD-959), and the looper's finished work on the studio's own
repos merges after a separate review (BSTD-963). The listener's does not yet (BSTD-964). Three gaps remain. The bot starts tasks it cannot do, such as web
research, or money and client emails. Tasks in unregistered projects get no answer at all. And client
work all comes back to Mark, who is the bottleneck, whatever its risk.

A fourth gap showed on 2026-12-17. A task asked for the text of a web page, and the bot committed it to
the website's code repo. Every looper session is told to commit its work, and to stop and ask when the
result belongs in Dropbox, so the task's author had named a path in the repo. Sorting alone would not
have caught it.

He tests client releases in depth, so a low-risk change may reach `develop` without him. A risky one
may not, on client and internal projects alike.

## Decision

### Where a result goes (decided 2026-12-17, step 1 of the build: BSTD-978)

- **Part of the code goes in the repo. Everything else goes to Dropbox:** page text, research, audits,
  reports and mockups. The test is where the thing ends up. Text in a file that deploys is code; text
  that will be pasted into WordPress is a document. A repo's own docs and ADRs stay with the code.
- **The session never writes to Dropbox itself.** It leaves its document in a hand-over folder, and the
  runner saves it as a new file in a "Bot drafts" folder for that project. The runner picks the path and
  never overwrites, changes or deletes a file. ADR 025 keeps bots read-only in Dropbox because a change
  there has no branch to review; that holds for existing files, and the sandbox still denies the write.
- **One task, one note, no splitting.** A task can produce code and a document, and each goes to its own
  place.
- **Revisions:** Mark comments, and the bot saves a new version beside the old one, so his own edits are
  never lost. Ticking the task off is approval.
- **The copywriter edits anything the public will read** before Mark sees it (BSTD-977), in a code task
  too. It works on copies of the text and of the voice document, with no access to anything else.
- **Design** mockups live in Dropbox, and an approved design becomes a coding task. For now design is done
  in a session with Mark: a bot's run has no browser and cannot see what it made.
- The "Where:" of a task whose result is a document never names a repo path.

Build order: this step, the copywriter (BSTD-977), sorting (BSTD-974), the research agent (BSTD-972).
Until this step is in ops, a task whose result is a document is not given to DevBot.

All of it runs in headless Claude sessions on the project's own Claude account, never the API. Jev was
considered for the cheap decisions and left out: the volume is small, and client text would go to
another company.

### 1. Looper sessions run their own tests (BSTD-975)

In the sandbox listener sessions already use. Everything below is safer to build on that.

### 2. Risk rating (BSTD-970)

- Fixed rules rate the change first. The reviewer may raise the rating, never lower it. The coding
  session has no say.
- **Client repos: low risk is a short allow-list** (styling, wording, documentation). Everything else is
  high. "A small template fix" is not on it, because PHP in a template can do anything.
- **High risk everywhere:** payments, logins, permissions and personal data; changing or deleting
  stored content, and database changes; forms, emails and outside services; deploy settings, plugin
  updates and new dependencies; deleted tests; a large change; and anything the rules cannot place.
- **Internal repos add** the bots' own limits, spending, sending, and bulk changes in Asana.
- High-risk work is reviewed too, then Mark gets one line on why and a yes or no.
- It will be built in an interactive session, not by the looper: it decides what reaches Mark, and he does
  not read code, so his yes cannot be its only check.
- Before it goes live it rates past Bain Studio merges with the expected answers written down first.
  BSTD-912, which renumbered 40 Asana tasks, must come out high.

### 3. Sorting (BSTD-974, then BSTD-973 for unregistered projects)

- Sorting decides who does the task: the **coding bot** (code, and documents made from files it can
  read, such as an audit), the **research agent** (anything that needs the web), **Mark** (money, client
  emails, decisions, live sites, and design for now) or **unclear**. Mark's go back to him with the
  reason; unclear gets one question.
- It also records two answers: whether the result is code, a document or both, and whether the public
  will read it. The second one calls the copywriter.
- Only tasks that pass the existing skip rules are sorted, once each, and again only when he or PmBot
  comments. Assigning a task back to the bot without a comment is his answer too: the bot works it.
  The old backlog is never sorted in bulk.
- It asks one question at most. If his answer leaves it unclear, the coding bot takes the task.
- The sorting session has no tools. A failed sort waits; it never defaults to code.

### 4. Client projects, one at a time (BSTD-969, KF-WEB first in BSTD-968)

- Off by default, switched on per project in the registry, after the rating passes a test on that
  project's own past changes.
- Merges go to the local `develop` only, and only where `develop` deploys nothing. Nothing is pushed.
- A merge must not disturb a checkout that Mark or another session has open on `develop`.
- A merged task stays open until it is tested at release. `/review-checklist` must read that list, or
  it will be forgotten.

### 5. Research agent (BSTD-972, sources checked in BSTD-971)

- Web search and page reading only. It sees the task, and no code, Dropbox, registry or credentials. A
  web page can carry instructions aimed at an AI, so what reads the web must hold nothing worth taking.
- It runs in the looper's windows only. The listener leaves a research task for them.
- **Search queries leave the studio.** Client names and personal details are taken out of the brief
  before the session starts, by a session with no tools that rewrites the task, then by a script that
  removes every name and domain in the registry. A task that cannot be researched without them goes back to Mark.
- A script saves its document, in a folder the coding bots cannot read, because everything it wrote is
  untrusted. Coding bots read their project's Dropbox folder, and for some projects that covers most of
  the studio's files, so the folder needs an explicit deny.
- It gets its own Asana guest user, like PmBot. Assigning to it directly skips the sorting; DevBot's
  research tasks are reassigned to it, so the assignee shows who has the task.
- It will be built in an interactive session, because the looper has no web access to test it with.

### Seeing the queue

Try a saved Asana search for DevBot's open tasks with Looper Status first. A project that fills itself
is built only if that falls short, and without the tasks that cannot run.

## Consequences

- Client work goes to Mark as before until its project is switched on under section 4.
- A low-risk client change can sit in `develop` untested until the release. The "test at release" list
  and his release testing are what catch it.
- Rules that rate too much as high bring the bottleneck back. The log keeps each rating and its reason,
  so they can be tuned.
