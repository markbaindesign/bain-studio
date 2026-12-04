#!/usr/bin/env python3
"""Turn a private file of passwords into one-time links on secrets.bain.design.

Reads a CSV (mode 600) with a label column and a secret column, creates one Onetime Secret
link per row, and writes label,link,receipt,expires to another mode-600 CSV. It never prints a
secret or a link, and never asks the service to email anyone: the links go into messages that
Mark sends himself.

    secret_links.py IN.csv OUT.csv [--only label ...] [--ttl-days 7] [--dry-run]

Credentials: ONETIME_SECRET_USER and ONETIME_SECRET_KEY, from the environment or
bain-studio/studio/.env. See README.md.
"""
import argparse
import base64
import csv
import json
import os
import stat
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = "https://secrets.bain.design"
ENV_FILE = Path(__file__).resolve().parents[2] / ".env"  # bain-studio/studio/.env


def load_creds():
    user, key = os.environ.get("ONETIME_SECRET_USER"), os.environ.get("ONETIME_SECRET_KEY")
    if not (user and key) and ENV_FILE.exists():
        for line in ENV_FILE.read_text().splitlines():
            name, _, value = line.partition("=")
            value = value.strip().strip('"').strip("'")
            if name.strip() == "ONETIME_SECRET_USER" and not user:
                user = value
            elif name.strip() == "ONETIME_SECRET_KEY" and not key:
                key = value
    if not (user and key):
        sys.exit("ONETIME_SECRET_USER / ONETIME_SECRET_KEY not set (environment or studio/.env)")
    return user, key


def require_private(path):
    mode = path.stat().st_mode
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        sys.exit(f"{path} is readable by others; chmod 600 it first")


def share(secret, ttl, auth):
    data = urllib.parse.urlencode({"secret": secret, "ttl": str(ttl)}).encode()
    req = urllib.request.Request(f"{BASE}/api/v1/share", data=data, method="POST")
    req.add_header("Authorization", "Basic " + auth)
    with urllib.request.urlopen(req, timeout=30) as resp:
        body = json.load(resp)
    key = body.get("secret_key")
    if not key:
        raise RuntimeError(f"no secret_key in response (state={body.get('state')})")
    domain = body.get("share_domain") or "secrets.bain.design"
    return f"https://{domain}/secret/{key}", body.get("receipt_url") or body.get("metadata_url", "")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("infile", type=Path, help="CSV with a header row, mode 600")
    ap.add_argument("outfile", type=Path, help="where to write label,link,receipt,expires (mode 600)")
    ap.add_argument("--label-col", default=None, help="label column (default: first column)")
    ap.add_argument("--secret-col", default="password", help="secret column (default: password)")
    ap.add_argument("--only", nargs="+", metavar="LABEL", help="only these labels")
    ap.add_argument("--ttl-days", type=float, default=7, help="link lifetime in days (default 7)")
    ap.add_argument("--dry-run", action="store_true", help="list what would be shared, create nothing")
    args = ap.parse_args()

    require_private(args.infile)
    with args.infile.open(newline="") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            sys.exit(f"{args.infile} is empty; it needs a header row")
        label_col = args.label_col or reader.fieldnames[0]
        if args.secret_col not in reader.fieldnames:
            sys.exit(f"no '{args.secret_col}' column in {args.infile}")
        rows = [(r[label_col].strip(), r[args.secret_col]) for r in reader]

    if args.only:
        wanted = {w.strip() for w in args.only}
        missing = wanted - {label for label, _ in rows}
        if missing:
            sys.exit("not in the input file: " + ", ".join(sorted(missing)))
        rows = [r for r in rows if r[0] in wanted]

    if any(not secret for _, secret in rows):
        sys.exit("empty secret for: " + ", ".join(l for l, s in rows if not s))

    ttl = int(args.ttl_days * 86400)
    expires = (datetime.now(timezone.utc) + timedelta(seconds=ttl)).strftime("%Y-%m-%d %H:%M UTC")
    print(f"{len(rows)} link(s), lasting {args.ttl_days:g} days (until {expires}):")
    for label, _ in rows:
        print(f"  {label}")
    if args.dry_run:
        print("Dry run: nothing created.")
        return
    if args.outfile.exists():
        sys.exit(f"{args.outfile} exists; refusing to overwrite links already made")

    user, key = load_creds()
    auth = base64.b64encode(f"{user}:{key}".encode()).decode()
    old_umask = os.umask(0o077)
    try:
        with args.outfile.open("w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["label", "link", "receipt", "expires"])
            for label, secret in rows:
                link, receipt = share(secret, ttl, auth)
                w.writerow([label, link, receipt, expires])
                f.flush()
    finally:
        os.umask(old_umask)
    print(f"Written to {args.outfile} (mode 600). Links are not printed.")


if __name__ == "__main__":
    main()
