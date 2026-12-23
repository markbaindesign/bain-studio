"""One task at a time: --task, --update-task's fields, and local IDs for --comment (BSTD-948)."""
import copy
import itertools
import json
from unittest.mock import patch

import pytest
import requests

import sync
from sync import ProjectConfig

SECTIONS = {"DOING": "s_doing", "NEXT UP": "s_next", "DONE": "s_done"}
SETTINGS = [
    {"gid": "f_status", "name": "Theme Status", "resource_subtype": "enum",
     "enum_options": [{"gid": "o_draft", "name": "Draft"}, {"gid": "o_ready", "name": "Ready"},
                      {"gid": "o_old", "name": "Old", "enabled": False}]},
    {"gid": "f_env", "name": "Env", "resource_subtype": "multi_enum",
     "enum_options": [{"gid": "o_live", "name": "Live"}, {"gid": "o_stage", "name": "Staging"}]},
    {"gid": "f_release", "name": "Release", "resource_subtype": "reference"},
    {"gid": "f_ship", "name": "Ship date", "resource_subtype": "date"},
    {"gid": "f_owner", "name": "Owner", "resource_subtype": "people"},
    {"gid": "f_sum", "name": "Total", "resource_subtype": "formula"},
    {"gid": "f_synced", "name": "Last Synced", "resource_subtype": "text"},
]


def _task(gid, lid, name, **over):
    t = {
        "gid": gid, "name": name, "notes": "What done looks like.", "due_on": None, "start_on": None,
        "completed": False, "created_at": "2026-05-01T00:00:00.000Z",
        "modified_at": "2026-05-20T10:00:00.000Z", "permalink_url": f"https://app.asana.com/0/0/{gid}",
        "assignee": None, "assignee_status": None, "tags": [], "dependencies": [], "dependents": [],
        "followers": [{"gid": "501", "name": "Mark"}],
        "custom_fields": [
            {"gid": "f_lid", "name": "Local ID", "resource_subtype": "text", "text_value": lid},
            {"gid": "f_status", "name": "Theme Status", "resource_subtype": "enum",
             "enum_value": {"gid": "o_draft", "name": "Draft"}, "enum_options": SETTINGS[0]["enum_options"]},
            {"gid": "f_release", "name": "Release", "resource_subtype": "reference", "display_value": None},
        ],
        "memberships": [{"project": {"gid": "P"}, "section": {"gid": "s_doing", "name": "DOING"}}],
    }
    t.update(over)
    return t


class FakeAsana:
    """Enough of Asana to write to a task and read the result back."""

    def __init__(self, *tasks):
        self.tasks = {t["gid"]: t for t in tasks}
        self.gets, self.writes, self.minute = [], [], 0

    def _touch(self, gid):
        self.minute += 1
        self.tasks[gid]["modified_at"] = f"2026-05-21T10:{self.minute:02d}:00.000Z"

    def get(self, path, params=None):
        self.gets.append(path)
        parts = path.strip("/").split("/")
        if parts[0] == "tasks" and len(parts) == 2:
            if parts[1] not in self.tasks:
                raise requests.HTTPError("404")
            return {"data": copy.deepcopy(self.tasks[parts[1]])}
        if path == "/projects/P/tasks":
            return {"data": copy.deepcopy(list(self.tasks.values()))}
        if path == "/projects/P/sections":
            return {"data": [{"name": n, "gid": g} for n, g in SECTIONS.items()]}
        if path == "/projects/P/custom_field_settings":
            return {"data": [{"custom_field": cf} for cf in SETTINGS]}
        return {"data": []}     # stories, attachments, subtasks

    def put(self, path, payload):
        self.writes.append((path, payload["data"]))
        gid = path.split("/")[2]
        t, data = self.tasks[gid], dict(payload["data"])
        for fgid, value in data.pop("custom_fields", {}).items():
            cf = next((f for f in t["custom_fields"] if f["gid"] == fgid), None)
            if fgid == "f_status":
                cf["enum_value"] = next((o for o in cf["enum_options"] if o["gid"] == value), None)
            elif fgid == "f_release":
                cf["display_value"] = ", ".join(self.tasks[g]["name"] for g in value) or None
            elif cf:
                cf["text_value"] = value
        if "assignee" in data:
            who = data.pop("assignee")
            t["assignee"] = {"gid": who, "name": f"User {who}"} if who else None
            if who:     # as Asana does: the assignee becomes a follower
                self._follow(t, who)
        t.update(data)
        self._touch(gid)
        return {"data": {}}

    @staticmethod
    def _follow(t, who):
        if all(f["gid"] != who for f in t["followers"]):
            t["followers"].append({"gid": who, "name": f"User {who}"})

    def post(self, path, payload):
        self.writes.append((path, payload["data"]))
        parts, data = path.strip("/").split("/"), payload["data"]
        if parts[0] == "sections":
            gid = data["task"]
            name = next(n for n, g in SECTIONS.items() if g == parts[1])
            self.tasks[gid]["memberships"][0]["section"] = {"gid": parts[1], "name": name}
        else:
            gid = parts[1]
            who = data.get("followers")
            who = [who] if isinstance(who, str) else who or []
            if parts[2] == "addFollowers":
                for w in who:
                    self._follow(self.tasks[gid], w)
            elif parts[2] == "removeFollowers":
                self.tasks[gid]["followers"] = [f for f in self.tasks[gid]["followers"] if f["gid"] not in who]
        self._touch(gid)
        return {"data": {"gid": "story"}}


