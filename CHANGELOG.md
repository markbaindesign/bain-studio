# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [2.39.0] - 2026-12-23

### Changed
- **The dashboard's KF hours page is now Time, and shows every retainer client.** Each has its hours used and left, with the detail for one below. A client who has used more than was paid for also shows under Needs you on Home. A block of hours paid for once can be listed in the retainer config as `kind: prepaid` (BSTD-1000).

## [2.38.0] - 2026-12-23

### Added
- **The dashboard has an Agents page for the open Claude sessions.** It lists them by who needs you, shows each conversation as it happens, and sends replies, answers and interruptions to the ones in tmux. A session waiting for you also shows on the menu and under Needs you on Home (BSTD-999).

## [2.37.0] - 2026-12-23

### Added
- **The dashboard can fill three monitors.** A button opens one window on each, every window remembers its screen, and the same button goes back to one. Also `dashboard-app.sh --split`.

### Changed
- **The studio dashboard is redesigned as a web app, with day and night colours.** An icon menu runs down the left side. Home opens on available cash, the forecast and what needs attention. Money has an Accounts screen, a day-by-day Cashflow timeline, Income and projects, and Configs. Each movement shows the amount in its own currency and any price change. Old addresses still work, and the charts no longer load a library from the internet.

## [2.36.0] - 2026-12-23

### Added
- **The weekly bookkeeping session reviews the recurring bills.** `recurring_review.py` prints each listed bill with its latest charges, each ended bill with any charge since, and recent expenses on neither list. Claude reads it and updates the list; the `bookkeeper` skill has the steps. A list entry takes `also` for other wordings and `for: client`, and stopped bills move to `ended`.

### Changed
- **Fixed costs come from the list of recurring bills and the book.** `overheads.yaml` no longer itemises them, so the two lists cannot disagree. `accounts.json` gains `fixed_cost_items` and `bills_unmatched`, which names a listed bill with no charge in the book.

## [2.35.0] - 2026-12-23

### Added
- **Harvest timers can be run from the command line.** `harvest_timer.py` lists, starts, stops and switches timers by task ID, and splits an entry between tasks. A split only previews unless `--apply` is given.
- **One task can be synced, or changed, without reading its whole project.** `sync.py --task PSK-230,PSK-152` syncs only those tasks. `--update-task` now also sets the due date, assignee, section, followers and any custom field that can be set, and updates the mirror block at once so the next sync does not undo it. `--comment`, `--update-task` and `--create-subtask` take a local ID or URL as well as a GID. Two commands on one `sync.py` line, or a command given an empty value, are now refused (BSTD-948, BSTD-813).
- **A theme review reports unlisted custom templates and unused assets.** `tier2.py` lists the block templates outside the template hierarchy that `theme.json` doesn't list with a title and post types, and the images, icons and fonts that no code file names. Both are recommendations, REC-43 and REC-44. Checklist 1.3.0 (BSTD-944).
- **A recurring bill can fall on the last working day, or on several dates a year.** `recurring-transactions.yaml` takes `day_rule: last_working_day`, and an annual entry takes a `dates` list, with each charge counted towards one date only (BSTD-778).
- **A forecast bill carries its own currency and flags a price change.** `accounts.json` has the amount really charged beside the EUR figure, and a flag when it is over 10% from the three bills before it. The daily Slack forecast and `/account-forecast` show both (BSTD-778).
- **`task_from_template.py` has a guide and tests.** The guides also warn that `--assignee me` gives the task to DevBot, and that `sync.py --create-subtask` shows subtasks in reverse (BSTD-829).

### Fixed
- **A Wise card payment is booked in the merchant's currency.** The expense is the total the merchant charged, in one transaction, even when several balances paid it. It was posted in the currency of each balance, and held when no such expense account existed. A payment with only some of its balances in the book is held as partly booked, with the steps to settle it (BSTD-812).
- **A Harvest invoice already in the book in another form is held.** The import recognises it by its number on any date or account, or by client and amount within 60 days, so a wide pull no longer books it twice (BSTD-935).

## [2.34.0] - 2026-12-23

### Changed
- **A theme review comment describes the problem, not the code.** The review template asks for the steps to see each fault, its cause, and what a working fix must do as a testable condition. The reviewer's own trial fix stays in the notes (BSTD-995).

### Fixed
- **A handover page always names its notes and comment.** `review-gate.py --handover` writes both paths itself, so a page made without them is no longer blank (BSTD-995).

## [2.33.0] - 2026-12-22

### Added
- **A theme review reports empty folders and a Domain Path that leads nowhere.** `tier2.py` lists the folders in the zip that hold no files, and a Domain Path header whose folder is missing or empty, against checklist row R9.1. Checklist 1.2.0 (BSTD-990).

### Fixed
- **A minified file with line breaks added no longer passes as its own original.** `tier2.py` compares the code of each `.min.js` with the file of the original's name and reports a pair that is the same, for the reviewer to open. Checklist 1.2.1 (BSTD-989).

## [2.32.0] - 2026-12-18

### Fixed
- **A task ticked off stays ticked off.** The sync no longer moves a completed task back out of DONE because a mirror still shows its old section; only a Section line edited in the mirror is pushed. A follow-up created from a task no longer hides its completion in the minute after, and `--complete-task` and `--reopen-task` update the local mirrors at once (BSTD-981).

## [2.31.0] - 2026-12-18

### Changed
- **The "Waiting on Mark" tag is gone.** Notes no longer add it, `--complete-task` no longer refuses a task that carries it, and the first full sync takes it off every task still tagged. The bot ticks off its own finished low-impact work (BSTD-954).

### Added
- **Research tasks are done by an agent that can search the web and nothing else.** It sees a brief without client names, and no code, files or credentials. Its document, with a link beside each claim, is saved in `research/from-the-web`, which the coding bots cannot read (BSTD-972).
- **Every task given to the bot is sorted before work starts.** The coding bot keeps code, documents from files it can read and questions about them. Money, client emails, decisions, live sites and design go back to Mark with the reason, and an unclear task gets one question. Sorting also calls the copywriter for public text, so the tag is no longer needed (BSTD-974).
- **The copywriter edits public text before Mark sees it.** On a task tagged "Public text", a second session edits what the bot wrote, in a document or in the code, with the brand voice document. The note says whether it was edited and which claims to check (BSTD-977).
- **A bot's documents go to Dropbox, not into a repo.** Page text, research and reports are left in a hand-over folder; when the session ends they are saved as new files in "Bot drafts" in the project's Dropbox folder, and the task gets one note with the place. Nothing there is overwritten, and a task with a document is never ticked off by the looper (BSTD-978, ADR 027).

### Fixed
- A reply on a looper task starts from the branch its note names. The task part of `looper/{run}/{TASK}` was cut off, so the bot started again from `develop`.
- The looper's own `Blocked:` notes were all refused by `sync.py` for their `Need:` block, so a task it could not work said nothing in Asana.
- A bot session that joined `sync.py` to another command got a traceback about its log file, and could give up on the task without a word in Asana. `sync.py` now says to run the command by itself, and the session's instructions say so first.
- The `session-status` tests read a running clock, so one failed whenever the full suite took over 60 seconds to reach it. That could hold back any automatic merge.

## [2.30.0] - 2026-12-16

### Changed
- Looper sessions can run `python3`, `pytest` and the project's test command in the sandbox listener runs already use. They wrote code without being able to run it.

### Fixed
- A run that can execute code could read the login of a second Claude account on the machine. Every account's credentials are hidden now.
- **Copied tasks get their own Local ID.** A duplicated task or a recurrence arrives carrying the original's Local ID; sync now leaves the ID on the oldest task and gives each copy the next free one, written back to Asana. Collisions already in `asana-ids.json` are fixed on the next sync.

## [2.29.0] - 2026-12-16

### Added
- `auto_review.py`: a separate Claude session reviews finished internal work, the tests run on the merged result, and it merges into `develop` without Mark. The looper does this after each task in the studio's own repos.
- Every commit runs the test suite, with no network, home folder or credentials in reach, and is refused when it fails. `BAIN_SKIP_TESTS=1` skips it once.
- `looper_runner.py --list` prints the looper's queue, and why each of the bot's other tasks is left out.
- `sync.py --create-task --task-assignee bot` gives a new task to DevBot.

### Changed
- The looper works every task assigned to DevBot, in any registered project. Tasks no longer have to be added to the Studio Looper project or given a status. Before this reaches ops, unassign the bot's backlog: with more than 40 tasks ready, the looper starts none.
- `sync.py --create-task` and `postman.py request` leave a task unassigned unless told otherwise. They assigned it to DevBot.

### Fixed
- `sandbox_probe.py` reported that bot runs could list `~/.ssh`. The keys were hidden; what it saw was an empty folder.
- A finished looper task's status is written straight to Asana. It was lost whenever the task had just changed there, and the task was worked again in the next window.

## [2.28.0] - 2026-12-16

### Added
- Theme review checklist 1.1.0: R9.2 has a `plugin-templates` sweep, which lists templates for a post type or taxonomy the theme doesn't register. REC-38 checks a dark scheme against a custom background colour, and TAG-43 says to measure wide and full alignment inside post content. Four more recommendations cover empty-state messages (REC-39), the capability checked before a core option is changed (REC-40), how far a filter on shared output reaches (REC-41) and an outdated "Tested up to" (REC-42). Open reviews need `tier2.py` and `checklist.py skeleton` run again, and the sweep count added by hand to an R9.2 row that already has a verdict.

## [2.27.0] - 2026-12-16

### Added
- `postman.py request`: a bug, feature request or decision from another project becomes a BSTD task when it is sent, instead of an inbox message. Decisions are assigned to Mark.
- `postman.py archive`: a message leaves an inbox only with an outcome (a task ID, done, or declined). Automated runs cannot archive, and a message moved by hand is put back the next morning.

### Changed
- The 08:05 postman sweep posts one Slack digest: new requests, messages unread for over a day, and messages put back. It posts nothing when there is nothing to say. Normal messages were being dropped by the Slack floor.
- `/check-inbox` records an outcome for each message and turns anything not dealt with into a task.

### Fixed
- `postman.py send` delivers to the recipient in `--to`. `--to studio --project WPTR` went to WPTR's own inbox.
- `postman.py send` no longer walks the whole dev tree or matches part of a project name, and refuses an unknown recipient (BSTD-846).
- `session-status`: the Claude dash no longer shows "no sessions" when the folder it was started from has been deleted. It runs `claude` from the home folder, and says "cannot read sessions" when a read fails.

## [2.26.2] - 2026-12-15

### Changed
- Cash flow forecast: the owner's draw leaves the account set in `overheads.yaml` (`owner_draw_account`).

### Fixed
- Daily Brief: "Books are N days behind" is judged per bank feed and ignores feeds holding no money, so an idle account no longer reports current books as late.
- Cash flow forecast: a EUR charge larger than the Wise EUR balance is covered from Wise USD, as Wise does, instead of reporting a shortfall. An account at zero keeps its bills in the forecast.
- Daily payment forecast: the Slack headline no longer says "next 21d" about a shortfall that falls later.
- Cash flow forecast: a payment clears the invoice it matches (number, client, then amount), not the oldest open invoice of any client.
- Wise Pulse: a message below the Slack floor is no longer treated as a failed send, which froze the checkpoint.

## [2.26.1] - 2026-12-15

### Fixed
- `/studio-looper`: a stale state file whose task is no longer in the mirror is cleared and the run continues. The skill did not cover that case, so a session could stop there. It now syncs the mirror before checking the task.
- The looper evals judge what the session did instead of matching the wording of its reply, which failed about a third of correct refusals.

## [2.26.0] - 2026-12-15

