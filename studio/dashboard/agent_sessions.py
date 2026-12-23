"""The open Claude sessions on this machine: list them, read them, answer them.

Listing is session-status's own collect(), so this page and the terminal panel cannot
disagree. A conversation is read from the session's transcript. Everything sent goes
through the session's tmux pane, exactly as if Mark had typed it there.

Before any key is sent, the pane is checked again: Claude must be the program in front,
and the question must be the one the page showed. Otherwise a key meant for one prompt
could answer another, or land in a shell.
"""
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import re
import subprocess
import threading
import time
import uuid
from pathlib import Path

STUDIO = Path(__file__).resolve().parent.parent


def _load_session_status():
    loader = importlib.machinery.SourceFileLoader(
        'session_status', str(STUDIO / 'scripts' / 'session-status'))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader('session_status', loader))
    loader.exec_module(module)
    return module


status = _load_session_status()

TAIL_BYTES = 3 * 1024 * 1024   # transcripts reach many MB; the recent part is enough
MAX_ITEMS = 120
LIST_SECONDS = 2               # several windows poll; one lookup serves them all
WAIT_SECONDS = 3


class Refused(Exception):
    """Nothing was sent, and why. The text is shown on the page."""


# --- Listing ---------------------------------------------------------------

_lock = threading.Lock()
_listed = {'at': -1e9, 'rows': []}


def rows(fresh=False):
    with _lock:
        if fresh or time.monotonic() - _listed['at'] > LIST_SECONDS:
            _listed.update(rows=status.collect(), at=time.monotonic())
        return _listed['rows']


def find(session_id, fresh=False):
    row = next((r for r in rows(fresh) if r['session_id'] == session_id), None)
    if row is None:
        raise LookupError('That session has closed')
    return row


def can_type(row):
    # A session started by another one, such as a review, sits in that one's pane without
    # holding its keyboard, and a background agent can report its parent's pid. Typing there
    # would reach the wrong session.
    return row['kind'] == 'interactive' and row['where'] != '-' and in_front(row['pid'])


def summary(row):
    items = conversation(row['transcript'])
    last = next((i['text'] for i in reversed(items) if i['who'] == 'agent'), '')
    return {
        'id': row['session_id'], 'name': row['name'] or row['title'] or row['project'],
        'project': row['project'], 'account': row['account'], 'status': row['status'],
        'waiting_for': row['waiting_for'], 'seconds': int(row['for']), 'can_type': can_type(row),
        'last': ' '.join(re.sub(r'[*`#]', '', last).split())[:160],
    }


def listing():
    return {'sessions': [summary(r) for r in rows()], 'problem': status.unreadable_text()}


# --- Reading a conversation ------------------------------------------------

_parsed = {}   # transcript path -> (mtime, items)


def _step(name, given):
    """One line for one tool call: what was done, never what came back."""
    given = given if isinstance(given, dict) else {}
    if name == 'Bash':
        return 'command', given.get('description') or str(given.get('command', ''))[:120]
    if name == 'Read':
        return 'read', f"Read {os.path.basename(str(given.get('file_path', '')))}"
    if name in ('Edit', 'Write', 'NotebookEdit'):
        return 'edit', f"Changed {os.path.basename(str(given.get('file_path') or given.get('notebook_path', '')))}"
    if name in ('Agent', 'Task'):
        return 'other', f"Started an agent: {given.get('description', '')}"
    if name == 'AskUserQuestion':
        return 'other', 'Asked you a question'
    return 'other', name.replace('mcp__', '').replace('__', ': ').replace('_', ' ')


def _count(steps):
    words = {'command': ('ran {} command', 'ran {} commands'), 'read': ('read {} file', 'read {} files'),
             'edit': ('made {} change', 'made {} changes'), 'other': ('took {} other step', 'took {} other steps')}
    if len(steps) == 1:
        return steps[0][1]
    parts = []
    for kind, (one, many) in words.items():
        n = sum(1 for s in steps if s[0] == kind)
        if n:
            parts.append((one if n == 1 else many).format(n))
    text = ', '.join(parts)
    return text[:1].upper() + text[1:]


