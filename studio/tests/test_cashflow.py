import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "dashboard"))

import cashflow

END = dt.date(2026, 10, 31)
USD = "Current Assets:Wise:Wise (Business):Wise Business (USD)"
EUR = "Current Assets:Wise:Wise (Business):Wise Business (EUR)"
BBVA = "Current Assets:BBVA (EUR)"


def data(usd, eur, bbva, *bills):
    return {
        "bank_balances": [{"name": n, "eur": v, "liquid": True}
                          for n, v in ((USD, usd), (EUR, eur), (BBVA, bbva))],
        "upcoming_all": [{"label": lb, "date": d, "amount": a, "type": "fixed", "account": acc}
                         for lb, d, a, acc in bills],
    }


def rows_for(tables, name):
    return next(rows for short, _, rows in tables if short.endswith(name))


def test_wise_eur_charge_is_covered_by_usd():
    short, tables, _ = cashflow.build_forecast(
        data(1000, 10, 500, ("App", "2026-10-10", 90, "Wise Business (EUR)")), END)
    assert short == []
    assert [(r[1], r[3], r[4]) for r in rows_for(tables, "Business (EUR)")] == [
        ("Auto-conversion from Wise USD", 80, 90), ("App", -90, 0)]
    assert rows_for(tables, "Business (USD)")[0][3:5] == (-80, 920)


def test_bill_larger_than_eur_and_usd_together_is_short_on_usd():
    short, _, _ = cashflow.build_forecast(
        data(50, 10, 500, ("App", "2026-10-10", 90, "Wise Business (EUR)")), END)
    [(name, date, _label, balance)] = short
    assert name.endswith("Wise Business (USD)")
    assert (date, balance) == ("2026-10-10", -30)


def test_bbva_top_up_still_predicted():
    short, tables, _ = cashflow.build_forecast(
        data(1000, 10, 100, ("Tax", "2026-10-20", 300, "BBVA EUR")), END)
    assert short == []
    assert rows_for(tables, "BBVA (EUR)")[0][1] == "Predicted transfer from Wise"


def test_account_missing_from_the_snapshot_is_at_zero_not_unassigned():
    d = data(1000, 0, 500, ("App", "2026-10-10", 90, "Wise Business (EUR)"))
    d["bank_balances"] = [b for b in d["bank_balances"] if b["eur"]]
    short, tables, unassigned = cashflow.build_forecast(d, END)
    assert (short, unassigned) == ([], [])
    assert rows_for(tables, "Business (EUR)")[-1][3:5] == (-90, 0)


def test_a_bill_carries_its_own_currency_and_price_change():
    d = data(1000, 10, 500, ("App", "2026-10-10", 41.10, "Wise Business (USD)"),
             ("Rent", "2026-10-11", 90, "BBVA EUR"))
    d["upcoming_all"][0].update(source_amount=48.35, source_currency="USD", price_change_pct=12)
    d["upcoming_all"][1].update(source_amount=90, source_currency="EUR")
    _, tables, _ = cashflow.build_forecast(d, END)
    assert rows_for(tables, "Business (USD)")[0][6] == "USD 48.35, price changed +12%"
    assert rows_for(tables, "BBVA (EUR)")[0][6] == ""


def test_the_daily_report_shows_both(monkeypatch, tmp_path):
    monkeypatch.setenv("FINANCE_DATA_DIR", str(tmp_path))
    monkeypatch.syspath_prepend(str(Path(__file__).parent.parent / "scripts"))
    import account_forecast_report as report
    d = data(1000, 10, 500, ("App", "2026-10-10", 41.10, "Wise Business (USD)"),
             ("Mystery", "2026-10-12", 5, "Unknown"))
    for bill in d["upcoming_all"]:
        bill.update(source_amount=48.35, source_currency="USD", price_change_pct=-15)
    _, tables, unassigned = cashflow.build_forecast(d, END)
    assert "(USD 48.35, price changed -15%)" in report.format_table(*tables[0])
    assert report.format_unassigned(unassigned) == (
        "2026-10-12  Mystery  €5.00  (USD 48.35, price changed -15%)")
