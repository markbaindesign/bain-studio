"""Statement files: find new downloads, file them, retire the ones they replace.

Two steps, either side of an import, because the old files are the fallback
until the new ones are booked:

    statements        identify the newest export per account in Downloads and
                      move it into the working folder
    tidy-statements   once a new export is fully booked, send the ones it
                      replaces to the system trash

Files are identified by content, never by name. Wise calls every export
`transaction-history (n).csv` whichever profile it came from, and a Wise export
has turned up saved as `..._transaction_report.csv`, Upwork's name.

Anything not positively identified is left where it is and reported. Downloads
also receives other people's bank exports, and a BBVA file carries no account
number, so it only counts as ours when it shares rows with one already on file.

Folder and account-holder names are private, so they live in the rules file:

    statements:
      folder: /path/to/Banking/transactions
      downloads: ~/Downloads          # optional, this is the default
      holders:
        business: Acme Studio
        personal: Jane Example
"""

import csv
import hashlib
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Dict, FrozenSet, List, Optional

from .sources import csv_source, wise

FEEDS = ("wise-business", "wise-personal", "bbva", "upwork")
EXTENSIONS = (".csv", ".xlsx")

# Import from a few days before the last file ended: a payment can settle after
# the export that should have listed it. Dedupe absorbs the repeats.
OVERLAP = timedelta(days=7)

WISE_COLUMNS = {"ID", "Status", "Direction", "Finished on", "Source name",
                "Target name", "Source amount (after fees)"}
UPWORK_COLUMNS = {"Date", "Transaction ID", "Transaction type", "Amount $",
                  "Current balance $", "Ref ID"}
BBVA_COLUMNS = {"F.Valor", "Fecha", "Concepto", "Importe", "Disponible"}


@dataclass
class Statement:
    """One export, identified."""

    path: str
    feed: str
    start: date
    end: date
    digest: str
    modified: float
    # Raw rows, for telling one BBVA account from another.
    rows: FrozenSet = field(default_factory=frozenset, repr=False)

    @property
    def name(self) -> str:
        return os.path.basename(self.path)

    @property
    def rank(self):
        """Newest last: by what the file covers, then by when it was saved."""
        return (self.end, self.modified)

    def covers(self, other: "Statement") -> bool:
        return self.start <= other.start and self.end >= other.end

    def meets(self, other: "Statement") -> bool:
        """No gap between the older file's last day and this one's first."""
        return self.start <= other.end


@dataclass
class Config:
    folder: str
    downloads: str
    holders: Dict[str, str]


def config(rules) -> Config:
    spec = rules.spec.get("statements") or {}
    if not spec.get("folder"):
        raise SystemExit(
            "No `statements: folder:` in %s. See docs/utilities/bookkeeper.md."
            % (rules.path or "the rules file"))
    folder = os.path.expanduser(spec["folder"])
    downloads = os.path.expanduser(spec.get("downloads") or "~/Downloads")
    for path in (folder, downloads):
        if not os.path.isdir(path):
            raise SystemExit("Statement folder not found: %s" % path)
    return Config(folder, downloads, spec.get("holders") or {})


# ---------------------------------------------------------------- identifying


def _wise_feed(rows: List[Dict], holders: Dict[str, str]) -> Optional[str]:
    """Which profile exported this, from the holder named on every row.

    Interest rows name no holder and are ignored. All the others must agree: a
    file naming a holder we do not know belongs to somebody else.
    """
    seen = set()
    for row in rows:
        direction = (row.get("Direction") or "").upper()
        if direction not in ("IN", "OUT"):
            continue
        name = row.get("Target name") if direction == "IN" else row.get("Source name")
        if (name or "").strip():
            seen.add(name.strip().lower())
    for profile, holder in holders.items():
        if seen == {str(holder).strip().lower()}:
            return "wise-%s" % profile
    return None