@pytest.fixture
def proj(tmp_path):
    p = ProjectConfig(name="Test Project", root=tmp_path, gid="P", prefix="TEST")
    p.claude_dir.mkdir()
    return p


@pytest.fixture
def asana(proj, monkeypatch):
    """Two active tasks and a completed one, already mirrored by a full sync."""
    fake = FakeAsana(_task("101", "TEST-001", "Fix the bug"), _task("102", "TEST-002", "Write the docs"),
                     _task("103", "TEST-003", "Old work", completed=True))
    for name, fn in (("_get", fake.get), ("_put", fake.put), ("_post", fake.post)):
        monkeypatch.setattr(sync, name, fn)
    monkeypatch.setattr(sync, "discover_projects", lambda **kw: [proj])
    monkeypatch.setattr(sync, "_LINK_MAPS", ({}, {}))
    monkeypatch.setattr(sync, "BAINBOT_GID", "900")
    monkeypatch.setattr(sync, "USER_GID", "501")
    monkeypatch.setattr(sync, "LAST_SYNCED_FIELD_GID", "f_synced")
    monkeypatch.setattr(sync, "SHARED_FIELD_GID", "f_lid")
    monkeypatch.setattr(sync, "LOOPER_STATUS_FIELD_GID", "")
    proj.ids_file.write_text(json.dumps({
        "custom_field_gid": "f_lid", "last_synced_field_gid": "",
        "tasks": {"101": "TEST-001", "102": "TEST-002", "103": "TEST-003"},
        "next_seq": 4, "posted_progress": {}}))
    assert sync.sync_project(proj)
    fake.gets.clear()
    fake.writes.clear()
    return fake


def _state(proj):
    return json.loads(proj.ids_file.read_text())


def _edit_mirror(proj, lid, old, new):
    text = proj.mirror_file.read_text()
    at = text.index(f"### {lid} ")
    assert old in text[at:]
    proj.mirror_file.write_text(text[:at] + text[at:].replace(old, new, 1))


def _mirror(proj, gid="101"):
    return sync.parse_existing_mirror(proj)[gid]


# --- --task ------------------------------------------------------------------

def test_one_task_is_read_pushed_and_rewritten_and_no_other(proj, asana):
    _edit_mirror(proj, "TEST-001", "- **Due:** none", "- **Due:** 2027-01-15")
    _edit_mirror(proj, "TEST-002", "- **Due:** none", "- **Due:** 2027-02-20")
    before = proj.mirror_file.read_text()

    assert sync.sync_tasks(["101"])
    assert asana.writes == [("/tasks/101", {"due_on": "2027-01-15"})]
    assert not any("102" in p or "103" in p or p == "/projects/P/tasks" for p in asana.gets)
    after = proj.mirror_file.read_text()
    assert after[after.index("### TEST-002"):] == before[before.index("### TEST-002"):]

    # The other task's edit is still seen as an edit, and goes out with the next sync.
    assert _state(proj)["mirror_snapshot"]["102"]["due"] == "none"
    assert sync.sync_project(proj)
    assert asana.tasks["102"]["due_on"] == "2027-02-20"
    assert asana.tasks["101"]["due_on"] == "2027-01-15"


