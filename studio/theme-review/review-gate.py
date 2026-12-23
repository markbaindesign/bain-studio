#!/usr/bin/env python3
"""Review gate for a wordpress.org theme review: is it FULL or PARTIAL, and may it post?

Reads a review's notes, the theme zip, the Trac comment, the evidence folder and the
review project's Asana mirror, prints one PASS/FAIL row per check like a unit-test
run, and ends on FULL or PARTIAL.

Usage:
    review-gate.py <notes.md> [--zip FILE] [--comment FILE] [--evidence DIR]
                   [--project DIR] [--mirror FILE]
                   [--handover-json FILE] [--handover PAGE.html]

<notes.md> is `<reports>/<slug>-<version>.md`; the slug and version come from its
name. Defaults, all overridable:

    --zip       <project>/review-zips/<slug>.<version>.zip
    --comment   <reports>/<slug>-<version>-trac-comment.txt
    --evidence  <reports>/evidence/
    --mirror    <project>/asana-mirror.md
    --project   the current directory (the DDEV review install), as for theme-sweep

Two questions, kept apart:

- **Review type.** FULL only when every check in the five-point definition passes
  (ledger, functions and hooks, every checklist item answered, tiers 2 and 3,
  notes complete with Not done empty). Anything else is PARTIAL, and the failing
  rows are its gaps.
- **Ready to post.** The notes' header and the comment both claim the type the gate
  found, and the sign-off and posting task exists. A partial review that says it is
  partial is postable; a review that calls itself full when it is not, is not.

`--pre-submission` is for the studio's own theme, reviewed before it is submitted: there is
no Trac ticket, so the sign-off and posting row is n/a, the verdict reads "ready to submit",
and the handover fragment sets `ticket` to 0 so the page shows no ticket button.

Exit status: 0 ready to post (FULL or PARTIAL), 1 not ready, 2 could not run. The same
under --pre-submission, where 0 means ready to submit.

Every check is an exact match against keys the review template prescribes: a
checklist item by its ID (checklist.json, never the live handbook), a ledger row by
file path, a sweep hit by its location. Evidence that is missing is a FAIL row, never
a skipped one: a gate that passes what it could not check is worse than no gate.

`--handover-json` writes the handover page's JSON fragment built from these results
(review type, review note, the definition group, the gate group). `--handover`
writes the same fragment into an existing handover page's `handover-data` block,
with the paths of the notes and the comment, replacing those keys and leaving everything else on the page alone.
"""
import argparse
import fnmatch
import json
import re
import sys
from collections import Counter
from datetime import date
from pathlib import Path

# The scripts run under `python3 -I`, which leaves this folder off the import path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import checklist  # noqa: E402

# Notes sections the template prescribes, in order. Matched on the start of an `## `
# heading, so "## Requirements, checklist 1.0.0" satisfies "Requirements".
SECTIONS = [
    "Verdict",
    "Requirements",
    "Recommendations",
    "Tags",
    "Functions and hooks",
    "File ledger",
    "Other checks",
    "Not done",
    "Outcome",
]

# Evidence contract. Every file is <evidence>/<slug>-<version>-<name>.json, so one
# folder holds several versions without one standing in for another. tier2.py, beside
# this file, writes the six tier 2 results; cdp/cdp_check.py the tier 3 one.
TIER2 = {
    "main-landmark": "<main> in every template",
    "local-fonts": "font sources local",
    "msgfmt": "msgfmt on every catalogue",
    "images": "image dimensions and metadata",
    "block-delimiters": "wp: block delimiters balanced",
    "print-stylesheet": "@media print, when the readme claims one",
}
CDP = "cdp"                    # cdp/cdp_check.py --long-title --json
SITE_EDITOR = "site-editor"    # Site Editor block validation, block themes only
PHONE = 390
DESKTOP_MIN = 1280

# "Nothing." alone, or followed by a new sentence about an optional step not run.
# "None of the tier 3 checks were run." is not empty.
NOTHING = re.compile(r"^\s*(nothing|none)\s*(?:\.|$)", re.I)


