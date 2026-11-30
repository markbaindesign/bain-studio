#!/usr/bin/env python3
"""The studio's fixed theme review checklist: one item per handbook requirement.

`checklist.json`, beside this file, is the studio's reading of the WordPress.org Theme
Handbook: every requirement on the required page, the tags, Theme Check and
accessibility-ready pages and the FAQ, one item each, plus the review team's own rules
and the recommendations. Reviews work from this file, never from the live pages, so
two reviews read the handbook the same way.

Usage:
    checklist.py skeleton <notes.md> [--zip FILE] [--evidence DIR] [--project DIR] [--stdout]
    checklist.py validate
    checklist.py diff-handbook [--pages DIR]

skeleton   writes the Requirements, Recommendations and Sweep hits tables into the
           review notes, one row per item. Items that do not apply to this theme (a
           classic-only item on a block theme, a tag it does not declare) are filled
           with n/a. A sweep item's evidence is pre-filled with its hit count from the
           tier 2 results, and every hit gets a row in Sweep hits for its answer. Run
           it again at any time: rows already filled in are kept.
validate   checks the file itself: unique IDs, known sources, known sweeps.
diff-handbook
           maintenance only, never part of a review: fetches the source pages and
           lists every item whose quote is no longer on its page. Run it when the
           Themes team announces a handbook change.

Stdlib only.
"""
import argparse
import html
import json
import re
import sys
import urllib.request
import zipfile
from collections import Counter
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
CHECKLIST = HERE / "checklist.json"

REQUIREMENTS = "Requirements"
RECOMMENDATIONS = "Recommendations"
SWEEP_HITS = "Sweep hits"
REQ_HEAD = ["ID", "Requirement", "Verdict", "Evidence"]
REC_HEAD = ["ID", "Recommendation", "Verdict", "Evidence"]
HIT_HEAD = ["Sweep", "Hit", "Answer"]

REQ_VERDICTS = {"pass", "fail", "n/a"}
REC_VERDICTS = {"followed", "not followed", "n/a"}

# Sweeps an item may name, and the tool that writes each one's evidence file.
SWEEPS = {
    "untranslated-text": "tier2.py", "email-domains": "tier2.py", "resource-inventory": "tier2.py",
    "disallowed-files": "tier2.py", "style-headers": "tier2.py", "line-endings": "tier2.py",
    "minified-sources": "tier2.py", "remote-resources": "tier2.py", "images": "tier2.py",
    "main-landmark": "tier2.py", "block-delimiters": "tier2.py",
    "theme-check": "theme-sweep.py",
}
KINDS = ("requirement", "recommendation")
ORIGINS = ("handbook", "draft", "team")


# --------------------------------------------------------------------------
# The file
# --------------------------------------------------------------------------

def load(path=CHECKLIST):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def problems(data):
    """Everything wrong with the checklist file itself, as strings. [] when sound."""
    out = []
    ids = [i.get("id") for i in data.get("items", [])]
    for dup in sorted(k for k, n in Counter(ids).items() if n > 1):
        out.append("duplicate id %s" % dup)
    if not re.fullmatch(r"\d+\.\d+\.\d+", str(data.get("version", ""))):
        out.append("version is not X.Y.Z")
    for it in data.get("items", []):
        iid = it.get("id", "?")
        for field in ("id", "kind", "origin", "source", "section", "text", "applies"):
            if not it.get(field):
                out.append("%s has no %s" % (iid, field))
        if it.get("kind") not in KINDS:
            out.append("%s kind %r" % (iid, it.get("kind")))
        if it.get("origin") not in ORIGINS:
            out.append("%s origin %r" % (iid, it.get("origin")))
        if it.get("source") not in data.get("sources", {}):
            out.append("%s source %r is not in sources" % (iid, it.get("source")))
        if it.get("origin") == "draft" and it.get("source") != "draft":
            out.append("%s is from the draft page but its source is %r" % (iid, it.get("source")))
        if it.get("sweep") and it["sweep"] not in SWEEPS:
            out.append("%s sweep %r is unknown" % (iid, it["sweep"]))
        if it.get("key") and not it.get("sweep"):
            out.append("%s has a key but no sweep" % iid)
        if it.get("sweep") and it.get("kind") != "requirement":
            out.append("%s: only requirements take a sweep" % iid)
        applies = it.get("applies", "")
        if not (applies in ("all", "block", "classic") or applies.startswith("tag:")):
            out.append("%s applies %r" % (iid, applies))
        if "|" in it.get("text", ""):
            out.append("%s text has a | (breaks the table)" % iid)
    return out


