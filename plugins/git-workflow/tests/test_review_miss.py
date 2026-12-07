import importlib.util
import json
import os
import subprocess
import types

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "skills", "pr-code-review", "scripts", "review_miss.py")


@pytest.fixture
def rm(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("review_miss", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "HOME", str(tmp_path))
    monkeypatch.setattr(mod, "LOG_DIR", str(tmp_path / "review-log"))
    monkeypatch.setattr(mod, "BRIEF_DIR", str(tmp_path / "review-miss"))
    return mod


@pytest.mark.parametrize("url", [
    "https://github.com/owner/repo.git",
    "https://github.com/owner/repo",
    "git@github.com:owner/repo.git",
])
def test_repo_slug(rm, url):
    assert rm.repo_slug(url) == "owner/repo"


def test_transcript_dir_mangles_cwd(rm):
    assert rm.transcript_dir(r"C:\Users\x\Dev\a.b").endswith(os.path.join("projects", "C--Users-x-Dev-a-b"))


def test_log_then_record_builds_brief(rm, tmp_path, monkeypatch):
    def fake_git(args, cwd=None):
        return {"remote": "https://github.com/owner/repo.git", "rev-parse": "feature/x"}[args[0]]

    monkeypatch.setattr(rm, "git", fake_git)
    note = tmp_path / "note.md"
    note.write_text("Russell said: delete it after merge.\nDesign: one call, ~10 lines.", encoding="utf-8")
    rm.main(["log", "--kind", "design-note", "--file", str(note)])
    reply = tmp_path / "reply.md"
    reply.write_text("CLEAN", encoding="utf-8")
    rm.main(["log", "--kind", "lean", "--file", str(reply)])

    pr = {"number": 7, "title": "Do x", "url": "https://github.com/owner/repo/pull/7", "body": "Body.",
          "additions": 300, "deletions": 4, "headRefName": "feature/x", "commits": [{}, {}]}

    def fake_run(cmd, **kw):
        assert cmd[:3] == ["gh", "pr", "view"]
        return types.SimpleNamespace(stdout=json.dumps(pr))

    monkeypatch.setattr(subprocess, "run", fake_run)
    feedback = tmp_path / "fb.md"
    feedback.write_text("Should be a couple lines.", encoding="utf-8")
    rm.main(["record", "--pr", "7", "--feedback-file", str(feedback)])

    brief = (tmp_path / "review-miss" / "owner_repo-pr7.md").read_text(encoding="utf-8")
    assert "Should be a couple lines." in brief
    assert "+300 / -4 lines, 2 commits" in brief
    assert brief.index("### design-note") < brief.index("### lean")
    assert "learn-from-miss.md" in brief
    assert "## Transcript folders" in brief


def test_record_with_no_log(rm, tmp_path, monkeypatch):
    pr = {"number": 3, "title": "t", "url": "u", "body": None, "additions": 1, "deletions": 0,
          "headRefName": "b", "commits": []}
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: types.SimpleNamespace(stdout=json.dumps(pr)))
    fb = tmp_path / "fb.md"
    fb.write_text("x", encoding="utf-8")
    rm.main(["record", "--pr", "3", "--feedback-file", str(fb), "--repo", "o/r"])
    brief = (tmp_path / "review-miss" / "o_r-pr3.md").read_text(encoding="utf-8")
    assert "Nothing was logged for this branch." in brief
