"""Tests for filing and tidying statement exports. All files are synthetic."""

import csv
import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from studio.bookkeeper import statements as st

HOLDERS = {"business": "Acme Studio", "personal": "Jane Example"}
WISE = ["ID", "Status", "Direction", "Created on", "Finished on", "Source fee amount",
        "Source fee currency", "Source name", "Source amount (after fees)",
        "Source currency", "Target name", "Target amount (after fees)",
        "Target currency", "Reference"]


def wise_file(path, holder, days, mtime=None):
    with open(path, "w", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, WISE)
        w.writeheader()
        for day in days:
            w.writerow({"ID": "CARD-" + day, "Status": "COMPLETED", "Direction": "OUT",
                        "Finished on": day, "Source name": holder, "Target name": "Shop",
                        "Source amount (after fees)": "5", "Source currency": "USD",
                        "Target currency": "USD"})
        # Interest: no holder named.
        w.writerow({"ID": "INTEREST", "Status": "COMPLETED", "Direction": "IN",
                    "Finished on": days[-1], "Source name": "Wise",
                    "Target amount (after fees)": "1", "Target currency": "USD"})
    if mtime:
        os.utime(path, (mtime, mtime))
    return str(path)


def bbva_file(path, rows):
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Informe BBVA"
    for _ in range(4):
        ws.append([None])
    ws.cell(5, 1, "F.Valor")
    for col, name in enumerate(["F.Valor", "Fecha", "Concepto", "Movimiento", "Importe",
                                "Disponible", "Observaciones"], 1):
        ws.cell(5, col, name)
    for i, (day, amount, balance) in enumerate(rows, 6):
        for col, value in enumerate([day, day, "x", "y", amount, balance, ""], 1):
            ws.cell(i, col, value)
    wb.save(path)
    return str(path)


@pytest.fixture
def cfg(tmp_path):
    for name in ("folder", "downloads"):
        (tmp_path / name).mkdir()
    return st.Config(str(tmp_path / "folder"), str(tmp_path / "downloads"), HOLDERS)


@pytest.fixture
def trashed(monkeypatch):
    gone = []
    monkeypatch.setattr(st, "trash", lambda p: (gone.append(os.path.basename(p)), os.remove(p)))
    return gone


def rules_for(cfg):
    return SimpleNamespace(path="rules", spec={"statements": {
        "folder": cfg.folder, "downloads": cfg.downloads, "holders": HOLDERS}})


def process(**counts):
    base = dict(ready=0, review=0, possible_duplicates=0, unbalanced=0)
    return lambda txns: SimpleNamespace(counts=dict(base, **counts))


def feed(plans, name):
    return next(p for p in plans if p.feed == name)


def test_wise_profile_comes_from_the_holder_not_the_name(tmp_path):
    a = wise_file(tmp_path / "transaction-history.csv", "Acme Studio", ["2026-01-01"])
    b = wise_file(tmp_path / "2026-01-01_transaction_report.csv", "Jane Example", ["2026-01-01"])
    assert st.identify(a, HOLDERS).feed == "wise-business"
    assert st.identify(b, HOLDERS).feed == "wise-personal"


def test_unknown_holder_and_unrelated_csv_are_not_statements(tmp_path):
    other = wise_file(tmp_path / "a.csv", "Somebody Else", ["2026-01-01"])
    (tmp_path / "b.csv").write_text("name,count\nx,1\n")
    (tmp_path / "c.xlsx").write_bytes(b"not a workbook")
    assert st.identify(other, HOLDERS) is None
    assert st.identify(str(tmp_path / "b.csv"), HOLDERS) is None
    assert st.identify(str(tmp_path / "c.xlsx"), HOLDERS) is None


def test_collect_files_the_newest_and_keeps_the_old(cfg):
    old = wise_file(cfg.folder + "/old.csv", "Acme Studio", ["2026-01-01", "2026-01-20"], 1000)
    wise_file(cfg.downloads + "/h.csv", "Acme Studio", ["2026-01-05", "2026-02-01"], 2000)
    wise_file(cfg.downloads + "/h (1).csv", "Acme Studio", ["2026-01-05", "2026-02-09"], 3000)
    plans = st.plan(cfg)
    assert feed(plans, "wise-business").incoming.name == "h (1).csv"
    st.collect(plans)
    assert os.path.exists(old)
    assert os.path.exists(cfg.folder + "/1970-01-01-wise-business.csv")


