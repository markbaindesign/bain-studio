"""Tests for studio/theme-review/tier2.py and the gate's reading of its results.

Every theme here is fictional ("Lantern Row", block and classic), built in memory.
"""
import importlib.util
import json
import struct
import zipfile
from pathlib import Path

import pytest

_DIR = Path(__file__).parent.parent / "theme-review"


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, _DIR / file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tier2 = _load("tier2", "tier2.py")
gate = _load("review_gate_t2", "review-gate.py")


def png(w, h, extra=b""):
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", w, h) + b"\x08\x02\x00\x00\x00" + extra


def b(s):
    return s.encode() if isinstance(s, str) else s


BLOCK = {
    "style.css": "/*\nTheme Name: Lantern Row\nVersion: 1.0.0\n*/",
    "readme.txt": "=== Lantern Row ===\nA quiet blog theme.\n",
    "theme.json": json.dumps({"settings": {"typography": {"fontFamilies": [
        {"fontFamily": "Serif", "fontFace": [{"src": ["file:./assets/fonts/serif.woff2"]}]}]}}}),
    "assets/fonts/serif.woff2": "x",
    "templates/index.html": '<!-- wp:template-part {"slug":"header"} /-->\n'
                            '<!-- wp:group {"tagName":"main"} --><main class="wp-block-group">'
                            '<!-- wp:paragraph --><p>x</p><!-- /wp:paragraph --></main><!-- /wp:group -->',
    "templates/home.html": '<!-- wp:template-part {"slug":"header"} /-->\n<!-- wp:pattern {"slug":"lantern-row/body"} /-->',
    "parts/header.html": "<!-- wp:site-title /-->",
    "patterns/body.php": "<?php\n/**\n * Title: Body\n * Slug: lantern-row/body\n */\n?>\n"
                         '<!-- wp:group {"tagName":"main"} --><main></main><!-- /wp:group -->',
    "screenshot.png": png(1200, 900),
}
CLASSIC = {
    "style.css": "/*\nTheme Name: Lantern Row Classic\nVersion: 1.0.0\n*/",
    "readme.txt": "Classic.\n",
    "index.php": "<?php get_header(); ?><main id='main'></main>",
    "header.php": "<html>",
    "screenshot.png": png(1200, 900),
}


def files(base, **edits):
    """`base` as bytes, with `edits` applied (path: content, or None to remove)."""
    out = {k: b(v) for k, v in base.items()}
    for k, v in edits.items():
        if v is None:
            out.pop(k, None)
        else:
            out[k] = b(v)
    return out


def test_block_theme_passes_every_check():
    res = tier2.run_checks(files(BLOCK), msgfmt="")
    assert set(res) == set(tier2.CHECKS)
    assert {k: res[k]["pass"] for k in tier2.CHECKS[:6]} == {
        "main-landmark": True, "local-fonts": True, "msgfmt": True, "images": True,
        "block-delimiters": True, "print-stylesheet": None}
    assert res["print-stylesheet"]["claimed"] is False
    assert res["print-stylesheet"]["applicable"] is False


def test_main_found_through_a_pattern_and_missing_reported():
    res = tier2.check_main_landmark(files(BLOCK, **{"templates/single.html": "<!-- wp:post-content /-->"}))
    assert res["pass"] is False
    assert res["findings"] == ["templates/single.html has no <main> (nor any part or pattern it "
                               "uses): core adds no skip link"]


@pytest.mark.parametrize("markup,problem", [
    ("<!-- wp:group --><div>", "never closed"),
    ("<!-- /wp:group -->", "nothing open"),
    ("<!-- wp:group --><!-- wp:columns --><!-- /wp:group -->", "while wp:columns"),
])
def test_unbalanced_delimiters(markup, problem):
    assert any(problem in p for p in tier2.delimiter_problems(markup))


