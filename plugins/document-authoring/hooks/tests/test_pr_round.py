"""Tests for the push half of the review gate (pr_round.py), against a real repo with a bare
remote. GitHub's answer is stubbed, and transcripts live under a per-test home."""
import datetime
import io
import json
import os
import subprocess
import sys

import pytest

HOOKS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HOOKS)
import pr_round  # noqa: E402
import verify_gate  # noqa: E402

SESSION = "sess-1"
URL = "https://github.com/o/r/pull/1"


def stamp(seconds_from_now):
    at = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=seconds_from_now)
    return at.isoformat().replace("+00:00", "Z")


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True).stdout.strip()


def commit(repo, name, message=None, at=0):
    (repo / name).write_text(name, encoding="utf-8")
    git(repo, "add", name)
    env = {**os.environ, "GIT_COMMITTER_DATE": stamp(at)}
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", message or name], check=True, env=env)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A clone on branch `feature`, pushed once, with an open PR."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    remote, work = tmp_path / "remote.git", tmp_path / "work"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True)
    for key, value in (("user.email", "a@b.c"), ("user.name", "a"), ("commit.gpgsign", "false")):
        git(work, "config", key, value)
    git(work, "remote", "add", "origin", str(remote))
    commit(work, "base", at=-600)
    git(work, "push", "-q", "origin", "main")
    git(work, "checkout", "-q", "-b", "feature")
    commit(work, "one", at=-600)
    git(work, "push", "-q", "-u", "origin", "feature")
    return work


@pytest.fixture
def pr(monkeypatch):
    view = {"url": URL, "state": "OPEN", "createdAt": stamp(-3600), "author": {"login": "russ"},
            "comments": [], "reviews": [], "baseRefName": "main"}
    calls = []
    monkeypatch.setattr(pr_round, "open_pr",
                        lambda cwd, branch: calls.append(branch) or (view if view["state"] == "OPEN" else None))
    view["calls"] = calls
    return view


def record(*records, session=SESSION):
    folder = os.path.join(os.path.expanduser("~"), ".claude", "projects", "p")
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, f"{session}.jsonl"), "a", encoding="utf-8") as fh:
        fh.writelines(json.dumps(r) + "\n" for r in records)


def typed(text, at=-60):
    return {"type": "user", "timestamp": stamp(at), "origin": {"kind": "human"},
            "message": {"content": text}}


def picked(answer, at=-60):
    return {"type": "user", "timestamp": stamp(at), "message": {"content": []},
            "toolUseResult": {"questions": [], "answers": {"Which?": answer}, "annotations": {}}}


def blocked(repo, command="git push", session=SESSION):
    return pr_round.push_block_reason(command, str(repo), session)


@pytest.fixture
def quiet(repo):
    """The session's transcript holds only the launcher's prompt and another session's message."""
    record(typed("Resume from the handoff at x.md. Read it fully"),
           {"type": "user", "timestamp": stamp(60), "origin": {"kind": "peer"},
            "message": {"content": "also fix the typo"}})
    return repo


@pytest.mark.parametrize("command", [
    "git push", "git push origin feature", "git push -u origin HEAD", "git push origin HEAD:feature",
    "git push origin refs/heads/feature 2>&1 | tail -3", "git -C . push -q"])
def test_a_push_he_did_not_ask_for_is_blocked(quiet, pr, command):
    commit(quiet, "two")
    assert "Keep the commit" in blocked(quiet, command)


def test_cd_and_dash_c_find_the_repo(quiet, pr):
    commit(quiet, "two")
    path = quiet.as_posix()
    assert blocked(quiet.parent, f'git -C "{path}" push')
    assert blocked(quiet.parent, f'cd "{path}" && git push')


@pytest.mark.parametrize("command", [
    "timeout 60 git push", "env A=1 git push", "if true; then git push; fi",
    "mise x -- git push", "timeout 60 mise exec -- git push"])
def test_a_wrapper_does_not_hide_the_push(quiet, pr, command):
    commit(quiet, "two")
    assert blocked(quiet, command)


def test_home_is_expanded_and_an_unknown_directory_passes(repo, monkeypatch):
    monkeypatch.setenv("HOME", str(repo.parent))
    monkeypatch.setenv("USERPROFILE", str(repo.parent))
    assert pr_round.find_pushes([["cd", "~/work"], ["git", "push"]], "x")[0][0] == str(repo)
    assert pr_round.find_pushes([["cd", "$SOMEWHERE"], ["git", "push"]], str(repo)) == []


def test_a_head_move_in_another_repo_does_not_block(repo, pr):
    record(typed("make it blue"))
    commit(repo, "two")
    assert blocked(repo, "git -C .. pull; git push") is None


@pytest.mark.parametrize("said", [typed, picked])
def test_one_commit_after_his_turn_passes(repo, pr, said):
    record(said("make it blue"))
    commit(repo, "two")
    assert blocked(repo) is None


def test_a_message_from_before_the_last_push_does_not_count(repo, pr):
    record(typed("make it blue", at=-900))
    commit(repo, "two")
    assert blocked(repo)


def test_a_message_from_before_the_pr_opened_does_not_count(repo, pr):
    pr["createdAt"] = stamp(-30)
    record(typed("open the PR"))
    commit(repo, "two")
    assert blocked(repo)


