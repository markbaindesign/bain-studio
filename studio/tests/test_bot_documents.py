"""Documents a bot hands over, and what the runner and the listener do with them."""

import datetime
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bot_documents as bd  # noqa: E402
import sync  # noqa: E402

from .test_looper_runner import env, reviewed, task  # noqa: E402,F401

TODAY = f"{datetime.date.today():%Y-%m-%d}"


@pytest.fixture
def box(tmp_path):
    dropbox = tmp_path / "Dropbox" / "Client"
    dropbox.mkdir(parents=True)
    return bd.prepare(tmp_path / "wts" / "BD-7"), dropbox


def drafts(dropbox):
    d = dropbox / bd.DRAFTS
    return sorted(p.name for p in d.iterdir()) if d.exists() else []


# --- saving -----------------------------------------------------------------

def test_a_document_becomes_a_new_file_and_the_folder_goes(box):
    folder, dropbox = box
    (folder / "Home Page.html").write_text("<p>hi</p>")
    (folder / bd.NOTE).write_text("@mark Review: read the page text || Where: somewhere/wrong")
    s = bd.save(folder, str(dropbox), "BD-7")
    assert drafts(dropbox) == [f"{TODAY}-BD-7-home-page.html"]
    assert Path(s.files[0]).read_text() == "<p>hi</p>" and not s.problem
    assert s.note == "@mark Review: read the page text"
    assert not folder.exists()


def test_a_revision_goes_beside_the_old_one_and_never_over_it(tmp_path, box):
    folder, dropbox = box
    d = dropbox / bd.DRAFTS
    d.mkdir()
    (d / "2026-01-02-BD-7-home-page.html").write_text("mark's edits")
    (d / "2026-01-03-BD-70-home-page.html").write_text("another task")
    # Named after the saved copy, as a session that read it might.
    (folder / "2026-01-02-BD-7-home-page.html").write_text("two")
    bd.save(folder, str(dropbox), "BD-7")
    folder = bd.prepare(tmp_path / "wts" / "BD-7")
    (folder / "home-page-v2.html").write_text("three")
    bd.save(folder, str(dropbox), "BD-7")
    assert (d / "2026-01-02-BD-7-home-page.html").read_text() == "mark's edits"
    assert (d / f"{TODAY}-BD-7-home-page-v2.html").read_text() == "two"
    assert (d / f"{TODAY}-BD-7-home-page-v3.html").read_text() == "three"


def test_a_name_taken_meanwhile_is_not_overwritten(box, monkeypatch):
    folder, dropbox = box
    d = dropbox / bd.DRAFTS
    d.mkdir()
    (d / f"{TODAY}-BD-7-report.md").write_text("theirs")
    monkeypatch.setattr(bd, "next_version", lambda *a: 1)
    (folder / "report.md").write_text("ours")
    bd.save(folder, str(dropbox), "BD-7")
    assert (d / f"{TODAY}-BD-7-report.md").read_text() == "theirs"
    assert (d / f"{TODAY}-BD-7-report-v2.md").read_text() == "ours"


def test_two_files_of_one_subject_are_both_kept(box):
    folder, dropbox = box
    (folder / "a b.md").write_text("1")
    (folder / "a-b.md").write_text("2")
    s = bd.save(folder, str(dropbox), "BD-7")
    assert sorted(Path(f).read_text() for f in s.files) == ["1", "2"]


def _symlink(folder, secret):
    (folder / "report.md").symlink_to(secret)


def _hard_link(folder, secret):
    os.link(str(secret), str(folder / "report.md"))


def _pipe(folder, secret):
    os.mkfifo(str(folder / "report.md"))


def _subfolder(folder, secret):
    (folder / "report.md").mkdir()


def _script(folder, secret):
    (folder / "run.sh").write_text("x")


def _huge(folder, secret):
    (folder / "report.md").write_text("x" * 50)


@pytest.mark.parametrize("plant", [_symlink, _hard_link, _pipe, _subfolder, _script, _huge])
def test_anything_but_a_plain_document_is_refused_and_kept(box, tmp_path, monkeypatch, plant):
    folder, dropbox = box
    secret = tmp_path / "key.md"
    secret.write_text("SECRET")
    monkeypatch.setattr(bd, "MAX_BYTES", 20)
    (folder / "fine.md").write_text("ok")
    plant(folder, secret)
    s = bd.save(folder, str(dropbox), "BD-7")
    assert s.problem and not s.files and drafts(dropbox) == []
    assert (folder / "fine.md").exists() and s.folder == str(folder)


