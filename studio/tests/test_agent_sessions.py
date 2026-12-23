"""The Agents page: reading conversations and prompts, and refusing to type in the wrong place.
The screens are as Claude Code 2.1.357 drew them."""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

DASH = Path(__file__).parent.parent / "dashboard"
_spec = importlib.util.spec_from_file_location("agent_sessions", DASH / "agent_sessions.py")
a = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(a)

RULE = "─" * 60
PERMISSION = f"""❯ Run exactly this: touch hello.txt
● Creating empty file hello.txt
{RULE}
 Bash command
 Create empty file hello.txt
{"╌" * 60}
 touch hello.txt
{"╌" * 60}
 Do you want to proceed?
 ❯ 1. Yes
   2. Yes, and always allow access to /tmp/a-long-path
      from this project
   3. No
 tab to amend · esc to cancel
"""
QUESTION = f"""● Tea or coffee?
{RULE}
  Ask · Drink
  Tea or coffee?
  ❯ 1. Tea
       A milder drink.
    2. Coffee
       A stronger drink.
    3. Type something else
  ↑/↓ to navigate · enter to select · esc to cancel
"""
TICKS = f"""{RULE}
  Ask  Drink ✔   Extras   Submit
  Which extras?
  ❯ 1. [✔] Milk
           A splash.
    2. [ ] Sugar
    3. [ ] Type something else
       Next
  ↑/↓ to navigate · space to toggle · esc to cancel
"""
SUBMIT = f"""{RULE}
  Ask  Drink ✔   Extras ✔   Submit
  Drink:   Coffee
  ❯ 1. Submit answers
    2. Cancel
  enter to select · esc to cancel
"""


def box(inside):
    return f"● Done.\n{RULE}\n\x1b[39m❯\xa0{inside}\n{RULE}\n  status line\n"


# --- Reading the screen ---

def test_a_permission_request():
    p = a.read_prompt(PERMISSION)
    assert p["title"] == "Do you want to proceed?"
    assert p["detail"] == "Bash command\nCreate empty file hello.txt\ntouch hello.txt"
    assert [(o["key"], o["label"]) for o in p["options"]] == [
        ("1", "Yes"), ("2", "Yes, and always allow access to /tmp/a-long-path"), ("3", "No")]
    assert p["options"][1]["note"] == "from this project"
    assert p["own"] is None and not p["multi"]


def test_a_question_keeps_own_words_apart():
    p = a.read_prompt(QUESTION)
    assert p["title"] == "Tea or coffee?" and p["detail"] == ""
    assert [(o["label"], o["note"]) for o in p["options"]] == [("Tea", "A milder drink."), ("Coffee", "A stronger drink.")]
    assert p["own"] == "3"


def test_tick_boxes_and_the_final_check():
    p = a.read_prompt(TICKS)
    assert p["multi"] and [o["on"] for o in p["options"]] == [True, False]
    s = a.read_prompt(SUBMIT)
    assert (s["title"], s["detail"]) == ("Send these answers?", "Drink:   Coffee")


def test_a_numbered_list_in_the_command_is_not_taken_for_the_answers():
    p = a.read_prompt(PERMISSION.replace(" touch hello.txt\n", " echo '\n 1. delete it\n 2. keep it'\n", 1)
                      .replace("Run exactly this: echo", "x"))
    assert [o["label"] for o in p["options"]][0] == "Yes" and len(p["options"]) == 3


def test_no_question_on_screen():
    assert a.read_prompt(box("")) is None
    assert a.read_prompt("") is None


def test_the_token_changes_with_the_question_and_not_with_the_cursor():
    moved = PERMISSION.replace(" ❯ 1. Yes", "   1. Yes").replace("   3. No", " ❯ 3. No")
    assert a.read_prompt(moved)["token"] == a.read_prompt(PERMISSION)["token"]
    assert a.read_prompt(PERMISSION.replace("hello.txt", "other.txt"))["token"] != a.read_prompt(PERMISSION)["token"]
    # What an answer allows can run on to its second line.
    assert a.read_prompt(PERMISSION.replace("from this project", "from anywhere"))["token"] != a.read_prompt(PERMISSION)["token"]


