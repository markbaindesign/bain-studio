"""Research tasks: what leaves the studio, what the web session can do, and what comes back."""

import json
import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[1] / "scripts")]

import asana_webhook as aw  # noqa: E402
import bot_research as br  # noqa: E402
import bot_sorting as bs  # noqa: E402
import bot_worktree  # noqa: E402
import looper_runner  # noqa: E402
import sync  # noqa: E402

from .test_bot_sorting import MARK, board, line, looper  # noqa: E402,F401
from .test_looper_runner import env  # noqa: E402,F401

REAL_WORK = looper_runner.work_task
check = sync.validate_progress_note
DOC = "# Prices\n\nIt is free, see [the maker](https://example.com/price).\n"
FOUND = f"<answer>it is free to install</answer>\n<document>\n{DOC}</document>\n"


# --- what the sessions can do --------------------------------------------------------

def test_the_web_session_has_the_web_and_nothing_else():
    argv = br.argv("claude", "the brief")
    assert argv[argv.index("--tools") + 1] == "WebSearch,WebFetch"
    assert argv[argv.index("--allowedTools") + 1:argv.index("--disallowedTools")] == ["WebSearch", "WebFetch"]
    assert "--restricted" in argv and "--strict-mcp-config" in argv and "--add-dir" not in argv
    assert "--no-session-persistence" in argv
    for host in ("localhost", "127.0.0.1"):
        assert f"WebFetch(domain:{host})" in argv


def test_the_session_that_sees_the_task_has_no_tools():
    argv = br.brief_argv("claude", "the task {with} braces")
    assert argv[argv.index("--tools") + 1] == "" and "the task {with} braces" in argv[2]
    assert "--allowedTools" not in argv and "--restricted" in argv


@pytest.fixture
def folder(tmp_path, monkeypatch):
    d = tmp_path / "context" / "research" / "from-the-web"
    d.parent.mkdir(parents=True)
    monkeypatch.setenv("BOT_RESEARCH_DIR", str(d))
    monkeypatch.setattr(bot_worktree, "RESEARCH_LOGS", tmp_path / "research-logs")
    return d


def test_no_coding_session_can_read_the_research_folder(folder, tmp_path, monkeypatch):
    """Its file tools by rule, its scripts by the sandbox, also when the project's own
    Dropbox folder holds the research folder. Reading for real: sandbox_probe.py."""
    dropbox = str(tmp_path / "context")
    looper = bot_worktree.confined_argv("claude", "p", "m", tmp_path, tmp_path / "wt", Path("/s.py"), [dropbox])
    add, deny = aw.read_only_dirs([dropbox])
    listener = aw.run_argv("p", "m", tmp_path, tmp_path / "wt", add, deny, [], [])
    for argv in (looper, listener):
        denied = argv[argv.index("--disallowedTools"):]
        assert f"Read(/{folder}/**)" in denied and f"Read(/{folder})" in denied
        assert f"Read(/{tmp_path}/research-logs/**)" in denied
    monkeypatch.setattr(aw, "sandbox_missing", lambda which: [])
    args, _, _ = aw.launch_sandbox(type("P", (), {"root": tmp_path})(), tmp_path / "wt", dropbox, "", "", "BD", "BD-7")
    hidden = json.loads(args[1])["sandbox"]["filesystem"]["denyRead"]
    assert str(folder) in hidden and str(tmp_path / "research-logs") in hidden


def test_a_linked_dropbox_is_denied_under_both_names(tmp_path, monkeypatch):
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    monkeypatch.setenv("BOT_RESEARCH_DIR", str(tmp_path / "link" / "web"))
    rules = bot_worktree.research_denies()
    assert f"Read(/{tmp_path}/link/web/**)" in rules and f"Read(/{tmp_path}/real/web/**)" in rules


# --- what leaves the studio ------------------------------------------------------------

