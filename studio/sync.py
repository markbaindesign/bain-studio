"""
Studio Asana sync — full bidirectional sync across all active studio projects.

Syncs each project's Asana tasks to <project>/asana-mirror.md (project root — moved out of
.claude/ 2026-07-22 so unattended agents can edit mirrors without sensitive-path prompts).

Conflict resolution: Asana task modified_at vs the task's last-sync stamp (the
time this run read Asana, or Asana's own modified_at after a bot write).
- asana_modified_at > last_sync_time → Asana wins, pull all fields into mirror
- otherwise → mirror wins, push changed fields to Asana

Required env vars (set in studio/.env):
    ASANA_PAT                 Personal access token
    ASANA_WORKSPACE_GID       Workspace GID
    ASANA_BAINBOT_GID         GID of the Asana user tasks are assigned to
    ASANA_LOCAL_ID_FIELD_GID  GID of the custom text field used for local IDs

Projects registry: studio/projects.json (gitignored — copy from projects.example.json)

Usage:
    python sync.py                                          # sync all discovered projects
    python sync.py --project MCF                            # sync one project by prefix
    python sync.py --task PSK-230,PSK-152                   # sync only these tasks
    python sync.py --update-task --task-gid PSK-230 --task-due 2027-01-15
                                                            # set fields on one existing task
    python sync.py --dry-run                                # preview only, no writes or Asana mutations
    python sync.py --create --name "Client" --prefix CLI --path /path/to/project
                                                            # scaffold a new project from template
    python sync.py --get-task <url|gid|LOCAL-ID>            # read-only: print one task's notes + comments

Log: studio/sync.log (rotating, 5 MB × 3)
"""

import argparse
import logging
import os
import re
import sys
import json
import time
import requests
from dataclasses import dataclass
from html import escape as html_escape
from datetime import date, datetime, timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path
from dotenv import load_dotenv

STUDIO_DIR = Path(__file__).parent
load_dotenv(STUDIO_DIR / ".env")

ASANA_PAT            = os.getenv("ASANA_PAT") or os.getenv("ASANA_TOKEN")
ASANA_USER_PAT       = os.getenv("ASANA_USER_PAT")   # Mark's token — used only for --create
_scaffold_mode       = False   # set True during --create so all API calls use user token
WORKSPACE_GID        = os.getenv("ASANA_WORKSPACE_GID")
BAINBOT_GID          = os.getenv("ASANA_BAINBOT_GID")
ASSIGNEE_NAME        = os.getenv("STUDIO_ASSIGNEE_NAME", "Bot")
TEMPLATE_PROJECT_GID = os.getenv("ASANA_TEMPLATE_PROJECT_GID")
USER_GID             = os.getenv("ASANA_USER_GID")
PRIORITY_FIELD_GID       = os.getenv("ASANA_PRIORITY_FIELD_GID", "1155368350785978")
LOOPER_STATUS_FIELD_GID  = os.getenv("ASANA_LOOPER_STATUS_FIELD_GID", "")
TODAY          = date.today().isoformat()
BASE_URL       = "https://app.asana.com/api/1.0"

SKIP_PREFIXES  = set()

# Cache of Looper Status enum option names → GIDs, populated once per sync run.
_LOOPER_STATUS_OPTIONS: dict = {}


def _get_looper_status_option_gid(name: str):
    """Return the Asana enum option GID for a Looper Status value, fetching once if needed.
    Matched case-insensitively -- mirrors/docs consistently write "In Progress" but the
    Asana field's own option label has drifted to "In progress" at least once already."""
    global _LOOPER_STATUS_OPTIONS
    if not LOOPER_STATUS_FIELD_GID:
        return None
    if not _LOOPER_STATUS_OPTIONS:
        try:
            data = _get(f"/custom_fields/{LOOPER_STATUS_FIELD_GID}")["data"]
            _LOOPER_STATUS_OPTIONS = {
                o["name"].lower(): o["gid"] for o in data.get("enum_options", [])
            }
        except Exception as e:
            log.warning(f"Could not fetch Looper Status enum options: {e}")
    return _LOOPER_STATUS_OPTIONS.get(name.lower())


# --- Generic custom fields -------------------------------------------------
# Every custom field on a task is mirrored. These five types are also pushed
# back from the mirror; anything else (people, formula, reference/milestone) is
# rendered from Asana's own display_value and left read-only, because Asana
# either computes it or takes a shape the mirror cannot express on one line.
PUSHABLE_FIELD_TYPES = {"text", "number", "date", "enum", "multi_enum"}

# Mirror keys owned by built-in lines. A custom field whose name collapses to
# one of these would render a second line with the same key, and the parser
# keeps only the last — so it is mirrored by neither name nor pushed. Priority
# is the exception: it has a built-in line AND is a plain enum custom field, so
# it is excluded from generic rendering but pushed through the generic path.
RESERVED_MIRROR_KEYS = {
    "local_id", "asana_id", "section", "priority", "looper_status", "due", "start",
    "assignee", "assignee_status", "tags", "followers", "dependencies", "dependents",
    "notes", "blockers", "progress", "comments", "attachments", "modified", "url",
}

# Enum option names → GIDs per custom field GID, filled on demand once per run.
_ENUM_OPTIONS: dict = {}
# Field names already warned about this run, so a collision is logged once, not
# once per task.
_FIELD_WARNED: set = set()


def _cf_type(cf: dict) -> str:
    return cf.get("resource_subtype") or cf.get("type") or ""


def _mirror_key(name: str) -> str:
    return (name or "").strip().lower().replace(" ", "_")


def _cf_mirror_value(cf: dict) -> str:
    """The mirror string for a custom field value, or "none" when it is unset.

    `_mirror_override` is set by the push path: build_mirror() renders from the
    same task object later in the run, so without it the mirror would be written
    with the pre-push value and the next run would push that stale value back
    over what we just set.
    """
    if "_mirror_override" in cf:
        return cf["_mirror_override"]
    ftype = _cf_type(cf)
    if ftype == "enum":
        return (cf.get("enum_value") or {}).get("name") or "none"
    if ftype == "multi_enum":
        names = [o.get("name") or "" for o in (cf.get("multi_enum_values") or [])]
        return ", ".join(n for n in names if n) or "none"
    if ftype == "number":
        val = cf.get("number_value")
        if val is None:
            return "none"
        return str(int(val)) if float(val).is_integer() else str(val)
    if ftype == "date":
        dv = cf.get("date_value") or {}
        return dv.get("date") or dv.get("date_time") or "none"
    if ftype == "text":
        return (cf.get("text_value") or "").strip() or "none"
    return (cf.get("display_value") or "").strip() or "none"


def _enum_option_gid(cf: dict, name: str):
    """GID of an enum option by name, matched case-insensitively.

    Option labels drift ("In Progress" vs "In progress"), so never match exactly.
    enum_options come back on the task payload; a field that does not carry them
    is fetched once and cached.
    """
    gid = cf.get("gid")
    opts = {
        (o.get("name") or "").lower(): o.get("gid")
        for o in (cf.get("enum_options") or [])
        if o.get("gid")
    }
    if not opts:
        if gid not in _ENUM_OPTIONS:
            try:
                data = _get(f"/custom_fields/{gid}")["data"]
                _ENUM_OPTIONS[gid] = {
                    (o.get("name") or "").lower(): o.get("gid")
                    for o in (data.get("enum_options") or [])
                }
            except Exception as e:
                log.warning(f"Could not fetch enum options for custom field {gid}: {e}")
                _ENUM_OPTIONS[gid] = {}
        opts = _ENUM_OPTIONS[gid]
    return opts.get((name or "").strip().lower())


def _is_builtin_field(fgid: str, key: str) -> bool:
    """Is this the custom field behind a built-in mirror line?

    Matched by GID, never by name. Priority renders from PRIORITY_FIELD_GID
    alone, so a project whose own "Priority" field has a different GID shows
    `none` in the mirror while Asana holds a value — pushing that by name would
    clear the real field on every task.
    """
    if key == "priority":
        return bool(PRIORITY_FIELD_GID) and fgid == PRIORITY_FIELD_GID
    if key == "looper_status":
        return bool(LOOPER_STATUS_FIELD_GID) and fgid == LOOPER_STATUS_FIELD_GID
    return False


def _managed_field_gids() -> set:
    """Fields this script owns. Never mirrored as generic lines, never pushed."""
    return {g for g in (SHARED_FIELD_GID, LAST_SYNCED_FIELD_GID) if g}


def _mirrorable_fields(t: dict) -> list:
    """The task's custom fields that get a generic mirror line, in Asana order."""
    out = []
    for cf in t.get("custom_fields", []):
        gid  = cf.get("gid")
        name = (cf.get("name") or "").strip()
        if not gid or not name or gid in _managed_field_gids():
            continue
        key = _mirror_key(name)
        if key in RESERVED_MIRROR_KEYS:
            # Priority and Looper Status have their own lines; a third-party
            # field colliding with a built-in key is a naming problem to fix in
            # Asana, and is called out once per run.
            if not _is_builtin_field(gid, key) and name not in _FIELD_WARNED:
                _FIELD_WARNED.add(name)
                log.warning(f"  Custom field '{name}' collides with the built-in mirror "
                            f"field '{key}' — not mirrored. Rename it in Asana.")
            continue
        out.append(cf)
    return out


def _custom_field_lines(t: dict) -> list:
    return [f"- **{(cf.get('name') or '').strip()}:** {_cf_mirror_value(cf)}"
            for cf in _mirrorable_fields(t)]


JUNK_PATTERNS  = re.compile(r"^- |😍|📰|\[Product Update\]", re.IGNORECASE)
PLAIN_CHECK    = re.compile(r"^Checked \d{4}-\d{2}-\d{2}\.$")
# "none" is written into the mirror by the --create-task path and by older
# mirror revisions. It means "no progress recorded", not a progress note, but
# it is not empty and does not match PLAIN_CHECK, so without this it counts as
# real text and every task carrying it looks like a duplicate to the guard below.
NO_PROGRESS    = re.compile(r"^\s*none\s*$", re.IGNORECASE)
GID_IN_PARENS  = re.compile(r'\((\d+)\)')
# Anchored to the start of a line: a mirror field is always a top-level bullet,
# and an unanchored match read bold-labelled prose inside a description as a
# field. See _split_description() for the other half of that fix.
FIELD_RE       = re.compile(r"^- \*\*(.+?):\*\* (.+)", re.M)

# --- Progress note rendering -------------------------------------------------
# FIELD_RE above is not DOTALL, so a Progress note is strictly ONE mirror line:
# a literal newline truncates it, and a continuation line starting "- **X:**"
# is misparsed as another field. Multi-line review notes are therefore encoded
# on that single line with BLOCK_SEP and expanded here at post time.
BLOCK_SEP      = "||"
# A leading @mark (or @me) marks a note as one Mark must act on. It does two
# things: embeds the documented rich-text mention of ASANA_USER_GID, and makes
# the caller add him as a collaborator before posting (see _ensure_follower).
#
# The collaborator add, followed by MENTION_FOLLOW_WAIT, is what makes the
# embedded mention count: posted sooner than 30 seconds after the add, Asana
# treats it as plain activity and it misses an inbox filtered to "Mentioned".
# See BSTD-878 and docs/utilities/asana-comments.md.
#
# Notes without the token post plain and stay silent — that is the whole
# signalling mechanism, so do not add the token unconditionally.
MENTION_RE     = re.compile(r"^\s*@(?:mark|me)\b[:,]?\s*", re.IGNORECASE)
# Longest plausible rendered mention prefix ("@Mark Bain Design " and the like).
MENTION_PREFIX_MAX = 64
# Anyone else is mentioned with a leading "@user:{gid}" token, one per person,
# after any @mark: "@user:123 @user:456 The site is up." Each becomes the same
# rich-text mention, and each person is added as a follower MENTION_FOLLOW_WAIT
# before a fresh post, exactly as for @mark. A profile URL pasted into the text
# does not work: through the API it stays a plain link.
# Leading only, so the posted comment still ends with the note's plain text and
# _comment_matches can recognise it.
USER_MENTION_RE = re.compile(r"^\s*@user:(\d+)\b[:,]?\s*")


def _strip_mentions(text: str) -> tuple:
    """Split a note's leading mention tokens off: (wants_mark, user_gids, rest)."""
    raw = (text or "").strip()
    wants_mark = bool(MENTION_RE.match(raw))
    raw = MENTION_RE.sub("", raw, count=1)
    gids = []
    while m := USER_MENTION_RE.match(raw):
        if m.group(1) not in gids:
            gids.append(m.group(1))
        raw = raw[m.end():]
    return wants_mark, gids, raw.strip()


def _render_progress(text: str) -> tuple:
    """Turn a one-line mirror Progress note into (html_text, wants_mention).

    Splits on BLOCK_SEP into lines, escapes the result for Asana's rich text,
    and prefixes an @-mention when the note opened with @mark. Returns
    (None, False) for an empty note.
    """
    if not (text or "").strip():
        return None, False
    wants_mention, user_gids, raw = _strip_mentions(text)
    lines = [seg.strip() for seg in raw.split(BLOCK_SEP)]
    lines = [l for l in lines if l]
    # The Where: block rides at the foot of the same comment, a blank line below
    # the summary, so the action reads first and the location stays out of it.
    lines = [x for i, l in enumerate(lines)
             for x in (["", l] if i and WHERE_RE.match(l) else [l])]
    # Asana rejects bare &, < and > in html_text with a 400, but it does NOT
    # decode the numeric entity Python emits for an apostrophe: escaping quotes
    # put a literal "&#x27;" in the comment (verified against SLT-001,
    # 2026-11-05). quote=False escapes & < > only; body text needs no more.
    body = "\n".join(html_escape(l, quote=False) for l in lines)
    body = _link_task_ids(body)
    if user_gids:
        body = " ".join(f'<a data-asana-gid="{g}"/>' for g in user_gids) + f" {body}"
    if wants_mention and USER_GID:
        body = f'<a data-asana-gid="{USER_GID}"/> {body}'
    return f"<body>{body}</body>", wants_mention


# A local task ID in a note ("see BSTD-856") becomes a link to that task, so
# Mark can jump to it from the comment. Only IDs that resolve through some
# registered project's asana-ids.json are linked; anything else stays text.
#
# data-asana-dynamic="false" keeps the ID as the visible link text. Without it
# Asana turns any link to a task, href or data-asana-gid alike, into a mention
# that shows the task's title and drops the ID (verified 2026-11-17 on SLT-001).
#
# The lookarounds keep IDs inside a branch name or path (feature/BSTD-878-x)
# and inside URLs as they are.
TASK_ID_IN_TEXT = re.compile(r"(?<![\w/=#.-])([A-Z][A-Z0-9]*(?:-[A-Z0-9]+)*-\d+)(?![\w/-])")
# How Asana renders a task link in a story's plain `text`: its URL, not the ID.
TASK_URL_IN_TEXT = re.compile(r"https://app\.asana\.com/0/0/(\d+)/f/?")
_LINK_MAPS = None   # (gid_to_lid, lid_to_gid), read once per run


def _link_maps() -> tuple:
    global _LINK_MAPS
    if _LINK_MAPS is None:
        _LINK_MAPS = _local_id_maps()
    return _LINK_MAPS


def _link_task_ids(body: str) -> str:
    """Wrap every resolvable local task ID in `body` (already escaped) in a task link."""
    lid_to_gid = _link_maps()[1]
    if not lid_to_gid:
        return body

    def link(m):
        gid = lid_to_gid.get(m.group(1))
        if not gid:
            return m.group(0)
        return f'<a data-asana-gid="{gid}" data-asana-dynamic="false">{m.group(1)}</a>'
    return TASK_ID_IN_TEXT.sub(link, body)


def _unlink_task_urls(text: str) -> str:
    """Turn the task URLs Asana stores for a linked ID back into the ID, for comparison."""
    gid_to_lid = _link_maps()[0]
    return TASK_URL_IN_TEXT.sub(lambda m: gid_to_lid.get(m.group(1), m.group(0)), text or "")


# Limits on a note that becomes an Asana comment. Set loose on purpose: these
# catch a wall of text, not a slightly long note. A note that trips one is NOT
# posted — the audit trail for a fix is not the review instructions for it, and
# posting it anyway puts Mark back where he started.
# The limits apply to the SUMMARY: the Where: block is split off first and
# posted as its own comment (split_location), so it never counts here.
NOTE_MAX_CHARS  = 500   # whole summary
BLOCK_MAX_CHARS = 150   # any one || block
NOTE_MAX_BLOCKS = 6     # Review + Check: + 3 checks + Gaps is 6
WHERE_MAX_CHARS = 300   # the separate location comment

# Mark reads the @mark summary to decide what to do; where the work lives is a
# separate, silent comment posted right under it. So a Where: block is pulled
# out of the note (split_location), and the rest of an @mark note may not carry
# a commit, branch, path or URL. Mark's call, 2026-11-17.
WHERE_RE    = re.compile(r"^where\s*:", re.IGNORECASE)
LOCATION_RE = re.compile(
    r"https?://\S+"                                            # URL
    r"|\b(?:feature|release|hotfix|bugfix|looper)/[\w.-]+"      # git-flow branch
    r"|(?<![\w/])(?:~|\.{1,2})?/[\w.-]+/[\w./-]*"               # absolute or ~/ path
    r"|\b[\w.-]+/[\w.-]+\.[A-Za-z]{1,5}\b"                     # relative file path
    r"|\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}\b"     # commit SHA
)
# A Where: block must name something Mark can open: a URL, path, branch, commit,
# file name, task ID, quoted title (a Gmail thread or draft), version or
# identifier. "Where: Harvest, Acme project" names a service, not a
# place, and sent Mark looking (EBIZG-088, 2026-11-18). Checked against the
# 38 Where: blocks in the mirrors on that date, all of which pass.
WHERE_REF_RE = re.compile(
    LOCATION_RE.pattern +
    r"|\b[\w-]+\.[A-Za-z][A-Za-z0-9]{1,4}\b"                    # file name or host
    r"|\b[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)*-\d+\b"                    # task ID
    r"|[\"'“‘][^\"'”’]{3,}[\"'”’]"  # quoted title
    r"|\b\w+/\w+"                                               # folder path
    r"|\b[a-z0-9]+_[a-z0-9_]+\b"                                 # identifier
    r"|\b\d+\.\d+(?:\.\d+)?\b"                                  # version or tag
    r"|#?\b\d{3,}\b"                                              # invoice, order or post number
)
# Asana stamps every comment, so a handover carries no date of its own.
DATED_HANDOVER_RE = re.compile(
    r"^(review|blocked|done|answer)\s*[(,:-]?\s*"
    r"(\d{4}-\d{2}-\d{2}|\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b)",
    re.IGNORECASE)
# A "Done" handover with open subtasks must say why each is not needed.
DONE_RE     = re.compile(r"^done\b", re.IGNORECASE)
SUBTASKS_RE = re.compile(r"^subtasks\s*:", re.IGNORECASE)
# Review, Blocked, Done and Answer notes are addressed to Mark by definition,
# so they carry the mention whether or not their author remembered the @mark
# token. Forgetting it posted PSK-022 and PSK-030 silently (2026-11-17): a
# finished decision task he never heard about. Answer is a bot's reply to a
# question he asked, which he is waiting for. Every other note posts silently.
HANDOVER_RE = re.compile(r"^(?:review|blocked|done|answer)\b", re.IGNORECASE)
# Review and Done hand the task back: it leaves the bot's queue for Mark's.
HAND_BACK_RE = re.compile(r"^(?:review|done)\b", re.IGNORECASE)
# The only labels a handover may carry. The opening one says where the task stands
# (Done: finished; Review: finished once Mark does one thing; Blocked: not finished,
# needs him), and the rest are the fixed blocks of docs/utilities/asana-comments.md.
# Anything else ("Changed:", "Not done:", "Tried:") is a made-up heading Mark has to
# decode, and was how a KF-WEB note left him unable to tell whether the task was done.
HANDOVER_LABELS = {"review", "blocked", "done", "answer", "check", "gaps", "subtasks", "where"}
LABEL_RE = re.compile(r"^([A-Z][A-Za-z]*(?: [A-Za-z]+){0,2})\s*:(?:\s|$)")


def split_location(text: str) -> tuple:
    """Split a note into (summary, where): the Where: block(s) become their own note.

    The summary keeps a leading @mark; the where note never carries one, so it
    posts silently. Either part may be "".
    """
    wants_mark, user_gids, body = _strip_mentions(text)
    segs = [s.strip() for s in body.split(BLOCK_SEP) if s.strip()]
    where = [s for s in segs if WHERE_RE.match(s)]
    rest  = [s for s in segs if not WHERE_RE.match(s)]
    summary = f" {BLOCK_SEP} ".join(rest)
    if summary and user_gids:
        summary = " ".join(f"@user:{g}" for g in user_gids) + " " + summary
    if summary and (wants_mark or HANDOVER_RE.match(_strip_mentions(summary)[2])):
        summary = "@mark " + summary
    return summary, f" {BLOCK_SEP} ".join(where)


def fold_location(text: str) -> str:
    """The note as ONE comment: the summary, then its Where: block(s) at the foot.

    Since 2026-11-25 the Where: block no longer posts as its own comment: Mark
    read a review note, then had to find the second comment to learn where the
    work was (BSTD task "Open every review request comment with a one-line
    action"). The summary still may not name a location; only the foot does.
    """
    summary, where = split_location(text)
    if summary and where:
        return f"{summary} {BLOCK_SEP} {where}"
    return summary or where


# The "Waiting on Mark" tag is retired (BSTD-954, Mark's decision of
# 2026-12-16). Notes no longer add it and --complete-task no longer refuses it.
# sweep_action_markers() takes it off every task still carrying it, so it dies
# out at the first full sync. The tag helpers remain for that sweep and for the
# looper runner, which clears it when Mark answers.
ACTION_TAG_NAME = os.getenv("ASANA_ACTION_TAG_NAME", "Waiting on Mark")
_ACTION_TAG = None


def action_tag_gid(create: bool = True) -> str:
    """GID of the "Waiting on Mark" tag: ASANA_ACTION_TAG_GID, else found by
    name in the workspace, else created there. "" when it can't be had."""
    global _ACTION_TAG
    if _ACTION_TAG is not None:
        return _ACTION_TAG
    gid = os.getenv("ASANA_ACTION_TAG_GID", "")
    if not gid and WORKSPACE_GID:
        try:
            params = {"opt_fields": "name", "limit": 100}
            while True:
                resp = _get(f"/workspaces/{WORKSPACE_GID}/tags", params)
                hit = next((t for t in resp.get("data") or []
                            if (t.get("name") or "").strip().lower() == ACTION_TAG_NAME.lower()), None)
                if hit:
                    gid = hit["gid"]
                    break
                nxt = (resp.get("next_page") or {}).get("offset")
                if not nxt:
                    break
                params["offset"] = nxt
            if not gid and create:
                gid = _post(f"/workspaces/{WORKSPACE_GID}/tags",
                            {"data": {"name": ACTION_TAG_NAME, "color": "light-orange"}})["data"]["gid"]
                log.info(f"  Created the '{ACTION_TAG_NAME}' tag ({gid})")
        except Exception as e:
            log.warning(f"  Could not find or create the '{ACTION_TAG_NAME}' tag ({e})")
            gid = ""
    _ACTION_TAG = gid
    return gid


