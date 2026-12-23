import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import task_from_template as tft


@pytest.fixture
def posts(monkeypatch):
    """Record every sync._post; each new subtask gets gid s1, s2, ..."""
    calls = []

    def fake_post(path, body):
        calls.append((path, body["data"]))
        created = sum(p.endswith("/subtasks") for p, _ in calls)
        return {"data": {"gid": f"s{created}"}}

    monkeypatch.setattr(tft.sync, "_post", fake_post)
    return calls


def create(entries, numbered=False, dry_run=False, **variables):
    tft.create_subtasks("parent", entries, tft._Vars(variables), numbered, dry_run)


def test_fill_replaces_placeholders():
    assert tft.fill("Test {version} on {site}", tft._Vars(version="2.13.0", site="staging")) \
        == "Test 2.13.0 on staging"
    assert tft.fill(None, tft._Vars()) == ""


def test_fill_missing_var_fails_and_names_it():
    with pytest.raises(SystemExit, match=r"\{version\}.*--var version="):
        tft.fill("Test {version}", tft._Vars(site="staging"))


def test_fill_leaves_json_braces_alone():
    text = 'POST {"a": {"b": 1}, "c": {}} for {version}'
    assert tft.fill(text, tft._Vars(version="2.0")) == 'POST {"a": {"b": 1}, "c": {}} for 2.0'


def test_expand_splices_items_where_the_template_says():
    first, last = {"name": "first"}, {"name": "last"}
    items = [{"name": "x"}, {"name": "y"}]
    template = [first, {"insert": "items"}, last]
    assert tft.expand(template, items) == [first, *items, last]
    assert tft.expand(template, []) == [first, last]
    assert tft.expand([first, last], items) == [first, last]


def test_create_subtasks_pins_each_one_after_the_last(posts):
    create([{"name": "a", "notes": "For {version}\n"}, {"name": "b"}, {"name": "c"}], version="2.0")
    assert posts == [
        ("/tasks/parent/subtasks", {"name": "a", "notes": "For 2.0"}),
        ("/tasks/s1/setParent", {"parent": "parent", "insert_before": None}),
        ("/tasks/parent/subtasks", {"name": "b", "notes": ""}),
        ("/tasks/s2/setParent", {"parent": "parent", "insert_after": "s1"}),
        ("/tasks/parent/subtasks", {"name": "c", "notes": ""}),
        ("/tasks/s3/setParent", {"parent": "parent", "insert_after": "s2"}),
    ]


def test_create_subtasks_nested_children_keep_their_own_order(posts):
    create([{"name": "a", "subtasks": [{"name": "a1"}, {"name": "a2"}]}, {"name": "b"}])
    assert [(path, data["name"]) for path, data in posts if path.endswith("/subtasks")] == [
        ("/tasks/parent/subtasks", "a"),
        ("/tasks/s1/subtasks", "a1"),
        ("/tasks/s1/subtasks", "a2"),
        ("/tasks/parent/subtasks", "b"),
    ]
    assert [(path, data) for path, data in posts if path.endswith("/setParent")] == [
        ("/tasks/s1/setParent", {"parent": "parent", "insert_before": None}),
        ("/tasks/s2/setParent", {"parent": "s1", "insert_before": None}),
        ("/tasks/s3/setParent", {"parent": "s1", "insert_after": "s2"}),
        # b follows its sibling a, not the child created just before it.
        ("/tasks/s4/setParent", {"parent": "parent", "insert_after": "s1"}),
    ]


def test_create_subtasks_numbering_is_per_level(posts):
    create([{"name": "a", "subtasks": [{"name": "plain"}]},
            {"name": "b", "numbered": True, "subtasks": [{"name": "counted"}]}], numbered=True)
    assert [data["name"] for path, data in posts if path.endswith("/subtasks")] \
        == ["1. a", "plain", "2. b", "1. counted"]


def test_create_subtasks_dry_run_prints_the_tree_and_posts_nothing(posts, capsys):
    create([{"name": "a", "subtasks": [{"name": "a1"}]}, {"name": "b"}], numbered=True, dry_run=True)
    assert posts == []
    assert capsys.readouterr().out == "  - 1. a\n    - a1\n  - 2. b\n"
