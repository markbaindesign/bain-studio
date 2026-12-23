---
name: account-forecast
description: "Per-account forecast of upcoming transactions with running balance and insufficient-funds flags. Run before scheduling payments."
allowed-tools: [Read, Write, Bash]
---

# Account Forecast

A ledger-level view, not a business one: for each bank account, what's about to come off it, in what order, and whether the balance goes negative before it recovers.

## Steps

### 0. Load business context

Read `/media/data/Dropbox/Work/Admin/Financial/Accounting/aletheia-codex.md` before anything else. It's the authoritative record of account topology and which obligations draw from which account.

### 1. Read the financial snapshot

Read `/media/data/Dropbox/Work/Admin/Financial/Accounting/accounts.json`. If more than 24 hours old, run `python3 studio/collectors/gnucash_collector.py` to refresh.

Key fields:
- `bank_balances` — current balance per account
- `upcoming_all` — every predicted transaction, each with `date`, `label`, `amount`, `type` (`fixed`, `tax`, `draw`, `income`, ...), and `account`. Income entries also carry a `tier`. `amount` is always EUR. `source_amount` and `source_currency`, when present, are what is really charged or paid. `price_change_pct`, when present, means a bill's latest charge is that far from its recent average.

### 1b. Check there is income — stop if there isn't

A cash flow forecast without income is wrong, not cautious. Income comes from `studio/dashboard/income_forecast.py` in five tiers:

| Tier | Source | Confidence |
|---|---|---|
| `receivable` | open items in GnuCash Accounts Receivable (invoices sent) | high |
| `unbilled` | Harvest billable hours not yet invoiced | high |
| `fixed` | `FINANCE_CONFIG_DIR/income.yaml` `recurring:` (same amount each period) | high |
| `predicted` | `income.yaml` `recurring:` (amount varies) | medium |
| `milestone` | `income.yaml` `milestones:` (agreed, not yet invoiced) | medium |

Untiered `income` entries come from hand-dated `expected_income.yaml` lines.

If `income_sources_missing` is non-empty (e.g. `harvest`), say which income is missing at the top of the output.

If `upcoming_all` has no `type: income` entries, do not present balances. Say so and point at `income.yaml` and Accounts Receivable.

### 2. Split unattributed transactions

Some recurring items in `upcoming_all` have `account: "Unknown"` — the source data doesn't yet say which account they draw from. Pull these into a separate "unassigned" list and call them out explicitly. Don't guess which account they belong to and don't fold them into any account's running balance — a wrong guess is worse than an honest gap.

### 3. Group and project, per account

Run the projection twice:
- **Base case:** receivable + unbilled + fixed income (and untiered) only. Shortfalls are judged on this.
- **With upside:** every tier. Reported as what happens if predicted income and milestones land.

For each named account (not "Unknown"):
- Start from its current balance (`bank_balances`).
- Sort its transactions from `upcoming_all` by date, ascending.
- Walk forward: income/inflow types add to the running balance, everything else subtracts.
- Record the running balance after each transaction.

### 4. Flag insufficient funds

Any point where an account's running balance goes negative is a flag. For each flagged account, report:
- The date it first goes negative
- The transaction that tips it over
- The shortfall amount (how far negative)
- Whether it recovers later in the window (and when)

### 5. Output

Lead with a one-line summary: which accounts (if any) run short in the base case, by when, and whether the upside covers it. This is the part that actually matters — put it first, not buried in tables.

Show the income tier in the Type column, so a reader can see what the balance depends on.

Then, per account, a table:

| Date | Label | Type | Amount | Running balance |
|---|---|---|---|---|

When `source_currency` is not EUR, show both in the Amount column, e.g. `€41.10 (USD 48.35)`. The running balance stays in EUR.

List each bill with a `price_change_pct` once, under the tables: its label, the change and the new amount. The forecast already uses the new figure.

Mark the row where balance goes negative clearly (e.g. `⚠ SHORTFALL`).

Close with the unassigned-transactions list from step 2, if any, so nothing silently falls through the cracks.

Be direct. If an account is going to run short, say so plainly and say when.
