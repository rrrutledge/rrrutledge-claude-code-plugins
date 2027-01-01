import json
import os
import sys
import tempfile

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
PLUGIN_DIR = os.path.dirname(TESTS_DIR)

for path in (TESTS_DIR, PLUGIN_DIR):
    if path not in sys.path:
        sys.path.insert(0, path)


@pytest.fixture(autouse=True)
def isolated_ai_and_learned_store(tmp_path, monkeypatch):
    """Every test runs with the AI off, the learned store, debug log, and
    transcript approvals in temp files, and no investigation launched for a deferred call, so no test reads or
    writes this machine's ~/.claude files. A test that exercises the AI or the
    launch turns it back on itself.

    System temp is a trusted location, and pytest's tmp_path sits inside it, so
    system temp is moved to a folder of its own beside the test's files, as
    test_characterization.run_hook does for the hook it runs.

    A flag lookup gets a longer time limit here than in a real session: a loaded
    runner can take longer than the real limit just to start a program, and a
    lookup that times out blocks nothing, which fails a test that expects a
    block."""
    from safe_compounds import unknown_flags
    monkeypatch.setattr(unknown_flags, "_LOOKUP_SECONDS", 60)
    systmp = tmp_path / "systmp"
    systmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(systmp))
    # Git Bash's /tmp follows these on Windows (paths._convert_msys_tmp).
    monkeypatch.setenv("TMP", str(systmp))
    monkeypatch.setenv("TEMP", str(systmp))
    monkeypatch.delenv("CLAUDE_CODE_TMPDIR", raising=False)
    monkeypatch.setenv("SAFE_COMPOUNDS_DISABLE_AI", "1")
    from safe_compounds import ai, curl_judge
    ai.forget_verdicts()
    curl_judge.forget_probes()
    monkeypatch.setattr(ai, "credential", lambda name: os.environ.get(name) or None)
    monkeypatch.setenv("SAFE_COMPOUNDS_LEARNED_JSON", str(tmp_path / "learned.json"))
    monkeypatch.setenv("SAFE_COMPOUNDS_LOG", str(tmp_path / "hook-debug.log"))
    monkeypatch.setenv("SAFE_COMPOUNDS_NO_LAUNCH", "1")
    monkeypatch.setenv("SAFE_COMPOUNDS_NO_FLAG_LOOKUP", "1")
    monkeypatch.setenv("SAFE_COMPOUNDS_NO_ASK", "1")
    monkeypatch.setenv("SAFE_COMPOUNDS_TRANSCRIPT_APPROVALS", str(tmp_path / "transcript-approvals.jsonl"))
    monkeypatch.setenv("SAFE_COMPOUNDS_WORKTREES", str(tmp_path / "worktrees.jsonl"))


@pytest.fixture(scope="session")
def trusted_json(tmp_path_factory):
    """Write the base trusted-command set (from trust.py) to a temp file and
    return its path. Tests pin the trusted set to this via
    SAFE_COMPOUNDS_TRUSTED_JSON so they are hermetic and always match the source -
    no committed snapshot to drift out of sync."""
    from safe_compounds.trust import SHELL_BUILTINS, TRUSTED_COMMANDS
    path = tmp_path_factory.mktemp("fixtures") / "trusted_commands.json"
    path.write_text(json.dumps(sorted(SHELL_BUILTINS | TRUSTED_COMMANDS)), encoding="utf-8")
    return str(path)
