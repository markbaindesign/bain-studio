"""Per-account cash flow projection: running balance per bank account from upcoming
bills and forecast income, with BBVA and Wise EUR deficits covered from Wise USD.

Shared by the daily Slack forecast (studio/scripts/account_forecast_report.py) and the
dashboard's Cashflow screen, so both always show the same numbers.
"""

from collections import defaultdict
from datetime import datetime

from income_forecast import BASE_TIERS

# upcoming_all `account` labels -> matching bank_balances name (substring match)
# Every billing_account value used in FINANCE_CONFIG_DIR/recurring-transactions.yaml
# must have an entry here, or its transactions fall through to "Unassigned (no account
# attributed)" in the Slack report instead of being forecast against a balance.
ACCOUNT_LABEL_MAP = {
    "BBVA EUR": "BBVA",
    "Wise Business (USD)": "Wise (Business):Wise Business (USD)",
    "Wise Business (GBP)": "Wise (Business):Wise Business (GBP)",
    "Wise Business (EUR)": "Wise (Business):Wise Business (EUR)",
    "Wise Main (USD)": "Wise (Personal):Wise Main (USD)",
    "Wise Main (GBP)": "Wise (Personal):Wise Main (GBP)",
}

# Accounts that draw on TRANSFER_SOURCE when they would go negative, sized to exactly
# cover the deficit on the day. BBVA is topped up by hand, so its transfer is a
# prediction of what Mark needs to move. Wise converts from USD by itself when a EUR
# charge exceeds the EUR balance, so an empty EUR balance is not a shortfall
# (docs/Finances/wise-currency-conversion.md).
# (target label, label on the source's row, label on the target's row)
TRANSFER_SOURCE = "Wise Business (USD)"
COVERED_FROM_SOURCE = (
    ("BBVA EUR", "Predicted transfer to BBVA", "Predicted transfer from Wise"),
    ("Wise Business (EUR)", "Auto-conversion to Wise EUR", "Auto-conversion from Wise USD"),
)
EPS = 0.01


def _bank_name(balances, label):
    match = ACCOUNT_LABEL_MAP.get(label)
    return next((n for n in balances if match and match in n), None)


def charge_note(txn):
    """What a EUR figure hides: the amount in its own currency, and a price change."""
    parts = []
    amount, currency = txn.get("source_amount"), txn.get("source_currency")
    if amount is not None and currency and currency != "EUR":
        parts.append(f"{currency} {amount:,.2f}")
    if txn.get("price_change_pct"):
        parts.append(f"price changed {txn['price_change_pct']:+d}%")
    return ", ".join(parts)


def build_forecast(data, window_end, income_tiers=None):
    """Income entries outside `income_tiers` are left out (None keeps every tier).
    Untiered income, e.g. hand-dated expected_income.yaml entries, always counts."""
    balances = {b["name"]: b["eur"] for b in data["bank_balances"] if b.get("liquid")}
    upcoming = [
        t for t in data.get("upcoming_all", [])
        if income_tiers is None or t.get("type") != "income"
        or t.get("tier") is None or t["tier"] in income_tiers
    ]

    # The snapshot omits accounts with a zero balance. Wise EUR normally sits at zero, and
    # without this its bills would drop out of the forecast as "unassigned".
    for txn in upcoming:
        match = ACCOUNT_LABEL_MAP.get(txn.get("account"))
        if match and not any(match in n for n in balances):
            balances[match if match == "BBVA" else f"Wise:{match}"] = 0.0

    by_account = defaultdict(list)
    unassigned = []
    for txn in upcoming:
        label = txn.get("account", "Unknown")
        if label == "Unknown":
            unassigned.append(txn)
            continue
        bank_name = _bank_name(balances, label)
        if not bank_name:
            unassigned.append(txn)
            continue
        by_account[bank_name].append(txn)

    # --- Cover BBVA and Wise EUR deficits from Wise Business (USD) ---
    source_name = _bank_name(balances, TRANSFER_SOURCE)
    for target, source_row, target_row in COVERED_FROM_SOURCE:
        target_name = _bank_name(balances, target)
        if not (target_name and source_name):
            continue
        running = balances[target_name]
        for t in sorted(by_account.get(target_name, []), key=lambda t: t["date"]):
            delta = t["amount"] if t.get("type") == "income" else -t["amount"]
            prospective = running + delta
            if prospective < -EPS:
                deficit = round(-prospective, 2)
                by_account[source_name].append({
                    "label": source_row,
                    "date": t["date"], "amount": deficit,
                    "type": "transfer", "_priority": 0,
                })
                by_account[target_name].append({
                    "label": target_row,
                    "date": t["date"], "amount": deficit,
                    "type": "income", "tier": "transfer", "_priority": 0,
                })
                running += deficit
            running += delta

    shortfalls = []
    tables = []
    for bank_name, txns in by_account.items():
        running = balances[bank_name]
        txns_sorted = sorted(txns, key=lambda t: (t["date"], t.get("_priority", 1)))
        short_name = bank_name.replace("Current Assets:", "")

        rows = []
        first_negative = None
        for t in txns_sorted:
            delta = t["amount"] if t.get("type") == "income" else -t["amount"]
            running += delta
            went_negative = running < -EPS and first_negative is None
            if went_negative:
                first_negative = (t["date"], t["label"], running)
            txn_date = datetime.strptime(t["date"], "%Y-%m-%d").date()
            if txn_date <= window_end:
                rows.append((t["date"], t["label"], t.get("tier") or t.get("type", ""), delta, running,
                             went_negative, charge_note(t)))

        if first_negative:
            shortfalls.append((short_name, *first_negative))
        if rows:
            tables.append((short_name, balances[bank_name], rows))

    return shortfalls, tables, unassigned
