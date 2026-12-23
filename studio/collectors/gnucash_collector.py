"""
GnuCash collector — writes a financial snapshot to
FINANCE_DATA_DIR/accounts.json.

Requires FINANCE_DATA_DIR, GNUCASH_DIR, and GNUCASH_FILE to be set in
studio/.env -- no hardcoded fallback paths; fails loudly if unset rather than
silently writing to the wrong place.

Tries the live dashboard API first (localhost:5555/api/data).
Falls back to parsing the GnuCash file directly if the server is not running.

Run: python3 studio/collectors/gnucash_collector.py
"""

import json
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

import requests

import os
from dotenv import load_dotenv
load_dotenv(Path(__file__).parent.parent / ".env")

sys.path.insert(0, str(Path(__file__).parent.parent / "dashboard"))
import gnucash_parser
import income_forecast


def _require_env(name):
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"{name} must be set in studio/.env -- no hardcoded fallback")
    return value


FINANCE_DATA_DIR = Path(_require_env("FINANCE_DATA_DIR"))
GNUCASH_DIR  = Path(_require_env("GNUCASH_DIR"))
GNUCASH_FILE = Path(_require_env("GNUCASH_FILE"))
DASHBOARD_URL = 'http://localhost:5555/api/data'
OUTPUT_FILE  = FINANCE_DATA_DIR / 'accounts.json'



def fetch_from_server():
    """Return parsed data from the running dashboard server, or None if unreachable."""
    try:
        r = requests.get(DASHBOARD_URL, timeout=5)
        r.raise_for_status()
        return r.json()
    except Exception:
        return None


def fetch_direct() -> dict:
    """Parse the GnuCash file directly, without the server."""
    fx = _get_fx_rates()
    harvest = _fetch_harvest(fx)
    gnucash = gnucash_parser.parse(str(GNUCASH_FILE), usd_rate=fx['USD'], gbp_rate=fx['GBP'],
                                   harvest_projects=income_forecast.harvest_projects(harvest))

    return {
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'gnucash': gnucash,
        'harvest': harvest,
        'fx': {
            'USD_TO_EUR': fx['USD'],
            'GBP_TO_EUR': fx['GBP'],
            'source': fx.get('source', 'fallback'),
        },
        'errors': [],
    }


def _fetch_harvest(fx) -> dict:
    """Same Harvest data the dashboard server serves, so the direct path still forecasts
    unbilled hours. On failure the parser records 'harvest' in income_sources_missing."""
    token = os.getenv('HARVEST_TOKEN', '').strip()
    account_id = os.getenv('HARVEST_ACCOUNT_ID', '').strip()
    if not (token and account_id):
        return {'configured': False}
    try:
        from harvest_client import HarvestClient
        return HarvestClient(token, account_id).fetch_all(usd_rate=fx['USD'], gbp_rate=fx['GBP'])
    except Exception as e:
        return {'configured': True, 'error': str(e)}


def _get_fx_rates() -> dict:
    """No fallback rate: a wrong FX rate silently corrupts every USD/GBP balance
    and forecast, so an unreachable rate API must fail the run, not guess."""
    r = requests.get(
        'https://api.frankfurter.app/latest',
        params={'from': 'EUR', 'to': 'USD,GBP'},
        timeout=5,
    )
    r.raise_for_status()
    data = r.json()
    return {
        'USD': round(1 / data['rates']['USD'], 6),
        'GBP': round(1 / data['rates']['GBP'], 6),
        'source': f"frankfurter.app ({data['date']})",
    }


