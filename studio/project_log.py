#!/usr/bin/env python3
"""Project log: what each Claude session did, and what it cost in attention.

One Markdown log per project, kept with the project's documents rather than in
this repo. Asana holds the tasks and Harvest the hours; this holds the two
things neither records: how much of Mark's attention a session took, and how
long the same work would have taken without Claude.

The timings come from Claude Code's own transcripts, so nothing has to run
while a session is open. Mark runs several sessions at once, under more than
one account, so every ~/.claude*/projects directory is read: attention is
worked out on one timeline across all of them, and no minute counts twice.

    attention   for each message Mark sends, the time since the latest of
                Claude's last output in that session and Mark's previous message
                in any session. A gap over CAP counts as CAP; a session's
                opening message counts only if the gap before it is under CAP.
    length      first message to last activity, less breaks: a wait for Mark
                longer than CAP. Time Claude spends working is never a break.

CLI (studio/scripts/project-log):
    project-log timings                    this session, today
    project-log add --title T --estimate LOW LIKELY HIGH --body FILE
    project-log missing [--days 7]         sessions with no entry
    project-log path                       where this project's log is
"""

import argparse
import fcntl
import json
import os
import re
import sys
from collections import namedtuple
from datetime import date, datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import registry  # noqa: E402

CAP = timedelta(minutes=5)
MARKER = re.compile(r"<!-- project-log session=(\S+) date=(\d{4}-\d\d-\d\d) "
                    r"attention=([\d.]+) likely=([\d.]+) -->")
MONTH_ROW = re.compile(r"^\| ([A-Z][a-z]+ \d{4}) \|(.*)\|\s*$")
LOG_NAME = "project-log.md"

Message = namedtuple("Message", "time session queued")
Timings = namedtuple("Timings", "start end length breaks attention messages "
                                "others taken_out")


class Session:
    def __init__(self, sid):
        self.id = sid
        self.cwds = []
        self.output = []     # times Claude (or a tool) wrote something
        self.messages = []   # Message, from Mark


# --- reading transcripts ---------------------------------------------------

def config_roots():
    return sorted(p for p in Path.home().glob(".claude*/projects") if p.is_dir())


def local_time(stamp):
    # Python 3.8's fromisoformat does not accept a trailing Z.
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone()


def is_human(rec):
    """(human, queued). A message sent while Claude is mid-turn is stored as a
    queued_command attachment, not as a user record."""
    if rec.get("isSidechain"):
        return False, False
    if rec.get("type") == "user":
        return (rec.get("origin") or {}).get("kind") == "human", False
    att = rec.get("attachment") or {}
    if rec.get("type") == "attachment" and att.get("type") == "queued_command":
        return (att.get("origin") or {}).get("kind") == "human", True
    return False, False


def load_sessions(day, roots=None):
    """Every session with activity on `day` (local date), by id."""
    day_start = datetime(day.year, day.month, day.day).timestamp()
    sessions, seen = {}, set()
    for root in (config_roots() if roots is None else roots):
        for path in Path(root).glob("*/*.jsonl"):
            try:
                if path.stat().st_mtime < day_start:
                    continue
                handle = path.open(errors="replace")
            except OSError:
                continue
            with handle:
                for line in handle:
                    try:
                        rec = json.loads(line)
                        when = local_time(rec["timestamp"])
                    except (ValueError, KeyError, TypeError, AttributeError):
                        continue
                    if when.date() != day:
                        continue
                    # A resumed or forked session copies earlier records.
                    uid = rec.get("uuid")
                    if uid and uid in seen:
                        continue
                    seen.add(uid)
                    s = sessions.setdefault(path.stem, Session(path.stem))
                    if rec.get("cwd") and rec["cwd"] not in s.cwds:
                        s.cwds.append(rec["cwd"])
                    human, queued = is_human(rec)
                    if human:
                        s.messages.append(Message(when, s.id, queued))
                    elif rec.get("type") in ("assistant", "user"):
                        s.output.append(when)
    for s in sessions.values():
        s.output.sort()
        s.messages.sort()
    return sessions


# --- timings ---------------------------------------------------------------

