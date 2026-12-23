"""Tests for studio/theme-review/review-gate.py.

Every review here is synthetic: a fictional block theme, "Quill Press", built in a temp
folder, with notes, comment, evidence and mirror written to match. The requirement
tables come from the real checklist.json through checklist.py, then are filled in, so
nothing is fetched.
"""
import importlib.util
import json
import re
import zipfile
from pathlib import Path

import pytest

_DIR = Path(__file__).parent.parent / "theme-review"
_spec = importlib.util.spec_from_file_location("review_gate", _DIR / "review-gate.py")
gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate)
checklist = gate.checklist

SLUG, VERSION = "quill-press", "1.2.0"
STEM = "%s-%s" % (SLUG, VERSION)

STYLE = """/*
Theme Name: Quill Press
Version: 1.2.0
Tags: blog, full-site-editing{extra}
*/
"""
FUNCTIONS = """<?php
function quill_press_setup() {}
add_action( 'after_setup_theme', 'quill_press_setup' );
function quill_press_assets() {}
add_action( 'wp_enqueue_scripts', 'quill_press_assets' );
"""
THEME_FILES = {
    "style.css": None,  # filled per test
    "functions.php": FUNCTIONS,
    "templates/index.html": "<!-- wp:group {\"tagName\":\"main\"} --><main></main><!-- /wp:group -->",
    "parts/header.html": "<!-- wp:site-title /-->",
    "assets/fonts/a.woff2": "x",
    "assets/fonts/b.woff2": "x",
}

NOTES = """# Quill Press 1.2.0 - review notes

Ticket #1. Reviewed 2026-01-02.

**{claim} review** under the project definition.

## Verdict

0 required.

{tables}
## Tags

| Tag | Evidence |
|---|---|
| blog | posts |

## Functions and hooks

| Name | Verdict |
|---|---|
| `quill_press_setup()` on `after_setup_theme` | OK |
| `quill_press_assets()` on `wp_enqueue_scripts` | OK |

## File ledger

| File | Lines | Verdict |
|---|---|---|
| style.css | 1-5 | OK |
| functions.php | 1-6 | OK |
| templates/index.html, parts/header.html | 1 each | OK |
| `assets/fonts/*.woff2` (2) | binary: name tables | OK |

## Other checks

Theme Check clean.

## Not done

{not_done}

## Outcome

Pending.
"""


def fill(tables):
    """The skeleton with every open row answered: Pass and a line of evidence, and
    every sweep hit answered."""
    out = []
    for line in tables.splitlines():
        cells = checklist.split_row(line) if line.startswith("| ") else None
        if cells and len(cells) == 4 and re.fullmatch(r"[A-Z0-9.-]+", cells[0]) and not cells[2]:
            v = "Followed" if cells[0].startswith("REC-") else "Pass"
            line = "| %s | %s | %s | %s |" % (cells[0], cells[1], v, ((cells[3] + " ") if cells[3] else "") + "checked")
        elif cells and len(cells) == 3 and cells[2].startswith("<"):
            line = "| %s | %s | not a failure: test fixture |" % (cells[0], cells[1])
        out.append(line)
    return "\n".join(out) + "\n"


def evidence_files(ev):
    ev.mkdir(parents=True, exist_ok=True)
    for name in list(gate.TIER2) + list(checklist.SWEEPS) + [gate.SITE_EDITOR]:
        (ev / ("%s-%s.json" % (STEM, name))).write_text("{}")
    pages = [{"path": "/", "width": w, "title": t, "status": "ok", "keyboard": {"stops": 3}}
             for w in (390, 1440) for t in ("default", "long")]
    (ev / ("%s-cdp.json" % STEM)).write_text(json.dumps(
        {"tool": "cdp_check", "long_title": True, "aborted": 0, "pages": pages}))
    for w in (390, 1440):
        (ev / ("%s-home-%d.png" % (STEM, w))).write_bytes(b"png")


