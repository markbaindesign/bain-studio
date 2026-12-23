#!/usr/bin/env python3
"""Tier 2 of a wordpress.org theme review: the scripted structural checks.

Runs the scripted checks against the submitted zip and writes one result per check
where the review gate and checklist.py read them:

    <evidence>/<slug>-<version>-<check>.json

    main-landmark     a <main> in every block template (parts and patterns expanded)
    local-fonts       every font source ships with the theme
    msgfmt            `msgfmt --check` on every .po, magic number on every .mo
    images            dimensions and metadata of every image, screenshot size
    block-delimiters  `wp:` comment delimiters balance in every template, part, pattern
    print-stylesheet  `@media print` present, when the readme claims a print stylesheet

The sweeps named by checklist.json items, each a list of hits for the reviewer:

    untranslated-text   visible text in PHP files outside a gettext call (R8.1)
    email-domains       email addresses and URL hosts in theme content not on example.com/.net/.org (T-1)
    resource-inventory  every image and font, for its origin and licence (R1.5)
    disallowed-files    files the required page lists, keyed by entry (R9.3, R9.F*)
    style-headers       style.css headers, keyed by header (R9.H*)
    line-endings        files that mix CRLF and LF (R9.4)
    minified-sources    minified files with no original beside them, or whose .js
                        "original" is the minified code laid out again (R9.12)
    remote-resources    scripts, styles, images and fonts loaded from another host (R9.6, R9.7)
    plugin-templates    templates for a post type or taxonomy the theme doesn't register (R9.2)
    empty-folders       folders in the zip that hold no files, and a Domain Path header that
                        points at a missing or empty folder (R9.1)

Two more, for recommendations, which take no sweep rows in the notes:

    custom-templates    block templates outside the template hierarchy that theme.json
                        customTemplates doesn't list with title and postTypes (REC-43)
    unused-assets       images, icons and fonts that no php, html, json, css or js file
                        names; the readme doesn't count (REC-44)

A finding starts with where it is (`path` or `path:line`), so the notes can answer it
by that location.

Usage:
    tier2.py <notes.md> [--zip FILE] [--evidence DIR] [--project DIR]

Same defaults as review-gate.py: the zip is <project>/review-zips/<slug>.<version>.zip,
the evidence folder <reports>/evidence/, the project the current directory.

It records facts, not verdicts. Each file says what was checked, whether the check
applies, whether it passed, and the findings. Whether a finding is a required item
stays with the reviewer, so the gate counts a check as done when its file exists,
whatever it found. A check that does not apply (no block markup in a classic theme,
no print claim in the readme) is still written, with "applicable": false.

Stdlib only, plus `msgfmt` from gettext when the theme ships a .po file.
"""
import argparse
import html
import json
import posixpath
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from datetime import date
from pathlib import Path, PurePosixPath
from urllib.parse import quote

# The scripts run under `python3 -I`, which leaves this folder off the import path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import checklist  # noqa: E402

TOOL = "tier2.py"
CHECKS = ("main-landmark", "local-fonts", "msgfmt", "images", "block-delimiters",
          "print-stylesheet", "untranslated-text", "email-domains", "resource-inventory",
          "disallowed-files", "style-headers", "line-endings", "minified-sources",
          "remote-resources", "plugin-templates", "empty-folders", "custom-templates",
          "unused-assets")
BLOCK_DIRS = ("templates/", "parts/", "patterns/")
SCREENSHOT_MAX = (1200, 900)


zip_files = checklist.zip_files
zip_empty_folders = checklist.zip_empty_folders


def text(data):
    return data.decode("utf-8", "replace")


def result(check, applicable, ok, checked, findings, note=""):
    return {"check": check, "tool": TOOL, "date": date.today().isoformat(),
            "applicable": applicable, "pass": ok if applicable else None,
            "checked": checked, "findings": findings, "note": note}


def block_markup_files(files):
    return sorted(p for p in files
                  if p.startswith(BLOCK_DIRS) and p.endswith((".html", ".php")))


# --------------------------------------------------------------------------
# block-delimiters
# --------------------------------------------------------------------------

DELIM_RE = re.compile(r"<!--\s*(/)?wp:([a-z][a-z0-9_-]*(?:/[a-z][a-z0-9_-]*)?)(\s+\{.*?\})?\s*(/)?-->", re.S)


def delimiter_problems(markup):
    """Unbalanced `wp:` comments in one file, as readable strings. [] when balanced."""
    stack, problems = [], []
    for m in DELIM_RE.finditer(markup):
        closing, name, self_closing = m.group(1), m.group(2), m.group(4)
        line = markup.count("\n", 0, m.start()) + 1
        if self_closing:
            continue
        if not closing:
            stack.append((name, line))
        elif not stack:
            problems.append("line %d: closing wp:%s with nothing open" % (line, name))
        elif stack[-1][0] != name:
            problems.append("line %d: closing wp:%s while wp:%s (line %d) is open"
                            % (line, name, stack[-1][0], stack[-1][1]))
            # Recover: drop back to the matching opener if there is one.
            names = [n for n, _ in stack]
            if name in names:
                while stack and stack[-1][0] != name:
                    stack.pop()
                stack.pop()
        else:
            stack.pop()
    problems += ["line %d: wp:%s never closed" % (line, name) for name, line in stack]
    return problems


def check_block_delimiters(files):
    paths = block_markup_files(files)
    if not paths:
        return result("block-delimiters", False, None, [], [],
                      "no templates, parts or patterns: a classic theme has no block markup")
    findings = []
    for p in paths:
        findings += ["%s %s" % (p, prob) for prob in delimiter_problems(text(files[p]))]
    return result("block-delimiters", True, not findings, paths, findings)


# --------------------------------------------------------------------------
# main-landmark
# --------------------------------------------------------------------------

