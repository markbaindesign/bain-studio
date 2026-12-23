"""Hours on every retainer, for the dashboard's Time page.

Three kinds, because they are sold differently:
  annual   hours owed over a year, from the harvest_kf_collector snapshot
  bank     hours topped up each month, unused ones kept (the retainer-report tool's clients)
  prepaid  a block of hours paid for once and drawn down, with no top-up

The clients and their terms are in the retainer-report config, outside this public repo. The
cycle rules are that tool's own, so a balance here is the one the client's report shows.
"""
import importlib.util
import json
import os
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location(
    'retainer_report', HERE.parent / 'tools' / 'retainer-report' / 'retainer_report.py')
report = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(report)

CACHE_SECONDS = 300
_lock = threading.Lock()
_cache = {}   # client -> (when, terms, day, result)


def _day(value):
    return value if isinstance(value, date) else date.fromisoformat(str(value))


def _split(entries, excluded, first):
    """(counted, free, before): what draws on the retainer, what does not, and what came earlier."""
    counted, free, before = [], 0.0, 0.0
    for e in entries:
        spent, spent_hours = _day(e['spent_date']), e.get('hours') or 0
        if (e.get('task') or {}).get('name', '') in excluded:
            free += spent_hours if spent >= first else 0
        elif spent < first:
            before += spent_hours
        else:
            counted.append((spent, spent_hours))
    return counted, round(free, 2), round(before, 2)


def bank(cfg, entries, excluded, today):
    """Every cycle so far, each opening with what the last one left."""
    first, per_month = _day(cfg['first_cycle']), cfg['hours_month']
    counted, free, before = _split(entries, excluded, first)
    cycles, n, balance = [], 0, 0.0
    # Counted from the first one: stepping month by month would drift from the 31st to the 28th.
    while (start := report.add_months(first, n)) <= today:
        n += 1
        end = report.add_months(first, n) - timedelta(days=1)
        used = sum(h for d, h in counted if start <= d <= end)
        cycles.append({'start': start.isoformat(), 'end': end.isoformat(), 'opening': round(balance, 2),
                       'added': per_month, 'used': round(used, 2), 'closing': round(balance + per_month - used, 2)})
        balance += per_month - used
    return {'kind': 'bank', 'hours_month': per_month, 'cycles': cycles, 'left': round(balance, 2),
            'next_topup': report.add_months(first, n).isoformat(), 'free': free, 'before': before}


def prepaid(cfg, entries, excluded, today):
    first, bought = _day(cfg['start']), cfg['hours']
    counted, free, before = _split(entries, excluded, first)
    months = defaultdict(float)
    for d, h in counted:
        months[d.isoformat()[:7]] += h
    left, rows = bought, []
    for month in sorted(months):
        left -= months[month]
        rows.append({'month': month, 'used': round(months[month], 2), 'left': round(left, 2)})
    return {'kind': 'prepaid', 'bought': bought, 'since': first.isoformat(), 'months': rows,
            'used': round(bought - left, 2), 'left': round(left, 2), 'free': free, 'before': before}


def _headers():
    token, account = os.getenv('HARVEST_TOKEN', '').strip(), os.getenv('HARVEST_ACCOUNT_ID', '').strip()
    if not token or not account:
        raise RuntimeError('HARVEST_TOKEN and HARVEST_ACCOUNT_ID are not set in studio/.env')
    return {'Authorization': f'Bearer {token}', 'Harvest-Account-Id': account,
            'User-Agent': 'BainDesign-Dashboard/1.0'}


def _client(key, cfg, excluded, today):
    terms = json.dumps([cfg, sorted(excluded)], default=str)
    with _lock:
        hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_SECONDS and hit[1:3] == (terms, today):
        return hit[3]
    kind = cfg.get('kind', 'bank')
    if kind not in ('bank', 'prepaid'):
        raise ValueError(f'unknown kind {kind!r} in the retainer config')
    first = _day(cfg['start' if kind == 'prepaid' else 'first_cycle'])
    entries = report.fetch_entries(_headers(), cfg['harvest_project'], first - timedelta(days=400), today)
    out = {'id': key, 'name': cfg['client_name'],
           **(prepaid if kind == 'prepaid' else bank)(cfg, entries, excluded, today)}
    with _lock:
        _cache[key] = (time.monotonic(), terms, today, out)
    return out


def _config():
    path = next((p for p in report.CONFIG_CANDIDATES if p and p.exists()), None)
    if path is None:
        raise FileNotFoundError('No retainer client config. See docs/gods/hermes/retainer-report.md')
    conf = yaml.safe_load(path.read_text()) or {}
    return conf, set(conf.pop('excluded_tasks', None) or [])


def collect(snapshot, today=None):
    """{retainers, errors}. One client failing does not take the others down."""
    today = today or date.today()
    found, errors = [], []
    try:
        snap = json.loads(Path(snapshot).read_text())
        found.append({**snap, 'id': 'KF', 'name': snap['project'], 'kind': 'annual'})
    except FileNotFoundError:
        errors.append({'source': 'KF', 'message': 'Snapshot not found. Run harvest_kf_collector.py'})
    except (OSError, ValueError, KeyError) as e:
        errors.append({'source': 'KF', 'message': f'The snapshot cannot be read: {e}'})
    try:
        conf, excluded = _config()
    except (OSError, yaml.YAMLError) as e:
        return {'retainers': found, 'errors': [*errors, {'source': 'Retainers', 'message': str(e)}]}

    def one(item):
        try:
            return _client(*item, excluded, today), None
        except KeyError as e:
            return None, {'source': item[0], 'message': f'The retainer config has no {e.args[0]}'}
        except Exception as e:
            return None, {'source': item[0], 'message': str(e)}
    with ThreadPoolExecutor(4) as pool:
        for row, error in pool.map(one, conf.items()):
            (found.append(row) if row else errors.append(error))
    return {'retainers': found, 'errors': errors}