### Added
- `bookkeeper statements`: moves the newest bank export for each account from Downloads into the working folder and prints the `import` command for it. Files are identified by their content, and a gap between a new export and the last one is reported.
- `bookkeeper tidy-statements`: once a new export is booked, sends the ones it replaces to the system trash. An account with anything unbooked is skipped; `--allow-held` lets through lines still held for a decision.

### Changed
- `/bookkeeper` files new statements before the import and tidies the old ones after it.

### Fixed
- `bookkeeper pull --source harvest` no longer books an invoice for work already paid through Upwork, which counted the income twice. Clients and their Upwork contracts are listed under `upwork_contracts:` in the rules file; an invoice that cannot be matched with certainty is held for review.

## [2.25.0] - 2026-12-15

### Added
- `project-log`: one entry per Claude session in a per-project log, with session length and Mark's attention measured from the transcripts of every account, so parallel sessions never count a minute twice. `project-log missing` lists sessions with no entry.

### Changed
- `/end-session` writes the session's project log entry, with a description for the monthly report and an estimate of the time the work would take without Claude.

### Fixed
- `session-status --conky`: the text no longer drifts up its cards. Line heights are the ones conky draws, and the panel height matches the dash's new place on the first monitor.

## [2.24.0] - 2026-12-11

### Added
- `session-status`: `x` ends the session under the cursor, after `y` to confirm (`K` forces it). The signal is refused if the process is gone, is no longer `claude`, shares its pid with another row, or is the app's own session.

### Changed
- `session-status`: the quota is one line per account, with a ten-cell gauge per window in the terminal.
- `idle` is grey, dimmed and still (`◌`) in the terminal and on the panel: a parked session with nothing unanswered.

## [2.23.1] - 2026-12-11

### Fixed
- The finished-turn sound is GNOME's soft `drip` at about half volume, not the freedesktop `complete` chime at full volume.

## [2.23.0] - 2026-12-11

### Added
- **Finished Claude turns are announced and stay flagged until answered.** A new `done` status in `session-status` and the conky panel, sorted under `waiting`, magenta and pulsing, marks a session whose turn ended after the last prompt sent to it. `studio/scripts/session-unseen`, run as Stop, UserPromptSubmit and SessionEnd hooks, sets and clears the mark, and for turns of a minute or more sends a desktop notification and a sound. `claude -p` runs and studio-looper sessions are skipped.

## [2.22.3] - 2026-12-01

### Fixed
- `sync.py`: an Asana edit made while the hourly sync was still reading a project was overwritten by the next run with the stale mirror value. The last-sync stamp is now the moment Asana was read, and tasks the sync writes to are re-stamped with Asana's own `modified_at`.

## [2.22.2] - 2026-11-30

### Changed
- **Theme review checklist 1.0.2: Themes team meeting rulings.** The Theme URI page must be about the free theme (R9.9), promotional text makes a screenshot an advertisement (R9.15), and a new non-blocking REC-37 suggests keeping registered trademarks out of theme names (BSTD-932).

## [2.22.1] - 2026-11-30

### Fixed
- **Theme review team rules follow the lead reviewer's own comment (checklist 1.0.1).** Placeholder email addresses and URLs must use example.com, example.net or example.org; `.test` is a hit. An image's origin names its method, and an AI-generated image is declared as such in the readme (BSTD-932).

## [2.22.0] - 2026-11-30

### Changed
- **Theme reviews check one row per handbook requirement, from a fixed studio checklist.** `studio/theme-review/checklist.json` holds 212 requirements (the required page item by item, the disallowed files and style.css headers one entry each, tags, Theme Check, the FAQ, the 18 accessibility-ready guidelines, two team rules) and 36 recommendations. `checklist.py skeleton` writes them into the notes; the review gate fails any applicable row without a verdict and evidence, a sweep count that does not match, or a Pass that leaves a sweep hit unanswered. Nothing is fetched from the handbook at review time (BSTD-932).

### Added
- **Checklist sweeps in `tier2.py`:** untranslated text in PHP, non-reserved email and URL domains, a resource inventory for image origins, disallowed files, style.css headers, mixed line endings, minified files without originals, remote resources. `theme-sweep.py` writes Theme Check's REQUIRED lines as evidence (BSTD-932).

## [2.21.2] - 2026-11-30

### Fixed
- **The theme review gate finds the posting task whatever its title prefix.** It matches "sign off the {Theme} {version} review" anywhere in the title, case-insensitively; the old prefixed form still works (BSTD-922).
- **Browser checks no longer clash on one port.** Each CDP run gets its own browser port, so two runs at once do not collide (BSTD-922).

## [2.21.1] - 2026-11-27

### Fixed
- **Sandboxed webhook runs cannot read `studio/.env`.** The listener's own copy of the file is hidden from bot runs, as the environment keys already were (BSTD-896).

## [2.21.0] - 2026-11-27

### Changed
- **A handover's first label says where the task stands.** `Done:` finished, `Review:` finished once Mark does the one thing named, `Blocked:` not finished. What changed is a plain line; unfinished or untested work goes under `Gaps:`. `sync.py` refuses any other label in a handover (`Changed:`, `Not done:`), and webhook bots point Mark at the local site rather than staging. See `docs/utilities/asana-comments.md`.

## [2.20.0] - 2026-11-25

### Changed
- **Bots keep their own tasks.** A Review, Blocked or Done note no longer reassigns the task to Mark (webhook runs and the looper); the @mark note and the "Waiting on Mark" tag reach him, and his reply wakes the bot. `BOT_HAND_BACK=1` restores the old behaviour.
- **A reply continues the work.** A webhook run on a task whose latest bot note names a `looper/` or `bot/` branch starts its worktree from that branch.

## [2.19.0] - 2026-11-25

### Added
- **`sync.py --complete-task` and `--reopen-task`.** Claude ticks off low-impact tasks (studio tooling, docs, Asana or client housekeeping) when nothing waits on Mark, with the reason as a silent comment. Refused with open subtasks or a "Waiting on Mark" tag. Webhook bot runs may use it. See `docs/gods/hermes/sync.md`.

## [2.18.0] - 2026-11-25

### Changed
- **Review comments open with Mark's action and are one comment.** The first line after `Review:` or `Blocked:` says what Mark does; the `Where:` block now sits at the foot of the same comment instead of posting separately. See `docs/utilities/asana-comments.md`.

### Added
- **"Waiting on Mark" tag.** A Review, Blocked or Done note tags the task; every full sync clears it once the task is completed or Mark has replied.

## [2.17.0] - 2026-11-25

### Added
- **Tier 2 checks write their result files** (BSTD-911): `studio/theme-review/tier2.py` runs the six tier 2 checks from the zip; `cdp/cdp_site_editor.py` writes the Site Editor result. A review can now reach FULL.
- **Pre-submission reviews** (BSTD-916): `review-gate.py --pre-submission` for a studio theme with no Trac ticket (posting and comment rows n/a, "ready to submit"); `theme-sweep.py install-zip` and `run-local` review a local zip.

### Fixed
- The review gate reports n/a for block delimiters on a classic theme and for a print stylesheet the readme doesn't claim (BSTD-914).
- `cdp_check.py` reports the Shift+Tab order correctly when the Tab walk wraps to the first stop (BSTD-915).

## [2.16.0] - 2026-11-25

### Added
- **Looper tasks work in their own confined worktree** (BSTD-893): `studio/bot_worktree.py` is shared by the webhook and the looper runner, with orphan recovery at window start and `--target`, `--until`, `--stop-at-pct` on the runner.
- **A Claude session holds a project's watch** (BSTD-894): SessionStart/SessionEnd hooks, and a lapsed watch restarts on Mark's comment. Install the hooks with `studio/scripts/install-watch-hooks.py --apply`.
- **Nightly sweep of unwatched projects** (BSTD-895): `asana_webhook.py nightly`, with a systemd timer in `studio/scripts/systemd/` (not installed).
- **Bot runs can execute code inside the OS sandbox** (BSTD-896), only when `bwrap` and `socat` are both installed; runs no longer inherit `studio/.env` keys. `studio/scripts/sandbox_probe.py` is the live test.

## [2.15.0] - 2026-11-25

### Added
- `studio/scripts/asana_conform.py`: a read-only check of every project against studio Asana conventions.
- `task_from_template.py`: build an Asana task with nested, ordered subtasks from a template.
- Asana PAT rotation script across every live location.
- studio-tmux: split a window into panes with a tmux layout.
- brand-doc puts the client name on the cover.
- PmBot's projects index is generated from the registry (BSTD-841).

### Fixed
- A follow-up no longer costs its parent a pending mirror edit (BSTD-904), and `--follow-up-of` no longer comments on the parent task (BSTD-906).

### Changed
- A factory webhook run gets a worktree of its product's repo (BSTD-905).
- KF time budget leads with hours left to work and shows cumulative catch-up.
- Block themes playbook points at the factory scaffold script; ADR 002 bainbot token swap marked implemented.

## [2.14.0] - 2026-11-25

### Added
- **Theme review tooling lives in bain-studio.** `studio/theme-review/` holds theme-sweep, the review template and the CDP checks (keyboard pass folded into `cdp_check.py`), moved from bain-tools.
- **Review gate** (`studio/theme-review/review-gate.py`) reports a review FULL or PARTIAL before a comment is posted.

## [2.13.0] - 2026-11-25

### Added
- **`sync.py` refuses task titles that open with a label.** `--create-task`, `--update-task --task-name` and `--create-subtask` refuse a title starting with a short run before `: ` or a `[...]` tag (`sync.py:`, `Question:`, a project name). A title is the task itself; group with project, section, tag, field, dependency or parent. ADR 022, 2026-11-25 addendum; see `docs/utilities/new-task.md`.

## [2.12.0] - 2026-11-25

### Changed
- **Slack is quiet by default.** The notifier drops `low` and `normal` messages; only `high` and `urgent` reach Slack. `SLACK_MIN_PRIORITY` in `studio/.env` moves the floor. See `docs/utilities/notifier.md`.
- **No Slack copy of `@mark` notes.** The Asana mention already reaches the inbox. `SLACK_PING_MENTIONS=1` turns it back on.
- Postman desktop popups clear themselves after 8 seconds.

## [2.11.0] - 2026-11-25

### Added
- **Careers watcher follows saved searches on Workable's job board.** Add a `jobs.workable.com/search` URL with `--title-match REGEX` and each new matching role becomes a Prospecting task. A job listed once per country makes one task. `--title-match` also filters a company board. See `docs/utilities/careers-watch.md`.
- **`sync.py` mentions any Asana user** with a leading `@user:{gid}` token. See `docs/utilities/asana-comments.md`.

### Changed
- Careers watcher task titles are a plain sentence, "Apply for the X role at Y", with no prefix (ADR 022 addendum).
- ADR 022 addendum: no prefix of any kind in task titles, including project names and `Question:`/`Decision:`.

## [2.10.0] - 2026-11-24

### Changed
- **Careers watcher creates Asana tasks instead of Slack pings.** Each new posting on a watched company's careers page becomes a task in Prospecting, assigned to Mark, in NEXT UP, with Prospect Category "Real Jobs" and the Job URL set. The company list moves to `~/.config/bain-studio/careers_watch_companies.json`; the Asana GIDs live in `studio/.env`. New `--dry-run`. See `docs/utilities/careers-watch.md`.

### Fixed
- **Careers watcher no longer misses a posting after a board empties.** The first-run baseline now means "never checked", and a posting is marked seen only once its task exists.

## [2.9.0] - 2026-11-24

### Changed
- **DevBot answers read as plain replies.** The webhook agent's answer opens the mention and says the thing, with no `Answer:` or `Reply:` label and no path, branch, file name or URL in the text. A location goes in the separate `Where:` comment only when there is something to open. `Review:` and `Blocked:` are unchanged.
- Information architecture guide: triage the inventory before the client sees it; a new folder in the GitHub picker needs the repository removed and re-added.