def live(data, kind=None):
    return [i for i in data["items"] if not i.get("retired") and (kind is None or i["kind"] == kind)]


def slug(s):
    return re.sub(r"[^a-z0-9.]+", "-", s.lower()).strip("-")


def label(item):
    """The name a sweep item's count and hits go by in the notes: `sweep` or `sweep:key`."""
    return item["sweep"] + (":" + slug(item["key"]) if item.get("key") else "")


# --------------------------------------------------------------------------
# The theme
# --------------------------------------------------------------------------

def zip_files(zip_path):
    """{relative path: bytes} for every file in the zip, the top folder removed."""
    out = {}
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            if info.is_dir():
                continue
            parts = PurePosixPath(info.filename).parts
            rel = "/".join(parts[1:]) if len(parts) > 1 else parts[0]
            out[rel] = z.read(info)
    return out


def style_header(files):
    css = files.get("style.css", b"").decode("utf-8", "replace")
    m = re.search(r"/\*(.*?)\*/", css, re.S)
    head = {}
    for line in (m.group(1) if m else "").splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            head[k.strip().lower()] = v.strip()
    return head


def theme_facts(files):
    head = style_header(files)
    return {"block": "templates/index.html" in files,
            "tags": {t.strip().lower() for t in head.get("tags", "").split(",") if t.strip()}}


def applies(item, facts):
    """(True, "") when the item applies to this theme, else (False, why not)."""
    a = item["applies"]
    if a == "all":
        return True, ""
    if a == "block":
        return (True, "") if facts["block"] else (False, "classic theme")
    if a == "classic":
        return (True, "") if not facts["block"] else (False, "block theme")
    tag = a[len("tag:"):]
    return (True, "") if tag in facts["tags"] else (False, "tag %s not declared" % tag)


# --------------------------------------------------------------------------
# Evidence
# --------------------------------------------------------------------------

def hit_key(finding):
    """Where a finding is: its first word, without a trailing colon. A sweep writes
    each finding as `path:line message` or `path message`, so this is the location."""
    return finding.split(None, 1)[0].rstrip(":") if finding.strip() else ""


def load_evidence(evidence, stem, sweep):
    path = Path(evidence) / ("%s-%s.json" % (stem, sweep))
    try:
        return json.loads(path.read_text()), None
    except FileNotFoundError:
        return None, "no %s" % path.name
    except ValueError as e:
        return None, "%s is not JSON (%s)" % (path.name, e)


def hits(item, data):
    """The findings that count against this item: the sweep's whole list, or the one
    for its key."""
    if item.get("key"):
        return list((data.get("by_key") or {}).get(item["key"], []))
    return list(data.get("findings") or [])


# --------------------------------------------------------------------------
# Notes
# --------------------------------------------------------------------------