PART_RE = re.compile(r"<!--\s*wp:template-part\s+(\{.*?\})\s*/?-->", re.S)
PATTERN_RE = re.compile(r"<!--\s*wp:pattern\s+(\{.*?\})\s*/?-->", re.S)
MAIN_RE = re.compile(r"<main[\s>]|\"tagName\"\s*:\s*\"main\"", re.I)
PATTERN_SLUG_RE = re.compile(r"^\s*\*\s*Slug:\s*(\S+)", re.M | re.I)


def pattern_index(files):
    """{pattern slug: file path} from the Slug: header of each patterns/*.php."""
    out = {}
    for p in files:
        if p.startswith("patterns/") and p.endswith(".php"):
            m = PATTERN_SLUG_RE.search(text(files[p]))
            if m:
                out[m.group(1)] = p
    return out


def _attrs(raw):
    try:
        return json.loads(raw)
    except ValueError:
        return {}


def expanded(files, path, patterns, seen=None):
    """A template's markup with the parts and patterns it references inlined, as the
    rendered page would hold them, so a <main> inside a part counts."""
    seen = set() if seen is None else seen
    if path in seen or path not in files:
        return ""
    seen.add(path)
    markup = text(files[path])
    out = [markup]
    for m in PART_RE.finditer(markup):
        slug = _attrs(m.group(1)).get("slug", "")
        out.append(expanded(files, "parts/%s.html" % slug, patterns, seen))
    for m in PATTERN_RE.finditer(markup):
        slug = _attrs(m.group(1)).get("slug", "")
        if slug in patterns:
            out.append(expanded(files, patterns[slug], patterns, seen))
    return "\n".join(out)


def check_main_landmark(files):
    templates = sorted(p for p in files if p.startswith("templates/") and p.endswith(".html"))
    if not templates:
        php = sorted(p for p in files if "/" not in p and p.endswith(".php"))
        with_main = [p for p in php if MAIN_RE.search(text(files[p]))]
        return result("main-landmark", False, None, php, [],
                      "classic theme: no block templates. <main> found in: %s"
                      % (", ".join(with_main) or "no top-level PHP file")
                      + ". Check the rendered templates in tier 3.")
    patterns = pattern_index(files)
    missing = [t for t in templates if not MAIN_RE.search(expanded(files, t, patterns))]
    findings = ["%s has no <main> (nor any part or pattern it uses): core adds no skip link"
                % t for t in missing]
    return result("main-landmark", True, not missing, templates, findings)


# --------------------------------------------------------------------------
# local-fonts
# --------------------------------------------------------------------------

REMOTE_RE = re.compile(r"^(?:https?:)?//", re.I)
CSS_URL_RE = re.compile(r"url\(\s*['\"]?([^'\")]+)['\"]?\s*\)", re.I)
FONT_FACE_RE = re.compile(r"@font-face\s*\{(.*?)\}", re.S | re.I)
IMPORT_RE = re.compile(r"@import\s+(?:url\()?\s*['\"]?([^'\")\s;]+)", re.I)
FONT_HOSTS_RE = re.compile(r"fonts\.(?:googleapis|gstatic|bunny)\.|use\.typekit|fonts\.adobe", re.I)


def _font_srcs(node):
    if isinstance(node, dict):
        if "fontFace" in node and isinstance(node["fontFace"], list):
            for face in node["fontFace"]:
                src = face.get("src") if isinstance(face, dict) else None
                for s in ([src] if isinstance(src, str) else src or []):
                    yield s
        for v in node.values():
            yield from _font_srcs(v)
    elif isinstance(node, list):
        for v in node:
            yield from _font_srcs(v)


def check_local_fonts(files):
    checked, findings, sources = [], [], 0
    for p in sorted(files):
        if p == "theme.json" or (p.startswith("styles/") and p.endswith(".json")):
            checked.append(p)
            try:
                data = json.loads(text(files[p]))
            except ValueError as e:
                findings.append("%s is not JSON (%s)" % (p, e))
                continue
            for src in _font_srcs(data):
                sources += 1
                if REMOTE_RE.match(src):
                    findings.append("%s: font source %s is remote" % (p, src))
                elif src.startswith("file:./"):
                    rel = src[len("file:./"):]
                    if rel not in files:
                        findings.append("%s: font source %s is not in the zip" % (p, src))
        elif p.endswith(".css"):
            css = text(files[p])
            faces = FONT_FACE_RE.findall(css)
            imports = [u for u in IMPORT_RE.findall(css) if FONT_HOSTS_RE.search(u)]
            if faces or imports:
                checked.append(p)
            for face in faces:
                for u in CSS_URL_RE.findall(face):
                    sources += 1
                    if REMOTE_RE.match(u):
                        findings.append("%s: @font-face source %s is remote" % (p, u))
            findings += ["%s: @import of %s" % (p, u) for u in imports]
        elif p.endswith(".php"):
            for m in FONT_HOSTS_RE.finditer(text(files[p])):
                findings.append("%s: references a font host (%s)" % (p, m.group(0)))
                break
    note = "%d font source(s)" % sources
    return result("local-fonts", True, not findings, checked, findings, note)


# --------------------------------------------------------------------------
# msgfmt
# --------------------------------------------------------------------------

MO_MAGIC = (b"\xde\x12\x04\x95", b"\x95\x04\x12\xde")