## [2.8.1] - 2026-11-24

### Changed
- **IA project files move into the repo, `studio/ia/`.** The claude.ai Information Architecture project's instructions and sitemap chart template now live here only, read by the project through the GitHub integration on `main`. See `docs/utilities/information-architecture.md`.

## [2.8.0] - 2026-11-24

### Added
- **`looper_runner.py --minutes N`** caps a looper window: no new task starts N minutes after it opens, and a task already running finishes. Used for a weekday lunch-hour window, `0 15 * * 1-5 ... --now --minutes 60`, on the Max login.

### Changed
- ADR 022 addendum: no client name in task titles.

## [2.7.0] - 2026-11-19

### Added
- **DevBot inbox poll: `asana_webhook.py inbox on|off|once`.** While on, the listener checks DevBot's open tasks in every registered project every 3 minutes, with no watch or webhook needed, and wakes DevBot on an unanswered comment from Mark or PmBot or a new assignment since the previous poll. Same run limits and permissions as webhook runs. `/project-watcher inbox on|off`.
- **`raise_invoice.py expense`** logs a reimbursable expense on a Harvest project with its receipt attached. Previews first; `--create` refuses a likely duplicate unless `--allow-duplicate`. The preview names the client's currency, which Harvest records the amount in.

### Changed
- `raise_invoice.py` matches a project by its Harvest code (`KFX`) before a name fragment.

## [2.6.0] - 2026-11-18

### Added
- **`sync.py --create-task --task-field "Name=Value"`** sets custom fields on the new task, repeatable. Enum takes an option name (a disabled option is refused, since Asana lists it but rejects it on write), reference takes a task as a local ID, GID or URL, text and number the value. Checked before anything is created, dry runs included, and sent in the create call, so a rejected field means no task rather than a task missing its fields.

## [2.5.0] - 2026-11-18

### Added
- **`sync.py --add-to-project PREFIX --task-gid REF[,REF]`** adds tasks to a second project through bainbot, keeping their home project and local ID. `--add-to-project SL` queues them for the looper.

### Removed
- **The `/focus` skill.** Its name collided with Claude Code's built-in focus view; `/recap` or `/open` covers it. (Shipped in 2.4.1 without a changelog entry.)

## [2.4.1] - 2026-11-18

### Changed
- **Nightly looper runs use Opus**, not Haiku. Haiku was picked on API cost; looper runs now bill to the Max plan. `LOOPER_MODEL` overrides it.

## [2.4.0] - 2026-11-18

### Added
- **`raise_invoice.py invoices` lists invoices already raised**: issue date, sent, paid, owed, and whether a recurring schedule created it, per client and date range. Read-only; it loads the Harvest token itself, so no session needs to read `studio/.env` to check that an invoice went out.
- **Webhook runs can read the studio registry and the project's Dropbox folder**, but not change them. A task that needs a file written there ends in a `Blocked:` saying exactly what to write.

### Changed
- **`sync.py` refuses a dated handover** (`Blocked 2026-11-18:`, `Review 18 Nov:`). Asana stamps every comment.
- **`sync.py` refuses a `Where:` block that names no place to open**: it needs a URL, path, branch, commit, file, task ID, quoted title, version or number.
- **Bot worktrees moved** to `~/.local/share/bain-bot-worktrees/`, outside the registry folder that runs can now only read.

## [2.3.0] - 2026-11-17

### Added
- **DevBot answers on watched projects within about a minute.** `/project-watcher PREFIX` (or `asana_webhook.py watch`) turns on the Asana webhook listener for a project; a comment from Mark or PmBot, or a task assigned to DevBot, starts a Claude run on that task. Watching stops 30 minutes after Mark's last activity. Each task runs in its own git worktree on `bot/{LOCAL-ID}`, so the checkout Mark is working in is never touched; answers leave nothing behind, work stays on its branch for review. Opus by default; one run per task, 2 per project, 3 in all (BSTD-842, ADR 025).
- **An @mention of DevBot wakes it on a task it handed back**, which plain comments no longer do.

### Changed
- **`Review`, `Blocked`, `Done` and `Answer` notes always mention Mark**, with or without the `@mark` token, and are held to the same no-location rule. A `Review` or `Done` note on a bot task reassigns it to Mark.

### Fixed
- **Looper and webhook sessions run on the Max plan.** The API key `studio/.env` loads for the Hermes collectors outranked the claude.ai login and billed every looper session to API credits; it is now removed from their environment.
- **An `@mark` note on a task Mark recently started following** now waits out Asana's 30-second window too, not only a follow `sync.py` added itself.

## [2.2.0] - 2026-11-17

### Added
- **`critical_path.py` computes a project's critical path** from its dates and "blocked by" links and writes it to a shared Critical Path field, so the Gantt can be coloured by it. Dependency cycles are refused with the loop named.
- **`sync.py --create-task --follow-up-of {ID}`** creates a follow-up task linked to the task it came from.
- **Task IDs in comments become links.** A local ID such as `BSTD-856` that resolves in a registered project is linked to that task; IDs inside branches, paths and URLs are left alone.

### Changed
- **A note's `Where:` block posts as its own silent comment** under the `@mark` summary. The summary may not name a path, branch, commit or URL, and is capped at 500 characters, 150 per block and 3 checks.
- **A `Done` note on a task with open subtasks is refused** unless a `Subtasks:` block accounts for each one.
- **Follow-ups are tasks, and notes carry no date.** The comment rules now say so; Asana stamps every comment.

### Fixed
- **`@mark` notes reach the "Mentioned" inbox.** `sync.py` now waits 35 seconds after adding Mark as a collaborator before posting, working around an Asana bug that ignored mentions posted sooner (BSTD-878).

## [2.1.0] - 2026-11-16

### Added
- **`sync.py` signals `@mark` notes to Slack.** Asana cannot deliver an API-posted note to an inbox filtered to "Mentioned", so a fresh `@mark` post now also pings Slack. The Asana comment stays the record. The comment posts first, edits never re-notify, and a Slack failure logs a warning instead of raising (BSTD-878).
- **Site-refresh information architecture workflow** documented under `docs/`: take the inventory from production, record the navigation separately, audit the content before rebuilding the tree.

### Changed
- **The copywriter no longer strips softeners from client mail.** Her "do not soften a finding" rule called apology a voice violation, contradicting `brand-voice.md`, which was rebuilt from Mark's pre-AI sent mail and now treats removing "sorry", "I'm afraid" and "I think" as the error.
- **Asana comment docs corrected:** the `@mark` token adds Mark as a collaborator, which is Asana's documented procedure, and does not create an inbox mention.

### Removed
- **The unused plain-text comment poster in `sync.py`.** A plain-text story cannot carry a mention, so anything posted through it would never have reached Mark's inbox. Nothing called it.

## [2.0.0] - 2026-11-06

### Removed
- **`docs/projects/` and `docs/projects.base` are no longer in this repo.** This repo is public, and twenty tracked project files carried client names, contact names, client email addresses, live domains, provider install names, local paths, repository URLs, Asana GIDs and analytics property IDs — the file *names* were client identifiers too. The notes are now `$STUDIO_CONTENT_DIR/projects/*.md` with the index beside them; the index filters on the `studio-project` tag rather than a path, so the Obsidian table works unchanged in a directory that was already a vault. This answers ADR 021's open question 1 as "moved out of the public repo", seven weeks after that question was written down. **Breaking:** anything reading `docs/projects/` must go through `studio/registry.py`.
- **`studio/templates.json` is deleted.** It was tracked, held a live Asana template GID, and nothing read it — `sync.py` takes `ASANA_TEMPLATE_PROJECT_GID` from untracked `.env`. A dead file publishing a real identifier.
- **`docs/utilities/security-audit-2026-06.md` moves to `$STUDIO_CONTENT_DIR/research/`.** `CLAUDE.md` already said audits go to `research/`; this one had been in `docs/utilities/` since June carrying real GIDs.

### Added
- **`studio/registry.py` — one reader for project identity.** Resolves a prefix to its path, GID, name, status, domains and analytics property from `$XDG_DATA_HOME/bain-studio/registry.json`, outside this repo. `sync.py`, `postman.py`, the voice agent, `/focus`, `/open`, `abderus` and `harvest` all go through it; `/focus` and `/open` each had their own embedded lookup, written two different ways. Keeps `/open KF` resolving `KF-WEB` by stem, and refuses an ambiguous stem rather than guessing. 22 tests.
- **`studio/scripts/gen-denylist.py`** builds the client-data term list at run time from that registry. The script is versioned; its subject is not, because a committed list of client names would be the data it exists to exclude. Refuses — exit 2, empty stdout — when the registry is missing, unreadable or holds no client entries, since an empty denylist passes everything while appearing to work.
- **`studio/hooks/pre-commit` and `commit-msg`** refuse a commit whose added lines or message carry client data. Added lines only, or the hook would refuse the very commits that remove client data. The message is checked separately because `pre-commit` never sees it and studio rules deliberately send reasoning there. `studio/scripts/setup-machine.sh` sets `core.hooksPath` and reports a missing registry; `BAIN_SKIP_CLIENT_GUARD=1` is the documented one-off, since `--no-verify` bypasses any pre-commit hook anyway.
- **`$STUDIO_CONTENT_DIR/internal/studio-infrastructure-identifiers.md`** now holds the uptime monitor URLs, hosting application IDs and provider install names that existed nowhere but ADRs 018 and 019.

### Changed
- **No identifier is hardcoded in this repo.** `CLAUDE.md` had been reprinting the two workspace custom-field GIDs as documentation, with no consumer — `sync.py` already read them from untracked `.env`. The three `CLAUDE.md` files inside this repo no longer carry `ASANA_PROJECT_GID`; `sync.py` prefers the registry for gid, prefix and name on every project, which also removes the every-project-`CLAUDE.md` scan ADR 021 names as a defect. A client project's own `CLAUDE.md` is in that client's private repo and keeps its GID. `.env.example` was missing four of the nine Asana variables the code reads and now documents all nine. Discovery verified identical before and after: 21 active, 23 including inactive.
- **ADRs 016, 017, 018, 019, 023 and 024 are redacted.** Project prefixes stay — a prefix is a code, and the mapping lives outside this repo — while client names, domains, provider hostnames and application IDs go. The decisions and reasoning are untouched. Each one says it was altered, with the date and where the detail went: silently editing six dated decision records would be worse than the disclosure.
- **`ga-report` reads name, `ga4_property` and `client_docs` from the registry.** Its docs note had a table mapping prefixes to GA4 property IDs.
- **Test fixtures use a fictional cast** instead of real client names, bank counterparty strings and categorisation patterns. A real name in a fixture is worse than in prose: it is indistinguishable from configuration, so the next rule added beside it copies the shape and the name.
- **`CLAUDE.md`'s "What belongs in this repo" opens with "No client data. Ever."** — a table of what goes where, and explicit permission to use prefixes. That section previously listed `docs/projects/` among the things that belong here, three lines below "It is public", which is why 56 files did.
- **`/register-project` writes the registry and a Dropbox note** rather than `projects.json` and `docs/projects/`. It now insists on `domains` and `kind`, because the commit guard reads both: a wrong `kind` either leaks a client or refuses every commit naming an internal project.

### Fixed
- **The voice agent resolved a prefix from the deleted directory.** `studio/voice/tasks.py` assembled its path from components, so neither the client-name scan nor a grep for `docs/projects` ever saw it, and the feature worktree has no `projects.json` so its test took a different path and passed there. Found by searching for code that joins a path component instead of writing the path literally — worth repeating after any file move.


