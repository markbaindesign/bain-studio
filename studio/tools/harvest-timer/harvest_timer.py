#!/usr/bin/env python3
"""
harvest_timer.py — list, start, stop, switch and split Harvest timers by Asana task

    list     Recent time entries, newest first, with their IDs. Read-only.
    start    Start the timer on a task. Any running timer is stopped first.
    switch   The same as start.
    stop     Stop the running timer.
    split    Divide one stopped entry between tasks. Previews; add --apply to do it.

TASK is a studio local ID (KF-WEB-123). Its name comes from the project's Asana
mirror, and the entry is linked to the Asana task the way Harvest's own Asana
button does it.

The Harvest project and task are copied from the latest entry for the same Asana
project. When there is none, pass --project and --harvest-task (Harvest IDs).

It only touches the token owner's own entries, never deletes one, and refuses to
split an entry that is running, locked or already invoiced.

Usage:
    python3 studio/tools/harvest-timer/harvest_timer.py list [--days N]
    python3 studio/tools/harvest-timer/harvest_timer.py start TASK [--project ID --harvest-task ID]
    python3 studio/tools/harvest-timer/harvest_timer.py stop
    python3 studio/tools/harvest-timer/harvest_timer.py split ENTRY_ID TASK=MINUTES TASK=MINUTES... [--apply]
"""

import argparse
import json
import os
import re
import sys
from datetime import date, timedelta
from pathlib import Path

import requests
from dotenv import load_dotenv

STUDIO = Path(__file__).resolve().parents[2]  # → bain-studio/studio/
sys.path.insert(0, str(STUDIO / "dashboard"))
sys.path.insert(0, str(STUDIO))
import registry  # noqa: E402
from harvest_client import BASE, HarvestClient  # noqa: E402

LOOKBACK_DAYS = 90  # how far back to look for a project's usual Harvest project and task


class TimerClient(HarvestClient):
    """The dashboard client plus the calls a timer needs."""

    _me = None

    def _send(self, method, path, payload=None):
        r = requests.request(method, f"{BASE}{path}", headers=self.headers, json=payload, timeout=30)
        if not r.ok:
            raise SystemExit(f"Harvest {method} {path} failed: {r.status_code} {r.text}")
        return r.json()

    def me(self):
        if self._me is None:
            self._me = self._get("/users/me")["id"]
        return self._me

    def entries(self, days):
        """The token owner's entries for the last `days` days, newest first."""
        since = (date.today() - timedelta(days=days)).isoformat()
        found = self._get("/time_entries", {"user_id": self.me(), "from": since})["time_entries"]
        return sorted(found, key=lambda e: (e["spent_date"], e["created_at"]), reverse=True)

    def running(self):
        return self._get("/time_entries", {"user_id": self.me(), "is_running": "true"})["time_entries"]

    def entry(self, entry_id):
        return self._get(f"/time_entries/{entry_id}")

    def tracks_start_and_end(self):
        return self._get("/company")["wants_timestamp_timers"]

    def create(self, payload):
        return self._send("POST", "/time_entries", payload)

    def update(self, entry_id, payload):
        return self._send("PATCH", f"/time_entries/{entry_id}", payload)

    def stop(self, entry_id):
        return self._send("PATCH", f"/time_entries/{entry_id}/stop")

    def restart(self, entry_id):
        return self._send("PATCH", f"/time_entries/{entry_id}/restart")


# ── Asana side: local files only ──────────────────────────────────────────────

def find_task(local_id):
    """{id, gid, project_gid, name} for a local ID, from the project's own files."""
    local_id = local_id.upper()
    prefix = local_id.rpartition("-")[0]
    project = registry.resolve(prefix, stem=False)
    if not project or not project.get("path") or not project.get("gid"):
        raise SystemExit(f"{local_id}: no registered project with the prefix '{prefix}'.")
    root = Path(project["path"]).expanduser()
    ids_file = root / "asana-ids.json"
    tasks = json.loads(ids_file.read_text())["tasks"] if ids_file.exists() else {}
    gid = next((g for g, lid in tasks.items() if lid == local_id), None)
    if not gid:
        raise SystemExit(f"{local_id}: not in {ids_file}. Run sync.py for {prefix} and try again.")
    mirror = root / "asana-mirror.md"
    text = mirror.read_text() if mirror.exists() else ""
    heading = re.search(rf"^### {re.escape(local_id)} — (.+)$", text, re.M)
    return {"id": local_id, "gid": gid, "project_gid": str(project["gid"]),
            "name": heading.group(1).strip() if heading else local_id}


