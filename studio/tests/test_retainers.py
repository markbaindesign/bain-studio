"""The Time page's figures: every kind of retainer, and one failing without the rest."""
import importlib.util
import json
from datetime import date
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "retainers", Path(__file__).parent.parent / "dashboard" / "retainers.py")
r = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(r)

BANK = {"client_name": "Acme", "harvest_project": 1, "hours_month": 3.0, "cycle_day": 3, "first_cycle": date(2026, 10, 3)}
BLOCK = {"client_name": "Birch", "harvest_project": 2, "kind": "prepaid", "hours": 10.0, "start": date(2026, 4, 2)}
FREE = {"Free Gratis Work"}


def entry(day, hours, task="Development"):
    return {"spent_date": day, "hours": hours, "task": {"name": task}, "notes": "Fixed the header"}


WORK = [entry("2026-10-01", .5), entry("2026-11-02", 1), entry("2026-11-03", 4),
        entry("2026-11-10", .25, "Free Gratis Work"), entry("2026-12-03", .5)]


def test_each_cycle_opens_with_what_the_last_one_left():
    got = r.bank(BANK, WORK, FREE, date(2026, 12, 23))
    assert [(c["start"], c["end"], c["opening"], c["used"], c["closing"]) for c in got["cycles"]] == [
        ("2026-10-03", "2026-11-02", 0, 1, 2), ("2026-11-03", "2026-12-02", 2, 4, 1), ("2026-12-03", "2027-01-02", 1, .5, 3.5)]
    assert (got["left"], got["next_topup"], got["free"], got["before"]) == (3.5, "2027-01-03", .25, .5)


def test_the_balance_is_the_one_on_the_clients_report(monkeypatch):
    monkeypatch.setattr(r.report, "fetch_entries", lambda h, p, frm, to: [e for e in WORK if e["spent_date"] <= to.isoformat()])
    sent = r.report.build({**BANK, "_prefix": "ACME"}, FREE, {}, "2026-11-03", date(2026, 12, 23))
    here = r.bank(BANK, WORK, FREE, date(2026, 12, 23))["cycles"][1]
    # The report's opening balance already has the new hours in it.
    assert (sent["opening"], sent["used"], sent["closing"]) == (here["opening"] + here["added"], here["used"], here["closing"])


def test_the_top_up_lands_on_its_own_day():
    assert len(r.bank(BANK, [], FREE, date(2026, 11, 2))["cycles"]) == 1
    assert len(r.bank(BANK, [], FREE, date(2026, 11, 3))["cycles"]) == 2
    before = r.bank(BANK, [], FREE, date(2026, 10, 2))
    assert (before["cycles"], before["left"], before["next_topup"]) == ([], 0, "2026-10-03")


def test_a_month_end_cycle_goes_back_to_the_31st():
    got = r.bank({**BANK, "first_cycle": date(2026, 1, 31)}, [entry("2026-03-30", 1)], FREE, date(2026, 4, 1))
    assert [c["start"] for c in got["cycles"]] == ["2026-01-31", "2026-02-28", "2026-03-31"]
    assert [c["used"] for c in got["cycles"]] == [0, 1, 0]


def test_a_prepaid_block_is_drawn_down():
    got = r.prepaid(BLOCK, [entry("2026-04-01", 9), entry("2026-04-05", 4), entry("2026-06-01", 7)], FREE, date(2026, 12, 1))
    assert got["months"] == [{"month": "2026-04", "used": 4, "left": 6}, {"month": "2026-06", "used": 7, "left": -1}]
    assert (got["used"], got["left"], got["before"]) == (11, -1, 9)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    snap, conf = tmp_path / "snap.json", tmp_path / "clients.yaml"
    snap.write_text(json.dumps({"project": "Yearly Client", "generated_at": "2026-12-23T07:15:00+00:00"}))
    conf.write_text(r.yaml.safe_dump({"ACME": BANK, "BIRCH": BLOCK, "excluded_tasks": sorted(FREE)}))
    monkeypatch.setattr(r.report, "CONFIG_CANDIDATES", [None, conf])
    monkeypatch.setenv("HARVEST_TOKEN", "t")
    monkeypatch.setenv("HARVEST_ACCOUNT_ID", "1")
    r._cache.clear()
    calls = []

    def fetch(headers, project, frm, to):
        calls.append(project)
        if project == 2:
            raise RuntimeError("Harvest is down")
        return WORK
    monkeypatch.setattr(r.report, "fetch_entries", fetch)
    return snap, conf, calls


def test_one_client_failing_leaves_the_others(setup):
    snap, _, calls = setup
    got = r.collect(snap, date(2026, 12, 23))
    assert [(x["id"], x["kind"]) for x in got["retainers"]] == [("KF", "annual"), ("ACME", "bank")]
    assert got["errors"] == [{"source": "BIRCH", "message": "Harvest is down"}]
    got = r.collect(snap.parent / "none.json", date(2026, 12, 23))
    assert [x["id"] for x in got["retainers"]] == ["ACME"] and got["errors"][0]["source"] == "KF"
    assert calls.count(1) == 1 and calls.count(2) == 2   # kept when it worked, asked again when it did not


def test_new_terms_or_a_new_day_are_not_answered_from_the_cache(setup):
    snap, conf, calls = setup
    r.collect(snap, date(2026, 12, 23))
    r.collect(snap, date(2027, 1, 3))
    conf.write_text(r.yaml.safe_dump({"ACME": {**BANK, "hours_month": 5.0}}))
    got = r.collect(snap, date(2027, 1, 3))
    assert calls.count(1) == 3 and got["retainers"][1]["hours_month"] == 5


def test_no_config_or_a_missing_term_is_named(setup, monkeypatch):
    snap, conf, _ = setup
    conf.write_text(r.yaml.safe_dump({"ACME": {k: v for k, v in BANK.items() if k != "hours_month"}}))
    assert r.collect(snap)["errors"] == [{"source": "ACME", "message": "The retainer config has no hours_month"}]
    monkeypatch.setattr(r.report, "CONFIG_CANDIDATES", [None])
    got = r.collect(snap)
    assert [x["id"] for x in got["retainers"]] == ["KF"] and "No retainer client config" in got["errors"][0]["message"]


def test_the_monthly_report_refuses_a_prepaid_client(setup, monkeypatch):
    monkeypatch.setattr("sys.argv", ["retainer_report.py", "BIRCH"])
    with pytest.raises(SystemExit, match="no monthly"):
        r.report.main()