# --------------------------------------------------------------------------
# Results
# --------------------------------------------------------------------------

class Row:
    """One check. `na` marks a check that does not apply to this review: it counts
    as passed, prints N/A and shows grey on the handover page."""
    def __init__(self, group, name, ok, detail="", na=False):
        self.group, self.name, self.ok, self.detail, self.na = group, name, ok or na, detail, na

    def line(self):
        mark = "N/A " if self.na else ("PASS" if self.ok else "FAIL")
        return "%s  %-11s %s%s" % (mark, self.group, self.name,
                                   " - " + self.detail if self.detail else "")


# Groups that decide the review type, mapped to the five-point definition.
DEFINITION = [
    ("files", "Every file read line by line in this version"),
    ("functions", "Every function and hook has a verdict"),
    ("requirements", "Every checklist item has a verdict and evidence"),
    ("tiers", "Tiers 2 and 3 results present (tier 1 is the sweep, not checked)"),
    ("notes", "Notes complete, Not done empty"),
]
POSTING = ("claims", "posting")


# --------------------------------------------------------------------------
# Notes parsing
# --------------------------------------------------------------------------

def sections(text):
    """{heading: body} for every `## ` heading. The body runs to the next `## `."""
    out, name, buf = {}, None, []
    in_fence = False
    for line in text.splitlines():
        if line.startswith("```"):
            in_fence = not in_fence
        if not in_fence and line.startswith("## "):
            if name is not None:
                out[name] = "\n".join(buf).strip()
            name, buf = line[3:].strip(), []
        elif name is not None:
            buf.append(line)
    if name is not None:
        out[name] = "\n".join(buf).strip()
    return out


def find_section(secs, prefix):
    for name, body in secs.items():
        if name.lower().startswith(prefix.lower()):
            return name, body
    return None, None


def header_block(text):
    """Everything before the first `## ` heading."""
    return text.split("\n## ", 1)[0]


def split_row(line):
    cells = line.strip().strip("|").split("|")
    return [c.strip() for c in cells]


def tables(body):
    """Every markdown table in body, as (header cells, [row cells])."""
    found, cur = [], None
    for line in (body or "").splitlines():
        s = line.strip()
        if s.startswith("|"):
            cells = split_row(s)
            if cur is None:
                cur = (cells, [])
            elif all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                continue
            else:
                cur[1].append(cells)
        elif cur is not None:
            found.append(cur)
            cur = None
    if cur is not None:
        found.append(cur)
    return found


def table_with(body, header):
    want = [h.lower() for h in header]
    for head, rows in tables(body):
        if [h.lower() for h in head] == want:
            return rows
    return None


def strip_md(s):
    # Backticks and bold only: a single `*` is a glob in a ledger cell.
    return s.replace("`", "").replace("**", "").strip()


def claim(text):
    """'full', 'partial', 'both' or None, from 'full review' / 'partial review'."""
    t = text.lower()
    full = re.search(r"\bfull review\b", t) is not None
    part = re.search(r"\bpartial review\b", t) is not None
    if full and part:
        return "both"
    return "full" if full else "partial" if part else None


# --------------------------------------------------------------------------
# Zip
# --------------------------------------------------------------------------

zip_files = checklist.zip_files


style_header = checklist.style_header


def is_accessibility_ready(header):
    return "accessibility-ready" in [t.strip().lower() for t in header.get("tags", "").split(",")]


def is_block_theme(files):
    return "templates/index.html" in files


FUNC_RE = re.compile(r"^\s*(?:(?:public|private|protected|static|final|abstract)\s+)*"
                     r"function\s+&?\s*([A-Za-z_]\w*)\s*\(", re.M)
HOOK_RE = re.compile(r"\badd_(?:action|filter)\s*\(\s*['\"]([^'\"]+)['\"]")