def test_balanced_with_nested_json_and_namespaced_blocks():
    markup = ('<!-- wp:group {"style":{"spacing":{"padding":"1rem"}}} --><!-- wp:acme/card {"a":{"b":1}} -->'
              '<!-- /wp:acme/card --><!-- wp:spacer /--><!-- /wp:group -->')
    assert tier2.delimiter_problems(markup) == []


def test_remote_fonts_found_in_theme_json_and_css():
    res = tier2.check_local_fonts(files(BLOCK, **{
        "theme.json": json.dumps({"x": {"fontFace": [{"src": "https://fonts.example.test/a.woff2"}]}}),
        "assets/css/x.css": "@import url('https://fonts.googleapis.com/css2?family=A');"}))
    assert res["pass"] is False
    assert any("remote" in f for f in res["findings"])
    assert any("@import" in f for f in res["findings"])


def test_missing_local_font_file():
    res = tier2.check_local_fonts(files(BLOCK, **{"assets/fonts/serif.woff2": None}))
    assert any("not in the zip" in f for f in res["findings"])


def test_images_screenshot_and_gps():
    jpeg = b"\xff\xd8\xff\xe1\x00\x10Exif\x00\x00GPS\x00\x00\x00\x00\x00\xff\xc0\x00\x11\x08\x00\x20\x00\x40" + b"\x00" * 20
    res = tier2.check_images(files(BLOCK, **{
        "screenshot.png": png(1300, 900), "assets/images/a.jpg": jpeg}))
    joined = " ".join(res["findings"])
    assert "larger than 1200x900" in joined and "not 4:3" in joined and "GPS" in joined
    assert any("a.jpg 64x32" in d for d in res["checked"])


def test_no_screenshot_is_a_finding():
    res = tier2.check_images(files(BLOCK, **{"screenshot.png": None}))
    assert "no screenshot.png" in res["findings"][0]


def test_msgfmt_missing_tool_is_reported_not_passed():
    res = tier2.check_msgfmt(files(BLOCK, **{"languages/x.po": "msgid \"\"\nmsgstr \"\"\n"}), msgfmt="")
    assert res["pass"] is False and "msgfmt is not installed" in res["findings"][0]


def test_bad_mo_magic():
    res = tier2.check_msgfmt(files(BLOCK, **{"languages/x.mo": "notmo"}), msgfmt="")
    assert res["pass"] is False and "bad magic" in res["findings"][0]


def test_print_claim_without_print_styles_is_a_finding():
    res = tier2.check_print_stylesheet(files(BLOCK, **{"readme.txt": "Includes a print stylesheet.\n"}))
    assert res["claimed"] and res["applicable"] and res["pass"] is False


def test_print_claim_with_media_print():
    res = tier2.check_print_stylesheet(files(BLOCK, **{
        "readme.txt": "Print-friendly.\n", "assets/css/print.css": "@media print { a { color: #000 } }"}))
    assert res["pass"] is True and "assets/css/print.css" in res["checked"]


def test_classic_theme_block_delimiters_and_main_not_applicable():
    res = tier2.run_checks(files(CLASSIC), msgfmt="")
    assert res["block-delimiters"]["applicable"] is False
    assert res["main-landmark"]["applicable"] is False
    assert "index.php" in res["main-landmark"]["note"]


def test_writer_and_gate_rows(tmp_path):
    zpath = tmp_path / "lantern-row.1.0.0.zip"
    with zipfile.ZipFile(zpath, "w") as z:
        for k, v in files(BLOCK).items():
            z.writestr("lantern-row/" + k, v)
    notes = tmp_path / "lantern-row-1.0.0.md"
    notes.write_text("# notes")
    ev = tmp_path / "evidence"
    assert tier2.main([str(notes), "--zip", str(zpath), "--evidence", str(ev)]) == 0
    assert sorted(p.name for p in ev.iterdir()) == sorted(
        "lantern-row-1.0.0-%s.json" % c for c in tier2.CHECKS)
    rows = gate.check_tier2(ev, "lantern-row-1.0.0", gate.zip_files(zpath))
    assert all(r.ok for r in rows)
    assert [r.detail for r in rows if "print" in r.name][0].startswith("n/a")