def identify(path: str, holders: Dict[str, str]) -> Optional[Statement]:
    """Read a file and say which account it is for, or None if unsure."""
    try:
        if path.lower().endswith(".xlsx"):
            colmap = csv_source.PROFILES["bbva"]["colmap"]
            rows = csv_source._read_rows(path, colmap)
            if not rows or not BBVA_COLUMNS <= set(rows[0]):
                return None
            feed = "bbva"
            days = [colmap.parse_date(r["Fecha"]) for r in rows if r.get("Fecha")]
        else:
            with open(path, "r", encoding="utf-8-sig") as fh:
                rows = list(csv.DictReader(fh))
            columns = {c for c in (rows[0] if rows else {}) if c}
            if WISE_COLUMNS <= columns:
                feed = _wise_feed(rows, holders)
                days = [d for d in map(wise._date, rows) if d]
            elif UPWORK_COLUMNS <= columns:
                feed = "upwork"
                colmap = csv_source.PROFILES["upwork"]["colmap"]
                # Rows with no balance are scheduled, not settled.
                days = [colmap.parse_date(r["Date"]) for r in rows
                        if r.get("Date") and r.get("Current balance $")]
            else:
                return None
    except Exception:  # not a readable statement, so not ours to touch
        return None
    if not feed or not days:
        return None
    with open(path, "rb") as fh:
        digest = hashlib.sha256(fh.read()).hexdigest()
    raw = frozenset((str(r.get("Fecha")), str(r.get("Importe")), str(r.get("Disponible")))
                    for r in rows) if feed == "bbva" else frozenset()
    return Statement(path, feed, min(days), max(days), digest,
                     os.path.getmtime(path), raw)


def scan(folder: str, holders: Dict[str, str]) -> List[Statement]:
    """Every identified statement directly inside `folder`, oldest first."""
    found = []
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        if (name.startswith(".") or not name.lower().endswith(EXTENSIONS)
                or os.path.islink(path) or not os.path.isfile(path)):
            continue
        statement = identify(path, holders)
        if statement:
            found.append(statement)
    return sorted(found, key=lambda s: s.rank)


# ------------------------------------------------------------------- filing


@dataclass
class FeedPlan:
    feed: str
    current: Optional[Statement] = None     # newest already in the folder
    incoming: Optional[Statement] = None    # newer one in Downloads
    target: str = ""
    warning: str = ""


def _target(folder: str, statement: Statement, taken) -> str:
    stamp = datetime.fromtimestamp(statement.modified).strftime("%Y-%m-%d")
    ext = os.path.splitext(statement.path)[1].lower()
    n = 1
    while True:
        suffix = "" if n == 1 else "-%d" % n
        path = os.path.join(folder, "%s-%s%s%s" % (stamp, statement.feed, suffix, ext))
        if not os.path.exists(path) and path not in taken:
            return path
        n += 1


def plan(cfg: Config) -> List[FeedPlan]:
    """What is on file for each account, and what should replace it."""
    filed = scan(cfg.folder, cfg.holders)
    downloaded = scan(cfg.downloads, cfg.holders)
    plans, taken = [], set()
    for feed in FEEDS:
        ours = [s for s in filed if s.feed == feed]
        item = FeedPlan(feed, current=ours[-1] if ours else None)
        plans.append(item)
        candidates = [s for s in downloaded if s.feed == feed]
        if feed == "bbva" and candidates:
            known = frozenset().union(*(s.rows for s in ours)) if ours else frozenset()
            strangers = [s for s in candidates if not s.rows & known]
            candidates = [s for s in candidates if s.rows & known]
            if strangers:
                item.warning = (
                    "%s shares no rows with the BBVA file on record, so it may be "
                    "another account. Left in Downloads."
                    % ", ".join(s.name for s in strangers))
        if not candidates:
            continue
        newest = candidates[-1]
        if item.current and (newest.digest == item.current.digest
                             or newest.rank <= item.current.rank):
            continue
        item.incoming = newest
        item.target = _target(cfg.folder, newest, taken)
        taken.add(item.target)
        if item.current and not newest.meets(item.current):
            item.warning = (
                "GAP: the new file starts %s but the last one ends %s. Export "
                "again from %s or earlier."
                % (newest.start, item.current.end, item.current.end))
    return plans


def collect(plans: List[FeedPlan]) -> None:
    for item in plans:
        if item.incoming:
            shutil.move(item.incoming.path, item.target)


# ------------------------------------------------------------------- tidying


@dataclass
class TidyPlan:
    feed: str
    keep: Optional[Statement] = None
    remove: List[Statement] = field(default_factory=list)
    left: List[str] = field(default_factory=list)   # why a file stays