def test_unsent_text_is_told_from_a_suggestion():
    assert a.draft(box("")) == ""
    assert a.draft(box("\x1b[2myes, do that\x1b[0m")) == ""
    assert a.draft(box("half a thought")) == "half a thought"
    assert a.draft(box("\x1b[38;5;2mgreen but typed\x1b[39m")) == "green but typed"
    assert a.draft(PERMISSION) is None


DIVIDED = f"""  harmless
{RULE}
 Bash command
 Tidy up
{"╌" * 60}
 │ rm -rf important
 │ cat > x <<'X'
 │ {"─" * 58}
 {"─" * 59}
 │  harmless
 │ X
{"╌" * 60}
 Do you want to proceed?
 ❯ 1. Yes
   2. No
 tab to amend · esc to cancel
"""


def test_dashes_in_a_command_do_not_hide_what_is_above_them():
    p = a.read_prompt(DIVIDED)
    assert "rm -rf important" in p["detail"] and p["detail"].startswith("Bash command")


def test_a_request_that_does_not_fit_on_the_screen_is_not_offered():
    cut = PERMISSION.split(RULE + "\n")[1]
    assert a.read_prompt(cut) is None
    assert a.read_prompt(cut.replace(" tab to amend", " ↑ 36 more lines\n tab to amend")) is None
    assert a.read_prompt(PERMISSION.replace(" tab to amend", " ↑ 1 more line\n tab to amend")) is None


def test_words_that_start_with_ask_are_kept():
    p = a.read_prompt(QUESTION.replace("  Tea or coffee?\n  ❯", "  Ask the client first?\n  ❯"))
    assert p["title"] == "Ask the client first?"
    p = a.read_prompt(PERMISSION.replace(" Create empty file hello.txt", " Ask the server for its version"))
    assert "Ask the server for its version" in p["detail"]


# --- Reading a conversation ---

def user(content, kind="human", **more):
    return {"type": "user", "origin": {"kind": kind, **more}, "message": {"content": content}}


def said(*blocks):
    return {"type": "assistant", "message": {"content": list(blocks)}}


def tool(name, **given):
    return {"type": "tool_use", "name": name, "input": given}


def test_a_conversation_shows_what_was_done_and_never_what_came_back():
    lines = [json.dumps(x) for x in [
        user("Fix it<system-reminder>internal</system-reminder>"),
        said(tool("Bash", command="cat .env", description="Look at the settings")),
        {"type": "user", "message": {"content": [{"type": "tool_result", "content": "SECRET=1"}]}},
        said({"type": "thinking", "thinking": "private"}, tool("Read", file_path="/a/b.py")),
        said({"type": "text", "text": "Fixed."}),
        user("[body]", kind="peer", name="Inbox check"),
        {"type": "attachment", "attachment": {"type": "queued_command", "prompt": "and this", "origin": {"kind": "human"}}},
        {"type": "attachment", "attachment": {"type": "queued_command", "prompt": "<task>", "origin": {"kind": "task-notification"}}},
        {**said({"type": "text", "text": "from a subagent"}), "isSidechain": True},
        user("<command-name>/recap</command-name><command-args>now</command-args>"),
    ]] + ["not json"]
    got = a.parse(lines)
    assert [(i["who"], i["text"]) for i in got] == [
        ("you", "Fix it"), ("steps", "Ran 1 command, read 1 file"), ("agent", "Fixed."),
        ("other", "Message from Inbox check"), ("you", "and this"), ("you", "/recap now")]
    assert got[1]["steps"] == ["Look at the settings", "Read b.py"]
    assert "SECRET" not in json.dumps(got) and "private" not in json.dumps(got)


# --- Typing ---

class Pane:
    """A tmux pane that records the keys and shows the next screen after each."""
    def __init__(self, *screens):
        self.screens, self.keys, self.pasted = list(screens), [], []

    def tmux(self, *args, text=None):
        if args[0] == "capture-pane":
            return self.screens[0]
        if args[0] == "display-message":
            return "0\n"
        if args[0] == "load-buffer":
            self.pasted.append(text)
        if args[0] == "send-keys":
            self.keys.append(args[-1])
            if len(self.screens) > 1:
                self.screens.pop(0)
        return ""