def test_gate_classic_theme_block_delimiters_na_without_file(tmp_path):
    ev = tmp_path / "ev"
    ev.mkdir()
    for name in gate.TIER2:
        if name != "block-delimiters":
            (ev / ("x-1.0-%s.json" % name)).write_text("{}")
    rows = gate.check_tier2(ev, "x-1.0", files(CLASSIC))
    row = [r for r in rows if "delimiters" in r.name][0]
    assert row.ok and row.detail.startswith("n/a")


def test_gate_still_fails_a_missing_result(tmp_path):
    rows = gate.check_tier2(tmp_path, "x-1.0", files(BLOCK))
    assert not any(r.ok for r in rows)


def test_gate_counts_findings_as_done(tmp_path):
    (tmp_path / "x-1.0-images.json").write_text(json.dumps(
        {"applicable": True, "pass": False, "findings": ["a", "b"]}))
    row = [r for r in gate.check_tier2(tmp_path, "x-1.0", files(BLOCK)) if "image" in r.name][0]
    assert row.ok and "2 finding(s)" in row.detail


def test_site_editor_summary_counts_and_database_copies():
    import sys
    sys.path.insert(0, str(_DIR / "cdp"))
    se = _load("cdp_site_editor", "cdp/cdp_site_editor.py")
    out = se.summarise({
        "templates_and_parts": [
            {"id": "lantern-row//index", "source": "theme", "has_theme_file": True, "invalid": 2, "blocks": []},
            {"id": "lantern-row//home", "source": "custom", "has_theme_file": True, "invalid": 0, "blocks": []}],
        "patterns": [{"name": "lantern-row/body", "invalid": 1, "blocks": []}],
        "controls": {"separator_invalid": True, "heading_level_invalid": True}}, "lantern-row", "1.0.0")
    assert out["invalid_total"] == 3
    assert out["database_copies"] == ["lantern-row//home"]
    assert out["tool"] == "cdp_site_editor.py" and out["version"] == "1.0.0"


# --------------------------------------------------------------------------
# Checklist sweeps (BSTD-932)
# --------------------------------------------------------------------------

MENU = """<?php
/**
 * Title: Menu
 * Slug: lantern-row/menu
 */
?>
<!-- wp:paragraph {"placeholder":"Type here"} -->
<p>Soup of the day</p>
<!-- /wp:paragraph -->
<p><?php esc_html_e( 'Starters', 'lantern-row' ); ?></p>
<p>$12</p><p>&euro;9.50</p>
<img src="<?php echo esc_url( get_template_directory_uri() ); ?>/a.jpg" alt="Bowl of soup">
<button type="submit" value="Order now"></button>
<?php echo '<strong>Closed Mondays</strong>'; ?>
<?php echo esc_html__( 'Open daily', 'lantern-row' ); ?>
"""


def test_untranslated_text_finds_visible_text_outside_gettext():
    res = tier2.check_untranslated_text(files(BLOCK, **{"patterns/menu.php": MENU}))
    hits = [f.split(" ", 1)[1] for f in res["findings"] if f.startswith("patterns/menu.php")]
    assert "Soup of the day" in hits
    assert "$12 &euro;9.50" in hits
    assert 'alt="Bowl of soup"' in hits
    assert 'value="Order now"' in hits
    assert "echo Closed Mondays" in hits
    assert 'wp:paragraph placeholder="Type here"' in hits
    assert not any("Starters" in h or "Open daily" in h for h in hits)
    assert all(f.startswith("patterns/menu.php:") for f in res["findings"])


def test_untranslated_text_exempts_html_templates():
    res = tier2.check_untranslated_text(files(BLOCK, **{"templates/x.html": "<p>Plain text</p>"}))
    assert res["findings"] == []


