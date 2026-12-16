#!/usr/bin/env python3
"""
Studio Postman — async message passing between agents and projects.

Send a message:
    from studio.postman import send
    send(to='studio', subject='Build failed', body='Details here',
         sender='hephaestus', project='nore', priority='high')

    # or CLI:
    python3 studio/postman.py send --to studio --subject "Build failed" \
        --body "Details here" --sender hephaestus --project nore --priority high

Ask the studio for work (bug, feature, decision). Creates a BSTD task at once:
    python3 studio/postman.py request --sender WPTR --type bug \\
        --subject "Stop X doing Y" --body "What, done when, where"

Archive a message once it has an outcome:
    python3 studio/postman.py archive MSG_ID --task BSTD-960

Morning digest (run by Hermes):
    python3 studio/postman.py sweep
"""

import json
import os
import re
import sys
import uuid
import subprocess
import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from dotenv import load_dotenv

LOG_FILE = Path(__file__).resolve().parent / 'postman.log'


def _log(event: str, **fields):
    ts = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    parts = [f"[{ts}] {event}"] + [f"{k}={v}" for k, v in fields.items() if v]
    with LOG_FILE.open('a') as f:
        f.write(' '.join(parts) + '\n')

load_dotenv(Path(__file__).resolve().parent / '.env')

STUDIO_ROOT   = Path(__file__).resolve().parents[1]
SCAN_ROOTS    = [Path(p) for p in os.getenv('STUDIO_SCAN_ROOTS', '').split(':') if p]
VALID_TYPES   = {'event', 'handoff', 'alert', 'report', 'note'}
VALID_PRIORITIES = {'low', 'normal', 'high', 'urgent'}
REQUEST_TYPES = ('bug', 'feature', 'decision')

STUDIO_PREFIX = 'BSTD'
STUDIO_NAMES  = {'studio', 'mark', 'bstd', 'bain-studio'}

# Messages sent from this date on need an outcome before they can be archived. One found in
# processed/ without it was moved by hand, and the sweep puts it back.
OUTCOME_REQUIRED_SINCE = '2026-12-16'
UNREAD_AFTER = timedelta(hours=24)


# ---------------------------------------------------------------------------
# Inbox resolution
# ---------------------------------------------------------------------------

def _studio_inbox() -> Path:
    inbox = STUDIO_ROOT / 'studio' / 'inbox'
    inbox.mkdir(parents=True, exist_ok=True)
    return inbox


def _registry_path(project: str):
    """Project path for a registered prefix (e.g. ASP).

    Asks studio/registry.py, which reads the registry outside this repo and
    falls back to docs/projects/*.md while that migration is in progress.
    See ADR 021 and BSTD-875.
    """
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import registry as _registry
        return _registry.path_for(project, repo_root=STUDIO_ROOT)
    except Exception:
        # Never let identity resolution take postman down: fall back to the
        # frontmatter scan this function used to do.
        for doc in (STUDIO_ROOT / 'docs' / 'projects').glob('*.md'):
            meta, _ = _parse_message(doc)
            if meta.get('prefix', '').upper() == project.upper() and meta.get('path'):
                return Path(meta['path'])
        return None


def _registry_entries():
    """(prefix, path) for every registered project with a path."""
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import registry as _registry
        entries, _ = _registry.load(repo_root=STUDIO_ROOT)
    except Exception as e:
        print(f'[postman] registry unavailable: {e}', file=sys.stderr)
        return []
    return [(e.get('prefix', ''), Path(e['path']).expanduser())
            for e in entries.values() if e.get('path')]


def _project_dir(name: str):
    """A project's directory from its registered prefix or its exact folder name.

    Never walks the scan roots and never matches part of a name: the old rglob took minutes
    and let 'bd' match 'bd-search' (BSTD-846). Folder names cover projects that are not
    registered, such as bain-tools, down to two levels below a scan root.
    """
    registered = _registry_path(name)
    if registered and registered.is_dir():
        return registered
    slug = name.strip().lower()
    if not slug or '/' in slug or slug.startswith('.'):
        return None
    for _, path in _registry_entries():
        if path.name.lower() == slug and path.is_dir():
            return path
    for root in SCAN_ROOTS:
        for candidate in (root / slug, *sorted(root.glob(f'*/{slug}'))):
            if (candidate / '.git').exists() or (candidate / 'CLAUDE.md').is_file():
                return candidate
    return None