def timings(sessions, sid, since=None, until=None):
    """Timings for one session, or None if Mark sent it nothing in the window."""
    me = sessions.get(sid)
    if me is None:
        return None

    def inside(t):
        return (since is None or t >= since) and (until is None or t <= until)

    mine = [m for m in me.messages if inside(m.time)]
    if not mine:
        return None
    everyone = sorted(m for s in sessions.values() for m in s.messages)
    zero = timedelta(0)
    attention = alone = breaks = zero

    for i, msg in enumerate(mine):
        replies = [t for t in me.output if t < msg.time]
        own_prev = [m.time for m in me.messages if m.time < msg.time]
        any_prev = [m.time for m in everyone if m.time < msg.time]
        if not replies and not own_prev:
            # Opening message: nothing says when Mark sat down to write it.
            gap = msg.time - any_prev[-1] if any_prev else CAP + CAP
            opening = gap if gap <= CAP else zero
            attention += opening
            alone += opening
            continue
        # Mid-turn, Claude's last output is seconds ago and says nothing about
        # how long the message took, so only Mark's own messages bound it.
        own = own_prev[-1:] if msg.queued and own_prev else own_prev[-1:] + replies[-1:]
        own_gap = msg.time - max(own)
        alone += min(own_gap, CAP)
        attention += min(msg.time - max(own + any_prev[-1:]), CAP)
        if i and not msg.queued and own_gap > CAP:
            breaks += own_gap

    start = mine[0].time
    end = max([t for t in me.output if inside(t) and t >= start] + [mine[-1].time])
    others = {m.session for m in everyone
              if m.session != sid and start < m.time <= end}
    return Timings(start, end, end - start - breaks, breaks, attention, len(mine),
                   len(others), alone - attention)


def minutes(delta):
    return int(round(delta.total_seconds() / 60))


def level(t):
    share = t.attention / t.length if t.length else 1
    name = "High" if share >= 0.5 else "Medium" if share >= 0.2 else "Low"
    return name + (", split with other sessions" if t.others else "")


# --- projects and where their logs live ------------------------------------

def project_for(cwds, entries):
    """The registered project a session ran in. Walks up, because a session's
    working directory moves into subfolders."""
    for cwd in cwds:
        p = Path(cwd)
        for folder in [p] + list(p.parents):
            entry = registry.by_path(folder, entries)
            if entry:
                return entry
    return None


def content_dir():
    if os.environ.get("STUDIO_CONTENT_DIR"):
        return Path(os.environ["STUDIO_CONTENT_DIR"])
    env = HERE / ".env"
    if env.is_file():
        m = re.search(r"^STUDIO_CONTENT_DIR=(.+)$", env.read_text(), re.M)
        if m:
            return Path(m.group(1).strip().strip("\"'"))
    return None


def log_path(entry):
    """Client projects: Admin/Hours/ in the DROPBOX_FOLDER their CLAUDE.md names.
    Everything else: $STUDIO_CONTENT_DIR/projects/. None if neither is known."""
    if entry.get("kind") == "client":
        claude_md = Path(entry.get("path") or "/nonexistent").expanduser() / "CLAUDE.md"
        if claude_md.is_file():
            m = re.search(r"^DROPBOX_FOLDER:[ \t]*(\S.*)$",
                          claude_md.read_text(errors="replace"), re.M)
            if m and Path(m.group(1).strip()).is_dir():
                return Path(m.group(1).strip()) / "Admin" / "Hours" / LOG_NAME
    root = content_dir()
    if root and root.is_dir():
        return root / "projects" / "{}-{}".format(entry["prefix"].lower(), LOG_NAME)
    return None


# --- the log file ----------------------------------------------------------

HEADER = """# {name}: project log

**Internal. Not for the client as written.** One entry per Claude session per day, kept separately
from Asana (tasks) and Harvest (hours worked). Two uses: the monthly report of what was done, and a
monthly comparison with Harvest to judge time, value and price.

## How to read the numbers

| Measure | What it means | How sure |
|---|---|---|
| **Session length** | First message to last activity. Waits for Mark of over 5 minutes are taken out as breaks. | Measured |
| **Mark's attention** | Time from Claude's last output, or Mark's last message in any session if later, to Mark's next message. Any one gap counts for at most 5 minutes. | Measured, but approximate: it shows when Mark typed, not what he was looking at. Leaves out work away from the sessions |
| **Attention level** | High: at least half the session length. Medium: at least a fifth. Low: less. | Calculated |
| **Time without Claude** | How long a competent freelancer who knows the project would need to do the same work by hand. | Claude's estimate, not measured |

**Sessions running side by side.** Each minute of attention is counted once, across all projects and
accounts, so attention can be added up. Session lengths can't: they overlap. Time without Claude can
be added up as long as the sessions did different work.

"Time without Claude" is a guide to value and pricing. It is not hours worked, so it does not go into
Harvest.

## Monthly summary

| Month | Sessions logged | Mark's attention | Time without Claude (likely) | Harvest | Notes |
|---|---|---|---|---|---|

---
"""


