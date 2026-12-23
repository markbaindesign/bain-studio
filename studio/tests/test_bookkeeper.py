"""Tests for the bookkeeper.

Everything runs against a synthetic book built in a temp directory — the real
book is private, gitignored, and far too valuable to be a test fixture.

The cases that matter most are the ones that would corrupt the books silently
rather than crash: fee arithmetic, per-currency leaf selection, and the trading
legs that make a cross-currency transaction balance.
"""

import gzip
import os
import re
import sys
from datetime import date
from fractions import Fraction

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from studio.bookkeeper.book import Book
from studio.bookkeeper.categorise import Rules, categorise, resolve_account
from studio.bookkeeper.model import Leg, Txn, as_gnc_numeric, to_fraction
from studio.bookkeeper.pipeline import review_sheet, run
from studio.bookkeeper.sources import wise
from studio.bookkeeper.writer import WriteRefused, commit, expand_legs


# --------------------------------------------------------------- the fixture

ACCOUNTS = [
    ("root", "Root Account", "ROOT", "", None),
    ("assets", "Assets", "ASSET", "EUR", "root"),
    ("fa", "Future Assets", "ASSET", "EUR", "assets"),
    ("ar", "Accounts Receivable", "ASSET", "EUR", "fa"),
    ("arusd", "Accounts Receivable (USD)", "ASSET", "USD", "ar"),
    ("wbusd", "Wise Business (USD)", "BANK", "USD", "assets"),
    ("wbeur", "Wise Business (EUR)", "BANK", "EUR", "assets"),
    ("wbgbp", "Wise Business (GBP)", "BANK", "GBP", "assets"),
    ("liab", "Liabilities", "LIABILITY", "EUR", "root"),
    ("dep", "Client Deposits", "LIABILITY", "EUR", "liab"),
    ("depusd", "Client Deposits (USD)", "LIABILITY", "USD", "dep"),
    ("expenses", "Expenses", "EXPENSE", "EUR", "root"),
    ("fees", "Bank Fees", "EXPENSE", "EUR", "expenses"),
    ("feesgbp", "Bank Fees (GBP)", "EXPENSE", "GBP", "fees"),
    ("feesusd", "Bank Fees (USD)", "EXPENSE", "USD", "fees"),
    ("feeseur", "Bank Fees (EUR)", "EXPENSE", "EUR", "fees"),
    ("software", "Software", "EXPENSE", "EUR", "expenses"),
    ("swusd", "Software (USD)", "EXPENSE", "USD", "software"),
    ("sweur", "Software (EUR)", "EXPENSE", "EUR", "software"),
    ("income", "Income", "INCOME", "EUR", "root"),
    ("client", "Client Income", "INCOME", "EUR", "income"),
    ("clientusd", "Client Income (USD)", "INCOME", "USD", "client"),
    ("trading", "Trading", "TRADING", "EUR", "root"),
    ("tccy", "CURRENCY", "TRADING", "EUR", "trading"),
    ("tusd", "USD", "TRADING", "USD", "tccy"),
    ("teur", "EUR", "TRADING", "EUR", "tccy"),
    ("tgbp", "GBP", "TRADING", "GBP", "tccy"),
]


def _account_xml(guid, name, type_, currency, parent):
    commodity = ""
    if currency:
        commodity = (
            "  <act:commodity><cmdty:space>CURRENCY</cmdty:space>"
            "<cmdty:id>%s</cmdty:id></act:commodity>\n" % currency
        )
    parent_el = '  <act:parent type="guid">%s</act:parent>\n' % parent if parent else ""
    return (
        '<gnc:account version="2.0.0">\n'
        "  <act:name>%s</act:name>\n"
        '  <act:id type="guid">%s</act:id>\n'
        "  <act:type>%s</act:type>\n"
        "%s%s"
        "</gnc:account>\n" % (name, guid, type_, commodity, parent_el)
    )


@pytest.fixture
def book_path(tmp_path):
    """A minimal but structurally faithful GnuCash book."""
    accounts = "".join(_account_xml(*a) for a in ACCOUNTS)
    xml = (
        '<?xml version="1.0" encoding="utf-8" ?>\n'
        "<gnc-v2\n"
        '     xmlns:gnc="http://www.gnucash.org/XML/gnc"\n'
        '     xmlns:act="http://www.gnucash.org/XML/act"\n'
        '     xmlns:book="http://www.gnucash.org/XML/book"\n'
        '     xmlns:cd="http://www.gnucash.org/XML/cd"\n'
        '     xmlns:cmdty="http://www.gnucash.org/XML/cmdty"\n'
        '     xmlns:slot="http://www.gnucash.org/XML/slot"\n'
        '     xmlns:split="http://www.gnucash.org/XML/split"\n'
        '     xmlns:trn="http://www.gnucash.org/XML/trn"\n'
        '     xmlns:ts="http://www.gnucash.org/XML/ts">\n'
        '<gnc:count-data cd:type="book">1</gnc:count-data>\n'
        '<gnc:book version="2.0.0">\n'
        '<gnc:count-data cd:type="account">%d</gnc:count-data>\n'
        '<gnc:count-data cd:type="transaction">0</gnc:count-data>\n'
        "%s"
        "</gnc:book>\n"
        "</gnc-v2>\n" % (len(ACCOUNTS), accounts)
    )
    path = str(tmp_path / "test.gnucash")
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        fh.write(xml)
    return path


@pytest.fixture
def book(book_path):
    return Book(book_path)


@pytest.fixture
def rules():
    return Rules({
        "rules": [
            {"match": "thornbury", "account": "Income:Client Income", "direction": "in"},
            {"match": "anthropic", "account": "Expenses:Software"},
            {"match": "nowhere", "account": "Expenses:Does Not Exist"},
        ]
    })


WISE_ACCOUNTS = {
    ("business", "USD"): "Assets:Wise Business (USD)",
    ("business", "EUR"): "Assets:Wise Business (EUR)",
    ("business", "GBP"): "Assets:Wise Business (GBP)",
}


# ------------------------------------------------------------------- amounts

def test_to_fraction_avoids_float_error():
    # 4.65 as a float is 4.6500000000000003552713678800500929355621337890625
    assert to_fraction(4.65) == Fraction(465, 100)
    assert to_fraction("1,234.56") == Fraction(123456, 100)


def test_gnc_numeric_rounds_half_up():
    assert as_gnc_numeric(Fraction(465, 100)) == "465/100"
    # An FX division can leave a third of a cent; it must not unbalance a split.
    assert as_gnc_numeric(Fraction(1, 3)) == "33/100"
    assert as_gnc_numeric(Fraction(-1, 3)) == "-33/100"


# ------------------------------------------------------------ Wise semantics

def _row(**kw):
    row = {
        "ID": "TRANSFER-1", "Status": "COMPLETED", "Direction": "IN",
        "Created on": "2026-09-01 10:00:00", "Finished on": "2026-09-01 10:00:00",
        "Source fee amount": "", "Source fee currency": "",
        "Source name": "", "Source amount (after fees)": "",
        "Source currency": "USD", "Target name": "",
        "Target amount (after fees)": "", "Target currency": "USD",
        "Reference": "",
    }
    row.update(kw)
    return row


def test_inbound_fee_is_added_back_to_reach_gross():
    """$1,000 sent, $6.11 fee, $993.89 arrives. Income must be the gross."""
    txns = wise.parse_rows([_row(
        Direction="IN",
        **{"Source name": "THORNBURY TRUST",
           "Source fee amount": "6.11", "Source fee currency": "USD",
           "Target amount (after fees)": "993.89"}
    )], WISE_ACCOUNTS, "business")

    assert len(txns) == 1
    txn = txns[0]
    bank = txn.legs[0]
    assert bank.amount == Fraction(99389, 100)
    fee = [l for l in txn.legs if "Fees" in l.account][0]
    assert fee.amount == Fraction(611, 100)
    # bank + fee = 1000.00, so the contra the categoriser adds is the gross.
    assert sum(l.amount for l in txn.legs) == Fraction(100000, 100)