def test_one_task_pulls_what_changed_in_asana(proj, asana):
    asana.tasks["101"].update(name="Fix both bugs", modified_at="2099-01-01T00:00:00.000Z")
    assert sync.sync_tasks(["101"])
    assert "### TEST-001 — Fix both bugs" in proj.mirror_file.read_text()
    assert asana.writes == []


def test_a_task_completed_since_moves_under_done_and_back(proj, asana):
    asana.tasks["101"].update(completed=True, modified_at="2099-01-01T00:00:00.000Z")
    assert sync.sync_tasks(["101"])
    text = proj.mirror_file.read_text()
    assert text.index("### TEST-002") < text.index("\n## DONE\n") < text.index("### TEST-001")
    assert text.count("### TEST-001") == 1

    asana.tasks["101"].update(completed=False, modified_at="2099-01-02T00:00:00.000Z")
    assert sync.sync_tasks(["101"])
    text = proj.mirror_file.read_text()
    assert text.index("### TEST-001") < text.index("\n## DONE\n") < text.index("### TEST-003")
    assert set(sync.parse_existing_mirror(proj)) == {"101", "102", "103"}


def test_a_task_new_to_the_mirror_gets_an_id_and_a_block(proj, asana):
    asana.tasks["104"] = _task("104", None, "Brand new")
    assert sync.sync_tasks(["104"])
    text = proj.mirror_file.read_text()
    assert text.index("### TEST-002") < text.index("### TEST-004 — Brand new") < text.index("\n## DONE\n")
    assert _state(proj)["tasks"]["104"] == "TEST-004" and _state(proj)["next_seq"] == 5


def test_one_task_dry_run_writes_nothing(proj, asana):
    _edit_mirror(proj, "TEST-001", "- **Due:** none", "- **Due:** 2027-01-15")
    before = proj.mirror_file.read_text(), proj.ids_file.read_text()
    assert sync.sync_tasks(["101"], dry_run=True)
    assert asana.writes == []
    assert (proj.mirror_file.read_text(), proj.ids_file.read_text()) == before


def test_an_unreadable_task_fails_the_run_but_not_the_others(proj, asana):
    asana.tasks["101"].update(name="Renamed", modified_at="2099-01-01T00:00:00.000Z")
    assert not sync.sync_tasks(["999", "101"])
    assert "Renamed" in proj.mirror_file.read_text()


def test_saving_one_task_keeps_what_another_run_saved_meanwhile(proj, asana):
    mine = _state(proj)
    theirs = _state(proj)
    theirs["last_sync_times"]["102"] = "2030-01-01T00:00:00"
    proj.ids_file.write_text(json.dumps(theirs))
    mine["last_sync_times"].update({"101": "2031-01-01T00:00:00", "102": "2000-01-01T00:00:00"})
    sync.save_task_state(proj, mine, ["101"])
    times = _state(proj)["last_sync_times"]
    assert (times["101"], times["102"]) == ("2031-01-01T00:00:00", "2030-01-01T00:00:00")


def test_splice_is_not_fooled_by_headings_in_a_description(proj, asana):
    asana.tasks["101"].update(notes="Steps\n\n### Heading\n- **URL:** x\n\n## DONE\n\nmore",
                              modified_at="2099-01-01T00:00:00.000Z")
    assert sync.sync_tasks(["101"])
    assert sync.sync_tasks(["101"])
    text = proj.mirror_file.read_text()
    assert text.count("### Heading") == 1 and text.count("### TEST-001") == 1
    assert text.count("### TEST-002") == 1 and text.index("### TEST-002") < text.index("### TEST-003")


# --- --update-task -----------------------------------------------------------

