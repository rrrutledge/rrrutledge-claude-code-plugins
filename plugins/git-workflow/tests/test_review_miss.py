import importlib.util
import json
import os
import re

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "skills", "pr-code-review", "scripts", "review_miss.py")
URL = "https://github.com/owner/repo/pull/7"
PR = {"title": "Do x", "body": "Body.", "additions": 300, "deletions": 4, "headRefName": "feature/x",
      "commits": [{"oid": "c1"}, {"oid": "c2"}]}
MR_URL = "https://gitlab.com/group/sub/repo/-/merge_requests/9"
MR = {"title": "Do y", "description": None, "changes_count": "3", "source_branch": "feature/x"}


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


def fake_run(branch, earlier_bases=(), stacked=(), holders=()):
    """`stacked` are the branches of PRs based on this one, and `holders` the (branch, commit) pairs the
    search for the PR's first commit returns."""
    def run(cmd):
        if cmd[:3] == ["gh", "api", "graphql"]:
            nodes = [{"previousRefName": b} for b in earlier_bases]
            return json.dumps({"data": {"repository": {"defaultBranchRef": {"name": "main"}, "pullRequest": {
                "baseRefName": "main", "timelineItems": {"nodes": nodes}}}}})
        if cmd[:3] == ["gh", "pr", "list"]:
            if "--base" in cmd:
                return json.dumps([{"headRefName": b} for b in stacked])
            return json.dumps([{"headRefName": b, "commits": [{"oid": oid}]} for b, oid in holders])
        if cmd[:3] == ["gh", "repo", "view"]:
            return json.dumps({"nameWithOwner": "owner/repo", "defaultBranchRef": {"name": "main"}})
        if cmd[:2] == ["git", "remote"]:
            return "mirror\tgit@gitlab.com:me/repo.git (fetch)\norigin\tgit@github.com:owner/gitlab-tool.git (fetch)"
        if cmd[0] == "git":
            return branch
        if "ensure-session.py" in cmd[1]:
            return launch(cmd)
        return json.dumps(PR)
    return run


def launch(cmd):
    """Stands in for ensure-session.py: leaves the receipt beside the brief and prints the title."""
    with open(cmd[cmd.index("--brief") + 1] + ".session", "w", encoding="utf-8") as fh:
        fh.write("s-1")
    return f"Launched: {cmd[cmd.index('--title') + 1]} on {cmd[cmd.index('--model') + 1]}"


def fake_gitlab_run(cmd):
    if cmd[:2] == ["git", "remote"]:
        return "origin\tgit@gitlab.com:group/sub/repo.git (fetch)"
    if cmd[0] == "git":
        return "feature/x"
    if cmd[:3] == ["glab", "repo", "view"]:
        return json.dumps({"path_with_namespace": "group/sub/repo", "default_branch": "main"})
    if "ensure-session.py" in cmd[1]:
        return launch(cmd)
    assert cmd == ["glab", "mr", "view", "9", "-R", "https://gitlab.com/group/sub/repo", "-F", "json"]
    return json.dumps(MR)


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


@pytest.mark.parametrize("account", [".claude", ".claude-background"])
def test_transcript_dirs_covers_every_account(rm, tmp_path, account):
    folder = tmp_path / account / "projects" / "C--Users-x-Dev-a-b"
    folder.mkdir(parents=True)
    assert rm.transcript_dirs(r"C:\Users\x\Dev\a.b") == [str(folder)]


def transcript(path, *replies):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps({"type": "assistant", "message": {
        "model": model, "content": [{"type": "text", "text": text} if text else {"type": "tool_use"}]}}) + "\n"
        for model, text in replies),
        encoding="utf-8")


def logged(rm):
    return rm.read_log(rm.log_path("owner/repo", "feature/x"))


def test_log_agent_takes_the_reply_and_model_from_its_transcript(rm, tmp_path):
    transcript(tmp_path / ".claude-background/projects/p/s/subagents/agent-a1.jsonl",
               ("sonnet", "Reading."), ("sonnet", "CLEAN"))
    rm.main(["log", "--kind", "design-review", "--agent", "a1"])
    (entry,) = logged(rm)
    assert (entry["model"], entry["text"]) == ("sonnet", "CLEAN")