def plan_tidy(cfg: Config) -> List[TidyPlan]:
    """Files each account's current statement makes redundant.

    In the working folder that is every older file the current one meets
    without a gap. In Downloads it is only a file whose whole range the current
    one covers: a statement of some other period was downloaded on purpose.
    """
    filed = scan(cfg.folder, cfg.holders)
    downloaded = scan(cfg.downloads, cfg.holders)
    plans = []
    for feed in FEEDS:
        ours = [s for s in filed if s.feed == feed]
        if not ours:
            continue
        keep = ours[-1]
        item = TidyPlan(feed, keep)
        plans.append(item)
        for s in ours[:-1]:
            if s.digest == keep.digest or keep.meets(s):
                item.remove.append(s)
            else:
                item.left.append("%s: gap between its last day (%s) and the "
                                 "current file's first (%s)" % (s.name, s.end, keep.start))
        for s in (d for d in downloaded if d.feed == feed):
            same = s.digest == keep.digest
            if same or (keep.covers(s) and (feed != "bbva" or s.rows & keep.rows)):
                item.remove.append(s)
            else:
                item.left.append("%s: in Downloads, not covered by the current "
                                 "file" % s.name)
    return plans


def booked_from(item: TidyPlan) -> date:
    """First day the current file adds over the ones it replaces.

    Earlier rows went through a previous session. Upwork's export runs back to
    the account's first day, long before the book, so they cannot all match.
    """
    older = [s.end for s in item.remove if s.digest != item.keep.digest]
    return max(older) if older else item.keep.start


def transactions(statement: Statement, rules) -> List:
    """Parse a statement with the source and profile its content shows."""
    if statement.feed.startswith("wise-"):
        return wise.from_csv(statement.path, wise.account_map(rules),
                             statement.feed.split("-", 1)[1])
    spec = csv_source.profile(statement.feed, rules)
    return csv_source.parse(statement.path, spec["colmap"], spec["account"],
                            statement.feed)


def import_args(feed: str, path: str) -> str:
    source = "wise-csv" if feed.startswith("wise-") else feed
    profile = " --profile %s" % feed.split("-", 1)[1] if source == "wise-csv" else ""
    return '--source %s%s --file "%s"' % (source, profile, path)


def trash(path: str) -> None:
    """Recoverable removal. Never falls back to deleting."""
    result = subprocess.run(["gio", "trash", "--", path],
                            capture_output=True, text=True)
    if result.returncode != 0:
        raise SystemExit("Could not move %s to the trash, so it is still there: %s"
                         % (path, result.stderr.strip()))


# --------------------------------------------------------------- the commands


def run_collect(rules, commit: bool) -> int:
    cfg = config(rules)
    plans = plan(cfg)
    if commit:
        collect(plans)
    for item in plans:
        print("\n  %s" % item.feed)
        if item.incoming:
            print("    %s  %s (%s to %s)" % (
                "moved   " if commit else "would move", item.incoming.name,
                item.incoming.start, item.incoming.end))
            print("    to        %s" % item.target)
            print("    import    %s --from %s" % (
                import_args(item.feed, item.target if commit else item.incoming.path),
                item.current.end - OVERLAP if item.current else item.incoming.start))
        elif item.current:
            print("    NO NEW DOWNLOAD. Last file runs to %s, saved %s."
                  % (item.current.end,
                     datetime.fromtimestamp(item.current.modified).strftime("%Y-%m-%d")))
        else:
            print("    NO NEW DOWNLOAD, and nothing on file.")
        if item.warning:
            print("    %s" % item.warning)
    if not commit:
        print("\n  DRY RUN. Nothing moved. Re-run with --commit.")
    return 0


def run_tidy(rules, process, commit: bool, allow_held: bool) -> int:
    """`process(txns)` is the import pipeline, used to ask what is unbooked."""
    cfg = config(rules)
    removed = 0
    for item in plan_tidy(cfg):
        print("\n  %s\n    keep      %s (%s to %s)" % (
            item.feed, item.keep.name, item.keep.start, item.keep.end))
        for why in item.left:
            print("    left      %s" % why)
        if not item.remove:
            continue
        since = booked_from(item)
        counts = process([t for t in transactions(item.keep, rules)
                          if t.date >= since]).counts
        held = counts["review"] + counts["possible_duplicates"]
        unbooked = counts["ready"] + counts["unbalanced"]
        if unbooked or (held and not allow_held):
            print("    NOT TIDIED: since %s, %d to book and %d held for a "
                  "decision. %d older file(s) kept."
                  % (since, unbooked, held, len(item.remove)))
            continue
        for s in item.remove:
            if commit:
                trash(s.path)
            removed += 1
            print("    %s  %s" % ("trashed " if commit else "would trash", s.path))
    print("\n  %s" % ("%d file(s) moved to the trash." % removed if commit else
                      "DRY RUN. %d file(s) would go to the trash. Re-run with "
                      "--commit." % removed))
    return 0