def functions_and_hooks(files):
    funcs, hooks = set(), set()
    for rel, data in files.items():
        if not rel.endswith(".php"):
            continue
        src = data.decode("utf-8", "replace")
        funcs.update(FUNC_RE.findall(src))
        hooks.update(HOOK_RE.findall(src))
    return sorted(funcs), sorted(hooks)


# --------------------------------------------------------------------------
# Ledger
# --------------------------------------------------------------------------

COUNT_RE = re.compile(r"\s*\((\d+)\)\s*$")


def expand_cell(cell, paths):
    """Resolve a ledger File cell to the zip paths it names.

    A cell is one path, a comma list (later items inherit the first item's folder
    when they have none of their own), or a glob with its count in brackets:
    `assets/fonts/*.woff2 (8)`. Returns (matched paths, problems)."""
    problems, matched = [], []
    base = ""
    for i, item in enumerate(strip_md(cell).split(",")):
        item = item.strip()
        if not item:
            continue
        count = None
        m = COUNT_RE.search(item)
        if m:
            count, item = int(m.group(1)), item[:m.start()].strip()
        if i == 0:
            base = item.rsplit("/", 1)[0] + "/" if "/" in item else ""
        elif "/" not in item:
            item = base + item
        if any(ch in item for ch in "*?["):
            hits = sorted(p for p in paths if fnmatch.fnmatchcase(p, item))
            if count is None:
                problems.append("glob `%s` has no (count)" % item)
            elif count != len(hits):
                problems.append("glob `%s` says %d, zip has %d" % (item, count, len(hits)))
            if not hits:
                problems.append("glob `%s` matches nothing in the zip" % item)
            matched += hits
        elif item in paths:
            matched.append(item)
        else:
            problems.append("`%s` is not in the zip" % item)
    return matched, problems


def check_ledger(notes_secs, files):
    rows = []
    _, body = find_section(notes_secs, "File ledger")
    table = table_with(body, ["File", "Lines", "Verdict"]) if body else None
    if table is None:
        rows.append(Row("files", "ledger table", False,
                        "no `## File ledger` with a File | Lines | Verdict table"))
        return rows
    paths = set(files)
    covered, bad = set(), []
    for cells in table:
        if len(cells) < 3:
            bad.append("short row: %s" % " | ".join(cells))
            continue
        hit, problems = expand_cell(cells[0], paths)
        if not cells[1]:
            problems.append("no line ranges")
        if not cells[2]:
            problems.append("no verdict")
        if problems:
            bad.append("%s: %s" % (strip_md(cells[0]), "; ".join(problems)))
        else:
            covered.update(hit)
    missing = sorted(paths - covered)
    rows.append(Row("files", "every zip file has a ledger row", not missing,
                    "%d of %d covered%s" % (len(paths) - len(missing), len(paths),
                                            "; missing: " + ", ".join(missing[:12]) +
                                            (" ..." if len(missing) > 12 else "")
                                            if missing else "")))
    rows.append(Row("files", "every ledger row has lines and a verdict", not bad,
                    "; ".join(bad[:6]) + (" ..." if len(bad) > 6 else "")))
    return rows


# --------------------------------------------------------------------------
# Functions and hooks
# --------------------------------------------------------------------------

def check_functions(notes_secs, files):
    funcs, hooks = functions_and_hooks(files)
    _, body = find_section(notes_secs, "Functions and hooks")
    table = table_with(body, ["Name", "Verdict"]) if body else None
    if table is None:
        return [Row("functions", "inventory table", False,
                    "no `## Functions and hooks` with a Name | Verdict table")]
    names = " ".join(strip_md(c[0]) for c in table if len(c) >= 2 and c[1])

    def has(word):
        return re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(word), names) is not None

    rows = []
    for kind, items in (("function", funcs), ("hook", hooks)):
        missing = [w for w in items if not has(w)]
        rows.append(Row("functions", "every %s has a verdict" % kind, not missing,
                        "%d of %d%s" % (len(items) - len(missing), len(items),
                                        "; missing: " + ", ".join(missing) if missing else "")))
    return rows