def reference(task):
    return {"id": task["gid"], "group_id": task["project_gid"],
            "permalink": f"https://app.asana.com/0/{task['project_gid']}/{task['gid']}/f"}


def is_for(entry, task):
    return str((entry.get("external_reference") or {}).get("id")) == task["gid"]


# ── Logic ─────────────────────────────────────────────────────────────────────

def usual_place(entries, task):
    """(Harvest project ID, Harvest task ID) of the newest entry for the same Asana project."""
    for e in entries:
        if str((e.get("external_reference") or {}).get("group_id")) == task["project_gid"]:
            return e["project"]["id"], e["task"]["id"]
    return None


def parse_share(text):
    task, sep, minutes = text.partition("=")
    if not sep or not task or not minutes.isdigit() or int(minutes) == 0:
        raise SystemExit(f"'{text}' is not TASK=MINUTES, for example KF-WEB-123=20.")
    return task.upper(), int(minutes)


def refuse_split(entry, my_id):
    """Why this entry cannot be split, or None."""
    if entry["user"]["id"] != my_id:
        return "it belongs to someone else"
    if entry.get("is_running"):
        return "its timer is still running: stop it first"
    if entry.get("is_billed"):
        return "it is already on an invoice"
    if entry.get("is_locked"):
        return f"it is locked ({entry.get('locked_reason') or 'no reason given'})"
    return None


def plan_split(entry, shares):
    """[(task, hours, keeps_entry)] for shares of (task, minutes).

    The original entry stays with the task it is already on, or with the first
    task named. It takes whatever rounding leaves over, so the total never moves.
    """
    if len(shares) < 2:
        raise SystemExit("Name at least two tasks to split between.")
    if len({t["gid"] for t, _ in shares}) != len(shares):
        raise SystemExit("The same task is named twice.")
    total = round(entry["hours"] * 60)
    asked = sum(m for _, m in shares)
    if asked != total:
        raise SystemExit(f"The entry is {total} minutes and the split adds up to {asked}.")
    keeper = next((i for i, (t, _) in enumerate(shares) if is_for(entry, t)), 0)
    hours = [round(m / 60, 2) for _, m in shares]
    hours[keeper] = round(entry["hours"] - sum(h for i, h in enumerate(hours) if i != keeper), 2)
    if min(hours) <= 0:
        raise SystemExit("A share is too small to record.")
    return [(t, hours[i], i == keeper) for i, (t, _) in enumerate(shares)]


def describe(entry):
    minutes = round(entry["hours"] * 60)
    notes = " ".join((entry.get("notes") or "(no notes)").split())
    return (f"{entry['id']}  {entry['spent_date']}  {minutes // 60}:{minutes % 60:02d}"
            f"{'  RUNNING' if entry.get('is_running') else ''}  {entry['project']['name']}"
            f" / {entry['task']['name']}  {notes[:90]}")


# ── Commands ──────────────────────────────────────────────────────────────────

def cmd_list(client, args):
    entries = client.entries(args.days)
    print("\n".join(describe(e) for e in entries) or "No entries.")


def cmd_stop(client, args):
    running = client.running()
    for e in running:
        print("Stopped: " + describe(client.stop(e["id"])))
    if not running:
        print("No timer is running.")