def check_msgfmt(files, msgfmt=None):
    msgfmt = msgfmt if msgfmt is not None else shutil.which("msgfmt")
    po = sorted(p for p in files if p.endswith(".po"))
    mo = sorted(p for p in files if p.endswith(".mo"))
    pot = sorted(p for p in files if p.endswith(".pot"))
    checked, findings = po + mo + pot, []
    if not checked:
        return result("msgfmt", True, True, [], [], "no translation catalogue in the zip")
    if (po or pot) and not msgfmt:
        return result("msgfmt", True, False, checked,
                      ["msgfmt is not installed: apt install gettext, then run tier2.py again"])
    for p in mo:
        if files[p][:4] not in MO_MAGIC:
            findings.append("%s is not a compiled .mo file (bad magic number)" % p)
    with tempfile.TemporaryDirectory() as tmp:
        for p in po + pot:
            src = Path(tmp) / PurePosixPath(p).name
            src.write_bytes(files[p])
            if not msgfmt:
                continue
            r = subprocess.run([msgfmt, "--check-format", "--check-header", "-o", "/dev/null",
                                str(src)] if p.endswith(".pot") else
                               [msgfmt, "--check", "-o", "/dev/null", str(src)],
                               capture_output=True, text=True)
            if r.returncode != 0:
                msg = " | ".join(l.replace(str(src), p) for l in r.stderr.strip().splitlines()[:5])
                findings.append("%s: %s" % (p, msg))
    return result("msgfmt", True, not findings, checked, findings,
                  "%d .po, %d .mo, %d .pot checked" % (len(po), len(mo), len(pot)))


# --------------------------------------------------------------------------
# images
# --------------------------------------------------------------------------

IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp")