def clear_action_pending(task_gid: str) -> None:
    """Take "Waiting on Mark" off one task now that he has answered, rather than at
    the next full sync. Never raises."""
    tag = action_tag_gid(create=False)
    if not tag:
        return
    try:
        _post(f"/tasks/{task_gid}/removeTag", {"data": {"tag": tag}})
    except Exception as e:
        log.warning(f"    Could not take '{ACTION_TAG_NAME}' off {task_gid} ({e})")


def sweep_action_markers(dry_run=False) -> int:
    """Take the retired "Waiting on Mark" tag off every task still carrying it.
    Runs at the start of every full sync. Returns how many were cleared."""
    tag = action_tag_gid(create=False)
    if not tag:
        return 0
    cleared = 0
    try:
        tasks, params = [], {"opt_fields": "name", "limit": 100}
        while True:
            resp = _get(f"/tags/{tag}/tasks", params)
            tasks += resp.get("data") or []
            nxt = (resp.get("next_page") or {}).get("offset")
            if not nxt:
                break
            params["offset"] = nxt
    except Exception as e:
        log.warning(f"  Could not list '{ACTION_TAG_NAME}' tasks ({e})")
        return 0
    for t in tasks:
        try:
            if dry_run:
                log.info(f"  [DRY-RUN] Would clear '{ACTION_TAG_NAME}' on {t['gid']}")
            else:
                _post(f"/tasks/{t['gid']}/removeTag", {"data": {"tag": tag}})
                log.info(f"  Cleared '{ACTION_TAG_NAME}' on {t.get('name', t['gid'])!r}")
            cleared += 1
        except Exception as e:
            log.warning(f"  Could not check '{ACTION_TAG_NAME}' on {t.get('gid')} ({e})")
    return cleared


# Completing a task (--complete-task, since 2026-11-25). Mark's rule: Claude may
# tick a task off when it is low impact (studio tooling, docs, Asana or client
# housekeeping: nothing outside the studio sees it, easy to undo, not a
# decision). The judgement is the caller's; these checks refuse the cases a
# script can see. A "Waiting on Mark" tag no longer blocks it (BSTD-954). Every completion leaves a silent
# comment giving the reason, so it is on the record and --reopen-task undoes it.
COMPLETE_NOTE = "Ticked off: {reason}"
REOPEN_NOTE   = "Reopened: {reason}"


def completion_blockers(task: dict, open_subtasks: list) -> list:
    """Why this task may not be ticked off by a bot, [] when it may."""
    out = []
    if task.get("completed"):
        out.append("it is already completed")
    if open_subtasks:
        out.append(f"{len(open_subtasks)} subtask(s) are open "
                   f"({', '.join(repr(n) for n in open_subtasks[:3])})")
    return out


def delete_comment(story_gid: str, dry_run=False) -> None:
    """Delete one of bainbot's own comments. Raises ValueError when the story is
    not a comment or was written by somebody else: Asana lets only the author
    delete a comment, and a human's comment is never ours to remove."""
    story = _get(f"/stories/{story_gid}",
                 {"opt_fields": "resource_subtype,created_by.gid,created_by.name,text,target.gid"})["data"]
    if story.get("resource_subtype") != "comment_added":
        raise ValueError(f"story {story_gid} is not a comment ({story.get('resource_subtype')})")
    author = story.get("created_by") or {}
    if not BAINBOT_GID or author.get("gid") != BAINBOT_GID:
        raise ValueError(f"comment {story_gid} was written by {author.get('name') or 'someone else'}, "
                         "not bainbot; remove it in Asana")
    first = ((story.get("text") or "").strip().splitlines() or [""])[0][:80]
    task_gid = (story.get("target") or {}).get("gid", "?")
    if dry_run:
        log.info(f"  [DRY-RUN] Would delete comment {story_gid} on task {task_gid}: {first!r}")
        return
    _delete(f"/stories/{story_gid}")
    log.info(f"  Deleted comment {story_gid} on task {task_gid}: {first!r}")


def complete_task(task_gid: str, reason: str, dry_run=False) -> None:
    """Tick a task off with a silent comment giving the reason. Raises ValueError
    when it may not be (see completion_blockers) or the reason is missing."""
    reason = (reason or "").strip()
    if not reason:
        raise ValueError("--reason is required: say in one line why the task is done")
    note = COMPLETE_NOTE.format(reason=reason)
    bad = validate_progress_note(note)
    if bad:
        raise ValueError(bad)
    task = _get(f"/tasks/{task_gid}", {"opt_fields": "name,completed"})["data"]
    blockers = completion_blockers(task, open_subtask_names(task_gid))
    if blockers:
        raise ValueError("; ".join(blockers))
    if dry_run:
        log.info(f"  [DRY-RUN] Would complete {task.get('name')!r} with the note {note!r}")
        return
    _put(f"/tasks/{task_gid}", {"data": {"completed": True}})
    leave_progress_comment(task_gid, note)
    log.info(f"  Completed {task.get('name')!r}: {reason}")
    mirror_status_change(task_gid, section="DONE")


def reopen_task(task_gid: str, reason: str, dry_run=False) -> None:
    """Undo a completion, with a silent comment giving the reason."""
    reason = (reason or "").strip()
    if not reason:
        raise ValueError("--reason is required: say in one line why it is reopened")
    task = _get(f"/tasks/{task_gid}", {"opt_fields": "name,completed"})["data"]
    if not task.get("completed"):
        raise ValueError("it is not completed")
    if dry_run:
        log.info(f"  [DRY-RUN] Would reopen {task.get('name')!r}")
        return
    _put(f"/tasks/{task_gid}", {"data": {"completed": False}})
    leave_progress_comment(task_gid, REOPEN_NOTE.format(reason=reason))
    log.info(f"  Reopened {task.get('name')!r}: {reason}")
    mirror_status_change(task_gid)


def set_mirror_section(text: str, gid: str, section: str) -> str:
    """The mirror text with one task's Section line set. Unchanged if absent."""
    m = re.search(rf"^- \*\*Asana ID:\*\* {re.escape(gid)}\s*$", text, re.MULTILINE)
    if not m:
        return text
    end = text.find("\n### ", m.end())
    end = len(text) if end == -1 else end
    block = re.sub(r"^- \*\*Section:\*\* .*$", f"- **Section:** {section}",
                   text[m.end():end], count=1, flags=re.MULTILINE)
    return text[:m.end()] + block + text[end:]


def mirror_status_change(task_gid: str, section: str = "", projects: list = None) -> list:
    """After --complete-task or --reopen-task, bring every local mirror of the
    task into line with Asana (BSTD-981). Each project's next sync is made to
    pull the task (its last-sync stamp is dropped), and on completion the
    mirror's Section line, and its snapshot, read DONE at once, so a mirror
    edit pending elsewhere on the task cannot carry the old section back.
    Never raises: the task is already changed in Asana. Returns the prefixes."""
    try:
        if projects is None:
            projects = discover_projects(quiet=True)
    except Exception:
        projects = []
    done = []
    for p in projects:
        try:
            state = load_ids(p)
            if task_gid not in state.get("tasks", {}):
                continue
            state.get("last_sync_times", {}).pop(task_gid, None)
            if section:
                snap = state.get("mirror_snapshot", {}).get(task_gid)
                if snap is not None and "section" in snap:
                    snap["section"] = section
                if p.mirror_file.exists():
                    text = p.mirror_file.read_text()
                    new = set_mirror_section(text, task_gid, section)
                    if new != text:
                        p.mirror_file.write_text(new)
            save_ids(p, state)
            done.append(p.prefix)
        except Exception as e:
            log.warning(f"  [{p.prefix}] Could not update the mirror for {task_gid}: {e}")
    return done


def hand_back(task_gid: str, summary: str, task: dict = None, dry_run=False) -> bool:
    """Reassign a bot task to Mark when a Review or Done note goes out on it.

    Only a task assigned to the bot moves: one already with Mark, or with
    anyone else, is left alone. `task`, when given, is the in-memory task the
    mirror is rebuilt from later this run; it is updated so the next sync does
    not push the bot back as assignee. Never raises: the note is already
    posted, and a failed reassignment must not cost it.
    """
    # Off since 2026-11-25 (Mark): a bot keeps its own task and asks him with an
    # @mark comment, so his reply on the task wakes it. Handing the task to him
    # made his replies wake nothing and filled his Recently assigned list.
    # BOT_HAND_BACK=1 in studio/.env restores the old behaviour.
    if os.getenv("BOT_HAND_BACK") != "1":
        return False
    if not USER_GID or not BAINBOT_GID:
        return False
    if not HAND_BACK_RE.match(_progress_plain(summary)):
        return False
    try:
        if task is not None:
            assignee = task.get("assignee") or {}
        else:
            data = _get(f"/tasks/{task_gid}", {"opt_fields": "assignee.gid"})["data"]
            assignee = data.get("assignee") or {}
        if assignee.get("gid") != BAINBOT_GID:
            return False
        if dry_run:
            log.info(f"    [DRY-RUN] Would reassign {task_gid} to Mark")
            return True
        resp = _put(f"/tasks/{task_gid}", {"data": {"assignee": USER_GID}})
    except Exception as e:
        log.warning(f"    Posted the note on {task_gid} but could not reassign it to Mark ({e})")
        return False
    name = (((resp or {}).get("data") or {}).get("assignee") or {}).get("name") or "Mark"
    if task is not None:
        task["assignee"] = {"gid": USER_GID, "name": name}
    log.info(f"    Reassigned {task_gid} to {name}")
    return True


def validate_where_note(text: str) -> str:
    plain = _progress_plain(text)
    if len(plain) > WHERE_MAX_CHARS:
        return (f"the Where: comment runs to {len(plain)} chars, over the "
                f"{WHERE_MAX_CHARS}-char limit: name the branch, commit and path, nothing else")
    if not WHERE_REF_RE.search(WHERE_RE.sub("", plain, count=1)):
        return (f"the Where: block names no place Mark can open ({plain[:60]!r}): give the "
                f"URL, path, branch, commit, file, task ID or quoted thread or draft title")
    return ""


def validate_done_subtasks(text: str, open_subtasks: list) -> str:
    """Why a "Done" note may not go out while subtasks are open, or ""."""
    plain = _progress_plain(text)
    if not open_subtasks or not DONE_RE.match(plain):
        return ""
    if any(SUBTASKS_RE.match(b) for b in plain.split("\n")):
        return ""
    names = ", ".join(repr(n) for n in open_subtasks[:5])
    return (f"it says Done but {len(open_subtasks)} subtask(s) are open ({names}). "
            f"Add a 'Subtasks:' block saying, for each, that it is done and Mark can "
            f"tick it, or why it is not required")


def open_subtask_names(task_gid: str) -> list:
    """Names of a task's incomplete subtasks; [] when it has none or the call fails."""
    try:
        data = _get(f"/tasks/{task_gid}/subtasks",
                    {"opt_fields": "name,completed"}).get("data") or []
    except Exception as e:
        log.warning(f"    Could not read subtasks of {task_gid} ({e})")
        return []
    return [s.get("name") or "?" for s in data if not s.get("completed")]


def validate_progress_note(text: str) -> str:
    """Why this note may not be posted as a comment, or "" when it is fine.

    Only genuine walls of text are rejected. A note under every limit passes
    whatever its shape, so notes written by tools with their own formats
    (studio-delivery-gate, feature, end-session) keep working.
    """
    summary, where = split_location(text)
    plain = _progress_plain(summary)
    if where and (bad := validate_where_note(where)):
        return bad
    if not plain:
        return ""
    if PLAIN_CHECK.match(plain):      # "Checked {date}." — a heartbeat, not a note
        return ""
    blocks = plain.split("\n")
    if m := DATED_HANDOVER_RE.match(plain):
        return (f"the note is dated ({m.group(0)!r}): Asana stamps every comment, so "
                f"write '{m.group(1).capitalize()}:' with no date")
    if MENTION_RE.match(summary):
        loc = next((m for m in map(LOCATION_RE.search, blocks) if m), None)
        if loc:
            return (f"the summary names a location ({loc.group(0)!r}) — branches, commits, "
                    f"paths and URLs go in the Where: block, which posts as its own comment")
    if HANDOVER_RE.match(MENTION_RE.sub("", plain, count=1)):
        for b in blocks:
            m = LABEL_RE.match(MENTION_RE.sub("", b, count=1))
            if m and m.group(1).lower() not in HANDOVER_LABELS:
                return (f"the note has a {m.group(1)!r}: block. A handover uses only "
                        f"Review/Blocked/Done, Check, Gaps, Subtasks and Where: say what "
                        f"changed as a plain line, and put work left undone under Gaps:")
    if len(plain) > NOTE_MAX_CHARS:
        return (f"{len(plain)} chars exceeds the {NOTE_MAX_CHARS}-char limit — "
                f"the reasoning belongs in the commit message, not the comment")
    if len(blocks) > NOTE_MAX_BLOCKS:
        return (f"{len(blocks)} blocks exceeds the {NOTE_MAX_BLOCKS}-block limit "
                f"(max 5 Check items)")
    worst = max(blocks, key=len)
    if len(worst) > BLOCK_MAX_CHARS:
        return (f"a block runs to {len(worst)} chars, over the {BLOCK_MAX_CHARS}-char "
                f"limit — one line each: {worst[:60]!r}...")
    return ""


# Limit on a task description (Asana's `notes`) written through this script.
# Loose on purpose, like the comment limits above: the median studio
# description is ~500 chars, while the walls of text this exists to stop ran
# 2,000-3,500. A description says what the task is, what done looks like and
# where the work is. How the problem arose, what was ruled out and the session
# narrative belong in a commit message or a comment.
#
# Only descriptions written through this script are checked. Tasks that arrive
# by Asana's own email intake never pass through here, so a forwarded alert or
# vendor email is unaffected however long it is.
DESCRIPTION_MAX_CHARS = 1200


def validate_task_description(text: str) -> str:
    """Why this description may not be written, or "" when it is fine."""
    body = (text or "").strip()
    if len(body) <= DESCRIPTION_MAX_CHARS:
        return ""
    return (f"description is {len(body)} chars, over the {DESCRIPTION_MAX_CHARS}-char limit. "
            f"State what the task is, what done looks like and where the work is. The "
            f"history, the alternatives and the session narrative belong in a commit "
            f"message or a comment.")


# A title is the task itself, as a plain sentence (ADR 022, 2026-11-25
# addendum). "sync.py: give a fresh Local ID…", "Theme review: build the gate"
# in the Theme Review project, "Question: …": every row of a narrow list then
# starts with the same words and none can be told apart at a glance. Grouping
# belongs in Asana's own links (project, section, tag, field, dependency,
# parent), never in title text. Only titles written through this script are
# checked; Mark's own tasks and email intake never pass through here.
#
# A label is a short run before ": " (a colon then a space, so "10:30" and
# "https://" pass), or a leading "[...]" tag.
TITLE_PREFIX_RE = re.compile(r"^\s*(?:\[[^\]\n]{1,40}\]\s|[^:\n]{1,40}:\s)")


def validate_task_title(name: str) -> str:
    """Why this task title may not be written, or "" when it is fine."""
    m = TITLE_PREFIX_RE.match(name or "")
    if not m:
        return ""
    return (f"title opens with the label {m.group(0).strip()!r}. A title is the task "
            f"itself, as a plain sentence: drop the prefix, and if the tool, page or "
            f"section matters, say it inside the sentence. Group tasks with the "
            f"project, a section, a tag, a field, a dependency or a parent instead.")


def _progress_plain(text: str) -> str:
    """The mention-stripped, BLOCK_SEP-expanded plain text of a Progress note.

    This is what Asana stores as a story's `text` once html_text is posted, so
    it is the form to compare against when checking for a duplicate.
    """
    raw = _strip_mentions(text)[2]
    return "\n".join(seg.strip() for seg in raw.split(BLOCK_SEP) if seg.strip())


def _normalise_comment(text: str) -> str:
    """Whitespace-collapsed form of a comment body, for comparison."""
    return re.sub(r"\s+", " ", (text or "")).strip()


def _comment_matches(story_text: str, want_plain: str, mentions: int = 1) -> bool:
    """Is `story_text` the comment that `want_plain` would produce?

    Asana renders the embedded mention in a story's plain `text` as a bare URL -
    the anchor's href - never as the display name, so a posted comment never
    again equals the mirror text that produced it. The href is a link to the
    user's task list on the API path and to their profile on the web-UI path;
    either way `text` holds a URL, while the display name survives only as the
    anchor's inner text in `html_text`. Verified both ways 2026-11-07.

    The mention is only ever a prefix, and trying to strip it by pattern ate
    real words after the name, so compare by suffix instead: no name parsing,
    and a note posted without a mention still matches exactly.
    """
    want = _normalise_comment(_unlink_task_urls(want_plain))
    if not want:
        return False
    # A linked task ID comes back as the task's URL; map it back to the ID.
    have = _normalise_comment(_unlink_task_urls(story_text))
    if not have.endswith(want):
        return False
    # Only a rendered mention may precede the body. Without this cap, a short
    # new note that happens to be the tail of an older, longer comment would
    # read as a duplicate and never get posted.
    return len(have) - len(want) <= MENTION_PREFIX_MAX * max(1, mentions)


def _mention_count(note: str) -> int:
    """How many rendered mentions a note's comment opens with."""
    wants_mark, gids, _ = _strip_mentions(note)
    return int(wants_mark) + len(gids)


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

SANDBOX_HINT = ("In a bot session this means the command ran inside the sandbox, where Asana is out of "
                "reach. Run the sync.py command again by itself, joined to nothing else.")