def test_a_linked_note_or_folder_is_not_read(box, tmp_path):
    folder, dropbox = box
    secret = tmp_path / "key"
    secret.write_text("SECRET")
    (folder / bd.NOTE).symlink_to(secret)
    (folder / "r.md").write_text("x")
    assert bd.save(folder, str(dropbox), "BD-7").note == ""
    elsewhere = tmp_path / "private"
    elsewhere.mkdir()
    (elsewhere / "diary.md").write_text("x")
    folder.symlink_to(elsewhere)
    assert bd.save(folder, str(dropbox), "BD-7") == bd.Saved()
    assert (elsewhere / "diary.md").exists()


def test_a_linked_drafts_folder_is_refused(box, tmp_path):
    folder, dropbox = box
    (tmp_path / "elsewhere").mkdir()
    (dropbox / bd.DRAFTS).symlink_to(tmp_path / "elsewhere")
    (folder / "r.md").write_text("x")
    assert bd.save(folder, str(dropbox), "BD-7").problem
    assert not list((tmp_path / "elsewhere").iterdir()) and (folder / "r.md").exists()


@pytest.mark.parametrize("where", ["", "/nowhere/Dropbox"])
def test_no_dropbox_folder_keeps_the_document(box, where):
    folder, _ = box
    (folder / "r.md").write_text("x")
    s = bd.save(folder, where, "BD-7")
    assert s.problem and s.need and (folder / "r.md").exists()


def test_a_failed_write_keeps_the_document_and_leaves_no_half_file(box, monkeypatch):
    folder, dropbox = box
    (folder / "r.md").write_text("x")
    real = Path.open

    class Full:
        def __init__(self, f): self.f = f
        def __enter__(self): return self
        def __exit__(self, *a): self.f.close()
        def write(self, data): raise OSError(28, "No space left on device")

    monkeypatch.setattr(Path, "open", lambda self, mode="r", *a, **k:
                        Full(real(self, mode, *a, **k)) if mode == "xb" else real(self, mode, *a, **k))
    s = bd.save(folder, str(dropbox), "BD-7")
    assert s.problem and drafts(dropbox) == [] and (folder / "r.md").exists()


def test_documents_never_saved_are_moved_aside_for_the_next_session(tmp_path):
    wt = tmp_path / "BD-7"
    (bd.prepare(wt) / "old.md").write_text("old")
    folder = bd.prepare(wt)
    assert list(folder.iterdir()) == []
    assert [p.read_text() for p in tmp_path.glob("BD-7--documents-*/old.md")] == ["old"]


# --- the note ---------------------------------------------------------------

def test_every_note_passes_the_comment_rules(box):
    long = "/media/data/Dropbox/Work/clients/A Client With A Long Name/Bot drafts/"
    ok = lambda s, *a: sync.validate_progress_note(bd.comment(s, sync.validate_progress_note, *a))
    many = bd.Saved(files=tuple(f"{long}{TODAY}-BD-7-{'x' * 60}-{i}.md" for i in range(5)))
    for s in (many, many._replace(files=many.files[:1]), many._replace(note="word " * 300),
              many._replace(note="@mark Review: open /etc/passwd"),
              many._replace(files=(), problem="the document is written, but it could not be saved to Dropbox",
                            need="save it by hand", folder="/home/x/wts/BD-7--documents")):
        assert ok(s, "bot/BD-7", "~/logs/x.log") == ""


def test_the_note_says_where_the_document_really_is(box):
    s = bd.Saved(files=("/d/Bot drafts/r.md",), note="@mark Review: read the report")
    assert bd.comment(s, sync.validate_progress_note, "bot/BD-7") == \
        "@mark Review: read the report || Where: /d/Bot drafts/r.md · bot/BD-7"


@pytest.mark.parametrize("count", [1, 3, 5, 20])
@pytest.mark.parametrize("width", [20, 40, 60])
def test_the_branch_is_named_however_many_documents_there_are(count, width):
    """A reply on the task continues from it, so it may not be what gets left out."""
    from asana_webhook_logic import continued_branch
    branch = "looper/20261217-0100/KF-WEB-123"
    folder = "/media/data/Dropbox/Work/Projects/An Invented Client With Quite A Long Name/Bot drafts"
    s = bd.Saved(files=tuple(f"{folder}/{'x' * width}-{i}.md" for i in range(count)))
    note = bd.comment(s, sync.validate_progress_note, branch, "~/logs/task-looper.log")
    assert sync.validate_progress_note(note) == "" and bd.DRAFTS in note
    assert continued_branch([{"resource_subtype": "comment_added", "created_by": {"gid": "9"}, "text": note}],
                            "9") == branch


def test_the_prompt_says_when_there_is_no_dropbox_folder(tmp_path):
    assert "no Dropbox folder" in bd.rules(tmp_path, "")
    assert str(Path("/d") / bd.DRAFTS) in bd.rules(tmp_path, "/d")


# --- the looper -------------------------------------------------------------