def image_size(data):
    """(width, height) from the file header, or None when it cannot be read."""
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        return struct.unpack(">II", data[16:24])
    if data[:6] in (b"GIF87a", b"GIF89a") and len(data) >= 10:
        return struct.unpack("<HH", data[6:10])
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        kind = data[12:16]
        if kind == b"VP8X" and len(data) >= 30:
            w = int.from_bytes(data[24:27], "little") + 1
            h = int.from_bytes(data[27:30], "little") + 1
            return w, h
        if kind == b"VP8 " and len(data) >= 30:
            w, h = struct.unpack("<HH", data[26:30])
            return w & 0x3FFF, h & 0x3FFF
        if kind == b"VP8L" and len(data) >= 25:
            b = data[21:25]
            w = 1 + (((b[1] & 0x3F) << 8) | b[0])
            h = 1 + (((b[3] & 0xF) << 10) | (b[2] << 2) | ((b[1] & 0xC0) >> 6))
            return w, h
        return None
    if data[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            length = struct.unpack(">H", data[i + 2:i + 4])[0]
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                h, w = struct.unpack(">HH", data[i + 5:i + 9])
                return w, h
            i += 2 + length
    return None


def image_metadata(data):
    """Metadata blocks worth a look: EXIF (and GPS inside it), XMP, IPTC, PNG text."""
    found = []
    if data[:2] == b"\xff\xd8":
        if b"Exif\x00\x00" in data[:65536]:
            found.append("EXIF")
            if b"GPS" in data[:65536]:
                found.append("GPS")
        if b"http://ns.adobe.com/xap/1.0/" in data[:65536]:
            found.append("XMP")
        if b"Photoshop 3.0" in data[:65536]:
            found.append("IPTC")
    elif data[:8] == b"\x89PNG\r\n\x1a\n":
        for chunk in (b"tEXt", b"iTXt", b"zTXt", b"eXIf"):
            if chunk in data:
                found.append(chunk.decode())
    elif data[:4] == b"RIFF":
        for chunk in (b"EXIF", b"XMP "):
            if chunk in data[:65536]:
                found.append(chunk.decode().strip())
    return found


def check_images(files):
    images = sorted(p for p in files if p.lower().endswith(IMAGE_EXT))
    findings, details = [], []
    by_key = {"screenshot-size": [], "screenshot-ratio": []}
    for p in images:
        data = files[p]
        size = image_size(data)
        meta = image_metadata(data)
        details.append("%s %s %d bytes%s" % (p, "%dx%d" % size if size else "?x?", len(data),
                                            " meta: " + ",".join(meta) if meta else ""))
        if not size:
            findings.append("%s: dimensions unreadable (corrupt, or not the format its name says)" % p)
        if "GPS" in meta:
            findings.append("%s: carries GPS location in its EXIF" % p)
        if PurePosixPath(p).name.lower().startswith("screenshot.") and "/" not in p and size:
            w, h = size
            if w > SCREENSHOT_MAX[0] or h > SCREENSHOT_MAX[1]:
                findings.append("%s is %dx%d, larger than %dx%d" % ((p, w, h) + SCREENSHOT_MAX))
                by_key["screenshot-size"].append(findings[-1])
            if w * 3 != h * 4:
                findings.append("%s is %dx%d, not 4:3" % (p, w, h))
                by_key["screenshot-ratio"].append(findings[-1])
    if not any(PurePosixPath(p).name.lower().startswith("screenshot.") and "/" not in p
               for p in images):
        findings.append("screenshot.png missing: no screenshot.png or screenshot.jpg at the theme root")
        by_key["screenshot-size"].append(findings[-1])
    r = result("images", True, not findings, details, findings, "%d image(s)" % len(images))
    r["by_key"] = by_key
    return r


# --------------------------------------------------------------------------
# print-stylesheet
# --------------------------------------------------------------------------

PRINT_CLAIM_RE = re.compile(r"\bprint(?:-friendly|\s+(?:style|stylesheet|styles|css|friendly|ready)\b)"
                            r"|\bprinter[- ]friendly\b", re.I)
PRINT_MEDIA_RE = re.compile(r"@media\s+[^{]*\bprint\b", re.I)
ENQUEUE_PRINT_RE = re.compile(r"wp_(?:enqueue|register)_style\s*\([^;]*['\"]print['\"]", re.I | re.S)


def check_print_stylesheet(files):
    readmes = sorted(p for p in files if "/" not in p and p.lower() in ("readme.txt", "readme.md"))
    claims = []
    for p in readmes:
        for i, line in enumerate(text(files[p]).splitlines(), 1):
            if PRINT_CLAIM_RE.search(line):
                claims.append("%s line %d: %s" % (p, i, line.strip()[:120]))
    out_files = []
    for p in sorted(files):
        if p.endswith(".css") and PRINT_MEDIA_RE.search(text(files[p])):
            out_files.append(p)
        elif p.endswith(".php") and ENQUEUE_PRINT_RE.search(text(files[p])):
            out_files.append(p)
        elif p == "theme.json" and PRINT_MEDIA_RE.search(text(files[p])):
            out_files.append(p)
    r = result("print-stylesheet", bool(claims), bool(out_files) if claims else None,
               readmes + out_files,
               [] if out_files or not claims else
               ["the readme claims a print stylesheet but no @media print or print-media "
                "stylesheet ships"],
               ("readme claims print styles; " if claims else "readme makes no print-stylesheet claim; ")
               + (("print styles in: %s" % ", ".join(out_files)) if out_files else "no @media print"))
    r["claimed"] = bool(claims)
    r["claims"] = claims
    return r


# --------------------------------------------------------------------------
# Checklist sweeps
# --------------------------------------------------------------------------

TEXT_EXT = (".php", ".html", ".htm", ".css", ".scss", ".js", ".json", ".txt", ".md", ".xml", ".svg",
            ".po", ".pot")


def line_of(src, pos):
    return src.count("\n", 0, pos) + 1


PHP_BLOCK_RE = re.compile(r"<\?(php|=)?(.*?)(?:\?>|\Z)", re.S)
BLOCK_COMMENT_RE = re.compile(r"<!--\s*wp:([a-z][\w/-]*)\s+(\{.*?\})\s*/?-->", re.S)
HTML_SKIP_RE = re.compile(r"<!--.*?-->|<script\b.*?</script>|<style\b.*?</style>", re.S | re.I)
TAG_RE = re.compile(r"<[^>]*>", re.S)
OPEN_TAG_RE = re.compile(r"<[A-Za-z][\w-]*\b[^>]*>", re.S)
ATTR_RE = re.compile(r"""([A-Za-z][\w-]*)\s*=\s*(?:"([^"]*)"|'([^']*)')""")
TEXT_ATTRS = {"alt", "title", "aria-label", "placeholder"}
BUTTON_RE = re.compile(r"""\btype\s*=\s*['"]?(?:submit|button|reset)\b""", re.I)
BLOCK_TEXT_KEYS = {"label", "alt", "title", "placeholder", "content", "caption", "text", "buttonText",
                   "linkText", "description", "ariaLabel"}
STRING_RE = re.compile(r"""'((?:\\.|[^'\\])*)'|"((?:\\.|[^"\\])*)\"""", re.S)
GETTEXT_RE = re.compile(r"\b(?:__|_e|_x|_ex|_n|_nx|_n_noop|_nx_noop|esc_html__|esc_html_e|esc_html_x|"
                        r"esc_attr__|esc_attr_e|esc_attr_x|translate)\s*\(")
OUTPUT_RE = re.compile(r"^\s*(echo|print|printf|vprintf|return)\b")
VISIBLE_RE = re.compile(r"[^\W_]", re.U)


def _strip_text(s):
    s = html.unescape(TAG_RE.sub(" ", s))
    return re.sub(r"%\d*\$?[sdf]|\{[^}]*\}", " ", s)


def _visible(s):
    return VISIBLE_RE.search(_strip_text(s)) is not None


def _wordlike(lit):
    """A PHP string literal that reads as text rather than a slug, class or key:
    markup, a space between words, a capital, a non-ASCII letter or a currency sign."""
    t = _strip_text(lit).strip()
    return VISIBLE_RE.search(t) is not None and (
        TAG_RE.search(lit) or re.search(r"\w\s+\w", t) or re.search(r"[A-Z]", t) or re.search(r"[^\x00-\x7f]", t)
        or re.search(r"[$€£¥]\s*\d|\d\s*[$€£¥]", t))


def _blank_calls(code):
    """code with every gettext call, arguments and all, replaced by spaces."""
    out = list(code)
    for m in GETTEXT_RE.finditer(code):
        depth, i, q = 1, m.end(), None
        while i < len(code) and depth:
            c = code[i]
            if q:
                if c == "\\":
                    i += 1
                elif c == q:
                    q = None
            elif c in "'\"":
                q = c
            elif c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
            i += 1
        for j in range(m.start(), i):
            if out[j] != "\n":
                out[j] = " "
    return "".join(out)


def _statements(code):
    """(offset, statement) for each `;`-separated statement, quotes respected."""
    start, i, q = 0, 0, None
    while i < len(code):
        c = code[i]
        if q:
            if c == "\\":
                i += 1
            elif c == q:
                q = None
        elif c in "'\"":
            q = c
        elif c == ";":
            yield start, code[start:i]
            start = i + 1
        i += 1
    if code[start:].strip():
        yield start, code[start:]


def untranslated_in(src):
    """[(offset, text)] of visible text in one PHP file that does not go through gettext:
    text and text attributes in the inline markup, text attributes of block comments,
    and string literals that are echoed, printed or returned as markup. Heredocs are
    not read."""
    out = []
    # Inline markup: every PHP block blanked, offsets kept.
    markup = PHP_BLOCK_RE.sub(lambda m: " " * len(m.group(0)), src)
    for m in BLOCK_COMMENT_RE.finditer(markup):
        try:
            attrs = json.loads(m.group(2))
        except ValueError:
            continue
        for k, v in attrs.items() if isinstance(attrs, dict) else []:
            if k in BLOCK_TEXT_KEYS and isinstance(v, str) and _visible(v):
                out.append((m.start(2), 'wp:%s %s="%s"' % (m.group(1), k, v.strip())))
    markup = HTML_SKIP_RE.sub(lambda m: " " * len(m.group(0)), markup)
    for tag in OPEN_TAG_RE.finditer(markup):
        button = BUTTON_RE.search(tag.group(0)) is not None
        for a in ATTR_RE.finditer(tag.group(0)):
            name, val = a.group(1).lower(), a.group(2) if a.group(2) is not None else a.group(3)
            if (name in TEXT_ATTRS or (name == "value" and button)) and _visible(val):
                out.append((tag.start() + a.start(), '%s="%s"' % (name, val.strip())))
    text_only = TAG_RE.sub(lambda m: " " * len(m.group(0)), markup)
    for m in re.finditer(r"[^\s][^\n]*", text_only):
        t = m.group(0).strip()
        if t and _visible(t):
            out.append((m.start(), t))
    # PHP: literals output directly, gettext calls blanked first.
    for blk in PHP_BLOCK_RE.finditer(src):
        code = _blank_calls(blk.group(2))
        base = blk.start(2)
        for off, stmt in _statements(code):
            lead = OUTPUT_RE.match(stmt)
            if not lead and not (blk.group(1) == "=" and off == 0):
                continue
            verb = lead.group(1) if lead else "echo"
            for lit in STRING_RE.finditer(stmt):
                val = lit.group(1) if lit.group(1) is not None else lit.group(2)
                if verb == "return" and not (TAG_RE.search(val) and _visible(val)):
                    continue
                if _wordlike(val):
                    out.append((base + off + lit.start(), "%s %s" % (verb, re.sub(r"\s+", " ", _strip_text(val)).strip())))
    return sorted(out)


def check_untranslated_text(files):
    php = sorted(p for p in files if p.endswith(".php"))
    findings = []
    for p in php:
        src = text(files[p])
        for pos, t in untranslated_in(src):
            findings.append("%s:%d %s" % (p, line_of(src, pos), re.sub(r"\s+", " ", t)[:120]))
    return result("untranslated-text", True, not findings, php, findings,
                  "%d PHP file(s); .html templates and parts are exempt" % len(php))


# Checklist T-1: only the example domains pass. .test does not: the team rejects it.
RESERVED_RE = re.compile(r"(?:^|\.)example\.(?:com|net|org)$", re.I)
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})\b")
URL_HOST_RE = re.compile(r"\bhttps?://([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)", re.I)
# Hosts that are never placeholders: WordPress's own, standards bodies, font hosts.
KNOWN_HOSTS_RE = re.compile(r"(?:^|\.)(?:wordpress\.(?:org|com)|w\.org|wp\.org|gravatar\.com|gnu\.org|opensource\.org|"
                            r"w3\.org|schema\.org|gmpg\.org|ogp\.me|fonts\.googleapis\.com|"
                            r"fonts\.gstatic\.com|creativecommons\.org|scripts\.sil\.org|openfontlicense\.org)$", re.I)
