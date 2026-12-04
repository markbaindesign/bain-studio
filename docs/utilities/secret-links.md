---
tags: [utility, security]
god: periphetes
command: studio/tools/secret-links/secret_links.py
description: Turn a private CSV of passwords into one-time links on secrets.bain.design, for handing logins to clients without a password in an email.
---

# secret-links

Every password, login or access detail the studio hands over goes as a one-time link on
**secrets.bain.design** (Onetime Secret, EU, on Bain Design's domain). This script makes those
links in bulk from a CSV, so a batch of mailbox or admin logins becomes a batch of links ready to
paste into a draft.

```bash
python3 studio/tools/secret-links/secret_links.py IN.csv OUT.csv \
    [--only LABEL ...] [--ttl-days 7] [--label-col mailbox] [--secret-col password] [--dry-run]
```

| Input | Rule |
|---|---|
| `IN.csv` | Header row required. Label is the first column unless `--label-col`; secret is the `password` column unless `--secret-col`. Must be mode 600, or the script refuses. |
| `OUT.csv` | Written mode 600 as `label,link,receipt,expires`. Never overwritten, so links already made are not lost. |
| `--only` | Make links for these labels only; an unknown label is an error. |
| `--dry-run` | List the labels and expiry; create nothing. |

The script prints neither secrets nor links. Each link reveals its secret once; opening the link
page does not use it up, revealing does. The receipt URL shows whether it has been opened.

## What it never does

It never sends anything. The service can email a link to a recipient itself; the script does not
use that. Links go into a draft that Mark sends, per `never-send-on-marks-behalf.md`.

Receiving secrets from a client: point them to the incoming form on secrets.bain.design. Never ask
for a secret by email, Asana or chat.

## Credentials

`ONETIME_SECRET_USER` and `ONETIME_SECRET_KEY`, from the environment or `studio/.env` (see
`studio/.env.example`). API: `POST /api/v1/share` with Basic auth.

## After use

Delete `IN.csv` once the links are made; it holds the passwords in plain text. `OUT.csv` holds
live links until they expire or are opened.
