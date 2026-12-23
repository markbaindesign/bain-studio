import calendar
import gzip
import xml.etree.ElementTree as ET
from fractions import Fraction
from collections import defaultdict, Counter
from datetime import date, timedelta
from pathlib import Path
import os

import income_forecast

def _finance_config_dir():
    value = os.getenv("FINANCE_CONFIG_DIR")
    if not value:
        raise RuntimeError("FINANCE_CONFIG_DIR must be set (see studio/.env) -- no hardcoded fallback")
    return Path(value)


def _finance_data_dir():
    """Generated data + docs (accounts.json, aletheia-codex.md) -- distinct from
    FINANCE_CONFIG_DIR, which holds only user-editable settings."""
    value = os.getenv("FINANCE_DATA_DIR")
    if not value:
        raise RuntimeError("FINANCE_DATA_DIR must be set (see studio/.env) -- no hardcoded fallback")
    return Path(value)


def _load_overheads():
    """(owner's draw, break-even buffer, account the draw leaves) from overheads.yaml.

    The fixed costs themselves are not read from here any more. That file itemised
    them by hand beside recurring-transactions.yaml, and the two lists drifted apart:
    a bill on one was missing from the other. _fixed_costs() now takes them from the
    one list of recurring bills and the amounts in the book."""
    import yaml
    oh_path = _finance_config_dir() / "overheads.yaml"
    if not oh_path.exists():
        raise RuntimeError(f"overheads.yaml not found at {oh_path} -- no hardcoded fallback")
    docs = list(yaml.safe_load_all(oh_path.read_text()))
    data = next((d for d in docs if isinstance(d, dict) and "owner_draw_monthly" in d), None)
    if data is None:
        raise RuntimeError(f"{oh_path}: owner_draw_monthly is missing")
    return (data["owner_draw_monthly"], data["breakeven_buffer"],
            data.get("owner_draw_account", "BBVA EUR"))


NS = {
    'gnc':   'http://www.gnucash.org/XML/gnc',
    'act':   'http://www.gnucash.org/XML/act',
    'trn':   'http://www.gnucash.org/XML/trn',
    'ts':    'http://www.gnucash.org/XML/ts',
    'split': 'http://www.gnucash.org/XML/split',
    'cmdty': 'http://www.gnucash.org/XML/cmdty',
}

# Named alternatives to a fixed day_of_month in recurring-transactions.yaml.
DAY_RULES = ('last_working_day',)


def _bill_dates(entry):
    """The date specs of one config entry: its `dates` list, or its own top-level fields
    as a list of one. `day_rule` wins over day_of_month when both are present."""
    keyword = entry['keyword']
    annual = entry.get('cadence', 'monthly') == 'annual'
    if 'dates' in entry and not annual:
        raise RuntimeError(f"{keyword}: dates requires cadence: annual")
    specs = entry.get('dates', [entry])
    if not specs:
        raise RuntimeError(f"{keyword}: dates is empty")
    dates = []
    for spec in specs:
        rule = spec.get('day_rule')
        if rule is not None and rule not in DAY_RULES:
            raise RuntimeError(f"{keyword}: unknown day_rule {rule!r}, expected one of {', '.join(DAY_RULES)}")
        if rule is None and 'day_of_month' not in spec:
            raise RuntimeError(f"{keyword}: needs day_of_month or day_rule")
        if annual and 'month_of_year' not in spec:
            raise RuntimeError(f"{keyword}: annual cadence requires month_of_year")
        dates.append({
            'day_of_month':  spec.get('day_of_month'),
            'day_rule':      rule,
            'month_of_year': spec.get('month_of_year'),
            'label':         spec.get('label', entry['label']),
        })
    return dates


BILL_FOR = ('business', 'client')


def _check_bill_words(entry):
    """`keyword` and each `also` must be a non-empty string. An empty one, or `also`
    written as a bare string, would match nearly every expense in the book."""
    keyword, also = entry.get('keyword'), entry.get('also', [])
    if not isinstance(keyword, str) or not keyword.strip():
        raise RuntimeError(f"recurring-transactions.yaml: an entry has no keyword ({entry.get('label')!r})")
    if not isinstance(also, list) or not all(isinstance(w, str) and w.strip() for w in also):
        raise RuntimeError(f"{keyword}: also must be a list of non-empty strings")


