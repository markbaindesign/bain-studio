import importlib.machinery
import importlib.util
import json
import re
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "scripts" / "session-status"
_loader = importlib.machinery.SourceFileLoader("session_status", str(SCRIPT))
_spec = importlib.util.spec_from_loader("session_status", _loader)
s = importlib.util.module_from_spec(_spec)
_loader.exec_module(s)

NOW = time.time()


@pytest.fixture(autouse=True)
def _clock_stands_still(monkeypatch):
    """The code reads the clock itself. Left running, a reset 60 seconds after NOW
    had passed by the time a slow full run got here, and the suite failed."""
    monkeypatch.setattr(time, "time", lambda: NOW)


def assistant(stop_reason, tool_use=False, usage=None):
    content = [{"type": "text", "text": "hi"}]
    if tool_use:
        content.append({"type": "tool_use", "name": "Bash", "input": {}})
    message = {"role": "assistant", "content": content, "stop_reason": stop_reason}
    if usage:
        message["usage"] = usage
    return json.dumps({"type": "assistant", "message": message})


def user(text="go"):
    return json.dumps({"type": "user", "message": {"role": "user", "content": text}})


# --- has the turn finished? ------------------------------------------------

def test_assistant_end_turn_is_finished():
    assert s.scan([user(), assistant("end_turn")])["finished"]


def test_outstanding_tool_use_is_not_finished():
    assert not s.scan([user(), assistant("tool_use", tool_use=True)])["finished"]


def test_prompt_after_a_finished_turn_is_not_finished():
    """The bug this guards: a new prompt arrives and the model is thinking, so
    the newest assistant entry is still the *previous* turn's end_turn. Reading
    stop_reason alone called that finished - 13 of 145 turn-starts on one real
    transcript."""
    assert not s.scan([user(), assistant("end_turn"), user()])["finished"]


def test_tool_result_mid_turn_is_not_finished():
    # A tool result is a user entry too, and arrives while the turn is live.
    lines = [user(), assistant("tool_use", tool_use=True), user("<tool_result>")]
    assert not s.scan(lines)["finished"]


def test_finished_again_after_the_next_turn_ends():
    lines = [user(), assistant("end_turn"), user(), assistant("end_turn")]
    assert s.scan(lines)["finished"]


def test_blob_lines_between_entries_are_ignored():
    blob = json.dumps({"type": "api-request-blob", "base": "x" * 50})
    assert s.scan([user(), blob, assistant("end_turn"), blob])["finished"]


def test_no_turn_seen_is_reported():
    assert not s.scan([json.dumps({"type": "api-request-blob"})])["seen_turn"]


# --- context size ----------------------------------------------------------

def test_context_sums_the_four_usage_fields():
    usage = {"input_tokens": 2, "cache_read_input_tokens": 279415,
             "cache_creation_input_tokens": 2142, "output_tokens": 1187}
    # Matches the 283.2k the session's own footer reported.
    assert s.scan([assistant("end_turn", usage=usage)])["ctx"] == 282746


def test_context_is_zero_without_usage():
    assert s.scan([assistant("end_turn")])["ctx"] == 0


def test_tokens_formats_thousands():
    assert s.tokens(282746) == "282k"
    assert s.tokens(0) == "-"
    assert s.tokens(840) == "840"


# --- title -----------------------------------------------------------------

def test_latest_ai_title_wins():
    first = json.dumps({"type": "ai-title", "aiTitle": "Old"})
    second = json.dumps({"type": "ai-title", "aiTitle": "New"})
    assert s.scan([first, second])["title"] == "New"


# --- fitting the row to the pane ------------------------------------------

ROW = {"status": "shell", "account": "bain", "where": "studio:1.0",
       "project": "lanternaschools", "ctx": 282744, "ctx_pct": 63,
       "model": "Opus 5.5", "for": 480, "title": "Invoices bookkeeping"}


def test_row_never_exceeds_the_pane():
    for width in range(30, 200):
        assert len(s.row_text(ROW, width, True)) < width


def test_narrow_row_keeps_status_target_and_time():
    text = s.row_text(ROW, 60, True)
    assert "shell" in text and "studio:1.0" in text and "8m" in text


def test_context_is_dropped_before_the_time_column():
    text = s.row_text(ROW, 46, True)
    assert "282k" not in text
    assert "8m" in text