def hours(value):
    return "{:g} h".format(round(value, 2))


def render_entry(sid, day, title, body, t, estimate):
    low, likely, high = estimate
    attention = "about {} min, over {} message{}".format(
        minutes(t.attention), t.messages, "" if t.messages == 1 else "s")
    if t.others:
        attention += ". {} other session{} in use meanwhile ({} min taken out)".format(
            t.others, "" if t.others == 1 else "s", minutes(t.taken_out))
    breaks = "{} min of breaks taken out".format(minutes(t.breaks)) if t.breaks else "no breaks"
    return "\n".join([
        "### {} {}, {}".format(day.day, day.strftime("%B"), title),
        "<!-- project-log session={} date={} attention={} likely={:g} -->".format(
            sid, day.isoformat(), minutes(t.attention), likely),
        "", body.strip(), "",
        "| Measure | {:%H:%M}-{:%H:%M} |".format(t.start, t.end),
        "|---|---|",
        "| Session length | {} min, {} |".format(minutes(t.length), breaks),
        "| Mark's attention | {} |".format(attention),
        "| Attention level | {} |".format(level(t)),
        "| Time without Claude | **{} likely** (range {:g}-{:g} h) |".format(
            hours(likely), low, high),
        ""])


def split_log(text):
    """(everything before the first month, [(month title, [entry, ...]), ...])"""
    parts = re.split(r"(?m)^## (?=[A-Z][a-z]+ \d{4}$)", text)
    months = []
    for part in parts[1:]:
        title, _, rest = part.partition("\n")
        entries = re.split(r"(?m)^(?=### )", rest)
        months.append((title.strip(), [e.strip() + "\n" for e in entries if e.strip()]))
    return parts[0].rstrip() + "\n", months


def month_key(title):
    return datetime.strptime(title, "%B %Y")


def summarise(head, months):
    """Rebuild the summary rows, keeping the hand-written Harvest and Notes cells."""
    kept, lines, at = {}, [], None
    for line in head.splitlines():
        m = MONTH_ROW.match(line)
        if m:
            kept[m.group(1)] = [c.strip() for c in m.group(2).split("|")][-2:]
            continue
        lines.append(line)
        if line.startswith("|---") and len(lines) > 1 and lines[-2].startswith("| Month |"):
            at = len(lines)
    if at is None:
        raise ValueError("the log has no monthly summary table")
    rows = []
    for title, entries in months:
        marks = [m for m in (MARKER.search(e) for e in entries) if m]
        harvest, notes = kept.get(title, ["at month end", ""])
        rows.append("| {} | {} | {} | {} | {} | {} |".format(
            title, len(marks),
            "{:.1f} h".format(sum(float(m.group(3)) for m in marks) / 60),
            hours(sum(float(m.group(4)) for m in marks)), harvest, notes))
    lines[at:at] = rows
    return "\n".join(lines).rstrip() + "\n"


def insert_entry(text, sid, day, entry):
    """Add the entry, or replace the one this session already has for the day."""
    head, months = split_log(text)
    title = day.strftime("%B %Y")
    bucket = dict(months).get(title)
    if bucket is None:
        bucket = []
        months.append((title, bucket))
        months.sort(key=lambda m: month_key(m[0]), reverse=True)
    for i, old in enumerate(bucket):
        m = MARKER.search(old)
        if m and m.group(1) == sid and m.group(2) == day.isoformat():
            bucket[i] = entry
            break
    else:
        bucket.append(entry)
    out = [summarise(head, months)]
    for month, entries in months:
        out.append("## {}\n".format(month))
        out.extend(e.strip() + "\n" for e in entries)
    return "\n".join(out)


