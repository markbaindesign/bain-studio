---
tags: [tool, wordpress, theme-review, qa]
god: themis
invoke: studio/theme-review/theme-sweep.py
description: Tooling for wordpress.org theme reviews - the mechanical sweep, the CDP rendering and keyboard check, and the house review template - run against a DDEV review install
---

# Theme review tooling

Tools for reviewing themes submitted to the wordpress.org theme directory, in
`studio/theme-review/`. They produce **candidates, never findings**: every row is
something a reviewer opens and judges.

| File | What it does |
|---|---|
| `theme-sweep.py` | Fetches and installs a submitted zip, restores the content baseline, crawls with `WP_DEBUG` on, runs Theme Check, checks the header, tags, prefixes, text domain, remote hosts, minified sources, screenshot and custom logo. Writes `<slug>-<version>-sweep.md`. |
| `cdp/cdp_check.py` | Headless Chromium at 390 and 1440: overflow, a whole-page keyboard pass and the open-menu keyboard pass on every page, optionally again with a long site title. `--json` for the review gate. |
| `tier2.py` | The six tier 2 structural checks from the zip (main landmark, local fonts, msgfmt, images, block delimiters, print stylesheet) and the checklist sweeps (untranslated text, email domains, resource inventory, disallowed files, style headers, line endings, minified sources, remote resources, plugin templates, empty folders) and two checks behind recommendations (custom templates, unused assets), one JSON result each. No WordPress needed. |
| `checklist.json`, `checklist.py` | The studio's fixed reading of the Theme Handbook, one item per requirement, and the script that writes it into the notes as tables and validates it. See [[theme-review-checklist]]. |
| `cdp/cdp_site_editor.py` | Signs headless Chromium in as an admin and runs the Site Editor's own block validator over every template, part and theme pattern; the gate's `site-editor.json`. |
| `review-gate.py` | Checks a review's notes, zip, evidence and comment against the full-review definition, ends FULL or PARTIAL and ready to post or not, and fills the handover page. See [[theme-review-gate]]. |
| `review-template.md` | The house format: full and partial review defined, order of checks, Trac status, the notes and comment skeletons, the handover page as the last step. |
| `README.md` | Detail on each check and the licence notes. |

## Where it runs from

The review install reads these files from the **ops worktree**,
`/home/bain/ops/bain-studio/studio/theme-review/` (ADR 014), not from the dev
checkout, so a branch switch here never changes the template a review is reading.
A change reaches reviews when it is released and deployed with
`studio/scripts/ops-deploy.sh`. The review project's own `CLAUDE.md` names its
symlink and commands.

## Usage

From the review install's root:

```bash
THEME_REVIEW_REPORTS=<reviews folder>/<theme> \
  python3 -I /home/bain/ops/bain-studio/studio/theme-review/theme-sweep.py run <slug> <version>

python3 -I /home/bain/ops/bain-studio/studio/theme-review/cdp/cdp_check.py \
  https://<site> <slug> / /sample-page/ --long-title \
  --json <reviews folder>/<theme>/evidence/<slug>-<version>-cdp.json

python3 -I /home/bain/ops/bain-studio/studio/theme-review/tier2.py \
  <reviews folder>/<theme>/<slug>-<version>.md

python3 -I /home/bain/ops/bain-studio/studio/theme-review/checklist.py skeleton \
  <reviews folder>/<theme>/<slug>-<version>.md

python3 -I /home/bain/ops/bain-studio/studio/theme-review/cdp/cdp_site_editor.py \
  https://<site> <slug> --version <version> \
  --json <reviews folder>/<theme>/evidence/<slug>-<version>-site-editor.json

python3 -I /home/bain/ops/bain-studio/studio/theme-review/review-gate.py \
  <reviews folder>/<theme>/<slug>-<version>.md --handover <handover page>
```

`theme-sweep.py reset` puts the content baseline back after a theme has changed it.

For a theme not on wordpress.org yet (the studio's own, before submission), install a local
zip instead of downloading one, then gate it with `review-gate.py --pre-submission`:

```bash
THEME_REVIEW_REPORTS=<reviews folder>/<theme> \
  python3 -I /home/bain/ops/bain-studio/studio/theme-review/theme-sweep.py run-local <path/to/theme.zip>
```

`install-zip <path> [--version X]` installs only. The slug is the zip's top folder and the
version is read from its `style.css`.

## Tests

```bash
python3 -m pytest studio/tests/test_theme_sweep.py studio/tests/test_theme_review_cdp.py
```

They cover the file-reading half of the sweep and the summaries in `cdp_check.py`.
The DDEV and Chromium halves are checked by running the tools on a real zip in the
review install.

## Keep it public-safe

This repo is public. No theme author, ticket number, review outcome or machine path
beyond the studio's own goes in these files: the template's lessons are written
about "a theme", and the review notes themselves live in Dropbox.