def _project_inbox(project: str):
    """The inbox for a project prefix or folder name, or None when it is unknown."""
    if project.strip().lower() in STUDIO_NAMES:
        return _studio_inbox()
    root = _project_dir(project)
    if not root:
        return None
    if root.resolve() == STUDIO_ROOT.resolve():
        return _studio_inbox()
    return root / '.claude' / 'inbox'


def _resolve_inbox(to: str, project: str) -> Path:
    """Return the inbox for the recipient.

    `to` decides. `project` only says what the message is about, except when `to` is an agent
    name (hephaestus, hermes), which has no inbox of its own: then it is the project's.
    Raises ValueError rather than guessing.
    """
    for name in (to, project):
        inbox = _project_inbox(name) if name else None
        if inbox:
            return inbox
    prefixes = ', '.join(sorted(p for p, _ in _registry_entries() if p))
    raise ValueError(f"no inbox for --to {to!r}" + (f" or --project {project!r}" if project else '')
                     + f". Use 'studio', a project folder name, or a prefix: {prefixes}")


def _find_all_inboxes():
    """Every existing inbox: the studio's, each registered project's, and any within two
    levels of a scan root."""
    candidates = [_studio_inbox(), STUDIO_ROOT / '.claude' / 'inbox']
    candidates += [path / '.claude' / 'inbox' for _, path in _registry_entries()]
    for root in SCAN_ROOTS:
        for pattern in ('.claude/inbox', '*/.claude/inbox', '*/*/.claude/inbox'):
            candidates += sorted(root.glob(pattern))
    inboxes, seen = [], set()
    for inbox in candidates:
        try:
            st = inbox.stat()
        except OSError:
            continue
        # By inode, not path: some projects are reachable through a bind mount too
        if inbox.is_dir() and (st.st_dev, st.st_ino) not in seen:
            seen.add((st.st_dev, st.st_ino))
            inboxes.append(inbox)
    return inboxes


def _inbox_owner(inbox: Path) -> str:
    """Short label for whose inbox this is: a prefix where there is one, else the folder."""
    root = inbox.resolve().parent.parent
    if root == STUDIO_ROOT.resolve() or inbox.resolve() == _studio_inbox().resolve():
        return 'studio'
    for prefix, path in _registry_entries():
        if path.resolve() == root:
            return prefix
    return root.name


# ---------------------------------------------------------------------------
# Send
# ---------------------------------------------------------------------------