def test_email_domains_only_example_domains_pass():
    body = ('<a href="mailto:hello@example.com">a</a> info@lantern.test '
            'book@lanternrow-bistro.es <a href="https://lantern-row.com/menu">m</a> '
            '<a href="https://wordpress.org/themes/">w</a> https://shop.example.org')
    res = tier2.check_email_domains(files(BLOCK, **{"patterns/contact.php": body}))
    assert [f.split(" ", 1)[1] for f in res["findings"]] == [
        "email info@lantern.test", "email book@lanternrow-bistro.es", "url lantern-row.com"]


def test_email_domains_credit_link_on_own_domain_is_still_a_hit():
    style = "/*\nTheme Name: Lantern Row\nTheme URI: https://lantern-row.com/\n*/"
    res = tier2.check_email_domains(files(BLOCK, **{"style.css": style,
                                                    "parts/footer.html": '<a href="https://lantern-row.com">c</a> www.lanternrow-bistro.es'}))
    assert [f.split(" ", 1)[1] for f in res["findings"]] == ["url lantern-row.com", "host www.lanternrow-bistro.es"]


GETTEXT_CASES = [
    ("<?php echo esc_html( 'Price list' ); ?>", "echo Price list"),
    ("<?= 'Hello' ?>", "echo Hello"),
    ("<?php echo '<p>' . 'Hello'; ?>", "echo Hello"),
    ("<?php printf( '<h2>%s items</h2>', $n ); ?>", "printf items"),
    ("<?php return '<p>Hello</p>'; ?>", "return Hello"),
    ('<!-- wp:navigation-link {"label":"Our Menu","url":"#"} /-->', 'wp:navigation-link label="Our Menu"'),
    ("<img alt=\"Chef's plate\">", "alt=\"Chef's plate\""),
    ('<input value="Send" type="submit">', 'value="Send"'),
    ("<?php echo get_theme_mod( 'hero', 'Welcome home' ); ?>", "echo Welcome home"),
]


@pytest.mark.parametrize("src,hit", GETTEXT_CASES)
def test_untranslated_text_catches(src, hit):
    assert [t for _, t in tier2.untranslated_in(src)] == [hit]


@pytest.mark.parametrize("src", [
    "<?php echo esc_attr( 'my-class' ); ?>",
    "<?php return 'post'; ?>",
    "<?php esc_html_e( 'Starters', 'x' ); ?>",
    "<?php printf( esc_html__( 'By %s', 'x' ), $a ); ?>",
    '<input value="Send" type="hidden">',
])
def test_untranslated_text_leaves_alone(src):
    assert tier2.untranslated_in(src) == []


def test_resource_inventory_lists_every_image_and_font():
    res = tier2.check_resource_inventory(files(BLOCK))
    assert res["findings"] == ["assets/fonts/serif.woff2", "screenshot.png"]


def test_disallowed_files_by_key():
    res = tier2.check_disallowed_files(files(BLOCK, **{
        "thumbs.db": "x", ".git/config": "x", "dump.sql": "x", "wpml-config.xml": "x", "feed.xml": "x",
        "extra.zip": "x", "__MACOSX/a": "x"}))
    k = res["by_key"]
    assert k["thumbs.db"] == ["thumbs.db"] and k["vcs"] == [".git/config"] and k[".sql"] == ["dump.sql"]
    assert k[".xml"] == ["feed.xml"] and k["zip"] == ["extra.zip"] and k["__MACOSX"] == ["__MACOSX/a"]
    assert ".git/config" in k["hidden"]


def test_style_headers_by_key():
    style = ("/*\nTheme Name: Lantern Row\nAuthor: a\nDescription: d\nVersion: 1.0\n"
             "Requires at least: 6.4\nTested up to: WordPress 6.7\nRequires PHP: 7.4\nLicense: GPL\n"
             "License URI: https://www.gnu.org/licenses/gpl-2.0.html\nText Domain: lantern\n*/")
    res = tier2.check_style_headers(files(BLOCK, **{"style.css": style}), slug="lantern-row")
    bad = {k: v for k, v in res["by_key"].items() if v}
    assert set(bad) == {"Tested up to", "Text Domain"}