def cmd_start(client, args):
    task = find_task(args.task)
    running = client.running()
    if any(is_for(e, task) for e in running):
        print(f"The timer is already running on {task['id']}.")
        return
    entries = client.entries(LOOKBACK_DAYS)
    place = usual_place(entries, task)
    if args.project:
        place = (args.project, args.harvest_task)
    if not place:
        raise SystemExit(f"No entry for this Asana project in the last {LOOKBACK_DAYS} days to copy from. "
                         "Pass --project and --harvest-task.")
    # Nothing is stopped until everything the new timer needs is known.
    for e in running:
        print("Stopped: " + describe(client.stop(e["id"])))
    today = date.today().isoformat()
    again = next((e for e in entries if e["spent_date"] == today and is_for(e, task)
                  and (e["project"]["id"], e["task"]["id"]) == place
                  and not e.get("is_locked") and not e.get("is_billed")), None)
    if again:
        started = client.restart(again["id"])
    else:
        started = client.create({"project_id": place[0], "task_id": place[1], "spent_date": today,
                                 "notes": task["name"], "external_reference": reference(task)})
    print("Started: " + describe(started))


def cmd_split(client, args):
    shares = [(find_task(t), m) for t, m in map(parse_share, args.shares)]
    entry = client.entry(args.entry)
    why = refuse_split(entry, client.me())
    if why:
        raise SystemExit(f"Entry {entry['id']} cannot be split: {why}.")
    if client.tracks_start_and_end():
        raise SystemExit("This Harvest account records start and end times, which split does not handle.")
    plan = plan_split(entry, shares)
    print("Entry:   " + describe(entry))
    for task, hours, keeps in plan:
        print(f"  {hours:.2f} h  {task['id']} — {task['name']}  ({'keeps this entry' if keeps else 'new entry'})")
    if not args.apply:
        print("Preview only. Add --apply to make the change.")
        return
    # New entries first: a failure part way leaves time counted twice, which shows, never lost.
    made = []
    try:
        for task, hours, keeps in plan:
            if not keeps:
                made.append(client.create({
                    "project_id": entry["project"]["id"], "task_id": entry["task"]["id"],
                    "spent_date": entry["spent_date"], "hours": hours,
                    "notes": task["name"], "external_reference": reference(task)}))
        task, hours, _ = next(p for p in plan if p[2])
        change = {"hours": hours}
        if not is_for(entry, task):
            change.update(notes=task["name"], external_reference=reference(task))
        kept = client.update(entry["id"], change)
    except (SystemExit, requests.RequestException) as error:
        ids = ", ".join(str(e["id"]) for e in made) or "none"
        raise SystemExit(f"{error}\nThe split did not finish. New entries made: {ids}. "
                         f"Check entry {entry['id']} in Harvest before running it again.")
    for e in [kept] + made:
        print("Saved:   " + describe(e))


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="List, start, stop, switch and split Harvest timers by Asana task.")
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("list", help="recent entries, newest first")
    s.add_argument("--days", type=int, default=7)
    s.set_defaults(run=cmd_list)
    for name in ("start", "switch"):
        s = sub.add_parser(name, help="start the timer on a task, stopping any other")
        s.add_argument("task")
        s.add_argument("--project", type=int, help="Harvest project ID")
        s.add_argument("--harvest-task", type=int, help="Harvest task ID")
        s.set_defaults(run=cmd_start)
    s = sub.add_parser("stop", help="stop the running timer")
    s.set_defaults(run=cmd_stop)
    s = sub.add_parser("split", help="divide one entry between tasks")
    s.add_argument("entry", type=int)
    s.add_argument("shares", nargs="+", metavar="TASK=MINUTES")
    s.add_argument("--apply", action="store_true")
    s.set_defaults(run=cmd_split)
    args = p.parse_args(argv)
    if args.command in ("start", "switch") and bool(args.project) != bool(args.harvest_task):
        p.error("--project and --harvest-task go together")
    return args


def main():
    args = parse_args()
    load_dotenv(STUDIO / ".env")
    token, account = os.getenv("HARVEST_TOKEN"), os.getenv("HARVEST_ACCOUNT_ID")
    if not token or not account:
        raise SystemExit("HARVEST_TOKEN and HARVEST_ACCOUNT_ID are needed in studio/.env.")
    try:
        args.run(TimerClient(token, account), args)
    except requests.RequestException as error:
        raise SystemExit(f"Harvest could not be reached or refused the request: {error}")


if __name__ == "__main__":
    main()