def test_percentage_and_model_go_before_the_token_count():
    """Order of sacrifice as the pane narrows: percentage, then model, then the
    token count, which is the one that is always there to give."""
    assert "63%" in s.row_text(ROW, 120, True)
    assert "63%" not in s.row_text(ROW, 64, True)
    assert "o5.5" in s.row_text(ROW, 64, True)
    assert "o5.5" not in s.row_text(ROW, 60, True)
    assert "282k" in s.row_text(ROW, 60, True)


def test_a_missing_percentage_does_not_shift_the_columns():
    """Fixed-width columns even when empty: the pane is read as a block, and a
    session that has not reported one must not pull the rest of its row left."""
    blank = dict(ROW, ctx_pct=0, model="")
    assert len(s.row_text(blank, 120, True)) == len(s.row_text(ROW, 120, True))


# --- the model column ------------------------------------------------------

def test_model_is_shortened_to_initial_and_version():
    assert s.short_model("Opus 5.5") == "o5.5"
    assert s.short_model("Sonnet 5") == "s5"
    assert s.short_model("Haiku 5.5") == "h5.5"


def test_an_unversioned_model_keeps_its_initial():
    assert s.short_model("Opus") == "o"
    assert s.short_model("") == ""


# --- the quota line --------------------------------------------------------

def quota(**kwargs):
    base = {"account": "bain", "pct": 40, "reset_ts": NOW + 3600,
            "weekly_pct": 64, "weekly_reset_ts": NOW + 3 * 86400}
    base.update(kwargs)
    return base


def test_quota_line_shows_both_windows():
    text, _ = s.quota_line(quota(), NOW, bars=False)
    assert "bain" in text and "5h  40%" in text and "wk  64%" in text


def test_each_account_gets_its_own_line():
    """A gauge is only readable at a glance if it starts in the same column
    every time, which one joined line cannot promise."""
    lines = s.quota_lines([quota(), quota(account="kf", pct=4, weekly_pct=11)],
                          now=NOW)
    assert len(lines) == 2
    assert lines[0][0].startswith("bain ") and lines[1][0].startswith("kf   ")
    # Same column for the five-hour window on both lines.
    assert lines[0][0].index("5h") == lines[1][0].index("5h")


def test_a_rolled_over_window_is_not_quoted():
    """The snapshot is only written when a status line renders. Once its reset
    time has passed the percentage belongs to a window that is gone, and 99%
    from an hour ago would read as 99% now."""
    text, worst = s.quota_line(quota(pct=99, reset_ts=NOW - 60, weekly_pct=10),
                               NOW)
    assert "99%" not in text and "5h reset" in text
    assert worst == 10


def test_a_rolled_over_window_has_no_bar_either():
    # A bar for a dead figure would say it at a glance, which is worse.
    text, _ = s.quota_line(quota(pct=99, reset_ts=NOW - 60), NOW)
    assert s.FULL not in text.split("wk")[0]


def test_a_rolled_over_week_is_not_quoted_either():
    """The likelier of the two: an account left unused past its weekly reset
    keeps last week's figure, and a high one would colour the whole line."""
    text, worst = s.quota_line(
        quota(pct=20, weekly_pct=96, weekly_reset_ts=NOW - 3600), NOW)
    assert "96%" not in text and "wk reset" in text
    assert worst == 20


def test_a_weekly_reset_within_the_day_gets_a_clock_time():
    # "->Fri" on a Friday reads as next Friday.
    soon, _ = s.quota_line(quota(weekly_reset_ts=NOW + 3600), NOW)
    later, _ = s.quota_line(quota(weekly_reset_ts=NOW + 3 * 86400), NOW)
    assert ":" in soon.split("wk")[1]
    assert ":" not in later.split("wk")[1]


def test_a_missing_reset_time_is_left_out_rather_than_formatted():
    # An unset timestamp would format as the epoch and read as a clock time.
    text, _ = s.quota_line(quota(reset_ts=0, weekly_reset_ts=0), NOW, bars=False)
    assert "5h  40%" in text and "\u2192" not in text


def test_quota_severity_is_the_worst_window_on_the_line():
    """Either window can be the one that stops work, so the line is coloured by
    whichever is worst - and the figure is returned rather than a colour,
    because curses will not hand out a pair without a screen."""
    _, weekly = s.quota_line(quota(pct=10, weekly_pct=82), NOW)
    _, five = s.quota_line(quota(pct=95, weekly_pct=10), NOW)
    assert weekly == 82 and five == 95


def test_each_account_is_coloured_by_its_own_worst_window():
    # An account at 91% is what stops work, whatever the other one is doing.
    lines = s.quota_lines([quota(pct=10, weekly_pct=10),
                           quota(account="kf", pct=91, weekly_pct=3)], now=NOW)
    assert [worst for _, worst in lines] == [10, 91]


