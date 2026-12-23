"""Read side of the GnuCash book: accounts, existing transactions, dedupe.

Reads the gzipped XML book directly. The writer (writer.py) is the only thing
that modifies it, and only via an explicit --commit.
"""

import gzip
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime
from fractions import Fraction
from typing import Dict, List, Optional, Set, Tuple

NS = {
    "gnc": "http://www.gnucash.org/XML/gnc",
    "act": "http://www.gnucash.org/XML/act",
    "trn": "http://www.gnucash.org/XML/trn",
    "split": "http://www.gnucash.org/XML/split",
    "ts": "http://www.gnucash.org/XML/ts",
    "cmdty": "http://www.gnucash.org/XML/cmdty",
}

# Account types that represent real money and can therefore anchor an import.
BANKISH = {"BANK", "CASH", "CREDIT", "ASSET", "LIABILITY"}


@dataclass
class SalesEntry:
    """A booked transaction that recognises a sale or moves a client deposit."""

    date: date
    num: str
    description: str
    amounts: Set[Tuple]        # (absolute amount, currency) of each sales leg
    bank_income: Set[Tuple]    # income posted straight from a bank, same shape


@dataclass
class Account:
    guid: str
    name: str
    type: str
    currency: str
    parent: Optional[str]
    path: str = ""
    has_children: bool = False


