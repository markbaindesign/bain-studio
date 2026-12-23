import json
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "tools" / "harvest-timer"))

import harvest_timer as ht

A = {"id": "ACME-001", "gid": "11", "project_gid": "9", "name": "Fix the menu"}
B = {"id": "ACME-002", "gid": "22", "project_gid": "9", "name": "Write the post"}
TASKS = {t["id"]: t for t in (A, B)}


def entry(id=1, task=B, hours=0.62, **extra):
    e = {"id": id, "spent_date": date.today().isoformat(), "created_at": "x", "hours": hours,
         "notes": "old note", "user": {"id": 5}, "project": {"id": 70, "name": "Site"},
         "task": {"id": 80, "name": "Dev"}, "is_running": False, "is_billed": False, "is_locked": False,
         "external_reference": {"id": task["gid"], "group_id": task["project_gid"]} if task else None}
    e.update(extra)
    return e


class Fake:
    def __init__(self, *entries, fail_update=False):
        self.data = {e["id"]: e for e in entries}
        self.calls = []
        self.fail_update = fail_update

    def me(self): return 5
    def tracks_start_and_end(self): return False
    def entries(self, days): return list(self.data.values())
    def running(self): return [e for e in self.data.values() if e["is_running"]]
    def entry(self, i): return self.data[i]

    def create(self, payload):
        self.calls.append(("create", payload))
        return entry(id=99, hours=payload.get("hours", 0), notes=payload["notes"])

    def update(self, i, payload):
        self.calls.append(("update", i, payload))
        if self.fail_update:
            raise SystemExit("Harvest said no")
        return dict(self.data[i], **payload)

    def stop(self, i):
        self.calls.append(("stop", i))
        return dict(self.data[i], is_running=False)

    def restart(self, i):
        self.calls.append(("restart", i))
        return dict(self.data[i], is_running=True)


@pytest.fixture(autouse=True)
def tasks(monkeypatch):
    monkeypatch.setattr(ht, "find_task", lambda local_id: TASKS[local_id.upper()])


def run(client, *argv):
    args = ht.parse_args(argv)
    args.run(client, args)


def test_split_keeps_the_total_and_the_entry_already_on_a_named_task():
    plan = ht.plan_split(entry(), [(A, 22), (B, 15)])
    assert [(t["id"], h, k) for t, h, k in plan] == [("ACME-001", 0.37, False), ("ACME-002", 0.25, True)]
    thirds = ht.plan_split(entry(hours=1.0, task=None), [(A, 20), (B, 20), (dict(A, gid="33"), 20)])
    assert round(sum(h for _, h, _ in thirds), 2) == 1.0 and thirds[0][2]


@pytest.mark.parametrize("shares", [[(A, 37)], [(A, 20), (B, 15)], [(A, 22), (A, 15)]])
def test_split_refuses_a_bad_division(shares):
    with pytest.raises(SystemExit):
        ht.plan_split(entry(), shares)


@pytest.mark.parametrize("state", [{"is_running": True}, {"is_billed": True}, {"is_locked": True}, {"user": {"id": 6}}])
def test_split_refuses_an_entry_it_must_not_touch(state):
    client = Fake(entry(**state))
    with pytest.raises(SystemExit, match="cannot be split"):
        run(client, "split", "1", "ACME-001=22", "ACME-002=15", "--apply")
    assert client.calls == []


def test_split_previews_until_apply():
    client = Fake(entry())
    run(client, "split", "1", "ACME-001=22", "ACME-002=15")
    assert client.calls == []
    run(client, "split", "1", "ACME-001=22", "ACME-002=15", "--apply")
    (_, made), (_, kept_id, change) = client.calls
    assert made["hours"] == 0.37 and made["external_reference"]["id"] == "11" and made["project_id"] == 70
    assert kept_id == 1 and change == {"hours": 0.25}  # its own notes and link stay


def test_split_relabels_an_entry_that_was_on_another_task():
    client = Fake(entry(task=None))
    run(client, "split", "1", "ACME-001=22", "ACME-002=15", "--apply")
    change = client.calls[-1][2]
    assert change["notes"] == "Fix the menu" and change["external_reference"]["id"] == "11"


def test_a_split_that_fails_part_way_names_what_it_made():
    with pytest.raises(SystemExit, match="New entries made: 99"):
        run(Fake(entry(), fail_update=True), "split", "1", "ACME-001=22", "ACME-002=15", "--apply")


def test_switch_stops_the_running_timer_then_starts_a_new_one():
    client = Fake(entry(is_running=True))
    run(client, "switch", "ACME-001")
    assert client.calls[0] == ("stop", 1)
    name, payload = client.calls[1]
    assert name == "create" and "hours" not in payload  # no hours is what makes it run
    assert (payload["project_id"], payload["task_id"]) == (70, 80)


def test_start_resumes_todays_entry():
    client = Fake(entry(id=1, is_running=True), entry(id=2, task=A))
    run(client, "start", "ACME-001")
    assert client.calls == [("stop", 1), ("restart", 2)]


def test_start_on_the_running_task_does_nothing():
    client = Fake(entry(is_running=True))
    run(client, "start", "ACME-002")
    assert client.calls == []


def test_start_leaves_the_running_timer_alone_when_it_cannot_start():
    client = Fake(entry(task=None, is_running=True))
    with pytest.raises(SystemExit, match="--harvest-task"):
        run(client, "start", "ACME-001")
    assert client.calls == []


def test_parse_share():
    assert ht.parse_share("acme-001=22") == ("ACME-001", 22)
    for bad in ("ACME-001", "ACME-001=", "ACME-001=0", "ACME-001=1.5", "=5"):
        with pytest.raises(SystemExit):
            ht.parse_share(bad)


def test_find_task_reads_the_project_files(tmp_path, monkeypatch):
    monkeypatch.undo()
    monkeypatch.setattr(ht.registry, "resolve",
                        lambda prefix, stem=True: {"path": str(tmp_path), "gid": "9"} if prefix == "ACME-WEB" else None)
    (tmp_path / "asana-ids.json").write_text(json.dumps({"tasks": {"11": "ACME-WEB-001"}}))
    (tmp_path / "asana-mirror.md").write_text("### ACME-WEB-001 — Fix the menu\n- **Due:** none\n")
    assert ht.find_task("acme-web-001") == dict(A, id="ACME-WEB-001")
    for missing in ("ACME-WEB-002", "NOPE-001"):
        with pytest.raises(SystemExit):
            ht.find_task(missing)