def test_outbound_gross_is_net_plus_fee():
    txns = wise.parse_rows([_row(
        Direction="OUT", **{"Target name": "Someone",
                            "Source amount (after fees)": "4.65",
                            "Source fee amount": "0.01"}
    )], WISE_ACCOUNTS, "business")
    assert txns[0].legs[0].amount == Fraction(-466, 100)


def test_zero_amount_card_holds_are_skipped():
    txns = wise.parse_rows([_row(
        Direction="OUT", **{"Target name": "Amazon Prime",
                            "Source amount (after fees)": "0.00"}
    )], WISE_ACCOUNTS, "business")
    assert txns == []


def test_pending_rows_are_skipped():
    txns = wise.parse_rows([_row(Status="PENDING", **{
        "Target amount (after fees)": "100.00"})], WISE_ACCOUNTS, "business")
    assert txns == []


def test_conversion_is_balanced_by_construction():
    txns = wise.parse_rows([_row(
        Direction="NEUTRAL", **{"Source currency": "USD", "Target currency": "EUR",
                                "Source amount (after fees)": "1595.37",
                                "Source fee amount": "4.63",
                                "Target amount (after fees)": "1400.00"}
    )], WISE_ACCOUNTS, "business")
    txn = txns[0]
    assert txn.balanced_by_construction
    # Playbook section 3: 1600 debited, 4.63 fee, 1595.37 actually converted.
    assert txn.legs[0].amount == Fraction(-160000, 100)
    dest = [l for l in txn.legs if l.currency == "EUR"][0]
    assert dest.amount == Fraction(140000, 100)
    assert dest.value == Fraction(159537, 100)


# ---------------------------------------------------------------- accounts

def test_resolve_account_picks_the_currency_leaf(book):
    assert resolve_account(book, "Expenses:Bank Fees", "USD") == \
        "Expenses:Bank Fees:Bank Fees (USD)"
    assert resolve_account(book, "Expenses:Bank Fees", "EUR") == \
        "Expenses:Bank Fees:Bank Fees (EUR)"


def test_resolve_account_refuses_a_currency_mismatch(book):
    """No GBP leaf exists, so it must return None rather than the EUR parent."""
    assert resolve_account(book, "Expenses:Software", "GBP") is None


def test_resolve_account_never_returns_a_trading_account(book):
    assert resolve_account(book, "Trading:CURRENCY:USD", "USD") is None


def test_unmatched_merchant_goes_to_review(book, rules):
    txn = Txn(date=date(2026, 9, 1), description="Some Shop", counterparty="Some Shop")
    txn.legs.append(Leg("Assets:Wise Business (USD)", Fraction(-500, 100), "USD"))
    categorise(txn, rules, book)
    assert txn.needs_review
    assert len(txn.legs) == 1  # nothing invented


def test_rule_naming_a_missing_account_goes_to_review(book, rules):
    txn = Txn(date=date(2026, 9, 1), description="nowhere", counterparty="nowhere")
    txn.legs.append(Leg("Assets:Wise Business (USD)", Fraction(-500, 100), "USD"))
    categorise(txn, rules, book)
    assert txn.needs_review
    assert "create it in GnuCash" in txn.review_reason


def test_direction_scoped_rule_ignores_the_wrong_direction(book, rules):
    """The thornbury rule is inbound-only; a refund out must not match it."""
    txn = Txn(date=date(2026, 9, 1), description="THORNBURY", counterparty="THORNBURY")
    txn.legs.append(Leg("Assets:Wise Business (USD)", Fraction(-100, 100), "USD"))
    categorise(txn, rules, book)
    assert txn.needs_review


# ----------------------------------------------------------------- writing

def _anthropic(amount="-20.00"):
    txn = Txn(date=date(2026, 9, 1), description="Anthropic", counterparty="Anthropic")
    txn.legs.append(Leg("Assets:Wise Business (USD)", to_fraction(amount), "USD"))
    return txn


def test_cross_currency_gets_trading_legs_and_balances(book):
    txn = Txn(date=date(2026, 9, 1), description="Convert USD to EUR")
    txn.legs.append(Leg("Assets:Wise Business (USD)", Fraction(-160000, 100), "USD"))
    txn.legs.append(Leg("Expenses:Bank Fees:Bank Fees (USD)", Fraction(463, 100), "USD"))
    txn.legs.append(Leg("Assets:Wise Business (EUR)", Fraction(140000, 100), "EUR",
                        value=Fraction(159537, 100)))

    legs = expand_legs(txn, book)
    assert len(legs) == 6  # 3 real + 3 trading
    assert sum(value for _, value, _ in legs) == 0


def test_unbalanced_transaction_is_refused(book):
    txn = Txn(date=date(2026, 9, 1), description="Wrong")
    txn.legs.append(Leg("Assets:Wise Business (USD)", Fraction(-100), "USD"))
    txn.legs.append(Leg("Expenses:Software:Software (USD)", Fraction(90), "USD"))
    with pytest.raises(WriteRefused):
        expand_legs(txn, book)


def test_leg_in_the_wrong_currency_for_its_account_is_refused(book):
    txn = Txn(date=date(2026, 9, 1), description="Mismatch")
    txn.legs.append(Leg("Assets:Wise Business (USD)", Fraction(-100), "USD"))
    # Software (USD) is a USD account; claiming the leg is EUR must not pass.
    txn.legs.append(Leg("Expenses:Software:Software (USD)", Fraction(100), "EUR"))
    with pytest.raises(WriteRefused):
        expand_legs(txn, book)


def test_commit_writes_backs_up_and_verifies(book_path, book, rules):
    result = run([_anthropic()], book, rules)
    assert result.counts["ready"] == 1

    report = commit(book_path, result.ready, book)
    assert report["written"] == 1
    assert os.path.exists(report["backup"])

    after = Book(book_path)
    assert after.balance("Assets:Wise Business (USD)") == Fraction(-2000, 100)
    assert after.balance("Expenses:Software:Software (USD)") == Fraction(2000, 100)


def test_commit_bumps_the_transaction_count(book_path, book, rules):
    commit(book_path, run([_anthropic()], book, rules).ready, book)
    with gzip.open(book_path, "rt", encoding="utf-8") as fh:
        content = fh.read()
    declared = int(re.search(
        r'<gnc:count-data cd:type="transaction">(\d+)</gnc:count-data>', content).group(1))
    assert declared == 1
    assert content.count("<gnc:transaction ") == 1


def test_rerun_finds_the_transaction_already_present(book_path, book, rules):
    commit(book_path, run([_anthropic()], book, rules).ready, book)
    again = run([_anthropic()], Book(book_path), rules)
    assert again.counts["ready"] == 0
    assert again.counts["duplicates"] == 1


def test_commit_refuses_while_gnucash_holds_the_book(book_path, book, rules):
    open(book_path + ".LCK", "w").close()
    with pytest.raises(WriteRefused) as exc:
        commit(book_path, run([_anthropic()], book, rules).ready, book)
    assert "open in GnuCash" in str(exc.value)


def test_nothing_is_written_when_a_transaction_is_bad(book_path, book):
    """A refusal must leave the book byte-identical, not half-written."""
    before = open(book_path, "rb").read()
    bad = Txn(date=date(2026, 9, 1), description="Bad")
    bad.legs.append(Leg("Assets:Wise Business (USD)", Fraction(-100), "USD"))
    bad.legs.append(Leg("Expenses:Software:Software (USD)", Fraction(-100), "USD"))
    with pytest.raises(WriteRefused):
        commit(book_path, [bad], book)
    assert open(book_path, "rb").read() == before


# ------------------------------------------------- near-duplicate detection

def _spend(day, amount="-3.00", desc="MTA NYCT Paygo"):
    txn = Txn(date=day, description=desc, counterparty=desc)
    txn.legs.append(Leg("Assets:Wise Business (USD)", to_fraction(amount), "USD"))
    return txn