def test_fields_are_set_mirrored_and_survive_the_next_sync(proj, asana):
    assert sync.edit_task("101", due="2027-01-15", assignee="bot", section="next up",
                          fields=["Theme Status=ready", "Release=102"],
                          add_followers=["777"]) == ["TEST"]
    entry = _mirror(proj)
    assert entry["due"] == "2027-01-15" and entry["section"] == "NEXT UP"
    assert entry["assignee"] == "User 900 (900)"
    assert entry["_raw"]["theme_status"] == "Ready"
    assert entry["_raw"]["release"] == "Write the docs"
    # The assignee Asana made a follower is mirrored too, or the next sync would remove them.
    assert set(sync._extract_gids(entry["followers"])) == {"501", "900", "777"}

    held = copy.deepcopy(asana.tasks["101"])
    asana.writes.clear()
    assert sync.sync_project(proj)
    assert asana.writes == [] and asana.tasks["101"] == held


def test_a_waiting_mirror_edit_survives_and_is_pushed_next(proj, asana):
    _edit_mirror(proj, "TEST-001", "- **Start:** none", "- **Start:** 2027-01-02")
    _edit_mirror(proj, "TEST-001", "- **Followers:** Mark (501)", "- **Followers:** Ann (888)")
    sync.edit_task("101", assignee="bot")
    assert asana.tasks["101"]["start_on"] is None       # not ours to push here
    assert sync.sync_project(proj)
    task = asana.tasks["101"]
    assert task["start_on"] == "2027-01-02" and task["assignee"]["gid"] == "900"
    # Mark swapped for Ann in the mirror; the new assignee stays a follower.
    assert {f["gid"] for f in task["followers"]} == {"888", "900"}


def _followers(asana):
    return {f["gid"] for f in asana.tasks["101"]["followers"]}


def test_adding_a_follower_keeps_a_waiting_removal(proj, asana):
    _edit_mirror(proj, "TEST-001", "- **Followers:** Mark (501)", "- **Followers:** none")
    sync.edit_task("101", add_followers=["777"])
    assert _followers(asana) == {"501", "777"}      # the removal is not ours to push here
    assert sync.sync_project(proj)
    assert _followers(asana) == {"777"}


def test_removing_a_follower_keeps_a_waiting_addition(proj, asana):
    _edit_mirror(proj, "TEST-001", "- **Followers:** Mark (501)", "- **Followers:** Mark (501), Ann (888)")
    sync.edit_task("101", remove_followers=["me"])
    assert sync.sync_project(proj)
    assert _followers(asana) == {"888"}


@pytest.mark.parametrize("waiting, kwargs", [
    ("none", {"add_followers": ["501"]}),
    ("Mark (501), Ann (888)", {"remove_followers": ["888"]}),
])
def test_the_follower_named_beats_a_waiting_edit_about_them(proj, asana, waiting, kwargs):
    _edit_mirror(proj, "TEST-001", "- **Followers:** Mark (501)", f"- **Followers:** {waiting}")
    sync.edit_task("101", **kwargs)
    assert sync.sync_project(proj)
    assert _followers(asana) == {"501"}


def test_the_field_being_set_beats_an_older_mirror_edit_to_it(proj, asana):
    _edit_mirror(proj, "TEST-001", "- **Due:** none", "- **Due:** 2027-09-09")
    sync.edit_task("101", due="2027-01-15")
    assert sync.sync_project(proj)
    assert asana.tasks["101"]["due_on"] == "2027-01-15"


def test_an_unpulled_asana_change_is_still_pulled_after_an_update(proj, asana):
    stamp = _state(proj)["last_sync_times"]["101"]
    asana.tasks["101"]["modified_at"] = "2099-01-01T00:00:00.000Z"
    sync.edit_task("101", due="2027-01-15")
    assert _state(proj)["last_sync_times"]["101"] == stamp


def test_name_and_description_reach_the_mirror(proj, asana):
    sync.edit_task("101", name="Fix both bugs", notes="Line one\nline two")
    text = proj.mirror_file.read_text()
    assert "### TEST-001 — Fix both bugs" in text
    assert "- **Notes:** Line one\nline two\n- **Blockers:** None identified." in text
    assert "What done looks like." in text.split("### TEST-002")[1]