CONTENT_DIRS = ("templates/", "parts/", "patterns/", "styles/", "inc/", "assets/")


def is_reserved(host):
    return RESERVED_RE.search(host.lower().rstrip(".")) is not None


BARE_HOST_RE = re.compile(r"(?<![/@\w.-])(www\.[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)", re.I)


def check_email_domains(files):
    """Email addresses and hosts in theme content that are not on a reserved domain:
    in URLs, and bare `www.` hosts. Theme content is every PHP, HTML and JSON file, not
    the readme, style.css or translation files. A credit link on the theme's own domain
    is a hit too, answered as such in the notes (T-1)."""
    checked, findings = [], []
    for p in sorted(files):
        if not p.endswith((".php", ".html", ".json")) or p.startswith(("vendor/", "node_modules/")):
            continue
        checked.append(p)
        src = text(files[p])
        for m in EMAIL_RE.finditer(src):
            if not is_reserved(m.group(1)):
                findings.append("%s:%d email %s" % (p, line_of(src, m.start()), m.group(0)))
        for rx, kind in ((URL_HOST_RE, "url"), (BARE_HOST_RE, "host")):
            for m in rx.finditer(src):
                host = m.group(1).lower().rstrip(".")
                if is_reserved(host) or KNOWN_HOSTS_RE.search(host):
                    continue
                findings.append("%s:%d %s %s" % (p, line_of(src, m.start()), kind, host))
    return result("email-domains", True, not findings, checked, findings,
                  "allowed: example.com, example.net, example.org")


FONT_EXT = (".woff2", ".woff", ".ttf", ".otf", ".eot")
RESOURCE_EXT = IMAGE_EXT + (".svg", ".ico", ".avif", ".bmp") + FONT_EXT + (".mp4", ".webm", ".mp3", ".ogg")


def check_resource_inventory(files):
    res = sorted(p for p in files if p.lower().endswith(RESOURCE_EXT))
    return result("resource-inventory", True, not res, res, res,
                  "%d resource(s): answer each with its origin and licence" % len(res))


VCS = (".git", ".svn", ".hg", ".bzr")
DISALLOWED = ["thumbs.db", "desktop.ini", "project.properties", "project.xml", ".kpf", "php.ini",
              "dwsync.xml", "error_log", "web.config", ".sql", "__MACOSX", ".lubith", ".wie", ".dat",
              ".xml", ".sh", "favicon.ico", "hidden", "zip"]
ALLOWED_XML = ("wpml-config.xml", "loco.xml", "phpcs.xml")


def disallowed_keys(path):
    parts = path.split("/")
    name = parts[-1].lower()
    keys = []
    if any(c in VCS for c in parts):
        keys.append("vcs")
    for k in DISALLOWED:
        if k == "hidden":
            hit = any(c.startswith(".") for c in parts)
        elif k == "zip":
            hit = name.endswith(".zip")
        elif k == "__MACOSX":
            hit = "__MACOSX" in parts
        elif k == ".xml":
            hit = name.endswith(".xml") and name not in ALLOWED_XML and name not in ("project.xml", "dwsync.xml")
        elif k.startswith("."):
            hit = name.endswith(k)
        else:
            hit = name == k
        if hit:
            keys.append(k)
    return keys


def check_disallowed_files(files):
    by_key = {k: [] for k in ["vcs"] + DISALLOWED}
    for p in sorted(files):
        for k in disallowed_keys(p):
            by_key[k].append(p)
    findings = sorted({f for v in by_key.values() for f in v})
    r = result("disallowed-files", True, not findings, sorted(files), findings,
               "%d file(s) checked against the required page's list" % len(files))
    r["by_key"] = by_key
    return r