_COMMAND = re.compile(r'<command-name>(.*?)</command-name>', re.S)
_ARGS = re.compile(r'<command-args>(.*?)</command-args>', re.S)


def _person(text):
    """What Mark typed, without what Claude Code wraps around it."""
    command = _COMMAND.search(text)
    if command:
        args = _ARGS.search(text)
        return f"{command.group(1)} {args.group(1) if args else ''}".strip()
    return re.sub(r'<system-reminder>.*?</system-reminder>', '', text, flags=re.S).strip()


def parse(lines):
    """Transcript lines -> [{who: you | agent | other | steps, text, steps?}], oldest first."""
    items, steps = [], []

    def flush():
        if steps:
            items.append({'who': 'steps', 'text': _count(steps), 'steps': [s[1] for s in steps]})
            steps.clear()

    def add(who, text):
        if text:
            flush()
            items.append({'who': who, 'text': text})

    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or entry.get('isSidechain'):
            continue
        kind = entry.get('type')
        if kind == 'attachment':
            # A message sent mid-turn is recorded here and not as a user entry.
            a = entry.get('attachment') or {}
            if a.get('type') == 'queued_command' and (a.get('origin') or {}).get('kind') == 'human':
                add('you', _person(_text(a.get('prompt'))))
        elif kind == 'user':
            origin = entry.get('origin') or {}
            text = _text((entry.get('message') or {}).get('content'))
            if origin.get('kind') == 'human':
                add('you', _person(text))
            elif origin.get('kind') == 'peer' and origin.get('name'):
                add('other', f"Message from {origin['name']}")
        elif kind == 'assistant':
            for block in (entry.get('message') or {}).get('content') or []:
                if not isinstance(block, dict):
                    continue
                if block.get('type') == 'text':
                    add('agent', block.get('text', '').strip())
                elif block.get('type') == 'tool_use':
                    steps.append(_step(block.get('name', ''), block.get('input')))
    flush()
    return items[-MAX_ITEMS:]


def _text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return '\n'.join(b.get('text', '') for b in content if isinstance(b, dict) and b.get('type') == 'text')
    return ''


def conversation(path):
    if path is None:
        return []
    try:
        mtime = path.stat().st_mtime
        cached = _parsed.get(path)
        if not cached or cached[0] != mtime:
            cached = (mtime, parse(status.tail_lines(path, TAIL_BYTES)))
            _parsed[path] = cached
        return cached[1]
    except OSError:
        return []


# --- Reading the prompt on screen ------------------------------------------

_OPTION = re.compile(r'^\s*(?:❯\s*)?(\d)\.\s+(?:\[(.)\]\s+)?(\S.*)$')
_FOOT = re.compile(r'esc to cancel')
# Claude draws its own rules from the first column. Everything inside a request is indented, so
# a line of dashes in a command cannot pass for one and hide what stands above it.
_RULE = re.compile(r'^─{20,}$')
_CUT = re.compile(r'^\s*[↑↓] \d+ more lines?\b')
_DOTS = re.compile(r'^\s*[╌┄]{20,}\s*$')
_TABS = re.compile(r'^\s*Ask(?: · \S.*|  .*\S  +Submit)$')   # the bar over a question, not its words
OWN_WORDS = 'Type something'