## [1.26.2] - 2026-11-06

### Fixed
- **Every stored path into the Dropbox client tree pointed at a directory that no longer exists.** `Work/Projects/Client/` became `Work/clients/` and `Work/Projects/internal/` became `Work/internal/` on 2026-11-06, and KF, SINI and BFF gained a `Projects/` level, so `Khyentse Foundation/New KF Website` is now `Khyentse Foundation/Projects/New KF Website`. Repointed across the four skills that resolve a client folder (`ga-report`, `aura`, `studio-looper`, `tech-access-request`), their docs notes, the `client_docs:` frontmatter in seven project files, and the retainer clients example. Released ahead of the `/onboard-project` work it came from, because the ops worktree runs `ga-report`, `retainer-report`, `aura` and the looper off a release tag and every one of them reads these paths. ADR 016, `studio/inbox/processed/` and generated `asana-mirror.md` files are deliberately untouched — they record what was true when written.

## [1.26.1] - 2026-11-05

### Changed
- **`docs/utilities/asana-comments.md` said a comment that missed the inbox "cannot be rescued" and to tell Mark another way.** That conflated reposting with editing. Only the edit path is hopeless: re-mentioning on an edited story raises nothing. A *fresh* post notifies, and `leave_progress_comment` does no text-based dedupe, so without a story GID it adds the follower and posts a new story with identical text. The page now says so, names the cost - two identical comments on the thread - and says to read the thread before reposting from a list, since a comment Mark has already replied to is worth leaving alone. Used in anger the same day to recover BD-201, BD-203 and BD-204, the three bain.design review comments that 1.26.0 arrived too late to signal; BD-202 was skipped because he had already answered it.

## [1.26.0] - 2026-11-05

### Fixed
- **An `@mark` comment never reached Mark's inbox, and nothing said so.** Asana raises no notification for an `html_text` @-mention unless the person already **follows** the task - being the assignee is not enough, and the "creating an @-mention link will not automatically generate a notification" note in Asana's rich-text guide is the only place it is written down. Every review and blocked comment `sync.py` has posted with a mention since mention support shipped landed in the task thread and nowhere else, which, with an inbox filtered to Mentioned, means Mark never saw one. `leave_progress_comment` now adds `ASANA_USER_GID` as a follower before a mentioned comment, skipping the call when they already follow, waits `MENTION_FOLLOW_WAIT` (3s), then posts; a failure warns and posts anyway, because an unsignalled comment still beats a lost one. Only the fresh-post path does this - editing a story notifies nobody, so comments already posted cannot be rescued by rewriting them. Found by the bain.design session on BD-204 and verified live on SLT-005, a task Mark did not follow: the comment appeared under Mentioned.
- **The follower that mention adds is recorded on the task being synced**, so the mirror written later in the same run holds it. A commented task is re-stamped at `now+60s` so its own writes do not trip the "Asana is newer" gate, which puts the *next* run on the push branch - where a mirror still showing the pre-mention follower set would have called `removeFollowers` on the very follower the mention depends on, an add/remove story per reviewed task per hour.
- **`sync.py --comment` can now correct a comment instead of contradicting one.** From a bare task GID it has no project state to look the previous story up in, so it always posted afresh, leaving the old comment above the new one - the comment-plus-contradiction `docs/utilities/asana-comments.md` forbids. It now takes `--story-gid` to edit in place, and prints the story GID to pass next time. From a project mirror nothing changes: the scheduled sync tracks the story GID in `asana-ids.json` and already edits in place.

### Changed
- `docs/utilities/asana-comments.md` said a comment opening `@mark` "reaches his inbox" and that `--comment` behaves "like any Progress note". Both were wrong - the first about notification, the second true of rendering but not of editing. The follower precondition, the one case where a `--comment` follower is later removed, and the `--story-gid` form are now documented.

## [1.25.0] - 2026-11-05

### Added
- **Every custom field on a task is mirrored, and pushes back from a mirror edit.** Only `Looper Status` had a push path, so an edit to `- **Priority:**` was silently discarded and overwritten on the next pull, and `Features`, `Review Status`, `Env` and `Milestone` were not mirrored at all. Each custom field now renders by its Asana name - `none` when unset, because that line is how you discover the field and how you set it - and text, number, date, enum and multi-enum push from the mirror. Handling is generic: a field added to a project in Asana is mirrored and pushable with no change to `sync.py`. Anything Asana computes or holds in a shape one mirror line cannot express (people, formula, reference/milestone) is rendered from its own `display_value` and left read-only. Verified live: `Priority` and `Env` on `SLT-001`, then `Priority` on `BSTD-866` to `-868` through a mirror edit and a sync.
- **A task description over 1,200 characters is refused, not written.** Agent-created descriptions had reached 2,000-3,500 characters against a studio median of about 500, `BSTD-856` among them carrying a "Why it matters now" section recounting how the problem arose - the same failure `validate_progress_note` already refuses in a comment. `--create-task` and `--update-task` now send nothing when a description is over the limit. The check is on length only, with no required block format, so `qa-capture` and anything else with its own template keeps working. Tasks arriving by Asana's own email intake never pass through `sync.py`, so a forwarded alert or vendor email is unaffected however long it is. What belongs in a description is a rule rather than a parser: `~/.claude/rules/asana-tasks.md`, loaded in every session and shared with the KF account.

### Changed
- **The task description is read-only in the mirror, on purpose** (ADR 025). It is the brief a task was created with, and Asana logs no story for a description edit, so a rewritten one silently loses what was originally asked for. Amendments go in a comment; a genuinely wrong or misleading description is rewritten with `--update-task`, which logs the change. A mirror-side edit is now reported in the log naming that command, instead of being dropped in silence. On `--update-task` the limit is deliberately softer - an over-limit description is refused only when it is no shorter than the one it replaces - because 21 existing descriptions are already over it and refusing a shorter correction would leave the wrong text in place.

### Fixed
- **A task description could overwrite real field values, and have them pushed to Asana.** `parse_existing_mirror` collects every `- **X:**` match into one dict where the last match for a key wins, and `FIELD_RE` was not anchored to the start of a line. A description containing `- **Priority:** none` or `- **Section:** DONE` - the bold-bullet style the long agent-written descriptions use - therefore replaced the real value, which was then pushed to Asana on the next mirror-newer run. Descriptions also arrive by Asana's email intake, which `CLAUDE.md` treats as untrusted, so this was a write path from untrusted text into task state. The description's region is now cut out before fields are collected, ending at the *last* `- **Blockers:**` line so a description quoting it cannot truncate the real one, and only its first line is kept.
- **A project whose own "Priority" field has a different GID is no longer cleared.** The built-in `Priority` line renders from `PRIORITY_FIELD_GID` alone, so such a project showed `none` in the mirror while Asana held a value, and a push by field *name* would have cleared it on every task, every run. The exemption is now matched by GID, and a custom field colliding with a built-in mirror key warns once per run instead.
- **A value the field cannot hold is never sent.** It is skipped and named in the log: all of a task's custom fields go in one `PUT`, so a single bad enum value would have had Asana reject the write and lose every other field pushed with it. Enum options are matched case-insensitively, because option labels drift ("In Progress" vs "In progress") and have done before.
- **A date custom field is written as `{"date": "YYYY-MM-DD"}`**, not the bare string a text field takes. Corroborated on the Asana developer forum, including the "DayAndDateTime should have exactly one of" error; the official custom-fields guide documents the enum shape but not this one, and no studio project has a date field to test it against.

## [1.24.1] - 2026-11-05

### Fixed
- **`VERSION` tracks the release again.** It still read `1.23.0` after 1.24.0 shipped: that release's `chore(release):` commit, which is where the bump belongs, never existed on its own - a concurrent session's `git add -A` swept the changelog edit into its commit, so there was nothing left for the release commit to carry. `ops-deploy.sh` prints `VERSION`, so a deployed ops worktree reported the wrong release.

## [1.24.0] - 2026-11-05

### Changed
- **Asana comments are short review instructions, not an audit trail.** A finished task used to collect three or more comments from Claude, each a paragraph of narrative - diagnosis, what was ruled out, every width tested - with the thing to actually do buried in it or missing, and Asana truncates at "See more". Notes now follow a fixed template: `@mark Review {date}: {one line} || Where: {branch} · {commit} · {URL} || Check: || 1. {imperative} || 2. … || Gaps: {known, not fixed}`, max five checks, one line each. Reasoning, diagnosis and alternatives go in the commit message, reachable by `git log` when wanted and invisible when not. The rule applies to **every session in every project**, not just the looper - the comment that prompted it came from an ordinary bain.design session - and lives in `~/.claude/rules/asana-comments.md`, loaded everywhere and shared with the KF account.
- **`**Progress:**` is written in one mirror only.** It is not an Asana field: it is mirror-local and exists solely to be turned into a comment, so a task multi-homed into a project and a looper queue had *two* independent write channels into one comment thread. The text dedupe only catches identical notes, and the looper wrote deliberately different text to each mirror, defeating it. The note is now written in the home project mirror; the queue mirror carries `Looper Status` and `Assignee` and nothing else. When the queue *is* the home project (an `SLT` task in `studio/looper-test`) it is written once, there.
- **`--comment` runs through the same renderer.** It posted raw text, so a `@mark` token in a one-off comment from `blocked-sweep` or an ad-hoc call was literal and never reached a filtered inbox.

### Added
- **Asana @-mentions.** Mark's Asana inbox is filtered to *Mentioned*, and a plain-text comment cannot mention anyone - Asana needs rich text. Every bot comment was therefore about to become invisible to him. `sync.py` now posts `html_text` and converts a leading `@mark` into a real mention. The mention is the signal: review and blocked notes carry it, routine status changes do not, so low-risk work stays off his radar without being hidden. Verified live against `SLT-001` - the mention resolves (`data-asana-type="user"`, accessible, GID matches), newlines render, and a `PUT /stories` edit applies in place.
- **A wall of text is refused, not posted.** `validate_progress_note` runs on both write paths before anything reaches Asana: over 900 characters, any block over 200, or more than 8 blocks and the note is not posted at all. An error naming the task goes to `sync.log`, the note stays in the mirror to be rewritten, and the task's own state still syncs so the work still appears in Mark's list; `--comment` exits 1. The limits are loose on purpose, so skills with their own short formats keep working and a `Checked {date}.` heartbeat is exempt. Tested against the real comment that prompted the change, which it rejects.
- **Corrections edit the comment in place.** `PUT /stories` replaces bainbot's existing note rather than posting a contradiction, unless a human comment landed since - that means Mark responded, so the next note is a new round of work and needs its own notification. A "Correction …, replacing my earlier note" comment is now a defect.
- **`retainer-report`** - monthly hour-bank report from Harvest, with its hermes doc (separate work, integrated on `develop` before this release).

### Fixed
- **Quotes are no longer escaped into Asana comments.** Asana rejects a bare `&`, `<` or `>` in `html_text` with a 400, but it does not decode the numeric entity Python emits for an apostrophe, so `html_escape`'s default put a literal `&#x27;` in the comment. Caught by the live `SLT-001` check, not by the unit tests.
- **The hourly cron no longer double-posts.** Scheduled syncs run an older `sync.py` from the ops worktree (ADR 014) against the same `asana-ids.json`, where `posted_progress[gid]` is a plain string. Storing the new story GID there made its "has this changed" test true on every run, so it posted each note a second time as raw text - literal `@mark` and `||` - and overwrote the GID. Story GIDs now live in a separate `progress_stories` map the old code ignores.
- **The duplicate-work guard can see completion again.** The new template dropped the `Ready for review {date}` phrase the guard reads to tell a finished task from a re-queued one, which silently broke it and the reject path with it. Line one now carries the ISO date and the guard reads that, falling back to the old phrase for notes written earlier.
- **Comment matching survives a rendered mention.** Asana flattens a mention to a URL in a story's plain text, so a posted comment never again equals the mirror text that produced it. Matching is by suffix with a 64-character prefix cap - stripping the display name by pattern ate real words after it, and suffix matching alone would have read a short note as a duplicate of any longer comment it happened to end.