HEADER_FORMATS = {
    "Version": r"\d+\.\d+(?:\.\d+)?",
    "Requires at least": r"\d+\.\d+",
    "Tested up to": r"\d+\.\d+",
    "Requires PHP": r"\d+\.\d+",
    "License URI": r"https?://\S+",
}
HEADERS = ["Theme Name", "Author", "Description", "Version", "Requires at least", "Tested up to",
           "Requires PHP", "License", "License URI", "Text Domain"]


def check_style_headers(files, slug=None):
    by_key = {h: [] for h in HEADERS}
    head = checklist.header_fields(text(files.get("style.css", b"")))
    for h in HEADERS:
        v = head.get(h.lower())
        if not v:
            by_key[h].append("style.css has no '%s' header" % h)
        elif h in HEADER_FORMATS and not re.fullmatch(HEADER_FORMATS[h], v):
            by_key[h].append("style.css '%s: %s' is not in the required format" % (h, v))
        elif h == "Text Domain" and slug and v != slug:
            by_key[h].append("style.css 'Text Domain: %s' is not the theme slug %s" % (v, slug))
    findings = [f for h in HEADERS for f in by_key[h]]
    r = result("style-headers", True, not findings, ["style.css"], findings,
               "; ".join("%s: %s" % (h, head.get(h.lower(), "-")) for h in HEADERS))
    r["by_key"] = by_key
    return r


def check_line_endings(files):
    """Files that mix CRLF and LF. Per file, as Theme Check's line-endings check
    raises it: a CRLF file among LF files is not a hit (see the template's 'Where a
    handbook sentence is narrower than it reads')."""
    kinds = {}
    for p in sorted(files):
        if not p.lower().endswith(TEXT_EXT):
            continue
        data = files[p]
        crlf = data.count(b"\r\n")
        lf = data.count(b"\n") - crlf
        kinds[p] = "mixed" if crlf and lf else "crlf" if crlf else "lf" if lf else "none"
    findings = ["%s mixes CRLF and LF line endings" % p for p, v in kinds.items() if v == "mixed"]
    return result("line-endings", True, not findings, sorted(kinds), findings,
                  "%d LF, %d CRLF, %d mixed" % tuple(sum(1 for v in kinds.values() if v == k)
                                                    for k in ("lf", "crlf", "mixed")))


COMMENT_RE = re.compile(r"/\*.*?\*/|^[ \t]*//[^\n]*", re.S | re.M)


def code_only(data):
    """Code without block comments, whole-line // comments, whitespace and semicolons:
    what stays the same when a minified file is only laid out again. A // after code is
    left in, because telling it from the // of a URL in a string needs a parser."""
    return re.sub(r"[\s;]+", "", COMMENT_RE.sub("", text(data)))


def check_minified_sources(files):
    """Minified files whose original isn't in the zip. A .js file of the original's name
    that holds the minified code with line breaks added is not the original: the names
    and structure the author wrote are gone. A .css file loses neither, so a readable
    copy with the same rules counts as its original."""
    mins = sorted(p for p in files if re.search(r"\.min\.(?:js|css)$", p))
    findings = []
    for p in mins:
        base = re.sub(r"\.min\.(js|css)$", r".\1", p)
        name = PurePosixPath(base).name
        named = [base] if base in files else sorted(q for q in files if PurePosixPath(q).name == name)
        if not named:
            findings.append("%s has no original (%s) in the zip" % (p, name))
        elif p.endswith(".js"):
            code = code_only(files[p])
            if all(code_only(files[q]) == code for q in named):
                findings.append("%s has the same code as %s apart from whitespace, semicolons and "
                                "comments: is that the original, or the minified file laid out again?"
                                % (p, ", ".join(named)))
    return result("minified-sources", True, not findings, mins, findings, "%d minified file(s)" % len(mins))


REMOTE_LOAD_RES = [
    re.compile(r"url\(\s*['\"]?((?:https?:)?//[^'\")\s]+)", re.I),
    re.compile(r"\bsrc\s*=\s*['\"]((?:https?:)?//[^'\"]+)", re.I),
    re.compile(r"<link\b[^>]*\bhref\s*=\s*['\"]((?:https?:)?//[^'\"]+)", re.I),
    re.compile(r"wp_(?:enqueue|register)_(?:script|style)\s*\([^;]*?['\"]((?:https?:)?//[^'\"]+)", re.I | re.S),
    re.compile(r"@import\s+(?:url\()?\s*['\"]?((?:https?:)?//[^'\")\s;]+)", re.I),
]
GOOGLE_FONTS_RE = re.compile(r"//fonts\.(?:googleapis|gstatic)\.com/", re.I)


def check_remote_resources(files):
    checked, findings = [], []
    for p in sorted(files):
        if not p.endswith((".php", ".html", ".css", ".js", ".json")):
            continue
        checked.append(p)
        src = text(files[p])
        seen = set()
        for rx in REMOTE_LOAD_RES:
            for m in rx.finditer(src):
                url = m.group(1)
                ln = line_of(src, m.start(1))
                if GOOGLE_FONTS_RE.search(url) or (ln, url) in seen:
                    continue
                seen.add((ln, url))
                findings.append("%s:%d loads %s" % (p, ln, url[:120]))
    return result("remote-resources", True, not findings, checked, findings,
                  "Google Fonts is the one allowed exception")


# Core's own names, for the part of a template's file name that follows the prefix.
CORE_POST_TYPES = {"post", "page", "attachment"}
CORE_TAXONOMIES = {"category", "post_tag", "post_format"}
TYPE_TEMPLATE_RE = re.compile(r"(?:templates/)?(single|archive|taxonomy)-([^/]+)\.(?:php|html)$")
REGISTER_RE = re.compile(r"\bregister_(post_type|taxonomy)\s*\(\s*['\"]([^'\"]+)['\"]")
TEMPLATE_NAME_RE = re.compile(r"^[\s*/#@]*Template Name\s*:", re.M | re.I)