# --------------------------------------------------------------------------
# Requirements, from the studio's fixed checklist
# --------------------------------------------------------------------------

def check_requirements(notes_text, files, evidence, stem, data=None):
    """One row per question, each listing what fails it. The items come from
    checklist.json, never from the live handbook, so every review reads the handbook
    the same way (BSTD-932)."""
    data = data or checklist.load()
    facts = checklist.theme_facts(files)
    req_body = checklist.section_body(notes_text, checklist.REQUIREMENTS)
    rec_body = checklist.section_body(notes_text, checklist.RECOMMENDATIONS)
    req_rows = checklist.table_rows(req_body, checklist.REQ_HEAD) if req_body is not None else None
    rec_rows = checklist.table_rows(rec_body, checklist.REC_HEAD) if rec_body is not None else None
    if req_rows is None:
        return [Row("requirements", "requirements table", False,
                    "no `## Requirements` with an ID | Requirement | Verdict | Evidence table: "
                    "run checklist.py skeleton")]
    rows = []
    cited = re.search(r"\bchecklist\s+(\d+\.\d+\.\d+)", req_body, re.I)
    rows.append(Row("requirements", "notes cite checklist %s" % data["version"],
                    bool(cited) and cited.group(1) == data["version"],
                    "cites %s" % cited.group(1) if cited else "no 'Checklist X.Y.Z' line"))

    known = {i["id"]: i for i in data["items"]}
    got = {}
    for cells in req_rows + (rec_rows or []):
        if cells and cells[0]:
            got[checklist.strip_id(cells[0])] = cells + [""] * (4 - len(cells))
    unknown = sorted(k for k in got if k not in known)
    rows.append(Row("requirements", "every row is a checklist item", not unknown,
                    "unknown: " + ", ".join(unknown[:10]) if unknown else ""))

    hit_rows = checklist.table_rows(checklist.section_body(notes_text, checklist.SWEEP_HITS),
                                    checklist.HIT_HEAD) or []
    answered = Counter((checklist.strip_id(c[0]), checklist.strip_id(c[1])) for c in hit_rows
                       if len(c) >= 3 and not checklist.placeholder(c[2]))

    def judge(kind, verdicts):
        bad = []
        items = [i for i in checklist.live(data, kind) if checklist.applies(i, facts)[0]]
        for it in items:
            cells = got.get(it["id"])
            if cells is None:
                bad.append("%s no row" % it["id"])
                continue
            v = checklist.verdict(cells[2])
            if v not in verdicts:
                bad.append("%s no verdict" % it["id"])
            elif checklist.placeholder(cells[3]):
                bad.append("%s no evidence" % it["id"])
        return items, bad

    items, bad = judge("requirement", checklist.REQ_VERDICTS)
    rows.append(Row("requirements", "every requirement has a verdict and evidence", not bad,
                    "%d of %d%s" % (len(items) - len(bad), len(items),
                                    "; " + ", ".join(bad[:12]) + (" ..." if len(bad) > 12 else "") if bad else "")))

    count_bad, hit_bad = [], []
    for it in items:
        cells = got.get(it["id"])
        # n/a does not excuse an applicable sweep item: the sweep still has to have run,
        # its count cited, and its hits answered, as for a Pass.
        if not it.get("sweep") or cells is None or checklist.verdict(cells[2]) not in ("pass", "fail", "n/a"):
            continue
        lab = checklist.label(it)
        ev, err = checklist.load_evidence(evidence, stem, it["sweep"])
        if ev is None:
            count_bad.append("%s %s" % (it["id"], err))
            continue
        found = checklist.hits(it, ev)
        said = checklist.counts(cells[3]).get(lab)
        if said != len(found):
            count_bad.append("%s says %s=%s, sweep found %d" % (it["id"], lab, "?" if said is None else said, len(found)))
            continue
        if checklist.verdict(cells[2]) in ("pass", "n/a") and found:
            need = Counter(checklist.hit_key(f) for f in found)
            short = sum(max(0, n - answered[(lab, k)]) for k, n in need.items())
            if short:
                hit_bad.append("%s %s with %d of %d hit(s) unanswered" % (
                    it["id"], "passes" if checklist.verdict(cells[2]) == "pass" else "is n/a",
                    short, len(found)))
    rows.append(Row("requirements", "every sweep item cites the sweep's count", not count_bad,
                    "; ".join(count_bad[:8]) + (" ..." if len(count_bad) > 8 else "")))
    rows.append(Row("requirements", "a Pass with sweep hits answers every hit", not hit_bad,
                    "; ".join(hit_bad[:8]) + (" ..." if len(hit_bad) > 8 else "")))

    if rec_rows is None:
        rows.append(Row("requirements", "recommendations table", False,
                        "no `## Recommendations` with an ID | Recommendation | Verdict | Evidence table"))
    else:
        recs, bad = judge("recommendation", checklist.REC_VERDICTS)
        rows.append(Row("requirements", "every recommendation has a verdict and evidence", not bad,
                        "%d of %d%s" % (len(recs) - len(bad), len(recs),
                                        "; " + ", ".join(bad[:12]) + (" ..." if len(bad) > 12 else "") if bad else "")))
    return rows