def test_same_amount_a_day_apart_is_held_not_written(book_path, book, rules):
    """A hand entry dated the day after the bank settled is still a duplicate."""
    commit(book_path, run([_anthropic("-20.00")], book, rules).ready, book)

    later = _anthropic("-20.00")
    later.date = date(2026, 9, 2)          # same amount, one day later
    result = run([later], Book(book_path), rules)

    assert result.counts["ready"] == 0
    assert result.counts["possible_duplicates"] == 1
    assert "Possible duplicate" in result.possible_duplicates[0].review_reason


def test_date_tolerance_zero_restores_exact_matching(book_path, book, rules):
    commit(book_path, run([_anthropic("-20.00")], book, rules).ready, book)
    later = _anthropic("-20.00")
    later.date = date(2026, 9, 2)
    result = run([later], Book(book_path), rules, date_tolerance=0)
    assert result.counts["ready"] == 1
    assert result.counts["possible_duplicates"] == 0


def test_identical_amounts_are_matched_one_to_one(book_path, book, rules):
    """One booked fare must not suppress three incoming ones."""
    rules.rules.insert(0, {"match": "mta", "account": "Expenses:Software"})
    commit(book_path, run([_spend(date(2026, 9, 1))], book, rules).ready, book)

    incoming = [_spend(date(2026, 9, 2)) for _ in range(3)]
    result = run(incoming, Book(book_path), rules)

    # Exactly one is absorbed by the booked fare; the other two are genuinely new.
    assert result.counts["possible_duplicates"] == 1
    assert result.counts["ready"] == 2


def test_far_apart_same_amount_is_not_a_duplicate(book_path, book, rules):
    commit(book_path, run([_anthropic("-20.00")], book, rules).ready, book)
    later = _anthropic("-20.00")
    later.date = date(2026, 10, 15)
    result = run([later], Book(book_path), rules)
    assert result.counts["ready"] == 1


# ------------------------------------------------------ rule scoping

def test_date_scoped_rule_only_applies_inside_its_window(book):
    scoped = Rules({"rules": [
        {"match": "target", "account": "Income:Client Income",
         "from": "2026-07-21", "currency": "USD"},
    ]})
    inside = _spend(date(2026, 8, 1), "-10.00", "Target")
    outside = _spend(date(2026, 7, 1), "-10.00", "Target")
    assert scoped.match(inside) is not None
    assert scoped.match(outside) is None


def test_currency_scoped_rule_ignores_other_currencies(book):
    scoped = Rules({"rules": [
        {"match": "target", "account": "Income:Client Income", "currency": "USD"},
    ]})
    usd = _spend(date(2026, 8, 1), "-10.00", "Target")
    gbp = Txn(date=date(2026, 8, 1), description="Target", counterparty="Target")
    gbp.legs.append(Leg("Assets:Wise Business (EUR)", to_fraction("-10.00"), "GBP"))
    assert scoped.match(usd) is not None
    assert scoped.match(gbp) is None


# ----------------------------------------------------- conditional fallbacks

FALLBACK_RULES = {
    "rules": [{"match": "anthropic", "account": "Expenses:Software"}],
    "fallbacks": [
        {"when": {"currency": "USD", "direction": "out",
                  "from": "2026-07-21", "to": "2026-09-08"},
         "account": "Income:Client Income", "reason": "trip window",
         "confident": True},
    ],
}


def _usd_out(day, amount="-9.74", desc="Strand Book Store"):
    txn = Txn(date=day, description=desc, counterparty=desc)
    txn.legs.append(Leg("Assets:Wise Business (USD)", to_fraction(amount), "USD"))
    return txn


def test_fallback_catches_a_merchant_with_no_rule(book):
    """One fallback replaces an enumeration of one-off shops."""
    rules = Rules(FALLBACK_RULES)
    txn = _usd_out(date(2026, 8, 30))
    categorise(txn, rules, book)
    assert not txn.needs_review
    assert txn.legs[1].account == "Income:Client Income:Client Income (USD)"
    assert txn.matched_fallback == "trip window"


def test_fallback_respects_its_date_window(book):
    rules = Rules(FALLBACK_RULES)
    txn = _usd_out(date(2026, 9, 20))       # after the window closed
    categorise(txn, rules, book)
    assert txn.needs_review
    assert len(txn.legs) == 1


def test_fallback_respects_direction(book):
    rules = Rules(FALLBACK_RULES)
    txn = _usd_out(date(2026, 8, 30), amount="9.74")   # inbound
    categorise(txn, rules, book)
    assert txn.needs_review


def test_named_rule_wins_over_a_fallback(book):
    rules = Rules(FALLBACK_RULES)
    txn = _usd_out(date(2026, 8, 30), amount="-20.00", desc="Anthropic")
    categorise(txn, rules, book)
    assert txn.legs[1].account == "Expenses:Software:Software (USD)"
    assert not txn.matched_fallback


def test_unconfident_fallback_classifies_but_still_asks(book):
    spec = dict(FALLBACK_RULES)
    spec["fallbacks"] = [dict(FALLBACK_RULES["fallbacks"][0])]
    del spec["fallbacks"][0]["confident"]
    txn = _usd_out(date(2026, 8, 30))
    categorise(txn, Rules(spec), book)
    assert len(txn.legs) == 2        # classified
    assert txn.needs_review          # but flagged


# --------------------------------------------------------------- rulewriter

def test_add_rule_appends_and_keeps_comments(tmp_path):
    from studio.bookkeeper.rulewriter import RuleExists, append_rule
    path = str(tmp_path / "rules.yaml")
    open(path, "w").write(
        '# leading comment\nrules:\n  - match: "anthropic"\n'
        '    account: "Expenses:Software"\n\n'
        '# trailing section comment\nfallbacks: []\n'
    )
    append_rule(path, "strand book store", "Expenses:Books", currency="USD")
    text = open(path).read()

    import yaml
    parsed = yaml.safe_load(text)
    assert len(parsed["rules"]) == 2
    assert parsed["rules"][1]["match"] == "strand book store"
    assert parsed["rules"][1]["currency"] == "USD"
    # comments survive, and the new rule did not split the trailing comment
    assert "# leading comment" in text
    assert "# trailing section comment" in text
    assert text.index("strand book store") < text.index("# trailing section comment")


def test_add_rule_refuses_a_duplicate_merchant(tmp_path):
    from studio.bookkeeper.rulewriter import RuleExists, append_rule
    path = str(tmp_path / "rules.yaml")
    open(path, "w").write('rules:\n  - match: "anthropic"\n    account: "Expenses:Software"\n')
    with pytest.raises(RuleExists):
        append_rule(path, "Anthropic", "Expenses:Computer")


# ------------------------------------------------------- profile attribution

INTER_PROFILE = {
    "ID": "TRANSFER-9", "Status": "COMPLETED", "Direction": "OUT",
    "Created on": "2026-04-03 09:00:00", "Finished on": "2026-04-03 09:00:00",
    "Source fee amount": "", "Source fee currency": "",
    "Source name": "Mark Crawford Bain", "Source amount (after fees)": "500.00",
    "Source currency": "USD", "Target name": "Bain Design",
    "Target amount (after fees)": "500.00", "Target currency": "USD",
    "Reference": "",
}


def test_transfer_between_profiles_stays_on_the_stated_profile():
    """Money leaving the personal account must not be booked against business.

    Both profile names appear on every inter-profile transfer, so matching on
    either one sent this to the wrong bank account — and because the account was
    wrong, dedupe then failed to recognise it as already booked.
    """
    txns = wise.parse_rows([dict(INTER_PROFILE)], WISE_ACCOUNTS, "personal")
    assert txns == []   # no personal account in this fixture's map...

    accounts = dict(WISE_ACCOUNTS)
    accounts[("personal", "USD")] = "Assets:Wise Personal (USD)"
    txns = wise.parse_rows([dict(INTER_PROFILE)], accounts, "personal")
    assert txns[0].legs[0].account == "Assets:Wise Personal (USD)"


