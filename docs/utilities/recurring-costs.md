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

`studio/tests/test_gnucash_parser_bills.py`