def send(
    to: str,
    subject: str,
    body: str = '',
    *,
    sender: str = 'studio',
    project: str = '',
    msg_type: str = 'event',
    priority: str = 'normal',
) -> Path:
    """
    Write a message file to the appropriate inbox.
    Returns the path of the written file.
    """
    if msg_type not in VALID_TYPES:
        raise ValueError(f'type must be one of {VALID_TYPES}')
    if priority not in VALID_PRIORITIES:
        raise ValueError(f'priority must be one of {VALID_PRIORITIES}')

    msg_id  = f"msg-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}"
    sent_at = datetime.now(timezone.utc).isoformat(timespec='seconds')

    frontmatter = f"""---
id: {msg_id}
from: {sender}
project: {project or ''}
to: {to}
type: {msg_type}
subject: {subject}
priority: {priority}
sent_at: {sent_at}
---
"""
    content = frontmatter + (f"\n{body}\n" if body else '')

    inbox = _resolve_inbox(to, project)
    about = _project_inbox(project) if project else None
    if about and about != inbox:
        print(f"[postman] delivered to {to}, not {project}; use --to {project} to reach that "
              f"project's inbox", file=sys.stderr)
    inbox.mkdir(parents=True, exist_ok=True)
    dest  = inbox / f"{msg_id}.md"
    dest.write_text(content)
    _log('SEND', id=msg_id, from_=sender, to=to, project=project, priority=priority, subject=subject)

    # Immediate Slack alert for high/urgent
    if priority in ('high', 'urgent'):
        try:
            sys.path.insert(0, str(Path(__file__).parent))
            from notifier import notify
            posted = notify(
                body or subject,
                subject=subject,
                priority=priority,
                sender=sender,
                project=project,
            )
            # Posted now, so the sweep must not post it again. If it failed, the sweep retries.
            if posted:
                _stamp(dest, notified_at=_now())
        except Exception as e:
            print(f'[postman] Slack notify failed: {e}', file=sys.stderr)

    try:
        panes = ping(inbox, subject=subject, sender=sender, project=project)
        _log('PING', id=msg_id, panes=','.join(panes) or 'none')
        if not panes:
            print('[postman] no live Claude session for that inbox; message waits for /check-inbox',
                  file=sys.stderr)
    except Exception as e:
        print(f'[postman] ping failed: {e}', file=sys.stderr)

    return dest


# ---------------------------------------------------------------------------
# Ping — tell the live Claude session(s) that own an inbox that mail arrived
# ---------------------------------------------------------------------------

MAIL_MARK = '📬 '


def _tmux(*args) -> str:
    return subprocess.run(['tmux', *args], capture_output=True, text=True, timeout=5).stdout


def _project_root(inbox: Path) -> Path:
    """The project directory an inbox belongs to (.claude/inbox and studio/inbox both sit two levels down)."""
    return inbox.resolve().parent.parent


def _claude_panes(root: Path):
    """tmux panes running Claude Code with a working directory at or under `root`."""
    out = _tmux('list-panes', '-a', '-F',
                '#{pane_id}\t#{pane_tty}\t#{pane_current_command}\t#{pane_current_path}\t#{window_id}')
    panes = []
    for line in out.splitlines():
        parts = line.split('\t')
        if len(parts) != 5 or parts[2] != 'claude':
            continue
        path = Path(parts[3]).resolve()
        if path == root or root in path.parents:
            panes.append({'id': parts[0], 'tty': parts[1], 'window': parts[4]})
    return panes


def mark_window(window: str):
    """Prefix the window name with 📬, remembering the original so unmark can restore it."""
    name, auto = _tmux('display-message', '-p', '-t', window,
                       '#{window_name}\t#{automatic-rename}').strip().partition('\t')[::2]
    if name.startswith(MAIL_MARK):
        return
    _tmux('set-option', '-w', '-t', window, '@postman_name', name)
    _tmux('set-option', '-w', '-t', window, '@postman_auto', auto)
    _tmux('rename-window', '-t', window, MAIL_MARK + name)


def unmark_window(window: str):
    """Undo mark_window: restore the name, and automatic-rename if the window had it on."""
    name = _tmux('show-options', '-wqv', '-t', window, '@postman_name').strip()
    if not name:
        return
    auto = _tmux('show-options', '-wqv', '-t', window, '@postman_auto').strip()
    _tmux('rename-window', '-t', window, name)
    if auto == '1':
        _tmux('set-option', '-wu', '-t', window, 'automatic-rename')
    _tmux('set-option', '-wu', '-t', window, '@postman_name')
    _tmux('set-option', '-wu', '-t', window, '@postman_auto')