# --------------------------------------------------------------------------
# Evidence
# --------------------------------------------------------------------------

def load_json(path):
    try:
        return json.loads(path.read_text()), None
    except FileNotFoundError:
        return None, "missing %s" % path.name
    except ValueError as e:
        return None, "%s is not JSON (%s)" % (path.name, e)


def has_block_markup(files):
    """Any template, part or pattern in the zip. A classic theme without them has no
    `wp:` delimiters to balance, so that check does not apply (BSTD-914)."""
    return any(p.startswith(("templates/", "parts/", "patterns/")) and p.endswith((".html", ".php"))
               for p in files)


def check_tier2(evidence, stem, files=None):
    """One row per tier 2 check: PASS when its result file exists, because the gate
    asks whether the check was done; what it found is the reviewer's to judge.
    A result written with "applicable": false (tier2.py does this for a print check
    the readme makes no claim for) passes as n/a. block-delimiters is n/a for a theme
    with no block markup at all, file or no file."""
    rows = []
    for name, label in TIER2.items():
        row = "tier 2: %s" % label
        if name == "block-delimiters" and files is not None and not has_block_markup(files):
            rows.append(Row("tiers", row, True, "n/a: no templates, parts or patterns"))
            continue
        data, err = load_json(evidence / ("%s-%s.json" % (stem, name)))
        if data is None:
            rows.append(Row("tiers", row, False, err or ""))
            continue
        if isinstance(data, dict) and (data.get("applicable") is False or data.get("claimed") is False):
            rows.append(Row("tiers", row, True, "n/a: %s" % (data.get("note") or "does not apply")))
            continue
        findings = data.get("findings") if isinstance(data, dict) else None
        rows.append(Row("tiers", row, True,
                        "done, %d finding(s) for the reviewer" % len(findings) if findings else ""))
    return rows


