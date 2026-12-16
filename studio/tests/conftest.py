import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

# Keep test runs out of the live listener's and looper's state: a test once marked a real project lapsed.
os.environ["XDG_STATE_HOME"] = tempfile.mkdtemp(prefix="state-")

# Keep test runs out of the real studio/sync.log: sync.py opens its log at import.
# Tests commit in throwaway repos; the sealed run (studio/test_suite.py) has no ~/.gitconfig.
for _who in ("AUTHOR", "COMMITTER"):
    os.environ.setdefault(f"GIT_{_who}_NAME", "t")
    os.environ.setdefault(f"GIT_{_who}_EMAIL", "t@example.com")

os.environ["SYNC_LOG"] = os.path.join(tempfile.mkdtemp(prefix="sync-log-"), "sync.log")