def ping(inbox: Path, *, subject: str, sender: str = '', project: str = '') -> list:
    """
    Alert every live Claude session working in the inbox's project: ring the pane's bell,
    mark its tmux window 📬, flash a message on attached tmux clients, and send a desktop
    notification. Claude itself sees the message on its next turn via the inbox-alert hook.
    Returns the ids of the panes alerted. Never raises for a missing tmux or notify-send.
    """
    if os.getenv('POSTMAN_NO_PING'):
        return []
    try:
        panes = _claude_panes(_project_root(inbox))
    except (OSError, subprocess.SubprocessError):
        panes = []
    label = f"{MAIL_MARK}{project or _project_root(inbox).name}: {subject} (from {sender})"
    for pane in panes:
        try:
            with open(pane['tty'], 'w') as tty:
                tty.write('\a')
        except OSError:
            pass
        mark_window(pane['window'])
    if panes:
        for client in _tmux('list-clients', '-F', '#{client_name}').split():
            _tmux('display-message', '-d', '8000', '-c', client, label)
    try:
        subprocess.run(['notify-send', '-u', 'normal', '-t', '8000', 'Postman', label],
                       capture_output=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        pass
    return [p['id'] for p in panes]


# ---------------------------------------------------------------------------
# Request — work for the studio goes straight to Asana
# ---------------------------------------------------------------------------

def _one_line(text: str) -> str:
    return ' '.join((text or '').split())


def request(subject: str, body: str, *, sender: str, req_type: str) -> str:
    """
    Create a BSTD task for a bug, feature request or decision, and log it for the next
    morning digest. Returns the task's local ID.

    It goes to Asana and not to an inbox because an inbox message can be read and archived
    without anyone acting on it. A decision is assigned to Mark, the rest to nobody:
    assigning one to DevBot is what makes the looper work it.
    sync.py's title and description limits apply; its refusal is passed on.
    """
    subject, sender = _one_line(subject), '-'.join(sender.split())
    if req_type not in REQUEST_TYPES:
        raise ValueError(f'type must be one of {REQUEST_TYPES}')
    if not (subject and sender and body.strip()):
        raise ValueError('a request needs a subject, a body and a sender')

    cmd = [sys.executable, str(STUDIO_ROOT / 'studio' / 'sync.py'), '--create-task',
           '--project', STUDIO_PREFIX, f'--task-name={subject}',
           f'--task-notes=Requested by {sender} ({req_type}).\n\n{body.strip()}']
    if req_type == 'decision':
        cmd.append('--task-assignee=me')
    r = subprocess.run(cmd, capture_output=True, text=True)
    output = r.stdout + r.stderr
    created = re.search(rf'Created: ({STUDIO_PREFIX}-\d+)\b', output)
    if not created:
        raise RuntimeError(f'no task created:\n{output.strip()}')
    gid = re.search(r'Task created in Asana: .*\((\d+)\)', output)
    _log('REQUEST', id=created.group(1), gid=gid.group(1) if gid else '',
         from_=sender, type=req_type, subject=subject)
    return created.group(1)


REQUEST_LINE = re.compile(r'^\[\S+\] REQUEST id=(?P<id>\S+)(?: gid=(?P<gid>\S+))? '
                          r'from_=(?P<sender>\S+) type=(?P<type>\S+) subject=(?P<subject>.*)$')


def _requests_since_last_digest() -> list:
    """Requests logged after the last digest that reached Slack."""
    found = []
    if LOG_FILE.exists():
        for line in LOG_FILE.read_text().splitlines():
            if re.match(r'^\[\S+\] DIGEST\b', line):
                found = []
            m = REQUEST_LINE.match(line)
            if m:
                found.append(m.groupdict())
    return found


# ---------------------------------------------------------------------------
# Archive — a message leaves the inbox only with an outcome
# ---------------------------------------------------------------------------

def _automated() -> bool:
    """True inside a headless Claude run (claude -p, the Agent SDK): looper, evals, webhook."""
    return os.getenv('CLAUDE_CODE_ENTRYPOINT', '').startswith('sdk')


def _task_exists(local_id: str) -> bool:
    prefix = local_id.rpartition('-')[0]
    for known, path in _registry_entries():
        if known.upper() != prefix:
            continue
        try:
            tasks = json.loads((path / 'asana-ids.json').read_text()).get('tasks', {})
        except (OSError, ValueError):
            return False
        return local_id in tasks.values()
    return False


def _find_message(ref: str) -> Path:
    name = Path(ref).name
    name = name if name.endswith('.md') else f'{name}.md'
    if not re.fullmatch(r'msg-[\w-]+\.md', name):
        raise ValueError(f'{ref!r} is not a message id')
    for inbox in _find_all_inboxes():
        for path in (inbox / name, inbox / 'processed' / name):
            if path.is_file():
                return path
    raise ValueError(f'no message {name} in any inbox')


def archive(ref: str, *, task: str = '', done: str = '', declined: str = '') -> Path:
    """
    Record what became of a message and move it to processed/. Exactly one outcome:
    the task that now carries it, what was done, or why it was declined.
    """
    if _automated():
        raise PermissionError('an automated run cannot archive messages; leave it for a '
                              'session Mark is in')
    task, done, declined = _one_line(task).upper(), _one_line(done), _one_line(declined)
    if sum(map(bool, (task, done, declined))) != 1:
        raise ValueError('give exactly one outcome: task, done or declined')
    if task and not _task_exists(task):
        raise ValueError(f'{task} is not a task in any registered project')
    outcome = f'task {task}' if task else f'done: {done}' if done else f'declined: {declined}'

    path = _find_message(ref)
    if not _parse_message(path)[0]:
        raise ValueError(f'{path} has no frontmatter to record an outcome in')
    _stamp(path, outcome=outcome, archived_at=_now())
    if path.parent.name != 'processed':
        dest = path.parent / 'processed' / path.name
        dest.parent.mkdir(exist_ok=True)
        path = path.rename(dest)
    _log('ARCHIVE', id=path.stem, outcome=outcome)
    return path


# ---------------------------------------------------------------------------
# Sweep (Hermes) — the morning digest
# ---------------------------------------------------------------------------

def _sent_at(path: Path, meta: dict) -> datetime:
    try:
        sent = datetime.fromisoformat(meta.get('sent_at', ''))
        return sent if sent.tzinfo else sent.replace(tzinfo=timezone.utc)
    except ValueError:
        return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)