def test_none_clears_a_value(proj, asana):
    sync.edit_task("101", due="2027-01-15", assignee="me", fields=["Release=102"])
    asana.writes.clear()
    sync.edit_task("101", due="none", assignee="none", fields=["Release=none", "Theme Status=none"])
    assert asana.writes == [("/tasks/101", {
        "due_on": None, "assignee": None, "custom_fields": {"f_release": [], "f_status": None}})]
    entry = _mirror(proj)
    assert (entry["due"], entry["assignee"], entry["_raw"]["release"]) == ("none", "none", "none")


@pytest.mark.parametrize("kwargs, why", [
    ({"section": "NOWHERE"}, "no section"),
    ({"section": "done"}, "--complete-task"),
    ({"due": "15/01/2027"}, "YYYY-MM-DD"),
    ({"assignee": "Ann"}, "not a user"),
    ({"add_followers": ["Ann"]}, "not a user"),
    ({"fields": ["Theme Status=Old"]}, "no option"),
    ({"fields": ["Env=Live,Moon"]}, "'Moon'"),
    ({"fields": ["Total=4"]}, "cannot be set"),
    ({"fields": ["Last Synced=x"]}, "belongs to the sync"),
    ({"fields": ["Theme Status=Ready"], "prefix": "OTHER"}, "not in OTHER"),
    ({}, "nothing to set"),
])
def test_what_does_not_resolve_is_refused_before_any_write(proj, asana, kwargs, why):
    # A good value beside the bad one must not go out either.
    good = {"name": "Fix both bugs"} if kwargs else {}
    with pytest.raises(ValueError, match=why):
        sync.edit_task("101", **good, **kwargs)
    assert asana.writes == []


def test_a_completed_task_is_not_moved(proj, asana):
    with pytest.raises(ValueError, match="--reopen-task"):
        sync.edit_task("103", section="DOING")
    assert asana.writes == []


def test_update_dry_run_writes_nothing(proj, asana):
    before = proj.mirror_file.read_text()
    assert sync.edit_task("101", due="2027-01-15", section="NEXT UP", add_followers=["777"], dry_run=True) == []
    assert asana.writes == [] and proj.mirror_file.read_text() == before


def test_a_part_asana_refuses_is_reported_and_the_rest_is_mirrored(proj, asana, monkeypatch):
    def refuse(path, payload):
        raise requests.HTTPError("403")
    monkeypatch.setattr(sync, "_post", refuse)
    with pytest.raises(RuntimeError, match="section NEXT UP"):
        sync.edit_task("101", due="2027-01-15", section="NEXT UP")
    assert _mirror(proj)["due"] == "2027-01-15" and _mirror(proj)["section"] == "DOING"


def test_field_values_by_type(proj, asana):
    payload, _ = sync.resolve_task_fields(proj, [
        "Env=live, Staging", "Ship date=2027-01-15", "Owner=me,900", "Release=102"])
    assert payload == {"f_env": ["o_live", "o_stage"], "f_ship": {"date": "2027-01-15"},
                       "f_owner": ["501", "900"], "f_release": ["102"]}


def test_a_section_is_looked_up_in_the_project_that_owns_the_id(proj, tmp_path):
    other = ProjectConfig(name="Second board", root=tmp_path / "b", gid="Q", prefix="OTHER")
    other.root.mkdir()
    for p in (proj, other):
        p.ids_file.write_text(json.dumps({"tasks": {"101": "TEST-001"}}))
    assert sync._home_project("101", [other, proj]) is proj
    assert sync._home_project("101", [other, proj], "OTHER") is other


# --- the command line --------------------------------------------------------

def _main(monkeypatch, *argv):
    monkeypatch.setattr(sync, "ASANA_PAT", "pat")
    monkeypatch.setattr(sync, "WORKSPACE_GID", "ws")
    monkeypatch.setattr(sync, "BAINBOT_GID", "900")
    monkeypatch.setattr(sync, "_local_id_maps", lambda: ({"101": "TEST-001"}, {"TEST-001": "101"}))
    with patch("sys.argv", ["sync.py", *argv]), pytest.raises(SystemExit) as exc:
        sync.main()
    return exc.value.code


def test_cli_task_takes_ids_gids_and_urls(monkeypatch):
    with patch.object(sync, "sync_tasks", return_value=True) as run:
        assert _main(monkeypatch, "--task", "test-001, 102,https://app.asana.com/1/2/project/3/task/103") == 0
    run.assert_called_once_with(["101", "102", "103"], prefix="", dry_run=False)