def test_stated_profile_wins_over_the_names_in_the_row():
    txns = wise.parse_rows([dict(INTER_PROFILE)], WISE_ACCOUNTS, "business")
    assert txns[0].legs[0].account == "Assets:Wise Business (USD)"


def test_profile_is_inferred_from_the_holder_side_when_unstated():
    accounts = dict(WISE_ACCOUNTS)
    accounts[("personal", "USD")] = "Assets:Wise Personal (USD)"
    # OUT: the holder is the source, so this is the personal account's statement.
    out = wise.parse_rows([dict(INTER_PROFILE)], accounts, "")
    assert out[0].legs[0].account == "Assets:Wise Personal (USD)"

    # IN: the holder is the target, so the same pair of names means business.
    inbound = dict(INTER_PROFILE, Direction="IN")
    got = wise.parse_rows([inbound], accounts, "")
    assert got[0].legs[0].account == "Assets:Wise Business (USD)"


# --------------------------------------------- placeholders and leaf casing

def test_resolver_never_posts_to_a_parent_with_children(book):
    """`Expenses:Bank Fees` has children, so it is a placeholder.

    Posting to it balances and raises no error, but the amount then sits outside
    every per-currency leaf the reports and tax figures are built from.
    """
    assert book.account("Expenses:Bank Fees").has_children
    assert book.account("Expenses:Software").has_children
    assert resolve_account(book, "Expenses:Software", "GBP") is None   # no GBP leaf
    assert resolve_account(book, "Expenses:Bank Fees", "USD") == \
        "Expenses:Bank Fees:Bank Fees (USD)"


def test_leaf_lookup_survives_inconsistent_capitalisation(book):
    """The real book has "BD Owes Family (USD)" beside "BD owes Family (EUR)".

    A case-sensitive lookup misses the odd one out and falls through to the
    placeholder parent.
    """
    assert book.account("expenses:bank fees:BANK FEES (usd)") is not None
    assert book.account("Expenses:Bank Fees:Bank Fees (USD)") is not None


# ------------------------------------------------------------- amendments

def _booked(book_path, book, rules):
    """Put one transaction in the book and return its guids."""
    commit(book_path, run([_anthropic("-20.00")], book, rules).ready, book)
    import gzip, re
    with gzip.open(book_path, "rt", encoding="utf-8") as fh:
        content = fh.read()
    txn = re.search(r"<gnc:transaction.*?</gnc:transaction>", content, re.S).group(0)
    txn_guid = re.search(r'<trn:id type="guid">(\w+)</trn:id>', txn).group(1)
    splits = re.findall(r'<split:id type="guid">(\w+)</split:id>', txn)
    return txn_guid, splits


def test_amend_changes_both_legs_and_verifies(book_path, book, rules):
    from studio.bookkeeper.amend import Correction, SplitFix, apply
    txn_guid, splits = _booked(book_path, book, rules)
    fresh = Book(book_path)

    report = apply(book_path, [Correction(txn_guid, "test", [
        SplitFix(splits[0], "restate", value="-25.00", quantity="-25.00"),
        SplitFix(splits[1], "restate", value="25.00", quantity="25.00"),
    ])], fresh, dry_run=False)

    assert report["written"]
    after = Book(book_path)
    assert after.balance("Assets:Wise Business (USD)") == Fraction(-2500, 100)
    assert after.txn_count == fresh.txn_count      # never adds or removes one


def test_amend_dry_run_writes_nothing(book_path, book, rules):
    from studio.bookkeeper.amend import Correction, SplitFix, apply
    txn_guid, splits = _booked(book_path, book, rules)
    before = open(book_path, "rb").read()
    fresh = Book(book_path)

    report = apply(book_path, [Correction(txn_guid, "test", [
        SplitFix(splits[0], "restate", value="-25.00", quantity="-25.00"),
        SplitFix(splits[1], "restate", value="25.00", quantity="25.00"),
    ])], fresh, dry_run=True)

    assert not report["written"]
    assert open(book_path, "rb").read() == before


def test_amend_refuses_to_unbalance_a_transaction(book_path, book, rules):
    """Changing one leg without the other must be caught, not written."""
    from studio.bookkeeper.amend import Correction, SplitFix, apply
    txn_guid, splits = _booked(book_path, book, rules)
    before = open(book_path, "rb").read()
    fresh = Book(book_path)

    with pytest.raises(WriteRefused):
        apply(book_path, [Correction(txn_guid, "test", [
            SplitFix(splits[0], "only one side", value="-25.00", quantity="-25.00"),
        ])], fresh, dry_run=False)
    assert open(book_path, "rb").read() == before


def test_amend_refuses_an_unknown_split(book_path, book, rules):
    from studio.bookkeeper.amend import Correction, SplitFix, apply
    txn_guid, _ = _booked(book_path, book, rules)
    fresh = Book(book_path)
    with pytest.raises(WriteRefused):
        apply(book_path, [Correction(txn_guid, "test", [
            SplitFix("0" * 32, "not on this transaction", value="1.00"),
        ])], fresh, dry_run=True)


def test_amend_refuses_while_gnucash_holds_the_book(book_path, book, rules):
    from studio.bookkeeper.amend import Correction, SplitFix, apply
    txn_guid, splits = _booked(book_path, book, rules)
    fresh = Book(book_path)
    open(book_path + ".LCK", "w").close()
    with pytest.raises(WriteRefused):
        apply(book_path, [Correction(txn_guid, "test", [
            SplitFix(splits[0], "x", value="-25.00", quantity="-25.00"),
            SplitFix(splits[1], "x", value="25.00", quantity="25.00"),
        ])], fresh, dry_run=False)


# ---------------------------------------------------------------- refunds

def test_reversed_outgoing_is_not_booked():
    """Wise marks a reversal by restating the ORIGINAL row as REFUNDED.

    It never left the balance, so booking it invents an expense — a duplicated
    Uber charge, a $1 card verification, a payment retried two days later.
    """
    txns = wise.parse_rows([_row(
        Status="REFUNDED", Direction="OUT",
        **{"Target name": "Just Eat", "Source amount (after fees)": "146.69",
           "Source currency": "GBP"}
    )], WISE_ACCOUNTS, "business")
    assert txns == []


def test_completed_row_of_the_same_shape_is_still_booked():
    txns = wise.parse_rows([_row(
        Status="COMPLETED", Direction="OUT",
        **{"Target name": "Just Eat", "Source amount (after fees)": "146.69"}
    )], WISE_ACCOUNTS, "business")
    assert len(txns) == 1


def test_inbound_refund_is_imported_but_flagged():
    txns = wise.parse_rows([_row(
        Status="REFUNDED", Direction="IN",
        **{"Source name": "Artlist.io", "Target amount (after fees)": "19.99"}
    )], WISE_ACCOUNTS, "business")
    assert len(txns) == 1
    assert txns[0].needs_review
    assert "REFUNDED" in txns[0].review_reason


def test_amend_can_repoint_a_split_to_another_account(book_path, book, rules):
    """Clearing an Imbalance plug means moving the amount, not just restating it."""
    from studio.bookkeeper.amend import Correction, SplitFix, apply
    txn_guid, splits = _booked(book_path, book, rules)
    fresh = Book(book_path)
    before_software = fresh.balance("Expenses:Software:Software (USD)")

    apply(book_path, [Correction(txn_guid, "repoint", [
        SplitFix(splits[1], "move it", account="Expenses:Bank Fees:Bank Fees (USD)"),
    ])], fresh, dry_run=False)

    after = Book(book_path)
    assert after.balance("Expenses:Software:Software (USD)") == before_software - Fraction(2000, 100)
    assert after.balance("Expenses:Bank Fees:Bank Fees (USD)") == Fraction(2000, 100)