def check_tier3(evidence, stem, block):
    rows = []
    rec, err = load_json(evidence / ("%s-%s.json" % (stem, CDP)))
    if rec is None:
        rows.append(Row("tiers", "tier 3: cdp_check result", False, err))
    else:
        pages = rec.get("pages") or []
        widths = {p.get("width") for p in pages if p.get("status") != "abort"}
        phone = PHONE in widths
        desk = any(isinstance(w, int) and w >= DESKTOP_MIN for w in widths)
        kbd = {p.get("width") for p in pages if p.get("keyboard") and p.get("status") != "abort"}
        rows.append(Row("tiers", "tier 3: running site at %d and desktop" % PHONE, phone and desk,
                        "widths measured: %s" % sorted(w for w in widths if w is not None)))
        rows.append(Row("tiers", "tier 3: keyboard pass at both widths",
                        PHONE in kbd and any(isinstance(w, int) and w >= DESKTOP_MIN for w in kbd),
                        "keyboard at: %s" % sorted(w for w in kbd if w is not None)))
        long_ok = bool(rec.get("long_title")) and any(p.get("title") == "long" for p in pages)
        rows.append(Row("tiers", "tier 3: long site title", long_ok,
                        "" if long_ok else "run cdp_check with --long-title"))
        rows.append(Row("tiers", "tier 3: no aborted page", not rec.get("aborted"),
                        "%s aborted" % rec.get("aborted") if rec.get("aborted") else ""))
    shots = {int(m.group(1)) for p in evidence.glob("%s-*.png" % stem)
             for m in [re.search(r"-(\d{3,4})\.png$", p.name)] if m}
    ok = PHONE in shots and any(w >= DESKTOP_MIN for w in shots)
    rows.append(Row("tiers", "tier 3: screenshots at %d and desktop" % PHONE, ok,
                    "widths: %s" % sorted(shots) if shots else "no %s-*-<width>.png" % stem))
    if block:
        data, err = load_json(evidence / ("%s-%s.json" % (stem, SITE_EDITOR)))
        rows.append(Row("tiers", "tier 3: Site Editor block validation", data is not None, err or ""))
    return rows


# --------------------------------------------------------------------------
# Notes and claims
# --------------------------------------------------------------------------

def check_notes(notes_secs):
    want = SECTIONS
    missing = [s for s in want if find_section(notes_secs, s)[0] is None]
    rows = [Row("notes", "every template section present", not missing,
                "missing: " + ", ".join(missing) if missing else "")]
    _, body = find_section(notes_secs, "Not done")
    if body is None:
        rows.append(Row("notes", "Not done is empty", False, "no `## Not done` section"))
    else:
        ok = not body.strip() or NOTHING.match(body) is not None
        first = body.strip().splitlines()[0] if body.strip() else ""
        rows.append(Row("notes", "Not done is empty", ok, "" if ok else "lists: %s" % first[:120]))
    return rows


def check_claims(notes_text, comment_path, granted, pre_submission=False):
    rows = []
    head = claim(header_block(notes_text))
    rows.append(Row("claims", "notes header claims %s" % granted, head == granted,
                    "claims %s" % (head or "neither")))
    try:
        comment = comment_path.read_text()
    except FileNotFoundError:
        if pre_submission:
            # No Trac ticket, so no comment to post. A comment file written anyway
            # (notes for the author) is still checked below.
            rows.append(Row("claims", "comment claims %s" % granted, True,
                            "pre-submission review, no Trac comment", na=True))
        else:
            rows.append(Row("claims", "comment claims %s" % granted, False,
                            "missing %s" % comment_path.name))
        return rows
    said = claim(comment)
    rows.append(Row("claims", "comment claims %s" % granted, said == granted,
                    "claims %s" % (said or "neither")))
    return rows


def posting_title(title, theme_name, version):
    """Is this the review's sign-off and posting task? Any title carrying "sign off
    the", the theme name, the version and "review" counts, in any order and case: the
    current "Sign off the Quill Press 1.2.0 review and post the comment on Trac" and
    the old prefixed "Quill Press: sign off the 1.2.0 review" alike (BSTD-922)."""
    t = title.lower()
    return ("sign off the" in t and "review" in t and theme_name.lower() in t
            and re.search(r"(?<![\w.])%s(?![\w]|\.\d)" % re.escape(version.lower()), t) is not None)


def check_posting(mirror, theme_name, version, pre_submission=False, already_posted=False):
    name = "sign-off and posting task"
    if pre_submission:
        # The studio's own theme, reviewed before it is submitted: there is no Trac
        # ticket to post to, so no sign-off and posting task either.
        return [Row("posting", name, True, "pre-submission review, no Trac ticket", na=True)]
    if already_posted:
        # The comment is on Trac already, so no task is waiting to post it.
        return [Row("posting", name, True, "comment already posted", na=True)]
    try:
        text = mirror.read_text()
    except FileNotFoundError:
        return [Row("posting", name, False, "no mirror at %s" % mirror)]
    hit = None
    for line in text.splitlines():
        if line.startswith("### ") and posting_title(line, theme_name, version):
            hit = line[4:].split(" ", 1)[0]
            break
    return [Row("posting", name, hit is not None,
                hit or "no task titled 'Sign off the %s %s review ...'" % (theme_name, version))]


