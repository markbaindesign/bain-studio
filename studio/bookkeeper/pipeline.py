"""The pipeline: normalise, dedupe, categorise, report, commit."""

from collections import defaultdict
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Dict, List

from .book import Book
from .categorise import Rules, categorise, resolve_account
from .model import Txn
from .sources import harvest


@dataclass
class Result:
    ready: List[Txn] = field(default_factory=list)
    review: List[Txn] = field(default_factory=list)
    duplicates: List[Txn] = field(default_factory=list)
    unbalanced: List[Txn] = field(default_factory=list)
    possible_duplicates: List[Txn] = field(default_factory=list)

    @property
    def counts(self) -> Dict[str, int]:
        return {
            "ready": len(self.ready),
            "review": len(self.review),
            "duplicates": len(self.duplicates),
            "unbalanced": len(self.unbalanced),
            "possible_duplicates": len(self.possible_duplicates),
        }


def run(txns: List[Txn], book: Book, rules: Rules, date_tolerance: int = 3,
        acknowledged=None) -> Result:
    """Sort incoming transactions into ready / review / duplicate / unbalanced."""
    result = Result()
    claimed = set()
    claimed_sales = set()
    acknowledged = acknowledged or set()

    for txn in sorted(txns, key=lambda t: (t.date, t.description)):
        # Resolve every leg, the first included, BEFORE checking for a
        # duplicate. Bank adapters name a concrete account so this is a no-op
        # for them, but a source whose leading leg is a family template — the
        # Harvest one leads with Accounts Receivable — would otherwise carry an
        # unresolved path into the signature and never match what is already
        # booked.
        unresolved = []
        for leg in txn.legs:
            existing = book.account(leg.account)
            if existing is not None and existing.currency == leg.currency \
                    and not existing.has_children:
                continue
            resolved = resolve_account(book, leg.account, leg.currency)
            if resolved:
                leg.account = resolved
            elif existing is None:
                unresolved.append("%s (%s)" % (leg.account, leg.currency))

        if unresolved:
            txn.needs_review = True
            txn.review_reason = (
                "No account for %s — create it in GnuCash first" % ", ".join(unresolved)
            )
            result.review.append(txn)
            continue

        if book.contains(txn):
            result.duplicates.append(txn)
            continue

        # A near-match a human has already confirmed is not new. Checked before
        # the near-duplicate test so it stops being re-listed on every run.
        if txn.ack_key() in acknowledged:
            result.duplicates.append(txn)
            continue

        # An invoice may be in the book on another date or against another
        # account: a retainer draw comes out of Client Deposits and never
        # touches the receivable this leads with, so neither the signature nor
        # the near-duplicate test can see it. A date tolerance of 0 releases
        # only the matches made without an invoice number.
        if txn.source == "harvest":
            booked = harvest.find_booked(txn, book.sales_entries(), claimed_sales,
                                         match_unnumbered=date_tolerance > 0)
            if booked:
                txn.needs_review = True
                txn.review_reason = "Possible duplicate: " + booked
                result.possible_duplicates.append(txn)
                continue

        # Same amount, same account, a day or two apart. Almost always the same
        # transaction hand-entered on a different date — but N identical small
        # fares are genuinely ambiguous, so this is surfaced for a human rather
        # than silently written or silently dropped.
        near = book.near_duplicate(txn, date_tolerance, claimed)
        if near is not None:
            txn.needs_review = True
            shift = (near - txn.date).days
            txn.review_reason = (
                "Possible duplicate: same amount already in the book on %s (%+d days)"
                % (near, shift)
            )
            if txn.source == "wise" and abs(shift) == 1:
                # Wise stamps UTC; a hand entry carries the local date.
                txn.review_reason += " - one day off is typical of Wise UTC vs local dates"
            result.possible_duplicates.append(txn)
            continue

        categorise(txn, rules, book)

        if txn.needs_review:
            result.review.append(txn)
            continue

        if not txn.is_balanced():
            txn.review_reason = "Legs do not net to zero"
            result.unbalanced.append(txn)
            continue

        result.ready.append(txn)

    return result


def summarise(result: Result) -> Dict[str, Dict[str, float]]:
    """Net movement per account across the ready transactions."""
    totals: Dict[str, Dict[str, Fraction]] = defaultdict(lambda: defaultdict(Fraction))
    for txn in result.ready:
        for leg in txn.legs:
            totals[leg.account][leg.currency] += leg.amount
    return {
        account: {ccy: float(amount) for ccy, amount in by_ccy.items()}
        for account, by_ccy in totals.items()
    }


def review_sheet(result: Result) -> str:
    """A markdown sheet of everything a human needs to decide on."""
    lines = ["# Bookkeeper review", ""]
    counts = result.counts
    lines.append(
        "ready: %d | needs review: %d | possible duplicates: %d | "
        "already in book: %d | unbalanced: %d"
        % (counts["ready"], counts["review"], counts["possible_duplicates"],
           counts["duplicates"], counts["unbalanced"])
    )
    lines.append("")

    if result.possible_duplicates:
        lines += ["## Possible duplicates — held back", "",
                  "Same amount and account already in the book a few days either side, "
                  "or an invoice already booked on another date or account. "
                  "Usually the same transaction entered by hand on a different date. "
                  "Confirm each one. If it is already in the book, re-run with "
                  "`--acknowledge-duplicates` to stop it being listed again; if it "
                  "is genuinely new, re-run with `--date-tolerance 0` to write it "
                  "(an invoice whose number is in the book stays held).", "",
                  "| Date | Description | Amount | Already in book |",
                  "|---|---|---|---|"]
        for txn in result.possible_duplicates:
            leg = txn.primary
            already = txn.review_reason.replace("Possible duplicate: ", "").replace(
                "same amount already in the book on ", "").replace("|", "/")
            lines.append(
                "| %s | %s | %.2f %s | %s |"
                % (txn.date, txn.description.replace("|", "/"), float(leg.amount),
                   leg.currency, already)
            )
        lines.append("")

    if result.review:
        lines += ["## Needs a rule", "",
                  "Add a matching entry to the rules file, then re-run.", "",
                  "| Date | Description | Amount | Account | Why |",
                  "|---|---|---|---|---|"]
        for txn in result.review:
            leg = txn.primary
            lines.append(
                "| %s | %s | %.2f %s | %s | %s |"
                % (txn.date, txn.description.replace("|", "/"), float(leg.amount),
                   leg.currency, leg.account.split(":")[-1], txn.review_reason)
            )
        lines.append("")

    if result.unbalanced:
        lines += ["## Does not balance", "",
                  "| Date | Description | Legs |", "|---|---|---|"]
        for txn in result.unbalanced:
            legs = "; ".join(
                "%s %.2f %s" % (l.account.split(":")[-1], float(l.amount), l.currency)
                for l in txn.legs
            )
            lines.append("| %s | %s | %s |" % (txn.date, txn.description, legs))
        lines.append("")

    if result.ready:
        lines += ["## Ready to write", "",
                  "| Date | Description | Amount | Posting |", "|---|---|---|---|"]
        for txn in result.ready:
            leg = txn.primary
            contra = "; ".join(l.account for l in txn.legs[1:]) or "(none)"
            lines.append(
                "| %s | %s | %.2f %s | %s |"
                % (txn.date, txn.description.replace("|", "/"), float(leg.amount),
                   leg.currency, contra)
            )
        lines.append("")

    return "\n".join(lines)