def build(tmp_path, claim="Full", comment_claim="full", not_done="Nothing.",
          a11y=False, evidence=True, posting=True, notes_edit=None, files_edit=None):
    files = dict(THEME_FILES)
    files["style.css"] = STYLE.format(extra=", accessibility-ready" if a11y else "")
    files.update(files_edit or {})
    zpath = tmp_path / ("%s.%s.zip" % (SLUG, VERSION))
    with zipfile.ZipFile(zpath, "w") as z:
        for rel, text in files.items():
            if text is not None:
                z.writestr("%s/%s" % (SLUG, rel), text)
    reports = tmp_path / "reports"
    reports.mkdir()
    if evidence:
        evidence_files(reports / "evidence")
    facts = checklist.theme_facts(checklist.zip_files(zpath))
    tables = fill(checklist.build_tables(checklist.load(), facts, reports / "evidence", STEM))
    notes = NOTES.format(claim=claim, tables=tables, not_done=not_done)
    if notes_edit:
        notes = notes_edit(notes)
    (reports / ("%s.md" % STEM)).write_text(notes)
    (reports / ("%s-trac-comment.txt" % STEM)).write_text(
        "Hi,\n\nI did a %s review of Quill Press 1.2.0.\n" % comment_claim)
    mirror = tmp_path / "asana-mirror.md"
    mirror.write_text("## TO DO\n\n" + (
        "### WPTR-900 — Quill Press: sign off the 1.2.0 review and post the comment on Trac\n"
        if posting else ""))
    return reports / ("%s.md" % STEM), zpath, reports / ("%s-trac-comment.txt" % STEM), \
        reports / "evidence", mirror


def run(tmp_path, **kw):
    notes, z, comment, ev, mirror = build(tmp_path, **kw)
    return gate.run_gate(notes, z, comment, ev, mirror)


def failed(result):
    return [r.name for r in result["rows"] if not r.ok]


def test_complete_review_is_full_and_postable(tmp_path):
    r = run(tmp_path)
    assert failed(r) == []
    assert r["review"] == "full" and r["postable"]


def test_accessibility_ready_needs_every_a11y_item(tmp_path):
    r = run(tmp_path, a11y=True)
    assert r["review"] == "full"
    (tmp_path / "b").mkdir()
    r = run(tmp_path / "b", a11y=True, notes_edit=lambda n: re.sub(r"\| A11Y-7 \|[^\n]*\n", "", n))
    row = [x for x in r["rows"] if x.name == "every requirement has a verdict and evidence"][0]
    assert not row.ok and "A11Y-7 no row" in row.detail


def test_a11y_items_are_na_without_the_tag(tmp_path):
    notes, *_ = build(tmp_path)
    assert re.search(r"\| A11Y-1 \|[^|]*\| n/a \| does not apply: tag accessibility-ready not declared \|",
                     notes.read_text())


def test_partial_that_says_partial_is_postable(tmp_path):
    r = run(tmp_path, evidence=False, claim="Partial", comment_claim="partial")
    assert r["review"] == "partial"
    assert r["postable"]


def test_partial_that_claims_full_is_not_postable(tmp_path):
    r = run(tmp_path, evidence=False)
    assert r["review"] == "partial"
    assert not r["postable"]
    assert "notes header claims partial" in failed(r)
    assert "comment claims partial" in failed(r)


def test_full_comment_claim_on_full_review_with_partial_header(tmp_path):
    r = run(tmp_path, claim="Partial")
    assert r["review"] == "full"
    assert not r["postable"]


def test_file_missing_from_ledger(tmp_path):
    r = run(tmp_path, files_edit={"assets/js/extra.js": "x"})
    assert "every zip file has a ledger row" in failed(r)
    row = [x for x in r["rows"] if x.name == "every zip file has a ledger row"][0]
    assert "assets/js/extra.js" in row.detail


def test_glob_count_must_match(tmp_path):
    r = run(tmp_path, files_edit={"assets/fonts/c.woff2": "x"})
    row = [x for x in r["rows"] if x.name == "every ledger row has lines and a verdict"][0]
    assert not row.ok and "says 2, zip has 3" in row.detail


def test_ledger_row_needs_lines(tmp_path):
    r = run(tmp_path, notes_edit=lambda n: n.replace("| functions.php | 1-6 | OK |",
                                                     "| functions.php |  | OK |"))
    assert "every ledger row has lines and a verdict" in failed(r)
    assert "every zip file has a ledger row" in failed(r)


def test_ledger_names_a_file_not_in_the_zip(tmp_path):
    r = run(tmp_path, notes_edit=lambda n: n.replace("| style.css | 1-5 | OK |",
                                                     "| style.css | 1-5 | OK |\n| gone.php | 1-2 | OK |"))
    row = [x for x in r["rows"] if x.name == "every ledger row has lines and a verdict"][0]
    assert "`gone.php` is not in the zip" in row.detail