def test_amend_can_add_a_missing_split(book_path, book, rules):
    """A fee omitted from the original entry has to be added, not restated."""
    from studio.bookkeeper.amend import Correction, NewSplit, SplitFix, apply
    txn_guid, splits = _booked(book_path, book, rules)
    fresh = Book(book_path)

    apply(book_path, [Correction(txn_guid, "add fee", fixes=[
        SplitFix(splits[1], "net of fee", value="19.45", quantity="19.45"),
    ], additions=[
        NewSplit("Expenses:Bank Fees:Bank Fees (USD)", "0.55", "0.55", "fee"),
    ])], fresh, dry_run=False)

    after = Book(book_path)
    assert after.balance("Expenses:Bank Fees:Bank Fees (USD)") == Fraction(55, 100)
    assert after.balance("Expenses:Software:Software (USD)") == Fraction(1945, 100)
    assert after.txn_count == fresh.txn_count


def test_amend_refuses_an_addition_that_unbalances(book_path, book, rules):
    from studio.bookkeeper.amend import Correction, NewSplit, apply
    txn_guid, _ = _booked(book_path, book, rules)
    before = open(book_path, "rb").read()
    fresh = Book(book_path)
    with pytest.raises(WriteRefused):
        apply(book_path, [Correction(txn_guid, "bad add", additions=[
            NewSplit("Expenses:Bank Fees:Bank Fees (USD)", "0.55", "0.55", "unmatched"),
        ])], fresh, dry_run=False)
    assert open(book_path, "rb").read() == before


# ------------------------------------------------------------- harvest

def _invoice(number, amount, day, currency="USD"):
    from studio.bookkeeper.sources.harvest import INCOME, RECEIVABLE
    txn = Txn(date=day, description="Invoice %s - Client" % number,
              source="harvest", source_id=number, counterparty="Client")
    txn.legs.append(Leg(RECEIVABLE, to_fraction(amount), currency))
    txn.legs.append(Leg(INCOME, -to_fraction(amount), currency))
    txn.balanced_by_construction = True
    return txn


def test_invoice_recognises_income_against_the_receivable(book, book_path, rules):
    """An invoice is income when issued, sitting in AR until it is paid."""
    result = run([_invoice("888", "1000.00", date(2026, 8, 31))], book, rules)
    assert result.counts["ready"] == 1

    commit(book_path, result.ready, book)
    after = Book(book_path)
    assert after.balance("Assets:Future Assets:Accounts Receivable:Accounts Receivable (USD)") \
        == Fraction(100000, 100)
    assert after.balance("Income:Client Income:Client Income (USD)") == Fraction(-100000, 100)


def test_family_template_on_the_leading_leg_still_dedupes(book, book_path, rules):
    """Harvest leads with a family name, not a resolved per-currency leaf.

    Resolution has to happen before the duplicate check or the signature never
    matches what is already booked, and every invoice is written twice.
    """
    commit(book_path, run([_invoice("888", "1000.00", date(2026, 8, 31))], book, rules).ready, book)
    again = run([_invoice("888", "1000.00", date(2026, 8, 31))], Book(book_path), rules)
    assert again.counts["ready"] == 0
    assert again.counts["duplicates"] == 1


def test_a_paid_invoice_is_still_income_in_its_own_quarter(book, rules):
    """State is ignored on purpose — recognition follows the issue date."""
    result = run([_invoice("887", "1000.00", date(2026, 7, 31))], book, rules)
    assert result.counts["ready"] == 1
    assert result.ready[0].date == date(2026, 7, 31)


# ------------------------------------------- tooling fixes, 2026-09-24

def test_add_rule_replace_rewrites_in_place_and_keeps_neighbours(tmp_path):
    import yaml
    from studio.bookkeeper.rulewriter import RuleExists, append_rule
    path = str(tmp_path / "rules.yaml")
    open(path, "w").write(
        'rules:\n  - match: "anthropic"\n    account: "Expenses:Software"\n'
        '    regex: true\n'
        '  # keep me\n  - match: "strand"\n    account: "Expenses:Books"\n\n'
        '# section\nfallbacks: []\n'
    )
    with pytest.raises(RuleExists):
        append_rule(path, "anthropic", "Expenses:Computer")
    out = append_rule(path, "anthropic", "Expenses:Computer", replace=True)
    assert "regex" in out                      # old block reported back
    text = open(path).read()
    parsed = yaml.safe_load(text)
    assert [r["match"] for r in parsed["rules"]] == ["anthropic", "strand"]
    assert parsed["rules"][0]["account"] == "Expenses:Computer"
    assert "regex" not in parsed["rules"][0]
    assert "# keep me" in text and "# section" in text


def test_check_rules_flags_a_rule_with_no_leaf(book, rules):
    from studio.bookkeeper.categorise import check_rules
    broken, partial = check_rules(rules, book)
    assert [b[1] for b in broken] == ["nowhere"]
    # Software has a USD leaf and a EUR-less parent: resolves for some only.
    assert any(p[1] == "anthropic" for p in partial)


def test_bbva_value_date_matches_an_existing_entry(book_path, book, rules):
    """A hand entry dated the value date is already in the book, not new."""
    rules.rules.insert(0, {"match": "mta", "account": "Expenses:Software"})
    commit(book_path, run([_spend(date(2026, 9, 3))], book, rules).ready, book)
    incoming = _spend(date(2026, 9, 1))
    incoming.alt_dates = [date(2026, 9, 3)]
    result = run([incoming], Book(book_path), rules)
    assert result.counts["duplicates"] == 1
    assert result.counts["possible_duplicates"] == 0


def test_acknowledged_possible_duplicate_is_not_listed_again(book_path, book, rules):
    rules.rules.insert(0, {"match": "mta", "account": "Expenses:Software"})
    commit(book_path, run([_spend(date(2026, 9, 1))], book, rules).ready, book)
    later = _spend(date(2026, 9, 2))
    later.source, later.source_id = "wise", "TX-1"
    first = run([later], Book(book_path), rules)
    assert first.counts["possible_duplicates"] == 1
    assert "UTC" in first.possible_duplicates[0].review_reason

    again = _spend(date(2026, 9, 2))
    again.source, again.source_id = "wise", "TX-1"
    second = run([again], Book(book_path), rules, acknowledged={"wise:TX-1"})
    assert second.counts["possible_duplicates"] == 0
    assert second.counts["duplicates"] == 1


def test_ack_file_round_trips(tmp_path):
    from studio.bookkeeper import ack
    path = str(tmp_path / "ack.yaml")
    assert ack.add(path, ["a", "b"]) == 2
    assert ack.add(path, ["b", "c"]) == 1
    assert ack.load(path) == {"a", "b", "c"}


def test_import_window_and_future_rows_in_csv_source(tmp_path):
    from studio.bookkeeper.sources import csv_source
    path = str(tmp_path / "up.csv")
    open(path, "w").write(
        "Date,Amount $,Current balance $\n"
        "2020-01-05,10.00,10.00\n"
        "2026-09-01,20.00,30.00\n"
        "2999-09-30,30.00,\n"
    )
    cm = csv_source.ColumnMap(date="Date", description="Amount $",
                              amount="Amount $", fixed_currency="USD",
                              require="Current balance $")
    txns = csv_source.parse(path, cm, "Assets:X", "upwork")
    assert [str(t.date) for t in txns] == ["2020-01-05", "2026-09-01"]


def test_csv_alt_date_is_captured(tmp_path):
    from studio.bookkeeper.sources import csv_source
    path = str(tmp_path / "b.csv")
    open(path, "w").write("Fecha,F.Valor,Concepto,Importe\n"
                          "2026-09-01,2026-09-03,x,-5.00\n")
    cm = csv_source.ColumnMap(date="Fecha", alt_date="F.Valor",
                              description="Concepto", amount="Importe",
                              fixed_currency="EUR")
    t = csv_source.parse(path, cm, "Assets:X", "bbva")[0]
    assert t.date == date(2026, 9, 1) and t.alt_dates == [date(2026, 9, 3)]