# --------------------------------------------------------------------------
# Gate
# --------------------------------------------------------------------------

def run_gate(notes_path, zip_path, comment_path, evidence, mirror,
             pre_submission=False, already_posted=False):
    notes_path = Path(notes_path)
    stem = notes_path.stem
    notes_text = notes_path.read_text()
    secs = sections(notes_text)
    files = zip_files(zip_path)
    header = style_header(files)
    a11y = is_accessibility_ready(header)
    block = is_block_theme(files)
    version = header.get("version") or stem.rsplit("-", 1)[-1]

    rows = []
    rows += check_ledger(secs, files)
    rows += check_functions(secs, files)
    rows += check_requirements(notes_text, files, Path(evidence), stem)
    rows += check_tier2(Path(evidence), stem, files)
    rows += check_tier3(Path(evidence), stem, block)
    rows += check_notes(secs)
    granted = "full" if all(r.ok for r in rows) else "partial"
    rows += check_claims(notes_text, Path(comment_path), granted, pre_submission)
    rows += check_posting(Path(mirror), header.get("theme name", ""), version, pre_submission,
                          already_posted)
    postable = all(r.ok for r in rows if r.group in POSTING)
    return {
        "theme": header.get("theme name", ""),
        "version": version,
        "shape": "block" if block else "classic",
        "accessibility_ready": a11y,
        "review": granted,
        "postable": postable,
        "pre_submission": pre_submission,
        "rows": rows,
    }


def readiness(result):
    """The readiness line's wording: a pre-submission review is submitted, not posted."""
    return "ready to submit" if result.get("pre_submission") else "ready to post"


def handover_fragment(result):
    def status(ok, na=False):
        return "na" if na else ("pass" if ok else "fail")

    gaps = [r for r in result["rows"] if not r.ok and r.group not in POSTING]
    definition = []
    for group, label in DEFINITION:
        g = [r for r in result["rows"] if r.group == group]
        bad = [r for r in g if not r.ok]
        definition.append({"label": label, "status": status(not bad),
                           "note": "; ".join(r.name for r in bad)})
    if result["review"] == "full":
        note = "Review gate: all five points of the full-review definition pass."
    else:
        note = "Review gate: %d gap%s - %s." % (len(gaps), "" if len(gaps) == 1 else "s",
                                               "; ".join(r.name for r in gaps[:4]) +
                                               (" ..." if len(gaps) > 4 else ""))
    fragment = {
        "review": result["review"],
        "review_note": note,
        "postable": result["postable"],
        "readiness": readiness(result),
        "groups": [
            {"name": "Full-review definition", "items": definition},
            {"name": "Review gate (%s)" % date.today().isoformat(),
             "items": [{"label": r.name, "status": status(r.ok, r.na), "note": r.detail}
                       for r in result["rows"]]},
        ],
    }
    if result.get("pre_submission"):
        # No ticket yet: 0 makes the page leave the ticket link and button out.
        fragment["ticket"] = 0
    return fragment


HANDOVER_RE = re.compile(r'(<script type="application/json" id="handover-data">)(.*?)(</script>)', re.S)