@pytest.fixture
def writer(reviewed, tmp_path, monkeypatch):
    """The looper with a session that hands over a document, and commits too when
    FAKE_WORK says so."""
    dropbox = tmp_path / "Dropbox"
    dropbox.mkdir()
    r = reviewed
    root = r.lr.project_root("BD")[0]
    (root / "CLAUDE.md").write_text(f"DROPBOX_FOLDER: {dropbox}\n")
    fake = tmp_path / "claude"
    fake.write_text(fake.read_text().replace("#!/bin/sh\n", """#!/bin/sh
d="$(git rev-parse --show-toplevel)--documents"
if [ -n "$FAKE_DOC" ] && [ -d "$d" ]; then
  printf 'the text' > "$d/$FAKE_DOC"
  printf '@mark Review: read the page text' > "$d/note.txt"
fi
""", 1))
    monkeypatch.setenv("FAKE_DOC", "page.html")
    r.dropbox = dropbox
    return r


SAVED = f"{TODAY}-BD-7-page.html"


def test_a_document_alone_is_saved_and_noted_once(writer, monkeypatch):
    r = writer
    monkeypatch.setenv("FAKE_WORK", "")
    assert r.lr.work_task(task("BD-7"), "RUN") == "COMPLETE"
    assert drafts(r.dropbox) == [SAVED]
    assert r.calls["notes"] == [("1001", "@mark Review: read the page text || Where: "
                                         f"{r.dropbox / bd.DRAFTS / SAVED}")]
    assert r.calls["status"][-1] == ("BD-7", "Review") and not r.done
    assert not list((r.lr.bot_worktree.WORKTREES / "BD").iterdir())     # nothing left behind


def test_code_merges_but_the_task_waits_for_marks_word_on_the_document(writer):
    r = writer
    seen = []
    evaluate = r.ar.evaluate
    r.ar.evaluate = lambda root, branch, lid, text, **k: seen.append(text) or evaluate(root, branch, lid, text, **k)
    r.decisions += [(r.ar.FIX, "bad", ("x",)), (r.ar.MERGE, "ok")]
    try:
        r.lr.work_task(task("BD-7"), "RUN")
    finally:
        r.ar.evaluate = evaluate
    assert r.merged and not r.done and len(r.calls["notes"]) == 1
    assert SAVED in r.calls["notes"][0][1] and SAVED in seen[0]
    assert r.calls["status"][-1] == ("BD-7", "Review")
    assert drafts(r.dropbox) == [SAVED]         # the fix session handed over nothing


def test_a_review_taken_up_later_still_knows_the_document(writer, monkeypatch):
    r = writer
    r.decisions += [(r.ar.LATER, "busy"), (r.ar.MERGE, "ok")]
    r.lr.work_task(task("BD-7"), "RUN")
    assert r.calls["notes"] == [] and json.loads(r.lr.PENDING.read_text())
    r.lr.finish_pending("RUN2")
    assert r.merged and not r.done and SAVED in r.calls["notes"][0][1]


def test_a_question_about_the_code_names_the_document_too(writer):
    r = writer
    r.decisions += [(r.ar.ASK, "it deletes tests", (), "s", "", "", 1, (), True, "", ("it deletes tests",))]
    r.lr.work_task(task("BD-7"), "RUN")
    assert len(r.calls["notes"]) == 1 and SAVED in r.calls["notes"][0][1]


def test_a_document_that_cannot_be_saved_blocks_the_task_once(writer, monkeypatch):
    r = writer
    monkeypatch.setenv("FAKE_WORK", "")
    (r.lr.project_root("BD")[0] / "CLAUDE.md").write_text("no folder\n")
    assert r.lr.work_task(task("BD-7"), "RUN") == "BLOCKED"
    assert len(r.calls["notes"]) == 1 and r.calls["notes"][0][1].startswith("@mark Blocked:")
    assert not r.merged and r.calls["status"][-1] == ("BD-7", "Blocked")
    folder = r.lr.bot_worktree.WORKTREES / "BD" / "looper-RUN-BD-7--documents"
    assert (folder / "page.html").read_text() == "the text" and str(folder) in r.calls["notes"][0][1]


def test_code_is_still_reviewed_and_merged_when_its_document_cannot_be_saved(writer):
    r = writer
    (r.lr.project_root("BD")[0] / "CLAUDE.md").write_text("no folder\n")
    r.decisions += [(r.ar.MERGE, "ok")]
    assert r.lr.work_task(task("BD-7"), "RUN") == "BLOCKED"
    assert r.merged and not r.done and r.calls["status"][-1] == ("BD-7", "Blocked")
    assert len(r.calls["notes"]) == 1 and r.calls["notes"][0][1].startswith("@mark Blocked:")
    assert "--documents" in r.calls["notes"][0][1] and "unmerged" not in r.calls["notes"][0][1]