# ------------------------------------------------ Harvest tax split

def test_harvest_spanish_invoice_splits_iva_and_irpf():
    from studio.bookkeeper.sources.harvest import build_legs
    # subtotal 1000, IVA 21% = 210, IRPF -15% = -150, amount due 1060
    legs = build_legs(Fraction(1060), Fraction(210), Fraction(-150), "EUR")
    by = {l.account.split(":")[-1]: l.amount for l in legs}
    assert by == {"Accounts Receivable": 1060, "IRPF Retenido": 150,
                  "Client Income": -1000, "IVA Repercutido": -210}
    assert sum(l.amount for l in legs) == 0


def test_harvest_untaxed_invoice_keeps_two_legs():
    from studio.bookkeeper.sources.harvest import build_legs
    legs = build_legs(Fraction(500), Fraction(0), Fraction(0), "USD")
    assert [l.amount for l in legs] == [500, -500]


def test_harvest_iva_only_invoice_balances():
    from studio.bookkeeper.sources.harvest import build_legs
    legs = build_legs(Fraction(121), Fraction(21), Fraction(0), "EUR")
    assert sum(l.amount for l in legs) == 0 and len(legs) == 3


# ------------------------------------------------- Upwork mirror invoices

def _earnings(title, rows, currency="USD"):
    return [(day, title, to_fraction(amount), currency) for day, amount in rows]


UPWORK_ROWS = _earnings("Site maintenance (ongoing)", [
    (date(2026, 7, 3), "400.00"),
    (date(2026, 7, 10), "250.00"),
    (date(2026, 9, 25), "400.00"),
    (date(2026, 10, 2), "400.00"),
    (date(2026, 10, 9), "400.00"),
])
CONTRACTS = {"Acme Ltd": ["site maintenance"]}


def _client_invoice(number, amount, day, client="Acme Ltd", currency="USD"):
    txn = _invoice(number, amount, day, currency)
    txn.counterparty = client
    return txn


def test_mirror_invoice_is_skipped_not_booked():
    """The Upwork import already booked this income; the invoice is paperwork."""
    from studio.bookkeeper.sources.harvest import screen_upwork_mirrors
    inv = _client_invoice("886", "650.00", date(2026, 7, 31))
    kept, mirrors = screen_upwork_mirrors([inv], UPWORK_ROWS, CONTRACTS)
    assert kept == [] and mirrors[0][0] is inv


def test_mirror_prefers_the_run_nearest_the_issue_date():
    """Two runs sum to 800; the one ending 2 October is the invoice's."""
    from studio.bookkeeper.sources.harvest import find_run
    rows = [(d, g) for d, _, g, _ in UPWORK_ROWS]
    found = find_run(to_fraction("800.00"), date(2026, 9, 30), rows)
    assert found == (date(2026, 9, 25), date(2026, 10, 2), "gross")


def test_mirror_invoice_raised_net_of_the_fee_is_skipped():
    from studio.bookkeeper.sources.harvest import screen_upwork_mirrors
    inv = _client_invoice("875", "585.00", date(2026, 7, 31))  # 650 less 10%
    kept, mirrors = screen_upwork_mirrors([inv], UPWORK_ROWS, CONTRACTS)
    assert kept == [] and "net of fee" in mirrors[0][1]


def test_same_clients_direct_invoice_in_another_currency_still_books():
    """Skipping by client would drop this real income."""
    from studio.bookkeeper.sources.harvest import screen_upwork_mirrors
    inv = _client_invoice("895", "600.00", date(2026, 10, 3), currency="EUR")
    kept, mirrors = screen_upwork_mirrors([inv], UPWORK_ROWS, CONTRACTS)
    assert kept == [inv] and mirrors == [] and not inv.needs_review


def test_upwork_client_invoice_matching_no_run_is_held():
    from studio.bookkeeper.sources.harvest import screen_upwork_mirrors
    inv = _client_invoice("900", "123.45", date(2026, 9, 30))
    kept, mirrors = screen_upwork_mirrors([inv], UPWORK_ROWS, CONTRACTS)
    assert kept == [inv] and inv.needs_review


def test_unlisted_client_matching_an_upwork_run_is_held():
    """A new Upwork client is noticed before its invoice is double counted."""
    from studio.bookkeeper.sources.harvest import screen_upwork_mirrors
    inv = _client_invoice("901", "800.00", date(2026, 9, 30), client="New Co")
    kept, mirrors = screen_upwork_mirrors([inv], UPWORK_ROWS, CONTRACTS)
    assert kept == [inv] and inv.needs_review and "upwork_contracts" in inv.review_reason


def test_unrelated_invoice_passes_untouched():
    from studio.bookkeeper.sources.harvest import screen_upwork_mirrors
    inv = _client_invoice("902", "1234.00", date(2026, 9, 30), client="Other Co")
    kept, mirrors = screen_upwork_mirrors([inv], UPWORK_ROWS, CONTRACTS)
    assert kept == [inv] and not inv.needs_review


# ------------------------------- card payments in the merchant's currency

def _card(number, src, src_ccy, fee, tgt, tgt_ccy):
    return _row(**{
        "ID": "CARD_TRANSACTION-%d" % number, "Direction": "OUT",
        "Target name": "Anthropic",
        "Source amount (after fees)": src, "Source currency": src_ccy,
        "Source fee amount": fee, "Source fee currency": src_ccy,
        "Target amount (after fees)": tgt, "Target currency": tgt_ccy})


def _split_payment():
    """1,649.00 EUR, funded from a USD and a GBP balance."""
    return [_card(1, "1031.32", "USD", "2.99", "898.05", "EUR"),
            _card(1, "643.98", "GBP", "2.12", "750.95", "EUR")]


def _parse(rows):
    return wise.parse_rows(rows, WISE_ACCOUNTS, "business")


def test_split_card_payment_is_one_expense_in_the_merchants_currency(
        book_path, book, rules):
    result = run(_parse(_split_payment()), book, rules)
    assert result.counts["ready"] == 1

    commit(book_path, result.ready, book)
    after = Book(book_path)
    assert after.txn_count == 1
    assert after.balance("Expenses:Software:Software (EUR)") == 1649
    assert after.balance("Assets:Wise Business (USD)") == to_fraction("-1034.31")
    assert after.balance("Assets:Wise Business (GBP)") == to_fraction("-646.10")
    assert after.balance("Expenses:Bank Fees:Bank Fees (USD)") == to_fraction("2.99")
    assert after.balance("Expenses:Bank Fees:Bank Fees (GBP)") == to_fraction("2.12")
    # The trading legs mirror each currency's net movement.
    assert after.balance("Trading:CURRENCY:EUR") == -1649
    assert after.balance("Trading:CURRENCY:USD") == to_fraction("1031.32")
    assert after.balance("Trading:CURRENCY:GBP") == to_fraction("643.98")


def test_card_payment_from_one_balance_crosses_currency(book, rules):
    result = run(_parse([_card(2, "20.54", "USD", "0.06", "18.00", "EUR")]),
                 book, rules)
    txn, = result.ready
    assert txn.currency == "EUR"
    assert (txn.legs[-1].account, txn.legs[-1].amount) == (
        "Expenses:Software:Software (EUR)", 18)
    assert sum(value for _, value, _ in expand_legs(txn, book)) == 0


def test_split_with_one_balance_already_in_the_merchants_currency(book, rules):
    result = run(_parse([_card(3, "7.85", "EUR", "0.00", "7.85", "EUR"),
                         _card(3, "20.65", "USD", "0.06", "19.13", "EUR")]),
                 book, rules)
    txn, = result.ready
    assert txn.legs[-1].amount == to_fraction("26.98")
    assert sum(value for _, value, _ in expand_legs(txn, book)) == 0


