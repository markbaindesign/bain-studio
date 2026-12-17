---
tags: [utility, looper, testing]
god: hephaestus
command: python3 studio/scripts/auto_review.py --branch {branch} --task {ID}
description: Reviews a finished branch of internal tooling with a separate Claude session, runs the tests sealed, and merges it into develop without Mark
---

# Automatic review and merge

The studio's own code does not wait for Mark. A separate session reviews it, the tests run, and a
script merges it into `develop` and ticks the task off. A task that also produced a document stays
open, because ticking it is how he approves the document. He still decides releases, pushes and merges
to `main`. Policy: `git-flow.md` in the global rules. Decision: [ADR 009](../adr/009-studio-looper-canonical.md).

| | Coder | Reviewer | Script |
|---|---|---|---|
| Who | a looper session (Opus), or an interactive one | a separate session on another model (`LOOPER_REVIEW_MODEL`, default `sonnet`) | `studio/scripts/auto_review.py` |
| Sees | the task and the project | the task, the diff and a copy of the merged code; not the commit messages or the coder's comments | both |
| Can do | edit and commit in its own worktree | read | test, merge, comment, tick off |

## What happens to a branch

1. The script checks it for client data, and merges it into `develop` in a temporary worktree.
2. The suite runs on that merged code, sealed.
3. The reviewer returns `merge`, `fix` or `ask`. Its verdict must name the exact commit, so one
   planted in the code is ignored.
4. **merge:** `develop` moves to the commit that was tested. If `develop` or the branch has moved, or
   the merge would touch a file being edited in the checkout, nothing merges and it is tried again.
   Then the task is ticked off, unless the looper session also handed over a document: then Mark
   gets its `Review:` note (`Blocked:` if it could not be saved) and the task stays open. See
   [studio-looper](studio-looper.md#documents).
5. **fix:** the coder gets the findings and one more try. After a second, Mark gets one question.
6. **ask**, or any of these: Mark gets one question, and nothing merges.
   - The repo names no test suite. (One not on `AUTO_REPOS`, or with no `develop` branch, is not
     reviewed at all: its work goes to Mark as before.)
   - The branch deletes a test file or carries client data.
   - A bot changed what keeps the bots in check (`SAFEGUARDS`: the hooks, `.claude/`, `CLAUDE.md`,
     the confinement code, the looper, this script) or how they run (`LOOPER_PATHS`, `sync.py` among
     them).

If Mark comments on the task, closes it or takes it off the bot while the work is under way, nothing
merges: the branch is kept and his comment comes first.

A review cut short (usage limit, `develop` busy, no clear verdict), a question waiting for his answer, or
a note that could not be posted is kept in
`$XDG_STATE_HOME/bain-studio/looper/pending-reviews.json` and taken up in the next window. After three
tries Mark hears about it.

The looper does all this itself after each task. The webhook listener does not yet: its work still
goes to Mark as a `Review:` note.

## From an interactive session

```bash
python3 studio/scripts/auto_review.py --branch feature/x --task BSTD-963              # review, merge, tick off
python3 studio/scripts/auto_review.py --branch feature/x --task BSTD-963 --no-merge   # review and test only
```

`--repo PATH` for another repo, `--keep-open` to leave the task open. Exit codes: 0 merged, 2 sent
back with findings, 3 needs Mark, 4 try again later.

**Mark's answer.** When the looper asks him to merge something, a bare "yes" or "no" on the task is
enough: the next window tests and reviews the same branch again, and merges it. His yes covers what the note asked, on the commit it was
about, and nothing added later. Anything longer is taken as new instructions. A session can do the same at once with the branch the note names and his
answer: `--approved "yes, drop those tests"`. That settles the question, including a
bot's change to its own limits. The tests, the client-data check and the review still run.

**Practice run.** A change to the looper's own code also has to pass one full window in the sandbox
project (SLT) with the new code: a small task is coded, reviewed and ticked off. It takes a few
minutes and uses the Max plan.

## Tests on every commit

`studio/hooks/pre-commit` runs the suite on exactly what is staged and refuses a commit that breaks
it. `BAIN_SKIP_TESTS=1` is the deliberate one-off. Bot sessions commit with hooks off; their work is
tested at step 2 instead.

The suite is the `BOT_TEST_COMMAND:` line in the repo's `CLAUDE.md`, read from `develop`, never from
the branch. It must print a pytest summary: no tests passed counts as a failure.

**Sealed** (`studio/test_suite.py`) means bubblewrap with no network, no home folder, no mounted disks
and an empty environment. The code may have been written by a session that read untrusted text, so it
never runs with the studio's keys in reach. It follows that a test may not depend on the machine: no
registry, no `~/.gitconfig`, no path under `/media`. Without `bwrap` installed nothing merges.

Logs: `~/logs/task-looper.log` for decisions, `~/logs/auto-review-{stamp}-{ID}.log` for each verdict.