def _load_upcoming_patterns():
    """Recurring bill -> billing account map, edited as data, not code -- see
    FINANCE_CONFIG_DIR/recurring-transactions.yaml. No hardcoded fallback: billing-
    account moves (BBVA -> Wise etc.) must be reflected there, not silently guessed.

    Each entry's cadence is 'monthly' (default) or 'annual'. Annual entries need
    month_of_year in addition to the day -- a day alone isn't enough to place a
    once-a-year bill. Fields: docs/utilities/recurring-costs.md."""
    import yaml
    cfg_path = _finance_config_dir() / "recurring-transactions.yaml"
    if not cfg_path.exists():
        raise RuntimeError(f"recurring-transactions.yaml not found at {cfg_path} -- no hardcoded fallback")
    docs = list(yaml.safe_load_all(cfg_path.read_text()))
    data = next((d for d in docs if isinstance(d, dict) and "recurring" in d), {})
    for e in data["recurring"]:
        _check_bill_words(e)
        if e.get("for", "business") not in BILL_FOR:
            raise RuntimeError(f"{e['keyword']}: for must be one of {', '.join(BILL_FOR)}, not {e['for']!r}")
    return [{
        "keyword":         e["keyword"],
        "label":           e["label"],
        # Other wordings of the same bill. A bank that rewords a description adds one
        # here; replacing `keyword` would lose the charges made under the old wording.
        "also":            e.get("also", []),
        # business (the default) or client. A client's bill still leaves the account,
        # so it is forecast, but it is not one of the studio's fixed costs.
        "for":             e.get("for", "business"),
        # Match on the expense account instead of the bank description when given:
        # descriptions change with the bank's wording (Movistar became "Adeudo de
        # telefonica" in Sep 2026 and dropped out of the forecast), accounts don't.
        "expense_account": e.get("expense_account"),
        "type":            e["type"],
        "billing_account": e["billing_account"],
        "cadence":         e.get("cadence", "monthly"),
        "dates":           _bill_dates(e),
    } for e in data["recurring"]]


UPCOMING_PATTERNS = _load_upcoming_patterns()


def _to_eur(val, currency, usd_rate, gbp_rate):
    if currency == 'EUR':
        return val
    if currency == 'USD':
        return val * usd_rate
    if currency == 'GBP':
        return val * gbp_rate
    return val


def _get_path(acc_id, accounts, depth=0):
    if depth > 10 or acc_id not in accounts:
        return ''
    a = accounts[acc_id]
    parent = _get_path(a['parent'], accounts, depth + 1) if a['parent'] else ''
    return (parent + ':' + a['name']).lstrip(':')


