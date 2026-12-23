"""Facts for the weekly review of recurring bills. Prints; decides nothing.

    python3 studio/dashboard/recurring_review.py [--days 45]

The list of recurring bills (FINANCE_CONFIG_DIR/recurring-transactions.yaml) is kept
right by a person or Claude reading new expenses against it once a week, in the
bookkeeping session. Whether a charge is the same bill under a new name, a price
rise, a new subscription or a one-off is a judgement, and earlier attempts to script
that judgement broke on each new case. So this prints what the book says and leaves
the reading to whoever runs it: docs/utilities/recurring-costs.md.
"""

import argparse
import os
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

PAYING_TYPES = ('BANK', 'ASSET', 'CASH', 'CREDIT')


def _load_ended(config_dir):
    """The `ended:` entries: bills that stopped, kept so a later charge is noticed."""
    import yaml
    docs = yaml.safe_load_all((Path(config_dir) / "recurring-transactions.yaml").read_text())
    data = next((d for d in docs if isinstance(d, dict) and "recurring" in d), {})
    return [{
        'keyword':         e['keyword'],
        'also':            e.get('also', []),
        'expense_account': e.get('expense_account'),
        'label':           e['label'],
        'ended':           str(e['ended']),
    } for e in data.get('ended') or []]


def _paid_from(rows):
    """{txn: name of the account the money left}."""
    paid = {}
    for r in rows:
        if r['type'] in PAYING_TYPES and r['val'] < 0:
            paid.setdefault(r['txn'], r['path'].rsplit(':', 1)[-1])
    return paid


def _charge(r, paid):
    return {'date': r['date'], 'amount': round(r['qty'], 2), 'currency': r['cur'],
            'desc': r['desc'], 'account': r['path'].rsplit(':', 1)[-1],
            'paid_from': paid.get(r['txn'], '?')}


def review(rows, patterns, ended, today, days=45):
    """{'bills': [...], 'ended': [...], 'unlisted': [...]} -- see the module docstring."""
    import gnucash_parser as gp
    exp_rows = gp._expense_rows(rows)
    paid = _paid_from(rows)
    listed = set()

    bills = []
    for p in patterns:
        matches = sorted(gp._bill_matches(p, exp_rows), key=lambda r: r['date'])
        listed.update(id(r) for r in matches)
        last = _charge(matches[-1], paid) if matches else None
        bills.append({
            'label': p['label'], 'cadence': p['cadence'], 'for': p['for'],
            'billing_account': p['billing_account'], 'last': last,
            'days_since': (today - date.fromisoformat(last['date'])).days if last else None,
            'recent': [_charge(r, paid) for r in matches[-4:]],
        })

    stopped = []
    for e in ended:
        matches = gp._bill_matches(e, exp_rows)
        listed.update(id(r) for r in matches)
        stopped.append({'label': e['label'], 'ended': e['ended'],
                        'charged_after': [_charge(r, paid) for r in matches if r['date'] > e['ended']]})

    since = str(today - timedelta(days=days))
    unlisted = []
    for r in sorted(exp_rows, key=lambda r: r['date']):
        if r['date'] < since or id(r) in listed or r['path'].endswith(':Gestor'):
            continue
        word = (r['desc'].split() or [''])[0].lower()
        earlier = [o['date'] for o in exp_rows
                   if word and o['date'] < r['date'] and o['desc'].lower().startswith(word)]
        unlisted.append({**_charge(r, paid), 'earlier': sorted(earlier)[-6:]})
    return {'bills': bills, 'ended': stopped, 'unlisted': unlisted}


def render(result, days):
    def money(c):
        return "%.2f %s" % (c['amount'], c['currency'])

    out = ["# Recurring bills: what the book says", "", "## On the list", ""]
    for b in result['bills']:
        if not b['last']:
            out.append("- **%s** (%s): NO CHARGE FOUND in the book" % (b['label'], b['cadence']))
            continue
        recent = ", ".join("%s %s" % (c['date'], money(c)) for c in b['recent'])
        out.append("- **%s** (%s, %s): last %s, %d days ago, from %s (list says %s). Recent: %s"
                   % (b['label'], b['cadence'], b['for'], b['last']['date'], b['days_since'],
                      b['last']['paid_from'], b['billing_account'], recent))
    out += ["", "## Ended", ""]
    for e in result['ended']:
        after = ", ".join("%s %s" % (c['date'], money(c)) for c in e['charged_after'])
        out.append("- **%s**, ended %s: %s" % (e['label'], e['ended'],
                                               "CHARGED AFTER IT ENDED: " + after if after else "no charge since"))
    out += ["", "## Expenses in the last %d days that are on neither list" % days, ""]
    for c in result['unlisted']:
        earlier = ", ".join(c['earlier']) or "none"
        out.append("- %s | %s | %s | %s | from %s | earlier charges starting with the same word: %s"
                   % (c['date'], money(c), c['desc'], c['account'], c['paid_from'], earlier))
    return "\n".join(out)


def main():
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).parent.parent / ".env")
    import gnucash_parser as gp

    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--days", type=int, default=45, help="how far back to list unlisted expenses")
    args = ap.parse_args()

    data = gp.parse(os.environ["GNUCASH_FILE"])
    result = review(data['transactions'], gp.UPCOMING_PATTERNS,
                    _load_ended(gp._finance_config_dir()), date.today(), args.days)
    print(render(result, args.days))


if __name__ == "__main__":
    main()