def _archived_without_outcome(inboxes) -> list:
    found = []
    for inbox in inboxes:
        for path in sorted((inbox / 'processed').glob('msg-*.md')):
            meta, _ = _parse_message(path)
            if (meta and not meta.get('outcome')
                    and _sent_at(path, meta).strftime('%Y-%m-%d') >= OUTCOME_REQUIRED_SINCE):
                found.append((inbox, path))
    return found


# Slack rejects a section block over 3,000 characters. A digest that failed for length would
# grow and fail again every morning, so it is cut to fit.
DIGEST_MAX_CHARS = 2800


def _fit(body: str) -> str:
    """Drop whole lines from the end until the body fits, and say how many items went."""
    lines, dropped = body.split('\n'), 0
    while len('\n'.join(lines)) > DIGEST_MAX_CHARS:
        dropped += lines.pop().startswith('•')
    return '\n'.join(lines) + (f'\n…and {dropped} more' if dropped else '')


def _slack_escape(text: str) -> str:
    text = text if len(text) <= 150 else text[:149] + '…'
    return text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


def _digest(requests: list, unread: list, restored: list) -> tuple:
    """(subject, body) of the Slack digest."""
    def count(n, one, many):
        return f'{n} {one if n == 1 else many}'

    heads, blocks = [], []
    if requests:
        heads.append(count(len(requests), 'new request', 'new requests'))
        lines = []
        for r in requests:
            ref = f"<https://app.asana.com/0/0/{r['gid']}|{r['id']}>" if r['gid'] else r['id']
            lines.append(f"• {ref} {_slack_escape(r['subject'])} ({r['type']}, from {r['sender']})")
        blocks.append('*New requests, now in Asana*\n' + '\n'.join(lines))
    for label, head, items in (
            ('Unread for over a day', 'unread for over a day', unread),
            ('Put back: archived with no outcome', 'put back in the inbox', restored)):
        if items:
            heads.append(f"{count(len(items), 'message', 'messages')} {head}")
            blocks.append(f'*{label}*\n' + '\n'.join(
                f"• {owner} inbox: {_slack_escape(m.get('subject', '?'))} (from {m.get('from', '?')}, "
                f"sent {sent:%Y-%m-%d})" for owner, m, sent in items))
    return 'Studio inbox: ' + ', '.join(heads), _fit('\n\n'.join(blocks))