def parse(filepath, usd_rate=0.92, gbp_rate=1.17, harvest_projects=None):
    """`harvest_projects` (HarvestClient.fetch_all()['projects']) adds unbilled hours to
    forecast income; without it `income_sources_missing` lists 'harvest'."""
    owner_draw, breakeven_buffer, draw_account = _load_overheads()

    opener = gzip.open if _is_gzip(filepath) else open
    with opener(filepath, 'rb') as f:
        raw = f.read()

    root = ET.fromstring(raw)
    book = root.find('gnc:book', NS)

    # --- Build account map ---
    accounts = {}
    for acc in book.findall('gnc:account', NS):
        aid   = acc.find('act:id', NS)
        aname = acc.find('act:name', NS)
        atype = acc.find('act:type', NS)
        apa   = acc.find('act:parent', NS)
        acmd  = acc.find('act:commodity', NS)
        cur   = None
        if acmd is not None:
            c = acmd.find('cmdty:id', NS)
            cur = c.text if c is not None else None
        if aid is not None:
            accounts[aid.text] = {
                'name':     aname.text if aname is not None else '?',
                'type':     atype.text if atype is not None else '?',
                'parent':   apa.text   if apa   is not None else None,
                'currency': cur,
                'path':     '',
            }

    for aid in accounts:
        accounts[aid]['path'] = _get_path(aid, accounts)

    # --- Parse transactions ---
    qty_balances = defaultdict(float)
    rows = []

    for txn_no, trn in enumerate(book.findall('gnc:transaction', NS)):
        date_el = trn.find('trn:date-posted/ts:date', NS)
        desc_el = trn.find('trn:description', NS)
        txn_date = date_el.text[:10] if date_el is not None else '1970-01-01'
        desc     = desc_el.text if desc_el is not None else ''

        for sp in trn.findall('trn:splits/trn:split', NS):
            ae   = sp.find('split:account', NS)
            ve   = sp.find('split:value', NS)
            qe   = sp.find('split:quantity', NS)
            aid2 = ae.text if ae is not None else None
            val  = float(Fraction(ve.text)) if ve is not None else 0.0
            qty  = float(Fraction(qe.text)) if qe is not None else 0.0

            if aid2 and aid2 in accounts:
                a2  = accounts[aid2]
                cur = a2['currency'] or 'EUR'
                eur = _to_eur(val, cur, usd_rate, gbp_rate)
                qty_balances[aid2] += qty
                rows.append({
                    'txn':  txn_no,   # rows of one transaction share it
                    'date': txn_date,
                    'desc': desc or '',
                    'path': a2['path'] or '',
                    'type': a2['type'] or '',
                    'cur':  cur,
                    'val':  val,
                    'qty':  qty,   # in the account's own currency; val is in the txn's
                    'eur':  eur,
                })

    # --- Current balances (all asset accounts, matching GnuCash total) ---
    balances = []
    total_eur = 0.0
    liquid_eur = 0.0
    for aid, a in sorted(accounts.items(), key=lambda x: x[1]['path']):
        if a['type'] not in ('BANK', 'CASH', 'ASSET'):
            continue
        if 'Root Account:Assets' not in a['path']:
            continue
        qty = qty_balances.get(aid, 0.0)
        if abs(qty) < 0.01:
            continue
        cur = a['currency'] or 'EUR'
        eur = _to_eur(qty, cur, usd_rate, gbp_rate)
        total_eur += eur
        is_liquid = 'Suspense' not in a['path'] and 'Future' not in a['path']
        if is_liquid:
            liquid_eur += eur
        name = a['path'].replace('Root Account:Assets:', '')
        balances.append({
            'name':     name,
            'balance':  round(qty, 2),
            'currency': cur,
            'eur':      round(eur, 2),
            'liquid':   is_liquid,
        })

    fixed_costs, fixed_cost_items, bills_unmatched = _fixed_costs(rows)
    breakeven_allin = round(fixed_costs + owner_draw + breakeven_buffer, 2)

    # --- Monthly P&L (2025 onwards) ---
    monthly_inc = defaultdict(float)
    monthly_exp = defaultdict(float)
    for r in rows:
        if r['date'] < '2025-01-01':
            continue
        m = r['date'][:7]
        if r['type'] == 'INCOME' and r['val'] < 0:
            monthly_inc[m] += abs(r['eur'])
        elif r['type'] == 'EXPENSE' and r['val'] > 0:
            monthly_exp[m] += r['eur']

    all_months = sorted(set(list(monthly_inc) + list(monthly_exp)))
    monthly_pl = []
    for m in all_months:
        inc = monthly_inc.get(m, 0.0)
        exp = monthly_exp.get(m, 0.0)
        monthly_pl.append({
            'month':     m,
            'income':    round(inc, 2),
            'expenses':  round(exp, 2),
            'draw':      owner_draw,
            'net':       round(inc - exp - owner_draw, 2),
        })

    # --- 2025 expense mix by top-level category ---
    cat_exp = defaultdict(float)
    for r in rows:
        if r['type'] != 'EXPENSE' or r['val'] <= 0:
            continue
        if r['date'] < '2025-01-01' or r['date'] >= '2026-01-01':
            continue
        parts = r['path'].replace('Root Account:Expenses:', '').split(':')
        cat_exp[parts[0]] += r['eur']

    # --- Upcoming expenses + forecast income (receivables, recurring, milestones) ---
    today = date.today()
    upcoming = _compute_upcoming(rows, today, owner_draw, draw_account)
    expected_income = _load_expected_income(today)
    forecast = income_forecast.forecast_income(
        rows, today, {'USD': usd_rate, 'GBP': gbp_rate},
        income_forecast.load_config(_finance_config_dir()),
        harvest_projects,
    )
    income_sources_missing = [] if harvest_projects is not None else ['harvest']
    upcoming = sorted(upcoming + expected_income + forecast, key=lambda x: x['date'])

    # --- Balance after 30 days of known bills (income entries offset, not add to, obligations) ---
    # Only base-case income (invoices sent, fixed recurring) offsets bills; predicted
    # income and milestones are upside, as in the account forecast.
    due_30d    = sum(u['amount'] for u in upcoming if u.get('days', 999) <= 30 and u.get('type') != 'income')
    income_30d = sum(u['amount'] for u in upcoming if u.get('days', 999) <= 30 and income_forecast.is_base(u))
    balance_after_30d = round(liquid_eur - due_30d + income_30d, 2)

    # --- BBVA-specific forecast — the account Spanish DDs actually draw from ---
    bbva_balance = next((b['eur'] for b in balances if 'BBVA' in b['name']), 0.0)
    bbva_due_30d = sum(
        u['amount'] for u in upcoming
        if u.get('account') == 'BBVA EUR' and u.get('type') != 'income' and u.get('days', 999) <= 30
    )
    bbva_income_30d = sum(
        u['amount'] for u in upcoming
        if u.get('account') == 'BBVA EUR' and income_forecast.is_base(u) and u.get('days', 999) <= 30
    )
    bbva_balance_after_30d = round(bbva_balance - bbva_due_30d + bbva_income_30d, 2)
    bbva_forecast = {
        'balance':           round(bbva_balance, 2),
        'due_30d':           round(bbva_due_30d, 2),
        'income_30d':        round(bbva_income_30d, 2),
        'balance_after_30d': bbva_balance_after_30d,
        'shortfall':         bbva_balance_after_30d < 0,
    }

    # --- Last income entries for context ---
    income_rows = sorted(
        [r for r in rows if r['type'] == 'INCOME' and r['val'] < 0],
        key=lambda x: x['date'],
        reverse=True,
    )[:20]
    recent_income = [
        {'date': r['date'], 'desc': r['desc'], 'eur': round(abs(r['eur']), 2),
         'cur': r['cur'], 'amount': round(abs(r['val']), 2)}
        for r in income_rows
    ]

    return {
        'balances':          balances,
        'total_eur':         round(total_eur, 2),
        'liquid_eur':        round(liquid_eur, 2),
        'balance_after_30d': balance_after_30d,
        'income_30d':        round(income_30d, 2),
        'bbva_forecast':     bbva_forecast,
        'monthly_pl':        monthly_pl,
        'cat_exp':           dict(cat_exp),
        'upcoming':          upcoming,
        'expected_income':   expected_income,
        'income_forecast':   forecast,
        'income_sources_missing': income_sources_missing,
        'recent_income':     recent_income,
        'owner_draw':        owner_draw,
        'breakeven_allin': breakeven_allin,
        'fixed_costs':     fixed_costs,
        'fixed_cost_items': fixed_cost_items,
        'bills_unmatched': bills_unmatched,
        'transactions':    rows,
    }


