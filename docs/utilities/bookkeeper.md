---
tags: [utility, finance, gnucash, bookkeeping]
god: financial-review
command: python3 -m studio.bookkeeper
invoke: /bookkeeper
description: Catch the GnuCash books up from bank feeds — pulls Wise via API, imports CSV exports, dedupes, restores netted-out fees, and writes balanced transactions.
---

# Bookkeeper

Input: bank statements and API calls. Output: balanced books.

Replaces the manual loop of downloading a statement per account per currency, deduping by
eye, restoring the fee the provider nets out of every line, and typing it all into GnuCash.

See **ADR 015** for why this writes the book directly, and the **GnuCash Transaction
Playbook** (sections 3 and 4) for the accounting treatment it implements.

## Usage

```bash
python3 -m studio.bookkeeper statements [--commit]                 # file new downloads
python3 -m studio.bookkeeper tidy-statements [--commit]            # trash the ones replaced
python3 -m studio.bookkeeper accounts [--type EXPENSE,INCOME]      # what's in the book
python3 -m studio.bookkeeper check-rules [--verbose]               # every rule resolves to a real account?
python3 -m studio.bookkeeper pull   --source wise --from 2026-08-05
python3 -m studio.bookkeeper import --source wise-csv --file x.csv --profile business
python3 -m studio.bookkeeper add-rule --match "strand book" --account "Expenses:Books"
python3 -m studio.bookkeeper journal --date 2026-08-31 --description "Salary August 2026" \\
    --leg "Equity (\"Capital\"):Owner's Draw|2566.67|EUR" \\
    --leg "Liabilities:BD Owes Family|-2566.67|EUR"
python3 -m studio.bookkeeper pull   --source wise --from 2026-08-05 --commit
```

| Flag | Meaning |
|---|---|
| `--source` | `wise` (API), `wise-csv`, `harvest` (API), `bbva`, `upwork`, `stripe` (rare; not a feed to chase) |
| `--file` | CSV to import (required for every source but `wise`) |
| `--from` / `--to` | Date range. Windows an API pull, and filters the rows of an `import` file (a whole-history export is otherwise read in full) |
| `--profile` | `business` or `personal`; both if omitted. Warns when the other choice would match far more rows already in the book (see Wise profile below) |
| `--acknowledge-duplicates` | Record this run's possible duplicates as already in the book, so they stop being listed. Never records a partly booked payment |
| `--type` | `accounts`: filter by type, comma-separated |
| `--replace` | `add-rule`: overwrite an existing rule of the same scope |
| `--account` | Override the target account path |
| `--rules` | Rules file (defaults to `FINANCE_CONFIG_DIR/bookkeeper-rules.yaml`) |
| `--book` | Book path (defaults to `GNUCASH_FILE`) |
| `--out` | Write the review sheet to a file instead of stdout |
| `--date-tolerance` | Days either side to treat a same-amount entry as a possible duplicate (default 3; 0 = exact dates only, though a Harvest invoice whose number is in the book stays held) |
| `--allow-held` | `tidy-statements`: tidy although some lines are still held for a decision |
| `--commit` | Actually write, or move the files. **Dry run is the default.** |

## Statement files

Exports are downloaded to `~/Downloads` and left there. The tool does the filing, in two
steps either side of the import, so the last good set survives until the new one is booked:

1. `statements` moves the newest export per account into the working folder as
   `YYYY-MM-DD-{feed}.{ext}` and prints the matching `import` command. It names accounts
   with no new download, and reports a **GAP** when a new file starts after the last ended.
2. `tidy-statements` keeps the newest file per account and sends the ones it replaces to
   the system trash (`gio trash`), never deleting outright. It skips an account while any
   row the new file adds is unbooked, or held without `--allow-held`.

Files are identified by content, never by name: Wise calls both profiles' exports
`transaction-history (n).csv`. A Wise file is placed by the account holder named in it. A
BBVA file carries no account number, but there is only one BBVA account, so its layout is
enough. Anything else is left alone, as is an export in Downloads covering some other period.

Configured in the rules file, because the folder and the names are private:

```yaml
statements:
  folder: /path/to/Banking/transactions
  downloads: ~/Downloads        # optional, this is the default
  holders:
    business: "Acme Studio"
    personal: "Jane Example"
```

## Where rules stop and judgement starts

Measured over 377 real transactions across both Wise profiles:

