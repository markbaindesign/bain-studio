"""Harvest adapter — raises invoices into the book.

Every other source here reads a bank feed: money that has already moved. This
one is different. It reads invoices, which is when income is *recognised*, and
that happens before the money arrives:

    issue    DR Accounts Receivable (CCY)   CR Income:Client Income (CCY)
    payment  DR Bank                        CR Accounts Receivable (CCY)

A Spanish invoice carries IVA and an IRPF retention, and is split (codex s.4):

    DR Accounts Receivable   amount due (total, net of the IRPF)
    DR IRPF Retenido         the retention
    CR Client Income         the pre-tax subtotal
    CR IVA Repercutido       the IVA

An invoice with no tax keeps the two-leg form.

The bank adapters book the second half. Without this one they clear receivables
that were never raised, which drives Accounts Receivable negative and leaves the
income unrecorded in the quarter it belongs to — exactly what happened to the
2026-08-31 client invoice, found when AR went to −1,000.00.

Both legs are known, so nothing here needs a categorisation rule.

Work billed through Upwork is the exception. The Upwork import books that
income week by week from the Hourly rows, and the Harvest invoice for the same
hours exists only so the gestora has a sales invoice behind each payment.
Booking it as well counts the income twice (invoice 896, corrected by hand on
2026-11-23). `screen_upwork_mirrors` takes those invoices out before the
pipeline sees them. It decides per invoice, never per client, because the same
clients also pay invoices straight to the bank. BSTD-900.
"""

import os
import re
import sys
from datetime import datetime
from fractions import Fraction
from typing import Dict, List, Optional, Tuple

from ..model import Leg, Txn, to_fraction

RECEIVABLE = "Assets:Future Assets:Accounts Receivable"
INCOME = "Income:Client Income"
IVA = "Liabilities:IVA Repercutido"
IRPF = "Assets:Future Assets:IRPF Retenido"


def _client():
    """The dashboard's Harvest client, which already knows the API shape."""
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    dashboard = os.path.join(here, "dashboard")
    if dashboard not in sys.path:
        sys.path.insert(0, dashboard)
    from harvest_client import HarvestClient  # noqa: E402

    token = os.environ.get("HARVEST_TOKEN")
    account = os.environ.get("HARVEST_ACCOUNT_ID")
    if not token or not account:
        raise SystemExit(
            "HARVEST_TOKEN and HARVEST_ACCOUNT_ID must be set in studio/.env"
        )
    return HarvestClient(token, account)


def build_legs(amount, tax, tax2, currency: str, receivable: str = RECEIVABLE,
               income: str = INCOME, iva: str = IVA, irpf: str = IRPF) -> List[Leg]:
    """The legs for one invoice, given its total and its two tax amounts.

    `tax2` is negative for a retention, so subtotal = amount - tax - tax2 holds
    whatever the signs. The receivable stays at `amount`, which is what the
    client actually owes and later pays.
    """
    if tax == 0 and tax2 == 0:
        return [Leg(receivable, amount, currency), Leg(income, -amount, currency)]
    subtotal = amount - tax - tax2
    legs = [Leg(receivable, amount, currency)]
    if tax2:
        legs.append(Leg(irpf, -tax2, currency))
    legs.append(Leg(income, -subtotal, currency))
    if tax:
        legs.append(Leg(iva, -tax, currency))
    return legs


def invoices(start: str, end: str, receivable: str = RECEIVABLE,
             income: str = INCOME) -> List[Txn]:
    """Every invoice issued in the range, as an income-recognition transaction.

    State is deliberately ignored. An invoice is income in the quarter it was
    *issued*, whether or not it has been paid — the accrual basis the tax-prep
    skill works on.
    """
    out: List[Txn] = []

    for inv in _client().get_invoices_in_range(start, end):
        issued = inv.get("issue_date")
        amount = to_fraction(inv.get("amount") or 0)
        currency = (inv.get("currency") or "").upper()
        if not issued or amount == 0 or not currency:
            continue

        number = str(inv.get("number") or "")
        client = inv.get("client") or ""

        txn = Txn(
            date=datetime.strptime(issued[:10], "%Y-%m-%d").date(),
            description="Invoice %s - %s" % (number, client) if number else client,
            source="harvest",
            source_id=number,
            reference="invoice %s" % number,
            counterparty=client,
        )
        # Receivable leads, so the dedupe signature keys on it — the same
        # account the bank adapters clear against.
        tax = to_fraction(inv.get("tax_amount") or 0)
        tax2 = to_fraction(inv.get("tax2_amount") or 0)
        txn.legs += build_legs(amount, tax, tax2, currency, receivable, income)
        if tax2 > 0:
            # A retention is negative. A positive second tax is something
            # else, and books as a debit to IRPF Retenido, which would be wrong.
            txn.needs_review = True
            txn.review_reason = "Second tax on the invoice is positive, not a retention"
        txn.balanced_by_construction = True
        out.append(txn)

    return out


