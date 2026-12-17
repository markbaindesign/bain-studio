"""The documents a bot writes: handed over by its session, saved to Dropbox here.

Only code is committed. Page text, research, audits and reports go to the project's
Dropbox (ADR 027), which a session can read and never write. So it leaves its
document in a hand-over folder of its own, and the looper runner or the listener,
once the session has ended, saves it as a new file in "Bot drafts" and posts the
session's note with the place it went. Nothing in Dropbox is changed or deleted.

save() runs outside the sandbox, with Mark's own access, on files a session that
read untrusted text left behind. A link to a key file would otherwise be copied
into a synced folder, so it takes plain files of known types and nothing else, and
builds every destination name itself.

Stdlib only, like bot_worktree.py.
"""

from __future__ import annotations

import datetime
import os
import re
import shutil
import stat
from pathlib import Path
from typing import NamedTuple

DRAFTS = "Bot drafts"
NOTE = "note.txt"        # the session's comment, posted once its documents are saved
TYPES = {".md", ".txt", ".html", ".csv", ".json", ".svg", ".png", ".jpg", ".jpeg", ".webp", ".pdf"}
MAX_FILES = 20
MAX_BYTES = 20 * 1024 * 1024
MAX_NOTE = 4000
WHERE_MAX = 280          # sync.py refuses a Where: block over 300

RULES = """- What you commit is code, and whatever is part of it: a file that ships or runs, its tests, the repo's own docs and ADRs.
- Anything else is a document and is never committed, even when the task names a path in the repo for it: text for a page Mark will paste into WordPress, research, an audit, a report, a list. Write it to {folder}/, at the top level, as {types}. Name it by its subject (homepage-text.html): the date and task are added for you.
- It is saved to Dropbox when you finish{drafts}.
- When you hand over a document, do NOT run sync.py --comment or --complete-task, not even if you were told to comment or to post nothing: ticking the task off is how Mark approves the document. Write that one comment to {folder}/{note} instead, in the same format, saying in "Review:" what he should do with the document. It is posted for you with the place it was saved, so leave out "Where:" and any path.
- A task can need both: commit the code, hand over the document, write one note."""

RULES_DRAFTS = (", as a new file in {drafts}. To revise one, start from its newest version there, which may hold "
                "Mark's own edits, and hand over the whole document under the same name: it is saved beside the old one")
RULES_NO_DROPBOX = ". This project has no Dropbox folder yet, so it is kept here and Mark is asked where it goes"


class Saved(NamedTuple):
    """What became of a hand-over folder."""
    files: tuple = ()      # paths saved in Dropbox
    problem: str = ""      # why something was not saved: plain words, no path
    need: str = ""         # what Mark does about it
    note: str = ""         # the session's own note, "" when it left none
    folder: str = ""       # the hand-over folder, where anything unsaved still is
    edit: str = ""         # what the copywriter did, when the text is for the public
    claims: tuple = ()     # what the copywriter wants Mark to check
    approve: bool = False  # Mark approves something here even when no file was saved

    @property
    def any(self) -> bool:
        return bool(self.files or self.problem or self.note)


def folder_for(wt: Path) -> Path:
    """Beside the worktree, not in it: a document then never counts as an
    uncommitted change, and cannot be committed by mistake."""
    return wt.with_name(wt.name + "--documents")


def prepare(wt: Path) -> Path:
    """An empty hand-over folder for one session. Documents an earlier session left
    that were never saved are moved aside, not deleted and not saved as this one's."""
    folder = folder_for(wt)
    if folder.is_symlink():
        folder.unlink()
    elif folder.is_dir() and any(folder.iterdir()):
        folder.rename(folder.with_name(f"{folder.name}-{datetime.datetime.now():%Y%m%d-%H%M%S-%f}"))
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def left_behind(folder: Path) -> str:
    """The folder of a session that ended badly, when it holds something; an empty
    one is removed. Nothing is saved from it: it may be half a document."""
    try:
        folder.rmdir()
    except FileNotFoundError:
        return ""
    except OSError:
        return str(folder)
    return ""