def test_two_column_ledger_is_rejected(tmp_path):
    r = run(tmp_path, notes_edit=lambda n: n.replace("| File | Lines | Verdict |", "| File | Verdict |"))
    assert "ledger table" in failed(r)


def test_hook_without_verdict(tmp_path):
    r = run(tmp_path, files_edit={"functions.php": FUNCTIONS + "add_filter( 'body_class', 'x' );\n"})
    row = [x for x in r["rows"] if x.name == "every hook has a verdict"][0]
    assert not row.ok and "body_class" in row.detail


def test_function_prefix_does_not_count_as_another(tmp_path):
    r = run(tmp_path, files_edit={"functions.php": FUNCTIONS + "function quill_press() {}\n"})
    row = [x for x in r["rows"] if x.name == "every function has a verdict"][0]
    assert not row.ok and "quill_press" in row.detail


def test_requirement_without_verdict_fails(tmp_path):
    r = run(tmp_path, notes_edit=lambda n: re.sub(r"(\| R2\.1 \|[^|]*\|) Pass \|", r"\1  |", n))
    row = [x for x in r["rows"] if x.name == "every requirement has a verdict and evidence"][0]
    assert not row.ok and "R2.1 no verdict" in row.detail
    assert r["review"] == "partial"


def test_requirement_without_evidence_fails(tmp_path):
    r = run(tmp_path, notes_edit=lambda n: re.sub(r"(\| R2\.1 \|[^|]*\| Pass \|)[^\n]*", r"\1  |", n))
    row = [x for x in r["rows"] if x.name == "every requirement has a verdict and evidence"][0]
    assert not row.ok and "R2.1 no evidence" in row.detail


def test_unknown_id_fails(tmp_path):
    r = run(tmp_path, notes_edit=lambda n: n.replace("| R2.1 |", "| R2.1 |", 1).replace(
        "\n## Recommendations", "| R99.1 | invented | Pass | x |\n\n## Recommendations", 1))
    assert "every row is a checklist item" in failed(r)


def test_checklist_version_must_match(tmp_path):
    r = run(tmp_path, notes_edit=lambda n: re.sub(r"Checklist \d+\.\d+\.\d+", "Checklist 0.0.1", n))
    assert "notes cite checklist %s" % checklist.load()["version"] in failed(r)


def test_old_section_table_is_not_enough(tmp_path):
    def old(n):
        start = n.index("## Requirements")
        return n[:start] + "## Handbook required\n\n| § | Verdict |\n|---|---|\n| 1 Licensing | Pass |\n\n" + \
            n[n.index("## Tags"):]
    r = run(tmp_path, notes_edit=old)
    assert "requirements table" in failed(r)
    assert r["review"] == "partial"


def _sweep(ev, name, findings, by_key=None):
    d = {"check": name, "findings": findings}
    if by_key is not None:
        d["by_key"] = by_key
    (ev / ("%s-%s.json" % (STEM, name))).write_text(json.dumps(d))


PRICES = ["patterns/menu.php:%d $%d" % (10 + i, 12 + i) for i in range(18)]


def test_untranslated_prices_replay_pass_with_unanswered_hits_fails(tmp_path):
    """The failure behind BSTD-932: 18 plain-text prices in a PHP pattern, and the
    gettext row marked Pass."""
    notes, z, comment, ev, mirror = build(tmp_path)
    _sweep(ev, "untranslated-text", PRICES)
    text = notes.read_text().replace("`untranslated-text=0` checked", "`untranslated-text=18` all fine")
    notes.write_text(text)
    r = gate.run_gate(notes, z, comment, ev, mirror)
    row = [x for x in r["rows"] if x.name == "a Pass with sweep hits answers every hit"][0]
    assert not row.ok and "R8.1 passes with 18 of 18 hit(s) unanswered" in row.detail
    assert r["review"] == "partial"


def test_count_must_match_the_sweep(tmp_path):
    notes, z, comment, ev, mirror = build(tmp_path)
    _sweep(ev, "untranslated-text", PRICES)
    r = gate.run_gate(notes, z, comment, ev, mirror)
    row = [x for x in r["rows"] if x.name == "every sweep item cites the sweep's count"][0]
    assert not row.ok and "R8.1 says untranslated-text=0, sweep found 18" in row.detail