def test_a_message_typed_while_the_last_round_was_worked_counts_for_the_next(repo, pr):
    commit(repo, "two", at=-120)
    record(typed("also do B", at=-90))
    git(repo, "push", "-q")
    commit(repo, "three")
    assert blocked(repo) is None


def test_a_held_commit_joins_the_round_only_once_re_committed(quiet, pr):
    commit(quiet, "held", at=-120)
    record(typed("make it blue"))
    assert "amend" in blocked(quiet)
    git(quiet, "commit", "-q", "--amend", "--no-edit")
    assert blocked(quiet) is None


def test_a_commit_through_another_spelling_of_the_checkout_is_seen(repo, pr):
    (repo / "sub").mkdir()
    assert "own command" in blocked(repo, "git -C sub commit -am x && git push")


@pytest.mark.parametrize("field,at", [("comments", "createdAt"), ("reviews", "submittedAt")])
def test_his_words_on_the_pr_count(quiet, pr, field, at):
    pr[field] = [{"author": {"login": "russ"}, at: stamp(-60)}]
    commit(quiet, "two")
    assert blocked(quiet) is None


def test_a_comment_the_session_posted_is_not_his_turn(quiet, pr):
    record({"type": "assistant", "timestamp": stamp(-70), "message": {"content": [
        {"type": "tool_use", "name": "Bash", "input": {"command": "gh pr comment 1 --body-file x"}}]}})
    pr["comments"] = [{"author": {"login": "russ"}, "createdAt": stamp(-60)}]
    commit(quiet, "two")
    assert blocked(quiet)


@pytest.mark.parametrize("words", ["/compact", "/model opus"])
def test_a_housekeeping_command_is_not_his_turn(repo, pr, words):
    name, _, args = words.partition(" ")
    record(typed(f"<command-name>{name}</command-name><command-args>{args}</command-args>"))
    commit(repo, "two")
    assert blocked(repo)


def test_restoring_a_file_is_not_a_head_move(repo, pr):
    record(typed("make it blue"))
    commit(repo, "two")
    assert blocked(repo, "git checkout -- one; git push") is None


def test_two_commits_are_blocked_even_after_his_turn(repo, pr):
    record(typed("make it blue"))
    commit(repo, "two")
    commit(repo, "three")
    assert "Squash" in blocked(repo)


@pytest.mark.parametrize("command", [
    "git add x && git commit -m x && git push", "git reset --soft HEAD~1; git push",
    "git merge main && git push origin feature"])
def test_a_push_chained_after_a_head_move_is_blocked(repo, pr, command):
    record(typed("make it blue"))
    assert "own command" in blocked(repo, command)


def test_a_merge_of_the_base_passes_and_does_not_use_his_turn(quiet, pr):
    git(quiet, "checkout", "-q", "main")
    commit(quiet, "main-moved", at=-30)
    git(quiet, "push", "-q", "origin", "main")
    git(quiet, "checkout", "-q", "feature")
    git(quiet, "merge", "-q", "--no-ff", "-m", "Merge main", "main")
    assert blocked(quiet) is None
    record(typed("make it blue"))
    git(quiet, "push", "-q")
    commit(quiet, "two")
    assert blocked(quiet) is None


def test_the_quoted_line_passes_when_a_transcript_holds_the_words(quiet, pr):
    record(typed("Please make the   header blue, thanks"), session="other")
    commit(quiet, "two", 'Blue header\n\nRussell asked: "make the header blue"')
    assert blocked(quiet) is None


@pytest.mark.parametrize("line", [
    'Russell asked: "make the footer red"', 'Russell asked: "header blue"'])
def test_a_quote_nobody_typed_or_too_short_to_tell_is_blocked(quiet, pr, line):
    record(typed("make the header blue"), session="other")
    commit(quiet, "two", f"Change\n\n{line}")
    assert blocked(quiet)


@pytest.mark.parametrize("command", [
    "git push --dry-run", "git push -n", "git push origin --delete feature", "git push origin :feature",
    "git push --tags", "git push origin tag v1", "git push origin main", "git status",
    "echo 'git push'"])
def test_a_push_that_adds_nothing_to_the_branch_passes(quiet, pr, command):
    commit(quiet, "two")
    assert blocked(quiet, command) is None
    assert not pr["calls"]


def test_a_first_push_passes(quiet, pr):
    git(quiet, "checkout", "-q", "-b", "fresh")
    commit(quiet, "two")
    commit(quiet, "three")
    assert blocked(quiet, "git push -u origin fresh") is None
    assert not pr["calls"]


def test_a_branch_with_no_open_pr_passes(quiet, pr):
    pr["state"] = "MERGED"
    commit(quiet, "two")
    commit(quiet, "three")
    assert blocked(quiet) is None


def test_no_transcript_passes(repo, pr):
    commit(repo, "two")
    assert blocked(repo, session="gone") is None


def test_the_hook_denies_the_push(quiet, pr, monkeypatch, capsys):
    commit(quiet, "two")
    payload = {"tool_name": "Bash", "tool_input": {"command": "git push"}, "cwd": str(quiet),
               "session_id": SESSION}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    monkeypatch.setitem(sys.modules, "pr_round", pr_round)
    with pytest.raises(SystemExit):
        verify_gate.run_hook()
    out = json.loads(capsys.readouterr().out)["hookSpecificOutput"]
    assert out["permissionDecision"] == "deny" and URL in out["permissionDecisionReason"]