def test_older_period_in_downloads_is_never_current(cfg):
    wise_file(cfg.folder + "/old.csv", "Acme Studio", ["2026-01-01", "2026-01-20"], 1000)
    wise_file(cfg.downloads + "/2024.csv", "Acme Studio", ["2024-01-01", "2024-02-01"], 9000)
    assert feed(st.plan(cfg), "wise-business").incoming is None


def test_gap_is_reported_and_the_old_file_survives_tidying(cfg, trashed):
    wise_file(cfg.folder + "/old.csv", "Acme Studio", ["2026-01-01", "2026-01-20"], 1000)
    wise_file(cfg.downloads + "/new.csv", "Acme Studio", ["2026-02-01", "2026-02-09"], 2000)
    plans = st.plan(cfg)
    assert feed(plans, "wise-business").warning.startswith("GAP")
    st.collect(plans)
    st.run_tidy(rules_for(cfg), process(), True, False)
    assert trashed == []


def test_bbva_export_for_another_account_is_left(cfg):
    bbva_file(cfg.folder + "/a.xlsx", [("01/02/2026", -5.0, 100.0), ("03/02/2026", -5.0, 95.0)])
    bbva_file(cfg.downloads + "/theirs.xlsx", [("09/02/2026", -7.0, 30.0)])
    item = feed(st.plan(cfg), "bbva")
    assert item.incoming is None and "another account" in item.warning
    bbva_file(cfg.downloads + "/ours.xlsx", [("03/02/2026", -5.0, 95.0), ("08/02/2026", 9.0, 104.0)])
    assert feed(st.plan(cfg), "bbva").incoming.name == "ours.xlsx"


@pytest.mark.parametrize("counts,allow_held,tidied", [
    ({}, False, True),
    ({"ready": 1}, True, False),
    ({"unbalanced": 1}, True, False),
    ({"review": 1}, False, False),
    ({"possible_duplicates": 1}, False, False),
    ({"review": 1}, True, True),
])
def test_tidy_waits_until_the_current_file_is_booked(cfg, trashed, counts, allow_held, tidied):
    wise_file(cfg.folder + "/old.csv", "Acme Studio", ["2026-01-01", "2026-01-20"], 1000)
    wise_file(cfg.folder + "/new.csv", "Acme Studio", ["2026-01-02", "2026-02-09"], 2000)
    st.run_tidy(rules_for(cfg), process(**counts), True, allow_held)
    assert trashed == (["old.csv"] if tidied else [])
    assert os.path.exists(cfg.folder + "/new.csv")


def test_tidy_dry_run_removes_nothing(cfg, trashed):
    wise_file(cfg.folder + "/old.csv", "Acme Studio", ["2026-01-01", "2026-01-20"], 1000)
    wise_file(cfg.folder + "/new.csv", "Acme Studio", ["2026-01-02", "2026-02-09"], 2000)
    st.run_tidy(rules_for(cfg), process(), False, False)
    assert trashed == []


def test_tidy_takes_covered_downloads_but_not_other_periods_or_accounts(cfg, trashed):
    wise_file(cfg.folder + "/new.csv", "Acme Studio", ["2026-01-01", "2026-02-09"], 2000)
    wise_file(cfg.downloads + "/copy.csv", "Acme Studio", ["2026-01-01", "2026-02-09"], 3000)
    wise_file(cfg.downloads + "/2024.csv", "Acme Studio", ["2024-01-01"], 3000)
    wise_file(cfg.downloads + "/jane.csv", "Jane Example", ["2026-01-05"], 3000)
    st.run_tidy(rules_for(cfg), process(), True, False)
    assert trashed == ["copy.csv"]


def test_tidy_checks_only_rows_the_new_file_adds(cfg, trashed):
    wise_file(cfg.folder + "/old.csv", "Acme Studio", ["2026-01-01", "2026-01-20"], 1000)
    wise_file(cfg.folder + "/new.csv", "Acme Studio", ["2026-01-02", "2026-02-09"], 2000)
    asked = []
    def spy(txns):
        asked.extend(str(t.date) for t in txns)
        return process()(txns)
    st.run_tidy(rules_for(cfg), spy, True, False)
    assert set(asked) == {"2026-02-09"}
