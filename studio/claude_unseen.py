"""Which Claude sessions have finished a turn that Mark has not looked at yet.

A session that ends its turn is marked; the next prompt Mark sends it clears
the mark. Replying is the only reliable proof of having looked: the session
panel cannot take focus or a click, so it has no way of knowing otherwise.

Written by the hook (studio/scripts/session-unseen) and read by the session
panel (studio/scripts/session-status), which is why it is a module of its own:
the two cannot disagree about where the marks live or what is in them.

One file per session, named by session id, holding the time the turn ended and
how long it ran. Session ids are unique across accounts, so the KF account's
sessions share the directory.
"""

import json
import os
import time
from pathlib import Path

STATE = (Path(os.getenv("XDG_STATE_HOME", Path.home() / ".local/state"))
         / "bain-studio" / "claude-unseen")

# A mark for a session that died without a SessionEnd (a crash, a killed
# terminal) is never cleared by a prompt. The panel only looks up live
# sessions, so a stale one does no harm, but they are swept after this long.
STALE_AFTER_SECONDS = 3 * 86400


def _safe(session_id):
    # The id arrives in hook input. Never let it name a path outside STATE.
    return bool(session_id) and "/" not in session_id and not session_id.startswith(".")


def _path(session_id, suffix, root):
    return root / f"{session_id}.{suffix}"


def turn_started(session_id, root=STATE, now=None):
    """A prompt went in: the session is seen, and its next turn starts now."""
    if not _safe(session_id):
        return
    root.mkdir(parents=True, exist_ok=True)
    _path(session_id, "unseen", root).unlink(missing_ok=True)
    _path(session_id, "turn", root).write_text(str(now or time.time()))


def turn_ended(session_id, root=STATE, now=None):
    """The turn is over. Mark it unseen and return how long the turn ran, in
    seconds, or None when its start was not recorded."""
    if not _safe(session_id):
        return None
    now = now or time.time()
    root.mkdir(parents=True, exist_ok=True)
    try:
        started = float(_path(session_id, "turn", root).read_text())
    except (OSError, ValueError):
        started = None
    took = now - started if started else None
    _path(session_id, "unseen", root).write_text(
        json.dumps({"ended": now, "took": took}))
    return took


def forget(session_id, root=STATE):
    """The session is gone: drop both its files."""
    if not _safe(session_id):
        return
    for suffix in ("unseen", "turn"):
        _path(session_id, suffix, root).unlink(missing_ok=True)


def unseen(root=STATE):
    """{session_id: time the unseen turn ended} for every marked session."""
    found = {}
    try:
        entries = list(root.glob("*.unseen"))
    except OSError:
        return found
    for path in entries:
        try:
            found[path.stem] = json.loads(path.read_text()).get("ended", 0)
        except (OSError, ValueError):
            continue
    return found


def sweep(root=STATE, now=None):
    """Delete marks older than STALE_AFTER_SECONDS."""
    cutoff = (now or time.time()) - STALE_AFTER_SECONDS
    try:
        entries = list(root.iterdir())
    except OSError:
        return
    for path in entries:
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
        except OSError:
            continue