def split_row(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def table_rows(body, head):
    """Rows of the first table in body whose header is `head`, or None."""
    want = [h.lower() for h in head]
    cur = None
    out = []
    for line in (body or "").splitlines():
        s = line.strip()
        if s.startswith("|"):
            cells = split_row(s)
            if cur is None:
                cur = [c.lower() for c in cells]
                continue
            if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                continue
            if cur == want:
                out.append(cells)
        else:
            if cur == want:
                return out
            cur = None
    return out if cur == want else None


def section_body(text, name):
    m = re.search(r"^## %s\b[^\n]*\n(.*?)(?=^## |\Z)" % re.escape(name), text, re.S | re.M)
    return m.group(1) if m else None


def verdict(cell):
    """'pass', 'fail', 'n/a', 'followed', 'not followed', or '' from a Verdict cell."""
    t = re.sub(r"[`*]", "", cell).strip().lower()
    for v in ("not followed", "followed", "pass", "fail", "n/a"):
        if t == v or t.startswith(v + ".") or t.startswith(v + ",") or t.startswith(v + " "):
            return v
    if t in ("na", "n.a."):
        return "n/a"
    return ""


def strip_id(cell):
    return re.sub(r"[`*]", "", cell).strip()


def placeholder(cell):
    t = cell.strip()
    return not t or (t.startswith("<") and t.endswith(">"))


def counts(cell):
    """{label: n} for every `label=n` in an Evidence cell."""
    return {m.group(1): int(m.group(2))
            for m in re.finditer(r"([a-z][a-z0-9-]*(?::[a-z0-9.-]+)?)=(\d+)", cell.replace("`", ""))}


# --------------------------------------------------------------------------
# Skeleton
# --------------------------------------------------------------------------

def esc(s):
    return s.replace("|", "/")


def build_tables(data, facts, evidence, stem, old_text=""):
    """The three sections as markdown, merging rows already filled in old_text."""
    keep_req = {r[0]: r for r in table_rows(section_body(old_text, REQUIREMENTS), REQ_HEAD) or []}
    keep_rec = {r[0]: r for r in table_rows(section_body(old_text, RECOMMENDATIONS), REC_HEAD) or []}
    keep_hit = {}
    for r in table_rows(section_body(old_text, SWEEP_HITS), HIT_HEAD) or []:
        if len(r) >= 3 and r[2]:
            keep_hit.setdefault((r[0], r[1]), []).append(r[2])

    def row(item, kept, head_len):
        ok, why = applies(item, facts)
        k = kept.get(item["id"])
        if k and len(k) >= head_len and (k[2] or k[3]):
            return "| %s | %s | %s | %s |" % (item["id"], esc(item["text"]), k[2], k[3])
        if not ok:
            return "| %s | %s | n/a | does not apply: %s |" % (item["id"], esc(item["text"]), why)
        ev = ""
        if item.get("sweep"):
            d, _ = load_evidence(evidence, stem, item["sweep"])
            ev = "`%s=%s`" % (label(item), len(hits(item, d)) if d is not None else "?")
        return "| %s | %s |  | %s |" % (item["id"], esc(item["text"]), ev)

    v = data["version"]
    out = ["## %s" % REQUIREMENTS, "",
           "Checklist %s (`checklist.json`). One row per item; the gate fails an applicable row with no "
           "verdict (Pass, Fail, n/a) or no evidence. A sweep item cites its count as `sweep=n`; a Pass with "
           "hits needs every hit answered in Sweep hits." % v, "",
           "| " + " | ".join(REQ_HEAD) + " |", "|---|---|---|---|"]
    out += [row(i, keep_req, 4) for i in live(data, "requirement")]
    out += ["", "## %s" % RECOMMENDATIONS, "",
            "Verdict: Followed, Not followed or n/a, with evidence. Not followed never blocks; it goes in "
            "the comment as a suggestion.", "",
            "| " + " | ".join(REC_HEAD) + " |", "|---|---|---|---|"]
    out += [row(i, keep_rec, 4) for i in live(data, "recommendation")]
    out += ["", "## %s" % SWEEP_HITS, "",
            "Every hit of an applicable sweep item, one row each. Answer each one: why it is not a "
            "failure, or the image's origin and licence for resource-inventory. A row whose item "
            "fails may stay blank.", "",
            "| " + " | ".join(HIT_HEAD) + " |", "|---|---|---|"]
    seen = set()
    for item in live(data, "requirement"):
        if not item.get("sweep") or not applies(item, facts)[0]:
            continue
        lab = label(item)
        if lab in seen:
            continue
        seen.add(lab)
        d, _ = load_evidence(evidence, stem, item["sweep"])
        if d is None:
            continue
        for f in hits(item, d):
            k = hit_key(f)
            answers = keep_hit.get((lab, k), [])
            ans = answers.pop(0) if answers else ""
            out.append("| %s | %s | %s |" % (lab, esc(k), esc(ans) if ans else "<%s>" % esc(f[len(k):].strip(" :")[:140])))
    return "\n".join(out) + "\n"


def write_skeleton(notes, tables_md):
    """Replace the three sections in notes (or the old Handbook required and
    Accessibility guidelines sections), else insert them before ## Tags."""
    text = notes.read_text() if notes.exists() else ""
    names = (REQUIREMENTS, RECOMMENDATIONS, SWEEP_HITS, "Handbook required", "Accessibility guidelines")
    pat = re.compile(r"^## (?:%s)\b[^\n]*\n.*?(?=^## |\Z)" % "|".join(re.escape(n) for n in names), re.S | re.M)
    first = pat.search(text)
    if first:
        at = first.start()
        text = pat.sub("", text)
    else:
        tags = re.search(r"^## Tags\b", text, re.M)
        at = tags.start() if tags else len(text)
        if not tags and text and not text.endswith("\n\n"):
            text = text.rstrip("\n") + "\n\n"
            at = len(text)
    notes.write_text(text[:at] + tables_md + "\n" + text[at:])


# --------------------------------------------------------------------------
# Handbook diff (maintenance)
# --------------------------------------------------------------------------

GLOSS = re.compile(r"<span class='glossary-item-hidden-content'><span class='glossary-item-header'>.*?</span>\s*"
                   r"<span class='glossary-item-description'>.*?</span></span>", re.S)


def page_text(raw):
    raw = re.sub(r"<script.*?</script>|<style.*?</style>", "", raw, flags=re.S)
    raw = GLOSS.sub("", raw)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", raw)))


def norm(s):
    return re.sub(r"\s+", " ", s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')).strip().lower()


def diff_handbook(data, get):
    out = []
    pages = {}
    for item in live(data):
        q = item.get("quote")
        src = data["sources"][item["source"]]
        if not q or not src.get("url"):
            continue
        if src["url"] not in pages:
            try:
                pages[src["url"]] = norm(page_text(get(src["url"])))
            except Exception as e:  # report and carry on: this is a maintenance listing
                out.append("%s: could not fetch (%s)" % (src["url"], e))
                pages[src["url"]] = None
        page = pages[src["url"]]
        if page is not None and norm(q) not in page:
            out.append("%s: quote not found on %s: %s" % (item["id"], src["title"], q[:100]))
    return out


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (theme-review checklist diff)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")


# --------------------------------------------------------------------------

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("skeleton")
    s.add_argument("notes")
    s.add_argument("--project", default=".")
    s.add_argument("--zip")
    s.add_argument("--evidence")
    s.add_argument("--stdout", action="store_true", help="print the tables instead of writing the notes")
    sub.add_parser("validate")
    d = sub.add_parser("diff-handbook")
    d.add_argument("--pages", help="read <dir>/<url-path-with-underscores>.html instead of fetching")
    a = ap.parse_args(argv)
    data = load()

    if a.cmd == "validate":
        bad = problems(data)
        for b in bad:
            print(b)
        print("checklist %s: %d items, %s" % (data["version"], len(live(data)), "%d problem(s)" % len(bad) if bad else "sound"))
        return 1 if bad else 0

    if a.cmd == "diff-handbook":
        get = fetch
        if a.pages:
            def get(url):
                name = url.split("/handbook/", 1)[-1].strip("/").replace("/", "_") + ".html"
                return (Path(a.pages) / name).read_text(encoding="utf-8")
        out = diff_handbook(data, get)
        for line in out:
            print(line)
        print("%d item(s) to look at" % len(out) if out else "every quote is still on its page")
        return 1 if out else 0

    notes = Path(a.notes)
    m = re.fullmatch(r"(.+)-(\d+(?:\.\d+)*)", notes.stem)
    if not m:
        print("notes must be named <slug>-<version>.md: %s" % notes, file=sys.stderr)
        return 2
    slug_, version = m.groups()
    zip_path = Path(a.zip) if a.zip else Path(a.project) / "review-zips" / ("%s.%s.zip" % (slug_, version))
    if not zip_path.is_file():
        print("no zip at %s (pass --zip, or run from the review install)" % zip_path, file=sys.stderr)
        return 2
    evidence = Path(a.evidence) if a.evidence else notes.parent / "evidence"
    facts = theme_facts(zip_files(zip_path))
    old = notes.read_text() if notes.exists() else ""
    md = build_tables(data, facts, evidence, notes.stem, old)
    if a.stdout:
        print(md)
        return 0
    write_skeleton(notes, md)
    missing = sorted({i["sweep"] for i in live(data, "requirement") if i.get("sweep") and applies(i, facts)[0]
                      and load_evidence(evidence, notes.stem, i["sweep"])[0] is None})
    print("checklist %s written to %s" % (data["version"], notes))
    if missing:
        print("no evidence yet for: %s - run tier2.py (and theme-sweep.py for theme-check), then run this again"
              % ", ".join(missing))
    return 0


if __name__ == "__main__":
    sys.exit(main())