def test_pass_with_every_hit_answered_is_full(tmp_path):
    notes, z, comment, ev, mirror = build(tmp_path)
    _sweep(ev, "untranslated-text", PRICES)
    text = notes.read_text().replace("`untranslated-text=0` checked", "`untranslated-text=18` see Sweep hits")
    answers = "".join("| untranslated-text | %s | not visible: fixture |\n" % checklist.hit_key(f) for f in PRICES)
    text = text.replace("| Sweep | Hit | Answer |\n|---|---|---|\n", "| Sweep | Hit | Answer |\n|---|---|---|\n" + answers)
    notes.write_text(text)
    r = gate.run_gate(notes, z, comment, ev, mirror)
    assert failed(r) == [] and r["review"] == "full"


def test_fail_with_hits_needs_no_answers(tmp_path):
    notes, z, comment, ev, mirror = build(tmp_path)
    _sweep(ev, "untranslated-text", PRICES)
    text = re.sub(r"(\| R8\.1 \|[^|]*\|) Pass \| `untranslated-text=0` checked",
                  r"\1 Fail | `untranslated-text=18` raised as required", notes.read_text())
    notes.write_text(text)
    r = gate.run_gate(notes, z, comment, ev, mirror)
    assert failed(r) == []


def test_keyed_sweep_counts_only_its_key(tmp_path):
    notes, z, comment, ev, mirror = build(tmp_path)
    _sweep(ev, "disallowed-files", ["thumbs.db"], {"thumbs.db": ["thumbs.db"]})
    r = gate.run_gate(notes, z, comment, ev, mirror)
    row = [x for x in r["rows"] if x.name == "every sweep item cites the sweep's count"][0]
    assert not row.ok and "R9.F1 says disallowed-files:thumbs.db=0, sweep found 1" in row.detail
    assert "R9.3" not in row.detail


def test_missing_sweep_evidence_fails(tmp_path):
    notes, z, comment, ev, mirror = build(tmp_path)
    (ev / ("%s-email-domains.json" % STEM)).unlink()
    r = gate.run_gate(notes, z, comment, ev, mirror)
    row = [x for x in r["rows"] if x.name == "every sweep item cites the sweep's count"][0]
    assert not row.ok and "T-1 no %s-email-domains.json" % STEM in row.detail


def test_recommendation_needs_a_verdict(tmp_path):
    r = run(tmp_path, notes_edit=lambda n: re.sub(r"(\| REC-1 \|[^|]*\|) Followed \|", r"\1  |", n))
    row = [x for x in r["rows"] if x.name == "every recommendation has a verdict and evidence"][0]
    assert not row.ok and "REC-1 no verdict" in row.detail


def test_recommendation_not_followed_still_full(tmp_path):
    r = run(tmp_path, notes_edit=lambda n: re.sub(r"(\| REC-1 \|[^|]*\|) Followed \|", r"\1 Not followed |", n))
    assert failed(r) == [] and r["review"] == "full"


def test_not_done_listing_makes_partial(tmp_path):
    r = run(tmp_path, not_done="Keyboard pass at 390.")
    assert "Not done is empty" in failed(r)


def test_not_done_nothing_with_optional_step_note_passes(tmp_path):
    r = run(tmp_path, not_done="Nothing. No screen reader run; the guideline calls it optional.")
    assert "Not done is empty" not in failed(r)


def test_missing_section(tmp_path):
    r = run(tmp_path, notes_edit=lambda n: n.replace("## Other checks", "## Extra checks"))
    row = [x for x in r["rows"] if x.name == "every template section present"][0]
    assert not row.ok and "Other checks" in row.detail


def test_evidence_needs_both_widths_and_long_title(tmp_path):
    notes, z, comment, ev, mirror = build(tmp_path)
    cdp = ev / ("%s-cdp.json" % STEM)
    rec = json.loads(cdp.read_text())
    rec["pages"] = [p for p in rec["pages"] if p["width"] == 1440 and p["title"] == "default"]
    rec["long_title"] = False
    cdp.write_text(json.dumps(rec))
    (ev / ("%s-home-390.png" % STEM)).unlink()
    r = gate.run_gate(notes, z, comment, ev, mirror)
    f = failed(r)
    assert "tier 3: running site at 390 and desktop" in f
    assert "tier 3: keyboard pass at both widths" in f
    assert "tier 3: long site title" in f
    assert "tier 3: screenshots at 390 and desktop" in f