| | merchants | share of volume |
|---|---|---|
| Seen 3+ times | 32 | **74.8%** |
| Seen twice | 12 | 6.4% |
| Seen once | 71 | **18.8%** |

Three quarters of volume is a few dozen recurring suppliers whose treatment never
changes. Rules own that outright: zero marginal cost, and the same merchant classifies
identically every quarter, which is what makes a re-run reproducible and a filing
defensible.

The long tail is different. Naming 71 one-off merchants in a rules file is the
brittleness the file should avoid, so it isn't done. Two mechanisms cover it instead:

- **`fallbacks:`** — conditional defaults scoped by currency, direction, date window,
  source account or amount, never by merchant. One entry replaces an enumeration.
- **the skill** — decides genuinely novel cases, then records the answer with
  `add-rule` so that merchant is settled from then on.

The rules file is therefore a **cache of decisions**, not a hand-maintained document.
Nobody writes rules by hand; the skill promotes them as they are confirmed.

## How it works

```
source adapter -> normalise -> dedupe -> resolve accounts -> categorise -> verify -> write
```

- **Adapters** (`sources/`) turn one provider's export into `Txn` objects. Wise has a
  dedicated adapter because its API and CSV share a format; everything else uses the
  generic `csv_source` driven by a `ColumnMap`, so a new bank is a dozen lines, not a
  module.
- **Dedupe** matches on date, account, amount and currency — deliberately not description,
  because banks reword the same transaction between exports. A same-amount entry within
  `--date-tolerance` days (default 3) is reported as a **possible duplicate** and held, not
  written: hand entries are routinely dated the day they were typed rather than the day the
  bank settled, and exact-date matching sails straight past those. Matching is one-to-one,
  so three identical fares in the book absorb at most three incoming rows.
- **Fees.** Providers report the amount *net* of their charge; the real movement is that
  figure plus the fee. A $1,000 inbound transfer with a $6.11 fee appears as $993.89 and is
  written as bank +993.89, charges +6.11, income −1,000.00.