def add_entry(path, name, sid, day, entry):
    # Two sessions on one project can end together.
    state = (Path(os.getenv("XDG_STATE_HOME", str(Path.home() / ".local/state")))
             / "bain-studio")
    state.mkdir(parents=True, exist_ok=True)
    with (state / "project-log.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        text = path.read_text() if path.is_file() else HEADER.format(name=name)
        new = insert_entry(text, sid, day, entry)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(new)


def logged(path):
    """{(session id, date string)} already in a log."""
    if not path or not path.is_file():
        return set()
    return {(m.group(1), m.group(2)) for m in MARKER.finditer(path.read_text())}


# --- commands --------------------------------------------------------------

def find_missing(days, today, entries, roots=None, prefix=None):
    """Attended sessions with no entry, in projects that keep a log. Nothing
    from before a project's first entry is reported."""
    out, known = [], {}
    for back in range(days - 1, -1, -1):
        day = today - timedelta(days=back)
        sessions = load_sessions(day, roots)
        for s in sorted((s for s in sessions.values() if s.messages),
                        key=lambda s: s.messages[0].time):
            entry = project_for(s.cwds, entries)
            if not entry or (prefix and entry["prefix"] != prefix):
                continue
            if entry["prefix"] not in known:
                known[entry["prefix"]] = logged(log_path(entry))
            have = known[entry["prefix"]]
            if not have or day.isoformat() < min(d for _, d in have):
                continue
            if (s.id, day.isoformat()) not in have:
                out.append((day, entry["prefix"], s.id, timings(sessions, s.id)))
    return out


def clock(day, text):
    hour, minute = text.split(":")
    return datetime(day.year, day.month, day.day, int(hour), int(minute)).astimezone()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="project-log", description="Log Claude sessions per project.")
    sub = ap.add_subparsers(dest="cmd")
    sub.required = True

    one = argparse.ArgumentParser(add_help=False)
    one.add_argument("--session", default=os.environ.get("CLAUDE_CODE_SESSION_ID"),
                     help="session id (default: the session this runs in)")
    one.add_argument("--date", type=date.fromisoformat, default=date.today(), metavar="YYYY-MM-DD")
    one.add_argument("--from", dest="since", metavar="HH:MM", help="ignore activity before this")
    one.add_argument("--until", metavar="HH:MM", help="ignore activity after this")
    sub.add_parser("timings", parents=[one], help="measure a session")
    add = sub.add_parser("add", parents=[one], help="write or replace a session's entry")
    add.add_argument("--title", required=True, help='e.g. "admin session: client emails"')
    add.add_argument("--estimate", required=True, nargs=3, type=float,
                     metavar=("LOW", "LIKELY", "HIGH"), help="hours without Claude")
    add.add_argument("--body", required=True, type=Path, help="Markdown file with the description")
    add.add_argument("--prefix", help="project (default: where the session ran)")
    miss = sub.add_parser("missing", help="sessions with no entry")
    miss.add_argument("--days", type=int, default=7)
    miss.add_argument("--prefix")
    where = sub.add_parser("path", help="where a project's log is")
    where.add_argument("--prefix")
    args = ap.parse_args(argv)
    entries, _ = registry.load()

    def named(prefix):
        entry = registry.resolve(prefix, entries)
        if not entry:
            ap.error("unknown project prefix {!r}".format(prefix))
        return entry

    if args.cmd == "missing":
        prefix = named(args.prefix)["prefix"] if args.prefix else None
        rows = find_missing(args.days, date.today(), entries, prefix=prefix)
        for day, pre, sid, t in rows:
            print("{}  {:<8} {}  {:%H:%M}-{:%H:%M}  attention {} min, {} messages".format(
                day, pre, sid, t.start, t.end, minutes(t.attention), t.messages))
        if not rows:
            print("Every attended session in a logged project has an entry.")
        return 0

    if args.cmd == "path":
        entry = named(args.prefix) if args.prefix else project_for([os.getcwd()], entries)
        path = log_path(entry) if entry else None
        if not path:
            print("project-log: no log location for this project", file=sys.stderr)
            return 1
        print(path)
        return 0

    if not args.session:
        ap.error("not inside a Claude session: give --session")
    sessions = load_sessions(args.date)
    t = timings(sessions, args.session,
                clock(args.date, args.since) if args.since else None,
                clock(args.date, args.until) if args.until else None)
    if t is None:
        print("project-log: no messages from Mark in session {} on {}".format(
            args.session, args.date), file=sys.stderr)
        return 1

    if args.cmd == "timings":
        print("{:%H:%M}-{:%H:%M}".format(t.start, t.end))
        print("length       {} min ({} min of breaks taken out)".format(
            minutes(t.length), minutes(t.breaks)))
        print("attention    {} min over {} messages: {}".format(
            minutes(t.attention), t.messages, level(t)))
        print("other sessions in use meanwhile: {} ({} min taken out)".format(
            t.others, minutes(t.taken_out)))
        return 0

    low, likely, high = args.estimate
    if not 0 <= low <= likely <= high:
        ap.error("--estimate must run LOW LIKELY HIGH")
    entry = named(args.prefix) if args.prefix else \
        project_for(sessions[args.session].cwds, entries)
    path = log_path(entry) if entry else None
    if not path:
        print("project-log: no log location for this project", file=sys.stderr)
        return 1
    add_entry(path, entry.get("name") or entry["prefix"], args.session, args.date,
              render_entry(args.session, args.date, args.title, args.body.read_text(), t,
                           args.estimate))
    print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