def test_a_question_about_the_code_tells_of_a_document_that_was_not_saved(writer):
    r = writer
    (r.lr.project_root("BD")[0] / "CLAUDE.md").write_text("no folder\n")
    r.decisions += [(r.ar.ASK, "it deletes tests", (), "s", "", "", 1, (), True, "", ("it deletes tests",))]
    r.lr.work_task(task("BD-7"), "RUN")
    note = r.calls["notes"][0][1]
    assert "not saved to Dropbox" in note and "--documents" in note and "looper/RUN/BD-7" in note
    assert sync.validate_progress_note(note) == ""


def test_where_nothing_merges_itself_the_note_says_the_code_waits(writer, monkeypatch):
    r = writer
    monkeypatch.setattr(r.ar, "AUTO_REPOS", set())
    (r.lr.project_root("BD")[0] / "CLAUDE.md").write_text("no folder\n")
    r.lr.work_task(task("BD-7"), "RUN")
    note = r.calls["notes"][0][1]
    assert "waits unmerged on its branch" in note and "looper/RUN/BD-7" in note
    assert sync.validate_progress_note(note) == ""


def test_half_a_document_is_never_saved(writer, monkeypatch):
    r = writer
    monkeypatch.setenv("FAKE_WORK", "")
    monkeypatch.delenv("FAKE_OUTCOME")
    assert r.lr.work_task(task("BD-7"), "RUN") == "BLOCKED"
    assert drafts(r.dropbox) == [] and "--documents" in r.calls["notes"][0][1]


def test_a_session_may_write_in_its_folder_and_never_in_dropbox(writer):
    r = writer
    r.decisions += [(r.ar.MERGE, "ok")]
    r.lr.listener.sandbox_missing, real = (lambda which: []), r.lr.listener.sandbox_missing
    try:
        r.lr.work_task(task("BD-7"), "RUN")
    finally:
        r.lr.listener.sandbox_missing = real
    argv = r.argv.read_text().splitlines()
    folder = r.lr.bot_worktree.WORKTREES / "BD" / "looper-RUN-BD-7--documents"
    denied = argv.index("--disallowedTools")
    assert f"Edit(/{folder}/**)" in argv[:denied]
    assert f"Edit(/{r.dropbox}/**)" in argv[denied:] and f"Edit(/{r.dropbox}/**)" not in argv[:denied]
    box = json.loads(argv[argv.index("--settings") + 1])["sandbox"]["filesystem"]["denyWrite"]
    assert str(r.dropbox) in box and str(folder) not in box


# --- the listener -----------------------------------------------------------

@pytest.mark.parametrize("code,noted", [(0, True), (1, False)])
def test_the_listener_saves_and_notes_what_a_run_hands_over(tmp_path, monkeypatch, code, noted):
    import asana_webhook as aw
    monkeypatch.setattr(aw, "log", lambda m: None)
    monkeypatch.setattr(aw, "_notify", lambda m, p: None)
    monkeypatch.setattr(aw, "tidy_worktree", lambda proj, wt, branch: "removed")
    posted = []
    monkeypatch.setattr(aw.subprocess, "run", lambda argv, **k: posted.append(argv[-1]) or
                        type("P", (), {"returncode": 0, "stdout": "", "stderr": ""})())
    dropbox = tmp_path / "Dropbox"
    dropbox.mkdir()
    folder = bd.prepare(tmp_path / "BD-7")
    (folder / "page.html").write_text("x")
    (folder / bd.NOTE).write_text("@mark Review: read the page text")
    runlog = tmp_path / "run.log"
    runlog.write_text("")
    w = aw.Worker()
    w.running["1001"] = {"proc": type("P", (), {"pid": 1, "poll": lambda self: code})(), "started": aw.time.time(),
                         "out": runlog.open(), "log": runlog, "prefix": "BD", "wt": tmp_path / "BD-7",
                         "branch": "bot/BD-7", "proj": None, "product": None, "pwt": None, "name": "BD-7",
                         "handover": folder, "dropbox": str(dropbox)}
    w._reap()
    assert not w.running
    assert drafts(dropbox) == ([SAVED] if noted else [])
    assert posted == ([f"@mark Review: read the page text || Where: {dropbox / bd.DRAFTS / SAVED}"] if noted else [])
    assert folder.exists() != noted


def test_both_prompts_send_documents_to_the_folder():
    import asana_webhook as aw
    import looper_runner as lr
    for prompt in (aw.AGENT_PROMPT, lr.TASK_PROMPT):
        assert "{documents}" in prompt and "Where your work goes" in prompt
        assert "Blocked: note what is to be written" not in prompt