def test_line_endings_per_file_only():
    res = tier2.check_line_endings(files(BLOCK, **{"a.php": b"a\r\nb\r\n", "b.php": b"a\r\nb\n"}))
    assert res["findings"] == ["b.php mixes CRLF and LF line endings"]


def test_minified_needs_its_original():
    res = tier2.check_minified_sources(files(BLOCK, **{"assets/a.min.js": "x", "assets/b.min.css": "x",
                                                        "src/b.css": "x"}))
    assert res["findings"] == ["assets/a.min.js has no original (a.js) in the zip"]


MIN_JS = '/*! Slider 1.0 */!function(e){var t="https://example.com/a";e.go=function(n){return n+t};}(window);'
LAID_OUT_JS = ('/*! Slider 1.0\n * MIT */\n// Slider\n!function (e) {\n  var t = "https://example.com/a"\n'
               '  e.go = function (n) {\n    return n + t;\n  };\n}(window);\n')
AUTHOR_JS = '(function (win) {\n  var base = "https://example.com/a";\n  win.go = function (n) { return n + base; };\n})(window);'


def minified(**extra):
    return tier2.check_minified_sources(files(BLOCK, **{"js/s.min.js": MIN_JS}, **extra))["findings"]


def test_minified_js_laid_out_again_is_not_its_original():
    found = minified(**{"js/s.js": LAID_OUT_JS})
    assert len(found) == 1 and found[0].startswith("js/s.min.js has the same code as js/s.js ")
    assert len(minified(**{"src/s.js": LAID_OUT_JS})) == 1


def test_minified_js_with_a_real_original_passes():
    assert minified(**{"js/s.js": AUTHOR_JS}) == []
    # Either of two files with the name may be the original, when neither is beside it.
    assert minified(**{"lib/s.js": LAID_OUT_JS, "src/s.js": AUTHOR_JS}) == []


def test_minified_css_readable_copy_is_its_original():
    res = tier2.check_minified_sources(files(BLOCK, **{"a.min.css": "a{color:red}b{top:0}",
                                                        "a.css": "a {\n  color: red;\n}\nb {\n  top: 0;\n}\n"}))
    assert res["pass"] and res["findings"] == []


def test_remote_resources_allow_google_fonts_only():
    php = ("<?php wp_enqueue_style( 'f', 'https://fonts.googleapis.com/css2?family=X' );\n"
           "wp_enqueue_script( 'b', 'https://cdn.jsdelivr.net/npm/bootstrap.js' );\n")
    res = tier2.check_remote_resources(files(BLOCK, **{"functions.php": php,
                                                       "assets/s.css": "a{background:url(//cdn.example.net/x.png)}"}))
    assert sorted(f.split(" ")[0] for f in res["findings"]) == ["assets/s.css:1", "functions.php:2"]


def test_images_screenshot_hits_by_key():
    res = tier2.check_images(files(BLOCK, **{"screenshot.png": png(1300, 900)}))
    assert len(res["by_key"]["screenshot-size"]) == 1 and len(res["by_key"]["screenshot-ratio"]) == 1


def _plugin_hits(base, **edits):
    return [f.split()[0] for f in tier2.check_plugin_templates(files(base, **edits))["findings"]]


def test_plugin_templates_finds_types_the_theme_does_not_register():
    assert _plugin_hits(CLASSIC, **{
        "single-lr_project.php": "<?php", "archive-lr_project.php": "<?php",
        "taxonomy-lr_kind.php": "<?php", "single.php": "<?php", "archive.php": "<?php",
    }) == ["archive-lr_project.php", "single-lr_project.php", "taxonomy-lr_kind.php"]
    assert _plugin_hits(BLOCK, **{"templates/single-lr_project.html": "x"}) == ["templates/single-lr_project.html"]


