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

    monkeypatch.setattr(mod, "run", fake_run("feature/x"))
    return mod


def fake_run(branch):
    def run(cmd):
        if cmd[:3] == ["gh", "repo", "view"]:
            if "-q" in cmd:
                return "owner/repo"
            return json.dumps({"nameWithOwner": "owner/repo", "defaultBranchRef": {"name": "main"}})
        if cmd[0] == "git":
            return branch
        return json.dumps(PR)
    return run


def only_brief(tmp_path):
    (path,) = (tmp_path / "review-miss").glob("handoff-review-miss-owner_repo-pr7-*.md")
    return path.read_text(encoding="utf-8")


@pytest.mark.parametrize("branch", ["HEAD", "main"])
def test_log_refuses_a_branch_no_pr_has_as_head(rm, tmp_path, monkeypatch, branch):
    monkeypatch.setattr(rm, "run", fake_run(branch))
    with pytest.raises(SystemExit):
        rm.main(["log", "--kind", "lean", "--file", write(tmp_path / "r.md", "CLEAN")])


def test_corrupt_log_line_is_skipped(rm, tmp_path):
    rm.main(["log", "--kind", "lean", "--file", write(tmp_path / "r.md", "CLEAN")])
    with open(rm.log_path("owner/repo", "feature/x"), "a", encoding="utf-8") as fh:
        fh.write('{}\n"x"\n{"kind": "le')
    assert len(rm.read_log(rm.log_path("owner/repo", "feature/x"))) == 1


def write(path, text):
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_transcript_dir_mangles_cwd(rm):
    assert rm.transcript_dir(r"C:\Users\x\Dev\a.b").endswith(os.path.join("projects", "C--Users-x-Dev-a-b"))


def test_log_then_record_builds_brief(rm, tmp_path):
    rm.main(["log", "--kind", "design-note", "--file", write(tmp_path / "note.md", "Design: one call.")])
    rm.main(["log", "--kind", "lean", "--file", write(tmp_path / "reply.md", "CLEAN")])
    rm.main(["record", "--pr", "7", "--feedback-file", write(tmp_path / "fb.md", "Should be a couple lines.")])

    brief = only_brief(tmp_path)
    assert "Should be a couple lines." in brief
    assert "+300 / -4 lines, 2 commits" in brief
    assert brief.index("### design-note") < brief.index("### lean")
    assert "learn-from-miss.md" in brief
    assert "## Transcript folders" in brief


def test_record_with_no_log(rm, tmp_path):
    rm.main(["record", "--pr", "7", "--feedback-file", write(tmp_path / "fb.md", "x")])
    brief = only_brief(tmp_path)
    assert "Nothing was logged for this branch." in brief