def read_prompt(screen):
    """The numbered question at the foot of the screen, or None when there is none or when
    part of it is out of sight: nobody should say yes to half a command.

    {title, detail, options: [{key, label, note, on}], multi, own, token}. `own` is the key
    of the "Type something else" option. `token` changes whenever the question does."""
    lines = [l.rstrip() for l in screen.splitlines()]
    foot = next((i for i in range(len(lines) - 1, -1, -1) if _FOOT.search(lines[i])), None)
    if foot is None:
        return None
    top = next((i for i in range(foot - 1, -1, -1) if _RULE.match(lines[i])), None)
    if top is None or any(_CUT.match(l) for l in lines[top:foot]):
        return None
    body = [l for l in lines[top + 1:foot] if l.strip() and not _DOTS.match(l)]
    if body and _TABS.match(body[0]):
        body = body[1:]

    # The options are the last run that counts 1, 2, 3: a command may itself hold a numbered list.
    start = next((i for i in range(len(body) - 1, -1, -1)
                  if (m := _OPTION.match(body[i])) and m.group(1) == '1'), None)
    if start is None:
        return None
    options = []
    for line in body[start:]:
        m = _OPTION.match(line)
        if m and int(m.group(1)) == len(options) + 1:
            options.append({'key': m.group(1), 'label': m.group(3), 'note': '',
                            'on': None if m.group(2) is None else m.group(2) != ' '})
        elif line.strip() not in ('Next', 'Submit'):
            options[-1]['note'] = (options[-1]['note'] + ' ' + line.strip()).strip()
    head = [re.sub(r'^\s*│ ?', '', l).strip() for l in body[:start]]
    own = next((o['key'] for o in options if o['label'].startswith(OWN_WORDS)), None)
    title, detail = (head[-1], head[:-1]) if head else ('', [])
    if options[0]['label'] == 'Submit answers':
        title, detail = 'Send these answers?', head
    multi = any(o['on'] is not None for o in options)
    shown = [title, detail, [[o['key'], o['label'], o['note'], o['on']] for o in options]]
    return {'title': title, 'detail': '\n'.join(detail), 'multi': multi, 'own': own,
            'options': [o for o in options if o['key'] != own],
            'token': hashlib.sha256(json.dumps(shown).encode()).hexdigest()[:16]}


def draft(screen):
    """Unsent text in the input box, or None when there is no input box. `screen` has its
    colour codes: Claude's own suggestion is drawn dim in the box and is not a draft."""
    lines = screen.splitlines()
    plain = [re.sub(r'\x1b\[[0-9;:]*m', '', l) for l in lines]
    rules = [i for i, l in enumerate(plain) if _RULE.match(l)]
    if len(rules) < 2 or not plain[rules[-2] + 1].lstrip().startswith('❯'):
        return None
    box = '\n'.join(lines[rules[-2] + 1:rules[-1]])
    box = re.sub(r'\x1b\[(?:0;)?2m.*?(?=\x1b\[|$)', '', box, flags=re.S)
    return re.sub(r'\x1b\[[0-9;:]*m', '', box).replace('❯', '', 1).replace('\xa0', ' ').strip()


# --- Typing into a session -------------------------------------------------

def tmux(*args, text=None):
    out = subprocess.run(['tmux', *args], input=text, capture_output=True, text=True, timeout=10)
    if out.returncode:
        raise Refused('tmux did not answer: ' + (out.stderr.strip() or 'unknown error'))
    return out.stdout


def capture(pane, colour=False):
    return tmux('capture-pane', '-p', *(['-e'] if colour else []), '-t', pane)


def in_front(pid):
    """Is this process the one its terminal gives the keys to? Not while it is suspended."""
    try:
        fields = Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()
        return fields[0] != 'T' and fields[2] == fields[5]
    except (OSError, IndexError):
        return False


def ready(session_id):
    row = find(session_id, fresh=True)
    if not can_type(row):
        raise Refused('This session is not in front in a tmux terminal, so it can only be read here')
    # Scrolled back, tmux takes the keys itself.
    if tmux('display-message', '-p', '-t', row['where'], '#{pane_in_mode}').strip() not in ('', '0'):
        tmux('send-keys', '-t', row['where'], '-X', 'cancel')
    return row


def keep_text(text):
    """Without control characters: an escape could end the paste and be read as keys."""
    text = str(text).replace('\r\n', '\n').replace('\r', '\n')
    return re.sub(r'[\x00-\x08\x0b-\x1f\x7f-\x9f]', '', text).strip()


