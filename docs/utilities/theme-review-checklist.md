---
tags: [tool, wordpress, theme-review, qa]
god: themis
invoke: studio/theme-review/checklist.py
description: The studio's fixed reading of the WordPress.org Theme Handbook - one checklist item per requirement, written into each review's notes as a table and checked row by row by the review gate
---

# Theme review checklist

`studio/theme-review/checklist.json` is the studio's reading of the WordPress.org Theme
Handbook, one item per requirement. `checklist.py`, beside it, writes the items into a
review's notes as tables, and the review gate ([[theme-review-gate]]) fails any item that
applies to the theme and has no verdict or no evidence.

## Why a fixed file

Until checklist 1.0.0 (BSTD-932), the notes had one row per numbered section of the
handbook's required page: 14 rows standing in for over a hundred separate requirements.
A section-level "Pass" let an approved theme go back to its author with three required
items the review had marked as passed, among them 18 plain-text prices in a PHP pattern
under "every string through gettext".

The checklist is also deliberately **not read from the live pages at review time**.
Reading the pages anew each time lets two reviews interpret them differently. The
handbook changes rarely and the Themes team announces changes, so the studio fixes its
reading once, tests it, and changes it on purpose.

## What is in it

| Prefix | Source | Applies |
|---|---|---|
| `R1.1` to `R14.5` | the required page, one item per requirement, section by section | all, or classic (§10) or block (§11) |
| `R9.F1`-`R9.F19`, `R9.H1`-`R9.H10` | the required page's list of disallowed files and the `style.css` headers, one item per entry | all |
| `FAQ-` | the FAQ's requirements (recommended plugins, block theme options) | all, or block |
| `TC-1` | the Theme Check page: no REQUIRED errors, each one raised or confirmed a false positive | all |
| `TAG-` | the theme tags page, one item per tag, plus the three-subject-tag limit | only when the theme declares the tag |
| `A11Y-1`-`A11Y-18` | the accessibility-ready guidelines | accessibility-ready themes only |
| `T-` | the review team's rules that no handbook page states | as marked |
| `REC-` | recommendations: the recommended page and the page titled "How to do a review (Draft)" | as marked; never blocks |

Each item carries `text` (what is checked), `quote` (the handbook's words, where the text
is not a quote itself), `source` and `section`, `applies`, and where an item needs a
fixed interpretation, `how`. An item that says all, every or no names a `sweep`: tier2.py
(or theme-sweep.py, for Theme Check) writes that sweep's hits over the whole zip, the row
cites the count, and a Pass with hits must answer each hit in `## Sweep hits`.

**The draft page.** "How to do a review (Draft)" is a published handbook page, but it is
titled a draft and calls itself opinionated. Nothing from it decides a pass on its own:
its points are recommendations (`origin: draft`), or a sentence in a requirement's `how`
marked "(from the draft page)".

