import importlib.util
import json
import os

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "skills", "pr-code-review", "scripts", "review_miss.py")
PR = {"number": 7, "title": "Do x", "url": "https://github.com/owner/repo/pull/7", "body": "Body.",
      "additions": 300, "deletions": 4, "headRefName": "feature/x", "commits": [{}, {}]}


@pytest.fixture
def rm(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("review_miss", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "HOME", str(tmp_path))
    monkeypatch.setattr(mod, "LOG_DIR", str(tmp_path / "review-log"))
    monkeypatch.setattr(mod, "BRIEF_DIR", str(tmp_path / "review-miss"))

    def fake_run(cmd):
        if cmd[:2] == ["gh", "repo"]:
            return "owner/repo"
        if cmd[0] == "git":
            return "feature/x"
        return json.dumps(PR)

    monkeypatch.setattr(mod, "run", fake_run)
    return mod


def write(path, text):
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_transcript_dir_mangles_cwd(rm):
    assert rm.transcript_dir(r"C:\Users\x\Dev\a.b").endswith(os.path.join("projects", "C--Users-x-Dev-a-b"))


def test_log_then_record_builds_brief(rm, tmp_path):
    rm.main(["log", "--kind", "design-note", "--file", write(tmp_path / "note.md", "Design: one call.")])
    rm.main(["log", "--kind", "lean", "--file", write(tmp_path / "reply.md", "CLEAN")])
    rm.main(["record", "--pr", "7", "--feedback-file", write(tmp_path / "fb.md", "Should be a couple lines.")])

    brief = (tmp_path / "review-miss" / "owner_repo-pr7.md").read_text(encoding="utf-8")
    assert "Should be a couple lines." in brief
    assert "+300 / -4 lines, 2 commits" in brief
    assert brief.index("### design-note") < brief.index("### lean")
    assert "learn-from-miss.md" in brief
    assert "## Transcript folders" in brief


def test_record_with_no_log(rm, tmp_path):
    rm.main(["record", "--pr", "7", "--feedback-file", write(tmp_path / "fb.md", "x")])
    brief = (tmp_path / "review-miss" / "owner_repo-pr7.md").read_text(encoding="utf-8")
    assert "Nothing was logged for this branch." in brief