# --- the quota gauge -------------------------------------------------------

def test_the_bar_fills_a_cell_per_ten_per_cent():
    assert s.bar(0) == s.EMPTY * 10
    assert s.bar(100) == s.FULL * 10
    assert s.bar(40).startswith(s.FULL * 4)
    assert s.bar(40).count(s.FULL) == 4


def test_a_part_filled_cell_is_shaded_by_how_full_it_is():
    assert s.bar(78)[7] == s.FULL_7
    assert s.bar(74)[7] == s.FULL_3


def test_a_sliver_reads_as_empty_rather_than_a_block():
    # 2% drawn as a filled cell would overstate a figure that is nearly nothing.
    assert s.bar(2) == s.EMPTY * 10


def test_the_bar_never_overruns_its_cells():
    for pct in list(range(0, 101)) + [None, -5, 180]:
        assert len(s.bar(pct)) == s.QUOTA_BAR_CELLS


def test_a_line_that_does_not_fit_drops_its_bars_rather_than_clipping():
    """The percentage is the fact; the bar is only the glance."""
    wide = s.quota_lines([quota()], 120, NOW)[0][0]
    narrow = s.quota_lines([quota()], 40, NOW)[0][0]
    assert s.FULL in wide and s.EMPTY in wide
    assert s.FULL not in narrow and s.EMPTY not in narrow
    assert "40%" in narrow and len(narrow) <= 39


def test_the_bars_are_kept_wherever_they_fit():
    assert s.FULL in s.quota_lines([quota()], 200, NOW)[0][0]


# --- the per-session snapshot ----------------------------------------------

def test_snapshot_reads_the_model_and_context_percentage(tmp_path, monkeypatch):
    monkeypatch.setattr(s, "SNAPSHOTS", tmp_path)
    (tmp_path / "abc.json").write_text(json.dumps(
        {"model": "Opus 5.5", "last_context_pct": 63, "cost_usd": 1.2}))
    assert s.snapshot("abc") == {"model": "Opus 5.5", "ctx_pct": 63}


def test_a_session_with_no_snapshot_yet_is_empty_not_an_error(tmp_path, monkeypatch):
    monkeypatch.setattr(s, "SNAPSHOTS", tmp_path)
    assert s.snapshot("nothing-here") == {}


def test_title_only_appears_when_there_is_room():
    assert "Invoices bookkeeping" not in s.row_text(ROW, 76, True)
    assert "Invoices bookkeeping" in s.row_text(ROW, 120, True)


def test_sort_is_blocked_then_done_then_parked_then_working():
    order = ["waiting", "done", "shell", "idle", "working"]
    assert [s.STATUS_ORDER[name] for name in order] == [0, 1, 2, 3, 4]


def test_working_sorts_last():
    # A session mid-turn is asking for nothing; an idle one may want picking up.
    assert s.STATUS_ORDER["working"] > s.STATUS_ORDER["idle"]


# --- the pulse -------------------------------------------------------------

def test_waiting_pulses_every_tick():
    assert s.glyph_for("waiting", 0) == s.GLYPH["waiting"]
    assert s.glyph_for("waiting", 1) == s.PULSE_OFF
    assert s.glyph_for("waiting", 2) == s.GLYPH["waiting"]


def test_shell_pulses_more_slowly_than_waiting():
    # Holds for three ticks either side, so it reads as a slower breath.
    assert [s.glyph_for("shell", f) for f in range(3)] == [s.GLYPH["shell"]] * 3
    assert [s.glyph_for("shell", f) for f in range(3, 6)] == [s.PULSE_OFF] * 3


def test_working_spins_clockwise_through_four_quadrants():
    assert [s.glyph_for("working", f) for f in range(5)] == list("◴◷◶◵◴")


def test_a_spinning_working_never_wears_another_status_glyph():
    # ◐ is working at rest, ◑ is shell, ◦ is a pulse's off-frame: none may show
    # up mid-rotation, or a glance would read the wrong status.
    spun = {s.glyph_for("working", f) for f in range(8)}
    assert not spun & {s.GLYPH["shell"], s.GLYPH["waiting"], s.GLYPH["done"],
                       s.GLYPH["idle"], s.PULSE_OFF}


def test_the_pulse_rates_rank_how_much_a_human_is_wanted():
    assert s.PULSE["waiting"] < s.PULSE["done"] < s.PULSE["shell"]


