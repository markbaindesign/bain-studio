"""Normalised transaction model shared by every source adapter.

Every adapter converts its own export format into a list of `Txn`. Nothing
downstream (dedupe, categorise, write) knows or cares where a Txn came from.

Money is held as `Fraction` throughout — never float. GnuCash stores amounts as
exact rationals (`12345/100`) and a float round-trip is enough to put a
transaction a cent out and leave the book unbalanced.
"""

from dataclasses import dataclass, field
from datetime import date
from fractions import Fraction
from typing import Optional, List


CENTS = 100


def to_fraction(value) -> Fraction:
    """Parse a money value into an exact Fraction.

    Accepts str, int, float, Fraction or Decimal. Floats are routed through
    str() so that 4.65 becomes 465/100 rather than the binary approximation.
    """
    if isinstance(value, Fraction):
        return value
    if value is None or value == "":
        return Fraction(0)
    return Fraction(str(value).strip().replace(",", ""))


def as_gnc_numeric(value: Fraction, denom: int = CENTS) -> str:
    """Render a Fraction as GnuCash's ``numerator/denominator`` string."""
    scaled = value * denom
    if scaled.denominator != 1:
        # Round half-up to the smallest unit; a sub-cent residue can only come
        # from an FX calculation and must not silently unbalance the split.
        scaled = Fraction(int(scaled + Fraction(1, 2)) if scaled >= 0
                          else -int(-scaled + Fraction(1, 2)), 1)
    return "%d/%d" % (scaled.numerator, denom)


@dataclass
class Leg:
    """One side of a transaction: an amount landing in one account.

    `amount` is in `currency`, which is the currency of the account the leg
    posts to. Cross-currency transactions carry legs in different currencies;
    the writer adds the trading-account legs that make them balance.
    """

    account: str          # full colon-delimited account path
    amount: Fraction      # positive = into the account, negative = out
    currency: str

    # The same movement expressed in the *transaction's* currency. Only needed
    # when this leg's currency differs from the transaction's — a conversion,
    # or a card payment billed in another currency. The source adapter knows
    # both sides of such a transaction and sets this; everything else leaves it
    # None and the writer treats it as equal to `amount`.
    value: Optional[Fraction] = None

    def __post_init__(self):
        self.amount = to_fraction(self.amount)
        if self.value is not None:
            self.value = to_fraction(self.value)


@dataclass
class Txn:
    """A single normalised transaction, ready to categorise and write."""

    date: date
    description: str
    legs: List[Leg] = field(default_factory=list)

    # Provenance — used for dedupe and for the review sheet.
    source: str = ""              # "wise-api", "bbva-csv", ...
    source_id: str = ""           # the source's own unique id, where it has one
    reference: str = ""
    counterparty: str = ""

    # Other dates the bank gives this same movement — BBVA reports an operation
    # date and a value date, and a hand entry may carry either. Dedupe accepts
    # a match on any of them.
    alt_dates: List[date] = field(default_factory=list)

    # Set by the categoriser when it cannot decide on its own.
    needs_review: bool = False
    review_reason: str = ""

    # Set by an adapter that already knows both sides — a conversion between
    # two of your own balances, say — so the categoriser leaves it alone.
    balanced_by_construction: bool = False

    # Set when a conditional fallback classified this rather than a named rule,
    # so the review sheet can say which transactions were covered by a category
    # default rather than an explicit decision about this merchant.
    matched_fallback: str = ""

    # The currency the transaction is booked in, when that is not the currency
    # of the account that paid: a card purchase in EUR funded from USD.
    booked_in: str = ""

    # How many of the leading legs are bank accounts. More than one when a
    # single card payment was funded from several balances.
    bank_leg_count: int = 1

    @property
    def primary(self) -> Optional[Leg]:
        """The bank-account leg — the one whose account is already known."""
        return self.legs[0] if self.legs else None

    @property
    def currency(self) -> str:
        """Transaction currency: that of the originating bank leg, unless the
        adapter says the transaction was made in another one."""
        return self.booked_in or (self.primary.currency if self.primary else "")

    @property
    def bank_legs(self) -> List[Leg]:
        """Every leg on an account the money came from or went to."""
        return self.legs[:self.bank_leg_count]

    def value_of(self, leg: Leg) -> Fraction:
        """A leg's movement expressed in the transaction currency."""
        if leg.currency == self.currency or leg.value is None:
            return leg.amount
        return leg.value

    @property
    def bank_total(self) -> Fraction:
        """What moved across all the bank legs, in the transaction currency."""
        return sum((self.value_of(leg) for leg in self.bank_legs), Fraction(0))

    def signature(self):
        """Key used to recognise this transaction if it is already in the book.

        Deliberately excludes description: banks reword the same transaction
        between an export and a later re-export, but never the date, the
        account or the amount.
        """
        p = self.primary
        return (self.date, p.account, p.amount, p.currency) if p else None

    def signatures(self):
        """Per bank leg, its signature on the main and each alternative date."""
        return [
            [(d, leg.account, leg.amount, leg.currency)
             for d in [self.date] + list(self.alt_dates)]
            for leg in self.bank_legs
        ]

    def ack_key(self) -> str:
        """Stable identity for the acknowledged-not-new list.

        The bank's own transaction ID when the source has one; otherwise the
        fields that identify the line, since a bank that gives no ID gives
        nothing better to key on.
        """
        if self.source_id:
            return "%s:%s" % (self.source, self.source_id)
        p = self.primary
        return "%s:%s:%s:%s:%s" % (
            self.source, self.date, p.account if p else "",
            p.amount if p else "", self.description,
        )

    def is_balanced(self) -> bool:
        """True when every currency present nets to zero across the legs.

        Single-currency transactions must net to zero on their own. Cross-
        currency ones never will — the trading accounts do that job — so this
        only asserts the same-currency case.
        """
        by_ccy = {}
        for leg in self.legs:
            by_ccy.setdefault(leg.currency, Fraction(0))
            by_ccy[leg.currency] += leg.amount
        if len(by_ccy) > 1:
            return True
        return all(v == 0 for v in by_ccy.values())
