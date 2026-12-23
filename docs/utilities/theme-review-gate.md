---
tags: [tool, wordpress, theme-review, qa]
god: themis
invoke: studio/theme-review/review-gate.py
description: Review gate for a wordpress.org theme review - checks the notes, zip, evidence and comment against the full-review definition, prints PASS/FAIL rows and ends FULL or PARTIAL, and writes the handover page's data from its own results
---

# Theme review gate

`studio/theme-review/review-gate.py` decides what a theme review may be called. It
reads the review's notes, the theme zip, the Trac comment, the evidence folder and the
review project's Asana mirror, prints one row per check like a test run, and ends on
**FULL** or **PARTIAL**, then **ready to post: yes/no**.

Run it after the comment has passed the copywriter and the sign-off and posting task
exists, and before the handover page. See [[theme-review]] for the rest of the tooling.

## Usage

From the review install's root:

```bash
python3 -I /home/bain/ops/bain-studio/studio/theme-review/review-gate.py \
  <reports>/<slug>-<version>.md --handover <reports>/<slug>-<version>-handover.html
```

| Option | Default |
|---|---|
| `--zip` | `<project>/review-zips/<slug>.<version>.zip` |
| `--comment` | `<reports>/<slug>-<version>-trac-comment.txt` |
| `--evidence` | `<reports>/evidence/` |
| `--mirror` | `<project>/asana-mirror.md` |
| `--project` | the current directory |
| `--handover-json FILE` | write the handover fragment to a file |
| `--handover PAGE` | write the fragment into the page's `handover-data` block |
| `--pre-submission` | the studio's own theme, before submission: no Trac ticket |
| `--already-posted` | the review comment is already on Trac: the posting row prints `N/A` |

The slug and version come from the notes file's name.

## Pre-submission reviews

`--pre-submission` is for a studio theme reviewed before it goes to wordpress.org,
installed with `theme-sweep.py install-zip` or `run-local`. There is no ticket, so the
**sign-off and posting task** row prints `N/A` and counts as passed, so does the
**comment claims** row when there is no Trac comment file (one written anyway is still
checked), the last line reads
**ready to submit** instead of ready to post, and the handover fragment sets `ticket` to
`0`, so the page shows no ticket link or button. Every other row, and the exit status, is
unchanged.

## Two answers, kept apart

**Review type.** FULL only when every check in the five-point definition passes. Any
failing row makes it PARTIAL, and the failing rows are the gaps.

**Ready to post.** Both the notes header and the comment claim the type the gate
found, and the posting task exists. A partial review that says it is partial is
ready to post. A review that calls itself full when it is not, is not.

Exit status: `0` ready to post, `1` not ready, `2` could not run (no notes, no zip).

## What it checks

| Group | Row | Passes when |
|---|---|---|
| files | every zip file has a ledger row | each file in the zip is named by a `## File ledger` row in `File \| Lines \| Verdict` form |
| files | every ledger row has lines and a verdict | no row has empty Lines or Verdict, names a file not in the zip, or has a glob whose `(count)` is wrong |
| functions | every function / hook has a verdict | each `function name(` and each `add_action`/`add_filter` hook in the PHP appears, as a whole word, in a `## Functions and hooks` `Name \| Verdict` row with a verdict |
| requirements | requirements table | `## Requirements` has an `ID \| Requirement \| Verdict \| Evidence` table (written by `checklist.py skeleton`) |
| requirements | notes cite checklist X.Y.Z | the section's "Checklist X.Y.Z" line is the version of `checklist.json` the gate runs with |
| requirements | every row is a checklist item | no row names an ID the checklist does not have |
| requirements | every requirement has a verdict and evidence | each requirement that applies to this theme (shape, declared tags) has a row with Pass, Fail or n/a and evidence. The A11Y items apply to accessibility-ready themes only |
| requirements | every sweep item cites the sweep's count | a sweep item marked Pass or Fail cites `sweep=n` (or `sweep:key=n`) and n is the number of hits in its evidence file |
| requirements | a Pass with sweep hits answers every hit | each hit of a passed sweep item has a `## Sweep hits` row with an answer, matched on its location |
| requirements | every recommendation has a verdict and evidence | Followed, Not followed or n/a, with evidence; Not followed never blocks |
| tiers | tier 2 | `<slug>-<version>-<check>.json` exists for each of `main-landmark`, `local-fonts`, `msgfmt`, `images`, `block-delimiters`, `print-stylesheet`. A result written `"applicable": false` (or `"claimed": false`) passes as n/a; `block-delimiters` is n/a for a theme with no templates, parts or patterns |
| tiers | tier 3 | `<slug>-<version>-cdp.json` from `cdp_check.py --long-title --json` covers 390 and a desktop width (1280 or more), with a keyboard pass at both, a long-title run and no aborted page; screenshots `<slug>-<version>-<view>-<width>.png` at 390 and desktop; for a block theme, `<slug>-<version>-site-editor.json` |
| notes | every template section present | `## ` headings starting Verdict, Requirements, Recommendations, Tags, Functions and hooks, File ledger, Other checks, Not done, Outcome |
| notes | Not done is empty | the section is empty or starts "Nothing" / "None". An optional step not run is said after that word |
| claims | notes header / comment claims … | "full review" or "partial review" before the first `##` of the notes, and in the comment, matches the gate's answer |
| posting | sign-off and posting task | a `### …` heading in the mirror containing "sign off the", the theme name, the version and "review", in any order or case: "Sign off the <Theme> <version> review and post the comment on Trac" |

Everything is matched exactly on keys the template prescribes: a checklist item by its
ID, a ledger row by path, a sweep hit by its location. The gate fetches nothing: the
requirements come from the studio's fixed checklist ([[theme-review-checklist]]), so
two reviews read the handbook the same way. Missing evidence is a FAIL row, never a
skipped one.

The tier 2 file names are this gate's contract. `studio/theme-review/tier2.py` writes
the six tier 2 checks and the checklist sweeps from the zip, `theme-sweep.py` writes
`theme-check`, and `cdp/cdp_site_editor.py` writes the Site Editor result (see
the folder's README). A row passes when its check was run: findings inside a result
are the reviewer's to judge, and the gate shows their count.

## Ledger cells

A File cell is one path, a comma list, or a glob with its count:

| File | Lines | Verdict |
|---|---|---|
| `style.css` | 1-242 | … |
| `parts/header.html, parts/footer.html` | 1 each | … |
| `assets/images/hero-1.jpg, hero-2.jpg` | binary: viewed | … (`hero-2.jpg` inherits `assets/images/`) |
| `assets/fonts/*.woff2 (8)` | binary: name tables | … |

## The handover page

`--handover` replaces four things in the page's data: `review`, `review_note`, `files` (the
full paths of the notes and the comment, the comment empty when there is no such file), and
the **Full-review definition** group, rebuilt from the gate's rows. It appends a
**Review gate (date)** group with every row and sets the Workflow item "Review gate
run" to pass. Everything else on the page is left alone, and running it twice gives
the same page. Statuses are `pass` and `fail`, plus `na` for a row that does not apply
(the posting row on a pre-submission review), so the page can only show what the gate
checked.

## Tests

`studio/tests/test_review_gate.py`, on a fictional theme with stubbed pages. One test
checks that the notes skeleton in `review-template.md` has every section and table
the gate looks for, so the two cannot drift.