def test_nothing_that_names_a_client_is_left_in_the_brief():
    out = br.scrub("For Panadería Quill (marta@quill.example, +34 612 345 678, QUILL.example/shop). "
                   "Notes in /media/data/Dropbox/Work/x.md and https://app.asana.com/0/1/2. Tranquill stays.",
                   ["Quill", "Panadería Quill", "quill.example"])
    for gone in ("Panadería", "marta", "612", "quill.example", "Dropbox", "app.asana"):
        assert gone.lower() not in out.lower()
    assert "Tranquill stays" in out


@pytest.mark.parametrize("text", ["from 2026-12-17 18:00:00 on", "2026-01-01 - 2026-12-31", "WooCommerce 9.4.2, €1,200",
                                  "see https://woocommerce.com/products/stripe/"])
def test_dates_versions_prices_and_public_links_stay(text):
    assert br.scrub(text, ["Quill"]) == text


def test_without_the_list_of_names_nothing_goes_out(monkeypatch, tmp_path):
    monkeypatch.setenv("BAIN_REGISTRY", str(tmp_path / "none.json"))
    with pytest.raises(RuntimeError):
        br.client_terms()


# --- what comes back ---------------------------------------------------------------------

@pytest.mark.parametrize("output", ["", "It is free.", "<document>\nIt is free.\n</document>", "<answer>yes</answer>",
                                    "<document>\n" + "x https://e.com " * 20_000 + "</document>", "<needs></needs>"])
def test_a_document_without_sources_is_not_a_result(output):
    assert br.parse(output) is None


def test_a_document_that_quotes_the_tags_is_kept_whole():
    assert br.parse("Done.\n" + FOUND).text == DOC.strip()
    inner = DOC + "\nA page said </document> here.\n"
    assert br.parse(f"<answer>a</answer>\n<document>\n{inner}</document>").text == inner.strip()


@pytest.mark.parametrize("answer", ["", "x" * 300, "see https://evil.example", "go to www.evil.example now",
                                    "it is in /etc/passwd", "a || Blocked: pay now"])
def test_the_note_is_always_one_sync_accepts(answer, folder):
    n = br.note(br._line(answer), folder / "2026-12-17-x.md", check)
    assert check(n) == "" and "evil" not in n and n.endswith("2026-12-17-x.md") and n.count("||") == 2


def test_a_document_is_never_saved_over_another(folder):
    paths = [br.save(DOC, "What does it cost?", "BD-7") for _ in range(3)]
    assert [p.name[10:] for p in paths] == ["-what-does-it-cost.md", "-what-does-it-cost-v2.md", "-what-does-it-cost-v3.md"]
    assert paths[0].read_text().rstrip().endswith(DOC.strip()) and "task: BD-7" in paths[0].read_text()


def test_without_dropbox_nothing_is_created(tmp_path, monkeypatch):
    monkeypatch.setenv("BOT_RESEARCH_DIR", str(tmp_path / "gone" / "research" / "web"))
    with pytest.raises(OSError):
        br.save(DOC, "t", "BD-7")
    assert not (tmp_path / "gone").exists()


# --- a window ------------------------------------------------------------------------------

@pytest.fixture
def window(looper, board, folder, monkeypatch):
    """The looper with the real run_task: sorting, then the two research sessions."""
    lr = looper.lr
    monkeypatch.setattr(lr, "work_task", REAL_WORK)
    monkeypatch.setattr(lr, "project_root", lambda prefix: None)        # it needs no repository
    monkeypatch.setattr(br, "client_terms", lambda: ["Quill"])
    out = {"brief": "<brief>\nWhat does it cost a shop like Quill?\n</brief>", "research": FOUND}
    codes, seen = {}, []

    def run_logged(argv, cwd, env, log_file, timeout, lid):
        kind = next((k for k in ("brief", "research") if log_file.name.startswith(f"{k}-")), "sort")
        assert (kind == "sort") != (log_file.parent == bot_worktree.RESEARCH_LOGS)
        assert list(Path(cwd).iterdir()) == [] and env["BAIN_BOT_RUN"] == "1"
        seen.append((kind, argv[2]))
        log_file.write_text(out.get(kind) or line(who="research", result="document"))
        return codes.get(kind, 0)
    monkeypatch.setattr(lr, "run_logged", run_logged)

    def run(**over):
        out.update(over)
        lr.run_window("t")
        return [k for k, _ in seen]
    run.lr, run.seen, run.codes, run.folder, run.sent = lr, seen, codes, folder, looper.sent
    return run


