import os
import sys
import uuid
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(HERE))

import credential_env  # noqa: E402

CANONICAL = {"credential_env.py": HERE / "credential_env.py", "credential-env.js": HERE / "credential-env.js"}
SKIP_DIRS = {".git", ".worktrees", "node_modules", "__pycache__"}


def _vendored_copies():
    for root, dirs, files in os.walk(REPO):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in files:
            path = Path(root) / f
            if f in CANONICAL and path != CANONICAL[f]:
                yield path


def test_every_vendored_copy_matches_the_canonical_one():
    copies = list(_vendored_copies())
    assert copies, "no vendored copies found"
    drifted = [str(p.relative_to(REPO)) for p in copies if p.read_bytes() != CANONICAL[p.name].read_bytes()]
    assert not drifted, f"copy scripts/credential-env/<file> over these drifted copies: {drifted}"


@pytest.fixture
def name():
    return f"CREDENTIAL_ENV_TEST_{uuid.uuid4().hex[:8].upper()}"


def test_inherited_value_when_registry_has_none(name, monkeypatch):
    monkeypatch.setenv(name, "inherited")
    assert credential_env.credential(name) == "inherited"


def test_none_when_neither_holds_a_value(name, monkeypatch):
    monkeypatch.delenv(name, raising=False)
    assert credential_env.credential(name) is None


@pytest.fixture
def registry_value(name):
    winreg = pytest.importorskip("winreg")

    def put(value):
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)

    yield put
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as key:
        try:
            winreg.DeleteValue(key, name)
        except OSError:
            pass


def test_registry_value_wins_over_inherited_and_a_rotation_is_seen_on_the_next_call(name, registry_value, monkeypatch):
    monkeypatch.setenv(name, "stale")
    registry_value("first")
    assert credential_env.credential(name) == "first"
    registry_value("second")
    assert credential_env.credential(name) == "second"


def test_empty_registry_value_falls_back_to_inherited(name, registry_value, monkeypatch):
    monkeypatch.setenv(name, "inherited")
    registry_value("")
    assert credential_env.credential(name) == "inherited"