@pytest.fixture
def session(monkeypatch):
    row = {"session_id": "s1", "status": "idle", "kind": "interactive", "where": "w:0.0", "pid": 1, "name": "", "title": "",
           "project": "p", "account": "bain", "waiting_for": "", "for": 5, "transcript": None}

    def start(*screens, **more):
        a._listed["at"] = -1e9   # or a listing from the last test is still fresh
        row.update(more)
        pane = Pane(*screens)
        monkeypatch.setattr(a, "tmux", pane.tmux)
        return pane
    monkeypatch.setattr(a.status, "collect", lambda: [row])
    monkeypatch.setattr(a, "in_front", lambda pid: True)
    monkeypatch.setattr(a.time, "sleep", lambda s: None)
    return start


def token(screen):
    return a.read_prompt(screen)["token"]


def test_a_message_is_pasted_then_entered(session):
    pane = session(box(""))
    a.send("s1", "hello\nthere\x1b[201~\x03")
    assert pane.pasted == ["hello\nthere[201~"]
    assert pane.keys == ["Enter"]


@pytest.mark.parametrize("screen, why", [(box("half a thought"), "unsent text"), ("$ vim\n", "something else")])
def test_a_message_is_refused_when_the_box_is_not_free(session, screen, why):
    pane = session(screen)
    with pytest.raises(a.Refused, match=why):
        a.send("s1", "hello")
    assert pane.keys == [] and pane.pasted == []


def test_an_answer_sends_its_key(session):
    pane = session(PERMISSION, status="waiting")
    a.answer("s1", token(PERMISSION), "3")
    assert pane.keys == ["3"]


@pytest.mark.parametrize("seen, choice", [(QUESTION, "1"), (PERMISSION, "7"), (PERMISSION, "next"), (PERMISSION, None)])
def test_an_answer_to_another_question_or_not_on_the_list_is_refused(session, seen, choice):
    pane = session(PERMISSION, status="waiting")
    with pytest.raises(a.Refused):
        a.answer("s1", token(seen), choice)
    assert pane.keys == []


def test_an_answer_after_the_question_has_gone_is_refused(session):
    pane = session(box(""), status="idle")
    with pytest.raises(a.Refused):
        a.answer("s1", token(PERMISSION), "1")
    assert pane.keys == []


def test_own_words_answer_a_question_and_decline_a_request(session):
    pane = session(QUESTION, status="waiting")
    a.send("s1", "water", token(QUESTION))
    assert (pane.keys, pane.pasted) == (["3", "Enter"], ["water"])
    pane = session(PERMISSION, box(""), status="waiting")
    a.send("s1", "do not", token(PERMISSION))
    assert (pane.keys, pane.pasted) == (["Escape", "Enter"], ["do not"])


@pytest.mark.parametrize("status", ["working", "idle", "done", "shell"])
def test_an_own_words_answer_is_refused_once_the_question_has_gone(session, status):
    pane = session(box(""), status=status)
    with pytest.raises(a.Refused, match="already been answered"):
        a.send("s1", "yes, go on", token(QUESTION))
    assert pane.keys == [] and pane.pasted == []


@pytest.mark.parametrize("after, why", [(box("half a thought"), "unsent text"), ("$ vim\n", "something else")])
def test_a_refusal_after_declining_says_the_request_was_declined(session, after, why):
    pane = session(PERMISSION, after, status="waiting")
    with pytest.raises(a.Refused, match=f"request was declined, but your message was not sent.*{why}"):
        a.send("s1", "do not", token(PERMISSION))
    assert pane.keys == ["Escape"] and pane.pasted == []


def test_interrupt_only_while_working(session):
    pane = session(box(""), status="idle")
    with pytest.raises(a.Refused):
        a.interrupt("s1")
    assert pane.keys == []
    pane = session(box(""), status="working")
    a.interrupt("s1")
    assert pane.keys == ["Escape"]


@pytest.mark.parametrize("more", [{"where": "-"}, {"kind": "background"}])
def test_a_session_that_does_not_hold_the_keyboard_is_read_only(session, more):
    pane = session(box(""), **more)
    assert a.detail("s1")["can_type"] is False
    with pytest.raises(a.Refused):
        a.send("s1", "hello")
    assert pane.keys == []