def rules(folder: Path, dropbox: str) -> str:
    """The prompt lines that tell a session what to commit and what to hand over."""
    return RULES.format(folder=folder, note=NOTE, types=", ".join(sorted(TYPES)),
                        drafts=RULES_DRAFTS.format(drafts=Path(dropbox) / DRAFTS) if dropbox
                        else RULES_NO_DROPBOX)


def access(folder: Path) -> tuple:
    """(--add-dir args, allow rules) that let a session write in its folder."""
    return ["--add-dir", str(folder)], [f"Edit(/{str(folder).rstrip('/')}/**)"]


def _read(folder: Path, name: str, limit: int) -> bytes:
    """One plain file's content. Refuses a link of either kind, a pipe and anything
    over `limit`. Checked on the open file, so a swap after the check gains nothing."""
    fd = os.open(folder / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        os.close(fd)
        raise ValueError("not a plain file")
    with os.fdopen(fd, "rb") as f:
        data = f.read(limit + 1)
    if len(data) > limit:
        raise ValueError("too large")
    return data


def slug(name: str, lid: str) -> str:
    """The subject of a handed-over file, without the date, task and version that
    saving adds, so a revision named after the saved copy finds its family."""
    s = re.sub(r"^\d{4}-\d\d-\d\d-", "", Path(name).stem)
    s = re.sub(rf"^{re.escape(lid)}-", "", s, flags=re.IGNORECASE)
    s = re.sub(r"[^a-z0-9]+", "-", re.sub(r"-v\d+$", "", s).lower()).strip("-")
    return s[:60].strip("-") or "document"


def next_version(existing, lid: str, subject: str, ext: str) -> int:
    """1 for a new document, else one more than the newest version already there."""
    family = re.compile(rf"\d{{4}}-\d\d-\d\d-{re.escape(lid)}-{re.escape(subject)}(?:-v(\d+))?{re.escape(ext)}",
                        re.IGNORECASE)
    return 1 + max((int(m.group(1) or 1) for m in map(family.fullmatch, existing) if m), default=0)


def _write_new(drafts: Path, lid: str, subject: str, ext: str, data: bytes) -> Path:
    """Save under a name nothing has. Mode "x" refuses an existing file, so a name
    taken meanwhile means the next version, never an overwrite."""
    lid = re.sub(r"[^A-Za-z0-9-]", "-", lid)
    version = next_version([p.name for p in drafts.iterdir()], lid, subject, ext)
    while True:
        tail = f"-v{version}" if version > 1 else ""
        path = drafts / f"{datetime.date.today():%Y-%m-%d}-{lid}-{subject}{tail}{ext}"
        try:
            f = path.open("xb")
        except FileExistsError:
            version += 1
            continue
        try:
            with f:
                f.write(data)
        except OSError:
            path.unlink()      # the half-written file just made here
            raise
        return path


def _session_note(folder: Path) -> str:
    """The session's note on one line, without a Where: block of its own."""
    try:
        text = _read(folder, NOTE, MAX_NOTE).decode("utf-8", "replace")
    except (OSError, ValueError):
        return ""
    blocks = [b.strip() for b in re.split(r"\|\||\n", text)]
    return " || ".join(b for b in blocks if b and not re.match(r"where\s*:", b, re.IGNORECASE))


def save(folder: Path, dropbox: str, lid: str) -> Saved:
    """Save everything a finished session handed over. All or nothing as far as the
    checks go: one refused file and none is saved, so Mark never gets half a set.
    The folder is emptied only once every document is in Dropbox."""
    if folder.is_symlink() or not folder.is_dir():
        return Saved()
    note = _session_note(folder)
    names = sorted(p.name for p in folder.iterdir() if p.name != NOTE)
    out = Saved(note=note, folder=str(folder))
    if not names:
        shutil.rmtree(folder, ignore_errors=True)
        return out._replace(folder="")
    failed = lambda why, need: out._replace(problem=why, need=need)
    by_hand = "save it by hand from the folder below, or comment here to have it written again"
    if not dropbox or not Path(dropbox).is_dir():
        return failed("the document is written, but this project has no Dropbox folder to save it in",
                      "name the project's Dropbox folder, then move the document there")
    if len(names) > MAX_FILES:
        return failed(f"the bot handed over {len(names)} files, more than the {MAX_FILES} allowed", by_hand)
    docs = []
    for name in names:
        ext = Path(name).suffix.lower()
        try:
            if ext not in TYPES:
                raise ValueError("not a type of document")
            docs.append((slug(name, lid), ext, _read(folder, name, MAX_BYTES)))
        except (OSError, ValueError):
            return failed("the bot handed over something that is not a plain document, so nothing was saved",
                          by_hand)
    files = []
    try:
        drafts = Path(dropbox) / DRAFTS
        if drafts.is_symlink():
            raise OSError("the drafts folder is a link")
        drafts.mkdir(exist_ok=True)
        for subject, ext, data in docs:
            files.append(_write_new(drafts, lid, subject, ext, data))
    except OSError:
        return failed("the document is written, but it could not be saved to Dropbox", by_hand)._replace(
            files=tuple(map(str, files)))
    shutil.rmtree(folder, ignore_errors=True)
    return out._replace(files=tuple(map(str, files)), folder="")


def where(saved: Saved, *also: str) -> str:
    """The Where: line: the documents, then `also`. The first of `also`, the branch,
    always goes in: a reply on the task continues from the branch its note names. The
    documents are named as fully as the room left allows, then the rest of `also`."""
    also = [a for a in also if a]
    if saved.problem or not saved.files:
        ways = [saved.folder]
    else:
        parent, names = str(Path(saved.files[0]).parent), [Path(f).name for f in saved.files]
        ways = [saved.files[0], f"{DRAFTS}/{names[0]}"] if len(names) == 1 else [
            f"{parent}: {', '.join(names)}", f"{parent} ({len(names)} files)", f"{DRAFTS} ({len(names)} files)"]
    join = lambda *parts: " · ".join(x for x in parts if x)
    line = next((l for l in (join(w, *also[:1]) for w in ways) if len(l) <= WHERE_MAX), join(ways[-1], *also[:1]))
    for a in also[1:]:
        if len(join(line, a)) <= WHERE_MAX:
            line = join(line, a)
    return line


def with_edit(text: str, saved, validate) -> str:
    """A note that is not the session's own, with what the copywriter
    did and as many of the claims as still fit. Unchanged when there was no copywriter."""
    if not saved.edit:
        return text
    for n in range(len(saved.claims), -1, -1):
        checks = ["Check:", *[f"{i}. {c}" for i, c in enumerate(saved.claims[:n], 1)]] if n else []
        more = " || ".join([text, saved.edit, *checks])
        if not validate(more):
            return more
    return text


def comment(saved: Saved, validate, *also: str) -> str:
    """The one comment for a session that handed something over. `validate` is
    sync.validate_progress_note: a note it would refuse is replaced by a plain one,
    so a saved document is never left unmentioned."""
    place = where(saved, *also)
    tail = f" || Where: {place}" if place else ""
    if saved.problem:
        code = " || The task's code is finished too, and waits unmerged on its branch" if any(also) else ""
        text = f"@mark Blocked: {saved.problem} || {saved.need[:1].upper()}{saved.need[1:]}{code}"
        return with_edit(text, saved, validate) + tail
    if saved.note and not validate(saved.note + tail):
        return saved.note + tail
    if saved.edit and not saved.files:
        return f"@mark Review: read the text, then comment with changes or tick this off || {saved.edit}{tail}"
    if not saved.files:
        return f"@mark Review: say what you need here || The bot finished, but its note could not be posted{tail}"
    many = len(saved.files) > 1
    return (f"@mark Review: read the document{'s' if many else ''}, then comment with changes or tick this off || "
            f"{len(saved.files) if many else 'One'} new document{'s' if many else ''} saved in Dropbox"
            f"{' || ' + saved.edit if saved.edit else ''}{tail}")