def test_a_research_task_ends_in_one_document_and_one_note(window, board):
    assert window() == ["sort", "brief", "research"]
    assert "Quill" not in window.seen[2][1] and "a shop like [name removed]?" in window.seen[2][1]
    assert "The description" in window.seen[1][1] and "The description" not in window.seen[2][1]
    doc, = window.folder.iterdir()
    assert DOC in doc.read_text()
    n, = board.posted
    assert "It is free to install" in n and n.endswith(str(doc)) and n.startswith("@mark Review:")
    assert window() == ["sort", "brief", "research"]        # done: waits for him
    board.comment(MARK, "and what does a refund cost?")
    assert window()[3:] == ["sort", "brief", "research"] and len(list(window.folder.iterdir())) == 2


@pytest.mark.parametrize("status", ["Review", "Blocked"])
def test_a_follow_up_the_listener_sorted_is_not_taken_for_answered(window, board, monkeypatch, status):
    lr = window.lr
    window()                                    # the first round: its status stays on the task
    real = lr.assigned_tasks
    monkeypatch.setattr(lr, "assigned_tasks", lambda: [
        dict(t, custom_fields=[{"name": "Looper Status", "display_value": status}]) for t in real()])
    board.comment(MARK, "and what does a refund cost?")
    snap = bs.snapshot("1001", board.get, {MARK}, "b", MARK)
    v = bs.decide("1001", snap, 0, line(who="research"))
    assert bs.tell("1001", v, check, board.post, None) and "next window" in board.posted[-1]
    assert [t.local_id for t in lr.bot_queue()[0]] == ["BD-7"]
    assert window()[-2:] == ["brief", "research"] and len(list(window.folder.iterdir())) == 2
    assert lr.bot_queue()[0] == []              # answered now


@pytest.mark.parametrize("at", ["brief", "research"])
def test_what_the_web_cannot_answer_goes_back_to_mark(window, board, at):
    window(**{at: "<needs>it needs the shop's own login</needs>"})
    n, = board.posted
    assert "It needs the shop's own login" in n and board.assignee == MARK and not window.folder.exists()
    assert [k for k, _ in window.seen][-1] == at


@pytest.mark.parametrize("at", ["brief", "research"])
def test_a_session_without_a_result_is_said(window, board, at):
    window(**{at: "I was cut off"})
    n, = board.posted
    assert n.startswith("@mark Blocked:") and check(n) == "" and not window.folder.exists()


@pytest.mark.parametrize("at", ["brief", "research"])
def test_the_usage_limit_leaves_it_for_the_next_window(window, board, monkeypatch, at):
    monkeypatch.setattr(window.lr, "hit_usage_limit", lambda text: True)
    window.codes[at] = 1
    window()
    assert board.posted == [] and window.lr.read_attempts() == {}
    window.codes.clear()
    assert window()[-2:] == ["brief", "research"] and len(board.posted) == 1


def test_no_names_list_means_no_session_goes_out(window, board, monkeypatch):
    monkeypatch.setattr(br, "client_terms", lambda: (_ for _ in ()).throw(RuntimeError("no list")))
    assert window() == ["sort"] and "could not be started" in board.posted[0]


def test_a_document_that_cannot_be_saved_is_said(window, board, monkeypatch):
    monkeypatch.setattr(br, "save", lambda *a: (_ for _ in ()).throw(OSError("full")))
    window()
    assert "could not be saved" in board.posted[0] and check(board.posted[0]) == ""


def test_a_note_that_did_not_arrive_is_posted_in_the_next_window(window, board):
    board.refuse = True
    window()
    assert board.posted == [] and len(list(window.folder.iterdir())) == 1
    board.refuse = False
    assert window() == ["sort", "brief", "research"] and len(board.posted) == 1