def test_other_versions_evidence_does_not_count(tmp_path):
    notes, z, comment, ev, mirror = build(tmp_path)
    for p in ev.iterdir():
        p.rename(ev / p.name.replace(VERSION, "1.1.0"))
    r = gate.run_gate(notes, z, comment, ev, mirror)
    assert r["review"] == "partial"
    assert "tier 2: <main> in every template" in failed(r)


def test_classic_theme_needs_no_site_editor_result(tmp_path):
    notes, z, comment, ev, mirror = build(tmp_path, notes_edit=lambda n: n.replace(
        "| templates/index.html, parts/header.html | 1 each | OK |\n", ""),
        files_edit={"templates/index.html": None, "parts/header.html": None})
    (ev / ("%s-%s.json" % (STEM, gate.SITE_EDITOR))).unlink()
    r = gate.run_gate(notes, z, comment, ev, mirror)
    assert r["shape"] == "classic" and r["review"] == "full"


def test_posting_task_required(tmp_path):
    r = run(tmp_path, posting=False)
    assert r["review"] == "full"
    assert not r["postable"]
    assert "sign-off and posting task" in failed(r)


def _posting_row(tmp_path, title, **kw):
    notes, z, comment, ev, mirror = build(tmp_path, posting=False)
    mirror.write_text("## TO DO\n\n### WPTR-901 \u2014 %s\n" % title)
    r = gate.run_gate(notes, z, comment, ev, mirror, **kw)
    return [x for x in r["rows"] if x.group == "posting"][0], r


def test_posting_task_found_under_the_no_prefix_titles(tmp_path):
    # BSTD-922: the titles posting tasks have had since the no-prefix rule.
    for i, title in enumerate((
            "Sign off the Quill Press 1.2.0 review and post the comment on Trac",
            "Sign off the Quill Press 1.2.0 review, post the approval on Trac and set approved",
            "Quill Press: sign off the 1.2.0 review and post the comment on Trac")):
        (tmp_path / str(i)).mkdir()
        row, r = _posting_row(tmp_path / str(i), title)
        assert row.ok and row.detail == "WPTR-901", title
        assert r["postable"]


def test_posting_task_must_name_this_theme_and_version(tmp_path):
    for i, title in enumerate((
            "Sign off the Quill Press 1.2.1 review and post the comment on Trac",
            "Sign off the Quill Press 1.2.0.1 review and post the comment on Trac",
            "Sign off the Other Theme 1.2.0 review and post the comment on Trac")):
        (tmp_path / str(i)).mkdir()
        row, _ = _posting_row(tmp_path / str(i), title)
        assert not row.ok, title


def test_already_posted_needs_no_posting_task(tmp_path):
    notes, z, comment, ev, mirror = build(tmp_path, posting=False)
    r = gate.run_gate(notes, z, comment, ev, mirror, already_posted=True)
    row = [x for x in r["rows"] if x.group == "posting"][0]
    assert row.ok and row.na and r["postable"]


def test_template_skeleton_has_every_section():
    text = (_DIR / "review-template.md").read_text()
    m = re.search(r"## Internal notes.*?```\n(.*?)```", text, re.S)
    secs = gate.sections(m.group(1))
    for s in gate.SECTIONS:
        assert gate.find_section(secs, s)[0] is not None, s
    _, body = gate.find_section(secs, "File ledger")
    assert gate.table_with(body, ["File", "Lines", "Verdict"]) is not None
    _, body = gate.find_section(secs, "Requirements")
    assert gate.table_with(body, checklist.REQ_HEAD) is not None
    _, body = gate.find_section(secs, "Recommendations")
    assert gate.table_with(body, checklist.REC_HEAD) is not None
    _, body = gate.find_section(secs, "Functions and hooks")
    assert gate.table_with(body, ["Name", "Verdict"]) is not None