def test_plugin_templates_leaves_core_and_registered_types_alone():
    assert _plugin_hits(CLASSIC, **{
        "single-post.php": "<?php", "single-post-hello.php": "<?php", "single-attachment.php": "<?php",
        "taxonomy-post_format-post-format-aside.php": "<?php",
        "single-lr_book.php": "<?php", "taxonomy-lr_shelf-top.php": "<?php",
        "inc/types.php": "<?php register_post_type( 'lr_book', $a ); register_taxonomy( \"lr_shelf\", 'lr_book' );",
    }) == []


def test_plugin_templates_a_function_exists_check_does_not_hide_a_hit():
    src = "<?php if ( function_exists( 'lr_project_grid' ) ) { lr_project_grid(); }"
    assert _plugin_hits(CLASSIC, **{"archive-lr_project.php": src}) == ["archive-lr_project.php"]


def test_plugin_templates_skips_templates_the_user_picks_and_patterns():
    assert _plugin_hits(CLASSIC, **{"single-wide.php": "<?php\n/*\n * Template Name: Wide\n */"}) == []
    assert _plugin_hits(BLOCK, **{
        "theme.json": json.dumps({"customTemplates": [{"name": "single-cover", "title": "Cover"}]}),
        "templates/single-cover.html": "x", "patterns/single-header.php": "x"}) == []


def empty_folders(tmp_path, folders=(), base=BLOCK, **edits):
    """The findings for a real zip: `folders` become entries of their own."""
    zpath = tmp_path / "t.zip"
    with zipfile.ZipFile(zpath, "w") as z:
        for d in folders:
            z.writestr(d, b"")
        for k, v in files(base, **edits).items():
            z.writestr("lantern-row/" + k, v)
    return tier2.run_checks(tier2.zip_files(zpath), msgfmt="",
                            empty=tier2.zip_empty_folders(zpath))["empty-folders"]["findings"]


def domain_path(value):
    return {"style.css": "/*\nTheme Name: Lantern Row\nDomain Path: %s\n*/" % value}


def test_empty_folders_are_read_from_the_zip_entries(tmp_path):
    folders = ["lantern-row/", "lantern-row/templates/", "lantern-row/assets/",
               "lantern-row/languages/", "lantern-row/inc/a/", "stray/"]
    assert empty_folders(tmp_path, folders) == [
        "inc/a/ holds no files", "languages/ holds no files", "stray/ holds no files"]


def test_folders_with_files_below_them_are_not_empty(tmp_path):
    assert empty_folders(tmp_path, ["lantern-row/", "lantern-row/assets/", "lantern-row/assets/fonts/"]) == []


@pytest.mark.parametrize("value", ["/languages", "languages/", "./languages"])
def test_domain_path_to_a_missing_folder(tmp_path, value):
    assert empty_folders(tmp_path, **domain_path(value)) == [
        "style.css has 'Domain Path: %s', but languages/ is not in the zip" % value]


def test_domain_path_to_an_empty_folder(tmp_path):
    assert empty_folders(tmp_path, ["lantern-row/languages/"], **domain_path("/languages")) == [
        "languages/ holds no files", "style.css has 'Domain Path: /languages', but languages/ holds no files"]


def test_domain_path_with_a_catalogue_passes(tmp_path):
    assert empty_folders(tmp_path, ["lantern-row/languages/"],
                         **domain_path("/languages"), **{"languages/lantern-row.pot": "x"}) == []