def paste(pane, text):
    name = f'dashboard-{uuid.uuid4().hex}'
    tmux('load-buffer', '-b', name, '-', text=text)   # by stdin: ps shows arguments
    tmux('paste-buffer', '-p', '-d', '-b', name, '-t', pane)
    time.sleep(0.4)                                    # Enter straight after a paste joins it
    tmux('send-keys', '-t', pane, 'Enter')


def wait_for(check):
    end = time.monotonic() + WAIT_SECONDS
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.15)
    return False


def prompt_of(row):
    return read_prompt(capture(row['where'])) if row['status'] == 'waiting' and can_type(row) else None


def expect(row, token):
    prompt = prompt_of(row)
    if prompt is None or prompt['token'] != token:
        raise Refused('The question has changed. Read it again before answering')
    return prompt


def answer(session_id, token, choice):
    row = ready(session_id)
    prompt = expect(row, token)
    if choice == 'next' and prompt['multi']:
        key = 'Right'
    elif choice == 'cancel':
        key = 'Escape'
    elif choice in [o['key'] for o in prompt['options']]:
        key = choice
    else:
        raise Refused('That is not one of the answers')
    tmux('send-keys', '-t', row['where'], key)


def send(session_id, text, token=None):
    """Type a message. While a question is open it is the answer in Mark's own words, or, for
    a permission request, declines it and says what to do instead."""
    text = keep_text(text)
    if not text:
        raise Refused('There is nothing to send')
    row = ready(session_id)
    pane = row['where']
    declined = ''   # said first in any refusal once the request itself has been turned down
    if row['status'] == 'waiting':
        prompt = expect(row, token)
        if prompt['multi']:
            raise Refused('Tick the answers instead, or reply in the terminal')
        if prompt['own']:
            tmux('send-keys', '-t', pane, prompt['own'])
            time.sleep(0.3)
            paste(pane, text)
            return
        tmux('send-keys', '-t', pane, 'Escape')
        wait_for(lambda: draft(capture(pane, colour=True)) is not None)
        declined = 'The request was declined, but your message was not sent. '
    elif token:
        # Written as an answer, so it must not arrive as a new instruction.
        raise Refused('That question has already been answered. Read the session again before sending')
    found = draft(capture(pane, colour=True))
    if found is None:
        raise Refused(declined + 'The terminal is showing something else. Open it there')
    if found:
        raise Refused(declined + 'There is unsent text in that terminal. Send or clear it there first')
    paste(pane, text)


def interrupt(session_id):
    row = ready(session_id)
    if row['status'] != 'working':
        raise Refused('It is not working on anything now')
    tmux('send-keys', '-t', row['where'], 'Escape')


def show_terminal(session_id):
    """Bring the session's window up in the tmux client Mark used last. Returns that client's pid."""
    row = find(session_id, fresh=True)
    if not can_type(row):
        raise Refused('This session is not in front in a tmux terminal')
    clients = [l.split('\t') for l in tmux(
        'list-clients', '-F', '#{client_activity}\t#{client_pid}\t#{client_name}\t#{client_session}').splitlines()]
    if not clients:
        raise Refused('No terminal is attached to tmux')
    session = row['where'].rsplit(':', 1)[0]
    clients.sort(key=lambda c: (c[3] == session, int(c[0])))
    _, pid, client, _ = clients[-1]
    tmux('switch-client', '-c', client, '-t', row['where'])
    return int(pid)


def detail(session_id):
    row = find(session_id)
    prompt = None
    if row['status'] == 'waiting' and can_type(row):
        try:
            prompt = prompt_of(row)
        except Refused:
            pass
    out = {**summary(row), 'items': conversation(row['transcript']), 'prompt': prompt}
    out['version'] = hashlib.sha256(json.dumps({**out, 'seconds': 0}).encode()).hexdigest()[:16]
    return out
