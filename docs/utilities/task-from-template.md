---
tags: [utility, asana, tasks, workflow]
god: hermes
command: python3 studio/scripts/task_from_template.py
description: Create an Asana task with nested, ordered subtasks from a YAML template, for checklists that repeat such as a release test. Fills placeholders and splices in items specific to this run.
---

# Task From Template

Builds one Asana task and its whole tree of subtasks from a YAML file, via bainbot. Use it for a
checklist that repeats, such as testing a release: the template holds the steps that never change,
and a second file holds the ones specific to this run.

For a single task use [new-task](new-task.md). For a few plain steps under a task that already
exists, where the order does not matter, use [new-subtask](new-subtask.md).

## Usage

Preview first, then run the same command without `--dry-run`:

```bash
python3 studio/scripts/task_from_template.py release-test.yaml \
  --project KF-WEB --var version=2.13.0 --items release-items.yaml --dry-run
```

Add the template's subtasks to a task that already exists, instead of creating one:

```bash
python3 studio/scripts/task_from_template.py release-test.yaml \
  --under {TASK_GID} --var version=2.13.0
```

## Template format

```yaml
name: "Test release {version} on staging"
notes: |
  Work through the steps in order. Done when every one is ticked.
numbered: true              # prefix the top-level subtasks with 1., 2., ...
subtasks:
  - name: Check the pipeline
    notes: |
      The {version} build is green.
    numbered: true          # number this subtask's own children too
    subtasks:               # optional, nested to any depth
      - name: Staging shows the new version
      - name: The field groups are in sync
  - insert: items           # the entries of the --items file go here
  - name: Run the smoke test
```

| Key | Where | Meaning |
|---|---|---|
| `name` | task and every subtask | Title. Required, except that `--under` ignores the top-level one |
| `notes` | task and every subtask | Description. Optional |
| `numbered` | task and every subtask | Number the direct children. Default false; not inherited by deeper levels |
| `subtasks` | task and every subtask | List of children. Optional |
| `insert: items` | top-level `subtasks` only | Replaced by the entries of the `--items` file |

### Items

The `--items` file is a YAML list of subtasks in the same format:

```yaml
- name: The new booking form sends an email
- name: The menu closes on Escape
  notes: Try it on a phone too.
```

Its entries take the place of `- insert: items` and are numbered in sequence with the rest.
Without `--items` that line is dropped. If the template has no `insert: items` line, the items
are not added and nothing says so.

### Placeholders

`{word}` in any name or notes is filled from `--var word=value`. Repeat `--var` for each one.

- A placeholder with no matching `--var` stops the script and names the missing key.
- Only letters, digits and underscores between braces count, so JSON such as `{"a": 1}` is left
  alone. Code such as `{id}` does look like a placeholder and cannot be escaped.
- Quote a YAML value that starts with `{`, or YAML reads it as a mapping.

## Options

```
TEMPLATE               The YAML template (required)
--project PREFIX       Project for the new task. Required unless --under is given
--var KEY=VALUE        Fill {KEY}. Repeatable
--items FILE           YAML list spliced in at "- insert: items"
--section NAME         Section for the new task (default: NEXT UP)
--due YYYY-MM-DD       Due date of the new task
--assignee GID         Assignee of the new task (default: Mark). A GID only.
                       Never 'me' or 'bot', see the notes below
--blocks TASK_GID      The new task blocks this task
--under TASK_GID       Add the subtasks to this task and create no parent.
                       --project, --section, --due, --assignee and --blocks are ignored
--dry-run              Print the titles as a tree and write nothing to Asana
```

## Behaviour

- The parent is created by the same code as `sync.py --create-task`: it gets a local ID and a
  mirror entry, and the title and description rules in [new-task](new-task.md) apply to it.
- Subtasks are assigned to nobody, belong to no project and stay out of the mirror.
- Never pass `--assignee me` or `--assignee bot`. They go to Asana as typed. Asana reads `me` as
  the bainbot account, so the task goes to DevBot and the looper works it. `bot` fails after the
  task has been created, which leaves it with no subtasks. Omit the flag for Mark, or pass a GID.
- Subtasks appear in Asana in template order. Asana puts each new subtask at the top, so the
  script places every one after the one before it. With `--under`, they follow the subtasks
  already there, and numbering still starts at 1.
- Nothing is rolled back. A failure part-way, including a missing `--var` used only in a late
  subtask, leaves what was already created.
- `--dry-run` finds a missing `--var` anywhere in the tree. It does not check the section name or
  the title and description rules, which can still refuse the real run before anything is created.

## Tests

`studio/tests/test_task_from_template.py` covers the placeholders, the items splice, and the order,
nesting and numbering of the Asana calls.