def test_handover_fragment_and_page(tmp_path):
    r = run(tmp_path, evidence=False, claim="Partial", comment_claim="partial")
    frag = gate.handover_fragment(r)
    assert frag["review"] == "partial"
    statuses = {i["status"] for g in frag["groups"] for i in g["items"]}
    assert statuses <= {"pass", "fail", "todo", "na"}
    tiers = [i for i in frag["groups"][0]["items"] if i["label"].startswith("Tiers 2 and 3")][0]
    assert tiers["status"] == "fail"
    page = tmp_path / "page.html"
    data = {"theme": "Quill Press", "review": "full", "review_note": "old",
            "groups": [{"name": "Full-review definition", "items": []},
                       {"name": "Workflow", "items": [{"label": "Review gate run", "status": "na", "note": ""}]}]}
    page.write_text('<p>keep</p><script type="application/json" id="handover-data">%s</script><p>tail</p>'
                    % json.dumps(data))
    gate.write_handover(page, frag, tmp_path / "notes.md", tmp_path / "comment.txt")
    text = page.read_text()
    assert text.startswith("<p>keep</p>") and text.endswith("<p>tail</p>")
    new = json.loads(gate.HANDOVER_RE.search(text).group(2))
    assert new["review"] == "partial" and new["theme"] == "Quill Press"
    names = [g["name"] for g in new["groups"]]
    assert names[0] == "Full-review definition" and names[1] == "Workflow"
    assert names[2].startswith("Review gate")
    assert new["groups"][1]["items"][0]["status"] == "pass"  # partial, but postable
    assert "ready to post: yes" in new["groups"][1]["items"][0]["note"]
    gate.write_handover(page, frag, tmp_path / "notes.md", tmp_path / "comment.txt")  # idempotent: no second gate group
    again = json.loads(gate.HANDOVER_RE.search(page.read_text()).group(2))
    assert len(again["groups"]) == 3


@pytest.mark.parametrize("old", [{}, {"files": None}, {"files": {"comment": "old.txt", "notes": "old.md"}}])
def test_cli_handover_sets_the_file_paths(tmp_path, old):
    notes, z, comment, ev, mirror = build(tmp_path)
    page = tmp_path / "page.html"
    page.write_text('<script type="application/json" id="handover-data">%s</script>' % json.dumps(old))
    args = [str(notes), "--zip", str(z), "--mirror", str(mirror), "--handover", str(page)]

    def files():
        return json.loads(gate.HANDOVER_RE.search(page.read_text()).group(2))["files"]

    gate.main(args)
    assert files() == {"comment": str(comment.resolve()), "notes": str(notes.resolve())}
    comment.unlink()
    gate.main(args)
    assert files() == {"comment": "", "notes": str(notes.resolve())}


def test_cli_exit_status(tmp_path, monkeypatch):
    notes, z, comment, ev, mirror = build(tmp_path)
    assert gate.main([str(notes), "--zip", str(z), "--mirror", str(mirror)]) == 0
    (ev / ("%s-msgfmt.json" % STEM)).unlink()
    assert gate.main([str(notes), "--zip", str(z), "--mirror", str(mirror)]) == 1
    assert gate.main([str(tmp_path / "nope.md")]) == 2


@pytest.mark.parametrize("text", ["None of the tier 3 checks were run.",
                                  "Nothing beyond tier 1 was checked."])
def test_not_done_sentence_starting_none_is_not_empty(tmp_path, text):
    r = run(tmp_path, not_done=text)
    assert "Not done is empty" in failed(r)


def test_handover_gate_item_fails_when_not_postable(tmp_path):
    r = run(tmp_path, evidence=False)  # partial, claims full
    frag = gate.handover_fragment(r)
    page = tmp_path / "page.html"
    data = {"groups": [{"name": "Workflow", "items": [{"label": "Review gate run", "status": "na"}]}]}
    page.write_text('<script type="application/json" id="handover-data">%s</script>' % json.dumps(data))
    gate.write_handover(page, frag, tmp_path / "notes.md", tmp_path / "comment.txt")
    new = json.loads(gate.HANDOVER_RE.search(page.read_text()).group(2))
    item = new["groups"][1]["items"][0]
    assert item["status"] == "fail" and "ready to post: no" in item["note"]


# --- Pre-submission reviews (BSTD-916): the studio's own theme, no Trac ticket ---

def test_pre_submission_posting_row_is_na_and_ready_to_submit(tmp_path):
    notes, z, comment, ev, mirror = build(tmp_path, posting=False)
    r = gate.run_gate(notes, z, comment, ev, mirror, pre_submission=True)
    row = [x for x in r["rows"] if x.group == "posting"][0]
    assert row.na and row.ok and row.line().startswith("N/A ")
    assert r["review"] == "full" and r["postable"]
    assert gate.readiness(r) == "ready to submit"