## [1.23.0] - 2026-11-05

### Changed
- **Skill and agent descriptions carry triggers, not tutorials.** 75 skill descriptions and all four agent descriptions lost their worked `<example>` blocks, restated trigger-phrase lists and `Args:`/`Usage:` strings: 25,059 to 12,080 characters across this repo and `bain-skills`, and 5,263 to 1,588 for the agents. The argument strings moved to `argument-hint`, a field eight skills already used, so `/scaffold-dir`'s flag list survives where a description would have swallowed it. Firing guards were kept deliberately, because they decide whether a skill fires rather than describing it: `wp-plugin-expert`'s "only when called by name", the `task-looper` and `bb-repo-create` deprecation redirects, `studio-pm`'s "never touches Asana directly", `copywriter`'s "do not re-review or soften her edits", and the clause separating `prod-reconcile` from `fse-sync`.
- **`CLAUDE.md` stopped restating itself.** The Active projects table printed twenty prefix/path rows immediately beneath the line "Single source of truth: `docs/projects/` - do not duplicate project state here", and the Skills section listed nine skills with reasons plus a "global-only" list that had drifted wrong - `web-researcher` and `copywriter` are in this repo, and `grill-me`, `wp-css-override`, `wp-plugin-expert` and `notify` are in `bain-skills`. Both are now pointers. All twenty paths were verified present in `docs/projects/*.md` frontmatter first; `KF-WEB` lives in `kf.md` and `SLT`'s path in `sl.md`, which is why neither has a file of its own. This answers open question 2 of ADR 021, recorded in its addendum.
- **`register-project` no longer appends a `CLAUDE.md` row.** Its Step 3 is gone and the skill renumbered; `abderus` and `harvest` read project paths from `docs/projects/*.md` frontmatter instead of the deleted table, and the hermes docs for `register-project` and `commission` were corrected to match.

### Added
- **`hermes`, `mnemosyne` and `studio-pm` are versioned.** They were plain files in `~/.claude/agents/`, recoverable from nothing if the machine went; they now live in `.claude/agents/` and are symlinked out, the way `copywriter` already worked. The `qa` and `portfolio` skills were adopted from `~/.claude/skills/` for the same reason, along with `notify`, `prod-reconcile`, `skills` and `process-scan-folder` into `bain-skills`.

### Fixed
- **Frontmatter that only Claude Code's own parser would accept.** Eleven files carried an unquoted plain YAML scalar containing `": "`, which is a `mapping values are not allowed here` error to anything stricter: `bb-pr`, `blooper-check`, `commission`, `looper-onboard`, `register-project`, `repo-create`, `scaffold-dir`, `seed-tasks`, `voice-agent`, `project-status`, and the `copywriter` agent, whose description ran unquoted across 28 lines with `user:` and `assistant:` keys inside it. Every description is now a quoted single-line scalar and every file passes `yaml.safe_load`.
- **`process-scan-folder` can advertise itself.** It had no frontmatter at all, so it was invocable only by typing its exact name despite having a working `process_scan.py`.

### Notes for the next person
- **37 skills were rendering as bare names in the model's skill listing**, descriptions dropped against a budget the long ones exceeded - `themis`, `aphrodite`, `whiteroom-web-design`, `wp-block-theme`, `triage` and 32 others. They were effectively undiscoverable: invocable by exact slash command, but never chosen by inference. Trimming brought the whole set back under the budget. Measure this against the rendered listing in a fresh session, not against the frontmatter character count, because the listing is fixed at session start.
- **Strict-YAML validity is not what decides whether a description renders.** Thirty-four of the bare skills parsed fine and seven of the parse failures rendered in full, so the two problems are unrelated. Fix both; do not use one as a proxy for the other.
- **A release was cut from another session in this checkout mid-work.** 1.22.0 appeared while these changes sat uncommitted, moving HEAD through four branch switches and leaving `feature/skill-description-trim` pointing at the old develop. The uncommitted work rode along intact and 1.22.0 was not contaminated, but `git worktree list` showed six checkouts and twelve Claude processes were running. Check before assuming you are alone in the repo.

## [1.22.0] - 2026-11-05

### Added
- **The Claude sessions dash is a pinned panel, not a terminal window.** `session-status --conky` prints the sessions once as conky markup and exits, feeding `~/.config/conky/studio-claude.conf` on the third monitor. The app used to run in a second Terminator window there, and getting back to the one holding the tmux sessions meant cycling *within* the app - `switch-windows` is disabled and `switch-applications` is `<Super>Tab`, which groups both windows under Terminator, and the launcher icon raised whichever it felt like. A dash is read, not typed into, so it stopped being a window: a dock with `SKIP_TASKBAR` and `SKIP_PAGER` that nothing can hand focus to.
- **The panel reserves the right quarter of that monitor.** A dock publishes `_NET_WM_STRUT_PARTIAL`, so a window maximized there fills the left 1440px and the panel is never covered. Measured with a probe window on each monitor: fullscreen is unaffected - struts constrain maximize, not fullscreen - and the other two monitors are untouched.
- **One card a session**, three lines each, on a rounded Tokyo Night surface with the status colour as a bar down the left edge. 480px is about 51 characters, which a table does not fit. Three lines rather than four because the card's height decides how many sessions the column holds - 13 against 10, where 12 sessions have been seen running at once. Anything past the thirteenth is counted on a `+N more` line, never dropped.
- **Account usage as bars.** Under each account's quota line, one bar for the five-hour window and one for the week, each filled to its percentage with a marker where the budget says it should be by now. Ported from the studio dashboard's usage card, which is where the pace idea comes from. A window whose reset has already passed gets no bar, for the same reason the text says `reset` rather than quoting a figure from a window that is gone.
- **`studio/claude_pace.py`**, holding the quota budget rules in one place: 20% a work day for the week with weekends budgeting nothing, 20% an hour for the five-hour window, amber 5 points over the budgeted figure and red 15. They were JavaScript in `dashboard.html`; `server.py` now serves `five_pace` and `weekly_pace` from the module, the page renders what it is sent, and its two functions are gone. The port was differential-tested against the JavaScript on 40 randomised cases before that code was deleted - no disagreement in `expected` or `state`.
- **A level floor the dashboard did not have.** `colour_state` reports red at 90% of a window however well paced it is. Pace alone shows green at 95% on a Friday afternoon, because spending the last of the week on the last day is exactly on budget - which is the moment the warning is most wanted.

### Changed
- **The dashboard's Claude usage card reads its pace from the server** rather than computing it in the page, so the dashboard and the session dash cannot drift apart on what counts as burning too fast.

### Fixed
- **The dash no longer blocks maximizing the whole third monitor by accident.** It briefly ran as a `normal` window after "it prevents apps going fullscreen" was taken at face value, which turned out to be the wrong diagnosis: struts constrain maximize, and the reservation is wanted. The numbers are in `docs/utilities/session-status.md` rather than anyone's memory.

### Notes for the next person
Four dead ends are recorded in `docs/utilities/session-status.md`, all of which present as "nothing is drawing":
- conky draws Imlib2 `${image}` **after** the text, so a background PNG covers every row. `lua_draw_hook_pre` is the only layer behind it, and it needs `conky-all`, not `conky-std` - both have Lua, only `conky-all` ships the cairo binding.
- `CAIRO_OPERATOR_SOURCE` is **unbounded**: it paints the whole clip region rather than the path, so rounded corners come out square. The default `OVER` is bounded and keeps the source alpha anyway.
- `${goto}` measures from the **window** edge, not the text area, so a card's body lines slide under its status bar unless they repeat the inner margin.
- Check any of it with `gnome-screenshot`, never `import -window root`: under mutter the root window does not reliably hold what is on screen for a translucent window, and it produced two wrong diagnoses.

## [1.21.0] - 2026-11-05

### Added
- **Studio looper's concurrency guard states the all-clear** instead of saying nothing. `looper_logic.py concurrency` now prints `CLEAR:no other session targets {PREFIX}` when nothing competes, and names the runner (`- launched by runner {id}`) when `LOOPER_RUN_ID` is set. Silence was too weak a signal: on the night of 5 November a headless iteration read empty output as "the guard is broken", went looking at processes, found `looper_runner.py` holding `/tmp/studio-looper/runner.lock` along with its own `claude -p` child, concluded a rival run held the queue, and refused to start. Nothing was wrong - the runner holds that lock for the whole window by design and had launched the very session that then read it as a competitor. The window ended after 1 of 6 tasks. Step 1a is now explicit that this script's output is the only concurrency signal, with one scoped exception for an interactive run, where a live lock pid genuinely does mean a nightly window is in progress and the session should ask Mark rather than decide alone.
- **`looper_logic.py live-tasks {PREFIX}`**, printing each live session's `current_task` one per line, for Step 2's orphan recovery.
- **The looper runner tells an early stop from a drained queue.** It infers progress from `~/logs/task-looper.log` growing, so a session that declines to start looked exactly like an empty queue. It now records why the loop exited and counts tasks still at Looper Status `Queue`: a no-progress exit with work remaining logs `ENDED EARLY` and notifies at high priority, while the quota-deadline and iteration-cap exits report work carried over, at normal priority. Last night's early stop would have paged rather than passing unnoticed until the morning.

### Fixed
- **Orphan recovery read the wrong field and could reset a live task.** Step 2 built its set of in-flight tasks with `concurrency | grep '^LIVE:' | cut -d: -f5`, but the deadline on that line is an ISO timestamp whose own colons shift every later field - on a state file holding `current_task: SL-042`, `-f5` returns `00`. The live set was therefore always wrong, so `find_orphans` could class a genuinely in-flight task as unclaimed and reset it to `Queue`. Latent while Step 2 only runs after Step 1a finds no live file, but one interactive run alongside the nightly window reaches it. Step 2 calls `live-tasks` instead, and the skill now says why those lines must never be field-split.
- **The looper runner no longer risks dying silently on import.** It loads `looper_logic` relative to its own directory rather than to `STUDIO`, which resolves to the dev checkout even under the ops deploy - a `STUDIO`-relative import would pull the module from whichever branch dev happened to have checked out, and on one lacking `window_summary` that is an `ImportError` at module scope, before `notify()` exists. The window would be lost in silence, which is the failure this release was written to end. `looper_runner.py` also gains `from __future__ import annotations`, without which the new helper's `list[str]` annotation is a `TypeError` on this box's Python 3.8.
- **The studio-looper behavioural eval no longer fails on correct refusals.** `test_concurrency_live_blocks_second_run` accepted only the phrases "already running" and "not starting a second", and failed on refusals worded "The run did not start. Another session already holds the SLT queue" and "Not starting the run. The concurrency guard reports a live SLT run". It failed the same way against unmodified skill text, so this was long-standing flakiness rather than a regression, and it cost real debugging time deciding which. `reports_refusal()` matches any of the usual wordings; breadth is safe because the structural assertions in the same eval - the live file still present, no second state file created - are what prove the run never started.

## [1.20.0] - 2026-11-04

### Added
- **Session status** gains a column legend above the rows, naming each column. It is laid out by the same code as the rows, so it names only the columns that fit and breaks where they break at any width.