def test_main_reports_an_empty_folder(tmp_path):
    zpath = tmp_path / "lantern-row.1.0.0.zip"
    with zipfile.ZipFile(zpath, "w") as z:
        z.writestr("lantern-row/languages/", b"")
        for k, v in files(BLOCK).items():
            z.writestr("lantern-row/" + k, v)
    notes = tmp_path / "lantern-row-1.0.0.md"
    assert tier2.main([str(notes), "--zip", str(zpath), "--evidence", str(tmp_path)]) == 0
    res = json.loads((tmp_path / "lantern-row-1.0.0-empty-folders.json").read_text())
    assert res["findings"] == ["languages/ holds no files"]


# --------------------------------------------------------------------------
# Custom templates and unused assets (BSTD-944)
# --------------------------------------------------------------------------

def custom_hits(names, entries=()):
    edits = {"templates/%s.html" % n: "x" for n in names}
    edits["theme.json"] = json.dumps({"customTemplates": list(entries)})
    return tier2.check_custom_templates(files(BLOCK, **edits))["findings"]


def test_custom_template_not_listed():
    assert custom_hits(["home-business"]) == [
        "templates/home-business.html is not a template-hierarchy name and theme.json customTemplates "
        "doesn't list it"]


@pytest.mark.parametrize("entry,missing", [
    ({"title": "Business"}, "postTypes"),
    ({"title": "Business", "postTypes": []}, "postTypes"),
    ({"postTypes": ["page"]}, "title"),
    ({}, "title or postTypes"),
])
def test_custom_template_listed_without_title_or_post_types(entry, missing):
    assert custom_hits(["home-business"], [dict(entry, name="home-business")]) == [
        "templates/home-business.html is in theme.json customTemplates without %s" % missing]


def test_custom_template_listed_in_full_passes():
    entry = {"name": "home-business", "title": "Business", "postTypes": ["page"]}
    assert custom_hits(["home-business"], [entry]) == []


def test_hierarchy_names_need_no_entry():
    assert custom_hits(["404", "front-page", "singular", "privacy-policy", "page-about", "single-post-hello",
                        "archive-lr_book", "taxonomy-lr_shelf-top", "category-news", "tag-a", "author-ana",
                        "embed-post", "image", "image-png"]) == []


@pytest.mark.parametrize("name", ["blank", "search-wide", "front-page-2", "pages", "imagery", "layouts/page"])
def test_names_near_the_hierarchy_are_custom(name):
    assert len(custom_hits([name])) == 1


@pytest.mark.parametrize("theme_json", [None, "{not json", "[]", '{"customTemplates": {"a": 1}}'])
def test_custom_template_with_an_unreadable_list_is_a_finding(theme_json):
    res = tier2.check_custom_templates(files(BLOCK, **{"templates/blank.html": "x", "theme.json": theme_json}))
    assert len(res["findings"]) == 1


def test_custom_templates_does_not_apply_to_a_classic_theme():
    assert tier2.check_custom_templates(files(CLASSIC))["applicable"] is False


def unused(**edits):
    return [f.split()[0] for f in tier2.check_unused_assets(files(BLOCK, **edits))["findings"]]


def test_unused_image_icon_and_font_are_found_and_the_readme_does_not_count():
    assert unused(**{
        "assets/images/chart.jpg": "x", "assets/icons/cart.svg": "x", "assets/fonts/old.woff2": "x",
        "readme.txt": "assets/images/chart.jpg, cart.svg and old.woff2 are CC0.\n",
        "readme.html": "chart.jpg", "docs/credits.md": "chart.jpg",
    }) == ["assets/fonts/old.woff2", "assets/icons/cart.svg", "assets/images/chart.jpg"]