def test_pre_submission_leaves_every_other_row_alone(tmp_path):
    notes, z, comment, ev, mirror = build(tmp_path, evidence=False)
    normal = gate.run_gate(notes, z, comment, ev, mirror)
    pre = gate.run_gate(notes, z, comment, ev, mirror, pre_submission=True)

    def strip(res):
        return [(x.group, x.name, x.ok) for x in res["rows"] if x.group != "posting"]

    assert strip(normal) == strip(pre)
    assert pre["review"] == "partial" and not pre["postable"]  # still claims full


def test_pre_submission_handover_has_no_ticket(tmp_path):
    notes, z, comment, ev, mirror = build(tmp_path, posting=False)
    r = gate.run_gate(notes, z, comment, ev, mirror, pre_submission=True)
    frag = gate.handover_fragment(r)
    assert frag["ticket"] == 0
    posting = [i for i in frag["groups"][1]["items"] if i["label"] == "sign-off and posting task"][0]
    assert posting["status"] == "na"
    page = tmp_path / "page.html"
    data = {"ticket": 4242, "groups": [{"name": "Workflow",
                                        "items": [{"label": "Review gate run", "status": "na"}]}]}
    page.write_text('<script type="application/json" id="handover-data">%s</script>' % json.dumps(data))
    gate.write_handover(page, frag, tmp_path / "notes.md", tmp_path / "comment.txt")
    new = json.loads(gate.HANDOVER_RE.search(page.read_text()).group(2))
    assert new["ticket"] == 0
    assert "ready to submit: yes" in new["groups"][1]["items"][0]["note"]


def test_normal_review_handover_keeps_its_ticket(tmp_path):
    frag = gate.handover_fragment(run(tmp_path))
    assert "ticket" not in frag and frag["readiness"] == "ready to post"


def test_cli_pre_submission(tmp_path, monkeypatch, capsys):
    notes, z, comment, ev, mirror = build(tmp_path, posting=False)
    assert gate.main([str(notes), "--zip", str(z), "--mirror", str(mirror)]) == 1
    assert "ready to post: no" in capsys.readouterr().out
    assert gate.main([str(notes), "--zip", str(z), "--mirror", str(mirror), "--pre-submission"]) == 0
    out = capsys.readouterr().out
    assert "ready to submit: yes" in out and "N/A   posting" in out


def test_pre_submission_needs_no_trac_comment(tmp_path):
    rows = gate.check_claims("", tmp_path / "missing-trac-comment.txt", "partial", pre_submission=True)
    comment = [r for r in rows if r.name.startswith("comment claims")][0]
    assert comment.na and comment.ok


def test_a_missing_comment_still_fails_a_normal_review(tmp_path):
    rows = gate.check_claims("", tmp_path / "missing-trac-comment.txt", "partial")
    comment = [r for r in rows if r.name.startswith("comment claims")][0]
    assert not comment.ok and not comment.na


def test_na_on_an_applicable_sweep_item_still_needs_the_sweep(tmp_path):
    notes, z, comment, ev, mirror = build(tmp_path)
    _sweep(ev, "untranslated-text", PRICES)
    (ev / ("%s-theme-check.json" % STEM)).unlink()
    text = notes.read_text().replace("Pass | `untranslated-text=0` checked", "n/a | `untranslated-text=18` no strings")
    text = re.sub(r"(\| TC-1 \|[^|]*\|) Pass \| `theme-check=0` checked", r"\1 n/a | not run", text)
    notes.write_text(text)
    r = gate.run_gate(notes, z, comment, ev, mirror)
    counts = [x for x in r["rows"] if x.name == "every sweep item cites the sweep's count"][0]
    hits = [x for x in r["rows"] if x.name == "a Pass with sweep hits answers every hit"][0]
    assert not counts.ok and "TC-1 no %s-theme-check.json" % STEM in counts.detail
    assert not hits.ok and "R8.1 is n/a with 18 of 18 hit(s) unanswered" in hits.detail


def test_backticked_hit_rows_count_as_answered(tmp_path):
    notes, z, comment, ev, mirror = build(tmp_path)
    _sweep(ev, "untranslated-text", PRICES)
    text = notes.read_text().replace("`untranslated-text=0` checked", "`untranslated-text=18` see hits")
    answers = "".join("| `untranslated-text` | `%s` | fixture |\n" % checklist.hit_key(f) for f in PRICES)
    text = text.replace("| Sweep | Hit | Answer |\n|---|---|---|\n", "| Sweep | Hit | Answer |\n|---|---|---|\n" + answers)
    notes.write_text(text)
    assert failed(gate.run_gate(notes, z, comment, ev, mirror)) == []
