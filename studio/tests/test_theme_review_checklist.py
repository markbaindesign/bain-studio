"""Tests for studio/theme-review/checklist.py and checklist.json (BSTD-932).

The checklist is the studio's fixed reading of the Theme Handbook. These tests pin its
shape, so a change to it is a deliberate edit with a version bump, never a drift.
"""
import importlib.util
import json
import re
import zipfile
from pathlib import Path

_DIR = Path(__file__).parent.parent / "theme-review"
_spec = importlib.util.spec_from_file_location("checklist", _DIR / "checklist.py")
cl = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cl)

DATA = cl.load()


def test_checklist_is_sound():
    assert cl.problems(DATA) == []


def test_item_counts_are_pinned():
    # A deliberate change to the checklist updates these and bumps its version.
    req = cl.live(DATA, "requirement")
    rec = cl.live(DATA, "recommendation")
    assert (len(req), len(rec)) == (212, 44)
    assert DATA["version"] == "1.3.0"


def test_every_required_page_section_has_items():
    sections = {i["section"].split(" ", 1)[0] for i in DATA["items"] if i["source"] == "required"}
    assert {str(n) for n in range(1, 15)} <= sections


def test_one_item_per_disallowed_file_and_header():
    ids = {i["id"] for i in DATA["items"]}
    assert {"R9.F%d" % n for n in range(1, 20)} <= ids
    assert {"R9.H%d" % n for n in range(1, 11)} <= ids


def test_eighteen_a11y_items_only_for_the_tag():
    a11y = [i for i in DATA["items"] if i["id"].startswith("A11Y-")]
    assert len(a11y) == 18
    assert {i["applies"] for i in a11y} == {"tag:accessibility-ready"}


def test_draft_page_items_are_marked_and_never_required():
    for i in DATA["items"]:
        if i["source"] == "draft":
            assert i["origin"] == "draft" and i["kind"] == "recommendation", i["id"]


def test_gettext_item_is_swept():
    r81 = [i for i in DATA["items"] if i["id"] == "R8.1"][0]
    assert r81["sweep"] == "untranslated-text"


def test_free_version_item_is_swept_and_says_a_guard_does_not_settle_it():
    r92 = [i for i in DATA["items"] if i["id"] == "R9.2"][0]
    assert r92["sweep"] == "plugin-templates" and "function_exists()" in r92["how"]


def test_complete_theme_item_is_swept():
    r91 = [i for i in DATA["items"] if i["id"] == "R9.1"][0]
    assert r91["sweep"] == "empty-folders"


def test_recommendations_name_the_tier2_result_they_read():
    how = {i["id"]: i["how"] for i in DATA["items"] if i["id"] in ("REC-43", "REC-44")}
    assert "custom-templates" in how["REC-43"] and "unused-assets" in how["REC-44"]


def test_prefix_is_four_letters():
    r47 = [i for i in DATA["items"] if i["id"] == "R4.7"][0]
    assert "four letters" in r47["text"]


def test_problems_catch_a_bad_item():
    bad = json.loads(json.dumps(DATA))
    bad["items"].append(dict(bad["items"][0]))
    bad["items"].append({"id": "X-1", "kind": "requirement", "origin": "handbook", "source": "nowhere",
                         "section": "s", "text": "a | b", "applies": "sometimes", "sweep": "made-up"})
    p = cl.problems(bad)
    assert any("duplicate id R1.1" in x for x in p)
    assert any("source 'nowhere'" in x for x in p)
    assert any("sweep 'made-up'" in x for x in p)
    assert any("applies 'sometimes'" in x for x in p)
    assert any("breaks the table" in x for x in p)


def test_verdicts_and_counts():
    assert cl.verdict("Pass. every pattern") == "pass"
    assert cl.verdict("**Fail**") == "fail"
    assert cl.verdict("Not followed") == "not followed"
    assert cl.verdict("n/a") == "n/a"
    assert cl.verdict("Probably fine") == ""
    assert cl.counts("`untranslated-text=18`, `disallowed-files:thumbs.db=0`") == {
        "untranslated-text": 18, "disallowed-files:thumbs.db": 0}
    assert cl.hit_key("patterns/menu.php:12 $12") == "patterns/menu.php:12"
    assert cl.hit_key("style.css: no header") == "style.css"


def _zip(tmp_path, files):
    z = tmp_path / "t.zip"
    with zipfile.ZipFile(z, "w") as f:
        for k, v in files.items():
            f.writestr("t/" + k, v)
    return cl.theme_facts(cl.zip_files(z))


def test_applies_by_shape_and_tag(tmp_path):
    block = _zip(tmp_path, {"style.css": "/*\nTags: blog, wide-blocks\n*/", "templates/index.html": "x"})
    assert block == {"block": True, "tags": {"blog", "wide-blocks"}}
    item = {"applies": "classic"}
    assert cl.applies(item, block) == (False, "block theme")
    assert cl.applies({"applies": "tag:wide-blocks"}, block) == (True, "")
    assert cl.applies({"applies": "tag:rtl-language-support"}, block)[0] is False