def test_done_and_idle_are_told_apart_at_a_glance():
    # Only one of the two moves, and they do not share a glyph either, for a
    # screenshot or a terminal that drops the pulse.
    assert s.GLYPH["done"] != s.GLYPH["idle"]
    assert "done" in s.ANIMATED and "idle" not in s.ANIMATED


def test_idle_never_moves():
    for frame in range(12):
        assert s.glyph_for("idle", frame) == s.GLYPH["idle"]


def test_working_counts_as_animating_so_the_screen_ticks_for_it():
    assert "working" in s.ANIMATED and "idle" not in s.ANIMATED


def test_pulse_reaches_the_rendered_row():
    waiting = dict(ROW, status="waiting")
    assert s.row_text(waiting, 120, True, 0).startswith(s.GLYPH["waiting"])
    assert s.row_text(waiting, 120, True, 1).startswith(s.PULSE_OFF)


# --- the column legend -----------------------------------------------------

def test_header_breaks_at_the_same_columns_as_a_row():
    """The legend is only worth having if it sits over the right columns, at
    every width where a column is dropped."""
    for width in (50, 80, 140):
        header = s.header_text(width, True)
        row = s.row_text(ROW, width, True)
        assert header.index("where") == row.index("studio:1.0")
        # Prefix, not the whole name: a narrow pane clips the project column.
        assert header.index("project") == row.index("lanterna")
        if "282k" in row:
            # Numbers and their labels are both right-aligned, so it is the
            # right-hand edges that have to meet.
            assert header.index("ctx") + 3 == row.index("282k") + 4
            assert header.index("last") + 4 == row.index("8m") + 2


def test_header_never_exceeds_the_pane():
    for width in range(30, 200):
        assert len(s.header_text(width, True)) < width


def test_header_names_only_the_columns_that_fit():
    assert "ctx%" in s.header_text(140, True)
    assert "ctx%" not in s.header_text(64, True)
    assert "model" not in s.header_text(60, True)
    assert "status" in s.header_text(60, True)


def test_header_drops_the_account_label_with_the_account_column():
    assert "acct" in s.header_text(140, True)
    assert "acct" not in s.header_text(140, False)


# --- what the CLI calls busy ----------------------------------------------

def _one_session(monkeypatch, finished, status="busy", marked=()):
    """collect() over a single live session, with everything it reads stubbed."""
    monkeypatch.setattr(s, "pane_by_pid", lambda: {})
    monkeypatch.setattr(s.claude_unseen, "unseen",
                        lambda: {sid: NOW for sid in marked})
    monkeypatch.setattr(s, "sessions", lambda: [
        {"pid": 1, "sessionId": "abc", "status": status, "cwd": "/tmp/p",
         "kind": "interactive", "_account": "bain", "startedAt": NOW}])
    monkeypatch.setattr(s, "transcript", lambda *a: Path("/nonexistent"))
    monkeypatch.setattr(s, "last_activity", lambda *a: NOW)
    monkeypatch.setattr(s, "transcript_state",
                        lambda *a: {"finished": finished, "ctx": 0, "title": ""})
    monkeypatch.setattr(s, "snapshot", lambda *a: {})
    monkeypatch.setattr(s, "locate", lambda *a: "-")
    monkeypatch.setattr(s.Path, "exists", lambda self: True)
    return s.collect()[0]["status"]


def test_a_cli_busy_session_mid_turn_is_shown_as_working(monkeypatch):
    assert _one_session(monkeypatch, finished=False) == "working"


def test_a_cli_busy_session_whose_turn_is_over_is_still_shell(monkeypatch):
    # A live background shell holding the CLI at busy is the case this exists for.
    assert _one_session(monkeypatch, finished=True) == "shell"


# --- done: a finished turn nobody has answered ------------------------------

def test_a_marked_idle_session_is_done(monkeypatch):
    assert _one_session(monkeypatch, True, status="idle", marked=["abc"]) == "done"


def test_an_unmarked_idle_session_stays_idle(monkeypatch):
    assert _one_session(monkeypatch, True, status="idle") == "idle"


def test_a_marked_shell_session_is_done(monkeypatch):
    # The turn ended; a shell still running behind it does not change whose move it is.
    assert _one_session(monkeypatch, True, marked=["abc"]) == "done"


def test_a_mark_never_overrides_working_or_waiting():
    assert s.relabel("busy", False, True) == "working"
    assert s.relabel("waiting", True, True) == "waiting"


def test_done_has_a_glyph_of_its_own():
    others = {g for name, g in s.GLYPH.items() if name != "done"}
    assert s.GLYPH["done"] not in others | {s.PULSE_OFF}