# ------------------------------------- invoices already booked in another form

# An entry with no invoice number is matched on client and amount instead, this
# many days either side of the issue date.
UNNUMBERED_WINDOW = 60

# Income typed in from the bank line is short by the provider's charge (6.11 on
# a Wise USD receipt), so allow for one that was never split out.
MAX_BANK_FEE = 10

_NUMBER = r"#?[A-Za-z-]*\d[\w-]*"
_NAMED = re.compile(r"\binvoices?\s+(%s(?:\s*(?:\+|&|,|and)\s*%s)*)"
                    % (_NUMBER, _NUMBER), re.I)
_INVOICE_NUM = re.compile(r"\d{1,6}|[A-Za-z]+-\d{4}-\d+")
_COMMON_WORDS = {"from", "invoice", "deposit", "draw", "retainer", "project",
                 "payment"}


def invoice_numbers(num: str, description: str) -> set:
    """The invoice numbers a book entry carries, in its Num field or its text.

    The bank's own references (TRANSFER-1879313573) also land in Num, and are
    not invoice numbers.
    """
    found = {num.lower()} if _INVOICE_NUM.fullmatch(num) else set()
    for group in _NAMED.findall(description):
        found.update(n.lstrip("#").lower() for n in re.findall(_NUMBER, group))
    found.update(re.findall(r"#(\d+)", description))
    return found


def _words(text: str) -> set:
    return set(re.findall(r"[^\W\d_]{4,}", text.lower())) - _COMMON_WORDS


def find_booked(txn: Txn, entries, claimed: set,
                match_unnumbered: bool = True) -> Optional[str]:
    """Say where an invoice is already booked, or None if it is not.

    `entries` is `Book.sales_entries()`. The invoice number decides it when the
    entry has one, whatever the date, account or amount: a retainer draw is
    booked from Client Deposits weeks after the invoice, under its number.

    An entry with no number needs the client's name and the amount to agree.
    The amount alone is not enough, because round figures recur across
    clients. Each such entry answers for one invoice only; `claimed` records
    the ones used.
    """
    number = (txn.source_id or "").lower()
    unnumbered = []
    for index, entry in enumerate(entries):
        numbers = invoice_numbers(entry.num, entry.description)
        if number and number in numbers:
            return "invoice %s is already in the book on %s (%s)" % (
                txn.source_id, entry.date, entry.description)
        if not numbers and index not in claimed:
            unnumbered.append((index, entry))

    if not match_unnumbered:
        return None

    # The receivable is the total; the income and deposit legs are net of tax.
    wanted = {(abs(leg.amount), leg.currency) for leg in txn.legs
              if leg is txn.primary or leg.account.startswith(INCOME)}
    client = _words(txn.counterparty or "")
    due = txn.primary.amount
    hits = []
    for index, entry in unnumbered:
        gap = abs((entry.date - txn.date).days)
        if gap > UNNUMBERED_WINDOW or not client & _words(entry.description):
            continue
        short_by_fee = any(
            currency == txn.currency and 0 < due - amount <= MAX_BANK_FEE
            for amount, currency in entry.bank_income)
        if wanted & entry.amounts or short_by_fee:
            hits.append((gap, index, entry))
    if not hits:
        return None
    _, index, entry = min(hits, key=lambda hit: hit[:2])
    claimed.add(index)
    return ("same client and amount already in the book on %s (%s), with no "
            "invoice number" % (entry.date, entry.description))


# ------------------------------------------------------- Upwork mirror invoices

# Upwork's cut of each earning. Some mirror invoices were raised net of it
# (874 and 875, Q1 2026), so a match is tried at both figures.
UPWORK_FEE_RATE = Fraction(1, 10)

# How far the last Hourly row covered by an invoice may sit from its issue
# date. Upwork releases a week's earnings a few days after the quarter-end
# invoice (894 covers rows to 2 October; it was issued 30 September), and a
# contract can end weeks before the invoice is raised (874: last row 20
# February, issued 31 March).
RUN_ENDS_BEFORE = 60
RUN_ENDS_AFTER = 14


