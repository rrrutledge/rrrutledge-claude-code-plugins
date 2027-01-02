"""Tests for session_records.py, and the guard that keeps every search for session records on it.

    python -m pytest plugins/session-mgr/tests/test_session_records.py
"""
import os
import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "plugins" / "session-mgr" / "skills" / "resume-sessions" / "scripts"))
import session_records  # noqa: E402

# Code that builds the path of a session record itself.
OWN_SEARCH = re.compile(r"""(join(path)?\((.*\n)?.*|/ )["'](projects|review-log)["']|projects/\*|/review-log|safe-compounds-explained""")
# The files that may build these paths, each with its reason.
SEARCHES_ITSELF = {
    "plugins/session-mgr/skills/resume-sessions/scripts/session_records.py": "the shared lookup",
    "plugins/session-mgr/skills/resume-sessions/scripts/bg_session.py": "resumes, pauses, and moves the sessions here",
    "plugins/drainer/skills/drainer/scripts/provider_base.py": "names an orphaned session to resume it here",
    "plugins/drainer/skills/drainer/scripts/search_around.py": "asks each other computer to run this same search live",
    "plugins/safe-compounds/safe_compounds/process_prompt.py": "reads the transcript of the session whose call it judges",
}


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("SEND_CONFIDENCE_HOMES", raising=False)
    return home


def write(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}\n", encoding="utf-8")
    return str(path)


def test_a_transcript_is_found_in_every_account(home):
    one = write(home / ".claude" / "projects" / "p" / "s-1.jsonl")
    two = write(home / ".claude-backup" / "projects" / "q" / "s-2.jsonl")
    subagent = write(home / ".claude-backup" / "projects" / "q" / "s-2" / "subagents" / "agent-a1.jsonl")
    assert set(session_records.find("transcript")) == {one, two}
    assert session_records.find("transcript", "s-2") == [two]
    assert session_records.find("subagent-transcript", "a1") == [subagent]
    folder = os.path.dirname(write(home / ".claude-backup" / "projects" / "C--Users-me-my-repo" / "s-3.jsonl"))
    assert session_records.find("project-folder", "C:\\Users\\me\\my_repo") == [folder]


def test_a_small_record_is_found_where_it_is_written(home):
    for kind, name in (("review-log", "o_r__b"), ("investigation-ledger", "")):
        path = session_records.own(kind, name)
        assert session_records.find(kind) == []
        write(Path(path))
        assert session_records.find(kind) == [path]


def own_searches(root):
    """The non-test Python files under `root` that build a session record's path themselves."""
    return {path.relative_to(root).as_posix()
            for folder in ("plugins", "scripts") for path in (root / folder).rglob("*.py")
            if "tests" not in path.parts and OWN_SEARCH.search(path.read_text(encoding="utf-8"))}


def test_every_search_for_session_records_goes_through_find():
    assert own_searches(REPO) == set(SEARCHES_ITSELF)


@pytest.mark.parametrize("line", [
    'glob.glob(os.path.join(HOME, ".claude*", "projects", "*", "x.jsonl"))',
    'os.path.join(HOME, ".claude",\n             "projects")',
    'Path.home() / ".claude" / "projects"',
    'Path.home().joinpath(".claude", "projects")',
    'glob.glob(os.path.expanduser("~/.claude/projects/*/*.jsonl"))',
    'LOG = os.path.expanduser("~/.claude/review-log")',
    'LEDGER = "~/.claude/safe-compounds-explained.jsonl"',
])
def test_the_guard_catches_a_reader_that_searches_alone(tmp_path, line):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "reader.py").write_text(line + "\n", encoding="utf-8")
    assert own_searches(tmp_path) == {"scripts/reader.py"}