def test_done_pulses_on_the_panel(monkeypatch):
    written = []
    monkeypatch.setattr(s, "collect", lambda: [_row("done"), _row("idle")])
    monkeypatch.setattr(s, "quotas", lambda: [])
    monkeypatch.setattr(s, "write_card_state",
                        lambda cards, bars=(): written.extend(cards))
    s.emit_conky()
    assert [rect[3] for rect in written] == [1, 0]


def test_the_done_count_is_left_out_when_it_is_zero():
    assert "done" not in _header([_row("idle")])[0][1]
    assert "1 done" in _header([_row("done")])[0][1]


# --- the conky panel mode -------------------------------------------------

def _row(status="idle", **over):
    row = {"status": status, "ctx": 118000, "ctx_pct": 12, "model": "Opus 5.5",
           "title": "Lanterna project setup", "account": "bain",
           "where": "lan:1.1", "project": "lanternaschools", "for": 720}
    row.update(over)
    return row


def _quota(pct=10, weekly=20):
    return {"account": "bain", "pct": pct, "reset_ts": NOW + 3600,
            "weekly_pct": weekly, "weekly_reset_ts": NOW + 200000}


def _header(rows=None, found=None):
    """conky_header returns (lines, pixel height, bar rectangles)."""
    return s.conky_header(rows if rows is not None else [_row()], found or [])


def test_a_card_is_three_lines():
    # The card height is what decides how many sessions the column holds.
    assert len(s.conky_card(_row(), False)) == 3


def test_nothing_in_a_card_blinks():
    # ${blink} was tried on the glyph and shifted the rest of the line
    # sideways in its off phase. The pulse lives on the card's bar instead.
    for status in s.STATUSES:
        assert "${blink" not in "".join(s.conky_card(_row(status), False))


def test_idle_is_not_flagged_to_pulse(monkeypatch):
    written = []
    monkeypatch.setattr(s, "collect",
                        lambda: [_row("waiting"), _row("idle")])
    monkeypatch.setattr(s, "quotas", lambda: [])
    monkeypatch.setattr(s, "write_card_state",
                        lambda cards, bars=(): written.extend(cards))
    s.emit_conky()
    assert [rect[3] for rect in written] == [1, 0]


def test_each_status_keeps_its_own_colour():
    for status, colour in s.CONKY_STATUS_COLOUR.items():
        assert colour in "".join(s.conky_card(_row(status), False))


def test_a_dollar_in_a_title_is_escaped():
    # conky reads $ as its variable sigil, so an unescaped title would swallow
    # the rest of the line.
    out = "".join(s.conky_card(_row(title="fix $HOME in deploy"), False))
    assert "$$HOME" in out
    assert "$HOME" not in out.replace("$$HOME", "")


def test_the_account_label_appears_only_with_two_accounts():
    assert "bain" in "".join(s.conky_card(_row(), True))
    assert "bain" not in "".join(s.conky_card(_row(), False))


def test_the_glyph_is_drawn_in_a_font_that_has_it():
    # Roboto Mono for Powerline has no U+25D0-25D1 and conky's Xft takes no
    # fallback list, so the glyph has to name its own family.
    head = s.conky_card(_row("working"), False)[0]
    assert "${font DejaVu Sans Mono" in head
    assert head.count("${font}") == 1


def test_every_line_of_a_card_starts_on_the_same_column():
    # The body lines are placed with ${goto}, which measures from the window
    # edge, not from the text area - so they have to repeat the inner margin
    # or they slide under the card's status bar.
    assert s.CARD_BODY_X == s.CONKY_TEXT_LEFT
    for line in s.conky_card(_row(), False)[1:]:
        assert line.startswith("${goto %d}" % s.CONKY_TEXT_LEFT)


# --- the card rectangles handed to the Lua hook ---------------------------

def test_card_rectangles_match_the_offsets_the_text_is_given():
    # The invariant the whole split rests on: the gap fed to conky as
    # ${voffset} and the gap used to place the rectangle are the same number,
    # so a card cannot drift away from the text it sits behind.
    first_top, height = s.card_rect(0, 200)
    second_top, _ = s.card_rect(1, 200)
    assert height == s.CONKY_CARD_TEXT_HEIGHT + (2 * s.CONKY_CARD_PAD)
    assert second_top - first_top == height + s.CONKY_CARD_GAP