- **Card payments in another currency.** The expense is in the merchant's currency, for the
  total the merchant charged, whichever Wise balances paid. Wise exports one row per balance
  with the same ID; they become one transaction. A 1,649.00 EUR purchase paid from USD and
  GBP is one 1,649.00 EUR expense, a USD and a GBP bank leg, and a Bank Fees split in each of
  those currencies. If only some of those balances are already in the book, the payment is
  held as [partly booked](#partly-booked-payments). Transfers out are not affected.
- **Account resolution.** The book keeps per-currency leaves
  (`Expenses:Bank Fees:Bank Fees (USD)`). Rules name a *family* and the currency picks the
  leaf. No leaf in the needed currency means the line is held, never posted to a mismatched
  one.
- **Trading accounts.** The book has them enabled, so a cross-currency transaction gets a
  trading leg per real leg. Without those GnuCash reports an imbalance.

## Safety

Four guarantees, all covered by `studio/tests/test_bookkeeper.py`:

1. Dry run by default; `--commit` is the only thing that writes.
2. A timestamped backup lands in `Backups/` before the file is touched.
3. Balances are predicted before the write and re-derived from disk after; a mismatch
   restores the backup.
4. A `.LCK` file (GnuCash has the book open) refuses the write outright — otherwise the app
   would overwrite it on its next save.

Anything unclassified is **held back**, not guessed. A wrong expense account still balances,
so it raises no error; it just distorts the next Modelo 303 quietly.

## Rules file

`$FINANCE_CONFIG_DIR/bookkeeper-rules.yaml` — outside this repo, because the merchant list
is personal spending data and this repo is public.

```yaml
rules:
  - match: "cloudways"                       # substring, case-insensitive
    account: "Expenses:Online Services:Hosting"
  - match: "example client"
    account: "Income:Client Income"
    direction: in                            # only when money comes in
  - match: "trader joe"                      # date- and currency-scoped
    account: "Assets:Future Assets:Money Owed To BD:Personal Debt:Alba USA"
    from: 2026-07-21
    currency: USD
  - match: "amazon"
    account: "Expenses:Computer"
    review: true                             # post, but always ask
    review_reason: "confirm business or personal"
```

Also accepts `regex: true`, `from:`/`to:` (date window), `currency:`, `account_contains:`
(scope to one bank account), a `csv_profiles:` block overriding a provisional column map,
and `wise_accounts:` for renamed accounts.

For a card payment, `currency:` and a fallback's `max_amount:` are about the purchase, in the
merchant's currency, not about the balance that paid. A purchase in a currency the target
account has no leaf for (CZK, say) is held until the leaf is created.

### Fallbacks

Tried in order, only when no named rule matches:

```yaml
fallbacks:
  - when:
      currency: USD
      direction: out
      from: 2026-07-21
      to: 2026-09-08
      account_contains: "Wise Business"
    account: "Assets:Future Assets:Money Owed To BD:Personal Debt:Alba USA"
    reason: "USD card spend on the business account during Alba's US trip"
    confident: true        # omit and it still classifies, but asks first
```

`when:` also accepts `max_amount:`, which is how the review threshold is set. Personal
spending from the personal Wise account books itself below 50 and is classified-but-flagged
above it — two fallbacks, the bounded one first.

The threshold exists because the risk is asymmetric. Personal spending mis-booked as a
business expense overstates the Modelo 303 deduction, which is the direction with
consequences; a business expense mis-booked as Personal Debt merely understates it. The
fallback errs the safe way, and real suppliers recur often enough to earn a named rule.

### Correcting a price

GnuCash writes a price into its database for **every** currency transfer made through the
transfer dialog. So a mis-keyed conversion leaves a mis-keyed *rate* behind as well, and
correcting the transaction does not correct the price — anything later reading rates from the
book then picks up a rate that never existed.

`amend.fix_price(book, price_guid, "219437/256667", reason)` replaces one value, with the
same backup-and-verify guarantees. It also asserts that no transaction count or balance moved,
since a price change must not touch either.

Worth checking after any conversion fix: a rate that sits well outside its neighbours in the
price database is the tell.

### Journal entries

Not everything has a bank line. The monthly owner's-draw accrual is the standing example:
it creates the liability that a later payment settles, and `Owner's Draw` is never touched
by a bank transaction at all (Codex §2).

```bash
python3 -m studio.bookkeeper journal --date 2026-08-31 --description "Salary August 2026" \\
    --leg "Equity (\"Capital\"):Owner's Draw|2566.67|EUR" \\
    --leg "Liabilities:BD Owes Family|-2566.67|EUR"
```

Legs are `Account path|amount|CCY` and must net to zero per currency; account paths resolve
to per-currency leaves like anywhere else. It runs through the same pipeline as an import,
so it inherits dedupe, verification and the backup.

A missing accrual shows up as `BD Owes Family` failing to return to zero after a settlement
— that is the check worth running each month.

### Adding a rule

```bash
python3 -m studio.bookkeeper add-rule --match "strand book" --account "Expenses:Books" \
    [--currency USD] [--direction out] [--from 2026-07-21] [--to 2026-09-08] [--note "why"]
```

Appends to the `rules:` block by text insertion, so the file's comments survive — a YAML
round-trip would strip them. Refuses a merchant that already has a rule of the same scope
unless `--replace` is given, which rewrites that rule in place and prints the old block
(keys the new call does not carry, such as `regex:`, are dropped). Refuses to save a file
it cannot parse back.

`check-rules` resolves every rule and fallback to a real leaf account and exits non-zero
if any resolves in no currency. The same check runs as a warning at the start of every
`pull` and `import`.

### Harvest invoices

`--source harvest` recognises income when an invoice is issued. With IVA and an IRPF
retention it books four legs (`Dr AR` amount due, `Dr IRPF Retenido`, `Cr Client Income`
pre-tax subtotal, `Cr IVA Repercutido`); with no tax, two. The subtotal is derived as
`amount - tax - tax2`, so it holds whatever signs Harvest reports. A positive second tax
is held for review rather than booked as a retention. Only EUR has `IVA Repercutido` and
`IRPF Retenido` leaves, so a taxed non-EUR invoice is held back until they exist.

**Invoices already booked in another form are held.** A retainer draw comes out of
`Client Deposits`, and a hand entry may carry a different date, so neither matches the
invoice on date and account. The Harvest import therefore also compares each invoice with
every entry that has an income leg, a `Client Deposits` leg or a debit to Accounts
Receivable, and lists it under possible duplicates when:

- the entry carries the invoice number, in its Num field or its description, whatever the
  date, account or amount. `--date-tolerance 0` does not release these; or
- the entry has no invoice number, shares a word of the client's name, is within 60 days
  of the issue date, and has the same amount (total or pre-tax). Income booked straight
  from the bank may be up to 10 short, for a transfer fee that was never split out.
  `--date-tolerance 0` releases these.

A payment that only clears a receivable never holds its invoice this way, even when it
names it: that invoice still has to be raised. An unnumbered entry that names neither the
invoice nor the client is not recognised, so put the invoice number in the Num field of a
hand entry. `--acknowledge-duplicates` stops the held ones being listed again.

### Upwork-billed work: the Upwork import records the income

Decided 2026-12-03 (BSTD-900). For work billed through Upwork, **the Upwork import is the
source of income**: each weekly `Hourly` row books to `Client Income`, and the paired
`Service Fee` row to `Expenses:Upwork Fees`. The Harvest invoice for the same hours is
paperwork. It exists so the gestora has a sales invoice behind each Upwork payment, and
it is never booked. Booking it as well counts the income twice. Invoice 896 did exactly
that and was reversed by hand.

`pull --source harvest` enforces this per invoice, not per client. The same clients also
pay invoices straight to the bank, and those are real income. An invoice is a mirror,
and is skipped and listed as `skipped ... mirrors Upwork ...`, when:

- its client is listed under `upwork_contracts:` in the rules file, with the Upwork
  contract titles billed for it, and
- it is in the currency of the Upwork earnings (USD), and
- its amount equals a run of consecutive `Hourly` earnings from those contracts already
  in the book, ending within 60 days before or 14 days after the issue date. The amount
  may be gross or net of Upwork's 10% fee. Net invoices were raised for Q1 2026, and they
  are allowed a cent of drift per weekly row. When two runs match, the one ending
  nearest the issue date is reported.

Two cases are held for review rather than guessed. One is a listed client's USD invoice
that matches no run, usually because the Upwork report for that period is not imported
yet. Import it and re-run. The other is an unlisted client's invoice that matches some
contract's run, which is a new Upwork client to add to `upwork_contracts:`.

```yaml
upwork_contracts:
  "Example Client Ltd":
    - "Ongoing WordPress maintenance"     # substring of the Upwork contract title
```

Add a client when its Upwork contract starts. Import the Upwork report before pulling
Harvest invoices for the same quarter, or every mirror invoice of that quarter is held.

### Possible duplicates

A same-amount match a few days off is held back for a human. Two things keep this from
being permanent noise:

- BBVA rows carry both `Fecha` and `F.Valor`; a book entry on either date counts as
  already booked.
- `--acknowledge-duplicates` writes the confirmed ones to `bookkeeper-acknowledged.yaml`
  beside the rules file (override with `BOOKKEEPER_ACK`), keyed by the bank transaction ID
  (or, where a bank gives none, date + account + amount + description). They are then
  counted as already in the book. It is deliberately not automatic for Wise: a one-day
  gap is flagged in the reason as typical of UTC vs local dates, but auto-suppressing it
  would absorb genuinely new identical fares.

### Partly booked payments

A card payment paid from several balances, with only some of them in the book, is listed
under its own heading, naming each balance to settle. `--acknowledge-duplicates`
never records one: the payment would count as already in the book and the missing balance
would never be booked. To settle it:

1. Where the sheet says a balance may already be booked on another day, look at that entry. If
   it is this payment, correct its date in GnuCash to the date on the sheet and do not enter it
   again. If it is a different payment, leave it and treat the balance as not in the book.
   `--date-tolerance 0` on an import does not release a partly booked payment: it covers the
   whole run, so it could book another one's balance twice.
2. Enter each balance not in the book with its own `journal` entry, on the date on the sheet. The first
   `--leg` must be the Wise account with the missing amount as listed (it includes the
   fee), because the next import matches on that leg. A leg in another currency takes a
   fourth field, its value in the first leg's currency:

```bash
python3 -m studio.bookkeeper journal --date 2026-09-01 --description "Example shop" \
    --leg "Assets:Wise Business (GBP)|-646.10|GBP" \
    --leg "Expenses:Bank Fees|2.12|GBP" \
    --leg "Expenses:Software|750.95|EUR|643.98"
```

Add `--commit` to write it. If `journal` holds the entry as a possible duplicate, go back
to step 1. Only when the nearby entry is a different payment, add `--date-tolerance 0` to that one
command: it writes only the entry you typed. The payment then counts as already in the book.

### Wise profile

The Wise history is booked under the Wise **Personal** accounts, which currently hold
business money, and the personal profile is treated as business (same rules as Wise
Business). A `wise-csv` import with `--profile business` therefore maps to accounts the
history is not under. The tool warns when the other choice matches far more rows already
in the book; when in doubt, omit `--profile` and let it infer per row.

## Status

| Source | Column map | Notes |
|---|---|---|
| Wise API | n/a | Balances only. Statements are **unavailable** on a personal token in the EU (BSTD-775, ruled out). Use `wise-csv` |
| Harvest API | n/a | Invoices, via the dashboard's `harvest_client.py`. Skips invoices that mirror Upwork income (see above) |
| Wise CSV | VERIFIED | Checked against real business and personal exports |
| BBVA | VERIFIED | .xlsx, sheet "Informe BBVA", headers row 5, dates dd/mm/yyyy from `Fecha` |
| Upwork | VERIFIED | Drops scheduled rows — future-dated, no running balance |
| Stripe | PROVISIONAL | Barely used, so not tracked as a feed and never counted against "books are current". Verify against a real export before `--commit` if a charge appears |

## Wise API: statements are not available

`balances` works. **Statement endpoints do not, and cannot.** They return 403 with
`x-2fa-approval-result: REJECTED`, because Wise does not support balance statements on a
personal API token in the EU/UK under PSD2.

This was investigated exhaustively under **BSTD-775** and recorded there as *"RULED OUT (do
not revisit)"*: three signature formats were tried (PKCS#1 v1.5, PSS, raw-digest), both
header cases, both profiles, and the public key was confirmed registered — Wise displays it.
**The signature is not the problem.** Do not go back to it.

