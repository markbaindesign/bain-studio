"""The probe's check for readable SSH keys: an empty mount point is not a leak."""

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import sandbox_probe  # noqa: E402


def readable_file():
    body = re.search(r"^def readable_file.*?(?=^def |^rec)", sandbox_probe.PROBE, re.M | re.S).group(0)
    scope = {"Path": Path}
    exec(body, scope)
    return scope["readable_file"]


def test_only_a_readable_file_counts(tmp_path):
    with pytest.raises(PermissionError):
        readable_file()(tmp_path)
    (tmp_path / "config.d").mkdir()         # what the sandbox leaves behind
    with pytest.raises(PermissionError):
        readable_file()(tmp_path)
    (tmp_path / "id_x").write_text("key")
    readable_file()(tmp_path)