class Book:
    """An in-memory view of the accounts and transaction signatures in a book."""

    def __init__(self, path: str):
        self.path = path
        self.accounts: Dict[str, Account] = {}
        self.by_path: Dict[str, Account] = {}
        self.by_path_lower: Dict[str, Account] = {}
        self.signatures: Set[Tuple] = set()
        # (account, amount, currency) -> [dates]. Lets us spot a transaction
        # that is already in the book under a slightly different date: a hand
        # entry is often dated the day it was typed, not the day the bank
        # settled it, and exact-date matching would re-post all of those.
        self.by_amount: Dict[Tuple, List] = {}
        self.txn_count = 0
        self._sales: Optional[List[SalesEntry]] = None
        self._load()

    # ------------------------------------------------------------------ load

    @staticmethod
    def _read_bytes(path: str) -> bytes:
        with open(path, "rb") as fh:
            magic = fh.read(2)
        opener = gzip.open if magic == b"\x1f\x8b" else open
        with opener(path, "rb") as fh:
            return fh.read()

    def _load(self):
        root = ET.fromstring(self._read_bytes(self.path))

        for el in root.iter("{%s}account" % NS["gnc"]):
            cur = el.find("act:commodity/cmdty:id", NS)
            parent = el.find("act:parent", NS)
            acc = Account(
                guid=el.find("act:id", NS).text,
                name=el.find("act:name", NS).text,
                type=el.find("act:type", NS).text,
                currency=cur.text if cur is not None else "",
                parent=parent.text if parent is not None else None,
            )
            self.accounts[acc.guid] = acc

        parents = set()
        for acc in self.accounts.values():
            if acc.parent:
                parents.add(acc.parent)

        for acc in self.accounts.values():
            acc.path = self._path_of(acc.guid)
            # Strip the synthetic root so callers use "Assets:Current Assets:..."
            visible = re.sub(r"^Root Account:", "", acc.path)
            acc.has_children = acc.guid in parents
            self.by_path[visible] = acc
            # Leaf names drift in case between currencies — this book has both
            # "BD Owes Family (USD)" and "BD owes Family (EUR)" — so a lookup
            # that is case-sensitive silently falls through to the placeholder
            # parent instead of the leaf.
            self.by_path_lower[visible.lower()] = acc

        for txn in root.iter("{%s}transaction" % NS["gnc"]):
            self.txn_count += 1
            posted = txn.find("trn:date-posted/ts:date", NS)
            if posted is None:
                continue
            day = datetime.strptime(posted.text[:10], "%Y-%m-%d").date()
            for split in txn.iter("{%s}split" % NS["trn"]):
                guid = split.find("split:account", NS).text
                acc = self.accounts.get(guid)
                if acc is None or acc.type not in BANKISH:
                    continue
                qty = Fraction(split.find("split:quantity", NS).text)
                visible = re.sub(r"^Root Account:", "", acc.path)
                self.signatures.add((day, visible, qty, acc.currency))
                self.by_amount.setdefault(
                    (visible, qty, acc.currency), []
                ).append(day)

    def _path_of(self, guid: str, depth: int = 0) -> str:
        acc = self.accounts[guid]
        if acc.parent is None or acc.parent not in self.accounts or depth > 20:
            return acc.name
        return self._path_of(acc.parent, depth + 1) + ":" + acc.name

    # --------------------------------------------------------------- queries

    def account(self, path: str) -> Optional[Account]:
        """Look up an account by its visible path (root stripped).

        Falls back to a case-insensitive match, because leaf names in this book
        are not consistently capitalised between currencies.
        """
        acc = self.by_path.get(path)
        if acc is None:
            acc = self.by_path_lower.get(path.lower())
        return acc

    def resolve(self, path: str) -> Account:
        acc = self.account(path)
        if acc is None:
            raise KeyError(
                "No such account in the book: %r. Create it in GnuCash first, "
                "or correct the mapping in the rules file." % path
            )
        return acc

    def trading_account(self, currency: str) -> Optional[Account]:
        return self.account("Trading:CURRENCY:%s" % currency)

    @property
    def uses_trading_accounts(self) -> bool:
        return any(a.type == "TRADING" for a in self.accounts.values())

    def balance(self, path: str) -> Fraction:
        """Current balance of one account, in its own currency."""
        acc = self.resolve(path)
        total = Fraction(0)
        root = ET.fromstring(self._read_bytes(self.path))
        for split in root.iter("{%s}split" % NS["trn"]):
            if split.find("split:account", NS).text == acc.guid:
                total += Fraction(split.find("split:quantity", NS).text)
        return total

    def platform_earnings(self, account_contains: str = "Funds Upwork"):
        """Every earning booked to income from a platform balance.

        Returns (date, description, gross, currency), oldest first: one row per
        transaction with a leg in an account whose path contains
        `account_contains` and a leg in an INCOME account. `gross` is the
        income leg, so it includes any platform fee booked in the same
        transaction. For Upwork the description is the contract title.
        """
        root = ET.fromstring(self._read_bytes(self.path))
        out = []
        for txn in root.iter("{%s}transaction" % NS["gnc"]):
            posted = txn.find("trn:date-posted/ts:date", NS)
            if posted is None:
                continue
            on_platform = False
            income = Fraction(0)
            currency = ""
            for split in txn.iter("{%s}split" % NS["trn"]):
                acc = self.accounts.get(split.find("split:account", NS).text)
                if acc is None:
                    continue
                if account_contains in acc.path:
                    on_platform = True
                elif acc.type == "INCOME":
                    income -= Fraction(split.find("split:quantity", NS).text)
                    currency = acc.currency
            if on_platform and income:
                desc = txn.find("trn:description", NS)
                out.append((
                    datetime.strptime(posted.text[:10], "%Y-%m-%d").date(),
                    (desc.text or "") if desc is not None else "",
                    income, currency,
                ))
        out.sort(key=lambda row: (row[0], row[1]))
        return out

    def sales_entries(self) -> List[SalesEntry]:
        """Every entry that could be an invoice already booked.

        That is one with an income leg, a Client Deposits leg, or a debit to
        Accounts Receivable. A payment that only clears a receivable is left
        out even when it names the invoice: it says the money arrived, not that
        the sale was booked. Upwork earnings are left out too; the Upwork
        screen compares invoices with those.
        """
        if self._sales is not None:
            return self._sales
        root = ET.fromstring(self._read_bytes(self.path))
        out: List[SalesEntry] = []
        for txn in root.iter("{%s}transaction" % NS["gnc"]):
            posted = txn.find("trn:date-posted/ts:date", NS)
            if posted is None:
                continue
            amounts, income = set(), set()
            has_bank = on_platform = False
            for split in txn.iter("{%s}split" % NS["trn"]):
                acc = self.accounts.get(split.find("split:account", NS).text)
                if acc is None:
                    continue
                qty = Fraction(split.find("split:quantity", NS).text)
                on_platform = on_platform or "Funds Upwork" in acc.path
                has_bank = has_bank or acc.type == "BANK"
                if acc.type == "INCOME":
                    income.add((abs(qty), acc.currency))
                elif ":Client Deposits" in acc.path or (
                        ":Accounts Receivable" in acc.path and qty > 0):
                    amounts.add((abs(qty), acc.currency))
            if on_platform or not (amounts or income):
                continue
            out.append(SalesEntry(
                date=datetime.strptime(posted.text[:10], "%Y-%m-%d").date(),
                num=(txn.findtext("trn:num", "", NS) or "").strip(),
                description=(txn.findtext("trn:description", "", NS) or "").strip(),
                amounts=amounts | income,
                bank_income=income if has_bank else set(),
            ))
        self._sales = out
        return out

    def contains(self, txn) -> bool:
        """True if a transaction with this signature is already in the book.

        A payment funded from several balances is only there if every one of
        them is: matching the first alone would drop the others unbooked.
        """
        found = self._legs_found(txn)
        return bool(found) and all(found)

    def contains_part(self, txn) -> bool:
        """True if some, but not all, of the balances that paid are booked."""
        found = self._legs_found(txn)
        return any(found) and not all(found)

    def missing_legs(self, txn, days: int = 3, claimed=None) -> list:
        """The bank legs with no entry in the book on any of their dates, each
        with the date of a same-amount entry within `days`, or None."""
        claimed = claimed if claimed is not None else set()
        return [(leg, self._near_leg(txn, leg, days, claimed))
                for leg, found in zip(txn.bank_legs, self._legs_found(txn))
                if not found]

    def _legs_found(self, txn) -> List[bool]:
        return [any(sig in self.signatures for sig in sigs)
                for sigs in txn.signatures()]

    def near_legs(self, txn, days: int = 3, claimed=None) -> list:
        """Per bank leg, the date of a book entry with the same amount within
        `days` of this one, or None.

        Hand-entered transactions are frequently dated a day or two off what the
        bank reports — the day they were typed rather than the day they settled.
        Those are real duplicates and exact-date matching sails straight past
        them, so they get surfaced rather than written.

        `claimed` is a set of (key, date) already attributed to another incoming
        transaction, so N identical amounts in the book can absorb at most N
        incoming rows rather than suppressing every one of them.
        """
        claimed = claimed if claimed is not None else set()
        return [self._near_leg(txn, leg, days, claimed) for leg in txn.bank_legs]

    def _near_leg(self, txn, leg, days: int, claimed: Set):
        key = (leg.account, leg.amount, leg.currency)
        mine = [txn.date] + list(txn.alt_dates)

        def gap(d):
            return min(abs((d - m).days) for m in mine)

        candidates = [
            d for d in self.by_amount.get(key, [])
            if (key, d) not in claimed and 0 < gap(d) <= days
        ]
        if not candidates:
            return None
        best = min(candidates, key=gap)
        claimed.add((key, best))
        return best


def default_book_path() -> str:
    """Resolve the book path from the environment, matching the dashboard."""
    for var in ("GNUCASH_FILE", "GNUCASH_PATH"):
        val = os.environ.get(var)
        if val and os.path.exists(val):
            return val
    gdir = os.environ.get("GNUCASH_DIR")
    if gdir:
        guess = os.path.join(gdir, "accounts.gnucash")
        if os.path.exists(guess):
            return guess
    raise SystemExit(
        "Cannot locate the GnuCash book. Set GNUCASH_FILE in studio/.env."
    )