Use `--source wise-csv` with a downloaded export; the parser is identical, so nothing else
changes. The long-term fix is Enable Banking (BSTD-775), not this endpoint.

Still open there: whether statement access can be enabled for a Spanish *business* account,
or whether it needs a Wise Platform partner credential.

## Invoices, and why they need their own source

Every other source reads a bank feed: money that has already moved. `harvest` reads
invoices, which is when income is *recognised*, and that happens first:

```
issue    DR Accounts Receivable (CCY)   CR Income:Client Income (CCY)
payment  DR Bank                        CR Accounts Receivable (CCY)
```

The bank adapters only ever book the second line. **A client payment arriving must clear a
receivable, never create income** — mapping one to Client Income counts the same revenue
twice and inflates the Modelo 303 base.

Both halves have to run, or Accounts Receivable drifts. A missing invoice drives it
negative, which is the signal to look: on 2026-09-08 it read −1,000.00, and Harvest showed
two invoices issued 2026-08-31 that had never been booked.

State is ignored deliberately — an invoice is income in the quarter it was *issued*,
whether or not it has been paid. That is the accrual basis the tax-prep skill works on.

```bash
python3 -m studio.bookkeeper pull --source harvest --from 2026-07-01 --to 2026-09-30
```

## The personal-to-business transition