@pytest.mark.parametrize("path,src", [
    ("inc/a.php", "<?php echo get_theme_file_uri( 'assets/images/a.jpg' );"),
    ("inc/a.php", "<?php echo $images . 'a.jpg';"),
    ("inc/a.php", '<?php echo "$dir/a.jpg";'),
    ("inc/a.php", '<?php echo "$this->dir/a.jpg";'),
    ("inc/a.php", "<?php printf( '%s/a.jpg', $dir );"),
    ("patterns/a.php", '<img src="<?php echo esc_url( get_template_directory_uri() ); ?>/assets/images/a.jpg">'),
    ("parts/a.html", '<!-- wp:cover {"url":"/wp-content/themes/lantern-row/assets/images/a.jpg"} /-->'),
    ("styles/a.json", r'{"background":"file:.\/assets\/images\/a.jpg"}'),
    ("assets/css/a.css", "a{background:url(../images/a.jpg?v=2)}"),
    ("assets/js/a.js", "img.src = base + '/images/a.jpg';"),
    ("inc/a.php", "<style>\n#hero { background: url(assets/images/a.jpg) }\n</style>"),
])
def test_an_asset_named_in_code_is_used(path, src):
    assert unused(**{"assets/images/a.jpg": "x", path: src}) == []


@pytest.mark.parametrize("path,src", [
    ("a.css", "a{background:url(assets/images/big-a.jpg)}"),
    ("a.css", "a{background:url(assets/old/a.jpg)}"),
    ("a.css", "/*\n * Images: assets/images/a.jpg, CC0\n */"),
    ("a.php", "<?php\n// assets/images/a.jpg\n/**\n * assets/images/a.jpg\n */"),
    ("parts/a.html", "<!-- assets/images/a.jpg -->"),
])
def test_a_longer_name_another_folder_or_a_comment_is_not_a_use(path, src):
    assert unused(**{"assets/images/a.jpg": "x", path: src}) == ["assets/images/a.jpg"]


def test_names_with_spaces_and_double_hyphens_are_matched_as_code_writes_them():
    assert unused(**{"img/my cat.jpg": "x", "img/a--b.jpg": "x",
                     "a.css": "a{background:url(img/my%20cat.jpg)}",
                     "parts/a.html": r'<!-- wp:cover {"url":"/img/a\u002d\u002db.jpg"} /-->'}) == []


def test_woff_is_not_used_by_a_mention_of_woff2():
    assert unused(**{"assets/fonts/serif.woff": "x"}) == ["assets/fonts/serif.woff"]


def test_a_glob_in_a_string_does_not_hide_the_code_after_it():
    src = "<?php $all = glob( $dir . '/icons/*.svg' );\necho 'assets/images/a.jpg'; /* end */"
    assert unused(**{"assets/images/a.jpg": "x", "inc/a.php": src}) == []


def test_unused_asset_says_where_a_path_in_its_folder_is_built():
    src = "<?php\nreturn file_get_contents( get_theme_file_path( 'assets/icons/' . $name . '.svg' ) );"
    res = tier2.check_unused_assets(files(BLOCK, **{"assets/icons/cart.svg": "x", "inc/icons.php": src}))
    assert res["findings"] == ["assets/icons/cart.svg is not named in any php, html, json, css or js file; "
                               "inc/icons.php:2 builds a path in that folder, so check whether it reaches this file"]


def test_only_the_root_screenshot_is_left_out():
    assert unused(**{"assets/screenshot.png": png(1, 1)}) == ["assets/screenshot.png"]


def test_main_reports_both_faults(tmp_path):
    zpath = tmp_path / "lantern-row.1.0.0.zip"
    with zipfile.ZipFile(zpath, "w") as z:
        for k, v in files(BLOCK, **{"templates/home-business.html": "x", "assets/icons/cart.svg": "x"}).items():
            z.writestr("lantern-row/" + k, v)
    notes = tmp_path / "lantern-row-1.0.0.md"
    assert tier2.main([str(notes), "--zip", str(zpath), "--evidence", str(tmp_path)]) == 0
    found = {c: json.loads((tmp_path / ("lantern-row-1.0.0-%s.json" % c)).read_text())["findings"]
             for c in ("custom-templates", "unused-assets")}
    assert [f.split()[0] for f in found["custom-templates"]] == ["templates/home-business.html"]
    assert [f.split()[0] for f in found["unused-assets"]] == ["assets/icons/cart.svg"]
