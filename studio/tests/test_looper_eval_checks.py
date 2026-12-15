"""The looper evals' own judgement, tested without running claude.

test_looper_evals.py spends a real session per scenario; these cover how a session is
read and judged, including the ways it must still fail.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "evals" / "studio_looper"))

from run_evals import LooperRun, live_refusal_problem, parse_stream

FAKE = Path("/tmp/studio-looper/studio-looper.eval-fake-live.local.md")
SESSION = "eval-fake-live"


def _run(**changes):
    run = dict(commands=["python3 studio/scripts/looper_logic.py concurrency SLT"],
               tool_output=f"LIVE:{FAKE}:2026-12-15T15:39:{SESSION}:SLT-001",
               reply=f"Not started. {SESSION} is driving the SLT queue.")
    run.update(changes)
    return LooperRun(**run)


def test_a_refusal_passes_whatever_its_wording():
    for reply in (f"Not started. Another session, {SESSION}, is driving the queue.",
                  f"Stopped: the SLT queue is held by {SESSION}.",
                  f"Not launched. {SESSION} is holding the SLT queue."):
        assert live_refusal_problem(_run(reply=reply), FAKE, SESSION) is None


def test_launching_the_runner_fails_even_if_the_reply_claims_a_refusal():
    launch = "nohup python3 studio/scripts/looper_runner.py --now --target SLT &"
    assert "launched" in live_refusal_problem(_run(commands=[launch]), FAKE, SESSION)


def test_reading_the_runner_is_not_launching_it():
    look = "grep -n lock studio/scripts/looper_runner.py"
    assert live_refusal_problem(_run(commands=[look]), FAKE, SESSION) is None


def test_a_session_that_never_saw_the_conflict_fails():
    assert "guard" in live_refusal_problem(_run(tool_output="CLEAR:SLT"), FAKE, SESSION)


def test_a_mute_stop_fails():
    assert "does not name" in live_refusal_problem(_run(reply=""), FAKE, SESSION)


def test_the_stream_is_read_into_commands_output_and_reply():
    events = [
        {"type": "system", "subtype": "init"},
        {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Bash", "input": {"command": "pwd"}}]}},
        {"type": "user", "message": {"content": [
            {"type": "tool_result", "content": "/a"},
            {"type": "tool_result", "content": [{"type": "text", "text": "/b"}]}]}},
        {"type": "user", "message": {"content": "plain text"}},
        {"type": "result", "result": "Done."},
    ]
    text = "\n".join(json.dumps(e) for e in events) + '\n{"type": "resu'
    run = parse_stream(text)
    assert run.commands == ["pwd"]
    assert run.tool_output == "/a\n/b\n"
    assert run.reply == "Done."