def _cents(value: Fraction) -> Fraction:
    return Fraction(round(value * 100), 100)


def find_run(amount: Fraction, issued, rows, fee_rate: Fraction = UPWORK_FEE_RATE):
    """A run of consecutive earnings from one contract that the invoice mirrors.

    `rows` are (date, gross) for one contract, oldest first. Returns
    (first date, last date, basis) where basis is "gross" or "net of fee", or
    None. The run must end within the window around the issue date.
    """
    # Try the run ending nearest the issue date first. Weekly earnings repeat,
    # so a run shifted by a week can sum to the same figure; the nearer one is
    # the one the invoice was raised for.
    ends = [i for i, row in enumerate(rows)
            if -RUN_ENDS_BEFORE <= (row[0] - issued).days <= RUN_ENDS_AFTER]
    ends.sort(key=lambda i: abs((rows[i][0] - issued).days))
    for end in ends:
        total = Fraction(0)
        for start in range(end, -1, -1):
            total += rows[start][1]
            if _cents(total) == amount:
                return rows[start][0], rows[end][0], "gross"
            # A net invoice is worked out from the hours, while each weekly row
            # was rounded to the cent on its own, so the two drift apart: the
            # nine rows behind 875 sum to 1,666.69, which less 10% is
            # 1,500.02, invoiced as 1,500.00. Allow a cent per row.
            if abs(total * (1 - fee_rate) - amount) <= Fraction(end - start + 1, 100):
                return rows[start][0], rows[end][0], "net of fee"
            if total * (1 - fee_rate) > amount + 1:
                break
    return None


def screen_upwork_mirrors(txns: List[Txn], earnings, contracts: Dict[str, List[str]],
                          fee_rate: Fraction = UPWORK_FEE_RATE
                          ) -> Tuple[List[Txn], List[Tuple[Txn, str]]]:
    """Take out the invoices that only mirror income the Upwork import booked.

    `earnings` is `Book.platform_earnings()`. `contracts` maps a Harvest client
    name to the Upwork contract titles billed for it (the rules file's
    `upwork_contracts:`).

    Per invoice, in the earnings' currency only:
      - client listed, amount matches a run of its contracts' earnings:
        a mirror. Returned in the second list, never booked.
      - client listed, no match: held for review. The hours may not be
        imported yet, or the invoice may be real income paid to the bank.
      - client not listed, amount matches some contract's run: held for
        review, so a new Upwork client is noticed before it is double counted.
    Anything else, including a listed client's invoice in another currency,
    passes through and books as income.
    """
    by_contract: Dict[str, List] = {}
    for day, title, gross, currency in earnings:
        by_contract.setdefault(title, []).append((day, gross, currency))
    listed = {client.lower(): [t.lower() for t in titles or []]
              for client, titles in (contracts or {}).items()}

    def runs_for(wanted, amount, issued, currency):
        for title, rows in sorted(by_contract.items()):
            if wanted is not None and not any(w in title.lower() for w in wanted):
                continue
            mine = [(d, g) for d, g, c in rows if c == currency]
            hit = find_run(amount, issued, mine, fee_rate)
            if hit:
                return title, hit
        return None

    currencies = {row[3] for row in earnings}
    kept: List[Txn] = []
    mirrors: List[Tuple[Txn, str]] = []
    for txn in txns:
        if txn.source != "harvest" or txn.currency not in currencies:
            kept.append(txn)
            continue
        amount, issued = txn.primary.amount, txn.date
        titles = listed.get((txn.counterparty or "").lower())
        if titles is not None:
            found = runs_for(titles, amount, issued, txn.currency)
            if found:
                title, (first, last, basis) = found
                mirrors.append((txn, "Upwork %r, %s to %s, %s"
                                % (title, first, last, basis)))
                continue
            txn.needs_review = True
            txn.review_reason = (
                "Upwork client, but the amount matches no run of its Hourly "
                "rows in the book. Import the Upwork report first; if it still "
                "does not match, it is direct income and books as is")
        else:
            found = runs_for(None, amount, issued, txn.currency)
            if found:
                txn.needs_review = True
                txn.review_reason = (
                    "Amount matches Upwork %r. If this invoice mirrors it, list "
                    "the client under upwork_contracts in the rules file"
                    % found[0])
        kept.append(txn)
    return kept, mirrors