def test_skeleton_prefills_na_and_counts_and_keeps_filled_rows(tmp_path):
    facts = {"block": True, "tags": set()}
    ev = tmp_path / "evidence"
    ev.mkdir()
    (ev / "t-1.0-untranslated-text.json").write_text(json.dumps({"findings": ["a.php:3 Hello", "a.php:9 Bye"]}))
    md = cl.build_tables(DATA, facts, ev, "t-1.0")
    assert "Checklist %s" % DATA["version"] in md
    assert re.search(r"\| R10\.1 \|[^|]*\| n/a \| does not apply: block theme \|", md)
    assert re.search(r"\| R8\.1 \|[^|]*\|  \| `untranslated-text=2` \|", md)
    assert re.search(r"\| T-1 \|[^|]*\|  \| `email-domains=\?` \|", md)
    assert "| untranslated-text | a.php:3 | <Hello> |" in md
    filled = md.replace("| untranslated-text | a.php:3 | <Hello> |", "| untranslated-text | a.php:3 | a CSS class |")
    filled = re.sub(r"(\| R2\.1 \|[^|]*\|)  \|  \|", r"\1 Pass | readme says no data |", filled)
    again = cl.build_tables(DATA, facts, ev, "t-1.0", filled)
    assert "| untranslated-text | a.php:3 | a CSS class |" in again
    assert re.search(r"\| R2\.1 \|[^|]*\| Pass \| readme says no data \|", again)


def test_write_skeleton_replaces_the_old_section_table(tmp_path):
    notes = tmp_path / "t-1.0.md"
    notes.write_text("# T\n\n## Verdict\n\nx\n\n## Handbook required\n\n| § | Verdict |\n|---|---|\n"
                     "| 1 | Pass |\n\n## Accessibility guidelines\n\nold\n\n## Tags\n\ny\n")
    cl.write_skeleton(notes, "## Requirements\n\nR\n\n## Recommendations\n\nC\n\n## Sweep hits\n\nH\n")
    text = notes.read_text()
    assert "\n## Handbook required" not in text and "\n## Accessibility guidelines" not in text
    assert "## Superseded: Handbook required" in text and "| 1 | Pass |" in text
    assert text.index("## Verdict") < text.index("## Requirements") < text.index("## Superseded") < text.index("## Tags")
    cl.write_skeleton(notes, "## Requirements\n\nR2\n\n## Recommendations\n\nC\n\n## Sweep hits\n\nH\n")
    assert notes.read_text().count("## Requirements") == 1 and "R2" in notes.read_text()


def test_diff_handbook_reports_a_quote_that_moved():
    page = "<p>Themes must be compatible with the GNU General Public License</p>"
    small = {"version": "1.0.0", "sources": DATA["sources"], "items": [
        i for i in DATA["items"] if i["id"] in ("R1.1", "R1.4")]}
    out = cl.diff_handbook(small, lambda url: page)
    assert out == ["R1.4: quote not found on Theme Handbook: Required: Include copyright information for the theme itself."]


def test_write_skeleton_leaves_longer_headings_alone(tmp_path):
    notes = tmp_path / "t-1.0.md"
    notes.write_text("# T\n\n## Requirements gathering\n\nmine\n\n## Recommendations for the author\n\nalso mine\n\n## Tags\n\ny\n")
    cl.write_skeleton(notes, "## Requirements\n\nR\n\n## Recommendations\n\nC\n\n## Sweep hits\n\nH\n")
    text = notes.read_text()
    assert "mine" in text and "also mine" in text and text.count("## Requirements\n") == 1


def test_merge_survives_blank_lines_backticks_and_escaped_pipes():
    facts = {"block": True, "tags": set()}
    md = cl.build_tables(DATA, facts, Path("/nonexistent"), "t-1.0")
    md = re.sub(r"\| R1\.1 \|([^|]*)\|  \|  \|", r"| `R1.1` |\1| Pass | GPL \\| MIT, both fine |", md)
    md = re.sub(r"(\| R1\.2 \|[^\n]*\n)", r"\1\n", md)
    md = re.sub(r"\| R1\.3 \|([^|]*)\|  \|  \|", r"| R1.3 |\1| Pass | all compatible |", md)
    again = cl.build_tables(DATA, facts, Path("/nonexistent"), "t-1.0", md)
    assert re.search(r"\| R1\.1 \|[^\n]*\| Pass \| GPL \\\| MIT, both fine \|", again)
    assert re.search(r"\| R1\.3 \|[^\n]*\| Pass \| all compatible \|", again)


def test_prefilled_unknown_count_refreshes(tmp_path):
    facts = {"block": True, "tags": set()}
    md = cl.build_tables(DATA, facts, tmp_path, "t-1.0")
    assert "`theme-check=?`" in md
    (tmp_path / "t-1.0-theme-check.json").write_text(json.dumps({"findings": ["a.php REQUIRED: x", "b.php REQUIRED: y"]}))
    again = cl.build_tables(DATA, facts, tmp_path, "t-1.0", md)
    assert "`theme-check=2`" in again and "| theme-check | a.php | <REQUIRED: x> |" in again


def test_docblock_header_and_leading_comment():
    css = "/* reset */\n/*\n * Theme Name: T\n * Tags: accessibility-ready, Blog\n */"
    assert cl.header_fields(css)["tags"] == "accessibility-ready, Blog"
    facts = cl.theme_facts({"style.css": css.encode()})
    assert facts["tags"] == {"accessibility-ready", "blog"}


def test_draft_and_team_items_are_marked_in_the_notes():
    md = cl.build_tables(DATA, {"block": True, "tags": set()}, Path("/nonexistent"), "t-1.0")
    assert re.search(r"\| REC-3 \|[^\n]*\*\(from the draft page\)\*", md)
    assert re.search(r"\| T-1 \|[^\n]*\*\(team rule\)\* How: ", md)
    assert re.search(r"\| R8\.1 \|[^\n]*How: Every visible string", md)


def test_verdict_variants():
    assert cl.verdict("Passed") == "pass" and cl.verdict("Pass: ok") == "pass" and cl.verdict("Failed") == "fail"
    assert cl.placeholder("-") and cl.placeholder("`—`")
