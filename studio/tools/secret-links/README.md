# secret-links

Turns a private CSV of passwords into one-time links on **secrets.bain.design** (Onetime
Secret, EU, on Bain Design's domain), for handing logins to clients without putting a password
in an email.

```bash
python3 studio/tools/secret-links/secret_links.py IN.csv OUT.csv \
    [--only LABEL ...] [--ttl-days 7] [--label-col mailbox] [--secret-col password] [--dry-run]
```

- `IN.csv` needs a header row; the label is the first column unless `--label-col` says
  otherwise, and the secret is the `password` column. The script refuses a file readable by
  anyone but you.
- `OUT.csv` is written mode 600 with `label,link,receipt,expires`. The script never prints a
  secret or a link, and refuses to overwrite an existing `OUT.csv`, so links already made are
  never lost.
- Each link opens once. Viewing the link page does not use it up; revealing the secret does.
  The receipt URL shows whether it has been opened.
- Credentials: `ONETIME_SECRET_USER` and `ONETIME_SECRET_KEY`, from the environment or
  `studio/.env`. API: `POST /api/v1/share` (Basic auth).

**It never sends anything.** The service can email a link to a recipient itself; this script
does not use that. Links go into messages Mark sends, per the studio rule that Claude drafts
and Mark sends.

Receiving secrets from clients: point them to the incoming form on secrets.bain.design.