def sweep(dry_run: bool = False) -> int:
    """
    The morning digest: one Slack post listing new requests, messages unread for over a day,
    and messages put back because they were archived with no outcome. Nothing to say, no post.

    Sent as high priority, because notifier.py drops anything lower (SLACK_MIN_PRIORITY).
    That is also why messages are no longer posted one by one: normal ones never arrived.
    High/urgent messages still go out on their own when sent; one whose post failed, or that
    was written by hand, is posted here. Returns the number of Slack posts made (or due, on a
    dry run).
    """
    try:
        sys.path.insert(0, str(Path(__file__).parent))
        from notifier import notify
    except ImportError:
        print('[postman] notifier unavailable; nothing posted', file=sys.stderr)
        return 0

    inboxes = _find_all_inboxes()
    now = datetime.now(timezone.utc)
    posts = 0

    restored, restored_names = [], set()
    for inbox, path in _archived_without_outcome(inboxes):
        meta, _ = _parse_message(path)
        restored.append((_inbox_owner(inbox), meta, _sent_at(path, meta)))
        restored_names.add(path.name)
        if not dry_run:
            path.rename(inbox / path.name)
            _log('RESTORE', id=path.stem, subject=meta.get('subject', ''))

    unread = []
    for inbox in inboxes:
        for path in sorted(inbox.glob('msg-*.md')):
            meta, body = _parse_message(path)
            if not meta or path.name in restored_names:
                continue
            sent = _sent_at(path, meta)
            if now - sent > UNREAD_AFTER:
                unread.append((_inbox_owner(inbox), meta, sent))
            if meta.get('priority') not in ('high', 'urgent') or meta.get('notified_at'):
                continue
            if dry_run:
                print(f'[dry-run] would post: {path.name} — {meta.get("subject", "")}')
                posts += 1
            elif notify(body.strip() or meta.get('subject', ''), subject=meta.get('subject', ''),
                        priority=meta['priority'], sender=meta.get('from', 'studio'),
                        project=meta.get('project', '')):
                _stamp(path, notified_at=_now())
                _log('NOTIFY', id=path.stem, priority=meta['priority'], subject=meta.get('subject', ''))
                posts += 1
            else:
                # Left unstamped, so the next sweep retries it
                print(f'[postman] Slack notify failed for {path.name}', file=sys.stderr)

    requests = _requests_since_last_digest()
    if not (requests or unread or restored):
        return posts
    subject, body = _digest(requests, unread, restored)
    if dry_run:
        print(f'[dry-run] would post: {subject}\n{body}')
        return posts + 1
    if notify(body, subject=subject, priority='high', sender='hermes'):
        # Requests are counted from this line, so a failed post repeats them tomorrow
        _log('DIGEST', requests=len(requests), unread=len(unread), restored=len(restored))
        return posts + 1
    print('[postman] Slack digest failed', file=sys.stderr)
    return posts


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _stamp(path: Path, **fields):
    """Add fields as the last frontmatter lines."""
    text = path.read_text()
    if not text.startswith('---'):
        return
    close = text.find('\n---', 3)
    if close == -1:
        return
    lines = ''.join(f'\n{k}: {v}' for k, v in fields.items())
    path.write_text(text[:close] + lines + text[close:])


def _parse_message(path: Path):
    """Parse YAML frontmatter + body from a message file."""
    try:
        text = path.read_text()
        if not text.startswith('---'):
            return {}, text
        parts = text.split('---', 2)
        if len(parts) < 3:
            return {}, text
        meta = {}
        for line in parts[1].strip().splitlines():
            if ':' in line:
                k, _, v = line.partition(':')
                meta[k.strip()] = v.strip()
        return meta, parts[2]
    except Exception:
        return {}, ''


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _cmd_send(args):
    path = send(
        to=args.to,
        subject=args.subject,
        body=args.body,
        sender=args.sender,
        project=args.project,
        msg_type=args.type,
        priority=args.priority,
    )
    print(f'[postman] sent → {path}')