def _quarter_start(d):
    return date(d.year, ((d.month - 1) // 3) * 3 + 1, 1)


def _bill_day(year, month, spec):
    """The date a bill falls on in a given month.

    Working day means Monday to Friday: public holidays are not modelled."""
    d = date(year, month, calendar.monthrange(year, month)[1])
    if spec['day_rule'] == 'last_working_day':
        return d - timedelta(days=max(0, d.weekday() - 4))
    return d.replace(day=min(spec['day_of_month'], d.day))


def _monthly_periods(matches):
    """[(month, charges)], oldest first, for COMPLETE months only.

    "Complete" means a month whose charge count matches the modal count across
    history. That stops a partially-billed current month from dragging the figure
    down -- Movistar bills twice a month, so a month showing only one charge so far
    is not representative."""
    months = defaultdict(list)
    for r in matches:
        months[r['date'][:7]].append(r)
    modal = Counter(len(charges) for charges in months.values()).most_common(1)[0][0]
    return [(m, months[m]) for m in sorted(months) if len(months[m]) >= modal]


def _annual_periods(matches, dates, window_days=20):
    """One [(year, charges)] list, oldest first, per annual date in `dates`.

    A charge counts towards the nearest date only, so a vendor's renewals are never
    counted twice, and towards none when it is over `window_days` from all of them:
    Namecheap renews on several dates and Harvest has an off-cycle add-on, and neither
    may turn one bill into a year of unrelated spend."""
    by_date = [defaultdict(list) for _ in dates]
    for r in matches:
        d = date.fromisoformat(r['date'])
        distance, i, year = min(
            (abs((d - _bill_day(y, spec['month_of_year'], spec)).days), i, y)
            for i, spec in enumerate(dates)
            for y in (d.year - 1, d.year, d.year + 1)
        )
        if distance <= window_days:
            by_date[i][year].append(r)
    return [sorted(years.items()) for years in by_date]


# A bill this far from its recent average has probably changed price.
PRICE_CHANGE_THRESHOLD = 0.10


def _forecast_amount(periods):
    """Amount fields for a bill: the most recent ACTUAL billing period, not an average.
    Averaging understated everything whose price had risen -- Autonomos forecast at
    380.12 against an actual 380.88, Movistar at 104.16 against 119.77.

    `amount` is EUR. source_amount/source_currency give what is really charged, and are
    left out when one period mixes currencies. price_change_pct appears only when the
    amount is over PRICE_CHANGE_THRESHOLD from the mean of the three periods before it;
    three rather than all, so the flag clears once the new price is the normal one."""
    name, charges = periods[-1]
    amount = sum(r['eur'] for r in charges)
    fields = {
        'amount':       round(amount, 2),
        'amount_basis': f"actual {name}" + (f" ({len(charges)} charges)" if len(charges) > 1 else ""),
        'currency':     'EUR',
    }
    currencies = {r['cur'] for r in charges}
    if len(currencies) == 1:
        # qty, not val: val is in the transaction's currency, which can differ.
        fields['source_amount'] = round(sum(r['qty'] for r in charges), 2)
        fields['source_currency'] = currencies.pop()
    earlier = [sum(r['eur'] for r in c) for _, c in periods[-4:-1]]
    if earlier:
        change = amount / (sum(earlier) / len(earlier)) - 1
        if abs(change) > PRICE_CHANGE_THRESHOLD:
            fields['price_change_pct'] = round(change * 100)
    return fields


# --- Mod 130 estimation -----------------------------------------------------
# Mod 130 is 20% of cumulative net business profit for the year to date, less the
# Mod 130 already paid for earlier quarters of the same year, less IRPF withheld at
# source by Spanish clients. Estimating it from the ledger beats averaging past
# payments, which spanned a 6x range (1,522 to 3,350) and produced a figure roughly
# double the most recent actual.
MOD130_RATE = 0.20

# Account-path fragments excluded from the profit base. "Pension UK" holds voluntary UK
# National Insurance contributions (State Pension gap-filling), not a pension plan: a
# personal cost, never a business expense, so it does not reduce quarterly profit.
MOD130_NON_DEDUCTIBLE = ('Pension',)


def _mod130_components(rows, year, upto):
    """Cumulative income, deductible expenses, Mod 130 already accrued, and IRPF
    retenido for `year`, up to and including `upto` (ISO date string)."""
    lo = f'{year}-01-01'
    income = expenses = accrued = irpf = 0.0
    for r in rows:
        if not (lo <= r['date'] <= upto):
            continue
        path = r.get('path', '')
        if r['type'] == 'INCOME':
            income += -r['eur']
        elif r['type'] == 'EXPENSE':
            if 'Mod. 130' in path:
                # A Mod 130 accrual dated January belongs to the PRIOR year's Q4
                # (filed 30 Jan), so only count March onward against this year.
                if int(r['date'][5:7]) >= 3:
                    accrued += r['eur']
            elif not any(frag in path for frag in MOD130_NON_DEDUCTIBLE):
                expenses += r['eur']
        elif 'IRPF Retenido' in path:
            irpf += r['eur']
    return income, expenses, accrued, irpf


def _estimate_mod130(rows, year, upto, correction=1.0):
    """Return (amount, detail dict). Floors at zero -- an overpaid year owes nothing."""
    inc, exp, accrued, irpf = _mod130_components(rows, year, upto)
    raw = max(0.0, (inc - exp) * MOD130_RATE - accrued - irpf)
    return raw * correction, {
        'income':        round(inc, 2),
        'expenses':      round(exp, 2),
        'net_profit':    round(inc - exp, 2),
        'already_paid':  round(accrued, 2),
        'irpf_retenido': round(irpf, 2),
        'uncorrected':   round(raw, 2),
        'correction':    round(correction, 4),
    }


def _mod130_correction(rows, confirmed_filings):
    """confirmed / estimated, averaged over every quarter the gestor has confirmed.

    Self-tightening: each quarter Mark logs in aletheia-codex.md section 8 adds a
    data point. Q2 2026 alone gives 553.00/629.38 = 0.879, i.e. the raw calculation
    runs ~14% high, most likely deductibility calls the ledger does not capture.
    """
    ratios = []
    for f in confirmed_filings:
        conf = f.get('mod130')
        if not conf:
            continue
        try:
            q = int(f['quarter'].split()[0][1:])
            year = int(f['quarter'].split()[1])
        except (KeyError, ValueError, IndexError):
            continue
        qend = date(year, q * 3, calendar.monthrange(year, q * 3)[1])
        est, _ = _estimate_mod130(rows, year, str(qend), 1.0)
        if est > 0:
            ratios.append(conf / est)
    return sum(ratios) / len(ratios) if ratios else 1.0


def _next_mod130_filing(today):
    """(quarter_end, filing_date) for the next Mod 130 still to be filed."""
    for y in (today.year, today.year + 1):
        for q in (1, 2, 3, 4):
            fm, fd = _QUARTER_DEADLINE[q]
            filing = date(y + (1 if q == 4 else 0), fm, fd)
            if filing >= today:
                return date(y, q * 3, calendar.monthrange(y, q * 3)[1]), filing
    return None, None


# The gestor invoices each quarter after it closes and the fee is debited from BBVA
# about two weeks later. Historic debits land 16-55 days after quarter end, with no
# fixed day; Xavier's Q3 2026 invoice (2 Oct) was debited 16 Oct, so the 16th of the
# month after quarter end is the forecast date.
GESTOR_CHARGE_DAY = 16


def _quarter_index(d):
    """Quarters as a running integer, so quarter arithmetic is plain addition."""
    return d.year * 4 + (d.month - 1) // 3


def _gestor_upcoming(exp_rows, today):
    """One gestor fee per quarter not yet paid, within the forecast window.

    A debit pays for the quarter before the one it falls in (14 Aug pays Q2), so the
    next unpaid quarter follows the last debit's. Previously the forecast added three
    months to the last debit, which put the Q3 2026 fee on 14 Nov instead of 16 Oct."""
    matches = [r for r in exp_rows if r['path'].endswith(':Gestor')]
    if not matches:
        return []
    last = max(matches, key=lambda r: r['date'])
    paid_q = _quarter_index(date.fromisoformat(last['date'])) - 1
    horizon = today + timedelta(days=income_forecast.HORIZON_DAYS)

    entries = []
    q = paid_q + 1
    while True:
        # First month after quarter q ends.
        y, qi = divmod(q + 1, 4)
        d = date(y, qi * 3 + 1, GESTOR_CHARGE_DAY)
        if d > horizon:
            return entries
        # Due but not yet in the books (import lag): still owed, so expect it tomorrow.
        d = max(d, today + timedelta(days=1))
        entries.append({
            'label':        'Gestor (Accountant)',
            'date':         str(d),
            'amount':       round(last['eur'], 2),
            'amount_basis': f"actual {last['date']}",
            'currency':     'EUR',
            'type':         'fixed',
            'account':      'BBVA EUR',
            'days':         (d - today).days,
            'quarter':      f"Q{q % 4 + 1} {q // 4}",
        })
        q += 1


def _expense_rows(rows):
    return [r for r in rows if r['type'] == 'EXPENSE' and r['val'] > 0 and r['date'] >= '2025-01-01']


def _bill_matches(pattern, exp_rows):
    """The charges in the book that belong to one listed bill."""
    if pattern['expense_account']:
        return [r for r in exp_rows if r['path'].endswith(':' + pattern['expense_account'])]
    words = [w.lower() for w in [pattern['keyword'], *pattern['also']]]
    return [r for r in exp_rows if any(w in r['desc'].lower() for w in words)]


def _fixed_costs(rows):
    """(monthly total in EUR, the items behind it, labels of listed bills with no charge).

    Each bill on the list counts at its latest actual amount: a monthly bill in full,
    an annual one at a twelfth, the gestor's quarterly fee at a third. A bill marked
    `for: client` is left out. A listed bill that matches nothing in the book is
    returned by label, never dropped in silence: that is how a reworded bank
    description once took a bill out of every forecast."""
    exp_rows = _expense_rows(rows)
    items, unmatched = [], []
    for pattern in UPCOMING_PATTERNS:
        matches = _bill_matches(pattern, exp_rows)
        if not matches:
            unmatched.append(pattern['label'])
            continue
        if pattern['for'] != 'business':
            continue
        if pattern['cadence'] == 'annual':
            found = False
            for spec, periods in zip(pattern['dates'], _annual_periods(matches, pattern['dates'])):
                if not periods:
                    if len(pattern['dates']) > 1:
                        continue
                    periods = _monthly_periods(matches)
                found = True
                amount = _forecast_amount(periods)['amount']
                items.append({'label': spec['label'], 'cadence': 'annual',
                              'amount': amount, 'monthly': round(amount / 12, 2)})
            if not found:       # charges exist, but none near any of its dates
                unmatched.append(pattern['label'])
        else:
            amount = _forecast_amount(_monthly_periods(matches))['amount']
            items.append({'label': pattern['label'], 'cadence': 'monthly',
                          'amount': amount, 'monthly': amount})
    gestor = [r for r in exp_rows if r['path'].endswith(':Gestor')]
    if gestor:
        amount = round(max(gestor, key=lambda r: r['date'])['eur'], 2)
        items.append({'label': 'Gestor (Accountant)', 'cadence': 'quarterly',
                      'amount': amount, 'monthly': round(amount / 3, 2)})
    return round(sum(i['monthly'] for i in items), 2), items, unmatched


def _compute_upcoming(rows, today, owner_draw, draw_account='BBVA EUR'):
    upcoming = []

    # Owner's draw — booked end-of-month per aletheia-codex.md §"Owner's Draw", but
    # actually paid around the 7th of the following month, not on the
    # booking date (confirmed by Mark 2026-07-27). Forecast the pay date so cash-flow
    # projections don't flag a shortfall a week early. range(-1, 3) covers a draw
    # still due from last month if today falls before this month's 7th.
    for delta_months in range(-1, 3):
        m = today.month + delta_months
        y = today.year + (m - 1) // 12
        m = ((m - 1) % 12) + 1
        pay_m = m + 1
        pay_y = y + (pay_m - 1) // 12
        pay_m = ((pay_m - 1) % 12) + 1
        d = date(pay_y, pay_m, 7)
        if d >= today:
            upcoming.append({
                'label':    "Owner's Draw",
                'date':     str(d),
                'amount':   round(owner_draw),
                'currency': 'EUR',
                'type':     'draw',
                'account':  draw_account,
                'days':     (d - today).days,
            })

    # Pattern-based recurring bills — amounts derived from transaction history
    exp_rows = _expense_rows(rows)

    for pattern in UPCOMING_PATTERNS:
        dates   = pattern['dates']

        matches = _bill_matches(pattern, exp_rows)
        if not matches:
            continue    # reported by parse() as bills_unmatched

        def bill(spec, d, amount_fields):
            return {
                'label':   spec['label'],
                'date':    str(d),
                **amount_fields,
                'type':    pattern['type'],
                'account': pattern['billing_account'],
                'days':    (d - today).days,
            }

        if pattern['cadence'] == 'annual':
            for spec, periods in zip(dates, _annual_periods(matches, dates)):
                if not periods:
                    if len(dates) > 1:
                        continue    # the vendor's other charges say nothing about this one
                    periods = _monthly_periods(matches)
                d = _bill_day(today.year, spec['month_of_year'], spec)
                if d <= today:
                    d = _bill_day(today.year + 1, spec['month_of_year'], spec)
                upcoming.append(bill(spec, d, _forecast_amount(periods)))
            continue

        # Every occurrence in the forecast window, not just the next one: a single
        # Autonomos entry left later months short by 380.88 each.
        spec = dates[0]
        amount_fields = _forecast_amount(_monthly_periods(matches))
        last_date = date.fromisoformat(max(r['date'] for r in matches))
        horizon = today + timedelta(days=income_forecast.HORIZON_DAYS)
        months = last_date.year * 12 + last_date.month - 1
        while True:
            d = _bill_day(months // 12, months % 12 + 1, spec)
            months += 1
            if d > horizon:
                break
            if d > today:
                upcoming.append(bill(spec, d, amount_fields))

    upcoming += _gestor_upcoming(exp_rows, today)

    # Quarterly taxes — Mod 130, Mod 111, IVA
    # Deadlines per aletheia-codex: Q1=20 Apr, Q2=20 Jul, Q3=20 Oct, Q4=30 Jan
    quarterly = [
        ('Mod. 130', 'Mod 130 (Income Tax)',  'tax'),
        ('Mod. 111', 'Mod 111 (Withholding)', 'tax'),
        ('IVA',      'IVA',                   'tax'),
    ]
    # All quarterly filings and the gestor draw from BBVA per aletheia-codex.md §3
    QUARTERLY_ACCOUNT = 'BBVA EUR'

    # Quarter-end month → (filing month, filing day)
    TAX_DEADLINE = {3: (4, 20), 6: (7, 20), 9: (10, 20), 12: (1, 30)}
    confirmed_filings = _load_confirmed_tax_filings()

    # Prefer the gestor's confirmed figures (aletheia-codex.md §8) for any filing still
    # upcoming — historical averaging is only a fallback for quarters not yet confirmed.
    confirmed_labels_added = set()
    next_filing = min(
        (f for f in confirmed_filings if f['due_date'] >= today),
        key=lambda f: f['due_date'],
        default=None,
    )
    if next_filing:
        for match_key, label in (('iva', 'IVA'), ('mod130', 'Mod 130 (Income Tax)'), ('mod111', 'Mod 111 (Withholding)')):
            d = next_filing['due_date']
            upcoming.append({
                'label':    label,
                'date':     str(d),
                'amount':   round(next_filing[match_key], 2),
                'currency': 'EUR',
                'type':     'tax',
                'account':  QUARTERLY_ACCOUNT,
                'days':     (d - today).days,
                'source':   'confirmed (gestor)',
            })
            confirmed_labels_added.add(label)

    # Mod 130: estimate from actual income and expenses rather than averaging past
    # payments. Only when the gestor has not already confirmed the upcoming quarter.
    if 'Mod 130 (Income Tax)' not in confirmed_labels_added:
        q_end, filing_date = _next_mod130_filing(today)
        if q_end is not None:
            correction = _mod130_correction(rows, confirmed_filings)
            upto = min(str(q_end), str(today))
            amt130, detail = _estimate_mod130(rows, q_end.year, upto, correction)
            partial = upto < str(q_end)
            upcoming.append({
                'label':    'Mod 130 (Income Tax)',
                'date':     str(filing_date),
                'amount':   round(amt130, 2),
                'currency': 'EUR',
                'type':     'tax',
                'account':  QUARTERLY_ACCOUNT,
                'days':     (filing_date - today).days,
                'source':   'estimated from ledger'
                            + (' (quarter incomplete)' if partial else ''),
                'mod130_detail': detail,
            })
            confirmed_labels_added.add('Mod 130 (Income Tax)')

    for keyword, label, bill_type in quarterly:
        if label in confirmed_labels_added:
            continue
        matches = [r for r in exp_rows if keyword.lower() in r['desc'].lower() or keyword.lower() in r['path'].lower()]
        if not matches:
            continue

        last = max(matches, key=lambda x: x['date'])
        last_date = date.fromisoformat(last['date'])
        avg_amt = sum(r['eur'] for r in matches) / len(matches)

        next_m = last_date.month + 3
        next_y = last_date.year + (next_m - 1) // 12
        next_m = ((next_m - 1) % 12) + 1

        if bill_type == 'tax' and next_m in TAX_DEADLINE:
            # Use official filing deadline (20th of month after quarter-end, or 30 Jan for Q4)
            file_m, file_d = TAX_DEADLINE[next_m]
            file_y = next_y + (1 if file_m < next_m else 0)
            d = date(file_y, file_m, file_d)
        else:
            max_day = calendar.monthrange(next_y, next_m)[1]
            d = date(next_y, next_m, min(last_date.day, max_day))

        if d >= today:
            entry_amt = avg_amt
            extra = {}
            if keyword == 'Mod. 130':
                # Deduct IRPF withheld by Spanish clients this quarter
                q_start = str(_quarter_start(today))
                irpf_withheld = sum(
                    r['eur'] for r in rows
                    if 'IRPF Retenido' in r.get('path', '')
                    and r['date'] >= q_start
                    and r['val'] > 0  # debit = asset increase (withheld from client)
                )
                if irpf_withheld > 0:
                    entry_amt = max(0.0, avg_amt - irpf_withheld)
                    extra['irpf_deducted'] = round(irpf_withheld, 2)
            upcoming.append({
                'label':    label,
                'date':     str(d),
                'amount':   round(entry_amt, 2),
                'currency': 'EUR',
                'type':     bill_type,
                'account':  QUARTERLY_ACCOUNT,
                'days':     (d - today).days,
                **extra,
            })

    upcoming.sort(key=lambda x: x['date'])
    # Date-based window, not a fixed count -- a count cap silently drops annual
    # bills (Vimeo, GitKraken, Harvest, WPML) once enough monthly/quarterly items
    # crowd the front of the list. 400 days safely covers one full cycle of every
    # annual entry regardless of where in the year "today" falls.
    horizon = today + timedelta(days=400)
    return [u for u in upcoming if date.fromisoformat(u['date']) <= horizon]


_FILING_ROW_RE = __import__('re').compile(
    r"^\|\s*Q(\d)\s+(\d{4})\s*\|\s*€?([\d,\.]+)\s*\|\s*€?([\d,\.]+)\s*\|\s*€?([\d,\.]+)\s*\|",
    __import__('re').MULTILINE,
)

# Quarter number → (filing month, filing day); Q4 files in January of the following year
_QUARTER_DEADLINE = {1: (4, 20), 2: (7, 20), 3: (10, 20), 4: (1, 30)}


def _load_confirmed_tax_filings():
    """Parse the Quarterly Filing Log (aletheia-codex.md §8) for gestor-confirmed amounts."""
    path = _finance_data_dir() / "aletheia-codex.md"
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8")

    filings = []
    for m in _FILING_ROW_RE.finditer(text):
        q, year, iva, mod130, mod111 = m.groups()
        q, year = int(q), int(year)
        file_m, file_d = _QUARTER_DEADLINE.get(q, (None, None))
        if file_m is None:
            continue
        file_y = year + (1 if q == 4 else 0)
        try:
            due_date = date(file_y, file_m, file_d)
        except ValueError:
            continue
        filings.append({
            'quarter':  f'Q{q} {year}',
            'due_date': due_date,
            'iva':      float(iva.replace(',', '')),
            'mod130':   float(mod130.replace(',', '')),
            'mod111':   float(mod111.replace(',', '')),
        })
    return filings


def _load_expected_income(today):
    """Manually-maintained forecast of incoming payments — FINANCE_CONFIG_DIR/expected_income.yaml."""
    try:
        import yaml
    except ImportError:
        return []
    path = _finance_config_dir() / "expected_income.yaml"
    if not path.exists():
        return []
    try:
        data = yaml.safe_load(path.read_text()) or {}
    except Exception:
        return []

    entries = []
    for item in (data.get('income') or []):
        try:
            d = date.fromisoformat(str(item['date']))
        except Exception:
            continue
        if d < today:
            continue
        entries.append({
            'label':      item.get('label', 'Expected income'),
            'date':       str(d),
            'amount':     float(item.get('amount', 0)),
            'currency':   item.get('currency', 'EUR'),
            'account':    item.get('account', 'Unknown'),
            'type':       'income',
            'confidence': item.get('confidence', 'estimated'),
            'days':       (d - today).days,
        })
    return entries


def _is_gzip(filepath):
    with open(filepath, 'rb') as f:
        return f.read(2) == b'\x1f\x8b'