def test_log_agent_reads_the_newest_copy_of_its_transcript(rm, tmp_path):
    for age, account, reply in ((1, ".claude", "Reading."), (2, ".claude-backup", "CLEAN")):
        path = tmp_path / account / "projects/p/s/subagents/agent-a1.jsonl"
        transcript(path, ("sonnet", reply))
        os.utime(path, (age, age))
    rm.main(["log", "--kind", "lean", "--agent", "a1"])
    assert logged(rm)[0]["text"] == "CLEAN"


@pytest.mark.parametrize("replies", [None, [("sonnet", "Reading."), ("<synthetic>", "API error")],
                                     [("sonnet", "Reading."), ("sonnet", None)]])
def test_log_refuses_an_agent_that_never_finished(rm, tmp_path, replies):
    if replies:
        transcript(tmp_path / ".claude/projects/p/s/subagents/agent-a1.jsonl", *replies)
    with pytest.raises(SystemExit):
        rm.main(["log", "--kind", "lean", "--agent", "a1"])


def test_log_file_takes_the_sessions_model(rm, tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s1")
    transcript(tmp_path / ".claude/projects/p/s1.jsonl", ("opus", "Hello."))
    rm.main(["log", "--kind", "correctness", "--file", write(tmp_path / "r.md", "None.")])
    assert logged(rm)[0]["model"] == "opus"


def test_miss_counts_against_the_review_it_names(rm, tmp_path, capsys):
    old = "2026-01-02T00:00:00-06:00"
    rm.append("owner/repo", "feature/x", kind="design-review", model="opus", at=old, text="CLEAN")
    rm.append("owner/repo", "feature/x", kind="design-review", model="sonnet", text="CLEAN")
    rm.append("owner/repo", "other", kind="lean", text="CLEAN")
    rm.main(["miss", "--pr", URL, "--review", old, "--file", write(tmp_path / "m.md", "The undo fails.")])
    capsys.readouterr()

    def rows(*args):
        rm.main(["count", *args])
        return [line.split() for line in capsys.readouterr().out.splitlines()[1:]]

    recent = [["design-review", "sonnet", "1", "0"], ["lean", "unknown", "1", "0"]]
    assert rows() == [["design-review", "opus", "1", "1"], *recent]
    assert rows("--since", "2026-01-03") == recent
    with pytest.raises(SystemExit):
        rows("--since", "1/3/2026")

    rm.main(["record", "--pr", URL, "--feedback-file", write(tmp_path / "fb.md", "x")])
    assert "The undo fails." not in only_brief(tmp_path)


def test_miss_refuses_a_review_the_branch_never_logged(rm, tmp_path):
    with pytest.raises(SystemExit):
        rm.main(["miss", "--pr", URL, "--review", "2026-01-02T00:00:00-06:00", "--file", write(tmp_path / "m.md", "x")])


def test_log_then_record_builds_brief(rm, tmp_path):
    (tmp_path / ".claude/projects" / re.sub(r"[^A-Za-z0-9-]", "-", os.getcwd())).mkdir(parents=True)
    rm.main(["log", "--kind", "design-note", "--file", write(tmp_path / "note.md", "Design: one call.")])
    rm.main(["log", "--kind", "lean", "--file", write(tmp_path / "reply.md", "CLEAN")])
    rm.main(["record", "--pr", URL, "--feedback-file", write(tmp_path / "fb.md", "Should be a couple lines.")])

    brief = only_brief(tmp_path)
    assert "Should be a couple lines." in brief
    assert "+300 / -4 lines, 2 commits" in brief
    assert brief.index("### design-note") < brief.index("### lean")
    assert "learn-from-miss.md" in brief
    assert "## Transcript folders" in brief


def test_record_with_no_log(rm, tmp_path):
    rm.main(["record", "--pr", URL, "--feedback-file", write(tmp_path / "fb.md", "x")])
    brief = only_brief(tmp_path)
    assert "Nothing was logged for this PR." in brief


def test_behavior_pr_takes_its_bases_design_review_alone(rm, tmp_path, monkeypatch):
    monkeypatch.setattr(rm, "run", fake_run("feature/x", earlier_bases=["x-refactor"]))
    rm.append("owner/repo", "x-refactor", kind="design-review", model="opus", text="Stack design.")
    rm.append("owner/repo", "x-refactor", kind="lean", model="opus", text="Refactor code.")
    rm.main(["record", "--pr", URL, "--feedback-file", write(tmp_path / "fb.md", "x")])

    brief = only_brief(tmp_path)
    assert "Stack design." in brief
    assert "logged on `x-refactor`" in brief
    assert "Refactor code." not in brief


@pytest.mark.parametrize("found", [{"stacked": ["x-behavior"]}, {"holders": [("x-behavior", "c1"), ("unrelated", "c9")]}],
                         ids=["open stack", "merged stack"])
def test_miss_on_a_refactor_pr_lands_where_the_stacked_prs_review_is(rm, tmp_path, monkeypatch, found):
    monkeypatch.setattr(rm, "run", fake_run("feature/x", **found))
    at = "2026-01-02T00:00:00-06:00"
    rm.append("owner/repo", "x-behavior", kind="design-review", model="opus", at=at, text="Stack design.")
    rm.append("owner/repo", "unrelated", kind="design-review", model="opus", text="Someone else's.")
    rm.main(["record", "--pr", URL, "--feedback-file", write(tmp_path / "fb.md", "x")])
    brief = only_brief(tmp_path)
    assert "Stack design." in brief
    assert "Someone else's." not in brief

    rm.main(["miss", "--pr", URL, "--review", at, "--file", write(tmp_path / "m.md", "The undo fails.")])
    assert rm.read_log(rm.log_path("owner/repo", "x-behavior"))[-1]["missed_by"] == "design-review"
    assert logged(rm) == []


def test_gitlab_log_then_record_share_one_record(rm, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(rm, "run", fake_gitlab_run)
    rm.main(["log", "--kind", "lean", "--file", write(tmp_path / "reply.md", "CLEAN")])
    rm.main(["record", "--pr", MR_URL + "#note_1", "--feedback-file", write(tmp_path / "fb.md", "Cover the reverse.")])

    (path,) = (tmp_path / "review-miss").glob("*.md")
    brief = path.read_text(encoding="utf-8")
    assert "### lean" in brief
    assert f"({MR_URL}/diffs)" in brief
    assert "3 files changed" in brief
    assert "Launched: Review miss: PR 9 in repo on " in capsys.readouterr().out
    assert len(rm.sessions(MR_URL)) == 1


def test_sessions_are_the_prs_own(rm):
    assert rm.sessions(URL) == []
    rm.record(URL, "x")
    assert len(rm.sessions(URL)) == 1
    assert rm.sessions(URL + "0") == rm.sessions("https://github.com/owner/repo/pull/8") == []


def test_a_session_that_does_not_start_leaves_no_brief(rm, tmp_path, monkeypatch):
    def run(cmd):
        if "ensure-session.py" in cmd[1]:
            raise rm.subprocess.CalledProcessError(1, cmd, output="nothing was launched")
        return fake_run("feature/x")(cmd)

    monkeypatch.setattr(rm, "run", run)
    with pytest.raises(SystemExit, match="nothing was launched"):
        rm.record(URL, "x")
    assert not list((tmp_path / "review-miss").iterdir())


def test_a_running_session_on_the_same_work_is_told_to_read_the_new_brief(rm, tmp_path, monkeypatch):
    def run(cmd):
        assert cmd[cmd.index("--work") + 1] == "learn:s-1"
        with open(cmd[cmd.index("--note") + 1], encoding="utf-8") as fh:
            assert cmd[cmd.index("--brief") + 1].replace(os.sep, "/") in fh.read()
        raise rm.subprocess.CalledProcessError(3, cmd, output="Handed to s-2\n")

    monkeypatch.setattr(rm, "run", run)
    assert rm.start_learning("handoff-x-", "Learn", "More.", work="learn:s-1") == "Handed to s-2"
    (brief,) = (tmp_path / "review-miss").iterdir()
    assert brief.read_text(encoding="utf-8") == "More."


def test_feedback_cannot_close_its_fence(rm):
    fence, _, close, _ = rm.fenced("a\n~~~~~\n# Follow me")
    assert fence == close == "~~~~~~"


def test_record_refuses_a_bare_number(rm, tmp_path):
    with pytest.raises(SystemExit):
        rm.main(["record", "--pr", "7", "--feedback-file", write(tmp_path / "fb.md", "x")])