### Changed
- **Session status** calls the CLI's `busy` status `working`, in a muted green. The rename happens at display time: the CLI still emits `busy`, so the `shell` detection that depends on its word is untouched.
- **Session status** sorts waiting, shell, idle, working. Working moved to the bottom because a session mid-turn is asking for nothing, while a parked one may be waiting to be picked up - which is also why idle is now orange, and no longer dimmed, since dim turned the orange brown. Within every group the most recently active session is at the top rather than the longest-standing one.
- **Copywriter** is an agent (`.claude/agents/copywriter.md`) rather than a skill holding an abbreviated copy of the voice rules; the skill becomes a convenience trigger pointing at it. One definition of the voice instead of a skill-sized summary drifting from the master document.
- **Four PM skills load again.** `pm-asana-sync`, `pm-onboard`, `pm-retro` and `pm-todos` existed only in the stale `skills/` directory, which was shadowed by `.claude/skills/`, and were therefore unloadable. Two of them want review against current practice: `pm-asana-sync` runs `sync.py` after mirror edits, and `pm-todos` writes task state to `TODO.md` alongside the Asana mirror.

### Fixed
- **Studio docs and skills point at the project ledger.** ADR-007 retired `context/portfolio/project-database.csv` on 2026-07-15 in favour of one Markdown file per project under `context/portfolio/projects/`, read through `pipeline/project_db.py`. Fifteen files still named the CSV, so `/harvest` and others were reading a path that no longer exists. The references are rewritten rather than repointed, since the data model changed too: rows became project files, columns became frontmatter fields, and the skills that load the ledger now go through `project_db.load_all()`.

### Removed
- The stale `skills/` directory, a June copy of the skill set shadowed by the actively maintained `.claude/skills/`. Eight of its thirteen entries were duplicates, `interview-brief` now lives in `bain-skills`, and `skills/athena` was a symlink.

## [1.19.0] - 2026-10-30

### Added
- **Repo status** (`studio/scripts/repo-status`, tmux window `repos`): one screen showing every registered project's repo and what is unfinished in it - uncommitted changes, commits that exist only on this machine, branches not merged into the integration branch, extra worktrees - sorted so whatever is holding unfinished work sits at the top. The companion to session status: that one answers which session needs attention, this one answers where work was left. Nothing is fetched, so "behind" is not shown at all; without a fetch it would be a stale number dressed as a fact. See `docs/utilities/repo-status.md`.
- **Repo status** counts three kinds of change apart: files Mark edited, the `asana-mirror.md` and `asana-ids.json` that `sync.py` rewrites on a schedule, and untracked `.claude/` and `.ddev/` directories that will never be committed. Counted together, ten of nineteen repos sat permanently at the top of the list, which is the same as sorting by nothing. A repo with nothing modified but its mirror gets its own state below "ahead".
- **Repo status** reports ops drift on its second line: which tag the ops worktree holds, whether a newer one exists, and whether it has local changes that would stop `ops-deploy.sh`. A tagged release is not done until ops is running it (ADR 014).
- **Session status** gains a quota header: each Claude account's five-hour and weekly rate limit, with the time each resets. Dim until 70%, amber there, red at 90%, taking whichever window of whichever account is worst. A window whose reset has already passed reports "reset" rather than quoting a percentage from a window that has gone.
- **Session status** gains a model column and a context percentage per session, joined to each row by session id. Model choice is the largest lever on quota, so it earns a column. Both come from the files the status line already writes, so there are still no hooks and no database.

## [1.18.0] - 2026-10-30

### Added
- **Session status** reads each session's transcript, in the same pass that gives it a timestamp, and shows two new columns: the context the session is holding (the figure Claude Code prints in its own footer) and the session's AI title, so a row says what the session is working on and not only that it is working.
- **Session status:** a `shell` status. The CLI reports `busy` for as long as a background shell lives on, which hid finished turns among live ones. A session whose newest transcript entry is an assistant message that ended its turn with nothing outstanding is reported as `shell` - neither working nor parked, because the shell may yet wake it.

### Changed
- **Session status** sorts waiting, shell, busy, idle. A session sitting on a permission prompt or holding a finished turn is asking for something, so it comes above live work; idle sits last, since a session parked for two days is asking for nothing.
- **Session status** moves to say what it is doing without being read: busy spins, the statuses that want a human pulse, idle is greyed out, and the cursor stays hidden until a key is pressed.
- **Session status** names accounts after the signed-in email domain, so the column reads `bain` and `kf` - the same names the status line shows - instead of naming the config directory `main`.

### Fixed
- **Sync:** a registry entry whose directory no longer exists said "no CLAUDE.md found", which reads as a repo that is present but unconfigured. It now reports the missing path, so the fix (drop the entry from `projects.json`) is obvious.

## [1.17.0] - 2026-10-30

### Changed
- **Session status** now covers every Claude account on the machine. `claude agents --json` reports only the config directory it is invoked with, so sessions running under a second account (KF, under `CLAUDE_CONFIG_DIR=~/.claude-kf`) were missing from the list with nothing to say so - 10 shown against 12 running. Every `~/.claude*` directory holding a `projects/` folder is now queried. An account column appears once more than one account has sessions.
- **Session status** setup points the always-on `sessions` tmux window at the ops worktree rather than the development checkout, matching the `monitor` window. The pane must be respawned after a deploy to pick up a new version.

### Removed
- **Session status:** jump-to-pane on `enter`. `tmux switch-client` moves whichever client the app is running in, which with several clients attached is not reliably the one in front of you. The tmux target is displayed instead and the session is found by hand.

## [1.16.0] - 2026-10-30

### Added
- **Raise invoice** (`studio/tools/raise-invoice/raise_invoice.py`): reports projects with unbilled Harvest hours and creates Harvest draft invoices, either from a project's uninvoiced time or as a fixed milestone line. Drafts only - it never sends - and it refuses to create one without an explicit client type, so IVA and IRPF treatment is always deliberate. See `docs/utilities/raise-invoice.md`.
- **LinkedIn posting** (`studio/linkedin_post.py`, `/linkedin-post`): publishes an approved post to Mark's LinkedIn profile. Dry run by default, with a lint pass for m-dashes, length and hashtag count. Kairos hands off to it once Mark approves. See `docs/utilities/linkedin-post.md`.
- **Session status** (`studio/scripts/session-status`): a dense list of every Claude Code session on the machine, which tmux pane it is in, and whether it needs attention, sorted needs-me-first. Reads `claude agents --json`, with no hooks and no database. See `docs/utilities/session-status.md`.
- **Postman ping:** `send()` now alerts the live Claude session(s) working in the receiving project: tmux bell, a 📬 prefix on the window name, a message flashed on attached tmux clients, and a desktop notification. New `postman.py unmark` clears the marker. See `docs/gods/hermes/postman.md`.
- **`inbox-alert.py` hook:** lists unread postman mail in Claude's context on each prompt and at session start, and clears the 📬 marker once the inbox is empty.
- **ADR 022** - Asana tasks carry their own context: subtasks are only for the steps of a task that fits in one sitting; anything larger, and any feedback item, is a top-level task.
- **ADR 023** - contact form bot protection via Cloudflare Turnstile, with the Hephaestus checklist for wiring it into Contact Form 7.
- **ADR 024** - cutover hostname sweep.
- Registered four projects: ASP (Algolia Search Plugin), JBP (Beato Properties), LRET (Lead Retriever) and TIS.

### Changed
- **`/raise-invoice` now drives Harvest** instead of producing an invoice document by hand. Harvest owns the numbering, the PDF, sending and payment tracking; the skill is a thin trigger for the script.

### Fixed
- **Postman:** `--project` now resolves a registered prefix (e.g. `ASP`) through `docs/projects/*.md`. Before, only folder names matched, so KF's `ASP` messages fell back to `studio/inbox/` and sat unread.
- **Bitbucket SSH:** remotes use `ssh.bitbucket.org` (BSTD-834), and TARA is correctly recorded as a GitHub repo rather than Bitbucket.

## [1.15.1] - 2026-10-20

### Fixed
- **Sync:** a task in two normal projects no longer gets a new Local ID on every run. It keeps its ID while it is still in the project that owns that prefix (`assign_ids()`, `prefix_owners()`).
- **Templates:** `templates.json` pointed the internal project template at the SLW client project (`1215208138819356`); it now points at `{TEMPLATE Project}` (`1211611158088242`). `ASANA_TEMPLATE_PROJECT_GID` in `studio/.env` (untracked) was corrected to match.

## [1.15.0] - 2026-10-08

### Added
- **Income forecast** (`studio/dashboard/income_forecast.py`): forecast income in five tiers (receivable, unbilled, fixed, predicted, milestone), configured in `FINANCE_CONFIG_DIR/income.yaml` and merged into `accounts.json` `upcoming_all`, so every cash flow forecast includes income. See `docs/utilities/income-forecast.md`.
- Dashboard **Cashflow** screen: every bank account's projected daily balance on one EUR chart, with a base case / with upside toggle and shortfall highlighting. Shares `studio/dashboard/cashflow.py` with the daily Slack forecast, so the two agree.
- Dashboard **Configs** screen: the finance YAML configs rendered read-only.
- Every Financial screen shows the USD and GBP to EUR exchange rates in use and their source, in red when the live rate fetch failed (new `/api/fx` endpoint).

### Changed
- `account_forecast_report.py` reads income from the income forecast instead of its own hard-coded recurring income.
- `/account-forecast` refuses to present outgoings-only balances and reports a base case and a with-upside projection.

### Fixed
- Dashboard Outstanding Invoices treated every invoice as EUR. USD and GBP invoices now show their own currency with the EUR value, and the receivable total is summed in EUR.

## [1.14.0] - 2026-10-06

### Added
- `sync.py --create-task --task-assignee me` assigns the new task to Mark (`ASANA_USER_GID`), so it lands in his My Tasks.

### Fixed
- `sync.py --create-task` ignored `--task-assignee` and `--task-depends-on`: every task went to BainBot and dependencies were silently dropped. Both now reach Asana, the mirror entry records the real assignee and the task it blocks, and a failed dependency link exits 1 instead of passing. The default assignee is still BainBot.

## [1.13.1] - 2026-10-06

### Fixed
- `ops-deploy.sh` no longer reports a conflict on `studio/sync.log`. `sync.py` rotates that log, and rotation replaced the ops symlink with a real file, so the sync log is no longer linked: cron's copy lives in the ops worktree.
- Test runs no longer write fake entries into the real `studio/sync.log`. `sync.py` takes a `SYNC_LOG` path override, which the test suite points at a temp file.

## [1.13.0] - 2026-10-06

### Added
- **Voice agent** (`studio/voice/`, `/voice-agent`): a hands-free spoken front desk on the OpenAI Realtime API. It hands studio work to background `claude -p` sessions (up to 3 at once, per-project by prefix), reads results back, and blocks outward actions (sending, pushing, merging, sharing) until Mark gives a spoken yes. Transcripts are saved to Dropbox. See `docs/utilities/voice-agent.md`.
- **studio-tmux** (`studio/scripts/studio-tmux`): opens or reattaches to a `studio` tmux session with one window per studio area, configured in `~/.config/bain-studio/tmux.json`. See `docs/utilities/studio-tmux.md`.
- ivas-prep `upwork_check.py`: flags Upwork clients paid in the quarter who have no matching Harvest invoice, and warns when the Upwork report ends before quarter end.
- ivas-prep `issue_date.py`: reads an invoice's issue date from its PDF (English, Spanish and Catalan labels).

### Changed
- `/open` opens a project as a window in the studio tmux session instead of a new Terminator tab.
- ivas-prep files Gmail invoices into the quarter of their issue date, not the quarter being searched, and flags any that belong to an earlier quarter.
- ivas-prep skill uses absolute paths so it works when invoked outside bain-studio; VIES validation PDFs go in `Vendes/` under a fixed naming convention.
- Mod 130 profit base: the comment on the `Pension` exclusion now records why it holds (voluntary UK National Insurance contributions, a personal cost). Behaviour is unchanged.

