import datetime as dt
import importlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "dashboard"))

GESTOR = "Root Account:Expenses:Gestor"


@pytest.fixture
def parser(monkeypatch, tmp_path):
    # gnucash_parser reads recurring-transactions.yaml at import time.
    (tmp_path / "recurring-transactions.yaml").write_text("recurring: []\n")
    monkeypatch.setenv("FINANCE_CONFIG_DIR", str(tmp_path))
    import gnucash_parser
    return importlib.reload(gnucash_parser)


def test_gestor_next_quarter_follows_last_paid(parser):
    # 14 Aug pays Q2, so Q3 is next: 16 Oct, not 14 Aug + 3 months.
    rows = [{"date": "2026-08-14", "path": GESTOR, "eur": 212.0}]
    got = parser._gestor_upcoming(rows, dt.date(2026, 10, 8))
    assert [(e["date"], e["quarter"], e["amount"]) for e in got] == [("2026-10-16", "Q3 2026", 212.0)]


def test_gestor_paid_quarter_is_not_forecast_again(parser):
    rows = [{"date": "2026-08-14", "path": GESTOR, "eur": 212.0},
            {"date": "2026-10-16", "path": GESTOR, "eur": 212.0}]
    got = parser._gestor_upcoming(rows, dt.date(2026, 10, 20))
    assert [e["date"] for e in got] == ["2027-01-16"]


def test_gestor_due_but_not_booked_is_expected_tomorrow(parser):
    rows = [{"date": "2026-08-14", "path": GESTOR, "eur": 212.0}]
    got = parser._gestor_upcoming(rows, dt.date(2026, 10, 20))
    assert got[0]["date"] == "2026-10-21"


def test_draw_leaves_the_configured_account(parser, tmp_path, monkeypatch):
    (tmp_path / "aletheia-codex.md").write_text("")
    monkeypatch.setenv("FINANCE_DATA_DIR", str(tmp_path))
    got = parser._compute_upcoming([], dt.date(2026, 10, 8), 2000, "Wise Business (USD)")
    draws = [e for e in got if e["type"] == "draw"]
    assert draws and {e["account"] for e in draws} == {"Wise Business (USD)"}


@pytest.mark.parametrize("line, expected", [
    ("", "BBVA EUR"), ('owner_draw_account: "Wise Business (USD)"\n', "Wise Business (USD)")])
def test_draw_account_read_from_overheads(parser, tmp_path, line, expected):
    (tmp_path / "overheads.yaml").write_text(
        "monthly_fixed: {a: 10}\nowner_draw_monthly: 2000\nbreakeven_buffer: 5\n" + line)
    assert parser._load_overheads() == (2000, 2015, 10, expected)


# --- Recurring bills (BSTD-778) ---

BILL = "keyword: Acme, label: Acme, type: fixed, billing_account: BBVA EUR"


@pytest.fixture
def forecast(parser, tmp_path, monkeypatch):
    """forecast(yaml entry body, charges, today) -> the bill entries, draws left out.
    A charge is (date, amount in its own currency[, currency]); 1 USD = 0.5 EUR."""
    monkeypatch.setenv("FINANCE_DATA_DIR", str(tmp_path))

    def run(entry, charges, today):
        (tmp_path / "recurring-transactions.yaml").write_text("recurring:\n  - {%s}\n" % entry)
        monkeypatch.setattr(parser, "UPCOMING_PATTERNS", parser._load_upcoming_patterns())
        rows = []
        for day, amount, *cur in charges:
            cur = cur[0] if cur else "EUR"
            rows.append({"date": day, "desc": "ACME bill", "path": "Root Account:Expenses:Software",
                         "type": "EXPENSE", "cur": cur, "val": amount, "qty": amount,
                         "eur": amount * (0.5 if cur == "USD" else 1)})
        got = parser._compute_upcoming(rows, dt.date.fromisoformat(today), 2000)
        return [e for e in got if e["type"] == "fixed"]
    return run


def test_last_working_day_is_never_a_weekend(forecast):
    # The debits the ledger shows for these months: Aug 2026 ends on a Monday, Oct on a
    # Saturday. A paid month is not forecast again on its calendar end (31 May, a Sunday).
    entry = BILL + ", day_rule: last_working_day"
    got = forecast(entry, [("2026-07-31", 380.88)], "2026-08-10")
    assert [e["date"] for e in got] == ["2026-08-31", "2026-09-30", "2026-10-30"]
    got = forecast(entry, [("2026-05-29", 380.88)], "2026-05-29")
    assert got[0]["date"] == "2026-06-30"