def _cmd_request(args):
    lid = request(args.subject, args.body, sender=args.sender, req_type=args.type)
    print(f'[postman] created {lid}; Mark sees it in the next morning digest')


def _cmd_archive(args):
    path = archive(args.message, task=args.task, done=args.done, declined=args.declined)
    print(f'[postman] archived → {path}')


def _cmd_sweep(args):
    n = sweep(dry_run=args.dry_run)
    print(f'[postman] sweep complete — {n} Slack post(s)')


def _cmd_unmark(args):
    pane = args.pane or os.getenv('TMUX_PANE')
    if not pane:
        print('[postman] not in tmux and no --pane given', file=sys.stderr)
        return
    unmark_window(_tmux('display-message', '-p', '-t', pane, '#{window_id}').strip())


def _cmd_log(args):
    if not LOG_FILE.exists():
        print('[postman] no log yet')
        return
    lines = LOG_FILE.read_text().splitlines()
    for line in lines[-args.n:]:
        print(line)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Studio Postman')
    sub = parser.add_subparsers(dest='cmd', required=True)

    p_send = sub.add_parser('send', help='Send a message')
    p_send.add_argument('--to',       required=True,            help='Recipient (studio, mark, hephaestus, …)')
    p_send.add_argument('--subject',  required=True,            help='Message subject')
    p_send.add_argument('--body',     default='',               help='Message body (markdown)')
    p_send.add_argument('--sender',   default='studio',         help='Sending agent')
    p_send.add_argument('--project',  default='',               help='Project prefix')
    p_send.add_argument('--type',     default='event',          choices=list(VALID_TYPES))
    p_send.add_argument('--priority', default='normal',         choices=list(VALID_PRIORITIES))
    p_send.set_defaults(func=_cmd_send)

    p_req = sub.add_parser('request', help='Ask the studio for work: creates a BSTD task')
    p_req.add_argument('--sender',  required=True,          help='Prefix of the project asking')
    p_req.add_argument('--type',    required=True,          choices=REQUEST_TYPES)
    p_req.add_argument('--subject', required=True,          help='Task title: a plain sentence, no label')
    p_req.add_argument('--body',    required=True,          help='Task description: what, done when, where')
    p_req.set_defaults(func=_cmd_request)

    p_arch = sub.add_parser('archive', help='Archive a message with its outcome')
    p_arch.add_argument('message',                          help='Message id or path')
    outcome = p_arch.add_mutually_exclusive_group(required=True)
    outcome.add_argument('--task',     default='', metavar='ID',   help='The task that now carries it')
    outcome.add_argument('--done',     default='', metavar='WHAT', help='What was done')
    outcome.add_argument('--declined', default='', metavar='WHY',  help='Why nothing will be done')
    p_arch.set_defaults(func=_cmd_archive)

    p_sweep = sub.add_parser('sweep', help='Post the morning digest to Slack')
    p_sweep.add_argument('--dry-run', action='store_true',      help='Print without dispatching')
    p_sweep.set_defaults(func=_cmd_sweep)

    p_unmark = sub.add_parser('unmark', help='Remove the 📬 marker from a tmux window')
    p_unmark.add_argument('--pane', default='',               help='tmux pane id (default: $TMUX_PANE)')
    p_unmark.set_defaults(func=_cmd_unmark)

    p_log = sub.add_parser('log', help='Show recent postman activity')
    p_log.add_argument('-n', type=int, default=20,              help='Number of lines to show')
    p_log.set_defaults(func=_cmd_log)

    args = parser.parse_args()
    try:
        args.func(args)
    except (ValueError, RuntimeError, PermissionError) as e:
        sys.exit(f'[postman] {e}')