def test_same_currency_card_payment_is_unchanged(book, rules):
    result = run(_parse([_card(4, "4.65", "USD", "0.01", "4.65", "USD")]),
                 book, rules)
    txn, = result.ready
    assert [(leg.amount, leg.currency) for leg in txn.legs] == [
        (to_fraction("-4.66"), "USD"), (to_fraction("0.01"), "USD"),
        (to_fraction("4.65"), "USD")]


def test_transfer_out_in_another_currency_is_left_as_it_was():
    row = _card(5, "2785.35", "USD", "8.60", "2566.67", "EUR")
    row["ID"] = "TRANSFER-5"
    txn, = _parse([row])
    assert txn.currency == "USD"


def test_no_leaf_in_the_merchants_currency_is_held(book, rules):
    result = run(_parse([_card(6, "18.12", "USD", "0.06", "385.00", "CZK")]),
                 book, rules)
    assert result.counts["review"] == 1
    assert "exists for CZK" in result.review[0].review_reason


def test_split_payment_already_booked_is_a_duplicate(book_path, book, rules):
    commit(book_path, run(_parse(_split_payment()), book, rules).ready, book)
    again = run(_parse(_split_payment()), Book(book_path), rules)
    assert again.counts["duplicates"] == 1
    assert again.counts["ready"] == 0


@pytest.mark.parametrize("booked", [0, 1])
def test_split_payment_partly_booked_is_held(book_path, book, rules, booked):
    """Whichever half is in the book, neither drop the other nor book it twice."""
    half = _parse([_split_payment()[booked]])
    commit(book_path, run(half, book, rules).ready, book)
    result = run(_parse(_split_payment()), Book(book_path), rules)
    assert result.counts["ready"] == result.counts["duplicates"] == 0
    assert result.counts["possible_duplicates"] == 0
    assert result.counts["part_booked"] == 1
    sheet = review_sheet(result)
    assert "-1034.31 USD; -646.10 GBP" in sheet
    missing = ["-646.10 GBP", "-1034.31 USD"][booked]
    assert "| Not in the book: %s |" % missing in sheet
    assert "## Partly booked" in sheet and "`journal`" in sheet
    assert "## Possible duplicates" not in sheet


@pytest.fixture
def cli(tmp_path, book_path, monkeypatch):
    """Run the real command against the test book, rules and acknowledged list."""
    import csv
    import yaml
    from studio.bookkeeper import cli as module
    monkeypatch.setattr(module, "_load_env", lambda: None)
    monkeypatch.setattr(module.wise, "account_map", lambda rules: WISE_ACCOUNTS)
    monkeypatch.setenv("BOOKKEEPER_ACK", str(tmp_path / "ack.yaml"))
    rules_path = tmp_path / "rules.yaml"
    rules_path.write_text(yaml.safe_dump({"rules": [
        {"match": "anthropic", "account": "Expenses:Software"}]}))

    def call(*args, rows=None):
        args = list(args) + ["--book", book_path, "--rules", str(rules_path)]
        if rows is not None:
            path = tmp_path / "wise.csv"
            with open(path, "w", newline="") as fh:
                writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
            args = ["import", "--source", "wise-csv", "--profile", "business",
                    "--file", str(path)] + args
        assert module.main(args) == 0
    return call


def test_acknowledging_duplicates_leaves_a_partly_booked_payment_held(
        tmp_path, book_path, book, rules, cli, capsys):
    """Once acknowledged, its missing balance would never be booked."""
    from studio.bookkeeper import ack
    ordinary = _card(9, "4.65", "USD", "0.01", "4.65", "USD")
    commit(book_path, run(_parse([_split_payment()[0], ordinary]), book,
                          rules).ready, book)
    rows = _split_payment() + [
        dict(ordinary, **{"Finished on": "2026-09-02 01:00:00"})]

    cli("--acknowledge-duplicates", rows=rows)
    key, = ack.load(str(tmp_path / "ack.yaml"))
    assert "CARD_TRANSACTION-9" in key

    capsys.readouterr()
    cli(rows=rows)
    assert "possible duplicates: 0 | partly booked: 1 | already in book: 1" \
        in capsys.readouterr().out


def test_journal_entry_for_the_missing_balance_settles_the_payment(
        book_path, book, rules, cli, capsys):
    """What the review sheet tells the user to do has to work."""
    commit(book_path, run(_parse(_split_payment()[:1]), book, rules).ready, book)
    cli("journal", "--date", "2026-09-01", "--description", "Anthropic",
        "--leg", "Assets:Wise Business (GBP)|-646.10|GBP",
        "--leg", "Expenses:Bank Fees|2.12|GBP",
        "--leg", "Expenses:Software|750.95|EUR|643.98", "--commit")
    after = Book(book_path)
    assert after.balance("Expenses:Software:Software (EUR)") == 1649
    assert after.balance("Assets:Wise Business (GBP)") == to_fraction("-646.10")
    capsys.readouterr()
    cli(rows=_split_payment())
    assert "partly booked: 0 | already in book: 1" in capsys.readouterr().out


def test_split_payment_partly_booked_on_another_day_is_not_a_possible_duplicate(
        book_path, book, rules):
    commit(book_path, run(_parse(_split_payment()[:1]), book, rules).ready, book)
    later = [dict(row, **{"Finished on": "2026-09-02 01:00:00"})
             for row in _split_payment()]
    result = run(_parse(later), Book(book_path), rules)
    assert result.possible_duplicates == []
    txn, = result.part_booked
    assert txn.review_reason == (
        "Not in the book: -646.10 GBP. "
        "-1034.31 USD may already be booked, on 2026-09-01")


@pytest.mark.parametrize("tolerance", [3, 0])
def test_split_payment_with_one_balance_a_day_off_names_that_day(
        book_path, book, rules, tolerance):
    """Called missing, it would be entered again and booked twice."""
    usd, gbp = _split_payment()
    gbp["Finished on"] = "2026-09-02 01:00:00"
    commit(book_path, run(_parse([usd]) + _parse([gbp]), book, rules).ready, book)
    result = run(_parse(_split_payment()), Book(book_path), rules,
                 date_tolerance=tolerance)
    txn, = result.part_booked
    assert txn.review_reason == "-646.10 GBP may already be booked, on 2026-09-02"


@pytest.mark.parametrize("booked", [0, 1])
def test_date_tolerance_zero_does_not_release_a_partly_booked_payment(
        book_path, book, rules, booked):
    """The flag covers the whole run: meant for one line, it must not write
    another payment whole when one of its balances is already in the book."""
    commit(book_path, run(_parse([_split_payment()[booked]]), book, rules).ready, book)
    later = [dict(row, **{"Finished on": "2026-09-02 01:00:00"})
             for row in _split_payment()]
    result = run(_parse(later), Book(book_path), rules, date_tolerance=0)
    assert result.counts["ready"] == 0
    assert result.counts["part_booked"] == 1


def test_date_tolerance_zero_still_releases_a_split_payment_not_in_the_book(
        book_path, book, rules):
    """Both balances match another day's payment, so nothing is half booked."""
    commit(book_path, run(_parse(_split_payment()), book, rules).ready, book)
    later = [dict(row, **{"Finished on": "2026-09-02 01:00:00"})
             for row in _split_payment()]
    result = run(_parse(later), Book(book_path), rules, date_tolerance=0)
    assert result.counts["ready"] == 1


def test_a_partly_booked_lookalike_is_settled_by_journalling_every_balance(
        book_path, book, rules, cli):
    """The booked amount belongs to another payment: the sheet says enter both."""
    commit(book_path, run(_parse(_split_payment()[:1]), book, rules).ready, book)
    cli("journal", "--date", "2026-09-02", "--description", "Anthropic",
        "--leg", "Assets:Wise Business (USD)|-1034.31|USD",
        "--leg", "Expenses:Bank Fees|2.99|USD",
        "--leg", "Expenses:Software|898.05|EUR|1031.32",
        "--date-tolerance", "0", "--commit")
    cli("journal", "--date", "2026-09-02", "--description", "Anthropic",
        "--leg", "Assets:Wise Business (GBP)|-646.10|GBP",
        "--leg", "Expenses:Bank Fees|2.12|GBP",
        "--leg", "Expenses:Software|750.95|EUR|643.98", "--commit")
    later = [dict(row, **{"Finished on": "2026-09-02 01:00:00"})
             for row in _split_payment()]
    result = run(_parse(later), Book(book_path), rules)
    assert result.counts["duplicates"] == 1


