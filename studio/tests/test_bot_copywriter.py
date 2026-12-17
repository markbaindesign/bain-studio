"""The copywriter's pass over public text a bot wrote."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bot_copywriter as bc  # noqa: E402
import bot_documents as bd  # noqa: E402
import sync  # noqa: E402

from .test_bot_documents import SAVED, drafts, writer  # noqa: E402,F401
from .test_looper_runner import env, reviewed, task  # noqa: E402,F401

check = sync.validate_progress_note
DONE = '<copy>{"claims": ["Has the bakery really been open since 1998?"]}</copy>'


@pytest.fixture(autouse=True)
def rulebook(tmp_path, monkeypatch):
    for attr, name in (("VOICE", "voice.md"), ("WORDS", "words.md"), ("AGENT", "agent.md")):
        (tmp_path / name).write_text(f"---\nname: x\n---\nTHE {attr}\n")
        monkeypatch.setattr(bc, attr, tmp_path / name)


@pytest.fixture
def wt(tmp_path, monkeypatch):
    for k in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(k, "t@example.com")
    root = tmp_path / "site"
    root.mkdir()
    git(root, "init", "-q")
    (root / "old.html").write_text("old")
    git(root, "add", ".")
    git(root, "commit", "-qm", "init")
    return root


def git(cwd, *a):
    return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout


def commit(wt, **files):
    since = bc.head(wt)
    for name, text in files.items():
        p = wt / name.replace("__", "/").replace("_html", ".html").replace("_md", ".md").replace("_py", ".py")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "work")
    return since


# --- what is handed to the copywriter ----------------------------------------

def test_it_gets_copies_of_the_text_and_the_rules_and_nothing_else(wt):
    since = commit(wt, page_html="new page", docs__notes_md="internal", CLAUDE_md="internal", tool_py="code")
    hand = bd.prepare(wt)
    (hand / "post.md").write_text("a post")
    (hand / bd.NOTE).write_text("@mark Review: x")
    job = bc.prepare([(wt, since)], hand)
    folder = Path(job.folder)
    assert sorted(str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file()) == [
        "rules/brand-voice.md", "rules/word-choice.md", "texts/code/site/page.html", "texts/documents/post.md"]
    argv = bc.argv("claude", job)
    allowed = argv[argv.index("--allowedTools") + 1:argv.index("--disallowedTools")]
    assert allowed == [f"Read(/{folder}/**)", f"Edit(/{folder}/texts/**)"]
    assert "Bash" not in argv[argv.index("--tools") + 1] and "--restricted" in argv and "--add-dir" not in argv
    assert "THE AGENT" in argv[2] and "name: x" not in argv[2]
    bc.finish(job, 1, "", "BD-7")


@pytest.mark.parametrize("name,text", [
    ("src/Hero.tsx", True), ("latest.php", True), ("contest.html", True), ("src/Hero.test.tsx", False),
    ("x.spec.ts", False), ("__tests__/x.js", False), ("tests/page.html", False), ("inc/HeroTest.php", False),
    ("test_page.html", False)])
def test_a_test_is_not_public_text(wt, name, text):
    since = bc.head(wt)
    (wt / name).parent.mkdir(parents=True, exist_ok=True)
    (wt / name).write_text("x")
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "x")
    assert bc.changed_texts(wt, since) == ([name] if text else [])


def test_changes_the_session_left_uncommitted_are_not_swept_in(wt):
    since = commit(wt, page_html="committed")
    (wt / "page.html").write_text("a loose end")
    before = bc.head(wt)
    job = bc.prepare([(wt, since)], bd.prepare(wt))
    assert bc.finish(job, 0, DONE, "BD-7").status == bc.UNEDITED
    assert bc.head(wt) == before and (wt / "page.html").read_text() == "a loose end"


def test_only_this_sessions_text_is_edited(wt):
    commit(wt, earlier_html="from an earlier run")
    assert bc.prepare([(wt, bc.head(wt))], bd.prepare(wt)) is None


def test_a_linked_text_is_never_read(wt, tmp_path):
    (tmp_path / "private.html").write_text("SECRET")
    since = bc.head(wt)
    (wt / "page.html").symlink_to(tmp_path / "private.html")
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "x")
    job = bc.prepare([(wt, since)], bd.prepare(wt))
    assert job.problem and not list(Path(job.folder).rglob("*.html"))
    assert bc.finish(job, 0, DONE, "BD-7").status == bc.UNEDITED


def test_without_the_voice_document_nothing_is_edited(wt, monkeypatch):
    monkeypatch.setattr(bc, "VOICE", Path("/nowhere/voice.md"))
    job = bc.prepare([(wt, commit(wt, page_html="x"))], bd.prepare(wt))
    assert bc.finish(job, 0, DONE, "BD-7").status == bc.UNEDITED and not Path(job.folder).exists()


# --- what comes back ----------------------------------------------------------

@pytest.fixture
def job(wt):
    since = commit(wt, page_html="cocky page", other_html="fine")
    hand = bd.prepare(wt)
    (hand / "post.md").write_text("cocky post")
    return bc.prepare([(wt, since)], hand), hand


def edit(job, **texts):
    for kind, text in texts.items():
        name = {"code": "texts/code/site/page.html", "doc": "texts/documents/post.md"}[kind]
        (Path(job.folder) / name).write_text(text)


def test_edited_text_goes_back_and_the_code_is_committed(wt, job):
    j, hand = job
    edit(j, code="plain page", doc="plain post")
    e = bc.finish(j, 0, f"report\n{DONE}\n", "BD-7")
    assert e.status == bc.EDITED and e.claims == ("Has the bakery really been open since 1998?",)
    assert (hand / "post.md").read_text() == "plain post" and (wt / "page.html").read_text() == "plain page"
    assert git(wt, "show", "--name-only", "--format=%s").split("\n\n") == [
        "Edit the text in the studio's voice (BD-7)", "page.html\n"]
    assert git(wt, "status", "--porcelain") == "" and not Path(j.folder).exists()


@pytest.mark.parametrize("code,output", [(1, DONE), (0, "I ran out of time"), (0, "<copy>not json</copy>"),
                                         (0, '<copy>{"claims": "none"}</copy>')])
def test_half_an_edit_is_never_used(wt, job, code, output):
    j, hand = job
    edit(j, code="half", doc="half")
    assert bc.finish(j, code, output, "BD-7").status == bc.UNEDITED
    assert (hand / "post.md").read_text() == "cocky post" and (wt / "page.html").read_text() == "cocky page"


@pytest.mark.parametrize("spoil", [lambda p: p.write_text(" \n"), lambda p: p.unlink(),
                                   lambda p: (p.unlink(), p.symlink_to("/etc/hostname"))])
def test_a_spoiled_copy_spoils_the_whole_edit(wt, job, spoil):
    j, hand = job
    edit(j, doc="plain post")
    spoil(Path(j.folder) / "texts/code/site/page.html")
    assert bc.finish(j, 0, DONE, "BD-7").status == bc.UNEDITED
    assert (hand / "post.md").read_text() == "cocky post" and (wt / "page.html").read_text() == "cocky page"


def test_a_commit_that_fails_puts_every_text_back(wt, job, monkeypatch):
    j, hand = job
    edit(j, code="plain page", doc="plain post")
    real = bc.bot_worktree._git
    monkeypatch.setattr(bc.bot_worktree, "_git", lambda cwd, *a: subprocess.CompletedProcess(a, 1, "", "no")
                        if "commit" in a else real(cwd, *a))
    assert bc.finish(j, 0, DONE, "BD-7").status == bc.UNEDITED
    assert (hand / "post.md").read_text() == "cocky post" and git(wt, "status", "--porcelain") == ""


def test_text_that_was_already_right_is_left_alone(wt, job):
    before = bc.head(wt)
    e = bc.finish(job[0], 0, '<copy>{"claims": []}</copy>', "BD-7")
    assert e == bc.Edited(bc.UNCHANGED, ()) and bc.head(wt) == before


def test_a_products_own_repo_is_edited_too_and_both_or_neither(wt, tmp_path, monkeypatch):
    product = tmp_path / "theme"
    subprocess.run(["git", "clone", "-q", str(wt), str(product)], check=True)
    trees = [(t, commit(t, page_html="cocky")) for t in (wt, product)]
    heads = [bc.head(t) for t in (wt, product)]
    real = bc.bot_worktree._git
    for fails in (True, False):
        job = bc.prepare(trees, bd.prepare(wt))
        assert len(job.texts) == 2
        for copy, _, _ in job.texts:
            (Path(job.folder) / copy).write_text("plain")
        monkeypatch.setattr(bc.bot_worktree, "_git", lambda cwd, *a: subprocess.CompletedProcess(a, 1, "", "no")
                            if fails and "commit" in a and cwd == product else real(cwd, *a))
        e = bc.finish(job, 0, DONE, "BD-7")
        assert [git(t, "status", "--porcelain") for t in (wt, product)] == ["", ""]
        if fails:
            assert e.status == bc.UNEDITED and [bc.head(t) for t in (wt, product)] == heads
    assert e.status == bc.EDITED and [(t / "page.html").read_text() for t in (wt, product)] == ["plain"] * 2


def test_the_note_says_which_files_the_copywriter_does_not_open(wt):
    hand = bd.prepare(wt)
    (hand / "prices.csv").write_text("a,b")
    e = bc.finish(bc.prepare([], hand), 1, "", "BD-7")
    assert "not been edited" in e.status and "CSV" in e.status
    (hand / "post.md").write_text("x")
    (hand / "logo.svg").write_text("<svg/>")
    e = bc.finish(bc.prepare([], hand), 0, DONE, "BD-7")
    assert e.status == f"{bc.UNCHANGED}, but did not open the CSV, SVG files"
    assert e.status in bc.note("@mark Review: x", e, check)


# --- the note -----------------------------------------------------------------

LONG = "x" * 140


@pytest.mark.parametrize("text", [
    "", "@mark Review: read the page", f"@mark Review: {LONG} || {LONG} || {LONG} || Gaps: {LONG}",
    "@mark Review: read it || Changed the page || Check: || 1. Open it || 2. Read it || Gaps: no preview",
    "@mark Review: see /etc/passwd || x", "@mark Blocked: which page? || I looked in the menu"])
@pytest.mark.parametrize("claims", [(), ("Is it 1998?",), ("Is it 1998?", "see https://example.com/x", LONG * 2)])
@pytest.mark.parametrize("status", [bc.EDITED, bc.UNEDITED])
def test_the_note_always_fits_and_says_whether_the_text_was_edited(text, claims, status):
    n = bc.note(text, bc.Edited(status, claims), check)
    assert check(n) == "" and status in n and n.startswith("@mark ")
    assert ("1998" in n) == bool(claims) and n.count("Check:") <= 1
    if len(claims) > 1:
        assert "the copywriter questioned one" in n


def test_the_sessions_own_lines_stay_when_there_is_room():
    n = bc.note("@mark Review: read it || Wrote the page || Check: || 1. Open it || Gaps: none tried",
                bc.Edited(bc.EDITED, ()), check)
    assert n == f"@mark Review: read it || Wrote the page || {bc.EDITED} || Check: || 1. Open it || Gaps: none tried"


# --- the looper -----------------------------------------------------------------

COPYWRITER = '''#!/bin/sh
case "$2" in *"the studio's copywriter"*)
  [ -n "$FAKE_COPY_FAILS" ] && exit 1
  for f in $(find texts -type f); do printf 'in our voice' > "$f"; done
  echo '<copy>{"claims": ["Is it open on Mondays?"]}</copy>'
  exit 0;;
esac
'''


@pytest.fixture
def public(writer, tmp_path, monkeypatch):
    """The document-writing session of test_bot_documents, with a copywriter after it."""
    fake = tmp_path / "claude"
    fake.write_text(fake.read_text().replace("#!/bin/sh\n", COPYWRITER, 1)
                    .replace("echo work > work.txt && git add work.txt", "echo work > page.html && git add page.html"))
    return writer


def public_task():
    t = task("BD-7")
    t.public = True
    return t


def test_a_document_is_edited_before_it_is_saved(public, monkeypatch):
    r = public
    monkeypatch.setenv("FAKE_WORK", "")
    assert r.lr.work_task(public_task(), "RUN") == "COMPLETE"
    assert (r.dropbox / bd.DRAFTS / SAVED).read_text() == "in our voice"
    (_, note), = r.calls["notes"]
    assert bc.EDITED in note and "1. Is it open on Mondays?" in note and SAVED in note


def test_a_failed_edit_is_said_and_the_text_still_arrives(public, monkeypatch):
    r = public
    monkeypatch.setenv("FAKE_WORK", "")
    monkeypatch.setenv("FAKE_COPY_FAILS", "1")
    r.lr.work_task(public_task(), "RUN")
    assert (r.dropbox / bd.DRAFTS / SAVED).read_text() == "the text"
    assert bc.UNEDITED in r.calls["notes"][0][1]


def test_the_claims_still_reach_mark_when_the_document_cannot_be_saved(public, monkeypatch):
    r = public
    monkeypatch.setenv("FAKE_WORK", "")
    (r.lr.project_root("BD")[0] / "CLAUDE.md").write_text("no folder\n")
    r.lr.work_task(public_task(), "RUN")
    (_, n), = r.calls["notes"]
    assert n.startswith("@mark Blocked:") and bc.EDITED in n and "Is it open on Mondays?" in n and check(n) == ""


def test_page_text_in_the_code_is_edited_before_the_review_and_stays_with_mark(public, monkeypatch):
    r = public
    monkeypatch.setenv("FAKE_DOC", "")
    seen = []
    real = r.ar.evaluate
    monkeypatch.setattr(r.ar, "evaluate", lambda root, branch, *a, **k:
                        seen.append(r.git("show", f"{branch}:page.html")) or real(root, branch, *a, **k))
    r.decisions += [(r.ar.MERGE, "ok")]
    r.lr.work_task(public_task(), "RUN")
    assert seen == ["in our voice"] and r.merged and not r.done
    assert len(r.calls["notes"]) == 1 and bc.EDITED in r.calls["notes"][0][1]


@pytest.mark.parametrize("fails,status", [("", bc.EDITED), ("1", bc.UNEDITED)])
@pytest.mark.parametrize("kind", ["ask", "fix", "overtaken"])
def test_a_note_about_the_code_still_says_whether_the_text_was_edited(public, monkeypatch, kind, fails, status):
    r = public
    monkeypatch.setenv("FAKE_DOC", "")
    monkeypatch.setenv("FAKE_COPY_FAILS", fails)
    if kind == "ask":
        r.decisions += [(r.ar.ASK, "it deletes tests", (), "s", "", "", 1, (), True, "", ("it deletes tests",))]
    elif kind == "fix":
        r.decisions += [(r.ar.FIX, "bad", ("x",)), (r.ar.FIX, "bad", ("x",))]
    else:
        r.decisions += [(r.ar.MERGE, "ok")]
        r.board["task"]["completed"] = True
    r.lr.work_task(public_task(), "RUN")
    (_, n), = r.calls["notes"]
    assert status in n and check(n) == "" and not r.merged
    assert ("Is it open on Mondays?" in n) == (not fails)


@pytest.mark.parametrize("broken", ["prepare", "argv"])
def test_a_crash_in_the_step_never_costs_the_document(public, monkeypatch, broken):
    r = public
    monkeypatch.setenv("FAKE_WORK", "")
    folders = []
    real = bc.prepare

    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(bc, "prepare", lambda *a: folders.append(real(*a)) or folders[-1])
    monkeypatch.setattr(bc, broken, boom)
    assert r.lr.work_task(public_task(), "RUN") == "COMPLETE"
    assert (r.dropbox / bd.DRAFTS / SAVED).read_text() == "the text" and bc.UNEDITED in r.calls["notes"][0][1]
    assert not any(Path(j.folder).exists() for j in folders)


def test_a_task_without_the_tag_never_meets_the_copywriter(public, monkeypatch):
    r = public
    monkeypatch.setenv("FAKE_WORK", "")
    r.lr.work_task(task("BD-7"), "RUN")
    assert (r.dropbox / bd.DRAFTS / SAVED).read_text() == "the text"
    assert "opywriter" not in r.calls["notes"][0][1] and "A copywriter edits it" not in r.argv.read_text()


def test_the_tag_marks_a_task():
    assert bc.wanted({"tags": [{"name": "public TEXT"}]}) and not bc.wanted({"tags": [{"name": "SEO"}]})
    assert not bc.wanted({})


# --- the listener -----------------------------------------------------------------

@pytest.mark.parametrize("copy_code,text,status", [(0, "in our voice", bc.EDITED), (1, "the text", bc.UNEDITED)])
def test_the_listener_waits_for_the_copywriter_without_blocking(wt, tmp_path, monkeypatch, copy_code, text, status):
    import asana_webhook as aw
    monkeypatch.setattr(aw, "log", lambda m: None)
    monkeypatch.setattr(aw, "_notify", lambda m, p: None)
    monkeypatch.setattr(aw, "run_env", lambda root, path_prefix="": ({}, ""))
    monkeypatch.setattr(aw, "tidy_worktree", lambda proj, wt, branch: "removed")
    posted, copy = [], {"code": None}
    monkeypatch.setattr(aw.subprocess, "run", lambda argv, **k: posted.append(argv[-1]) or
                        type("P", (), {"returncode": 0, "stdout": "", "stderr": ""})())

    class Popen:
        pid = 2

        def __init__(self, argv, cwd, stdout, **k):
            copy.update(cwd=Path(cwd), out=stdout)

        def poll(self):
            return copy["code"]
    monkeypatch.setattr(aw.subprocess, "Popen", Popen)
    monkeypatch.setattr(bc, "changed_texts", lambda wt, since: [])
    dropbox = tmp_path / "Dropbox"
    dropbox.mkdir()
    hand = bd.prepare(wt)
    (hand / "page.html").write_text("the text")
    (hand / bd.NOTE).write_text("@mark Review: read the page text")
    runlog = tmp_path / "run.log"
    runlog.write_text("")
    w = aw.Worker()
    w.running["1001"] = {"proc": type("P", (), {"pid": 1, "poll": lambda self: 0})(), "started": aw.time.time(),
                         "out": runlog.open(), "log": runlog, "prefix": "BD", "wt": wt, "branch": "bot/BD-7",
                         "proj": type("J", (), {"root": wt})(), "product": None, "pwt": None, "name": "BD-7",
                         "handover": hand, "dropbox": str(dropbox), "public": True, "before": [], "limit": 3600}
    w._reap()
    w._reap()
    assert "1001" in w.running and posted == [] and drafts(dropbox) == []      # the copywriter is at work
    (copy["cwd"] / "texts/documents/page.html").write_text("in our voice")
    copy["out"].write(DONE + "\n")
    copy["code"] = copy_code
    w._reap()
    assert not w.running and (dropbox / bd.DRAFTS / SAVED).read_text() == text
    assert len(posted) == 1 and status in posted[0] and SAVED in posted[0]