**Decisions fixed in 1.0.0** (Mark, 2026-11-30): prefixes need four letters (the
required page, over the draft page's three); obfuscated PHP is caught by Theme Check
(TC-1); Theme Check errors are each raised or confirmed false positives; a Pass with sweep hits answers every
hit; reviews open when 1.0.0 shipped are moved onto the new tables with `skeleton`.

**Changed in 1.0.1** (Mark, 2026-11-30), once the lead reviewer's comment behind the two
team rules was read from the Trac notification mail: placeholder email addresses and URLs
use example.com, example.net or example.org only, and `.test` blocks (the comment rejected
an `@theme-name.test` address); an image's origin names its method, and an AI-generated
image is declared as such in the readme. The handbook states neither rule; the AI question
goes to the Themes team, and any answer comes back as a further change.

**Changed in 1.0.2** (Mark, 2026-11-30): two Themes team meeting rulings added as notes on
how R9.9 (the Theme URI page must be about the free theme) and R9.15 (promotional text
makes a screenshot an advertisement) are checked, and REC-37, a non-blocking suggestion to
keep registered trademarks out of theme names, which the team discussed without deciding.

**Changed in 1.1.0** (BSTD-958 and BSTD-945), from what key reviewers raised on themes we had
approved, and a miss on one of our own:

- R9.2 (code not intended for the free version) says what to look for, and has a sweep.
  `plugin-templates` lists the `single-`, `archive-` and `taxonomy-` templates for a post type
  or taxonomy that neither core nor the theme registers. It does not find other code that
  needs the author's plugin; that part is still read by hand.
  A hit fails when it serves the paid version or a plugin that isn't hosted on WordPress.org.
  One for a free companion plugin hosted there passes, because post types belong in a plugin
  (Mark, 2026-12-16).
- REC-38, non-blocking: a classic theme with a dark scheme and `custom-background` stays
  readable in the dark scheme with a light background colour set. Recommendations take no
  sweep, so the row says how to tell whether it applies.
- TAG-43 (`wide-blocks`) is measured inside post content.
- REC-39 to REC-42, all non-blocking, as the key reviewers raised them: the empty-state message
  fits search, archive and 404; a core option is changed only behind core's own capability
  (`manage_options` for Reading settings); a filter on shared output changes only the places it
  was written for; "Tested up to" is the current version. R10.4, R12.8 and R9.H6 say where the
  requirement ends and the recommendation starts. The template's hook inventory asks for the
  places a shared filter reaches.

Notes written with an earlier version need `tier2.py` and then `skeleton` run again. An R9.2
row that already has a verdict is kept as it was, so add `plugin-templates=n` to it by hand; the
gate fails the row until then.

**Changed in 1.2.0** (BSTD-990), from a fault our reviews had passed:

- R9.1 (themes must be complete) has a sweep. `empty-folders` lists the folders in the zip that
  hold no files, and a Domain Path header whose folder is missing or empty. Other unfinished
  parts are still looked for by hand.

As with 1.1.0, run `tier2.py` and then `skeleton` again on notes written with an earlier version. An
R9.1 row that already has a verdict needs `empty-folders=n` added by hand.

**Changed in 1.2.1** (BSTD-989): for R9.12 (originals of minified files), `minified-sources` also
reports a `.js` file that has the original's name but is the minified code with line breaks added.
A short script with nothing to rename can be reported too, so open the file before failing the row.
A readable `.css` copy with the same rules still counts as the original. An R9.12 row that already
has a verdict needs its new `minified-sources` count if that changed.

**Changed in 1.3.0** (BSTD-944), from two points a key reviewer raised on a theme we had approved.
Both were recommendations there, so neither blocks:

- REC-43: a block template whose name is not in the template hierarchy is listed in `theme.json`
  `customTemplates`, with a title and post types. `tier2.py` writes `custom-templates`.
- REC-44: every image, icon and font is used by the theme. `tier2.py` writes `unused-assets`: the
  files that no PHP, HTML, JSON, CSS or JS file names. The readme and comments don't count.

Recommendations take no sweep, so the gate doesn't count these findings and they get no Sweep hits
rows: cite the result in the row. Run `tier2.py` and then `skeleton` again on notes written with an
earlier version.

## Usage

```bash
# After tier2.py and theme-sweep.py have written the evidence:
python3 -I studio/theme-review/checklist.py skeleton <reports>/<slug>-<version>.md

# The file itself: unique IDs, known sources and sweeps
python3 -I studio/theme-review/checklist.py validate

# Maintenance only, when the Themes team announces a handbook change:
python3 -I studio/theme-review/checklist.py diff-handbook
```

`skeleton` writes `## Requirements`, `## Recommendations` and `## Sweep hits`, replacing
an old `## Handbook required` / `## Accessibility guidelines` section. Items that do not
apply come pre-filled `n/a` with the reason; sweep items come with their count; every
hit gets a Sweep hits row. Run it again after a sweep is re-run: rows already filled in
are kept.

`diff-handbook` fetches each source page and lists every item whose quote is no longer
on it. It is never part of a review.

## Changing the checklist

Edit `checklist.json` by hand. Never renumber or reuse an ID: a retired item keeps its
ID with `"retired": true`. Bump `version` on any change; the gate checks that the notes
cite the version it runs with. Update the pinned counts in
`studio/tests/test_theme_review_checklist.py` in the same commit.