def custom_template_entries(files):
    """The entries of theme.json's customTemplates; [] when it can't be read."""
    try:
        data = json.loads(text(files.get("theme.json", b"{}")))
    except ValueError:
        return []
    items = data.get("customTemplates") if isinstance(data, dict) else None
    return [t for t in items if isinstance(t, dict)] if isinstance(items, list) else []


def custom_templates(files):
    """Names in theme.json's customTemplates: templates a user picks, whatever their
    file name starts with."""
    return {t.get("name") for t in custom_template_entries(files)}


def check_plugin_templates(files):
    """single-, archive- and taxonomy- templates for a post type or taxonomy that neither
    core nor the theme registers, so WordPress never loads them without a plugin. Only a
    name written as a string in the register call counts as registered. A template the
    user picks (customTemplates, a Template Name header) is not a hit."""
    names = {"post_type": set(CORE_POST_TYPES), "taxonomy": set(CORE_TAXONOMIES)}
    for p in files:
        if p.endswith(".php"):
            for kind, name in REGISTER_RE.findall(text(files[p])):
                names[kind].add(name)
    picked = custom_templates(files)
    checked, findings = [], []
    for p in sorted(files):
        m = TYPE_TEMPLATE_RE.match(p)
        if not m:
            continue
        checked.append(p)
        rest = m.group(2)
        if PurePosixPath(p).stem in picked or TEMPLATE_NAME_RE.search(text(files[p])[:8192]):
            continue
        kind = "taxonomy" if m.group(1) == "taxonomy" else "post_type"
        # single-{type}-{slug} and taxonomy-{tax}-{term} are for one post or one term.
        if any(rest == n or (m.group(1) != "archive" and rest.startswith(n + "-")) for n in names[kind]):
            continue
        findings.append("%s is for the %s %s, which the theme doesn't register"
                        % (p, kind.replace("_", " "), rest))
    return result("plugin-templates", True, not findings, checked, findings,
                  "%d post type or taxonomy template(s)" % len(checked))


def check_empty_folders(files, empty=()):
    """Folders that hold no files, and a Domain Path that leads to none. `empty` comes
    from the zip's own folder entries (zip_empty_folders): `files` can't show them."""
    findings = ["%s/ holds no files" % d for d in empty]
    path = checklist.style_header(files).get("domain path", "")
    folder = "/".join(c for c in path.split("/") if c not in ("", "."))
    if folder and not any(p.startswith(folder + "/") for p in files):
        findings.append("style.css has 'Domain Path: %s', but %s/ %s"
                        % (path, folder, "holds no files" if folder in empty else "is not in the zip"))
    return result("empty-folders", True, not findings, ["style.css"], findings,
                  "%d empty folder(s); Domain Path: %s" % (len(empty), path or "-"))


# The names WordPress looks for by itself: whole names, and the start of a name that
# ends in a slug, a post type or a taxonomy.
HIERARCHY_NAMES = {"index", "home", "front-page", "singular", "single", "page", "archive", "author",
                   "category", "tag", "taxonomy", "date", "search", "404", "attachment", "embed",
                   "privacy-policy"}
HIERARCHY_PREFIX_RE = re.compile(r"(?:single|page|archive|author|category|tag|taxonomy|embed)-[^/]+$")
# An attachment's MIME type: image.html, image-png.html.
HIERARCHY_MIME_RE = re.compile(r"(?:image|video|audio|text|application)(?:-[^/]+)?$")


def is_hierarchy_name(name):
    return (name in HIERARCHY_NAMES or HIERARCHY_PREFIX_RE.match(name) is not None
            or HIERARCHY_MIME_RE.match(name) is not None)


def check_custom_templates(files):
    """Block templates WordPress never picks by name that customTemplates doesn't list with
    a title and post types. A name like page-wide passes: it is also the template of a page
    with the slug `wide`, and the file can't say which was meant."""
    templates = sorted(p for p in files if p.startswith("templates/") and p.endswith(".html"))
    if not templates:
        return result("custom-templates", False, None, [], [], "classic theme: no block templates")
    entries = {t.get("name"): t for t in custom_template_entries(files)}
    custom, findings = 0, []
    for p in templates:
        name = p[len("templates/"):-len(".html")]
        if is_hierarchy_name(name):
            continue
        custom += 1
        if name not in entries:
            findings.append("%s is not a template-hierarchy name and theme.json customTemplates "
                            "doesn't list it" % p)
            continue
        missing = [k for k in ("title", "postTypes") if not entries[name].get(k)]
        if missing:
            findings.append("%s is in theme.json customTemplates without %s" % (p, " or ".join(missing)))
    return result("custom-templates", True, not findings, templates, findings,
                  "%d template(s) outside the hierarchy" % custom)


ASSET_EXT = IMAGE_EXT + (".svg", ".ico", ".avif", ".bmp") + FONT_EXT
REFERRER_EXT = (".php", ".html", ".json", ".css", ".js")
CSS_COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)
# Only a comment that starts its line: a `/*` further in can be a glob in a string. A `#`
# needs a space after it, or it is an ID selector in an inline <style>.
LINE_COMMENT_RE = re.compile(r"^[ \t]*(?:/\*.*?\*/|//[^\n]*|#[ \t][^\n]*)", re.S | re.M)
HTML_COMMENT_RE = re.compile(r"<!--(?!\s*/?wp:).*?-->", re.S)


def _blank(m):
    return re.sub(r"[^\n]", " ", m.group(0))