def test_day_rule_wins_over_day_of_month(forecast):
    got = forecast(BILL + ", day_of_month: 31, day_rule: last_working_day", [("2026-09-30", 10)], "2026-10-01")
    assert got[0]["date"] == "2026-10-30"


def test_fixed_day_is_still_clamped_to_the_month(forecast):
    got = forecast(BILL + ", day_of_month: 31", [("2026-10-31", 10)], "2026-11-01")
    assert [e["date"] for e in got] == ["2026-11-30", "2026-12-31", "2027-01-31"]


ANNUAL_DATES = BILL + """, cadence: annual, dates: [
    {day_of_month: 25, month_of_year: 1, label: Acme January},
    {day_of_month: 18, month_of_year: 2},
    {day_of_month: 24, month_of_year: 8},
    {day_of_month: 13, month_of_year: 9}]"""


def test_each_annual_date_has_its_own_amount(forecast):
    # 13 Sep is within 20 days of 24 Aug, and 5 May is near nothing.
    charges = [("2026-01-25", 60), ("2026-02-18", 18), ("2026-05-04", 80),
               ("2026-08-23", 14), ("2026-08-25", 40), ("2026-09-13", 19)]
    got = forecast(ANNUAL_DATES, charges, "2026-12-23")
    assert [(e["label"], e["date"], e["amount"]) for e in got] == [
        ("Acme January", "2027-01-25", 60), ("Acme", "2027-02-18", 18),
        ("Acme", "2027-08-24", 54), ("Acme", "2027-09-13", 19)]


def test_annual_date_never_charged_borrows_no_other_amount(forecast):
    got = forecast(ANNUAL_DATES, [("2026-01-25", 60)], "2026-12-23")
    assert [e["date"] for e in got] == ["2027-01-25"]


def test_year_end_renewal_belongs_to_the_nearest_year(forecast):
    entry = BILL + ", cadence: annual, day_of_month: 2, month_of_year: 1"
    got = forecast(entry, [("2025-01-02", 10), ("2025-12-30", 12)], "2026-06-01")
    assert [(e["date"], e["amount"], e["amount_basis"]) for e in got] == [("2027-01-02", 12, "actual 2026")]


@pytest.mark.parametrize("fields, message", [
    ("day_rule: first_monday", "unknown day_rule"),
    ("label: Acme", "needs day_of_month or day_rule"),
    ("cadence: annual, day_of_month: 1", "requires month_of_year"),
    ("dates: [{day_of_month: 1, month_of_year: 1}]", "requires cadence: annual"),
    ("cadence: annual, dates: []", "dates is empty"),
])
def test_bad_recurring_entry_is_refused(forecast, fields, message):
    entry = fields if fields.startswith("label") else "label: Acme, " + fields
    with pytest.raises(RuntimeError, match="Acme: .*" + message):
        forecast("keyword: Acme, type: fixed, billing_account: BBVA EUR, " + entry, [], "2026-01-01")


def test_native_currency_is_shown_beside_the_eur_amount(forecast):
    got = forecast(BILL + ", day_of_month: 9", [("2026-12-09", 48.36, "USD")], "2026-12-23")
    assert (got[0]["amount"], got[0]["currency"]) == (24.18, "EUR")
    assert (got[0]["source_amount"], got[0]["source_currency"]) == (48.36, "USD")


def test_bill_split_across_currencies_has_no_native_amount(forecast):
    got = forecast(BILL + ", day_of_month: 10", [("2026-12-10", 8), ("2026-12-10", 20, "USD")], "2026-12-23")
    assert got[0]["amount"] == 18
    assert "source_amount" not in got[0] and "source_currency" not in got[0]


@pytest.mark.parametrize("amounts, expected", [
    ([18, 18, 18, 90], 400),
    ([100, 100, 100, 85], -15),
    ([100, 100, 100, 105], None),
    ([18, 90, 90, 90, 90], None),    # the new price is now the normal one
    ([90], None),
])
def test_price_change_is_flagged_against_the_last_three_bills(forecast, amounts, expected):
    charges = [(f"2026-{m:02}-05", a) for m, a in enumerate(amounts, 1)]
    got = forecast(BILL + ", day_of_month: 5", charges, "2026-06-01")
    assert got[0]["amount"] == amounts[-1]
    assert got[0].get("price_change_pct") == expected