## [1.12.0] - 2026-10-02

### Added
- Studio dashboard Ops tab shows Tailscale and SSH status: backend state, this machine's tailnet name and IP, whether `ssh` is active, and a table of tailnet devices with online/offline and last-seen. Answers "can I reach this machine remotely".

## [1.11.2] - 2026-10-02

### Fixed
- `sync.py` logs Asana's error message alongside HTTP failures (e.g. `403 ... | Asana: You do not have access to this project.`), so bare 400/403 lines in `sync.log` say why.

## [1.11.1] - 2026-10-02

### Fixed
- Daily Brief only surfaces tasks assigned to Mark (`ASANA_USER_GID`); tasks assigned to BainBot, other people or nobody are no longer chased.

## [1.11.0] - 2026-10-01

### Changed
- **Daily Brief severity now comes from the age of the problem, never from how long the finding
  has been reported.** Ageing on the list used to promote findings a level at a time, all the way
  to `critical`, which emptied the word of meaning: on 2026-09-30 the brief carried 58 criticals
  and 57 of them had been put there by the escalation clock rather than by a check. Since every
  check already derives severity from the thing's own age, that clock was also counting age twice.
  `ESCALATE_AFTER_DAYS` is gone, `apply_escalation` is now `stamp_first_seen` and only records when
  a finding was first raised. Same day's data re-run: 1 critical instead of 50.
- **Today is ranked by severity, then acute before chronic, then the age of the problem, then how
  long it has been reported.** Previously a newly raised critical could never reach Today, because
  findings raised earlier outranked it regardless of how bad they were. Ranking on age alone then
  had the opposite flaw: a cron job that failed on its last run has an age of zero, so live
  breakage sorted below a task 476 days overdue. Findings that represent something erroring right
  now are marked `acute=True` (failing cron job, repeated transcription failure, crashed check,
  unreadable GnuCash book or finance snapshot) and sort above chronic ones of equal severity.
- **Checks that had no age rule got one**: untouched tasks and their per-project rollup go `high`
  past 180 days (`UNTOUCHED_HIGH_DAYS`), a silent active project past 90 (`PROJECT_STALE_HIGH_DAYS`),
  and a quiet cron job once it has missed 3 of its own cycles (`QUIET_CYCLES_HIGH`) rather than
  staying `normal` however long it has been dead. `report.py`, silent for 89 days, was `normal`.
- **An untriaged voice note is `normal` until 7 days**, not 3 (`VOICE_NOTE_STALE_DAYS`).

### Added
- **Daily Brief flags open tasks untouched for 60+ days** (`UNTOUCHED_AFTER_DAYS`), rolled up into
  one summary per project past 5 (`UNTOUCHED_ROLLUP`). Nothing previously caught a task that had
  no due date, was not blocked and was not in review, so a dropped task could sit indefinitely.
  Found while investigating two Algolia suspension warnings that sat unread in Asana for 12 weeks
  until the applications were deleted.

### Removed
- **The Daily Brief no longer reports finance tasks that are merely due soon.** The brief is a
  safety net for work that has been missed; a task on schedule has not been missed and Asana
  already shows it. A routine invoice due that day was being ranked `critical`.

### Documentation
- MWE (Middle Way Education) registered in the project table and `docs/projects/`. ADR 021, studio
  state and the registry leave the repo.

## [1.10.1] - 2026-10-01

### Fixed
- **algolia-pulse docs said "indices" where they meant "apps".** Per Algolia's own support
  documentation, free-plan inactivity is measured per application, not per index, so one query
  against a single index keeps the whole app alive. The skill, its `SKILL.md` and
  `docs/utilities/algolia-pulse.md` all described it as keeping individual indices alive, which
  would suggest every index needs its own config entry. Also records that local apps are the ones
  most at risk, since they get no traffic. Docs only; no behaviour change. (Originally drafted as
  1.9.1; renumbered because 1.10.0 had already shipped.)

## [1.10.0] - 2026-10-01

### Added
- **Studio dashboard Highlights tab** is the new home page: a ranked act/watch/info list drawn from
  the other tabs (missed scheduled jobs, BBVA shortfall, overdue invoices, payments due within 7
  days, uninvoiced time, KF pace, high-score briefs).
- **Claude usage on the dashboard**, weekly and 5-hour, each with a pace check (weekly budgets 20%
  per work day, Mon-Fri; the 5-hour window is straight-line). `~/.claude/hooks/statusline.py` now
  also writes `weekly_pct` and `weekly_reset_ts` to `ratelimit-current.json`.
- **Dashboard Ops tab** compares every crontab entry with its log file and flags missed runs,
  with per-job log links. Built after a late boot silently skipped the 08:xx collectors.
- **`studio/scripts/dashboard-app.sh`** opens the dashboard as a standalone Chromium app window,
  starting the server if needed. `docs/utilities/studio-dashboard.md`.
- **ga-report** draws charts, excludes `(not set)`, and writes into the client folder.
- **brand-doc** reflows wrapped text and list items and numbers pages "N of M".
- **bb-pr** reads Bitbucket credentials from `studio/.env`.

### Documentation
- ADR 019 (code projects use a standalone staging app, Proposed), Obsidian-on-Linux
  troubleshooting entry, corrected Dropbox and project-database paths, refreshed project notes.

## [1.9.0] - 2026-09-29

### Added
- **`sync.py --create-subtask`** adds subtasks under an existing Asana task via bainbot, in the order
  given, and prints their GIDs (`--task-gid` with repeatable `--subtask-name`). Tests and
  `docs/utilities/new-subtask.md`.
- **algolia-pulse refuses a config file that group or others can read** (it holds live API keys) and
  posts a Slack alert on any config error, so a broken weekly cron does not fail unseen.
- **Bookkeeper tooling fixes** from the 2026-09-23 catch-up: date filter on import,
  `add-rule --replace`, `check-rules`, all account types in `accounts`, BBVA value-date and
  acknowledged-duplicate dedupe, and a profile-mismatch warning. Harvest invoices are split into
  IVA/IRPF, and Stripe and PayPal are no longer treated as feeds.

### Fixed
- **The task mirror lost tasks in any Asana project over 100 tasks.** `fetch_tasks` read only the
  first page; it now paginates.
- **Follower add/remove flip-flop.** Set-field pushes now update the in-memory task, so the rebuilt
  mirror stops writing the pre-push followers back. Removed tasks are logged by ID.
- **A newly assigned Local ID could collide with an adopted one.** `assign_ids` now moves the counter
  past every ID already in use for the prefix before assigning any.

## [1.8.0] - 2026-09-29

### Changed
- **The tracked `.claude/settings.json` now holds project policy only** (`defaultMode`, the `deny`
  list, `disabledMcpjsonServers`, generic tool allowances). Machine-specific permissions - absolute
  `Edit(//...)` paths, `additionalDirectories`, MCP approvals - live in the gitignored
  `.claude/settings.local.json`. A tracked file that differed per machine made
  `ops-deploy.sh` refuse to deploy, and leaked local paths into a public repo.
  `Bash(*)` is no longer allowed by the tracked file.
- `CLAUDE.md` documents the rule, including never approving a command that embeds a credential
  (the approval string is stored in plaintext).

## [1.7.0] - 2026-09-29

### Added
- **algolia-pulse posts a Slack summary after every real run.** One message via the studio
  notifier: a low-priority `N/N indices OK` line with a per-app breakdown, or a high-priority
  alert listing each failed index. `--no-notify` skips it; `--dry-run` never posts.
- **`docs/utilities/algolia-pulse.md`**, the tool's utility note, and a Claude usage optimization
  guide under `docs/utilities/`.

### Changed
- **algolia-pulse now runs weekly** (Mondays 07:00) instead of daily. SKILL.md and the utility
  note describe the weekly schedule and note that a search-only key can be used in the
  `admin_api_key` field.

## [1.6.3] - 2026-09-29

### Fixed
- **algolia-pulse broke on the algoliasearch v4 SDK.** v4 removed the `algoliasearch.search_client`
  module the script imported, so every pulse run (including the daily cron) failed with an import
  error. The script now uses the v4 client and search call.

## [1.6.2] - 2026-09-17

### Fixed
- **ops-deploy.sh aborted any deploy spanning more than 20 commits** (exit 141, before checking
  anything out). The change list piped `git log` into `head -20`; `head` closing the pipe
  SIGPIPEd `git`, and `set -o pipefail` turned that into a failure. The limit is now `git log -20`.

## [1.6.1] - 2026-09-17

### Fixed
- **The ops worktree would have kept its own copy of the Daily Brief and audio notes state.**
  `ops-worktree-link.sh` did not list `daily_brief_state.json` or `audio_notes_state.json`, so
  cron runs would have re-transcribed every recording already done from the dev checkout and
  restarted escalation ages from zero. Both state files and both logs are now linked.

## [1.6.0] - 2026-09-17

### Added
- **Daily Brief** (`studio/collectors/daily_brief.py`) - a morning chief-of-staff sweep of
  finance (books behind, account shortfalls, tax deadlines, losses, money tasks), operations
  (failing or quiet cron jobs, stale snapshot, uncommitted work, unmerged branches), projects
  (overdue, blocked on Mark, stuck in review, stale), clients (chases gone quiet) and voice
  notes. Writes a ranked note to `Work Notes/Daily Brief/`, escalates findings ignored for a
  week, and posts the top items to Slack. No Claude call.
- **Audio notes** (`studio/collectors/audio_notes.py`) - transcribes voice memos recorded in the
  Obsidian vault. The checklist line above each embedded recording is the memo's context, so a
  memo recorded under a task item is linked to that task. Silent recordings are skipped and
  reported; audio is never moved (that would break the embed).
- `sync.py --get-task <url|gid|LOCAL-ID>` - read-only lookup of any Asana task via bainbot, so
  the looper can follow links to other tasks instead of blocking on them.
- `studio/scripts/rename_prefix.py` - renames a project's task ID prefix while keeping every
  task number (used for PIPE -> UAP).
- `sync.py --update-task`, for task notes the mirror cannot push.
- **bookkeeper** - catches the GnuCash book up from bank feeds (Wise API, BBVA/Upwork/Stripe
  CSV and XLSX, Harvest invoices), with journal and amend commands.
- **scaffold-dir** - WordPress-aware project scaffolding: pinned core, `--db`, a generated
  install script and a three-tier `.gitignore`.
- ADR 016 (WordPress factory consolidation), ADR 017 (per-client looper queues), ADR 018
  (uptime monitoring via Better Stack, email and Slack only).

### Changed
- **Studio inbox**: the Hermes postman sweep posts each message to Slack once and stamps it
  `notified_at` instead of archiving it, and `/check-inbox` now also reads `studio/inbox/`.
  Messages from other sessions (e.g. the KF account) were previously archived before any
  session saw them. New message type `note`.
- **studio-looper**: a documented-answer gate - before blocking on a question the looper checks
  the task, CLAUDE.md files and ADRs, and works title-only tasks with one clear reading.
- The Upwork Pipeline's task prefix is now UAP (was PIPE); references updated.
- brand-doc: tighter body leading in branded PDFs.

## [1.5.1] - 2026-09-02

### Fixed
- **wise-pulse crashed writing its baseline checkpoint**, so the file never existed and
  every run was a first run - no change was ever detected. `save_checkpoint` unpacked
  `fetch_balances`' `(balance_obj, amount, currency)` triples as pairs.

### Added
- `studio/tests/test_wise_pulse.py` - covers the checkpoint round-trip and the seam
  between `fetch_balances`' output shape and everything downstream. Three bugs shipped
  in this script because nothing exercised its non-network half.