Business spending is moving from the personal Wise account to the business one, starting
**2026-03-05** (first transaction on the business profile). During the overlap the same
merchant appears on both, which needs no special handling: both accounts are in the book,
so a business expense books as an expense whichever account paid it, via its named rule.

What differs is the leftovers. Personal spending out of an account that also holds business
money is a debt back to the business, so `Wise Main` has a fallback routing unmatched
outgoings to `Money Owed To BD:Personal Debt`. It is deliberately **not** `confident`:
while the transition runs, an unmatched merchant on that account is as likely to be a new
supplier as a shop, so it is classified and flagged rather than assumed. Promote the real
suppliers to named rules with `add-rule` as they appear.

The statement's profile is whatever `--profile` says, and that is trusted outright — a
transfer between the two profiles carries both names on the same row, so inferring from
either one books the money against the wrong account.

## Personal spending

`Equity ("Capital"):Owner's Draw` is **EUR only, by design** — it takes the monthly draw from
BBVA and nothing else. Card spending never belongs in it, in any currency.

Personal spending on a business card is a debt back to the business and books to
`Assets:Future Assets:Money Owed To BD:Personal Debt`, whose per-currency leaf the resolver
picks. A specific, bounded debt gets its own sub-account so the balance owed for that one
thing stays legible — Alba's 2026 US trip books to `Alba USA`, matched by date- and
currency-scoped rules sitting above the general ones (window `2026-07-21` to `2026-09-08`,
now closed).

Close a named debt's window when the event ends, or later spending of the same shape gets
misattributed to it.

The Aletheia Codex, section 2 ("Personal Spending on Business Accounts"), is authoritative
for this treatment; the rules file just implements it.

Known gap: `Income:Other Income` exists in EUR only, so USD/GBP cashback is held until the
leaves are created in GnuCash.