def _setup_logging() -> logging.Logger:
    logger = logging.getLogger("sync")
    logger.setLevel(logging.DEBUG)

    ch = logging.StreamHandler(sys.stdout)
    ch.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(ch)

    # SYNC_LOG redirects the file log; the test suite points it at a temp file.
    try:
        fh = RotatingFileHandler(
            os.getenv("SYNC_LOG") or STUDIO_DIR / "sync.log",
            maxBytes=5 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
    except OSError as e:
        # A bot session that joins this command to another runs it inside its
        # sandbox, where the log is read-only. The traceback read as a broken
        # script, and the session gave up on its task.
        print(f"sync.py: no file log ({e}).\n{SANDBOX_HINT}", file=sys.stderr)
        return logger
    fh.setFormatter(logging.Formatter(
        "%(asctime)s %(levelname)-5s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    ))
    logger.addHandler(fh)

    return logger

log = _setup_logging()


# ---------------------------------------------------------------------------
# Project config
# ---------------------------------------------------------------------------

@dataclass
class ProjectConfig:
    name:   str
    root:   Path
    gid:    str
    prefix: str
    preserve_foreign_ids: bool = False  # True for aggregator projects (e.g. Studio Looper)

    @property
    def mirror_file(self): return self.root / "asana-mirror.md"

    @property
    def ids_file(self): return self.root / "asana-ids.json"

    @property
    def claude_dir(self): return self.root / ".claude"


PROJECTS_FILE = STUDIO_DIR / "projects.json"

# Project identity resolver (ADR 021). Imported defensively: sync.py is the
# studio's single Asana entry point and must not fail to start because the
# resolver is missing on an older checkout.
try:
    import registry as _registry
except ImportError:  # pragma: no cover - only on a checkout without it
    _registry = None


def load_projects_registry() -> list:
    """Load projects.json, migrating flat path arrays to object format."""
    if not PROJECTS_FILE.exists():
        return []
    try:
        data = json.loads(PROJECTS_FILE.read_text())
    except Exception as e:
        log.error(f"Could not parse {PROJECTS_FILE}: {e}")
        return []
    # Migrate flat list of strings → list of {path, status} objects
    migrated = False
    result = []
    for entry in data:
        if isinstance(entry, str):
            result.append({"path": entry, "status": "active"})
            migrated = True
        else:
            result.append(entry)
    if migrated:
        PROJECTS_FILE.write_text(json.dumps(result, indent=2) + "\n")
        log.info("projects.json migrated to object format")
    return result


def discover_projects(filter_prefix=None, include_inactive=False, quiet=False) -> list:
    registry = load_projects_registry()
    if not registry:
        log.error(f"No projects.json found at {PROJECTS_FILE}. Copy projects.example.json to get started.")
        return []

    projects = []
    seen_gids = set()

    for entry in registry:
        raw    = entry["path"]
        status = entry.get("status", "active")
        # Skip paused and archived projects unless explicitly filtered by prefix
        if status in ("paused", "archived") and not filter_prefix and not include_inactive:
            continue
        root = Path(raw).expanduser()
        if not root.exists():
            if not quiet:
                log.warning(f"  Skipping {raw} — path not found; remove it from projects.json")
            continue
        claude_md = root / "CLAUDE.md"
        if not claude_md.exists():
            if not quiet:
                log.warning(f"  Skipping {raw} — no CLAUDE.md found")
            continue

        try:
            text = claude_md.read_text(errors="replace")
        except OSError as e:
            if not quiet:
                log.warning(f"  Skipping {raw} — could not read CLAUDE.md: {e}")
            continue

        gid_m    = re.search(r"ASANA_PROJECT_GID:\s*(\S+)", text)
        prefix_m = re.search(r"ASANA_TASK_PREFIX:\s*(\S+)", text)

        # The registry wins. A project inside this public repo (this repo, the
        # looper, the looper test) must not carry its own GID in a tracked
        # CLAUDE.md, so the registry is the only place it can come from. A
        # client project's CLAUDE.md lives in that client's own private repo, so
        # reading it stays fine and is the fallback. See ADR 021 and BSTD-875.
        reg_entry = _registry.by_path(root) if _registry else None
        reg_gid    = (reg_entry or {}).get("gid") or ""
        reg_prefix = (reg_entry or {}).get("prefix") or ""

        if not reg_gid and not gid_m:
            if not quiet:
                log.warning(
                    f"  Skipping {raw} — no GID in the registry and none in CLAUDE.md")
            continue

        gid    = reg_gid or gid_m.group(1)
        prefix = reg_prefix or (prefix_m.group(1) if prefix_m else root.name.upper()[:4])

        if gid in seen_gids or prefix in SKIP_PREFIXES:
            continue
        if filter_prefix and prefix != filter_prefix:
            continue

        name_m = re.search(r"ASANA_PROJECT_NAME:\s*(.+)", text)
        name   = (reg_entry or {}).get("name") or (
            name_m.group(1).strip() if name_m else
            root.name.replace("_", " ").replace("-", " ").title()
        )

        preserve_m = re.search(r"PRESERVE_FOREIGN_IDS:\s*(\S+)", text)
        preserve_foreign = bool(preserve_m and preserve_m.group(1).lower() == "true")

        projects.append(ProjectConfig(name=name, root=root, gid=gid, prefix=prefix,
                                      preserve_foreign_ids=preserve_foreign))
        seen_gids.add(gid)

    return projects


def prefix_owners() -> dict:
    """Map each ID prefix to the Asana project that owns it.

    Includes paused and archived projects (they still own their IDs). Aggregators
    (PRESERVE_FOREIGN_IDS, e.g. Studio Looper) are left out, so tasks created there
    still re-home into the real project they're added to.
    """
    return {p.prefix: p.gid for p in discover_projects(include_inactive=True, quiet=True)
            if not p.preserve_foreign_ids}


# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------

def _h():
    if _scaffold_mode and ASANA_USER_PAT:
        return {"Authorization": f"Bearer {ASANA_USER_PAT}", "Accept": "application/json"}
    return {"Authorization": f"Bearer {ASANA_PAT}", "Accept": "application/json"}

def _check(r):
    """raise_for_status, but with Asana's error message appended so the log says why (a bare 400/403 doesn't)."""
    try:
        r.raise_for_status()
    except requests.HTTPError as e:
        try:
            detail = "; ".join(x.get("message", "") for x in r.json().get("errors", []))
        except ValueError:
            detail = r.text[:200]
        if detail:
            raise requests.HTTPError(f"{e} | Asana: {detail}", response=r) from e
        raise

def _get(path, params=None):
    r = requests.get(f"{BASE_URL}{path}", headers=_h(), params=params, timeout=15)
    _check(r)
    return r.json()

def _post(path, payload):
    r = requests.post(f"{BASE_URL}{path}", headers=_h(), json=payload, timeout=15)
    _check(r)
    return r.json()

def _put(path, payload):
    r = requests.put(f"{BASE_URL}{path}", headers=_h(), json=payload, timeout=15)
    _check(r)
    return r.json()

def _delete(path):
    r = requests.delete(f"{BASE_URL}{path}", headers=_h(), timeout=15)
    _check(r)

def _wait_for_job(job_gid, interval=5, timeout=300):
    """Poll GET /jobs/{job_gid} until succeeded. Returns the new_project dict."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        result = _get(f"/jobs/{job_gid}")
        status = result["data"]["status"]
        if status == "succeeded":
            return result["data"]["new_project"]
        if status == "failed":
            raise RuntimeError(f"Asana job {job_gid} failed")
        time.sleep(interval)
    raise TimeoutError(f"Asana job {job_gid} timed out after {timeout}s")


# ---------------------------------------------------------------------------
# Local ID state
# ---------------------------------------------------------------------------

def load_ids(proj: ProjectConfig) -> dict:
    if proj.ids_file.exists():
        data = json.loads(proj.ids_file.read_text())
        data.setdefault("last_synced_field_gid", None)
        return data
    return {"custom_field_gid": None, "last_synced_field_gid": None, "tasks": {}, "next_seq": 1, "posted_progress": {}}


def save_ids(proj: ProjectConfig, state: dict, dry_run=False):
    if dry_run:
        return
    proj.claude_dir.mkdir(exist_ok=True)
    proj.ids_file.write_text(json.dumps(state, indent=2))


def _next_lid(state: dict, prefix: str) -> str:
    lid = f"{prefix}-{state['next_seq']:03d}"
    state["next_seq"] += 1
    return lid


# ---------------------------------------------------------------------------
# Custom field
# ---------------------------------------------------------------------------

SHARED_FIELD_GID       = os.getenv("ASANA_LOCAL_ID_FIELD_GID", "")
LAST_SYNCED_FIELD_GID  = os.getenv("ASANA_LAST_SYNCED_FIELD_GID", "")


def _create_and_attach_field(proj: ProjectConfig, field_name: str, env_var: str) -> str:
    log.info(f"  Creating '{field_name}' custom field in workspace...")
    resp = _post("/custom_fields", {"data": {
        "name": field_name,
        "resource_subtype": "text",
        "workspace": WORKSPACE_GID,
    }})
    field_gid = resp["data"]["gid"]
    log.info(f"  Created {field_gid} — add {env_var}={field_gid} to .env to reuse across projects")
    try:
        _post(f"/projects/{proj.gid}/addCustomFieldSetting", {"data": {
            "custom_field": field_gid, "is_important": True,
        }})
    except Exception as e:
        err = str(e).lower()
        if "already" not in err and "403" not in err and "forbidden" not in err:
            log.warning(f"  Could not attach '{field_name}' field: {e}")
    return field_gid


def setup_project_fields(proj: ProjectConfig, dry_run=False):
    log.info(f"\n[{proj.prefix}] {proj.name} — field setup")
    log.info(f"  Path: {proj.root}")
    state = load_ids(proj)
    proj.claude_dir.mkdir(exist_ok=True)

    fields = [
        ("custom_field_gid",      "Local ID",    SHARED_FIELD_GID,       "ASANA_LOCAL_ID_FIELD_GID"),
        ("last_synced_field_gid", "Last Synced", LAST_SYNCED_FIELD_GID,  "ASANA_LAST_SYNCED_FIELD_GID"),
    ]
    for state_key, name, env_gid, env_var in fields:
        if state.get(state_key):
            log.info(f"  {name}: already set ({state[state_key]})")
            continue
        if dry_run:
            log.info(f"  [DRY-RUN] Would create/attach '{name}' field")
            continue
        if env_gid:
            log.info(f"  {name}: attaching from env ({env_gid})...")
            try:
                _post(f"/projects/{proj.gid}/addCustomFieldSetting", {"data": {
                    "custom_field": env_gid, "is_important": True,
                }})
                log.info(f"  {name}: attached {env_gid}")
            except Exception as e:
                err = str(e).lower()
                if "already" in err or "403" in err or "forbidden" in err:
                    log.info(f"  {name}: {env_gid} already attached")
                else:
                    log.warning(f"  {name}: could not attach {env_gid}: {e}")
            state[state_key] = env_gid
        else:
            state[state_key] = _create_and_attach_field(proj, name, env_var)

    save_ids(proj, state, dry_run)
    if not dry_run:
        log.info(f"  Saved → {proj.ids_file}")


def ensure_custom_field(proj: ProjectConfig, state: dict, dry_run=False) -> str:
    gid = state.get("custom_field_gid") or ""
    if not gid and not dry_run:
        log.warning(f"  [{proj.prefix}] Local ID field not configured — run: python3 sync.py --setup --project {proj.prefix}")
    return gid


def ensure_last_synced_field(proj: ProjectConfig, state: dict) -> str:
    gid = state.get("last_synced_field_gid") or ""
    if not gid:
        log.warning(f"  [{proj.prefix}] Last Synced field not configured — run: python3 sync.py --setup --project {proj.prefix}")
    return gid


# ---------------------------------------------------------------------------
# Task fetching
# ---------------------------------------------------------------------------

TASK_OPT_FIELDS = (
    "gid,name,notes,due_on,due_at,start_on,completed,created_at,modified_at,permalink_url,"
    "assignee.gid,assignee.name,assignee_status,"
    "custom_fields.gid,custom_fields.name,custom_fields.type,custom_fields.resource_subtype,"
    "custom_fields.text_value,custom_fields.number_value,custom_fields.date_value,"
    "custom_fields.display_value,"
    "custom_fields.enum_value.name,custom_fields.enum_value.gid,"
    "custom_fields.enum_options.gid,custom_fields.enum_options.name,"
    "custom_fields.multi_enum_values.gid,custom_fields.multi_enum_values.name,"
    "memberships.section.name,memberships.section.gid,memberships.project.gid,"
    "tags.gid,tags.name,"
    "followers.gid,followers.name,"
    "dependencies.gid,dependencies.name,"
    "dependents.gid,dependents.name"
)


def fetch_tasks(proj: ProjectConfig, field_gid: str) -> list:
    log.info(f"  [{proj.prefix}] Fetching tasks from Asana...")
    thirty_days_ago = (date.today() - timedelta(days=30)).isoformat()
    params = {
        "completed_since": thirty_days_ago,
        "opt_fields": TASK_OPT_FIELDS,
        "limit": 100,
    }
    # Follow next_page. A single page holds at most `limit` tasks, so a project
    # over 100 tasks used to sync only the first 100: the mirror then lost
    # whichever tasks fell past the cut ("N removed" every run, NORE 2026-09)
    # and nothing beyond it could be pushed or pulled.
    data, offset, pages = [], None, 0
    while pages < TASK_MAX_PAGES:
        if offset:
            params["offset"] = offset
        page = _get(f"/projects/{proj.gid}/tasks", params)
        data.extend(page.get("data") or [])
        pages += 1
        offset = (page.get("next_page") or {}).get("offset")
        if not offset:
            break
    else:
        log.warning(f"  [{proj.prefix}] Stopped at {TASK_MAX_PAGES} pages of tasks; "
                    "the project may have more")
    tasks = [t for t in data if not _is_junk(t)]
    for t in tasks:
        _annotate_task(t, proj, field_gid)
    return tasks


def _annotate_task(t: dict, proj: ProjectConfig, field_gid: str) -> dict:
    """Add the underscore keys the mirror is built from: they depend on the project."""
    t["_local_id"] = None
    t["_section"]  = None
    t["_section_gid"] = None
    t["_priority"] = None
    t["_looper_status"] = None
    for cf in t.get("custom_fields", []):
        if cf.get("gid") == field_gid:
            t["_local_id"] = cf.get("text_value") or None
        if cf.get("gid") == PRIORITY_FIELD_GID:
            t["_priority"] = (cf.get("enum_value") or {}).get("name") or None
        if LOOPER_STATUS_FIELD_GID and cf.get("gid") == LOOPER_STATUS_FIELD_GID:
            t["_looper_status"] = (cf.get("enum_value") or {}).get("name") or None
    for m in t.get("memberships", []):
        if (m.get("project") or {}).get("gid") == proj.gid:
            sec = m.get("section") or {}
            t["_section"]     = sec.get("name")
            t["_section_gid"] = sec.get("gid")
            break
    return t


def _in_project(t: dict, proj: ProjectConfig) -> bool:
    return any((m.get("project") or {}).get("gid") == proj.gid for m in t.get("memberships") or [])


def fetch_chosen_tasks(proj: ProjectConfig, field_gid: str, gids: list) -> list:
    """The named tasks in the shape fetch_tasks returns, one read each."""
    tasks = []
    for gid in gids:
        t = _get(f"/tasks/{gid}", {"opt_fields": TASK_OPT_FIELDS})["data"]
        if not _in_project(t, proj):
            raise ValueError(f"task {gid} is not in {proj.prefix}")
        tasks.append(_annotate_task(t, proj, field_gid))
    return tasks


def fetch_sections(proj: ProjectConfig) -> dict:
    data = _get(f"/projects/{proj.gid}/sections")["data"]
    return {s["name"]: s["gid"] for s in data}


TASK_MAX_PAGES     = 50    # safety cap (5000 tasks)
COMMENT_PAGE_LIMIT = 100   # stories per page
COMMENT_MAX_PAGES  = 25    # safety cap (2500 stories)
COMMENT_KEEP       = 10    # most recent human comments kept in the mirror


def fetch_stories(task_gid: str) -> list:
    """Return every story on a task, paging to the end.

    Asana returns stories oldest-first and offers no reverse ordering, so a single
    page only ever shows the *oldest* stories. Long-lived tasks accumulate bot
    activity stories that push recent human comments off page 1 entirely — the
    mirror then shows months-old comments and the looper's duplicate-work guard
    concludes a re-queued task has "no new instructions".
    """
    data, offset, pages = [], None, 0
    while pages < COMMENT_MAX_PAGES:
        params = {
            "opt_fields": "created_at,created_by.gid,created_by.name,text,resource_subtype",
            "limit": COMMENT_PAGE_LIMIT,
        }
        if offset:
            params["offset"] = offset
        try:
            page = _get(f"/tasks/{task_gid}/stories", params)
        except Exception:
            break
        data.extend(page.get("data") or [])
        pages += 1
        offset = (page.get("next_page") or {}).get("offset")
        if not offset:
            break
    return data


def bot_comment_texts(stories: list) -> set:
    """Exact texts of bainbot's own comments already on the task.

    Used to suppress duplicate progress comments. The per-project
    `posted_progress` map cannot do this alone: a task multi-homed into two
    projects (its home board and Studio Looper) is synced once per project, each
    with its own state file, so the second sync has no record of the first
    having commented and posts the identical text again minutes later.
    Asana's own story list is the one record both syncs share.
    """
    return {
        (s.get("text") or "").strip()
        for s in stories
        if s.get("resource_subtype") == "comment_added"
        and (s.get("created_by") or {}).get("gid") == BAINBOT_GID
        and (s.get("text") or "").strip()
    }


def bot_comment_stories(stories: list) -> list:
    """bainbot's own comments as {gid, text, created_at}, oldest first.

    bot_comment_texts answers "did we already say this"; this answers "which
    comment do we edit, and was it superseded". Asana's story list is the one
    record every project's sync shares, so it is the only safe place to look.
    """
    out = []
    for s in stories:
        if s.get("resource_subtype") != "comment_added":
            continue
        if (s.get("created_by") or {}).get("gid") != BAINBOT_GID:
            continue
        out.append({
            "gid": s.get("gid"),
            "text": (s.get("text") or "").strip(),
            "created_at": s.get("created_at") or "",
        })
    return out


def human_comments(stories: list) -> list:
    """Human-written comments, excluding bainbot's own progress notes.

    Keeps the most recent COMMENT_KEEP. See fetch_stories for why the full story
    list has to be paged through to find them.
    """
    comments = []
    for s in stories:
        if s.get("resource_subtype") != "comment_added":
            continue
        creator = s.get("created_by") or {}
        if creator.get("gid") == BAINBOT_GID:
            continue
        text = (s.get("text") or "").strip()
        if not text:
            continue
        created = (s.get("created_at") or "")[:10]
        author = creator.get("name", "Unknown")
        comments.append({"author": author, "text": text, "created_at": created})
    return comments[-COMMENT_KEEP:]


def fetch_comments(task_gid: str) -> list:
    """Convenience wrapper: fetch a task's stories and return its human comments."""
    return human_comments(fetch_stories(task_gid))


# ---------------------------------------------------------------------------
# Attachments
# ---------------------------------------------------------------------------

ATTACHMENT_MAX_BYTES = 10 * 1024 * 1024
ATTACHMENT_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".pdf",
                   ".md", ".txt", ".csv", ".json", ".html"}


def fetch_task_attachments(task_gid: str) -> list:
    try:
        return _get("/attachments", {
            "parent": task_gid,
            "opt_fields": "name,download_url,view_url,size",
        })["data"] or []
    except Exception:
        return []


def sync_attachments(proj: ProjectConfig, local_id: str, task_gid: str) -> list:
    """Download a task's attachments into .claude/attachments/{local_id}/ and
    return mirror-ready entry strings (project-relative paths, or a name with a
    skip reason). Asana download URLs are short-lived signed links, so files
    must be fetched at sync time; the attachment GID in the filename makes the
    cache re-download-proof. Attachment content is untrusted external data —
    same policy as comments (see CLAUDE.md Security)."""
    metas = fetch_task_attachments(task_gid)
    if not metas:
        return []
    att_root = proj.claude_dir / "attachments"
    entries = []
    for m in metas:
        name = os.path.basename((m.get("name") or "unnamed").replace("\\", "/"))
        gid  = m.get("gid", "0")
        url  = m.get("download_url")
        ext  = os.path.splitext(name)[1].lower()
        if not url:  # hosted externally (Drive, Dropbox, …) — nothing to download
            entries.append(f"{name} (external: {m.get('view_url') or 'no url'})")
            continue
        if ext not in ATTACHMENT_EXTS:
            entries.append(f"{name} (not downloaded: {ext or 'unknown'} type)")
            continue
        size = m.get("size") or 0
        if size > ATTACHMENT_MAX_BYTES:
            entries.append(f"{name} (not downloaded: {size // (1024 * 1024)} MB exceeds cap)")
            continue
        dest = att_root / local_id / f"{gid}-{name}"
        if not dest.exists():
            try:
                dest.parent.mkdir(parents=True, exist_ok=True)
                gi = att_root / ".gitignore"
                if not gi.exists():  # self-ignoring cache — keeps binaries out of every repo
                    gi.write_text("*\n")
                r = requests.get(url, timeout=60)
                r.raise_for_status()
                if len(r.content) > ATTACHMENT_MAX_BYTES:
                    entries.append(f"{name} (not downloaded: exceeds size cap)")
                    continue
                dest.write_bytes(r.content)
                log.info(f"    Downloaded attachment {local_id}/{name} ({len(r.content) // 1024} KB)")
            except Exception as e:
                log.warning(f"    Attachment download failed for {local_id}/{name}: {e}")
                entries.append(f"{name} (download failed)")
                continue
        entries.append(str(dest.relative_to(proj.root)))
    return entries


def _is_junk(task) -> bool:
    name = task.get("name", "")
    projects = task.get("projects", [])
    if not projects and JUNK_PATTERNS.search(name):
        return True
    if len(name) > 120 and not projects:
        return True
    return False


# ---------------------------------------------------------------------------
# ID assignment
# ---------------------------------------------------------------------------

def _lid_keepers(proj: ProjectConfig, tasks: list, state: dict, field_gid: str) -> tuple:
    """Settle which task keeps each own-prefix Local ID that more than one task claims.

    Asana copies custom fields onto a duplicated task and onto each recurrence it spawns, so
    a copy arrives carrying an ID that is already in use (AW-036: three tasks on AW-018).
    The oldest claimant keeps it: earliest `created_at`, then lowest GID. A claimant known
    only from `asana-ids.json` (completed over 30 days ago, or moved away) is looked up, as
    it can be the copy as easily as the original. One that was deleted is forgotten. If a
    look-up fails, that ID is left alone until the next sync: a duplicate for another hour
    is better than renumbering the original.

    Returns ({local_id: gid that keeps it}, {gid: task} for the copies that were not fetched).
    """
    own = re.compile(rf"{re.escape(proj.prefix)}-\d+")
    known = state["tasks"]
    found = {t["gid"]: t for t in tasks}
    fetched = set(found)
    claims: dict = {}
    for gid in {**known, **found}:
        lid = (found[gid]["_local_id"] if gid in found else None) or known.get(gid)
        if lid and own.fullmatch(lid):
            claims.setdefault(lid, set()).add(gid)

    keepers, absent = {}, {}
    for lid, gids in claims.items():
        if len(gids) < 2:
            continue
        unsure = False
        for gid in sorted(gids - fetched):
            try:
                t = _get(f"/tasks/{gid}", {"opt_fields": "name,created_at,custom_fields.gid,"
                                                         "custom_fields.text_value"})["data"]
            except Exception as e:
                if getattr(getattr(e, "response", None), "status_code", None) == 404:
                    gids.discard(gid)
                    known.pop(gid, None)
                else:
                    unsure = True
                    log.warning(f"  [{proj.prefix}] {lid} is on more than one task, left as it is: "
                                f"could not read {gid} ({e})")
                continue
            now = next((f.get("text_value") for f in t.get("custom_fields") or []
                        if f.get("gid") == field_gid), None)
            if now and now != lid:      # it has an ID of its own by now
                gids.discard(gid)
                known[gid] = now
                continue
            found[gid] = t
        if unsure:
            continue
        if len(gids) > 1:
            keepers[lid] = min(gids, key=lambda g: (found[g].get("created_at") or "",
                                                    int(g) if g.isdigit() else 0, g))
            absent.update({g: found[g] for g in gids - fetched if g != keepers[lid]})
    return keepers, absent


def assign_ids(proj: ProjectConfig, tasks: list, state: dict, field_gid: str, dry_run=False,
               prefix_owners: dict = None) -> dict:
    assigned = 0
    rehomed = 0
    renumbered = 0
    # Keep the counter ahead of every ID already in use for this prefix *before* assigning any,
    # or a new task listed ahead of an adopted ID is handed the same one.
    for t in tasks:
        m = re.fullmatch(rf"{re.escape(proj.prefix)}-(\d+)", t["_local_id"] or "")
        if m and int(m.group(1)) >= state["next_seq"]:
            state["next_seq"] = int(m.group(1)) + 1
    keepers, absent = _lid_keepers(proj, tasks, state, field_gid)
    for t in tasks:
        gid = t["gid"]
        existing = t["_local_id"]

        # Re-homed task: has an ID from a different project
        if existing and not existing.startswith(f"{proj.prefix}-"):
            if proj.preserve_foreign_ids:
                # Aggregator project (e.g. Studio Looper) — keep the original ID so the
                # looper can route tasks to the correct project directory by prefix.
                if gid not in state["tasks"]:
                    state["tasks"][gid] = existing
                continue
            # Multi-homed task that is still in the project owning its ID: keep that ID.
            # Re-homing it here would make each project hand it a new ID on every sync.
            prefix_m  = re.fullmatch(r"(.+)-\d+", existing)
            owner_gid = (prefix_owners or {}).get(prefix_m.group(1) if prefix_m else None)
            in_projects = {(m.get("project") or {}).get("gid") for m in t.get("memberships") or []}
            if owner_gid and owner_gid in in_projects:
                state["tasks"][gid] = existing
                continue
            # Normal project — reassign with this project's prefix
            old_id = existing
            lid = _next_lid(state, proj.prefix)
            state["tasks"][gid] = lid
            t["_local_id"] = lid
            log.info(f"  [{proj.prefix}] Re-homed task {gid}: {old_id} → {lid} ({t.get('name', '')})")
            if not dry_run:
                try:
                    _put(f"/tasks/{gid}", {"data": {"custom_fields": {field_gid: lid}}})
                    rehomed += 1
                except Exception as e:
                    log.warning(f"  [{proj.prefix}] Could not reassign re-homed ID ({gid}): {e}")
            continue

        if existing and keepers.get(existing, gid) == gid:
            if gid not in state["tasks"]:
                state["tasks"][gid] = existing
            continue

        # A new task, or a copy (duplicate or recurrence) carrying an ID an older task keeps.
        lid = state["tasks"].get(gid)
        if not lid or keepers.get(lid, gid) != gid:
            lid = _next_lid(state, proj.prefix)
        state["tasks"][gid] = lid
        t["_local_id"] = lid
        if existing:
            log.info(f"  [{proj.prefix}] Renumbered copy {gid}: {existing} stays with "
                     f"{keepers[existing]} → {lid} ({t.get('name', '')})")
        if not dry_run:
            try:
                _put(f"/tasks/{gid}", {"data": {"custom_fields": {field_gid: lid}}})
                if existing:
                    renumbered += 1
                else:
                    assigned += 1
            except Exception as e:
                log.warning(f"  [{proj.prefix}] Note: could not write Local ID to Asana ({gid}): {e}")

    # Copies Asana no longer lists for the project. Nothing retries these from the field, so
    # the new ID is recorded only once Asana has it.
    for gid, t in absent.items():
        old, lid = state["tasks"][gid], _next_lid(state, proj.prefix)
        if not dry_run:
            try:
                _put(f"/tasks/{gid}", {"data": {"custom_fields": {field_gid: lid}}})
            except Exception as e:
                log.warning(f"  [{proj.prefix}] Could not renumber copy {gid} of {old}: {e}")
                continue
            renumbered += 1
        state["tasks"][gid] = lid
        log.info(f"  [{proj.prefix}] Renumbered copy {gid}: {old} stays with {keepers[old]} → {lid} "
                 f"({t.get('name', '')})")

    save_ids(proj, state, dry_run)
    if assigned:
        log.info(f"  [{proj.prefix}] Assigned {assigned} new Local ID(s).")
    if rehomed:
        log.info(f"  [{proj.prefix}] Re-homed {rehomed} task(s) with new Local IDs.")
    if renumbered:
        log.info(f"  [{proj.prefix}] Renumbered {renumbered} copied task(s) that shared a Local ID.")
    return state


# ---------------------------------------------------------------------------
# Last Synced stamping
# ---------------------------------------------------------------------------

def stamp_last_synced(proj: ProjectConfig, tasks: list, field_gid: str, dry_run=False):
    if not field_gid or dry_run:
        return
    now = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
    for t in tasks:
        try:
            _put(f"/tasks/{t['gid']}", {"data": {"custom_fields": {field_gid: now}}})
        except Exception as e:
            log.warning(f"  [{proj.prefix}] Could not stamp Last Synced on {t['gid']}: {e}")


# ---------------------------------------------------------------------------
# Reference formatting helpers
# ---------------------------------------------------------------------------

def _fmt_refs(items: list) -> str:
    if not items:
        return "none"
    return ", ".join(f"{i['name']} ({i['gid']})" for i in items)


def _fmt_task_refs(items: list, gid_to_lid: dict) -> str:
    if not items:
        return "none"
    parts = []
    for i in items:
        gid   = i["gid"]
        label = gid_to_lid.get(gid) or i.get("name") or gid
        parts.append(f"{label} ({gid})")
    return ", ".join(parts)


def _extract_gids(text: str) -> list:
    return GID_IN_PARENS.findall(text) if text and text != "none" else []


# ---------------------------------------------------------------------------
# Mirror parsing
# ---------------------------------------------------------------------------

def _split_description(block: str):
    """(scannable block, description's first line) for one mirror task block.

    A description is free text that routinely contains its own bullets, and the
    walls of text this file now refuses were written in exactly this style:

        - **Notes:** Pasted from the vendor email.
          - **Priority:** none
        - **Blockers:** None identified.

    Every field is collected into one dict where the last match for a key wins,
    so a line like that inside a description replaced the real Priority, Section
    or Due value — and on the next mirror-newer run, that value was pushed to
    Asana. Descriptions can also arrive by email, which CLAUDE.md treats as
    untrusted. So the description's own region is cut out before fields are
    collected, and only its first line is kept (all FIELD_RE could ever capture,
    and enough to notice a mirror-side edit).

    The region ends at the LAST `- **Blockers:**` in the block: a description
    quoting that line cannot truncate the real one that follows it.
    """
    head, sep, tail = block.partition("\n- **Notes:**")
    if not sep:
        return block, ""
    end = tail.rfind("\n- **Blockers:**")
    desc = tail if end < 0 else tail[:end]
    rest = "" if end < 0 else tail[end:]
    return head + rest, desc.split("\n", 1)[0].strip()


def parse_existing_mirror(proj: ProjectConfig) -> dict:
    if not proj.mirror_file.exists():
        return {}
    carried = {}
    text   = proj.mirror_file.read_text()
    blocks = re.split(r"\n(?=### )", text)
    for block in blocks:
        if not block.startswith("### "):
            continue
        scannable, description_first_line = _split_description(block)
        fields = {}
        for m in FIELD_RE.finditer(scannable):
            key = m.group(1).lower().replace(" ", "_")
            fields[key] = m.group(2).strip()
        fields["notes"] = description_first_line
        gid = fields.get("asana_id")
        if not gid:
            continue
        due = (fields.get("due") or "none").replace(" **(OVERDUE)**", "").strip()
        carried[gid] = {
            "local_id":        fields.get("local_id", "—"),
            "section":         fields.get("section") or None,
            "looper_status":   fields.get("looper_status") or None,
            "due":             due,
            "start":           fields.get("start", "none"),
            "notes":           fields.get("notes", ""),
            "assignee":        fields.get("assignee", "none"),
            "assignee_status": fields.get("assignee_status", "none"),
            "tags":            fields.get("tags", "none"),
            "followers":       fields.get("followers", "none"),
            "dependencies":    fields.get("dependencies", "none"),
            "dependents":      fields.get("dependents", "none"),
            "blockers":        fields.get("blockers", "None identified."),
            "progress":        NO_PROGRESS.sub("", fields.get("progress", "")),
            "modified":        fields.get("modified", ""),
            # Every parsed line, keyed the same way, so a custom field added to
            # a project needs no change here to be pushed.
            "_raw":            fields,
        }
    return carried


# Mirror lines that are never pushed, or change on every run, so a difference
# from the snapshot says nothing about a local edit.
SNAPSHOT_SKIP = {"local_id", "asana_id", "notes", "blockers", "progress",
                 "comments", "attachments", "modified", "url"}


def mirror_snapshot(entry: dict) -> dict:
    """The pushable lines of one parsed mirror entry, as sync.py last wrote them.

    Stored per task in state["mirror_snapshot"] after every mirror write. On the
    next run, a line that differs from its snapshot was edited locally. Due is
    taken from the parsed value, which drops the date-dependent OVERDUE marker.
    """
    snap = {k: v for k, v in (entry.get("_raw") or {}).items() if k not in SNAPSHOT_SKIP}
    if "due" in snap:
        snap["due"] = entry.get("due", "none")
    return snap


def local_edits(entry: dict, snapshot: dict) -> dict:
    """Lines of a mirror entry changed since sync.py last wrote it: {key: value}."""
    if not snapshot:
        return {}  # never snapshotted (new task, or older sync.py): nothing to compare
    now = mirror_snapshot(entry)
    return {k: v for k, v in now.items() if k in snapshot and snapshot[k] != v}


def section_edited_locally(entry: dict, snapshot: dict, task: dict) -> bool:
    """Should the mirror's Section line be pushed? Only when someone changed it
    since sync.py last wrote it. A mirror that is merely stale (Asana moved the
    task, and the timestamps failed to show it) must never move it back: that
    is how a task just ticked off was reopened (BSTD-981). With no snapshot to
    compare against, push as before, except never out of a completed task.
    """
    if snapshot and "section" in snapshot:
        return snapshot["section"] != entry.get("section")
    return not task.get("completed")


def parse_existing_task_gids(proj: ProjectConfig) -> set:
    if not proj.mirror_file.exists():
        return set()
    return set(re.findall(r"- \*\*Asana ID:\*\* (\d+)", proj.mirror_file.read_text()))


# ---------------------------------------------------------------------------
# Mirror building
# ---------------------------------------------------------------------------

def _task_lines(t: dict, carried: dict, gid_to_lid: dict) -> list:
    gid      = t["gid"]
    prev     = carried.get(gid, {})
    local_id = t.get("_local_id") or prev.get("local_id") or "—"
    section  = t.get("_section") or prev.get("section") or "—"

    blockers = prev.get("blockers") or "None identified."
    prev_p   = prev.get("progress", "")
    progress = f"Checked {TODAY}." if (not prev_p or PLAIN_CHECK.match(prev_p)) else prev_p

    due      = t.get("due_on") or "none"
    overdue  = " **(OVERDUE)**" if due != "none" and due < TODAY else ""
    start    = t.get("start_on") or "none"
    notes    = (t.get("notes") or "").strip() or "No notes."
    modified = (t.get("modified_at") or "")[:19]

    assignee     = t.get("assignee") or {}
    assignee_str = f"{assignee['name']} ({assignee['gid']})" if assignee.get("gid") else "none"
    astat        = t.get("assignee_status") or "none"

    priority       = t.get("_priority") or "none"
    # Never carry a stale Looper Status forward onto a completed task — it has
    # nothing left to work, regardless of what the field showed pre-completion.
    carried_looper = prev.get("looper_status") if not t.get("completed") else None
    looper_status  = t.get("_looper_status") or carried_looper or "none"
    # A completed task must never render an actionable status: the queue build
    # greps for the exact value, and a stale "Queue" on a done task would get
    # re-worked. Annotating breaks the exact match by construction.
    if t.get("completed") and looper_status in ("Queue", "In Progress"):
        looper_status = f"{looper_status} (completed, not workable)"
    tags       = _fmt_refs(t.get("tags", []))
    followers  = _fmt_refs(t.get("followers", []))
    deps       = _fmt_task_refs(t.get("dependencies", []), gid_to_lid)
    dependents = _fmt_task_refs(t.get("dependents", []), gid_to_lid)

    raw_comments = t.get("_comments") or []
    if raw_comments:
        comment_lines = ["- **Comments:**"]
        for c in raw_comments:
            text = c["text"].replace("\n", " ").strip()
            comment_lines.append(f"  > {c['created_at']} **{c['author']}:** {text}")
    else:
        comment_lines = ["- **Comments:** none"]

    atts = t.get("_attachments") or []
    if atts:
        att_lines = ["- **Attachments:**"] + [f"  - {a}" for a in atts]
    else:
        att_lines = ["- **Attachments:** none"]

    return [
        f"### {local_id} — {t['name']}",
        f"- **Local ID:** {local_id}",
        f"- **Asana ID:** {gid}",
        f"- **Section:** {section}",
        f"- **Priority:** {priority}",
        f"- **Looper Status:** {looper_status}",
        *_custom_field_lines(t),
        f"- **Due:** {due}{overdue}",
        f"- **Start:** {start}",
        f"- **Assignee:** {assignee_str}",
        f"- **Assignee Status:** {astat}",
        f"- **Tags:** {tags}",
        f"- **Followers:** {followers}",
        f"- **Dependencies:** {deps}",
        f"- **Dependents:** {dependents}",
        f"- **Notes:** {notes}",
        f"- **Blockers:** {blockers}",
        f"- **Progress:** {progress}",
        *comment_lines,
        *att_lines,
        f"- **Modified:** {modified}",
        f"- **URL:** {t.get('permalink_url', '')}",
        "",
    ]


def build_mirror(proj: ProjectConfig, tasks: list, carried: dict, gid_to_lid: dict) -> str:
    active = [t for t in tasks if not t.get("completed")]
    done   = sorted([t for t in tasks if t.get("completed")],
                    key=lambda t: t.get("modified_at", ""), reverse=True)

    lines = [
        f"# {ASSIGNEE_NAME} Asana Task Mirror",
        f"Last synced: {TODAY}",
        f"Workspace GID: {WORKSPACE_GID}",
        f"Assignee GID: {BAINBOT_GID}",
        "",
        f"## {proj.name}",
        "",
    ]
    for t in active:
        lines += _task_lines(t, carried, gid_to_lid)

    if done:
        lines += ["", "## DONE", ""]
        for t in done:
            lines += _task_lines(t, carried, gid_to_lid)

    return "\n".join(lines)


# The first three lines of every block. Matched together, because a description
# may hold a "### " heading of its own.
BLOCK_HEAD_RE = re.compile(r"^### .*\n- \*\*Local ID:\*\* .*\n- \*\*Asana ID:\*\* (\d+)[ \t]*$", re.M)
DONE_HEAD_RE  = re.compile(r"^## DONE\n+(?=### |## |\Z)", re.M)
URL_LINE_RE   = re.compile(r"^- \*\*URL:\*\*.*$", re.M)
SECTION_RE    = re.compile(r"^## ", re.M)


def _mirror_spans(text: str) -> dict:
    """{task gid: (start, end)} of each block, from its heading to its URL line."""
    heads, spans = list(BLOCK_HEAD_RE.finditer(text)), {}
    for i, m in enumerate(heads):
        limit = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        urls = list(URL_LINE_RE.finditer(text, m.end(), limit))
        if urls:
            end = urls[-1].end()
        else:   # a hand-made block: stop at the next section heading
            nxt = SECTION_RE.search(text, m.end(), limit)
            end = m.start() + len(text[m.start():nxt.start() if nxt else limit].rstrip())
        spans.setdefault(m.group(1), (m.start(), end))
    return spans


def splice_mirror(text: str, blocks: list) -> str:
    """The mirror text with only the given blocks rewritten: [(gid, completed, block)].

    A block keeps its place unless the task was completed or reopened since, in
    which case it moves across the "## DONE" heading. A new one is added at the
    end of the active tasks, or first under DONE. Everything else is untouched.
    """
    for gid, completed, block in blocks:
        block = block.rstrip("\n")
        span = _mirror_spans(text).get(gid)
        done = list(DONE_HEAD_RE.finditer(text))
        done_at = done[-1].start() if done else len(text)
        if span and (span[0] > done_at) == bool(completed):
            text = text[:span[0]] + block + text[span[1]:]
            continue
        if span:
            text = text[:span[0]] + text[span[1]:].lstrip("\n")
        done = list(DONE_HEAD_RE.finditer(text))
        done_at = done[-1].start() if done else len(text)
        if completed and done:
            at = done[-1].end()
            text = text[:at] + block + "\n\n" + text[at:]
            continue
        # After the last active block, else under the project heading.
        ends = [e for b, e in _mirror_spans(text).values() if b < done_at]
        if ends:
            at = max(ends)
        else:
            m = re.search(r"^## (?!DONE$).*$", text, re.M)
            at = m.end() if m else len(text.rstrip())
        head = "\n\n\n## DONE\n\n" if completed else "\n\n"
        text = text[:at] + head + block + "\n\n" + text[at:].lstrip("\n")
    return text


def priorities_table(tasks: list) -> str:
    active   = [t for t in tasks if not t.get("completed")]
    week_out = (date.today() + timedelta(days=7)).isoformat()
    overdue  = [t for t in active if t.get("due_on") and t["due_on"] < TODAY]
    due_soon = [t for t in active if t.get("due_on") and TODAY <= t["due_on"] <= week_out]
    no_due   = [t for t in active if not t.get("due_on")]

    rows = []
    for t in overdue:
        rows.append(f"| {t.get('_local_id','?')} | {t['name'][:50]} | {t['due_on']} OVERDUE |")
    for t in due_soon:
        rows.append(f"| {t.get('_local_id','?')} | {t['name'][:50]} | due {t['due_on']} |")
    for t in no_due[:5]:
        rows.append(f"| {t.get('_local_id','?')} | {t['name'][:50]} | no due date |")

    if not rows:
        return ""
    table = ["", "## Immediate Priorities", "", "| ID | Task | Status |", "|----|------|--------|"]
    table += rows
    return "\n".join(table)


# ---------------------------------------------------------------------------
# Comments
# ---------------------------------------------------------------------------

# Every comment goes through leave_progress_comment below. There is deliberately
# no plain-text poster: a plain-text story cannot carry an @-mention, so it
# reaches the thread and never an inbox filtered to "Mentioned", while looking
# perfectly correct on the task. A `leave_comment` that posted
# {"data": {"text": ...}} sat here unused until 2026-11-06 and was removed
# rather than left as a loaded gun. See ~/.claude/rules/asana-comments.md.


# DO NOT REMOVE THIS. It is the only reason a @mark note reaches Mark at all,
# and it is Asana's own documented procedure — not a workaround for a defect.
#
# John_Vu, from Asana, in forum thread 3326 on 2024-01-05: a rich-text mention
# "does not automatically add the @mentioned user to the resource", and the
# prescribed step is a follow-up call to addFollowersForTask. That is this.
# https://forum.asana.com/t/any-way-to-create-user-mentions-using-api/3326
#
# An html_text mention on its own therefore reaches the thread and nothing else:
# no notification, nothing logged, nothing failed. Adding him as a collaborator
# first turns the story into "comment on a task you follow", which is a
# normal-inbox entry and a browser notification. POST /tasks/{gid}/addFollowers
# then a short pause before creating the story
# (https://developers.asana.com/docs/rich-text). Being the assignee is not
# enough — BD-204 was posted to an assigned-but-unfollowed task on 2026-11-05
# and arrived nowhere.
#
# The wait matters as much as the add. Asana does not count a comment as a real
# mention if it is posted less than 30 seconds after the mentioned user was made
# a collaborator: it lands as activity on a followed task, which an inbox
# filtered to "Mentioned" excludes. Asana's staff confirmed this as a bug on the
# Asana forum on 2026-11-17 and gave 30+ seconds as the workaround. With the old
# 3-second wait every API note missed the filter, which is why the 2026-11-06
# tests concluded no API comment could reach it. A probe on SLT-013 on
# 2026-11-17, posted 37 seconds after the add, reached the filter. See BSTD-878.
#
# The 30 seconds run from whenever Mark became a collaborator, not from when
# this code added him. Creating a task assigned to him, or assigning one, makes
# him a follower at once; a note posted seconds later finds him already
# following and still misses the filter (PSK-108, 2026-11-17). So a task he
# already follows is checked too: if the task was created, or anyone was
# assigned or added as a collaborator, less than MENTION_FOLLOW_WAIT ago, the
# note waits out the remainder. Otherwise it posts at once. Do not shorten the
# wait below 30 seconds until Asana fixes the bug.
MENTION_FOLLOW_WAIT = 35.0  # seconds, between addFollowers and the story; Asana needs 30+

# Story subtypes that can make someone a collaborator. Matched regardless of
# who was added: a needless wait costs seconds, a missed mention costs the note.
FOLLOW_STORY_SUBTYPES = {"assigned", "collaborator_added", "follower_added"}


def _asana_age(stamp: str, now: datetime = None):
    """Seconds since an Asana created_at stamp, or None if it will not parse."""
    try:
        when = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    now = now or datetime.now(when.tzinfo)
    return (now - when).total_seconds()


def _recent_follow_wait(task_gid: str, created_at: str = "") -> float:
    """Seconds still to wait because a follower was added to the task recently.

    Looks at the task's own creation, then its assignment and collaborator
    stories. Returns 0 when the most recent of them is MENTION_FOLLOW_WAIT old
    or more. Never raises: a failed lookup returns 0 and the note posts at once.
    """
    ages = []
    age = _asana_age(created_at) if created_at else None
    if age is not None:
        ages.append(age)
    if not ages or min(ages) >= MENTION_FOLLOW_WAIT:
        try:
            resp = _get(f"/tasks/{task_gid}/stories",
                        {"opt_fields": "resource_subtype,created_at"}) or {}
            stories = resp.get("data")
            for st in stories if isinstance(stories, list) else []:
                if (st or {}).get("resource_subtype") in FOLLOW_STORY_SUBTYPES:
                    a = _asana_age(st.get("created_at"))
                    if a is not None:
                        ages.append(a)
        except Exception as e:
            log.warning(f"    Could not read stories on {task_gid} ({e}) — posting "
                        f"without checking for a recent follower")
    if not ages:
        return 0.0
    return max(0.0, MENTION_FOLLOW_WAIT - max(0.0, min(ages)))


def _ensure_follower(task_gid: str, user_gid: str):
    """Make `user_gid` follow `task_gid` so an @-mention actually notifies.

    Returns (added, name, wait): `added` True when a follower was just added,
    meaning the caller should record the new follower; `wait` the seconds to
    pause before posting. Never raises — a note that cannot be signalled is
    still worth posting, so a failure warns and carries on.
    """
    try:
        data = (_get(f"/tasks/{task_gid}", {"opt_fields": "followers.gid,created_at"})
                or {}).get("data") or {}
        if any((f or {}).get("gid") == user_gid for f in (data.get("followers") or [])):
            wait = _recent_follow_wait(task_gid, data.get("created_at") or "")
            if wait:
                log.info(f"    {user_gid} became a follower of {task_gid} under "
                         f"{MENTION_FOLLOW_WAIT:.0f}s ago; waiting {wait:.0f}s so the @-mention counts")
            return False, "", wait
        resp = _post(f"/tasks/{task_gid}/addFollowers?opt_fields=followers.gid,followers.name",
                     {"data": {"followers": [user_gid]}})
        fols = ((resp or {}).get("data") or {}).get("followers") or []
        name = next((f.get("name", "") for f in fols if (f or {}).get("gid") == user_gid), "")
        log.info(f"    Added {name or user_gid} as a follower of {task_gid} so the @-mention notifies")
        return True, name, MENTION_FOLLOW_WAIT
    except Exception as e:
        log.warning(f"    Could not add {user_gid} as a follower of {task_gid} ({e}) — "
                    f"posting the note anyway, but the mention may not reach the inbox")
        return False, "", 0.0


# A @mark note is the "Mark must act" signal. It reaches the Mentioned-filtered
# inbox once MENTION_FOLLOW_WAIT is honoured (BSTD-878), and a fresh @mark note
# also pings Slack as a second channel. The Asana comment stays the record; Slack is only the signal.
#
# Three rules, each guarding a way this would go wrong:
#   - The comment is posted FIRST and its GID returned regardless. A Slack
#     outage must never cost the note.
#   - Fresh posts only. An edited note does not re-notify in Asana either, and
#     pinging on every re-sync would flood the channel it exists to keep usable.
#   - Never raises. notifier.notify() already returns False rather than
#     throwing, and the import is guarded for a checkout without it.
def _ping_slack(task_gid: str, mirror_text: str, task: dict = None):
    """Signal a review/blocked note to Slack. Best-effort, never raises."""
    try:
        import notifier
    except Exception:
        return False
    try:
        blocks = [b.strip() for b in (mirror_text or "").split(BLOCK_SEP)]
        blocks = [b for b in blocks if b]
        headline = MENTION_RE.sub("", blocks[0], count=1) if blocks else "(no text)"
        lid = (task or {}).get("_local_id", "")
        name = (task or {}).get("name", "")
        url = f"https://app.asana.com/0/0/{task_gid}/f"
        subject = f"{lid}: {name}".strip(": ") or f"Asana task {task_gid}"
        body = f"{headline}\n{url}"
        details = BLOCK_SEP.join(blocks[1:]).replace(BLOCK_SEP, "\n") if len(blocks) > 1 else ""
        return notifier.notify(body, subject=subject, priority="high",
                               sender="asana", details=details)
    except Exception as e:
        log.warning(f"    Could not ping Slack for {task_gid} ({e}) — "
                    f"the comment is posted, only the signal was lost")
        return False


def leave_progress_comment(task_gid: str, mirror_text: str, story_gid: str = "",
                           dry_run=False, task: dict = None) -> str:
    """Post (or edit in place) the review comment built from a Progress note.

    `mirror_text` is the single mirror line, BLOCK_SEP-encoded. When `story_gid`
    is given, bainbot's existing comment is edited rather than a second one
    posted: a correction must not double the reading (see docs/utilities/
    asana-comments.md). Returns the story GID the text now lives on.
    """
    html, wants_mention = _render_progress(mirror_text)
    if html is None:
        return story_gid
    if wants_mention and not USER_GID:
        log.warning("    Progress note asked for an @-mention but ASANA_USER_GID "
                    "is unset — posting without one, so a 'Mentioned' inbox "
                    "filter will not show it")
    if dry_run:
        verb = f"edit story {story_gid}" if story_gid else "comment"
        log.info(f"    [DRY-RUN] Would {verb} on {task_gid}"
                 f"{' with @-mention' if wants_mention else ''}: {html[:120]}...")
        return story_gid
    if story_gid:
        # PUT /stories/{gid} only works on a story the caller authored, which is
        # always true here (bainbot posted it). A 403/404 means the comment was
        # deleted or authored by someone else — fall through to a fresh post
        # rather than losing the note.
        try:
            _put(f"/stories/{story_gid}", {"data": {"html_text": html}})
            log.info(f"    Edited existing comment {story_gid} on {task_gid}")
            return story_gid
        except Exception as e:
            log.warning(f"    Could not edit story {story_gid} ({e}) — posting a new comment")
    # Only a fresh post can notify: re-mentioning someone already mentioned on
    # an edited story raises nothing, which is why an already-posted note that
    # missed the inbox cannot be rescued by editing it.
    if wants_mention and USER_GID:
        added, uname, wait = _ensure_follower(task_gid, USER_GID)
        if wait:
            time.sleep(wait)
        if added:
            # Record the new follower on the in-memory task, which the mirror is
            # rebuilt from later this run. Without this the mirror still shows
            # the pre-mention set, and _push_set_field — which diffs the mirror
            # against LIVE Asana, with no last-synced guard — would call
            # removeFollowers on the next run: an add/remove story per task per
            # hour, the PIPE-028 flood that buries human comments.
            if task is not None:
                fols = task.setdefault("followers", [])
                if not any((f or {}).get("gid") == USER_GID for f in fols):
                    fols.append({"gid": USER_GID, "name": uname})
    user_gids = _strip_mentions(mirror_text)[1]
    if user_gids:
        # Same reason as the @mark add above: a mention counts only once its
        # person has followed the task for MENTION_FOLLOW_WAIT. One wait covers all.
        longest = 0.0
        for ug in user_gids:
            added, uname, wait = _ensure_follower(task_gid, ug)
            longest = max(longest, wait)
            if added and task is not None:
                fols = task.setdefault("followers", [])
                if not any((f or {}).get("gid") == ug for f in fols):
                    fols.append({"gid": ug, "name": uname})
        if longest:
            time.sleep(longest)
    resp = _post(f"/tasks/{task_gid}/stories", {"data": {"html_text": html}})
    new_story = (resp.get("data") or {}).get("gid")
    # Off by default since 2026-11-24: the Asana mention already reaches Mark's
    # inbox, and the Slack copy of every note (37 in one day) was noise.
    # SLACK_PING_MENTIONS=1 in studio/.env turns it back on.
    if wants_mention and os.getenv("SLACK_PING_MENTIONS") == "1":
        if _ping_slack(task_gid, mirror_text, task):
            log.info(f"    Signalled {task_gid} to Slack")
        else:
            log.warning(f"    Slack signal for {task_gid} did not send — the "
                        f"comment is on the task, but it may not reach Mark")
    return new_story


def post_note(task_gid: str, mirror_text: str, story_gid: str = "",
              where_story_gid: str = "", dry_run=False, task: dict = None,
              bot_stories: list = None) -> tuple:
    """Post a note as ONE comment, its Where: block at the foot (fold_location).
    It no longer tags the task "Waiting on Mark": the tag is retired (BSTD-954).

    Returns (story_gid, ""). The second value is kept for callers that stored a
    separate Where: comment before 2026-11-25; a legacy one is left as it is.
    """
    note = fold_location(mirror_text)
    new_story = leave_progress_comment(task_gid, note, story_gid, dry_run, task=task) if note else story_gid
    return new_story, ""


# ---------------------------------------------------------------------------
# Push helpers
# ---------------------------------------------------------------------------

def _push_simple_fields(t: dict, prev: dict, dry_run: bool, prefix: str) -> bool:
    gid     = t["gid"]
    lid     = t.get("_local_id", gid)
    updates = {}

    def _diff(mirror_val, asana_val):
        return (mirror_val or "").strip() != (asana_val or "").strip()

    # The description (Asana's `notes`) is deliberately read-only in the mirror:
    # it is the brief a task was created with, and it changes on purpose, not as
    # a side effect of a file edit. Amendments belong in a comment; a genuinely
    # wrong description is rewritten with --update-task, which logs the change.
    # FIELD_RE is also single-line, so a pushed description would truncate at
    # the first newline. Say so when an edit is spotted rather than swallowing
    # it: only the first line can be compared, which is enough to notice.
    mirror_desc = (prev.get("notes") or "").strip()
    asana_desc  = (t.get("notes") or "").strip()
    asana_first = asana_desc.split("\n", 1)[0].strip() or "No notes."
    if mirror_desc and mirror_desc != asana_first:
        log.warning(f"  [{prefix}] {lid}: description edited in the mirror — not pushed. "
                    f"Use: sync.py --update-task --task-gid {gid} --task-notes '...'")

    due = prev.get("due", "none")
    if _diff(due, t.get("due_on") or "none"):
        updates["due_on"] = due if due != "none" else None

    start = prev.get("start", "none")
    if _diff(start, t.get("start_on") or "none"):
        updates["start_on"] = start if start != "none" else None

    astat = prev.get("assignee_status", "none")
    if _diff(astat, t.get("assignee_status") or "none") and astat != "none":
        updates["assignee_status"] = astat

    # Assignee — extract GID from mirror value e.g. "Mark Bain (507443625075)"
    mirror_assignee = prev.get("assignee", "none")
    asana_assignee_gid = (t.get("assignee") or {}).get("gid") or "none"
    mirror_assignee_gid = _extract_gids(mirror_assignee)
    mirror_assignee_gid = mirror_assignee_gid[0] if mirror_assignee_gid else "none"
    if _diff(mirror_assignee_gid, asana_assignee_gid):
        updates["assignee"] = mirror_assignee_gid if mirror_assignee_gid != "none" else None

    # Looper Status (enum custom field) — push if changed and field is configured.
    # Only Looper/Looper-test use this field; on other projects it isn't attached
    # to the project at all, so pushing it 400s. Check the task's own custom_fields
    # (not just LOOPER_STATUS_FIELD_GID truthiness) to confirm the field applies here.
    field_on_project = any(
        cf.get("gid") == LOOPER_STATUS_FIELD_GID for cf in t.get("custom_fields", [])
    )
    if LOOPER_STATUS_FIELD_GID and field_on_project:
        # A completed task's mirror-side value is never trusted as a push source —
        # it may be a stale pre-completion carry-forward with nothing left to work.
        prev_looper   = prev.get("looper_status") if not t.get("completed") else None
        mirror_looper = (prev_looper or "none").strip()
        asana_looper  = (t.get("_looper_status") or "none").strip()
        # Default to Queue when both sides are unset — acts as a project-level rule.
        # Never default a completed task into Queue; it has nothing left to work.
        if not t.get("completed") and mirror_looper in ("none", "") and asana_looper in ("none", ""):
            mirror_looper = "Queue"
            t["_looper_status"] = "Queue"  # reflect in mirror immediately
        if _diff(mirror_looper, asana_looper) and mirror_looper not in ("none", ""):
            option_gid = _get_looper_status_option_gid(mirror_looper)
            if option_gid:
                updates.setdefault("custom_fields", {})[LOOPER_STATUS_FIELD_GID] = option_gid
            else:
                log.warning(f"  [{prefix}] Unknown Looper Status value '{mirror_looper}' for {lid} — skipping")

    if not updates:
        return False
    if dry_run:
        log.info(f"    [DRY-RUN] Would PUT {lid}: {list(updates.keys())}")
        return False
    try:
        _put(f"/tasks/{gid}", {"data": updates})
        log.info(f"  [{prefix}] Pushed to {lid}: {list(updates.keys())}")
        # Reflect the just-pushed values on the in-memory task immediately —
        # build_mirror() renders from this same `t` object later in the same
        # run. Without this, the mirror file is written with the pre-push
        # (stale) values for one cycle, and the *next* sync run reads that
        # stale mirror value as authoritative, pushing it back over the
        # correct Asana state we just set — silently reverting every push.
        if "due_on" in updates:
            t["due_on"] = updates["due_on"]
        if "start_on" in updates:
            t["start_on"] = updates["start_on"]
        if "assignee_status" in updates:
            t["assignee_status"] = updates["assignee_status"]
        if "assignee" in updates:
            if updates["assignee"]:
                # build_mirror() needs both name and gid; pull the name back out
                # of the mirror text we just pushed from (e.g. "Mark Bain (12345)").
                name_match = re.match(r"^(.*?)\s*\(\d+\)\s*$", mirror_assignee)
                t["assignee"] = {
                    "gid": updates["assignee"],
                    "name": name_match.group(1) if name_match else updates["assignee"],
                }
            else:
                t["assignee"] = None
        if "custom_fields" in updates and LOOPER_STATUS_FIELD_GID in updates["custom_fields"]:
            t["_looper_status"] = mirror_looper
        return True
    except Exception as e:
        log.warning(f"  [{prefix}] Could not push fields to {lid}: {e}")
        return False


def _cf_push_value(cf: dict, mirror_val: str, lid: str, prefix: str):
    """(True, payload value) for a custom field, or (False, None) to skip it.

    A value the field cannot hold is skipped with a warning rather than sent:
    Asana 400s the whole PUT, which would lose every other field in the same
    push. "none" clears the field.
    """
    ftype = _cf_type(cf)
    name  = (cf.get("name") or "").strip()
    blank = mirror_val.strip().lower() in ("", "none")
    if ftype == "text":
        return True, ("" if blank else mirror_val.strip())
    if ftype == "number":
        if blank:
            return True, None
        try:
            return True, float(mirror_val.strip())
        except ValueError:
            log.warning(f"  [{prefix}] {lid}: '{mirror_val}' is not a number for "
                        f"'{name}' — skipping")
            return False, None
    if ftype == "date":
        if blank:
            return True, None
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", mirror_val.strip()):
            log.warning(f"  [{prefix}] {lid}: '{mirror_val}' is not an ISO date for "
                        f"'{name}' — skipping")
            return False, None
        # A date custom field takes an object with exactly one of date /
        # date_time, not the bare string a text field takes. Sending both keys
        # is rejected ("DayAndDateTime should have exactly one of"). Confirmed
        # against the Asana developer forum and a live write; the official
        # custom-fields guide documents the enum shape but not this one.
        return True, {"date": mirror_val.strip()}
    if ftype == "enum":
        if blank:
            return True, None
        opt = _enum_option_gid(cf, mirror_val)
        if not opt:
            log.warning(f"  [{prefix}] {lid}: '{mirror_val.strip()}' is not an option of "
                        f"'{name}' — skipping")
            return False, None
        return True, opt
    if ftype == "multi_enum":
        if blank:
            return True, []
        gids = []
        for part in mirror_val.split(","):
            part = part.strip()
            if not part:
                continue
            opt = _enum_option_gid(cf, part)
            if not opt:
                log.warning(f"  [{prefix}] {lid}: '{part}' is not an option of "
                            f"'{name}' — skipping the whole field")
                return False, None
            gids.append(opt)
        return True, gids
    return False, None


def _push_custom_fields(t: dict, prev: dict, dry_run: bool, prefix: str) -> bool:
    """Push every changed custom field from the mirror to Asana.

    Generic on purpose: a field added to a project in Asana is mirrored and
    pushable with no change here. Looper Status is excluded because
    _push_simple_fields owns it — it carries queue-specific defaulting rules
    that a plain value comparison would undo.

    A multi-enum push writes exactly the set the mirror shows, which replaces
    whatever Asana held. That is what a mirror means; it also means a stale
    mirror line removes options, which is why the pull/push direction is decided
    by modified_at before this is ever called.
    """
    gid     = t["gid"]
    lid     = t.get("_local_id", gid)
    raw     = prev.get("_raw") or {}
    updates = {}
    applied = {}

    for cf in t.get("custom_fields", []):
        fgid = cf.get("gid")
        name = (cf.get("name") or "").strip()
        if not fgid or not name or fgid in _managed_field_gids():
            continue
        if LOOPER_STATUS_FIELD_GID and fgid == LOOPER_STATUS_FIELD_GID:
            continue
        if _cf_type(cf) not in PUSHABLE_FIELD_TYPES:
            continue
        key = _mirror_key(name)
        if key in RESERVED_MIRROR_KEYS and not _is_builtin_field(fgid, key):
            continue
        if key not in raw:
            continue  # written by an older sync.py — nothing to compare against
        mirror_val = raw[key].strip()
        if mirror_val == _cf_mirror_value(cf):
            continue
        ok, value = _cf_push_value(cf, mirror_val, lid, prefix)
        if not ok:
            continue
        updates[fgid] = value
        applied[fgid] = (cf, mirror_val)

    if not updates:
        return False
    names = sorted((cf.get("name") or "") for cf, _ in applied.values())
    if dry_run:
        log.info(f"    [DRY-RUN] Would set custom fields on {lid}: {names}")
        return False
    try:
        _put(f"/tasks/{gid}", {"data": {"custom_fields": updates}})
        log.info(f"  [{prefix}] Pushed custom fields to {lid}: {names}")
    except Exception as e:
        log.warning(f"  [{prefix}] Could not push custom fields to {lid}: {e}")
        return False
    # Reflect what Asana now holds, so the mirror written later this run shows
    # the pushed value rather than the stale one it would otherwise push again.
    for fgid, (cf, mirror_val) in applied.items():
        cf["_mirror_override"] = mirror_val or "none"
        if fgid == PRIORITY_FIELD_GID:
            t["_priority"] = mirror_val or "none"
    return True


def _parse_refs(text: str) -> dict:
    """{gid: name} from a mirror field written as "Name (gid), Name (gid)"."""
    out = {}
    for part in (text or "").split(","):
        m = re.search(r"^\s*(.*?)\s*\((\d+)\)\s*$", part)
        if m:
            out[m.group(2)] = m.group(1)
    return out


def _push_set_field(task_gid: str, lid: str, mirror_text: str, asana_items: list,
                    add_path: str, remove_path: str, item_key: str,
                    dry_run: bool, prefix: str, label: str, task=None,
                    task_key=None) -> bool:
    """Push a set-valued field (tags, followers, ...) from the mirror to Asana.

    When `task` and `task_key` are given, the in-memory task is updated to the
    state Asana now holds. The mirror is rebuilt from that task after the push,
    so leaving it holding the pre-push set wrote the OLD value back into the
    mirror, and the next run pushed it again: an endless add/remove flip-flop.
    """
    mirror_gids = set(_extract_gids(mirror_text))
    asana_gids  = {i["gid"] for i in (asana_items or [])}
    to_add    = mirror_gids - asana_gids
    to_remove = asana_gids - mirror_gids
    if not to_add and not to_remove:
        return False
    if dry_run:
        log.info(f"    [DRY-RUN] Would update {label} for {lid}: +{to_add} -{to_remove}")
        return False
    changed = False
    added, removed = set(), set()
    for g in to_add:
        try:
            _post(add_path.format(task_gid=task_gid), {"data": {item_key: g}})
            changed = True
            added.add(g)
        except Exception as e:
            log.warning(f"  [{prefix}] Could not add {label} {g} to {lid}: {e}")
    for g in to_remove:
        try:
            _post(remove_path.format(task_gid=task_gid), {"data": {item_key: g}})
            changed = True
            removed.add(g)
        except Exception as e:
            log.warning(f"  [{prefix}] Could not remove {label} {g} from {lid}: {e}")
    if task is not None and task_key and changed:
        names = _parse_refs(mirror_text)
        kept = [i for i in (asana_items or []) if i["gid"] not in removed]
        kept += [{"gid": g, "name": names.get(g, "")} for g in added]
        task[task_key] = kept
    if changed:
        log.info(f"  [{prefix}] Updated {label} for {lid} (+{len(to_add)}/-{len(to_remove)})")
    return changed


def _push_section(t: dict, mirror_section: str, sections: dict, dry_run: bool, prefix: str) -> bool:
    gid        = t["gid"]
    lid        = t.get("_local_id", gid)
    target_gid = sections.get(mirror_section)
    if not target_gid:
        log.warning(f"  [{prefix}] Unknown section '{mirror_section}' for {lid} — skipping")
        return False
    if dry_run:
        log.info(f"    [DRY-RUN] Would move {lid} → '{mirror_section}'")
        return False
    try:
        _post(f"/sections/{target_gid}/addTask", {"data": {"task": gid}})
        log.info(f"  [{prefix}] Moved {lid}: '{t.get('_section')}' → '{mirror_section}'")
        t["_section"] = mirror_section
    except Exception as e:
        log.warning(f"  [{prefix}] Could not move {lid}: {e}")
        return False
    was_done = t.get("completed", False)
    now_done = mirror_section == "DONE"
    if now_done != was_done:
        try:
            _put(f"/tasks/{gid}", {"data": {"completed": now_done}})
            t["completed"] = now_done
        except Exception as e:
            log.warning(f"  [{prefix}] Could not set completed={now_done} on {lid}: {e}")
    return True


# ---------------------------------------------------------------------------
# Per-project sync
# ---------------------------------------------------------------------------

def warn_discarded_edits(prefix: str, pulled_over: dict, written: dict) -> list:
    """Log a warning for every local mirror edit a pull overwrote.

    pulled_over holds the edits seen on tasks the run pulled; written is the new
    mirror, parsed. An edit is lost when the new mirror no longer shows it. A
    pull decides by modified_at alone, so this is the only trace the edit leaves.
    """
    lost = []
    for gid, edits in pulled_over.items():
        entry = written.get(gid) or {}
        now = mirror_snapshot(entry) if entry else {}
        lid = entry.get("local_id") or gid
        for key, val in edits.items():
            if now.get(key) == val:
                continue
            lost.append((lid, key))
            log.warning(f"  [{prefix}] {lid}: pull discarded a mirror edit to {key} "
                        f"({val!r}, now {now.get(key, 'gone')!r}) — Asana changed the task "
                        f"since the last sync. Re-apply the edit if it still stands.")
    return lost


# Seconds the fetch stamp is set back, so a local clock running ahead of
# Asana's cannot hide an edit made just after the fetch. Erring early only
# means a task edited in that window is pulled a second time.
FETCH_SKEW_S = 30


# asana-ids.json maps keyed by task GID.
PER_TASK_STATE = ("tasks", "last_sync_times", "mirror_snapshot", "posted_progress",
                  "progress_stories", "progress_where_stories")


def save_task_state(proj: ProjectConfig, state: dict, gids, dry_run=False):
    """Save only the given tasks' entries, over whatever the file holds now.

    A single-task run may overlap the hourly sync. Saving the state it loaded at
    the start would put every other task back to what it was then.
    """
    if dry_run:
        return
    now = load_ids(proj)
    for key in PER_TASK_STATE:
        for gid in gids:
            if gid in (state.get(key) or {}):
                now.setdefault(key, {})[gid] = state[key][gid]
    now["next_seq"] = max(now.get("next_seq", 1), state.get("next_seq", 1))
    save_ids(proj, now)


def sync_project(proj: ProjectConfig, dry_run=False, only: list = None) -> bool:
    """Sync a project, or with `only` (task GIDs) just those tasks: the same
    rules, but nothing else is read, pushed or rewritten."""
    log.info(f"\n[{proj.prefix}] {proj.name}")
    log.info(f"  Path: {proj.root}")
    log.info(f"  GID:  {proj.gid}")
    try:
        proj.claude_dir.mkdir(exist_ok=True)

        state           = load_ids(proj)
        field_gid       = ensure_custom_field(proj, state, dry_run)
        last_synced_gid = ensure_last_synced_field(proj, state)

        # The moment Asana's state was read, not the moment the run finishes
        # reading it. Every task this run does not write to is stamped with it,
        # so an edit made in Asana after the fetch stays newer and is pulled
        # next run. Stamping the end of the fetch instead (it takes minutes on a
        # large project) hid such an edit, and the next run pushed the stale
        # mirror value back over it: KF-WEB-1302/1303, 2026-12-01, where Mark's
        # due dates and a tag were reverted an hour after he set them.
        fetched_at = (datetime.utcnow() - timedelta(seconds=FETCH_SKEW_S)).strftime("%Y-%m-%dT%H:%M:%S")
        if only:
            if not proj.mirror_file.exists():
                raise ValueError(f"no mirror yet; run: sync.py --project {proj.prefix}")
            tasks = fetch_chosen_tasks(proj, field_gid, only)
            log.info(f"  {len(tasks)} task(s) chosen.")
        else:
            tasks = fetch_tasks(proj, field_gid)
            log.info(f"  {len(tasks)} task(s) in project.")
        for t in tasks:
            stories = fetch_stories(t["gid"])
            t["_comments"] = human_comments(stories)
            t["_bot_comments"] = bot_comment_texts(stories)
            t["_bot_stories"]  = bot_comment_stories(stories)

        prev_gids    = parse_existing_task_gids(proj)
        curr_gids    = {t["gid"] for t in tasks}
        new_gids     = curr_gids - prev_gids
        removed_gids = set() if only else prev_gids - curr_gids

        carried  = parse_existing_mirror(proj)
        sections = fetch_sections(proj)
        log.info(f"  [{proj.prefix}] Sections: {list(sections.keys())}")

        # A chosen task whose ID is already settled needs no pass over the project's IDs.
        if not only or any(not t["_local_id"] or state["tasks"].get(t["gid"]) != t["_local_id"]
                           for t in tasks):
            state = assign_ids(proj, tasks, state, field_gid, dry_run, prefix_owners=prefix_owners())
        gid_to_lid = state.get("tasks", {})
        # Last Synced is stamped near the end of the run, and only on tasks we
        # actually wrote to — see the stamping block after the comment loop.

        # --- Attachments (active tasks only — DONE tasks are not workable) ---
        if not dry_run:
            for t in tasks:
                if t.get("completed"):
                    continue
                lid = t.get("_local_id") or gid_to_lid.get(t["gid"]) or t["gid"]
                t["_attachments"] = sync_attachments(proj, lid, t["gid"])

        # Per-task last-sync timestamps — used for conflict resolution.
        # Comparing against mirror file mtime was wrong: sync.py rewrites the
        # mirror every run, so mirror_mtime was always "now", causing any Asana
        # change made after the last run to be overwritten by the local mirror.
        last_sync_times = state.get("last_sync_times", {})
        now_utc = fetched_at

        # --- Bidirectional field sync ---
        pushed = 0
        touched_gids = set()  # tasks WE wrote to this run — re-stamped after all writes
        snapshots = state.get("mirror_snapshot", {})
        pulled_over = {}  # gid -> {mirror key: local value} the pull may discard
        for t in tasks:
            gid  = t["gid"]
            prev = carried.get(gid)
            if not prev:
                last_sync_times[gid] = now_utc
                continue  # new task — nothing in mirror to push

            asana_mod = (t.get("modified_at") or "")[:19]
            task_last_sync = last_sync_times.get(gid, "")

            if asana_mod > task_last_sync:
                # Asana is newer — pull (mirror rebuilds from t fields naturally).
                # Remember any local edit it is about to overwrite, so the loss
                # is reported once the new mirror shows what survived (BSTD-904).
                edits = local_edits(prev, snapshots.get(gid))
                if edits:
                    pulled_over[gid] = edits
                last_sync_times[gid] = now_utc
                continue

            # Mirror is newer — push all changed fields to Asana
            lid = t.get("_local_id", gid)

            if _push_simple_fields(t, prev, dry_run, proj.prefix):
                pushed += 1
                touched_gids.add(gid)

            if _push_custom_fields(t, prev, dry_run, proj.prefix):
                pushed += 1
                touched_gids.add(gid)

            for label, mirror_key, asana_key, add_path, remove_path, item_key in [
                ("tags",         "tags",         "tags",         "/tasks/{task_gid}/addTag",          "/tasks/{task_gid}/removeTag",          "tag"),
                ("followers",    "followers",    "followers",    "/tasks/{task_gid}/addFollowers",     "/tasks/{task_gid}/removeFollowers",     "followers"),
                ("dependencies", "dependencies", "dependencies", "/tasks/{task_gid}/addDependencies",  "/tasks/{task_gid}/removeDependencies",  "dependencies"),
                ("dependents",   "dependents",   "dependents",   "/tasks/{task_gid}/addDependents",    "/tasks/{task_gid}/removeDependents",    "dependents"),
            ]:
                if _push_set_field(
                    gid, lid,
                    prev.get(mirror_key), t.get(asana_key, []),
                    add_path, remove_path, item_key,
                    dry_run, proj.prefix, label,
                    task=t, task_key=asana_key,
                ):
                    pushed += 1
                    touched_gids.add(gid)

            mirror_section = prev.get("section")
            if (mirror_section and mirror_section != t.get("_section")
                    and section_edited_locally(prev, snapshots.get(gid), t)):
                if _push_section(t, mirror_section, sections, dry_run, proj.prefix):
                    pushed += 1
                    touched_gids.add(gid)

            last_sync_times[gid] = now_utc

        state["last_sync_times"] = last_sync_times

        # --- Progress comments ---
        posted_progress = state.get("posted_progress", {})
        # Story GIDs live in their OWN map, never inside posted_progress. The
        # hourly cron runs an older sync.py from the ops worktree (ADR 014) and
        # shares this state file, where it reads posted_progress[gid] as a plain
        # string. Storing a dict there made its `curr_p != posted_progress[gid]`
        # test true on every run, so it posted the note a second time as raw
        # text — literal "@mark" and "||" — and overwrote the GID.
        progress_stories = state.get("progress_stories", {})
        # The silent Where: comment posted under each summary (split_location).
        where_stories = state.get("progress_where_stories", {})
        commented = 0

        # Guard: if the same non-trivial progress text appears on more than 2 tasks,
        # it was almost certainly written by a replace_all bug in the mirror editor.
        # Skip the batch rather than spam every task with the same comment.
        progress_texts = [
            (prev or {}).get("progress", "")
            for prev in (carried.values() if only else [carried.get(t["gid"]) for t in tasks])
            if (prev or {}).get("progress", "") and not PLAIN_CHECK.match((prev or {}).get("progress", ""))
        ]
        from collections import Counter
        progress_counts = Counter(progress_texts)

        for t in tasks:
            gid      = t["gid"]
            prev     = carried.get(gid)
            curr_p   = (prev or {}).get("progress", "")
            local_id = t.get("_local_id", "?")

            prev_text  = posted_progress.get(gid) or ""
            prev_story = progress_stories.get(gid) or ""

            if (curr_p
                    and not PLAIN_CHECK.match(curr_p)
                    and curr_p != prev_text):
                if progress_counts[curr_p] > 2:
                    log.warning(f"  [{proj.prefix}] Skipping comment for {local_id} — same progress text on {progress_counts[curr_p]} tasks (mirror edit bug?)")
                    continue

                # Asana-side dedupe. posted_progress is per-project state, so for
                # a task multi-homed into two boards (its home project and Studio
                # Looper) the second project's sync has no record of the first
                # having already posted this exact text, and duplicates it.
                # Compare the NORMALISED bodies: an @-mention comes back from
                # Asana as the display name ("@Mark Bain ..."), so the raw mirror
                # text never matches its own posted comment again.
                bad = validate_progress_note(curr_p)
                if bad:
                    log.error(f"  [{proj.prefix}] NOT posting the note on {local_id} — {bad}. "
                              f"Rewrite the Progress line in the mirror; task state still synced.")
                    continue

                summary, _where = split_location(curr_p)
                if DONE_RE.match(_progress_plain(summary)):
                    bad = validate_done_subtasks(summary, open_subtask_names(gid))
                    if bad:
                        log.error(f"  [{proj.prefix}] NOT posting the note on {local_id} — {bad}. "
                                  f"Rewrite the Progress line in the mirror; task state still synced.")
                        continue

                want = _progress_plain(fold_location(curr_p))
                bot_stories = t.get("_bot_stories") or []
                dup = next((b for b in bot_stories
                            if _comment_matches(b["text"], want, _mention_count(summary))), None)
                if dup:
                    log.info(f"  [{proj.prefix}] Skipping comment for {local_id} — identical bainbot comment already on the task")
                    if not dry_run:
                        posted_progress[gid]  = curr_p
                        progress_stories[gid] = dup["gid"]
                    continue

                # Edit in place, or post afresh? A human comment dated after our
                # last note means Mark has responded (a rejection, a question),
                # so the next note is a NEW round of work and must raise its own
                # notification. Without an intervening human comment it is a
                # correction of the same work: edit, so the thread stays one
                # current note instead of a note plus a contradiction.
                edit_story = ""
                if prev_story:
                    ours = next((b for b in bot_stories if b["gid"] == prev_story), None)
                    since = (ours or {}).get("created_at", "")
                    answered = any(c.get("created_at", "") > since
                                   for c in (t.get("_comments") or [])) if since else False
                    if not answered:
                        edit_story = prev_story

                try:
                    verb = "Editing" if edit_story else "Posting"
                    log.info(f"  [{proj.prefix}] {verb} progress comment for {local_id}...")
                    new_story, where_story = post_note(
                        gid, curr_p, edit_story, where_stories.get(gid, ""),
                        dry_run, task=t, bot_stories=bot_stories)
                    if not dry_run:
                        posted_progress[gid]  = curr_p
                        progress_stories[gid] = new_story or edit_story
                        if where_story:
                            where_stories[gid] = where_story
                    hand_back(gid, summary, task=t, dry_run=dry_run)
                    commented += 1
                    touched_gids.add(gid)
                except Exception as e:
                    log.warning(f"  Failed to comment on {local_id}: {e}")

        state["posted_progress"]  = posted_progress
        state["progress_stories"] = progress_stories
        state["progress_where_stories"] = where_stories

        # Stamp Last Synced on tasks we actually wrote to this run (pushes +
        # comments), plus tasks seen for the first time so the field is never
        # blank. It used to be stamped on EVERY task on EVERY run, which made
        # Asana emit a text_custom_field_changed story per task per day. On a
        # long-lived task those stories crowd out the human comments: Asana
        # serves stories oldest-first, so real instructions fell off the page
        # fetch_comments could see and the looper's duplicate-work guard read a
        # re-queued task as having no new instructions (PIPE-028, 2026-08).
        # Nothing reads the field's value — conflict resolution uses
        # last_sync_times below — so stamping idle tasks bought only noise.
        stamp_gids = touched_gids | new_gids
        if stamp_gids and not dry_run:
            stamp_last_synced(
                proj,
                [t for t in tasks if t["gid"] in stamp_gids],
                last_synced_gid,
                dry_run,
            )

        # Re-stamp tasks WE wrote to with their modified_at after our writes.
        # Our own writes bump modified_at past the fetch stamp, so the next
        # run's "Asana is newer" gate saw every bot-touched task as externally
        # modified and silently skipped pushing its mirror changes — the cause
        # of the Review-push drops and the duplicate-work cycles of
        # 2026-07-18/19. Asana's own value, read back, needs no clock-skew
        # margin; the old "now + 60s" stamp also hid any human edit made in
        # that minute. This must cover every task stamped above, or the stamp
        # PUT itself would trip that same gate on the next run.
        if stamp_gids and not dry_run:
            fallback = (datetime.utcnow() + timedelta(seconds=60)).strftime("%Y-%m-%dT%H:%M:%S")
            for gid in stamp_gids:
                last_sync_times[gid] = _asana_modified(gid) or fallback
            state["last_sync_times"] = last_sync_times

        if only:
            save_task_state(proj, state, only, dry_run)
            if dry_run:
                log.info(f"  [DRY-RUN] {len(tasks)} block(s) would be rewritten in {proj.mirror_file}")
                return True
            # Read again: another run may have rewritten the file since.
            text = splice_mirror(proj.mirror_file.read_text(), [
                (t["gid"], t.get("completed"), "\n".join(_task_lines(t, carried, gid_to_lid)))
                for t in tasks])
            proj.mirror_file.write_text(text)
            written = parse_existing_mirror(proj)
            warn_discarded_edits(proj.prefix, pulled_over, written)
            # Only these: a snapshot of another task would hide an edit waiting there.
            state["mirror_snapshot"] = {g: mirror_snapshot(written[g]) for g in only if g in written}
            save_task_state(proj, state, only)
            log.info(f"  {len(tasks)} block(s) → {proj.mirror_file} | {commented} comment(s) | {pushed} push(es)")
            return True

        save_ids(proj, state, dry_run)

        mirror = build_mirror(proj, tasks, carried, gid_to_lid)

        if new_gids or removed_gids:
            changes = ["\n## Changes This Sync\n"]
            for gid in new_gids:
                t = next(x for x in tasks if x["gid"] == gid)
                changes.append(f"- NEW: {t.get('_local_id','?')} — {t['name']}")
            for gid in removed_gids:
                lid = state["tasks"].get(gid, gid)
                log.info(f"  [{proj.prefix}] Removed from mirror: {lid} ({gid})")
                changes.append(f"- REMOVED (likely completed): {lid}")
            mirror += "\n" + "\n".join(changes)

        mirror += priorities_table(tasks)

        if not dry_run:
            proj.mirror_file.write_text(mirror)
            log.info(f"  Mirror → {proj.mirror_file}")
            written = parse_existing_mirror(proj)
            warn_discarded_edits(proj.prefix, pulled_over, written)
            state["mirror_snapshot"] = {g: mirror_snapshot(e) for g, e in written.items()}
            save_ids(proj, state, dry_run)
        else:
            log.info(f"  [DRY-RUN] Mirror would be written to {proj.mirror_file}")

        log.info(f"  {len(new_gids)} new | {len(removed_gids)} removed | {commented} comment(s) | {pushed} push(es)")
        return True

    except Exception as e:
        log.error(f"  FAILED: {e}")
        return False


def projects_of_task(gid: str, projects: list) -> tuple:
    """(task, the registered projects it is in). The task carries only what edit_task needs."""
    task = _get(f"/tasks/{gid}", {
        "opt_fields": "name,completed,modified_at,memberships.project.gid"})["data"]
    return task, [p for p in projects if _in_project(task, p)]


def sync_tasks(gids: list, prefix: str = "", dry_run=False) -> bool:
    """Sync the given tasks in every registered project they are in, or in one."""
    projects = discover_projects(filter_prefix=prefix or None, include_inactive=True, quiet=True)
    chosen, ok = {}, True
    for gid in dict.fromkeys(gids):
        try:
            _, homes = projects_of_task(gid, projects)
        except requests.RequestException as e:
            log.error(f"Could not read task {gid}: {e}")
            ok = False
            continue
        if not homes:
            log.error(f"Task {gid} is not in {prefix or 'any registered project'}")
            ok = False
        for p in homes:
            chosen.setdefault(p.prefix, (p, []))[1].append(gid)
    for p, only in chosen.values():
        ok = sync_project(p, dry_run=dry_run, only=only) and ok
    return ok


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

def write_registry(projects: list, results: dict):
    lines = [
        "# Studio Project Registry",
        f"Last updated: {TODAY}",
        "",
        "| Prefix | Name | Path | Asana GID | Status |",
        "|--------|------|------|-----------|--------|",
    ]
    for p in projects:
        status = "OK" if results.get(p.prefix) else "FAILED"
        lines.append(f"| {p.prefix} | {p.name} | `{p.root}` | {p.gid} | {status} |")
    (STUDIO_DIR / "projects.md").write_text("\n".join(lines) + "\n")


# ---------------------------------------------------------------------------
# Task creation (--create-task)
# ---------------------------------------------------------------------------

def _asana_modified(gid: str) -> str:
    """A task's modified_at, trimmed to the mirror's precision; "" if unreadable."""
    try:
        return (_get(f"/tasks/{gid}", {"opt_fields": "modified_at"})["data"]
                .get("modified_at") or "")[:19]
    except Exception:
        return ""


def restamp_after_own_write(home: ProjectConfig, gid: str, label: str,
                            before_mod: str, projects: list = None) -> list:
    """Mark our own write to an existing task as seen, in every project mirroring it.

    Writing to another task from the create path (a follow-up link, a
    dependency) bumps its modified_at. The next sync then reads Asana as newer
    and pulls, overwriting any mirror edit still waiting to be pushed — BSTD-904,
    where a Theme Status edit on the parent was lost. sync_project re-stamps the
    tasks it writes to for the same reason; this does it for the create path.

    A project is re-stamped only if it had already seen everything Asana held
    before our write (before_mod <= its last-sync stamp). Otherwise a genuine
    change is waiting to be pulled there and must stay newer.
    Returns the prefixes re-stamped.
    """
    if not before_mod:
        log.warning(f"  Could not read {label}'s modified time — its next sync may pull "
                    f"over a pending mirror edit")
        return []
    if projects is None:
        try:
            projects = discover_projects(quiet=True)
        except Exception:
            projects = []
    seen, done = set(), []
    # Asana's own modified_at after our write, not "now + 60s": a clock-based
    # stamp also hid any change made in the next minute. On 2026-12-17 a task
    # completed 11 seconds after a follow-up was created from it read as older
    # than the mirror, and the next sync moved it back out of DONE (BSTD-981).
    post_write = _asana_modified(gid)
    if not post_write:
        log.warning(f"  Could not read {label}'s modified time after the write — its next "
                    f"sync may pull over a pending mirror edit")
        return []
    for p in [home] + list(projects):
        if p.prefix in seen:
            continue
        seen.add(p.prefix)
        state = load_ids(p)
        if gid not in state.get("tasks", {}):
            continue
        times = state.setdefault("last_sync_times", {})
        if before_mod > times.get(gid, ""):
            continue  # Asana already had an unpulled change: let the pull win
        times[gid] = max(times.get(gid, ""), post_write)
        save_ids(p, state)
        done.append(p.prefix)
    return done


def create_task(project_gid: str, name: str, notes: str = '', assignee_gid: str = None,
                depends_on_gid: str = None, dry_run: bool = False) -> str:
    """
    Create a task in the given Asana project via bainbot, return the new task GID.
    Optionally set it as a dependency of depends_on_gid.
    """
    bad = validate_task_title(name) or validate_task_description(notes)
    if bad:
        raise ValueError(bad)

    payload = {
        "data": {
            "name": name,
            "projects": [project_gid],
            "workspace": WORKSPACE_GID,
        }
    }
    if notes:
        payload["data"]["notes"] = notes
    if assignee_gid:
        payload["data"]["assignee"] = assignee_gid

    if dry_run:
        log.info(f"  [DRY-RUN] Would create task: {name!r}")
        return "dry-run-gid"

    resp = _post("/tasks", payload)
    new_gid = resp["data"]["gid"]
    log.info(f"  Task created: {name!r} ({new_gid})")

    if depends_on_gid:
        _post(f"/tasks/{depends_on_gid}/addDependencies", {"data": {"dependencies": [new_gid]}})
        log.info(f"  Linked as dependency of {depends_on_gid}")

    return new_gid


def update_task(task_gid: str, name: str = None, notes: str = None,
                dry_run: bool = False, extra: dict = None) -> None:
    """
    Rewrite a task's name and/or notes in Asana via bainbot. `extra` is further
    task payload, already resolved, sent in the same write (see edit_task).

    Notes are deliberately read-only in the mirror — multi-line content does not
    survive the single-line FIELD_RE parser, so `_push_simple_fields` skips them
    and a mirror edit silently does nothing. This is the sanctioned way to change
    them without reaching for the Asana MCP, which runs as Mark's own account.

    Replaces the notes wholesale; read the current value first if you mean to
    amend rather than overwrite.
    """
    # The limit must not trap a correction. 21 existing studio descriptions are
    # already over it, and the whole point of --update-task is fixing a wrong or
    # misleading one: refusing a 1,400-char correction to a 3,500-char
    # description would leave the wrong text in place. So on an update, an
    # over-limit description is refused only when it is no shorter than the one
    # it replaces. Creation stays strict — there is nothing to improve on.
    if name is not None and validate_task_title(name):
        raise ValueError(validate_task_title(name))
    if notes is not None and validate_task_description(notes):
        current = ""
        try:
            current = (_get(f"/tasks/{task_gid}", {"opt_fields": "notes"})["data"]
                       .get("notes") or "")
        except Exception as e:
            log.warning(f"  Could not read the current description of {task_gid}: {e}")
        if len(notes.strip()) >= len(current.strip()):
            raise ValueError(
                f"{validate_task_description(notes)} The description it replaces is "
                f"{len(current.strip())} chars, so this is not a correction. Shorten it, or "
                f"put the detail in a comment.")
        log.info(f"  Description is over the {DESCRIPTION_MAX_CHARS}-char limit but shorter "
                 f"than the {len(current.strip())} chars it replaces — allowing the correction.")

    data = dict(extra or {})
    if name is not None:
        data["name"] = name
    if notes is not None:
        data["notes"] = notes
    if not data:
        raise ValueError("update_task needs a name or notes to set")

    if dry_run:
        for k, v in data.items():
            preview = v if not isinstance(v, str) or len(v) <= 60 else v[:60] + "…"
            log.info(f"  [DRY-RUN] Would set {k} on {task_gid} to {preview!r}")
        return

    _put(f"/tasks/{task_gid}", {"data": data})
    log.info(f"  Task {task_gid} updated: {', '.join(sorted(data))}")


def resolve_user(value: str) -> str:
    """'me', 'bot' or a user GID, as a GID. Raises ValueError for anything else."""
    value = (value or "").strip()
    gid = {"me": USER_GID, "bot": BAINBOT_GID}.get(value.lower(), value)
    if not gid:
        raise ValueError(f"{value!r} needs its GID set in studio/.env")
    if value.lower() not in ("me", "bot") and not value.isdigit():
        raise ValueError(f"{value!r} is not a user: use 'me', 'bot' or an Asana user GID")
    return gid


def _iso_date(value: str, what: str) -> str:
    try:
        if date.fromisoformat(value).isoformat() == value:
            return value
    except ValueError:
        pass
    raise ValueError(f"{what} takes a date as YYYY-MM-DD, got {value!r}")


def _head_lines(block: str) -> dict:
    """{key: whole line} for the mirror lines above the description."""
    head = block.partition("\n- **Notes:**")[0]
    return {_mirror_key(m.group(1)): m.group(0) for m in FIELD_RE.finditer(head)}


def _keep_pending(key: str, pending: str, snapshot: str, fresh_line: str, settled=()) -> str:
    """The line for a field still holding an unpushed mirror edit.

    A set-valued line is pushed as a whole set, so an edit to it is replayed onto
    what Asana holds now. Kept as it stands, it would remove a follower Asana
    added with our own write (a new assignee becomes one). `settled` holds the GIDs
    that write added or removed by name: for those, what Asana holds now stands.
    """
    label = fresh_line.split(":**", 1)[0] + ":** "
    if key not in ("tags", "followers", "dependencies", "dependents"):
        return label + pending
    want, was, now = _parse_refs(pending), _parse_refs(snapshot), _parse_refs(fresh_line[len(label):])
    merged = {g: n for g, n in now.items() if g in settled or g in want or g not in was}
    merged.update({g: n for g, n in want.items() if g not in was and g not in settled})
    return label + _fmt_refs([{"gid": g, "name": n} for g, n in merged.items()])


def refresh_mirror_block(p: ProjectConfig, task: dict, changed: set, before_mod: str,
                         followers_set=()) -> bool:
    """Bring one task's mirror block into line after our own write to it in Asana.

    `task` is the task as Asana holds it now. Its lines are rewritten, except one
    still holding a mirror edit nobody has pushed: that one waits for the next
    sync, unless it is a field this write set (`changed`). Followers are added and
    removed one by one, so a waiting edit to that line is kept except for the
    people this write named (`followers_set`). The snapshot follows,
    and the last-sync stamp moves to Asana's modified_at, so the next sync
    neither undoes the write nor pulls over a waiting edit. As in
    restamp_after_own_write, the stamp stays put when Asana already held a change
    this project had not pulled. Returns False when the task has no block here.
    """
    gid = task["gid"]
    state = load_ids(p)
    text = p.mirror_file.read_text() if p.mirror_file.exists() else ""
    span = _mirror_spans(text).get(gid)
    entry = parse_existing_mirror(p).get(gid)
    if not span or not entry:
        return False
    _annotate_task(task, p, state.get("custom_field_gid") or SHARED_FIELD_GID)
    snap    = state.get("mirror_snapshot", {}).get(gid) or {}
    pending = {k: v for k, v in local_edits(entry, snap).items() if k not in changed}
    fresh   = "\n".join(_task_lines(task, {gid: entry}, state.get("tasks", {})))
    fresh_lines = {k: l for k, l in _head_lines(fresh).items() if k not in SNAPSHOT_SKIP}

    head, sep, tail = text[span[0]:span[1]].partition("\n- **Notes:**")
    lines = head.split("\n")
    lines[0] = fresh.split("\n", 1)[0]
    at = {_mirror_key(m.group(1)): i for i, l in enumerate(lines) if (m := FIELD_RE.match(l))}
    missing = []
    for key, line in fresh_lines.items():
        if key in pending:
            line = _keep_pending(key, pending[key], snap[key], line,
                                 settled=followers_set if key == "followers" else ())
        if key in at:
            lines[at[key]] = line
        else:
            missing.append(line)    # --create-task writes a shorter block
    if missing:
        where = at.get("due", len(lines))
        lines[where:where] = missing
    if sep:     # the description ends at the LAST Blockers line, as in _split_description
        end = tail.rfind("\n- **Blockers:**")
        if end >= 0:
            tail = f" {(task.get('notes') or '').strip() or 'No notes.'}" + tail[end:]
    p.mirror_file.write_text(text[:span[0]] + "\n".join(lines) + sep + tail + text[span[1]:])

    raw = {k: FIELD_RE.match(l).group(2).strip() for k, l in fresh_lines.items()}
    state.setdefault("mirror_snapshot", {})[gid] = mirror_snapshot(
        {"_raw": raw, "due": task.get("due_on") or "none"})
    times = state.setdefault("last_sync_times", {})
    after = (task.get("modified_at") or "")[:19]
    if before_mod and after and gid in times and before_mod <= times[gid]:
        times[gid] = max(times[gid], after)
    save_task_state(p, state, [gid])
    return True


def _home_project(gid: str, homes: list, prefix: str = ""):
    """Which of a task's projects a section or custom field is looked up in: the one
    asked for, else the one whose prefix its local ID carries, else the first."""
    if prefix:
        home = next((p for p in homes if p.prefix == prefix), None)
        if not home:
            raise ValueError(f"the task is not in {prefix}")
        return home
    for p in homes:
        if re.fullmatch(rf"{re.escape(p.prefix)}-\d+", load_ids(p)["tasks"].get(gid) or ""):
            return p
    return homes[0] if homes else None


def edit_task(gid: str, name: str = None, notes: str = None, due: str = "", assignee: str = "",
              section: str = "", fields: list = None, add_followers: list = None,
              remove_followers: list = None, prefix: str = "", dry_run: bool = False) -> list:
    """Set fields on one existing task and bring its mirror block into line.

    "none" clears a due date, an assignee or a custom field. Everything is
    resolved before the first write, so a wrong name changes nothing (ValueError).
    Raises RuntimeError when Asana took only part of it. Returns the prefixes of
    the mirrors updated.
    """
    task, homes = projects_of_task(gid, discover_projects(include_inactive=True, quiet=True))
    home = _home_project(gid, homes, prefix)
    if (section or fields) and not home:
        raise ValueError("a section or custom field needs a registered project, and the task is in none")

    extra, changed = {}, set()
    if due:
        extra["due_on"] = None if due.lower() == "none" else _iso_date(due, "--task-due")
        changed.add("due")
    if assignee:
        extra["assignee"] = None if assignee.lower() == "none" else resolve_user(assignee)
        changed.add("assignee")
    if fields:
        extra["custom_fields"], labels = resolve_task_fields(home, fields, clear=True)
        changed |= {_mirror_key(spec.split("=", 1)[0]) for spec in fields}
        for label in labels:
            log.info(f"  {label}")
    section_gid = ""
    if section:
        by_name = {n.lower(): (n, g) for n, g in fetch_sections(home).items()}
        # DONE and completion go together, and completing needs a reason on record.
        if section.upper() == "DONE":
            raise ValueError("moving to DONE completes the task: use --complete-task with --reason")
        if section.lower() not in by_name:
            raise ValueError(f"{home.prefix} has no section {section!r}. "
                             f"Available: {', '.join(n for n, _ in by_name.values())}")
        if task.get("completed"):
            raise ValueError("the task is completed: use --reopen-task with --reason first")
        section, section_gid = by_name[section.lower()]
        changed.add("section")
    follow = [("addFollowers", [resolve_user(u) for u in add_followers or []]),
              ("removeFollowers", [resolve_user(u) for u in remove_followers or []])]
    # Not in `changed`: these are incremental, so a waiting mirror edit to the
    # Followers line still holds for everybody they do not name.
    if name is None and notes is None and not changed and not any(gids for _, gids in follow):
        raise ValueError("nothing to set")

    failed, wrote, followers_set = [], False, set()
    if name is not None or notes is not None or extra:
        update_task(gid, name=name, notes=notes, extra=extra, dry_run=dry_run)
        wrote = True
    steps = [(f"/tasks/{gid}/{path}", {"followers": gids}, path) for path, gids in follow if gids]
    if section_gid:
        steps.append((f"/sections/{section_gid}/addTask", {"task": gid}, f"section {section}"))
    for path, body, label in steps:
        if dry_run:
            log.info(f"  [DRY-RUN] Would set {label} on {gid}")
            continue
        try:
            _post(path, {"data": body})
            wrote = True
            followers_set |= set(body.get("followers", []))
            log.info(f"  Task {gid}: {label}")
        except requests.RequestException as e:
            failed.append(f"{label}: {e}")
    if dry_run:
        return []

    done = []
    if wrote:
        try:
            fresh = _get(f"/tasks/{gid}", {"opt_fields": TASK_OPT_FIELDS})["data"]
            for p in homes:
                if refresh_mirror_block(p, fresh, changed, (task.get("modified_at") or "")[:19],
                                        followers_set):
                    done.append(p.prefix)
                    log.info(f"  Mirror block updated in {p.prefix}")
        except (requests.RequestException, OSError) as e:
            failed.append(f"Asana has the change, but a mirror was not updated ({e}); "
                          f"the next sync pulls it")
    if failed:
        raise RuntimeError("; ".join(failed))
    return done


def assign_to_mark(task_gid: str) -> bool:
    """Give a bot's task to Mark. False, and nothing changed, when it is not the bot's
    any more: somebody else has it by now. Raises when Asana refuses."""
    if not USER_GID or not BAINBOT_GID:
        return False
    task = _get(f"/tasks/{task_gid}", {"opt_fields": "assignee.gid,completed"})["data"]
    if task.get("completed") or (task.get("assignee") or {}).get("gid") != BAINBOT_GID:
        return False
    _put(f"/tasks/{task_gid}", {"data": {"assignee": USER_GID}})
    return True


def set_looper_status(task_gid: str, status: str) -> bool:
    """Set one task's Looper Status directly, without a project sync.

    Returns False when the task's projects do not carry the field, which most do
    not. Raises when Asana refuses the write or its reply shows another value, so
    a caller never takes a lost status for a saved one. The mirrors pick the
    change up on their next sync, because the write makes Asana's copy newer.
    """
    fields = _get(f"/tasks/{task_gid}", {"opt_fields": "custom_fields.gid"})["data"].get("custom_fields") or []
    if not LOOPER_STATUS_FIELD_GID or not any(f.get("gid") == LOOPER_STATUS_FIELD_GID for f in fields):
        return False
    option = _get_looper_status_option_gid(status)
    if not option:
        raise ValueError(f"Looper Status has no option {status!r}")
    _put(f"/tasks/{task_gid}", {"data": {"custom_fields": {LOOPER_STATUS_FIELD_GID: option}}})
    after = _get(f"/tasks/{task_gid}",
                 {"opt_fields": "custom_fields.gid,custom_fields.enum_value.gid"})["data"]
    now = next((((f.get("enum_value") or {}).get("gid")) for f in after.get("custom_fields") or []
                if f.get("gid") == LOOPER_STATUS_FIELD_GID), None)
    if now != option:
        raise RuntimeError(f"Asana still shows another Looper Status on {task_gid}")
    return True


def create_subtasks(parent_gid: str, names: list, dry_run: bool = False) -> list:
    """
    Create subtasks under an existing Asana task via bainbot, in the order given.
    Subtasks are not added to any project, so they stay out of the task mirror.
    Returns the list of new subtask GIDs.
    """
    for name in names:
        bad = validate_task_title(name)
        if bad:
            raise ValueError(f"subtask {name!r}: {bad}")
    gids = []
    for name in names:
        if dry_run:
            log.info(f"  [DRY-RUN] Would create subtask: {name!r}")
            gids.append("dry-run-gid")
            continue
        resp = _post(f"/tasks/{parent_gid}/subtasks", {"data": {"name": name}})
        new_gid = resp["data"]["gid"]
        log.info(f"  Subtask created: {name!r} ({new_gid})")
        gids.append(new_gid)
    return gids


def add_to_project(task_gid: str, proj: "ProjectConfig", dry_run: bool = False) -> bool:
    """Add an existing task to a second project (multi-home it), via bainbot.

    It keeps its home project and local ID. This no longer queues a task for the
    looper, which works whatever is assigned to the bot (ADR 009).
    Returns False when the task is already in that project.
    """
    task = _get(f"/tasks/{task_gid}", {"opt_fields": "name,memberships.project.gid"})["data"]
    if any((m.get("project") or {}).get("gid") == proj.gid for m in task.get("memberships") or []):
        log.info(f"  {task.get('name', task_gid)!r} is already in {proj.prefix}")
        return False
    if dry_run:
        log.info(f"  [DRY-RUN] Would add {task.get('name', task_gid)!r} to {proj.prefix}")
        return True
    _post(f"/tasks/{task_gid}/addProject", {"data": {"project": proj.gid}})
    log.info(f"  Added {task.get('name', task_gid)!r} to {proj.prefix}")
    return True


def resolve_task_fields(proj: ProjectConfig, specs: list, clear: bool = False) -> tuple:
    """Turn --task-field "Name=Value" strings into a custom_fields payload.

    Returns ({field_gid: value}, ["Name: label", ...]). Read-only, so it runs in
    a dry run too: a field or option that does not resolve is refused before
    anything is created, never discovered after.

    enum takes an option name (case-insensitive); reference takes a task as a
    local ID, GID or URL, and the task must exist; text and number take the
    value as given; date takes YYYY-MM-DD; multi_enum takes option names and
    people takes users ('me', 'bot' or a GID), comma-separated, each replacing
    the whole set. A type Asana computes is refused, as are the two fields the
    sync owns. With `clear`, "none" empties the field, unless it is the name of
    an option.
    """
    if not specs:
        return {}, []
    settings = _get(f"/projects/{proj.gid}/custom_field_settings", {
        "opt_fields": "custom_field.gid,custom_field.name,custom_field.resource_subtype,"
                      "custom_field.type,custom_field.enum_options.gid,custom_field.enum_options.name,"
                      "custom_field.enum_options.enabled",
    })["data"]
    by_name = {(s["custom_field"].get("name") or "").strip().lower(): s["custom_field"]
               for s in settings}

    payload, labels = {}, []
    for spec in specs:
        if "=" not in spec:
            raise ValueError(f"--task-field {spec!r}: expected Name=Value")
        fname, value = (part.strip() for part in spec.split("=", 1))
        cf = by_name.get(fname.lower())
        if not cf:
            raise ValueError(f"--task-field: {proj.prefix} has no custom field {fname!r}. "
                             f"Fields: {', '.join(sorted(c['name'] for c in by_name.values()))}")
        if cf["gid"] in _managed_field_gids():
            raise ValueError(f"--task-field: {cf['name']} belongs to the sync and is not set by hand")
        ftype = _cf_type(cf)
        # A disabled option is listed by the API but refused on write, so
        # it is treated as absent here and caught before anything is created.
        options = {(o.get("name") or "").strip().lower(): o for o in cf.get("enum_options") or []
                   if o.get("enabled", True)}
        if (clear and value.lower() == "none" and "none" not in options
                and ftype in PUSHABLE_FIELD_TYPES | {"reference", "people"}):
            payload[cf["gid"]] = {"text": "", "multi_enum": [], "reference": [], "people": []}.get(ftype)
            labels.append(f"{cf['name']}: none")
        elif ftype in ("enum", "multi_enum"):
            wanted = [value] if ftype == "enum" else [v.strip() for v in value.split(",") if v.strip()]
            bad = [v for v in wanted if v.lower() not in options]
            if bad or not wanted:
                raise ValueError(f"--task-field: {cf['name']} has no option {(bad or [value])[0]!r}. "
                                 f"Options: {', '.join(o['name'] for o in options.values())}")
            gids = [options[v.lower()]["gid"] for v in wanted]
            payload[cf["gid"]] = gids[0] if ftype == "enum" else gids
            labels.append(f"{cf['name']}: {value}")
        elif ftype == "date":
            payload[cf["gid"]] = {"date": _iso_date(value, f"--task-field: {cf['name']}")}
            labels.append(f"{cf['name']}: {value}")
        elif ftype == "people":
            payload[cf["gid"]] = [resolve_user(u) for u in value.split(",") if u.strip()]
            labels.append(f"{cf['name']}: {value}")
        elif ftype == "reference":
            ref_gid = resolve_task_ref(value)
            if not ref_gid:
                raise ValueError(f"--task-field: cannot resolve {value!r} to a task for {cf['name']}")
            try:
                ref = _get(f"/tasks/{ref_gid}", {"opt_fields": "name,resource_subtype"})["data"]
            except Exception as e:
                raise ValueError(f"--task-field: {cf['name']} target {value!r} "
                                 f"({ref_gid}) cannot be read: {e}") from e
            payload[cf["gid"]] = [ref_gid]
            labels.append(f"{cf['name']}: {ref.get('name')} ({ref.get('resource_subtype')})")
        elif ftype == "text":
            payload[cf["gid"]] = value
            labels.append(f"{cf['name']}: {value}")
        elif ftype == "number":
            try:
                payload[cf["gid"]] = float(value)
            except ValueError:
                raise ValueError(f"--task-field: {cf['name']} is a number, got {value!r}")
            labels.append(f"{cf['name']}: {value}")
        else:
            raise ValueError(f"--task-field: {cf['name']} is a {ftype} field, which "
                             f"cannot be set")
    return payload, labels


def create_task_full(proj: ProjectConfig, name: str, section_name: str = "NEXT UP",
                     notes: str = "", due: str = "", assignee: str = "",
                     depends_on: str = "", follow_up_of: tuple = None,
                     fields: list = None, dry_run: bool = False) -> str:
    """
    Create a task in Asana, assign a local ID, place it in the correct section,
    and append it to the local mirror. Returns the local ID (e.g. NORE-042).

    The task is unassigned unless assignee names somebody. Assigning it to the
    bot means the looper works it in its next window (ADR 009), so that is said
    on purpose (--task-assignee bot), never by default. depends_on is the GID of a task the new one
    blocks; if linking it fails, the task exists but this raises.

    follow_up_of is (gid, label) of the task this one follows up. The new
    task's description then opens "Follow-up to {label}." with the label linked
    to that task, as Asana's own "Create follow-up task" does. Nothing is
    posted on the original: a comment there notifies all its collaborators.
    """
    from datetime import datetime

    bad = validate_task_title(name) or validate_task_description(notes)
    if bad:
        raise ValueError(bad)

    # 1. Resolve section GID
    sections = fetch_sections(proj)
    section_name_upper = section_name.upper()
    section_gid = sections.get(section_name_upper)
    if not section_gid:
        available = ", ".join(sections.keys())
        raise ValueError(f"Section '{section_name_upper}' not found in {proj.prefix}. Available: {available}")

    # 2. Create in Asana
    assignee_gid = assignee
    payload = {
        "data": {
            "name": name,
            "projects": [proj.gid],
            "workspace": WORKSPACE_GID,
        }
    }
    if assignee_gid:
        payload["data"]["assignee"] = assignee_gid
    if follow_up_of:
        # html_notes, not notes: only rich text can carry a task link. The link
        # markup matches _link_task_ids, so the label stays visible as the ID.
        fu_gid, fu_label = follow_up_of
        lead = (f'Follow-up to <a data-asana-gid="{fu_gid}" data-asana-dynamic="false">'
                f'{html_escape(fu_label, quote=False)}</a>.')
        body = lead + (f"\n\n{html_escape(notes, quote=False)}" if notes else "")
        payload["data"]["html_notes"] = f"<body>{body}</body>"
        notes = f"Follow-up to {fu_label}." + (f" {notes}" if notes else "")
    elif notes:
        payload["data"]["notes"] = notes
    if due:
        payload["data"]["due_on"] = due
    # Set in the create call itself, so a field Asana rejects means no task,
    # not a task missing its fields.
    field_payload, field_labels = resolve_task_fields(proj, fields or [])
    if field_payload:
        payload["data"]["custom_fields"] = field_payload

    if dry_run:
        log.info(f"  [DRY-RUN] Would create task: {name!r} in {proj.prefix}/{section_name_upper}, "
                 f"{f'assigned to {assignee_gid}' if assignee_gid else 'unassigned'}"
                 + (f", blocking {depends_on}" if depends_on else "")
                 + (f", following up {follow_up_of[1]}" if follow_up_of else "")
                 + (f", with {'; '.join(field_labels)}" if field_labels else ""))
        return f"{proj.prefix}-DRY"

    # Read before ANY write: the create itself may link the parent, and a
    # modified_at read afterwards would already include our own bump.
    before_dep = _asana_modified(depends_on) if depends_on else ""
    before_fu  = _asana_modified(follow_up_of[0]) if follow_up_of else ""

    resp = _post("/tasks", payload)
    new_gid = resp["data"]["gid"]
    log.info(f"  Task created in Asana: {name!r} ({new_gid})")
    for label in field_labels:
        log.info(f"  Field set: {label}")

    # 3. Move to section
    _post(f"/sections/{section_gid}/addTask", {"data": {"task": new_gid}})
    log.info(f"  Placed in section: {section_name_upper}")

    # 4. Assign local ID
    state = load_ids(proj)
    field_gid = state.get("custom_field_gid") or SHARED_FIELD_GID
    lid = _next_lid(state, proj.prefix)
    state["tasks"][new_gid] = lid
    save_ids(proj, state, dry_run=False)
    if field_gid:
        try:
            _put(f"/tasks/{new_gid}", {"data": {"custom_fields": {field_gid: lid}}})
            log.info(f"  Local ID set: {lid}")
        except Exception as e:
            log.warning(f"  Could not write Local ID to Asana: {e}")

    # 5. Link the task it blocks. Fail loudly: a silently missing dependency is
    # how BSTD-819 went unnoticed.
    if depends_on:
        try:
            _post(f"/tasks/{depends_on}/addDependencies", {"data": {"dependencies": [new_gid]}})
            log.info(f"  Linked as dependency of {depends_on}")
        except Exception as e:
            raise RuntimeError(f"Created {lid} ({new_gid}) but could not make it block "
                               f"{depends_on}: {e}") from e
        restamp_after_own_write(proj, depends_on, depends_on, before_dep)

    # 6. No comment on the original. Asana notifies every collaborator of a
    # comment, so a "Follow-up: {ID}" story there pinged Mark for each follow-up
    # created on a task he follows (BSTD-906). The link lives in the new task's
    # description only. The re-stamp stays: the description links the parent,
    # and a parent bumped by that must not read as an Asana-side change.
    if follow_up_of:
        restamp_after_own_write(proj, follow_up_of[0], follow_up_of[1], before_fu)

    if not assignee_gid:
        assignee_name = ""
    elif assignee_gid == BAINBOT_GID:
        assignee_name = ASSIGNEE_NAME
    else:
        try:
            assignee_name = _get(f"/users/{assignee_gid}", {"opt_fields": "name"})["data"]["name"]
        except Exception:
            assignee_name = assignee_gid

    # 7. Append to mirror
    today = date.today().isoformat()
    now = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    permalink = f"https://app.asana.com/1/{WORKSPACE_GID}/project/{proj.gid}/task/{new_gid}"
    entry = "\n".join([
        f"### {lid} — {name}",
        f"- **Local ID:** {lid}",
        f"- **Asana ID:** {new_gid}",
        f"- **Section:** {section_name_upper}",
        f"- **Due:** {due if due else 'none'}",
        f"- **Start:** none",
        f"- **Assignee:** {f'{assignee_name} ({assignee_gid})' if assignee_gid else 'none'}",
        f"- **Assignee Status:** {'inbox' if assignee_gid else 'none'}",
        f"- **Tags:** none",
        f"- **Followers:** none",
        f"- **Dependencies:** none",
        f"- **Dependents:** {f'{depends_on} ({depends_on})' if depends_on else 'none'}",
        f"- **Notes:** {notes if notes else 'none'}",
        f"- **Blockers:** None identified.",
        f"- **Progress:** Checked {TODAY}.",
        f"- **Comments:** none",
        f"- **Modified:** {now}",
        f"- **URL:** {permalink}",
        "",
    ])

    mirror = proj.mirror_file
    if mirror.exists():
        content = mirror.read_text()
        # Insert before the summary table (last --- block) or append
        if "\n---\n" in content:
            insert_at = content.rfind("\n---\n")
            content = content[:insert_at] + "\n" + entry + content[insert_at:]
        else:
            content = content.rstrip() + "\n\n" + entry
        mirror.write_text(content)
        log.info(f"  Appended to mirror: {mirror}")
    else:
        log.warning(f"  Mirror not found at {mirror} — run sync to generate it")

    log.info(f"\n  Created: {lid} — {name}")
    log.info(f"  Section: {section_name_upper} | Project: {proj.prefix}")
    return lid


# ---------------------------------------------------------------------------
# Project scaffold (--create)
# ---------------------------------------------------------------------------

def scaffold_project(name, prefix, path, template_gid, extra_members=None, dry_run=False, yes=False):
    global _scaffold_mode
    path = Path(path).expanduser().resolve()
    log.info(f"\n=== Creating project: {name} ({prefix}) ===")
    if ASANA_USER_PAT:
        log.info(f"  Using Mark's API token for project creation")
    else:
        log.warning("  ASANA_USER_PAT not set — project will be owned by bainbot. Add it to .env.")
    _scaffold_mode = True
    try:
        _scaffold_project_inner(name, prefix, path, template_gid, extra_members, dry_run, yes)
    finally:
        _scaffold_mode = False


def _scaffold_project_inner(name, prefix, path, template_gid, extra_members=None, dry_run=False, yes=False):

    if not template_gid:
        log.error("No template project GID. Set ASANA_TEMPLATE_PROJECT_GID in .env or use --template.")
        sys.exit(1)

    # 0. Pre-flight checks — detect conflicts before touching Asana
    registry = load_projects_registry()
    for entry in registry:
        if entry.get("prefix", "").upper() == prefix.upper():
            log.error(f"  Prefix '{prefix}' already in use by: {entry.get('path')} (GID: {entry.get('gid', 'unknown')})")
            log.error("  Use a different prefix or remove the existing entry from projects.json.")
            sys.exit(1)
        if str(path) == entry.get("path"):
            log.error(f"  Path '{path}' already registered (GID: {entry.get('gid', 'unknown')})")
            sys.exit(1)
        if entry.get("name", "").lower() == name.lower():
            log.error(f"  Project name '{name}' already exists at: {entry.get('path')} (GID: {entry.get('gid', 'unknown')})")
            sys.exit(1)

    # Also check Asana for an existing project with this name in the workspace
    log.info(f"  Checking Asana for existing projects named '{name}'...")
    workspace_gid = _get("/users/me", params={"opt_fields": "workspaces"})["data"]["workspaces"][0]["gid"]
    search = _get(f"/workspaces/{workspace_gid}/projects", params={"opt_fields": "name,gid", "limit": 100})
    for proj in search.get("data", []):
        if proj.get("name", "").lower() == name.lower():
            log.error(f"  Asana already has a project named '{name}' (GID: {proj['gid']})")
            log.error(f"  URL: https://app.asana.com/0/{proj['gid']}/list")
            log.error("  To use it, register it manually in projects.json instead of creating a new one.")
            sys.exit(1)
    log.info("  Pre-flight checks passed.")

    # 1. Duplicate template
    log.info(f"  Duplicating template {template_gid}...")
    if not dry_run:
        resp = _post(f"/projects/{template_gid}/duplicate", {"data": {
            "name": name,
            "include": ["notes"],
        }})
        job_gid = resp["data"]["gid"]
        log.info(f"  Job started: {job_gid} — waiting...")
        project_ref = _wait_for_job(job_gid)
        new_gid = project_ref["gid"]
        log.info(f"  Project created: {new_gid}")
    else:
        log.info(f"  [DRY-RUN] Would duplicate template → '{name}'")
        new_gid = "DRY-RUN-GID"

    # 2. Delete placeholder tasks (with confirmation gate)
    if not dry_run:
        tasks = _get(f"/projects/{new_gid}/tasks", params={"opt_fields": "gid"}).get("data", [])
        if tasks:
            if not yes:
                proj_data = _get(f"/projects/{new_gid}", params={"opt_fields": "name,created_at"}).get("data", {})
                created_at = proj_data.get("created_at", "unknown")[:10]
                print(f"\n  ⚠️  About to delete {len(tasks)} task(s) from:")
                print(f"       Name:    {name}")
                print(f"       GID:     {new_gid}")
                print(f"       Created: {created_at}")
                print(f"       URL:     https://app.asana.com/0/{new_gid}/list")
                confirm = input(f"\n  Type the project GID to confirm deletion: ").strip()
                if confirm != new_gid:
                    log.error("  GID did not match — aborting task deletion. Project was created but tasks were not cleared.")
                    log.error(f"  Re-run with --yes to skip this gate, or clear tasks manually.")
                    sys.exit(1)
            log.info(f"  Deleting {len(tasks)} placeholder task(s)...")
            for task in tasks:
                _delete(f"/tasks/{task['gid']}")
        else:
            log.info("  No placeholder tasks to delete.")
    else:
        log.info("  [DRY-RUN] Would delete placeholder tasks")

    # 3. Add members (bainbot must be a member so sync can read tasks)
    members = [m for m in ([BAINBOT_GID, USER_GID] + (extra_members or [])) if m]
    if not dry_run:
        _post(f"/projects/{new_gid}/addMembers", {"data": {"members": members}})
        log.info(f"  Added {len(members)} member(s)")
    else:
        log.info(f"  [DRY-RUN] Would add members: {members}")

    # 4. Scaffold local directory
    log.info(f"  Scaffolding {path} ...")
    if not dry_run:
        claude_dir = path / ".claude"
        claude_dir.mkdir(parents=True, exist_ok=True)

        ids_file = path / "asana-ids.json"
        if not ids_file.exists():
            ids_file.write_text(json.dumps({
                "tasks": {}, "next_seq": 1,
                "last_sync_times": {}, "posted_progress": {},
            }, indent=2) + "\n")

        asana_block = (
            f"\n## Asana\n\n"
            f"ASANA_PROJECT_GID: {new_gid}\n"
            f"ASANA_TASK_PREFIX: {prefix}\n"
            f"ASANA_PROJECT_NAME: {name}\n"
        )
        claude_md = path / "CLAUDE.md"
        if claude_md.exists():
            existing = claude_md.read_text()
            if "ASANA_PROJECT_GID" not in existing:
                claude_md.write_text(existing.rstrip() + "\n" + asana_block)
        else:
            claude_md.write_text(f"# {name}\n{asana_block}")

        registry = load_projects_registry()
        paths_in_registry = [e["path"] for e in registry]
        if str(path) not in paths_in_registry:
            registry.append({"path": str(path), "status": "active", "gid": new_gid, "prefix": prefix, "name": name})
            PROJECTS_FILE.write_text(json.dumps(registry, indent=2) + "\n")
            log.info(f"  Registered in {PROJECTS_FILE}")
    else:
        log.info(f"  [DRY-RUN] Would scaffold {path}/.claude/ and update CLAUDE.md + projects.json")

    # 5. Attach custom fields + initial sync
    if not dry_run:
        proj = ProjectConfig(name=name, root=path, gid=new_gid, prefix=prefix)
        setup_project_fields(proj, dry_run=False)
        sync_project(proj, dry_run=False)

    log.info(f"\n=== Done ===")
    log.info(f"  Name:   {name}")
    log.info(f"  Prefix: {prefix}")
    log.info(f"  GID:    {new_gid}")
    log.info(f"  Path:   {path}")
    log.info(f"  URL:    https://app.asana.com/0/{new_gid}/list")
    log.info(f"\n  ⚠️  Set the custom project icon manually in Asana — the API cannot copy it.")


# ---------------------------------------------------------------------------
# Read a single task (--get-task)
# ---------------------------------------------------------------------------

TASK_URL_GID = re.compile(r'/task/(\d+)')
LOCAL_ID_RE  = re.compile(r'^[A-Z][A-Z0-9-]*-\d+$')


def _local_id_maps() -> tuple:
    """Build gid→local ID and local ID→gid maps from every registered project's asana-ids.json.

    Includes paused/archived projects: a link can point at a task in any of them.
    """
    gid_to_lid, lid_to_gid = {}, {}
    for entry in load_projects_registry():
        ids_file = Path(entry["path"]).expanduser() / "asana-ids.json"
        try:
            tasks = json.loads(ids_file.read_text()).get("tasks") or {}
        except (OSError, ValueError):
            continue
        for gid, lid in tasks.items():
            if isinstance(lid, str) and LOCAL_ID_RE.match(lid):
                gid_to_lid.setdefault(gid, lid)
                lid_to_gid.setdefault(lid, gid)
    return gid_to_lid, lid_to_gid


def resolve_task_ref(ref: str, lid_to_gid: dict = None) -> str:
    """Turn an Asana task URL, a bare GID, or a local ID (e.g. BD-152) into a task GID.

    Returns None when the reference cannot be resolved.
    """
    ref = (ref or "").strip()
    m = TASK_URL_GID.search(ref)
    if m:
        return m.group(1)
    if ref.isdigit():
        return ref
    if LOCAL_ID_RE.match(ref.upper()):
        if lid_to_gid is None:
            lid_to_gid = _local_id_maps()[1]
        return lid_to_gid.get(ref.upper())
    return None


def format_task(task: dict, stories: list, gid_to_lid: dict) -> str:
    """Render a task as markdown for an agent to read. Includes bainbot's comments too:
    earlier looper progress notes are context, unlike in the mirror."""
    gid = task.get("gid", "")
    looper = next((f.get("display_value") for f in task.get("custom_fields") or []
                   if f.get("gid") == LOOPER_STATUS_FIELD_GID), None)
    lines = [
        f"### {gid_to_lid.get(gid, 'no local ID')} — {task.get('name', '')}",
        f"- **Asana ID:** {gid}",
        f"- **Completed:** {'yes' if task.get('completed') else 'no'}",
        f"- **Projects:** {', '.join(p.get('name', '') for p in task.get('projects') or []) or 'none'}",
        f"- **Assignee:** {(task.get('assignee') or {}).get('name', 'none')}",
        f"- **Due:** {task.get('due_on') or 'none'}",
    ]
    if looper:
        lines.append(f"- **Looper Status:** {looper}")
    parent = task.get("parent")
    if parent:
        lines.append(f"- **Parent:** {gid_to_lid.get(parent.get('gid'), parent.get('gid'))} — {parent.get('name', '')}")
    lines.append(f"- **URL:** {task.get('permalink_url', '')}")
    lines += ["", "#### Notes", (task.get("notes") or "").strip() or "No notes."]
    comments = [s for s in stories if s.get("resource_subtype") == "comment_added"
                and (s.get("text") or "").strip()]
    lines += ["", "#### Comments"]
    if not comments:
        lines.append("none")
    for s in comments:
        author = (s.get("created_by") or {}).get("name", "Unknown")
        ref = f"[{s['gid']}] " if s.get("gid") else ""
        lines.append(f"- {ref}{(s.get('created_at') or '')[:10]} {author}: {s['text'].strip()}")
    return "\n".join(lines)


def get_task(ref: str) -> int:
    """Print a task read via bainbot. Read-only. Returns a process exit code."""
    gid_to_lid, lid_to_gid = _local_id_maps()
    gid = resolve_task_ref(ref, lid_to_gid)
    if not gid:
        print(f"ERROR: could not resolve '{ref}' to an Asana task GID "
              f"(expected a task URL, a numeric GID, or a registered local ID)", file=sys.stderr)
        return 1
    try:
        task = _get(f"/tasks/{gid}", {
            "opt_fields": "name,notes,completed,due_on,permalink_url,assignee.name,"
                          "projects.name,parent.name,custom_fields.gid,custom_fields.display_value",
        })["data"]
    except requests.HTTPError as e:
        code = e.response.status_code if e.response is not None else "?"
        print(f"ERROR: Asana returned HTTP {code} for task {gid} "
              f"(404/403 usually means bainbot is not a member of that task's project)", file=sys.stderr)
        return 1
    except requests.RequestException as e:
        print(f"ERROR: could not reach Asana for task {gid}: {e}", file=sys.stderr)
        return 1
    print(format_task(task, fetch_stories(gid), gid_to_lid))
    return 0


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

# What one run does. Each has its own branch in main(), and the first to match wins.
MODES = ("--get-task", "--task", "--add-to-project", "--delete-comment", "--complete-task",
         "--reopen-task", "--update-task", "--comment", "--create", "--create-subtask",
         "--create-task", "--setup")


def _refuse_mixed_modes(parser, args) -> None:
    """One mode per run, or exit 2.

    Unattended runs may call `sync.py --comment *`, `--complete-task *` and
    `--get-task *` outside their sandbox. A second mode on the same line would turn
    that into a sync or an edit they are not allowed. So would a mode given an empty
    value: it matched no branch and fell through to a sync of every project.
    """
    values = {m: getattr(args, m[2:].replace("-", "_")) for m in MODES}
    given = [m for m, v in values.items() if v is not None and v is not False]
    if len(given) > 1:
        parser.error(f"{' and '.join(given)} cannot be combined: run them one at a time")
    if given and values[given[0]] == "":
        parser.error(f"{given[0]} needs a value; it was given an empty one")
    if args.comment_text and not args.comment:
        parser.error("--comment-text goes with --comment and --task-gid; nothing was posted")


def main():
    parser = argparse.ArgumentParser(description="Studio Asana sync")
    parser.add_argument("--project", metavar="PREFIX",
                        help="Target a single project by its ASANA_TASK_PREFIX (e.g. MCF)")
    parser.add_argument("--task", metavar="TASK,TASK", default=None,
                        help="Sync only these tasks (local IDs, GIDs or URLs, comma-separated): "
                             "nothing else is read, pushed or rewritten")
    parser.add_argument("--setup", action="store_true",
                        help="Create and attach custom fields, write GIDs to asana-ids.json, then exit")
    parser.add_argument("--dry-run", action="store_true",
                        help="Discover and preview — no writes to mirrors or Asana")
    parser.add_argument("--create", action="store_true",
                        help="Scaffold a new project from the Asana template")
    parser.add_argument("--name", metavar="NAME",
                        help="Project name (required with --create)")
    parser.add_argument("--prefix", metavar="PREFIX",
                        help="Task ID prefix, e.g. MUR (required with --create)")
    parser.add_argument("--path", metavar="PATH",
                        help="Local project directory (required with --create)")
    parser.add_argument("--template", metavar="GID",
                        help="Override template project GID (default: ASANA_TEMPLATE_PROJECT_GID in .env)")
    parser.add_argument("--members", metavar="GID,GID",
                        help="Extra workspace member GIDs to add, comma-separated")
    parser.add_argument("--yes", action="store_true",
                        help="Skip the task-deletion confirmation gate (for scripted use)")
    parser.add_argument("--create-task", action="store_true",
                        help="Create a new task in a project (use with --project, --task-name)")
    parser.add_argument("--task-name", metavar="NAME",
                        help="Task name (required with --create-task)")
    parser.add_argument("--task-notes", metavar="NOTES", default="",
                        help=f"Task description (optional with --create-task). "
                             f"Refused over {DESCRIPTION_MAX_CHARS} chars — see "
                             f"docs/utilities/new-task.md")
    parser.add_argument("--task-section", metavar="SECTION", default="",
                        help="Section to place the task in (--create-task default: NEXT UP), "
                             "or with --update-task to move it to")
    parser.add_argument("--task-due", metavar="YYYY-MM-DD", default="",
                        help="Due date for the task. With --update-task, 'none' clears it")
    parser.add_argument("--task-assignee", metavar="GID", default="",
                        help="Assignee GID for --create-task (default: nobody). 'me' is "
                             "ASANA_USER_GID; 'bot' gives it to DevBot, which means the "
                             "looper works it in its next window. With --update-task, "
                             "'none' unassigns")
    parser.add_argument("--add-follower", metavar="USER", action="append", default=[],
                        help="With --update-task: add a follower ('me', 'bot' or a GID). Repeatable")
    parser.add_argument("--remove-follower", metavar="USER", action="append", default=[],
                        help="With --update-task: remove a follower. Repeatable")
    parser.add_argument("--task-depends-on", metavar="GID", default="",
                        help="GID of the task this new task unblocks (optional)")
    parser.add_argument("--task-field", metavar="NAME=VALUE", action="append", default=[],
                        help="With --create-task or --update-task: set a custom field. "
                             "Repeatable. Enum takes an option name, reference a task "
                             "(local ID, GID or URL), date YYYY-MM-DD, text and number the "
                             "value, multi-enum and people a comma-separated list. "
                             "With --update-task, 'none' clears it. "
                             "Refused before any write if it does not resolve")
    parser.add_argument("--follow-up-of", metavar="TASK", default="",
                        help="With --create-task: the task this one follows up (local ID, "
                             "GID or URL). Its description opens with a link to that task, "
                             "nothing is posted on that task, "
                             "and --project defaults to that task's project")
    parser.add_argument("--add-to-project", metavar="PREFIX", default=None,
                        help="Add the task(s) given with --task-gid to another project, "
                             "keeping their home project. --task-gid takes local IDs, GIDs or URLs, "
                             "comma-separated")
    parser.add_argument("--update-task", action="store_true",
                        help="Change one existing task (--task-gid) and its mirror block, with "
                             "any of --task-name, --task-notes, --task-due, --task-assignee, "
                             "--task-section, --task-field, --add-follower, --remove-follower")
    parser.add_argument("--complete-task", metavar="TASK", default=None,
                        help="Tick a task off (local ID, GID or URL) with --reason; posts the "
                             "reason as a silent comment. Refused with open subtasks")
    parser.add_argument("--reopen-task", metavar="TASK", default=None,
                        help="Undo --complete-task (local ID, GID or URL) with --reason")
    parser.add_argument("--reason", metavar="TEXT", default="",
                        help="Why the task is done, or reopened: one line")
    parser.add_argument("--create-subtask", action="store_true",
                        help="Create subtasks under an existing task (use with --task-gid and --subtask-name)")
    parser.add_argument("--subtask-name", metavar="NAME", action="append", default=[],
                        help="Subtask name (repeatable; created in the order given)")
    parser.add_argument("--comment", action="store_true",
                        help="Post a comment to an Asana task via bainbot (use with --task-gid and --comment-text)")
    parser.add_argument("--task-gid", metavar="GID", default="",
                        help="The task to act on: a local ID, GID or URL (required with "
                             "--comment, --update-task and --create-subtask)")
    parser.add_argument("--story-gid", metavar="GID", default="",
                        help="With --comment: edit this existing bainbot comment in place "
                             "instead of posting a second one (how a note is corrected)")
    parser.add_argument("--replace-story", metavar="GID", default="",
                        help="With --comment: post the note afresh, then delete this earlier "
                             "bainbot comment. For a correction that must notify, since an "
                             "edited comment never raises a mention")
    parser.add_argument("--delete-comment", metavar="GID", default=None,
                        help="Delete one bainbot comment by its story GID (shown in brackets "
                             "by --get-task). Refused for a comment bainbot did not write")
    parser.add_argument("--where-story-gid", metavar="GID", default="",
                        help="With --comment and --story-gid: the note's separate Where: "
                             "comment, edited in place alongside the summary")
    parser.add_argument("--comment-text", metavar="TEXT", default="",
                        help="Comment text to post (required with --comment). "
                             "Supports the review-note format: a leading @mark "
                             "becomes a real Asana @-mention, and || separates "
                             "blocks. See docs/utilities/asana-comments.md")
    parser.add_argument("--get-task", metavar="REF",
                        help="Read-only: print one task (notes + comments) via bainbot. "
                             "REF is an Asana task URL, a GID, or a local ID like BD-152")
    args = parser.parse_args()
    _refuse_mixed_modes(parser, args)

    if not ASANA_PAT:
        log.error("ERROR: ASANA_PAT not set. Add it to ~/dev/bain-studio/studio/.env")
        sys.exit(2)
    if not WORKSPACE_GID or not BAINBOT_GID:
        log.error("ERROR: ASANA_WORKSPACE_GID and ASANA_BAINBOT_GID must be set in .env")
        sys.exit(2)

    if args.get_task:
        sys.exit(get_task(args.get_task))

    if args.task is not None:
        refs = [r.strip() for r in args.task.split(",") if r.strip()]
        lid_to_gid = _local_id_maps()[1]
        gids = [resolve_task_ref(r, lid_to_gid) for r in refs]
        bad = [r for r, g in zip(refs, gids) if not g]
        if bad or not refs:
            parser.error(f"--task: cannot resolve {', '.join(map(repr, bad)) or 'an empty list'} to a task")
        sys.exit(0 if sync_tasks(gids, prefix=args.project or "", dry_run=args.dry_run) else 1)

    if args.task_gid and (args.comment or args.update_task or args.create_subtask):
        gid = resolve_task_ref(args.task_gid)
        if not gid:
            parser.error(f"--task-gid: cannot resolve {args.task_gid!r} to a task")
        args.task_gid = gid

    if args.add_to_project:
        refs = [r for r in (args.task_gid or "").split(",") if r.strip()]
        if not refs:
            parser.error("--add-to-project requires --task-gid (a local ID, GID or URL)")
        projects = discover_projects(filter_prefix=args.add_to_project.upper(), quiet=True)
        if not projects:
            log.error(f"No project found with prefix '{args.add_to_project}'.")
            sys.exit(1)
        lid_to_gid = _local_id_maps()[1]
        failed = False
        for ref in refs:
            gid = resolve_task_ref(ref, lid_to_gid)
            if not gid:
                log.error(f"Cannot resolve {ref!r} to a task")
                failed = True
                continue
            add_to_project(gid, projects[0], dry_run=args.dry_run)
        sys.exit(1 if failed else 0)

    if args.delete_comment:
        try:
            delete_comment(args.delete_comment, dry_run=args.dry_run)
        except ValueError as e:
            log.error(f"Not deleting: {e}")
            sys.exit(1)
        except requests.HTTPError as e:
            log.error(f"Could not delete comment {args.delete_comment}: {e}")
            sys.exit(1)
        sys.exit(0)

    if args.complete_task or args.reopen_task:
        ref = args.complete_task or args.reopen_task
        gid = resolve_task_ref(ref)
        if not gid:
            parser.error(f"cannot resolve {ref!r} to a task")
        try:
            (complete_task if args.complete_task else reopen_task)(gid, args.reason, dry_run=args.dry_run)
        except ValueError as e:
            log.error(f"Not {'completing' if args.complete_task else 'reopening'} {ref}: {e}")
            sys.exit(1)
        sys.exit(0)

    if args.update_task:
        if not args.task_gid:
            parser.error("--update-task requires --task-gid")
        if not any([args.task_name, args.task_notes, args.task_due, args.task_assignee,
                    args.task_section, args.task_field, args.add_follower, args.remove_follower]):
            parser.error("--update-task requires something to set: --task-name, --task-notes, "
                         "--task-due, --task-assignee, --task-section, --task-field, "
                         "--add-follower or --remove-follower")
        try:
            edit_task(args.task_gid,
                      name=args.task_name or None, notes=args.task_notes or None,
                      due=args.task_due, assignee=args.task_assignee,
                      section=args.task_section, fields=args.task_field,
                      add_followers=args.add_follower, remove_followers=args.remove_follower,
                      prefix=args.project or "", dry_run=args.dry_run)
        except ValueError as e:
            log.error(f"Not updating {args.task_gid}: {e}")
            sys.exit(1)
        except (requests.RequestException, RuntimeError) as e:
            log.error(f"Update of {args.task_gid} failed: {e}")
            sys.exit(1)
        sys.exit(0)

    if args.comment:
        if not args.task_gid or not args.comment_text:
            parser.error("--comment requires --task-gid and --comment-text")
        # Same renderer as a Progress note, so a one-off comment gets the same
        # @mark mention and || block expansion. Mark's Asana inbox is filtered
        # to "Mentioned": a plain-text comment from any tool is invisible to him.
        bad = validate_progress_note(args.comment_text)
        if bad:
            log.error(f"Not posting: {bad}")
            sys.exit(1)
        # A bare task GID carries no project state, so --comment cannot find the
        # note it posted last time: without --story-gid it always posts afresh,
        # leaving the old note above the new one. Correcting a note means passing
        # the story GID this run prints.
        summary, _where = split_location(args.comment_text)
        if DONE_RE.match(_progress_plain(summary)):
            bad = validate_done_subtasks(summary, open_subtask_names(args.task_gid))
            if bad:
                log.error(f"Not posting: {bad}")
                sys.exit(1)
        new_story, where_story = post_note(args.task_gid, args.comment_text,
                                           args.story_gid, args.where_story_gid,
                                           dry_run=args.dry_run)
        if args.replace_story and new_story and not args.dry_run:
            try:
                _delete(f"/stories/{args.replace_story}")
                log.info(f"Deleted the earlier comment {args.replace_story}.")
            except Exception as e:
                log.warning(f"Posted the new comment but could not delete "
                            f"{args.replace_story} ({e}); remove it in Asana")
        hand_back(args.task_gid, summary, dry_run=args.dry_run)
        if args.story_gid:
            log.info(f"Edited comment {args.story_gid} on task {args.task_gid}.")
        elif not new_story:
            log.info(f"Commented on task {args.task_gid}.")
        else:
            log.info(f"Commented on task {args.task_gid} (story {new_story}). To correct "
                     f"this note, re-run with --story-gid {new_story}; without it a second "
                     f"comment is posted below the first.")
        sys.exit(0)

    if args.create:
        missing = [f for f, v in [("--name", args.name), ("--prefix", args.prefix), ("--path", args.path)] if not v]
        if missing:
            parser.error(f"--create requires: {', '.join(missing)}")
        extra = [m.strip() for m in args.members.split(",")] if args.members else []
        scaffold_project(
            name=args.name,
            prefix=args.prefix.upper(),
            path=args.path,
            template_gid=args.template or TEMPLATE_PROJECT_GID,
            extra_members=extra,
            dry_run=args.dry_run,
            yes=args.yes,
        )
        sys.exit(0)

    if args.create_subtask:
        if not args.task_gid:
            parser.error("--create-subtask requires --task-gid")
        if not args.subtask_name:
            parser.error("--create-subtask requires at least one --subtask-name")
        try:
            gids = create_subtasks(args.task_gid, args.subtask_name, dry_run=args.dry_run)
        except ValueError as e:
            log.error(f"Not creating subtasks: {e}")
            sys.exit(1)
        for gid in gids:
            print(gid)
        sys.exit(0)

    if args.create_task:
        if not args.task_name:
            parser.error("--create-task requires --task-name")
        follow_up_of = None
        if args.follow_up_of:
            gid_to_lid, lid_to_gid = _local_id_maps()
            fu_gid = resolve_task_ref(args.follow_up_of, lid_to_gid)
            if not fu_gid:
                parser.error(f"--follow-up-of: cannot resolve {args.follow_up_of!r} to a task")
            fu_lid = gid_to_lid.get(fu_gid)
            follow_up_of = (fu_gid, fu_lid or fu_gid)
            if not args.project and fu_lid:
                args.project = re.sub(r"-\d+$", "", fu_lid)
        if not args.project:
            parser.error("--create-task requires --project (the task prefix, e.g. BD)")
        projects = discover_projects(filter_prefix=args.project)
        if not projects:
            log.error(f"No project found with prefix '{args.project}'.")
            sys.exit(1)
        proj = projects[0]
        assignee = args.task_assignee
        if assignee == "me":
            if not USER_GID:
                parser.error("--task-assignee me needs ASANA_USER_GID in studio/.env")
            assignee = USER_GID
        elif assignee == "bot":
            assignee = BAINBOT_GID
        try:
            lid = create_task_full(
                proj=proj,
                name=args.task_name,
                section_name=args.task_section or "NEXT UP",
                notes=args.task_notes,
                due=args.task_due,
                assignee=assignee,
                depends_on=args.task_depends_on,
                follow_up_of=follow_up_of,
                fields=args.task_field,
                dry_run=args.dry_run,
            )
        except ValueError as e:
            log.error(f"Not creating task: {e}")
            sys.exit(1)
        except RuntimeError as e:
            log.error(str(e))
            sys.exit(1)
        print(lid)
        sys.exit(0)

    if args.setup:
        suffix = " [DRY-RUN]" if args.dry_run else ""
        log.info(f"=== Field setup{suffix} ===")
        projects = discover_projects(filter_prefix=args.project)
        if not projects:
            label = f"prefix '{args.project}'" if args.project else "any project"
            log.error(f"No projects discovered matching {label}.")
            sys.exit(1)
        for proj in projects:
            setup_project_fields(proj, dry_run=args.dry_run)
        log.info("\n=== Setup done ===")
        sys.exit(0)

    suffix = " [DRY-RUN]" if args.dry_run else ""
    log.info(f"=== Studio sync started{suffix} ===")

    projects = discover_projects(filter_prefix=args.project)
    if not projects:
        label = f"prefix '{args.project}'" if args.project else "any project"
        log.error(f"No projects discovered matching {label}.")
        log.info("Add ASANA_PROJECT_GID and ASANA_TASK_PREFIX to a project's CLAUDE.md.")
        sys.exit(1)

    log.info(f"{len(projects)} project(s) found:")
    for p in projects:
        log.info(f"  {p.prefix}: {p.name}")

    if not args.project:
        cleared = sweep_action_markers(dry_run=args.dry_run)
        if cleared:
            log.info(f"Cleared the retired '{ACTION_TAG_NAME}' tag from {cleared} task(s)")

    results = {}
    for proj in projects:
        results[proj.prefix] = sync_project(proj, dry_run=args.dry_run)

    if not args.dry_run and not args.project:
        write_registry(projects, results)
        log.info(f"\nRegistry written → {STUDIO_DIR / 'projects.md'}")

    failed = [k for k, ok in results.items() if not ok]
    if failed:
        log.error(f"\nFailed: {', '.join(failed)}")
        sys.exit(1)
    log.info(f"\n=== Done ===")


if __name__ == "__main__":
    main()