def build_financial_snapshot(data: dict) -> dict:
    """Flatten the raw API data into a financial-review-friendly snapshot."""
    g = data.get('gnucash', {})
    now = datetime.now(timezone.utc)

    # Last 3 months of P&L
    monthly_pl = g.get('monthly_pl', [])[-3:]

    # Current month (may be incomplete)
    current_month = now.strftime('%Y-%m')
    current_pl = next((m for m in g.get('monthly_pl', []) if m['month'] == current_month), None)

    # Upcoming bills in the next 30 days (income entries are inflows, not obligations)
    upcoming_30 = [u for u in g.get('upcoming', []) if u.get('days', 999) <= 30]
    obligations_30 = [u for u in upcoming_30 if u.get('type') != 'income']

    # Liquid cash — use the parser's own figure (excludes Suspense/Future Assets correctly)
    balances = g.get('balances', [])
    liquid_eur = g.get('liquid_eur', round(sum(
        b['eur'] for b in balances
        if b.get('name', '').startswith('Current Assets')
    ), 2))

    # Cashflow risk: upcoming 30d obligations vs liquid cash, offset by expected incoming payments
    upcoming_total = sum(u['amount'] for u in obligations_30)
    income_total   = sum(u['amount'] for u in upcoming_30 if income_forecast.is_base(u))  # base case only
    balance_after  = liquid_eur - upcoming_total + income_total

    return {
        'generated_at': data['generated_at'],
        'fx': data.get('fx', {}),

        # Cash position
        'bank_balances': balances,
        'total_eur': g.get('total_eur', 0),   # all accounts incl. future assets
        'liquid_eur': liquid_eur,              # spendable cash (Current Assets only)

        # P&L
        'monthly_pl_recent': monthly_pl,
        'current_month': current_pl,
        'breakeven_allin': g.get('breakeven_allin', 4115.0),
        'fixed_costs': g.get('fixed_costs', 717.38),
        'fixed_cost_items': g.get('fixed_cost_items', []),
        'bills_unmatched': g.get('bills_unmatched', []),
        'owner_draw': g.get('owner_draw', 2566.67),

        # Upcoming obligations
        'upcoming_all': g.get('upcoming', []),
        'upcoming_30d': upcoming_30,
        'upcoming_30d_total': round(upcoming_total, 2),
        'income_30d_total': round(income_total, 2),
        'balance_after_30d': round(balance_after, 2),
        'expected_income': g.get('expected_income', []),
        'income_sources_missing': g.get('income_sources_missing', []),
        'bbva_forecast': g.get('bbva_forecast', {}),

        # Recent income (for pipeline context)
        'recent_income': g.get('recent_income', [])[:10],

        # Harvest (time tracking) if available
        'harvest': data.get('harvest', {}),
    }


def main():
    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)

    print('GnuCash collector — fetching financial data…')

    # Try the live dashboard server first
    data = fetch_from_server()
    if data:
        print('  Source: dashboard server (localhost:5555)')
    else:
        print('  Server not running — parsing GnuCash file directly')
        data = fetch_direct()

    snapshot = build_financial_snapshot(data)

    OUTPUT_FILE.write_text(json.dumps(snapshot, indent=2))
    print(f'  Written: {OUTPUT_FILE}')
    print(f'  Liquid cash: €{snapshot["liquid_eur"]:,.2f} (Current Assets only)')
    print(f'  Total incl. future assets: €{snapshot["total_eur"]:,.2f}')
    print(f'  Upcoming 30d: €{snapshot["upcoming_30d_total"]:,.2f}')
    print(f'  Liquid after 30d: €{snapshot["balance_after_30d"]:,.2f}')

    # Month-end crunch summary (end of current month only)
    from datetime import date as _date
    import calendar as _cal
    today = _date.today()
    month_end = str(_date(today.year, today.month, _cal.monthrange(today.year, today.month)[1]))
    eom_obligations = sum(u['amount'] for u in snapshot['upcoming_30d'] if u['date'] <= month_end and u.get('type') != 'income')
    eom_income      = sum(u['amount'] for u in snapshot['upcoming_30d'] if u['date'] <= month_end and income_forecast.is_base(u))
    eom_balance = snapshot['liquid_eur'] - eom_obligations + eom_income
    print(f'  End-of-month obligations ({month_end}): €{eom_obligations:,.2f}')
    print(f'  Liquid after month-end: €{eom_balance:,.2f}')

    bbva = snapshot.get('bbva_forecast', {})
    if bbva:
        flag = '  ⚠ SHORTFALL' if bbva.get('shortfall') else ''
        print(f'  BBVA EUR ...XXXX: €{bbva["balance"]:,.2f} now → €{bbva["balance_after_30d"]:,.2f} after 30d{flag}')

    errors = data.get('errors', [])
    if errors:
        print(f'  Warnings: {[e["message"] for e in errors]}')

    return 0


if __name__ == '__main__':
    sys.exit(main())