def test_a_process_started_inside_another_session_is_not_in_front():
    assert a.in_front(2 ** 30) is False


def test_a_closed_session(session):
    session(box(""))
    with pytest.raises(LookupError):
        a.send("gone", "hello")


@pytest.fixture
def clients(session, monkeypatch):
    """tmux clients as (last used, pid, name, session); returns what was switched."""
    def attach(*attached, **row):
        session(box(""), **row)
        switched = []

        def tmux(*args, text=None):
            if args[0] == "list-clients":
                return "".join("\t".join(map(str, c)) + "\n" for c in attached)
            switched.append(args)
            return ""
        monkeypatch.setattr(a, "tmux", tmux)
        return switched
    return attach


def test_show_in_terminal_prefers_the_client_already_there(clients):
    switched = clients((100, 11, "/dev/pts/1", "w"), (900, 22, "/dev/pts/2", "other"))
    assert a.show_terminal("s1") == 11
    assert switched == [("switch-client", "-c", "/dev/pts/1", "-t", "w:0.0")]


def test_show_in_terminal_otherwise_takes_the_one_used_last(clients):
    switched = clients((900, 22, "/dev/pts/2", "other"), (1000, 33, "/dev/pts/3", "third"))
    assert a.show_terminal("s1") == 33
    assert switched[0][2] == "/dev/pts/3"


def test_show_in_terminal_needs_a_client_and_a_session_in_tmux(clients):
    for switched in (clients(), clients((1, 11, "/dev/pts/1", "w"), where="-")):
        with pytest.raises(a.Refused):
            a.show_terminal("s1")
        assert switched == []


# --- Who may ask ---

@pytest.fixture
def client(monkeypatch, tmp_path):
    pytest.importorskip("flask")
    (tmp_path / "recurring-transactions.yaml").write_text("recurring: []\n")
    monkeypatch.setenv("FINANCE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("GNUCASH_FILE", "/nonexistent")
    monkeypatch.syspath_prepend(str(DASH))
    monkeypatch.delitem(sys.modules, "gnucash_parser", raising=False)
    spec = importlib.util.spec_from_file_location("dashboard_server", DASH / "server.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    monkeypatch.setattr(server.agent_sessions, "listing", lambda: {"sessions": []})
    monkeypatch.setattr(server.agent_sessions, "send", lambda *x: sent.append(x))
    sent = server.app.sent = []
    yield server.app.test_client()
    sys.modules.pop("gnucash_parser", None)


@pytest.mark.parametrize("path", ["/", "/screen/2", "/api/agents/key"])
def test_no_page_can_be_put_in_a_frame(client, path):
    headers = client.get(path).headers
    assert headers["X-Frame-Options"] == "DENY"
    assert headers["Content-Security-Policy"] == "frame-ancestors 'none'"


def test_only_the_page_on_this_machine_gets_in(client):
    sent = client.application.sent
    assert client.get("/api/agents/key").status_code == 403
    assert client.get("/api/agents/key", headers={"X-Dashboard": "1"}, base_url="http://evil.example").status_code == 403
    key = client.get("/api/agents/key", headers={"X-Dashboard": "1"}).get_json()["key"]
    for headers, base in (({}, "http://localhost"), ({"X-Agents-Key": "wrong"}, "http://localhost"),
                          ({"X-Agents-Key": "ñ"}, "http://localhost"), ({"X-Agents-Key": key}, "http://evil.example")):
        assert client.get("/api/agents", headers=headers, base_url=base).status_code == 403
        assert client.post("/api/agents/s1/send", json={"text": "x"}, headers=headers, base_url=base).status_code == 403
    assert sent == []
    good = {"X-Agents-Key": key}
    assert client.get("/api/agents", headers=good).get_json() == {"sessions": []}
    assert client.post("/api/agents/s1/send", json={"text": "x", "token": "t"}, headers=good).status_code == 200
    assert sent == [("s1", "x", "t")]
    assert client.post("/api/agents/s1/rm", json={}, headers=good).status_code == 404