def write_handover(page, fragment, notes, comment):
    """Write the gate's results into the page. `files` is set here too: the page shows
    both paths, and one written by hand without them came out blank. A comment that does
    not exist (a pre-submission review has none) is "", so the page offers no dead link."""
    text = page.read_text()
    m = HANDOVER_RE.search(text)
    if not m:
        raise ValueError("%s has no handover-data block" % page)
    data = json.loads(m.group(2))
    data["review"] = fragment["review"]  # "postable" is the gate's, not the page's
    data["review_note"] = fragment["review_note"]
    if "ticket" in fragment:
        data["ticket"] = fragment["ticket"]
    data["files"] = {**(data.get("files") or {}),
                     "comment": str(Path(comment).resolve()) if Path(comment).is_file() else "",
                     "notes": str(Path(notes).resolve())}
    keep = [g for g in data.get("groups", [])
            if g.get("name") != "Full-review definition" and not g.get("name", "").startswith("Review gate")]
    for g in keep:
        for item in g.get("items", []):
            if item.get("label") == "Review gate run":
                item["status"] = "pass" if fragment["postable"] else "fail"
                item["note"] = "%s, %s: %s, %s" % (
                    fragment["review"].upper(), fragment.get("readiness", "ready to post"),
                    "yes" if fragment["postable"] else "no",
                    date.today().isoformat())
    data["groups"] = [fragment["groups"][0]] + keep + [fragment["groups"][1]]
    body = "\n" + json.dumps(data, indent=1, ensure_ascii=False) + "\n"
    page.write_text(text[:m.start(2)] + body + text[m.end(2):])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("notes", help="<reports>/<slug>-<version>.md")
    ap.add_argument("--project", default=".", help="DDEV review install (default: cwd)")
    ap.add_argument("--zip")
    ap.add_argument("--comment")
    ap.add_argument("--evidence")
    ap.add_argument("--mirror")
    ap.add_argument("--handover-json", help="write the handover JSON fragment here")
    ap.add_argument("--handover", help="update this handover page's data block in place")
    ap.add_argument("--already-posted", action="store_true",
                    help="the review comment is already on Trac: no posting task is needed")
    ap.add_argument("--pre-submission", action="store_true",
                    help="the studio's own theme, before submission: no Trac ticket, so the "
                         "posting row is n/a and the verdict is 'ready to submit'")
    a = ap.parse_args(argv)

    notes = Path(a.notes)
    m = re.fullmatch(r"(.+)-(\d+(?:\.\d+)*)", notes.stem)
    if not notes.is_file() or not m:
        print("notes must be an existing <slug>-<version>.md: %s" % notes, file=sys.stderr)
        return 2
    slug, version = m.groups()
    project = Path(a.project)
    reports = notes.parent
    zip_path = Path(a.zip) if a.zip else project / "review-zips" / ("%s.%s.zip" % (slug, version))
    if not zip_path.is_file():
        print("no zip at %s (pass --zip, or run from the review install)" % zip_path, file=sys.stderr)
        return 2
    comment = Path(a.comment) if a.comment else reports / ("%s-trac-comment.txt" % notes.stem)
    evidence = Path(a.evidence) if a.evidence else reports / "evidence"
    mirror = Path(a.mirror) if a.mirror else project / "asana-mirror.md"

    result = run_gate(notes, zip_path, comment, evidence, mirror, pre_submission=a.pre_submission,
                      already_posted=a.already_posted)
    print("review gate: %s %s (%s%s)" % (result["theme"], result["version"], result["shape"],
                                         ", accessibility-ready" if result["accessibility_ready"] else ""))
    for r in result["rows"]:
        print(r.line())
    gaps = sum(1 for r in result["rows"] if not r.ok and r.group not in POSTING)
    print()
    print("%s%s" % (result["review"].upper(), " (%d gap%s)" % (gaps, "" if gaps == 1 else "s") if gaps else ""))
    print("%s: %s" % (readiness(result), "yes" if result["postable"] else "no"))

    fragment = handover_fragment(result)
    if a.handover_json:
        Path(a.handover_json).write_text(json.dumps(fragment, indent=1, ensure_ascii=False) + "\n")
        print("handover json written to %s" % a.handover_json)
    if a.handover:
        write_handover(Path(a.handover), fragment, notes, comment)
        print("handover page updated: %s" % a.handover)
    return 0 if result["postable"] else 1


if __name__ == "__main__":
    sys.exit(main())