def test_split_payment_near_a_booked_one_is_held(book_path, book, rules):
    commit(book_path, run(_parse(_split_payment()), book, rules).ready, book)
    later = _split_payment()
    for row in later:
        row["Finished on"] = "2026-09-02 01:00:00"
    result = run(_parse(later), Book(book_path), rules)
    assert result.counts["possible_duplicates"] == 1


def test_rule_currency_is_the_merchants(book):
    scoped = Rules({"rules": [{"match": "anthropic", "currency": "EUR",
                               "account": "Expenses:Software"}]})
    assert run(_parse(_split_payment()), book, scoped).counts["ready"] == 1


def test_fallback_limit_counts_every_balance(book):
    """1.00 from the first balance must not wave a 751.95 purchase through."""
    limited = Rules({"fallbacks": [{"when": {"max_amount": 50}, "confident": True,
                                    "account": "Expenses:Software"}]})
    rows = [_card(7, "1.00", "EUR", "0.00", "1.00", "EUR"),
            _card(7, "643.98", "GBP", "2.12", "750.95", "EUR")]
    assert run(_parse(rows), book, limited).counts["review"] == 1


def test_payment_part_paid_from_an_unmapped_balance_is_held(book, rules):
    rows = [_card(8, "5.00", "EUR", "0.00", "5.00", "EUR"),
            _card(8, "10.00", "CHF", "0.03", "10.50", "EUR")]
    result = run(_parse(rows), book, rules)
    assert result.counts["review"] == 1
    assert "CHF" in result.review[0].review_reason
# ------------------------------- invoices already booked in another form

AR_USD = "Assets:Future Assets:Accounts Receivable:Accounts Receivable (USD)"
INCOME_USD = "Income:Client Income:Client Income (USD)"
DEPOSITS_USD = "Liabilities:Client Deposits:Client Deposits (USD)"
BANK_USD = "Assets:Wise Business (USD)"


def _hand_entry(book_path, day, desc, debit, credit, amount, num=""):
    """Write one two-leg entry, with a Num as GnuCash stores it."""
    txn = Txn(date=day, description=desc, source="journal")
    txn.legs = [Leg(debit, to_fraction(amount), "USD"),
                Leg(credit, -to_fraction(amount), "USD")]
    commit(book_path, [txn], Book(book_path))
    if num:
        with gzip.open(book_path, "rt", encoding="utf-8") as fh:
            head, tail = fh.read().rsplit("<trn:date-posted>", 1)
        with gzip.open(book_path, "wt", encoding="utf-8") as fh:
            fh.write("%s<trn:num>%s</trn:num>\n<trn:date-posted>%s" % (head, num, tail))


def _pull(book_path, rules, *invoices, **kw):
    return run(list(invoices), Book(book_path), rules, **kw).counts


@pytest.mark.parametrize("number", ["858", "RETAINER-2025-003"])
def test_invoice_booked_as_a_deposit_draw_is_held(book_path, rules, number):
    """The draw never touches the receivable, so only the number links them."""
    from studio.bookkeeper.pipeline import review_sheet
    _hand_entry(book_path, date(2025, 11, 28), "Acme Ltd", DEPOSITS_USD,
                INCOME_USD, "120.90", num=number)
    invoice = _client_invoice(number, "120.90", date(2025, 11, 5))
    result = run([invoice], Book(book_path), rules)
    assert result.counts["ready"] == 0
    assert result.counts["possible_duplicates"] == 1
    assert ("| invoice %s is already in the book on 2025-11-28 (Acme Ltd) |" % number
            in review_sheet(result))


def test_invoice_booked_on_a_distant_date_is_held(book_path, rules):
    _hand_entry(book_path, date(2026, 5, 4), "Invoice 880 - Acme Ltd", AR_USD,
                INCOME_USD, "500.00")
    counts = _pull(book_path, rules, _client_invoice("880", "500.00", date(2026, 5, 29)))
    assert counts["ready"] == 0 and counts["possible_duplicates"] == 1


def test_invoice_paid_into_deposits_is_held(book_path, rules):
    _hand_entry(book_path, date(2026, 2, 19), "Acme Ltd", BANK_USD, DEPOSITS_USD,
                "2340.00", num="869")
    counts = _pull(book_path, rules, _client_invoice("869", "2340.00", date(2026, 2, 10)))
    assert counts["ready"] == 0 and counts["possible_duplicates"] == 1


def test_income_booked_from_the_bank_net_of_its_fee_is_held(book_path, rules):
    """No invoice number here: the Num is the bank's own reference."""
    _hand_entry(book_path, date(2025, 12, 19), "From ACME LTD OR PARTNER", BANK_USD,
                INCOME_USD, "1468.89", num="TRANSFER-1000000001")

    def pull(**kw):
        return _pull(book_path, rules,
                     _client_invoice("862", "1475.00", date(2025, 12, 10)), **kw)
    assert pull()["possible_duplicates"] == 1
    assert pull(date_tolerance=0)["ready"] == 1      # the weaker match can be overruled


def test_date_tolerance_zero_does_not_release_a_number_match(book_path, rules):
    _hand_entry(book_path, date(2025, 11, 28), "Acme Ltd", DEPOSITS_USD,
                INCOME_USD, "120.90", num="858")
    counts = _pull(book_path, rules, _client_invoice("858", "120.90", date(2025, 11, 5)),
                   date_tolerance=0)
    assert counts["ready"] == 0


def test_a_payment_alone_does_not_hold_its_invoice(book_path, rules):
    """The receivable was cleared but never raised, so the invoice is still due."""
    _hand_entry(book_path, date(2026, 9, 20), "Acme Ltd - invoice 888", BANK_USD,
                AR_USD, "1000.00", num="888")
    counts = _pull(book_path, rules, _client_invoice("888", "1000.00", date(2026, 8, 31)))
    assert counts["ready"] == 1


def test_other_invoices_for_the_same_amount_still_book(book_path, rules):
    """A monthly fee repeats client and amount; round figures repeat across clients."""
    _hand_entry(book_path, date(2026, 8, 31), "Acme Ltd", AR_USD, INCOME_USD,
                "1000.00", num="888")
    _hand_entry(book_path, date(2026, 9, 5), "Different client", AR_USD, INCOME_USD,
                "700.00")
    counts = _pull(book_path, rules,
                   _client_invoice("891", "1000.00", date(2026, 9, 30)),
                   _client_invoice("892", "700.00", date(2026, 9, 30)))
    assert counts["ready"] == 2


def test_an_unnumbered_entry_answers_for_one_invoice_only(book_path, rules):
    _hand_entry(book_path, date(2026, 8, 15), "Acme Ltd", DEPOSITS_USD, INCOME_USD,
                "300.00")
    counts = _pull(book_path, rules,
                   _client_invoice("888", "300.00", date(2026, 8, 1)),
                   _client_invoice("889", "300.00", date(2026, 9, 1)))
    assert counts["possible_duplicates"] == 1 and counts["ready"] == 1


def test_invoice_numbers_are_read_from_num_and_description():
    from studio.bookkeeper.sources.harvest import invoice_numbers
    assert invoice_numbers("", "Acme - invoices 895 + 897") == {"895", "897"}
    assert invoice_numbers("", "Acme #860") == {"860"}
    assert invoice_numbers("RETAINER-2025-004", "Draw") == {"retainer-2025-004"}
    assert invoice_numbers("TRANSFER-1000000001", "From ACME") == set()