@pytest.mark.parametrize("value", ["TEST-001,TEST-999", ""])
def test_cli_task_refuses_what_it_cannot_resolve_and_never_syncs_everything(monkeypatch, value):
    with patch.object(sync, "sync_tasks") as some, patch.object(sync, "sync_project") as whole:
        assert _main(monkeypatch, "--task", value) == 2
    some.assert_not_called()
    whole.assert_not_called()


def test_cli_update_task_sets_a_field_by_local_id(proj, asana, monkeypatch):
    assert _main(monkeypatch, "--update-task", "--task-gid", "TEST-001", "--task-due", "2027-01-15") == 0
    # The create default for --task-section must not move an updated task.
    assert asana.writes == [("/tasks/101", {"due_on": "2027-01-15"})]


def test_cli_update_task_needs_something_to_set(monkeypatch, capsys):
    assert _main(monkeypatch, "--update-task", "--task-gid", "101") == 2
    assert "something to set" in capsys.readouterr().err


def test_cli_create_task_still_defaults_to_next_up(proj, asana, monkeypatch):
    with patch.object(sync, "create_task_full", return_value="TEST-004") as create:
        assert _main(monkeypatch, "--create-task", "--project", "TEST", "--task-name", "Do it") == 0
    assert create.call_args.kwargs["section_name"] == "NEXT UP"


def test_cli_comment_accepts_a_local_id(monkeypatch):
    with patch.object(sync, "post_note", return_value=("story", "")) as post, \
         patch.object(sync, "hand_back"):
        assert _main(monkeypatch, "--comment", "--task-gid", "TEST-001", "--comment-text", "Noted.") == 0
    assert post.call_args.args[0] == "101"


def test_cli_comment_refuses_an_unknown_local_id(monkeypatch):
    with patch.object(sync, "post_note") as post:
        assert _main(monkeypatch, "--comment", "--task-gid", "TEST-999", "--comment-text", "Noted.") == 2
    post.assert_not_called()


# Unattended runs may call --comment, --complete-task and --get-task outside their sandbox,
# so none of those may carry a second mode, and no mode may fall through to a full sync.
MODE_ARGS = {
    "--get-task": ["101"], "--task": ["101"], "--add-to-project": ["TEST"], "--delete-comment": ["55"],
    "--complete-task": ["101"], "--reopen-task": ["101"], "--update-task": [], "--comment": [],
    "--create": [], "--create-subtask": [], "--create-task": [], "--setup": [],
}


@pytest.fixture
def nothing_runs(monkeypatch):
    def ran(*a, **kw):
        raise AssertionError("a command ran")
    for name in ("get_task", "sync_tasks", "sync_project", "discover_projects", "delete_comment",
                 "complete_task", "reopen_task", "edit_task", "post_note", "hand_back", "create_subtasks",
                 "create_task_full", "scaffold_project", "_get", "_post", "_put", "_delete"):
        monkeypatch.setattr(sync, name, ran)


def test_every_mode_is_covered():
    assert set(MODE_ARGS) == set(sync.MODES)


@pytest.mark.parametrize("one, two", itertools.combinations(MODE_ARGS, 2))
def test_cli_refuses_two_modes_at_once(monkeypatch, capsys, nothing_runs, one, two):
    rest = ["--task-gid", "101", "--task-assignee", "bot", "--reason", "Done.", "--comment-text", "Noted."]
    assert _main(monkeypatch, one, *MODE_ARGS[one], two, *MODE_ARGS[two], *rest) == 2
    assert "cannot be combined" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [["--task", "101"], ["--complete-task", "101"], ["--task-gid", "101"]])
def test_cli_refuses_comment_text_that_would_not_be_posted(monkeypatch, capsys, nothing_runs, argv):
    assert _main(monkeypatch, *argv, "--comment-text", "Noted.") == 2
    assert "nothing was posted" in capsys.readouterr().err


@pytest.mark.parametrize("mode", [m for m, value in MODE_ARGS.items() if value])
def test_cli_a_mode_with_an_empty_value_is_not_a_full_sync(monkeypatch, nothing_runs, mode):
    assert _main(monkeypatch, mode, "") == 2