def test_the_card_height_counts_the_glyph_line_as_taller():
    # conky draws 17px for a plain line and 18px for one with the glyph font
    # in it (measured). Counting all three lines the same moves the text 1px
    # or 2px a card away from its background, which shows by the tenth card.
    card = s.conky_card(_row(), False)
    drawn = sum(18 if "${font " in line else 17 for line in card)
    assert s.CONKY_CARD_TEXT_HEIGHT == drawn


def test_the_column_holds_a_busy_day():
    # 12 sessions have been seen at once; three-line cards were chosen to fit
    # more than that. Measured against a real two-account header.
    _, height, _ = _header(found=[_quota(), dict(_quota(), account="kf")])
    assert s.card_capacity(height) >= 12


def test_the_state_file_is_what_the_lua_hook_parses(tmp_path):
    # studio-claude-bg.lua matches these two shapes and nothing else.
    path = tmp_path / "cards.txt"
    s.write_card_state([(110, 66, "f7768e", 1)],
                       [(78, 20, 440, 6, 220, "9ece6a", 150),
                        (87, 20, 440, 6, 12, "e0af68", -1)], path)
    lines = path.read_text().splitlines()
    assert lines[0] == "card 110 66 f7768e 1"
    assert re.match(r"^card \d+ \d+ [0-9a-f]{6} [01]$", lines[0])
    for line in lines[1:]:
        assert re.match(r"^bar \d+ \d+ \d+ \d+ \d+ [0-9a-f]{6} -?\d+$", line)


def test_an_unwritable_state_file_does_not_stop_the_panel(tmp_path):
    # The panel still reads correctly without its surfaces.
    s.write_card_state([(1, 2, "f7768e", 0)], [], tmp_path / "no" / "such" / "x")


# --- the header -----------------------------------------------------------

def test_the_count_takes_the_colour_of_the_most_demanding_status():
    waiting = _header([_row("waiting"), _row("idle")])[0][0]
    assert s.CONKY_STATUS_COLOUR["waiting"] in waiting
    shell = _header([_row("shell"), _row("idle")])[0][0]
    assert s.CONKY_STATUS_COLOUR["shell"] in shell
    quiet = _header([_row("idle"), _row("working")])[0][0]
    assert s.CONKY_STATUS_COLOUR["waiting"] not in quiet


def test_the_shell_count_is_left_out_when_it_is_zero():
    assert "shell" not in _header([_row("idle")])[0][1]
    assert "1 shell" in _header([_row("shell")])[0][1]


def test_one_quota_line_per_account():
    two = [dict(_quota(), account="bain"), dict(_quota(), account="kf")]
    lines = _header(found=two)[0]
    assert any("bain" in line for line in lines)
    assert any("kf" in line for line in lines)


def test_the_quota_arrow_is_drawn_in_the_glyph_font():
    assert "${font DejaVu Sans Mono" in s.conky_quota_line(_quota())[0]


# --- the usage bars -------------------------------------------------------

def test_two_bars_an_account_one_a_window():
    bars = _header(found=[_quota()])[2]
    assert len(bars) == 2


def test_a_window_that_has_already_reset_gets_no_bar():
    # Its figure belongs to a window that is gone - quota_line says "reset"
    # rather than quoting it, and there is nothing to draw either.
    stale = dict(_quota(), reset_ts=NOW - 60)
    assert len(_header(found=[stale])[2]) == 1


def test_the_fill_is_the_percentage_of_the_track():
    bars = _header(found=[_quota(pct=50)])[2]
    fill = bars[0][4]
    assert fill == s.BAR_WIDTH // 2


