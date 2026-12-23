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
import re
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

PAYING_TYPES = ('BANK', 'ASSET', 'CASH', 'CREDIT', 'LIABILITY')

# Words a bank puts in front of every description. Skipped when looking for earlier
# charges from the same merchant, or every direct debit would look like every other.
BOILERPLATE = {'adeudo', 'de', 'a', 'su', 'cargo', 'n', 'nº', 'transferencia', 'realizada',
               'card', 'transaction', 'of', 'usd', 'eur', 'gbp', 'issued', 'by', 'from', 'the'}


def _load_ended(config_dir):
    """The `ended:` entries: bills that stopped, kept so a later charge is noticed."""
    import yaml
    import gnucash_parser as gp
    docs = yaml.safe_load_all((Path(config_dir) / "recurring-transactions.yaml").read_text())
    data = next((d for d in docs if isinstance(d, dict) and "recurring" in d), {})
    ended = []
    for e in data.get('ended') or []:
        gp._check_bill_words(e)
        if 'label' not in e or 'ended' not in e:
            raise RuntimeError(f"{e['keyword']}: an ended entry needs label and ended")
        try:
            when = date.fromisoformat(str(e['ended']))
        except ValueError:
            raise RuntimeError(f"{e['keyword']}: ended must be a full date (YYYY-MM-DD), not {e['ended']!r}")
        ended.append({'keyword': e['keyword'], 'also': e.get('also', []),
                      'expense_account': e.get('expense_account'),
                      'label': e['label'], 'ended': str(when)})
    return ended


def _paid_from(rows):
    """{txn: full path of the account most of the money left}."""
    best = {}
    for r in rows:
        if r['type'] in PAYING_TYPES and r['val'] < 0:
            if r['txn'] not in best or r['val'] < best[r['txn']]['val']:
                best[r['txn']] = r
    return {txn: r['path'] for txn, r in best.items()}


def _list_name(path):
    """The billing_account label the list would use for a book account, else its own
    name. The list and the cash flow forecast say "BBVA EUR"; the book does not."""
    from cashflow import ACCOUNT_LABEL_MAP
    for label, fragment in ACCOUNT_LABEL_MAP.items():
        if fragment in path:
            return label
    return path.rsplit(':', 1)[-1] if path else '?'


def _merchant_word(desc):
    words = [w for w in re.findall(r"[^\W\d_]+", desc.lower()) if w not in BOILERPLATE]
    return words[0] if words else ''


def _charge(r, paid):
    return {'date': r['date'], 'amount': round(r['qty'], 2), 'currency': r['cur'],
            'desc': r['desc'], 'account': r['path'].rsplit(':', 1)[-1],
            'paid_from': _list_name(paid.get(r['txn'], ''))}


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
            'account_differs': bool(last) and last['paid_from'] != p['billing_account'],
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
        word = _merchant_word(r['desc'])
        earlier = [o['date'] for o in exp_rows
                   if word and o['date'] < r['date'] and _merchant_word(o['desc']) == word]
        unlisted.append({**_charge(r, paid), 'earlier': sorted(earlier)[-6:]})
    return {'bills': bills, 'ended': stopped, 'unlisted': unlisted}


def render(result, days, fixed_costs=None, unmatched=()):
    def charge(c):
        return '%s %.2f %s "%s"' % (c['date'], c['amount'], c['currency'], c['desc'])

    out = ["# Recurring bills: what the book says", ""]
    if fixed_costs is not None:
        out += ["Fixed costs from this list and the book: %.2f EUR a month." % fixed_costs, ""]
    if unmatched:
        out += ["Listed, but nothing in the book matches: %s." % ", ".join(unmatched), ""]
    out += ["## On the list", ""]
    for b in result['bills']:
        if not b['last']:
            out.append("- **%s** (%s): NO CHARGE FOUND in the book" % (b['label'], b['cadence']))
            continue
        account = "from %s" % b['last']['paid_from']
        if b['account_differs']:
            account += ", BUT THE LIST SAYS %s" % b['billing_account']
        out.append("- **%s** (%s, %s): last charge %d days ago, %s. Recent: %s"
                   % (b['label'], b['cadence'], b['for'], b['days_since'], account,
                      "; ".join(charge(c) for c in b['recent'])))
    out += ["", "## Ended", ""]
    for e in result['ended']:
        after = "; ".join(charge(c) for c in e['charged_after'])
        out.append("- **%s**, ended %s: %s" % (
            e['label'], e['ended'],
            "MATCHING CHARGE AFTER IT ENDED (check it is this bill): " + after if after else "no charge since"))
    out += ["", "## Expenses in the last %d days that are on neither list" % days, ""]
    for c in result['unlisted']:
        out.append("- %s | %s | from %s | earlier charges from the same first word: %s"
                   % (charge(c), c['account'], c['paid_from'], ", ".join(c['earlier']) or "none"))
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
    print(render(result, args.days, data['fixed_costs'], data['bills_unmatched']))


if __name__ == "__main__":
    main()