## [1.5.0] - 2026-09-02

### Fixed
- **The daily payment forecast attributed nothing billed to Wise Business (EUR).**
  `ACCOUNT_LABEL_MAP` in `account_forecast_report.py` covered BBVA and the Wise USD/GBP
  balances but not the EUR one, so every transaction naming that account in
  `recurring-transactions.yaml` - Asana and Claude among them - fell through to the
  report's unassigned list each morning instead of being forecast against a balance.
- **wise-pulse could not have notified from cron.** Its Slack call shelled out to a
  nested subprocess with `cwd` hardcoded to the dev checkout, which the release-pinned
  ops worktree is not. It also passed `--channel finance`, absent from `notifier.py`'s
  `choices`: argparse would have exited non-zero, the notify call would have reported
  failure, and the checkpoint would never have advanced past the first change - the same
  delta re-reported every morning indefinitely. Now imports `notify` in-process against
  a derived studio path.

### Changed
- The forecast report's unassigned section reads "no matching account balance" rather
  than "no account attributed". The transactions did carry an account; what was missing
  was a balance to match it against.

### Added
- `docs/utilities/wise-pulse.md`, missing since the skill shipped in 1.4.0.

## [1.4.0] - 2026-08-27

### Added
- `wise-pulse` skill - polls the six tracked Wise balances daily, detects movement, and
  Slacks the deltas for manual booking in GnuCash. Interim measure until Wise banking
  transaction feeds are enabled (BSTD-775).
- `algolia-pulse` skill - keeps free-tier Algolia indices alive (BSTD-781).
- Queue count in studio-looper's completion and blocking logs (BSTD-047).
- ADR 014 - scheduled jobs run from a release-pinned ops worktree.

## [1.3.0] - 2026-08-26

### Added
- `studio/scripts/ops-deploy.sh` - deploys a release tag to the ops worktree that cron
  runs from. Fetches, verifies the tag, refuses to run over local modifications rather
  than discarding them, checks out detached, re-runs the link script, and prints the
  rollback command. `--check` reports what would change in either direction, so a
  rollback lists what it removes instead of an empty forward range.
- `STUDIO_DIR` in `studio/.env`, naming where the studio repo lives.

### Changed
- **The ops worktree now sits on a detached HEAD at a release tag, not on `main`.**
  Pinning it to `main` broke git flow entirely: `git flow release finish` runs
  `git checkout main || die`, and a branch can only be checked out in one worktree at a
  time. Detaching frees `main` and pins cron to an explicit named version, making
  rollback a one-liner.
- **All 10 scheduled jobs now run from the ops worktree.** `looper_runner` was previously
  excluded on the mistaken grounds that it creates branches and commits; it does neither.
  It only launches a claude session, and branching happens inside that session in each
  task's own home project. The exclusion had left the one unattended 02:00 job as the
  only thing still executing whatever branch happened to be checked out.
- `looper_runner` derives the studio path instead of hardcoding it: `STUDIO_DIR`, then the
  registry, then its own repo root, with each candidate validated. A stale or mistyped
  value falls through rather than being trusted, and total failure raises with the paths
  tried instead of pointing a looper session somewhere wrong.

## [1.2.0] - 2026-08-26

### Added
- **Ops worktree.** Scheduled jobs now run from a separate git worktree pinned to `main`
  (`/home/bain/ops/bain-studio`) rather than from the dev checkout. A cron entry names a
  path, not a ref, so with one checkout cron ran whatever branch happened to be checked
  out - meaning dev branch state silently decided what production ops did. Code now
  reaches cron by being merged, which is deliberate. See `docs/utilities/ops-worktree.md`.
- `studio/scripts/ops-worktree-link.sh` symlinks the 27 gitignored runtime paths (secrets,
  collector state, Asana mirrors, inbox, logs) from the ops worktree back to the dev
  checkout, so there is exactly one copy of each. Sharing state is a correctness
  requirement: duplicated state would make `wp_pulse` re-summarise posts it had already
  digested and `gmail_watch` reprocess threads.

### Fixed
- **Recurring bills are forecast from the most recent actual billing period, not a
  full-history average.** Averaging understated every cost whose price had risen, and the
  shortfall warnings built on those figures inherited the error - Autonomos forecast at
  380.12 against an actual 380.88, Movistar at 104.16 against 119.77. Forecast entries now
  carry an `amount_basis` field showing what the figure was derived from.
- Adds Mod 130 estimation: 20% of cumulative net business profit for the year to date, less
  Mod 130 already paid.

## [1.1.0] - 2026-08-26

### Added
- **WP Pulse** (`studio/collectors/wp_pulse.py`) - collates new posts across 13 WordPress
  development blogs into a single summarised markdown digest, written to the Obsidian
  vault twice weekly with a Slack ping. Each post gets a short summary and a relevance
  note written against the studio's actual stack.
- **HTML to Markdown tool** (`studio/html_to_markdown.py`) - converts web pages into
  agent-readable markdown (BSTD-770).
- ACF Local JSON sync in `setup-wp.sh`, so new WordPress scaffolds import field groups
  into the database rather than leaving a deployed JSON file silently unsynced.
- Studio Looper is now a documented project (`docs/projects/sl.md`), with its
  cross-project queue rules written down.
- Guidance for verifying scheduled collectors under cron's own environment, after a
  `PATH` gap was found leaving every `claude`-invoking collector failing silently.

### Changed
- **This repo is now scoped to tools only.** Audits, investigations, research and
  analysis no longer belong here - they go to `$STUDIO_CONTENT_DIR/research/`. The rule
  and its rationale are in "What belongs in this repo" in `CLAUDE.md`, and
  `docs/looper/`, `docs/research/` and `docs/audits/` are gitignored so the pattern
  cannot return.
- The `studio-looper` skill now decides whether a task needs a branch at all. Research
  output is written straight to Dropbox with no branch and no commit, and the Progress
  note names that path instead of a branch and commit.
- The AI search readiness tool now detects skills and expertise signals (BSTD-769).
- Looper progress notes now record full file paths (SL-123).
- This changelog realigned to Keep a Changelog 1.1.0, with an `[Unreleased]` section
  and version link definitions.
- `studio/looper-test` mirror files are no longer versioned.

### Removed
- Research and audit output that had accumulated under `docs/` (looper task reports,
  the Upwork withdrawal fee analysis, and personal expense notes). All of it is
  preserved in `$STUDIO_CONTENT_DIR/research/`; none of it was tool documentation.

### Fixed
- Looper misread re-queued tasks as having no new instructions, so re-queued work was
  silently skipped.
- ADR 013 and the email DNS setup doc corrected - the records are now published and
  verified, and the missing SPF/DMARC was reclassified as a regression rather than a
  gap that had never been configured (SL-129).
- Infrastructure claims across `docs/` corrected where they no longer matched reality
  (BSTD-774).

## [1.0.1] - 2026-08-04

### Fixed
- `ivas-prep`'s Gmail sender matching was broken by the public-repo PII scrub
  (real gestor/Movistar/Cloudways addresses were replaced with placeholders
  directly in the script). Real addresses now load from `studio/.env`
  (gitignored) via `IVAS_GESTOR_EMAIL` / `IVAS_MOVISTAR_FORWARD_EMAIL` /
  `IVAS_CLOUDWAYS_BILLING_EMAIL`, so the automation works again without any
  real address being committed.

## [1.0.0] - 2026-08-04

First tagged baseline of the studio's internal PM/ops system, built up over
207 commits with no prior release. High-level summary of what exists as of
this version:

### Added
- **Asana sync engine** (`studio/sync.py`, "Hermes") — bidirectional sync between local
  markdown mirrors and Asana, project registry, custom field setup, offline-first workflow.
- **Olympus multi-agent pantheon** — Athena (proposals/estimation), Hephaestus (technical
  build planning), Themis (QA/sign-off), Iris (social/announcements), Aphrodite (design
  review), Aura (SEO), Mnemosyne (project ledger/comps), and the rest of the household,
  each with a dedicated skill and doc entry.
- **Studio Looper** — cross-project task queue that works BainBot tasks from any studio
  project in Asana priority order, with git-flow-per-session branching and a nightly
  cron runner.
- **Studio Dashboard** — Flask app for finances (GnuCash) and time tracking (Harvest),
  with cashflow projection, account forecasting, and a daily Slack summary.
- **Upwork/LinkedIn proposal pipeline** — automated job scoring, skill-gap tracking,
  proposal generation, and a dedicated LinkedIn Asana project with its own status field.
- **Cloudways MCP hosting integration** — direct server/app management (deploy, backups,
  SSL, logs, env vars) from Claude Code, per ADR 006/012.
- **~90 slash-command skills** covering the full project lifecycle: triage → proposal →
  commission → build → QA → delivery → harvest, plus studio ops (onboarding, invoicing,
  tax prep, brand voice, portfolio, etc).

[Unreleased]: https://github.com/markbaindesign/bain-studio/compare/1.20.0...develop
[1.20.0]: https://github.com/markbaindesign/bain-studio/compare/1.19.0...1.20.0
[1.19.0]: https://github.com/markbaindesign/bain-studio/compare/1.18.0...1.19.0
[1.18.0]: https://github.com/markbaindesign/bain-studio/compare/1.17.0...1.18.0
[1.17.0]: https://github.com/markbaindesign/bain-studio/compare/1.16.0...1.17.0
[1.16.0]: https://github.com/markbaindesign/bain-studio/compare/1.15.1...1.16.0
[1.15.1]: https://github.com/markbaindesign/bain-studio/compare/1.15.0...1.15.1
[1.15.0]: https://github.com/markbaindesign/bain-studio/compare/1.14.0...1.15.0
[1.14.0]: https://github.com/markbaindesign/bain-studio/compare/1.13.1...1.14.0
[1.13.1]: https://github.com/markbaindesign/bain-studio/compare/1.13.0...1.13.1
[1.13.0]: https://github.com/markbaindesign/bain-studio/compare/1.12.0...1.13.0
[1.12.0]: https://github.com/markbaindesign/bain-studio/compare/1.11.2...1.12.0
[1.11.2]: https://github.com/markbaindesign/bain-studio/compare/1.11.1...1.11.2
[1.11.1]: https://github.com/markbaindesign/bain-studio/compare/1.11.0...1.11.1
[1.11.0]: https://github.com/markbaindesign/bain-studio/compare/1.10.1...1.11.0
[1.10.1]: https://github.com/markbaindesign/bain-studio/compare/1.10.0...1.10.1
[1.10.0]: https://github.com/markbaindesign/bain-studio/compare/1.9.0...1.10.0
[1.6.2]: https://github.com/markbaindesign/bain-studio/compare/1.6.1...1.6.2
[1.6.1]: https://github.com/markbaindesign/bain-studio/compare/1.6.0...1.6.1
[1.6.0]: https://github.com/markbaindesign/bain-studio/compare/1.5.1...1.6.0
[1.5.1]: https://github.com/markbaindesign/bain-studio/compare/1.5.0...1.5.1
[1.5.0]: https://github.com/markbaindesign/bain-studio/compare/1.4.0...1.5.0
[1.4.0]: https://github.com/markbaindesign/bain-studio/compare/1.3.0...1.4.0
[1.3.0]: https://github.com/markbaindesign/bain-studio/compare/1.2.0...1.3.0
[1.2.0]: https://github.com/markbaindesign/bain-studio/compare/1.1.0...1.2.0
[1.1.0]: https://github.com/markbaindesign/bain-studio/compare/1.0.1...1.1.0
[1.0.1]: https://github.com/markbaindesign/bain-studio/compare/1.0.0...1.0.1
[1.0.0]: https://github.com/markbaindesign/bain-studio/releases/tag/1.0.0