def referrers(files):
    """{path: source} of the files whose mention of an asset counts as use, comments
    blanked: an image credit in the style.css header is no more a use than the readme's."""
    out = {}
    for p in files:
        low = p.lower()
        if not low.endswith(REFERRER_EXT) or PurePosixPath(low).name.startswith("readme."):
            continue
        src = text(files[p])
        if low.endswith(".css"):
            src = CSS_COMMENT_RE.sub(_blank, src)
        elif low.endswith((".php", ".js")):
            src = LINE_COMMENT_RE.sub(_blank, src)
        if low.endswith((".php", ".html")):
            src = HTML_COMMENT_RE.sub(_blank, src)
        # JSON may write / as \/, and block markup writes -- as \u002d\u002d.
        out[p] = src.replace("\\/", "/").replace("\\u002d", "-")
    return out


def names_asset(src, path):
    """Whether src names the file at `path`. The folders written before the name have to
    fit too, so img/a.png does not count as a use of old/a.png."""
    name = PurePosixPath(path).name
    for form in {name, quote(name)}:
        if form not in src:
            continue
        for m in re.finditer(re.escape(form) + r"(?!\w|-\w|\.\w)", src):
            lead = re.search(r"[\w./@~+-]*$", src[max(0, m.start() - 300):m.start()]).group(0)
            if lead and not lead.endswith("/"):
                continue  # the end of a longer name: big-a.png
            before = src[m.start() - len(lead) - 1:m.start() - len(lead)]
            if before in ("$", "%", ">") and not lead.startswith("/"):
                lead = lead.partition("/")[2]  # "$dir/a.png", '%s/a.png', "$this->dir/a.png"
            ref = re.sub(r"^(?:\.\./)+", "", posixpath.normpath(lead + name)).lstrip("/")
            if ("/" + path).endswith("/" + ref) or ("/" + ref).endswith("/" + path):
                return True
    return False


def built_path(sources, path):
    """`path:line` of code that puts a file name together in the asset's folder
    ('icons/' . $name), which may reach it without naming it. "" when there is none."""
    folder = PurePosixPath(path).parent.name
    if not folder:
        return ""
    rx = re.compile(r"(?<![\w-])" + re.escape(folder) + r"/(?=['\"`$%{*]|<\?)")
    for p in sorted(sources):
        if p.lower().endswith((".php", ".js")):
            m = rx.search(sources[p])
            if m:
                return "%s:%d" % (p, line_of(sources[p], m.start()))
    return ""


def check_unused_assets(files):
    """Images, icons and fonts that no PHP, HTML, JSON, CSS or JS file names. The root
    screenshot is left out: WordPress shows it without the theme naming it."""
    assets = sorted(p for p in files if p.lower().endswith(ASSET_EXT)
                    and not ("/" not in p and PurePosixPath(p).stem.lower() == "screenshot"))
    sources = referrers(files)
    findings = []
    for p in assets:
        if any(names_asset(src, p) for src in sources.values()):
            continue
        at = built_path(sources, p)
        findings.append("%s is not named in any php, html, json, css or js file%s"
                        % (p, "; %s builds a path in that folder, so check whether it reaches this file" % at
                           if at else ""))
    return result("unused-assets", True, not findings, assets, findings,
                  "%d image(s), icon(s) and font(s)" % len(assets))


# --------------------------------------------------------------------------

def run_checks(files, msgfmt=None, slug=None, empty=()):
    return {
        "main-landmark": check_main_landmark(files),
        "local-fonts": check_local_fonts(files),
        "msgfmt": check_msgfmt(files, msgfmt),
        "images": check_images(files),
        "block-delimiters": check_block_delimiters(files),
        "print-stylesheet": check_print_stylesheet(files),
        "untranslated-text": check_untranslated_text(files),
        "email-domains": check_email_domains(files),
        "resource-inventory": check_resource_inventory(files),
        "disallowed-files": check_disallowed_files(files),
        "style-headers": check_style_headers(files, slug),
        "line-endings": check_line_endings(files),
        "minified-sources": check_minified_sources(files),
        "remote-resources": check_remote_resources(files),
        "plugin-templates": check_plugin_templates(files),
        "empty-folders": check_empty_folders(files, empty),
        "custom-templates": check_custom_templates(files),
        "unused-assets": check_unused_assets(files),
    }


def write_results(results, evidence, stem, slug, version):
    evidence.mkdir(parents=True, exist_ok=True)
    paths = []
    for name, res in results.items():
        res = dict(res, theme=slug, version=version)
        path = evidence / ("%s-%s.json" % (stem, name))
        path.write_text(json.dumps(res, indent=1, ensure_ascii=False) + "\n")
        paths.append(path)
    return paths


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("notes", help="<reports>/<slug>-<version>.md (the name gives slug and version)")
    ap.add_argument("--project", default=".", help="DDEV review install (default: cwd)")
    ap.add_argument("--zip")
    ap.add_argument("--evidence")
    a = ap.parse_args(argv)

    notes = Path(a.notes)
    m = re.fullmatch(r"(.+)-(\d+(?:\.\d+)*)", notes.stem)
    if not m:
        print("notes must be named <slug>-<version>.md: %s" % notes, file=sys.stderr)
        return 2
    slug, version = m.groups()
    zip_path = Path(a.zip) if a.zip else Path(a.project) / "review-zips" / ("%s.%s.zip" % (slug, version))
    if not zip_path.is_file():
        print("no zip at %s (pass --zip, or run from the review install)" % zip_path, file=sys.stderr)
        return 2
    evidence = Path(a.evidence) if a.evidence else notes.parent / "evidence"

    results = run_checks(zip_files(zip_path), slug=slug, empty=zip_empty_folders(zip_path))
    write_results(results, evidence, notes.stem, slug, version)
    print("tier 2: %s %s -> %s" % (slug, version, evidence))
    for name, res in results.items():
        state = "n/a " if not res["applicable"] else ("pass" if res["pass"] else "FIND")
        print("%s  %-17s %s" % (state, name, res["note"] or ""))
        for f in res["findings"]:
            print("        - %s" % f)
    print("Findings are facts for the reviewer to judge; the gate counts each check as done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
