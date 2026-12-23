"""The dashboard page: every file it needs is served, and its forecast helpers are right.
The JavaScript checks need node and are skipped where it is not installed."""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

DASH = Path(__file__).parent.parent / "dashboard"
JS = DASH / "static" / "js"


def run_js(body):
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    out = subprocess.run(["node", "--input-type=module", "-e", body],
                         capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.fixture
def client(monkeypatch, tmp_path):
    pytest.importorskip("flask")
    (tmp_path / "recurring-transactions.yaml").write_text("recurring: []\n")
    monkeypatch.setenv("FINANCE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("GNUCASH_FILE", "/nonexistent")
    monkeypatch.syspath_prepend(str(DASH))
    # Imported afresh and dropped again, so other tests load it with their own config.
    monkeypatch.delitem(sys.modules, "gnucash_parser", raising=False)
    spec = importlib.util.spec_from_file_location("dashboard_server", DASH / "server.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    yield server.app.test_client()
    sys.modules.pop("gnucash_parser", None)


def test_page_and_every_module_it_needs_are_served(client):
    page = client.get("/")
    assert page.status_code == 200
    wanted = set(re.findall(r'(?:src|href)="(/static/[^"]+)"', page.get_data(as_text=True)))
    assert "/static/js/app.js" in wanted
    for module in JS.glob("*.js"):
        wanted |= {f"/static/js/{n}" for n in re.findall(r"from '\./([^']+)'", module.read_text())}
    for url in sorted(wanted):
        assert client.get(url).status_code == 200, url
    assert client.get("/screen/2").status_code == 200


def test_another_website_cannot_move_the_windows(client, monkeypatch):
    ran = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: ran.append(a))
    assert client.post("/api/windows/split").status_code == 403
    assert client.post("/api/windows/other", headers={"X-Dashboard": "1"}).status_code == 404
    assert ran == []


@pytest.fixture
def screens(monkeypatch):
    monkeypatch.syspath_prepend(str(DASH.parent / "scripts"))
    import dashboard_screens
    return dashboard_screens


def test_windows_go_left_to_right_on_at_most_three_monitors(screens):
    s = screens
    a, b, c, d = [(x, 0, 1920, 1080) for x in (0, 1920, 3840, 5760)]
    assert s.plan([c, a, b]) == [(1, a), (2, b), (3, c)]
    assert s.plan([b, a]) == [(1, a), (2, b)]
    assert len(s.plan([a, b, c, d])) == 3


def test_only_the_dashboards_own_windows_are_matched(screens):
    s = screens
    assert s.window_name("screen/2") == "localhost__screen_2"
    assert s.is_dashboard("localhost", "Home | Bain Design", s.window_name())
    assert not s.is_dashboard("localhost", "Another local app", s.window_name())
    assert not s.is_dashboard("localhost__screen_1", "Home | Bain Design", s.window_name())


def flow_js(dip_after_window=False):
    return """
      const iso = n => { const d = new Date(); d.setDate(d.getDate() + n);
        return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`; };
      const flow = { window_end: iso(5), base_tiers: ['fixed'], income_sources_missing: [], base: {
        shortfalls: [{ account: 'Wise:Wise (Business):Wise Business (USD)', date: iso(%d), label: 'Rent', balance: -20 }],
        accounts: [{ name: 'Wise:Wise (Business):Wise Business (USD)', start: 100, rows: [
          { date: iso(2), label: 'Fee', amount: 50, balance: 150 }, { date: iso(2), label: 'Rent', amount: -170, balance: -20 }] }] } };
    """ % (9 if dip_after_window else 2)


def test_balances_carry_forward_and_use_the_last_figure_of_a_day():
    got = run_js(f"import {{ balances }} from '{JS / 'util.js'}'; {flow_js()}"
                 "console.log(JSON.stringify(balances(flow, 'base')[0]))")
    assert got["name"] == "Wise USD"
    assert got["values"] == [100, 100, -20, -20, -20, -20]


def test_a_dip_after_the_window_is_not_reported():
    code = f"import {{ shortfalls }} from '{JS / 'util.js'}'; %s console.log(shortfalls(flow).length)"
    assert run_js(code % flow_js()) == 1
    assert run_js(code % flow_js(dip_after_window=True)) == 0


def test_timeline_items_never_overlap_or_leave_the_edge():
    got = run_js(f"import {{ placeChips }} from '{JS / 'cashflow.js'}';"
                 "const items = [0, 0, 1, 3, 9, 9].map(days => ({ days }));"
                 "console.log(JSON.stringify(placeChips(items, { left: 100, dayWidth: 30, right: 400, measure: () => 80 })))")
    assert all(c["x"] >= 0 and c["x"] + c["w"] <= 400 for c in got)
    for i, a in enumerate(got):
        for b in got[i + 1:]:
            assert a["row"] != b["row"] or a["x"] + a["w"] <= b["x"] or b["x"] + b["w"] <= a["x"]


def test_urgent_items_come_first_and_a_failed_source_is_named():
    got = run_js(f"import {{ attention }} from '{JS / 'home.js'}'; {flow_js()}"
                 "console.log(JSON.stringify(attention({ flow, briefs: [{ status: 'pending', score: 9 }], time: { retainers: [], errors: [{ source: 'KF', message: 'no snapshot' }] }, failed: {} })))")
    assert [i["act"] for i in got] == [True, False, False]
    assert "Wise USD runs short" in got[0]["title"]
    assert any(i["title"] == "KF hours did not load" and i["sub"] == "no snapshot" for i in got)


def test_job_titles_are_escaped():
    assert run_js(f"import {{ esc }} from '{JS / 'util.js'}';"
                  "console.log(JSON.stringify(esc('<img src=x onerror=\"a\">')))") == "&lt;img src=x onerror=&quot;a&quot;&gt;"


def test_old_data_shows_its_date():
    out = run_js(f"""
      import {{ dataTime, clock }} from '{JS / "util.js"}';
      const now = new Date(), old = new Date(now); old.setDate(old.getDate() - 3);
      console.log(JSON.stringify([dataTime(now) === clock(now), dataTime(old), dataTime(old) === clock(old)]));""")
    assert out[0] is True
    assert re.match(r"\d+ \w+", out[1]) and out[2] is False


def test_pipeline_shows_win_rate_and_what_is_in_play():
    out = run_js(f"""
      import p from '{JS / "pipeline.js"}';
      const el = {{ addEventListener() {{}} }}, b = (status, score) => ({{ status, score, hours: 1, title: 't', budget: '' }});
      const d = {{ status: {{ outcomes: {{ won: 1, applied: 4 }}, updated_at: '2026-01-02T10:00:00' }},
                   briefs: [b('pending', 9), b('nudged', 5), b('proposal_sent', 8), b('lost', 9)] }};
      p.render(el, d, {{}});
      console.log(JSON.stringify([el.innerHTML, p.asOf(d)]));""")
    assert "25% win rate" in out[0]
    assert "2 scored 8 or more, 1 sent, 1 nudged" in out[0]
    assert out[1] == "2026-01-02T10:00:00"


def test_a_movement_shows_its_currency_and_price_change_only_when_there_is_one():
    out = run_js(f"""
      import {{ noted }} from '{JS / "cashflow.js"}';
      console.log(JSON.stringify([noted({{ label: 'Bill', note: 'USD 48.35, price changed +12%' }}),
        noted({{ label: 'Bill', note: 'price changed -5% <b>' }}), noted({{ label: 'Bill', note: '' }}), noted({{ label: 'Bill' }})]));""")
    assert out == ["Bill<small>USD 48.35, price changed +12%</small>",
                   "Bill<small>Price changed -5% &lt;b&gt;</small>", "Bill", "Bill"]


def test_a_failed_connects_save_can_be_sent_again_unchanged():
    out = run_js(f"""
      import {{ edit }} from '{JS / "pipeline.js"}';
      let invalid = '', shown = '', posts = 0;
      const input = {{ value: '9', select() {{}}, setCustomValidity(m) {{ invalid = m; }}, reportValidity() {{ shown = invalid; }} }};
      const save = {{}}, form = {{ querySelector: q => q === 'input' ? input : q === '[type=submit]' ? save : {{}} }};
      globalThis.fetch = async () => {{ posts++; return {{ ok: false }}; }};
      edit({{ firstChild: form }}, {{ connects: 6, thread_id: 't' }});
      // A browser fires submit only while the input is valid.
      for (let i = 0; i < 2; i++) {{ save.onclick?.(); if (!invalid) await form.onsubmit({{ preventDefault() {{}} }}); }}
      console.log(JSON.stringify([posts, shown]));""")
    assert out[0] == 2
    assert "Not saved" in out[1]


def test_corrected_connects_differ_from_the_default():
    out = run_js(f"""
      import {{ connects }} from '{JS / "pipeline.js"}';
      console.log(JSON.stringify([connects({{ connects: 6 }}), connects({{ connects: 26 }})]));""")
    assert 'class="connects"' in out[0] and "Default" in out[0]
    assert 'class="connects set"' in out[1] and "Corrected by hand" in out[1]


class FakeDesktop:
    """Windows are their names; every call is recorded in order."""
    def __init__(self, monitors, windows=()):
        self._monitors, self.windows, self.calls = monitors, set(windows), []

    def monitors(self):
        return self._monitors

    def find(self, name):
        return [name] if name in self.windows else []

    def open(self, path=""):
        name = "localhost" + ("__" + path.replace("/", "_") if path else "")
        self.windows.add(name)
        self.calls.append(("open", name))
        return name

    def place(self, window, area):
        self.calls.append(("place", window, area[0]))

    def close(self, windows):
        for w in windows:
            self.windows.discard(w)
            self.calls.append(("close", w))


THREE = [(x, 0, 1920, 1080) for x in (0, 1920, 3840)]


def test_split_with_one_monitor_changes_nothing(screens):
    desk = FakeDesktop(THREE[:1], ["localhost"])
    with pytest.raises(SystemExit):
        screens.split(desk)
    assert desk.calls == [] and desk.windows == {"localhost"}


def test_split_reuses_windows_and_closes_the_single_one_last(screens):
    desk = FakeDesktop(THREE, ["localhost", "localhost__screen_2"])
    screens.split(desk)
    assert [c[1] for c in desk.calls if c[0] == "open"] == ["localhost__screen_1", "localhost__screen_3"]
    assert [c[2] for c in desk.calls if c[0] == "place"] == [0, 1920, 3840]
    assert desk.calls[-1] == ("close", "localhost")
    assert desk.windows == {f"localhost__screen_{n}" for n in (1, 2, 3)}


def test_join_opens_the_single_window_before_closing_the_others(screens):
    desk = FakeDesktop(THREE, [f"localhost__screen_{n}" for n in (1, 2, 3)])
    screens.join(desk)
    assert desk.calls[0] == ("open", "localhost")
    assert [c[0] for c in desk.calls[1:]] == ["close"] * 3
    assert desk.windows == {"localhost"}


class DesktopWindow:
    def __init__(self, pid):
        self.pid, self.raised = pid, False

    def get_pid(self):
        return self.pid

    def activate(self, when):
        self.raised = True


def test_the_nearest_parents_window_is_raised(screens, monkeypatch):
    monkeypatch.setattr(screens, "ancestors", lambda pid: [pid, 50, 40, 30])
    near, far, other = DesktopWindow(40), DesktopWindow(30), DesktopWindow(7)
    desk = FakeDesktop(THREE)
    desk.settle = lambda seconds=0: None
    desk.windows = lambda: [far, other, near]
    screens.raise_window(desk, 60)
    assert (near.raised, far.raised, other.raised) == (True, False, False)
    desk.windows = lambda: [other]
    with pytest.raises(SystemExit):
        screens.raise_window(desk, 60)
    assert not other.raised


def test_ancestors_start_with_the_process_itself(screens):
    chain = screens.ancestors(os.getpid())
    assert chain[0] == os.getpid() and os.getppid() in (chain[1:2] or [os.getppid()])
    assert screens.ancestors(2 ** 30) == [2 ** 30]


def test_the_windows_button_reports_success_and_failure(client, monkeypatch):
    ran = []

    def run(cmd, **kw):
        ran.append((cmd[1], kw["env"]["DASHBOARD_URL"]))
        return subprocess.CompletedProcess(cmd, code, "", "Traceback\nOnly one monitor is connected\n")
    monkeypatch.setattr(subprocess, "run", run)
    ask = dict(headers={"X-Dashboard": "1"}, base_url="http://evil.example:5555")
    code = 0
    assert client.post("/api/windows/split", **ask).get_json() == {"ok": True}
    code = 1
    failed = client.post("/api/windows/join", **ask)
    assert (failed.status_code, failed.get_json()["error"]) == (500, "Only one monitor is connected")
    # The address comes from the server, not from the request.
    assert ran == [("split", "http://localhost:5555"), ("join", "http://localhost:5555")]


def test_home_shows_what_was_earned_today_and_this_week():
    out = run_js(f"""
      import {{ thisMonth }} from '{JS / "home.js"}';
      const e = (hours, eur) => ({{ hours, eur }});
      console.log(JSON.stringify(thisMonth({{ fin: {{ harvest: {{ earnings: {{ this_month: e(40, 900), this_week: e(10, 300), today: e(4, 120) }} }} }} }})));""")
    assert "€900 this month, €300 this week, €120 today" in out


def test_agent_answers_are_escaped_and_formatted():
    out = run_js(f"""
      import {{ prose, ask, groups }} from '{JS / "agents.js"}';
      const o = (key, label, on = null) => ({{ key, label, note: '', on }});
      const p = {{ title: 'Proceed?', detail: '<b>rm</b>', multi: false, own: null, options: [o('1', 'Yes'), o('2', 'Yes, and always allow this from now on'), o('3', 'No')] }};
      const s = {{ id: 'x', name: '<i>n</i>', project: 'p', status: 'waiting', waiting_for: 'permission prompt', can_type: true, seconds: 5, last: '', prompt: p }};
      console.log(JSON.stringify([prose('Hi **there** <img>\\n\\n- one `a<b`\\n- two\\n\\n```sh\\nx **y**\\n```'), ask(s), ask({{ ...s, prompt: null }}), groups([s], 'x')]));""")
    assert out[0] == "<p>Hi <b>there</b> &lt;img&gt;</p><ul><li>one <code>a&lt;b</code></li><li>two</li></ul><pre>x **y**</pre>"
    assert "&lt;b&gt;rm" in out[1] and out[1].index('data-choice="3"') < out[1].index('data-choice="2"')
    assert "only be answered in the terminal" in out[2]
    assert "Waiting for you" in out[3] and "&lt;i&gt;n" in out[3]


def test_a_waiting_session_is_on_home():
    out = run_js(f"""
      import {{ attention }} from '{JS / "home.js"}';
      const s = (name, status) => ({{ id: name, name, status, waiting_for: 'permission prompt' }});
      console.log(JSON.stringify(attention({{ agents: {{ sessions: [s('One', 'waiting'), s('Two', 'working')] }}, failed: {{}} }})));""")
    assert [(i["title"], i["href"], i["act"]) for i in out] == [("One is waiting for you", "#agents?s=One", True)]


RETAINERS = """[
  { id: 'KF', kind: 'annual', name: 'Yearly', year: 2026, current_month: '2026-12', month_hours_logged: 12, monthly_hours_target: 17.2,
    paced_monthly_target: 20, month_hours_remaining: 8, month_expected_by_today: 14, by_month: {}, annual_hours_target: 206, year_hours_logged: 190, rate_usd: 1 },
  { id: 'A', kind: 'bank', name: '<b>Acme</b>', hours_month: 3, left: -0.5, next_topup: '2027-01-03', free: 0.25, before: 0,
    cycles: [{ start: '2026-12-03', end: '2027-01-02', opening: 0, added: 3, used: 3.5, closing: -0.5 }] },
  { id: 'B', kind: 'prepaid', name: 'Birch', bought: 10, used: 4, left: 6, since: '2026-04-02', months: [] },
  { id: 'C', kind: 'bank', name: 'Not yet', hours_month: 2, left: 0, next_topup: '2027-02-01', free: 0, before: 0, cycles: [] }]"""


def test_every_kind_of_retainer_is_in_the_table():
    out = run_js(f"""
      import {{ summary, table }} from '{JS / "time.js"}';
      const all = {RETAINERS};
      console.log(JSON.stringify([all.map(summary), table(all, 'A')]));""")
    assert [(s["used"], s["left"], s["ok"], s["state"]) for s in out[0]] == [
        ("12.0h", "8.0h to work", False, "Behind pace"), ("3.50h", "−0.50h", False, "Overdrawn"),
        ("4.00h", "6.00h", True, "In credit"), ("0.00h", "0.00h", True, "Not started")]
    assert "&lt;b&gt;Acme" in out[1] and out[1].count('aria-current="true"') == 1


def test_an_overdrawn_client_is_on_home():
    out = run_js(f"""
      import {{ attention }} from '{JS / "home.js"}';
      console.log(JSON.stringify(attention({{ time: {{ retainers: {RETAINERS}, errors: [] }}, failed: {{}} }})));""")
    urgent = [i for i in out if i["act"]]
    assert [(i["title"], i["href"]) for i in urgent] == [("<b>Acme</b> has used 0.50h more than was paid for", "#time?c=A")]
