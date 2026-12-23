---
description: Forecast recurring bills from the ledger - dates from recurring-transactions.yaml, amounts from the latest actual charge
command: python3 studio/collectors/gnucash_collector.py
role: Finance
tags:
- utility
---

# Recurring Costs

`studio/dashboard/gnucash_parser.py` forecasts each recurring bill. The config says **when** it falls and which account pays; the GnuCash ledger says **how much**. The result goes into `upcoming`, which the collector writes to `accounts.json` as `upcoming_all`, next to the [income forecast](income-forecast.md).

## Config: `FINANCE_CONFIG_DIR/recurring-transactions.yaml`

It lives in Dropbox, not in this repo. Each entry under `recurring:` takes:

| Field | Meaning |
|---|---|
| `keyword` | Text to find in the bank description, any case |
| `expense_account` | Optional. Match on the last part of the GnuCash expense account instead of `keyword` |
| `label` | Name shown in the forecast |
| `type` | `fixed` |
| `billing_account` | Account that pays. It needs an entry in `ACCOUNT_LABEL_MAP` in `cashflow.py` |
| `cadence` | `monthly` (default) or `annual` |
| `day_of_month` | Day it is charged. 31 means the last day of a shorter month |
| `day_rule` | `last_working_day`, instead of `day_of_month`. Wins if both are there |
| `month_of_year` | Annual only, required |
| `dates` | Annual only. A list of dates for a vendor with several renewals, instead of the day and month above |

```yaml
recurring:
  - keyword: Social security
    label: "Social security"
    day_rule: last_working_day
    type: fixed
    billing_account: "BBVA EUR"

  - keyword: Registrar
    label: "Domain renewals"
    cadence: annual
    dates:
      - {day_of_month: 25, month_of_year: 1, label: "Domain renewal (January)"}
      - {day_of_month: 24, month_of_year: 8}
    type: fixed
    billing_account: "Wise Business (USD)"
```

Each item in `dates` takes a day (`day_of_month` or `day_rule`), `month_of_year` and an optional `label`. An entry the parser cannot place raises an error; it is never skipped.

A working day is Monday to Friday. Public holidays are not modelled.

An entry also takes:

| Field | Meaning |
|---|---|
| `also` | A list of other wordings of the same bill in the bank description. Add to it when a bank rewords a charge; replacing `keyword` loses the earlier charges |
| `for` | `business` (default) or `client`. A client's bill is forecast, since it still leaves the account, but is not a fixed cost |

Bills that have stopped move to a second list, `ended:`, with `keyword`, optional `also` and `expense_account`, `label` and `ended` (the date of the last charge). They are not forecast.

## One list, reviewed every week

This file is the only list of recurring bills. `overheads.yaml` used to itemise the same costs a second time for the fixed-cost total, and the two drifted apart: a subscription ran for a year on neither, and others sat on one only. `overheads.yaml` now holds the owner's draw, its account and the break-even buffer, and nothing else is read from it.

**Fixed costs** (`fixed_costs`, `fixed_cost_items` and so `breakeven_allin` in `accounts.json`) are worked out from this list and the book: a monthly bill at its latest amount, an annual one at a twelfth, the gestor's fee at a third. `for: client` bills are left out. A listed bill with no charge in the book is named in `bills_unmatched`.

**The list is kept right by reading, not by code.** Whether a charge is a known bill under a new name, a price rise, a new subscription or a one-off is plain to a reader and was brittle every time it was scripted. So the weekly [bookkeeper](bookkeeper.md) session ends with a review:

```bash
python3 studio/dashboard/recurring_review.py [--days 45]
```

It prints each listed bill with its latest charges and the account that paid, each ended bill with any charge after its end date, and recent expenses on neither list, each with the dates of earlier charges whose description starts with the same word. It decides nothing. Claude reads it, edits the list, and asks Mark only what the book cannot say: whose cost it is, and whether and how often it recurs. The steps are in the `bookkeeper` skill.

## Amounts

The amount is the latest actual billing period, never an average.

- **Monthly:** the latest complete month. A month with fewer charges than usual is not complete, so a bill that comes in two parts is not forecast from one.
- **Annual:** the charges within 20 days of the date, in the latest year that has any. With several `dates`, a charge counts towards the nearest one only. A date with no charge near it yet is left out until its first charge is in the ledger.

## Fields on each forecast bill

| Field | Meaning |
|---|---|
| `amount`, `currency` | Always EUR |
| `amount_basis` | The period the amount came from |
| `source_amount`, `source_currency` | What is really charged. Left out when one period mixes currencies |
| `price_change_pct` | Only when the amount is more than 10% from the mean of the three periods before it. The price has probably changed. It clears once the new price has been charged a few times |

The `/account-forecast` skill and the daily Slack forecast show the last three beside the EUR figure. `/api/cashflow` sends them as `note`.

## Tests

`studio/tests/test_gnucash_parser_bills.py`, which covers the fixed-cost total and the review as well.