def test_the_marker_sits_where_the_budget_says():
    # Half way through the five-hour window, the budget is 50%.
    half = dict(_quota(), reset_ts=NOW + 2.5 * 3600)
    marker = _header(found=[half])[2][0][6]
    assert abs(marker - s.BAR_WIDTH // 2) <= 2


def test_a_bar_takes_the_colour_of_its_pace():
    # Just opened and already 60% spent: far over any budget.
    fresh = dict(_quota(pct=60), reset_ts=NOW + 5 * 3600 - 60)
    assert _header(found=[fresh])[2][0][5] == s.PACE_COLOUR[s.claude_pace.FAST]
    calm = dict(_quota(pct=1), reset_ts=NOW + 5 * 3600 - 60)
    assert _header(found=[calm])[2][0][5] == s.PACE_COLOUR[s.claude_pace.OK]


def test_a_nearly_spent_window_is_red_however_well_paced():
    # The level floor, which the dashboard's own rule does not have.
    spent = dict(_quota(pct=95), reset_ts=NOW + 60)
    assert _header(found=[spent])[2][0][5] == s.PACE_COLOUR[s.claude_pace.FAST]


def test_the_space_voffset_makes_is_the_space_counted():
    # Bars are painted, not written, so their height exists twice: once as a
    # ${voffset} in the text and once in the pixel total the cards are placed
    # from. If those disagree, every card below the header is wrong.
    # 17px and 18px are what conky draws, written out rather than read from the
    # script so that a wrong constant there fails here.
    reset = dict(_quota(), reset_ts=NOW - 60, weekly_reset_ts=NOW - 60)
    for found in ([], [_quota()], [_quota(), dict(_quota(), account="kf")],
                  [reset]):
        lines, height, _ = _header(found=found)
        drawn = s.CONKY_TEXT_TOP
        for line in lines:
            drawn += 18 if "${font " in line else 17
            shift = re.search(r"\$\{voffset (-?\d+)\}", line)
            drawn += int(shift.group(1)) if shift else 0
        assert drawn == height


def test_the_first_card_starts_where_the_header_ends():
    _, height, _ = _header(found=[_quota()])
    assert s.card_rect(0, height)[0] == height


# --- overflow -------------------------------------------------------------

def test_more_sessions_than_fit_are_counted_not_dropped(monkeypatch):
    # A session that is not on screen must still be accounted for: the app
    # exists because a session can otherwise go unnoticed.
    monkeypatch.setattr(s, "collect", lambda: [_row() for _ in range(40)])
    monkeypatch.setattr(s, "quotas", lambda: [])
    monkeypatch.setattr(s, "write_card_state", lambda cards, bars=(): None)
    out = []
    monkeypatch.setattr("builtins.print", lambda text: out.append(text))
    s.emit_conky()
    assert "more" in out[0]


def test_no_sessions_says_so(monkeypatch, capsys):
    monkeypatch.setattr(s, "collect", lambda: [])
    monkeypatch.setattr(s, "quotas", lambda: [])
    monkeypatch.setattr(s, "write_card_state", lambda cards, bars=(): None)
    s.emit_conky()
    assert "no sessions" in capsys.readouterr().out


# --- ending a session -----------------------------------------------------

def killable(pid, **extra):
    row = {"pid": pid, "name": "lantern-b6", "status": "idle", "project": "lantern"}
    row.update(extra)
    return row


def test_a_pid_shared_with_another_row_is_refused():
    """A background agent can report its parent's pid. Whether it has a process
    of its own is not knowable from here, so the parent is not put at risk."""
    rows = [killable(4242), killable(4242, name="lantern-b6 (bg)")]
    assert "shared" in s.kill_blocker(4242, rows, own_pid=1)


def test_a_dead_pid_is_refused_rather_than_signalled():
    assert s.kill_blocker(2 ** 31 - 1, [], own_pid=1) == "already gone"


def test_a_pid_that_is_no_longer_claude_is_refused(monkeypatch):
    """The row is up to a poll old, so the pid can have been recycled."""
    monkeypatch.setattr(s, "read_cmdline", lambda pid: ["/usr/bin/rsync", "-a"])
    assert "no longer a claude session" in s.kill_blocker(4242, [], own_pid=1)


def test_a_claude_hook_holding_a_recycled_pid_is_refused(monkeypatch):
    """The likeliest process to inherit the pid is one of Claude's own hooks,
    whose path holds the word "claude" - so argv[0] is what decides, not the
    line."""
    monkeypatch.setattr(s, "read_cmdline",
                        lambda pid: ["python3", "/home/bain/.claude/hooks/statusline.py"])
    assert "no longer a claude session" in s.kill_blocker(4242, [], own_pid=1)


def test_both_real_forms_of_the_cli_are_accepted(monkeypatch):
    for argv in (["claude"], ["/home/bain/.local/bin/claude", "--chrome-native-host"]):
        monkeypatch.setattr(s, "read_cmdline", lambda pid, a=argv: a)
        assert s.kill_blocker(4242, [], own_pid=1) is None


def test_an_empty_cmdline_is_refused(monkeypatch):
    # A zombie or kernel thread reads back as no argv at all.
    monkeypatch.setattr(s, "read_cmdline", lambda pid: [])
    assert "no longer a claude session" in s.kill_blocker(4242, [], own_pid=1)


def test_the_apps_own_session_is_refused():
    """Run from inside a Claude session, that session is the app's own parent."""
    import os
    assert "own session" in s.kill_blocker(os.getpid(), [], own_pid=os.getpid())


def test_a_session_with_no_pid_is_refused():
    assert s.kill_blocker(0, [], own_pid=1) == "no pid for this session"


def test_ending_a_session_sends_sigterm(monkeypatch):
    import os
    import signal
    sent = []
    monkeypatch.setattr(s, "kill_blocker", lambda *a, **k: None)
    monkeypatch.setattr(os, "kill", lambda pid, sig: sent.append((pid, sig)))
    message = s.end_session(killable(4242), [])
    assert sent == [(4242, signal.SIGTERM)]
    assert "lantern-b6" in message and "SIGTERM" in message


def test_forcing_sends_sigkill(monkeypatch):
    import os
    import signal
    sent = []
    monkeypatch.setattr(s, "kill_blocker", lambda *a, **k: None)
    monkeypatch.setattr(os, "kill", lambda pid, sig: sent.append((pid, sig)))
    assert "SIGKILL" in s.end_session(killable(4242), [], force=True)
    assert sent == [(4242, signal.SIGKILL)]


def test_a_blocked_session_is_never_signalled(monkeypatch):
    import os
    sent = []
    monkeypatch.setattr(s, "kill_blocker", lambda *a, **k: "already gone")
    monkeypatch.setattr(os, "kill", lambda pid, sig: sent.append(pid))
    assert s.end_session(killable(4242), []) == "lantern-b6 not ended: already gone"
    assert sent == []


def test_a_refused_signal_is_reported_not_raised(monkeypatch):
    import os
    monkeypatch.setattr(s, "kill_blocker", lambda *a, **k: None)

    def denied(pid, sig):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(os, "kill", denied)
    assert "not ended" in s.end_session(killable(4242), [])


def test_the_confirm_line_names_the_session_and_what_it_is_doing():
    """Ending a working session throws away the turn in progress, so the status
    belongs in the question."""
    text = s.confirm_text(killable(4242, status="working"))
    assert "lantern-b6" in text and "working" in text and "lantern" in text
    assert "y" in text and "n to cancel" in text


def _cli_prints(monkeypatch, output):
    calls = []
    monkeypatch.setattr(s, "UNREADABLE", set())
    monkeypatch.setattr(s, "account_of", lambda config_dir: "bain")
    monkeypatch.setattr(s, "run",
                        lambda cmd, **kw: calls.append(kw) or output)
    return calls


def test_the_cli_is_run_from_home_not_the_inherited_directory(monkeypatch):
    # A panel started from a worktree outlives it, and the CLI refuses to run
    # in a deleted directory (BSTD-957).
    calls = _cli_prints(monkeypatch, "[]")
    s.sessions_for(Path("/nonexistent"))
    assert calls[0]["cwd"] == str(Path.home())


def test_run_works_from_a_deleted_directory(tmp_path, monkeypatch):
    gone = tmp_path / "gone"
    gone.mkdir()
    monkeypatch.chdir(gone)
    gone.rmdir()
    assert s.run(["pwd"], cwd="/").strip() == "/"


def test_an_account_with_nothing_running_is_not_a_failure(monkeypatch):
    _cli_prints(monkeypatch, "[]\n")
    assert s.sessions_for(Path("/nonexistent")) == []
    assert s.unreadable_text() == ""


def test_a_failed_read_is_named_then_forgotten_once_it_works(monkeypatch):
    _cli_prints(monkeypatch, "")
    assert s.sessions_for(Path("/nonexistent")) == []
    assert s.unreadable_text() == "cannot read sessions: bain"
    monkeypatch.setattr(s, "run", lambda cmd, **kw: "[]")
    s.sessions_for(Path("/nonexistent"))
    assert s.unreadable_text() == ""


def test_the_panel_says_it_cannot_read_rather_than_no_sessions(monkeypatch, capsys):
    monkeypatch.setattr(s, "UNREADABLE", {"bain"})
    monkeypatch.setattr(s, "collect", lambda: [])
    monkeypatch.setattr(s, "quotas", lambda: [])
    monkeypatch.setattr(s, "write_card_state", lambda cards, bars=(): None)
    s.emit_conky()
    out = capsys.readouterr().out
    assert "cannot read sessions: bain" in out
    assert "? sessions" in out
    assert "no sessions" not in out


def test_a_failed_read_does_not_move_the_cards(monkeypatch):
    monkeypatch.setattr(s, "UNREADABLE", set())
    before = s.conky_header([_row()], [])
    monkeypatch.setattr(s, "UNREADABLE", {"kf"})
    after = s.conky_header([_row()], [])
    assert after[1] == before[1] and len(after[0]) == len(before[0])
