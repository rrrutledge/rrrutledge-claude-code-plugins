"""Tests for the writing-review gate (verify_gate.py).

Drive the script exactly as the harness does: the hook via stdin JSON, mint/check via
argv. Receipts are pointed at a per-test temp dir through WRITING_REVIEW_RECEIPT_DIR so
nothing touches the real ~/.claude store.
"""
import io
import json
import os
import subprocess
import sys
import time

import pytest

HOOK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "verify_gate.py")


@pytest.fixture(autouse=True)
def _isolated_send_confidence(tmp_path, monkeypatch):
    """Every passed stage now logs to send-confidence and launches a scorer, so point that
    log at a per-test dir and keep the judge off."""
    monkeypatch.setenv("SEND_CONFIDENCE_DIR", str(tmp_path / "sc-data"))
    monkeypatch.setenv("SEND_CONFIDENCE_JUDGE", "off")
    monkeypatch.delenv("SEND_CONFIDENCE_AUTO", raising=False)
    monkeypatch.delenv("SEND_CONFIDENCE_AUTO_DELAY", raising=False)
    monkeypatch.setenv("SEND_CONFIDENCE_SPAWN", "off")


def run(args, stdin=None, cwd=None, receipt_dir=None):
    env = dict(os.environ)
    if receipt_dir:
        env["WRITING_REVIEW_RECEIPT_DIR"] = receipt_dir
    return subprocess.run(
        [sys.executable, HOOK, *args],
        input=stdin,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
    )


def decision(stdout):
    text = (stdout or "").strip()
    if not text:
        return "DEFER"
    obj = json.loads(text)
    return obj["hookSpecificOutput"]["permissionDecision"].upper()  # ALLOW / DENY / ASK


def bash_payload(command):
    return json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})


def mcp_payload(tool):
    return json.dumps({"tool_name": tool, "tool_input": {}})


def write_body(tmp_path, name, text):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


# --- stage command detection + gating ---

def test_stage_without_receipt_is_blocked(tmp_path):
    receipts = str(tmp_path / "receipts")
    write_body(tmp_path, "reply.md", "Hi Dana - I can help with that.")
    r = run([], stdin=bash_payload("node gmail.js --reply --message-id=X --body-file=reply.md"),
            cwd=str(tmp_path), receipt_dir=receipts)
    assert decision(r.stdout) == "DENY"
    assert "writing-review" in r.stdout


def test_mint_then_stage_is_allowed_through(tmp_path):
    receipts = str(tmp_path / "receipts")
    body = write_body(tmp_path, "reply.md", "Hi Dana - I can help with that.")
    m = run(["mint", str(body)], receipt_dir=receipts)
    assert m.returncode == 0
    r = run([], stdin=bash_payload("node gmail.js --reply --message-id=X --body-file=reply.md"),
            cwd=str(tmp_path), receipt_dir=receipts)
    assert decision(r.stdout) == "DEFER"


def test_edit_after_review_reblocks(tmp_path):
    receipts = str(tmp_path / "receipts")
    body = write_body(tmp_path, "reply.md", "Original reviewed text.")
    run(["mint", str(body)], receipt_dir=receipts)
    body.write_text("Happy to help!", encoding="utf-8")  # edited after review
    r = run([], stdin=bash_payload("node gmail.js --reply --message-id=X --body-file=reply.md"),
            cwd=str(tmp_path), receipt_dir=receipts)
    assert decision(r.stdout) == "DENY"


def test_draft_new_gated(tmp_path):
    receipts = str(tmp_path / "receipts")
    write_body(tmp_path, "note.md", "A fresh outreach note with prose.")
    r = run([], stdin=bash_payload('node gmail.js --draft-new --to="a@b.com" --subject="Hi" --body-file=note.md'),
            cwd=str(tmp_path), receipt_dir=receipts)
    assert decision(r.stdout) == "DENY"


def test_ms_graph_body_file_gated(tmp_path):
    receipts = str(tmp_path / "receipts")
    write_body(tmp_path, "b.html", "<p>Some real prose here.</p>")
    r = run([], stdin=bash_payload("node mail.js --reply --message-id=X --body-file=b.html"),
            cwd=str(tmp_path), receipt_dir=receipts)
    assert decision(r.stdout) == "DENY"


@pytest.mark.parametrize("script", ["gmail.js", "mail.js"])
def test_reply_all_gated(tmp_path, script):
    receipts = str(tmp_path / "receipts")
    write_body(tmp_path, "r.md", "Some real prose here.")
    r = run([], stdin=bash_payload(f"node {script} --reply-all --message-id=X --body-file=r.md"),
            cwd=str(tmp_path), receipt_dir=receipts)
    assert decision(r.stdout) == "DENY"


@pytest.mark.parametrize("verb", ["create-reply-all", "create-reply"])
def test_ms_rest_json_space_form_gated(tmp_path, verb):
    receipts = str(tmp_path / "receipts")
    write_body(tmp_path, "d.json", '{"comment": "<p>reply prose</p>"}')
    r = run([], stdin=bash_payload(f"node outlook-mail.js {verb} MSGID --json d.json"),
            cwd=str(tmp_path), receipt_dir=receipts)
    assert decision(r.stdout) == "DENY"


def test_send_self_is_gated(tmp_path):
    receipts = str(tmp_path / "receipts")
    write_body(tmp_path, "s.md", "A note to myself with words.")
    r = run([], stdin=bash_payload("node mail.js --send-self --subject=Note --body-file=s.md"),
            cwd=str(tmp_path), receipt_dir=receipts)
    assert decision(r.stdout) == "DENY"


def test_slack_send_without_receipt_is_blocked(tmp_path):
    receipts = str(tmp_path / "receipts")
    write_body(tmp_path, "dm.md", "Theo - can you take a look at the pattern?")
    r = run([], stdin=bash_payload("node slack.js --send --channel=DAQPLK5PD --body-file=dm.md"),
            cwd=str(tmp_path), receipt_dir=receipts)
    assert decision(r.stdout) == "DENY"
    assert "writing-review" in r.stdout


def test_slack_send_mint_then_allowed_through(tmp_path):
    receipts = str(tmp_path / "receipts")
    body = write_body(tmp_path, "dm.md", "Theo - can you take a look at the pattern?")
    run(["mint", str(body)], receipt_dir=receipts)
    r = run([], stdin=bash_payload("node slack.js --send --channel=DAQPLK5PD --body-file=dm.md"),
            cwd=str(tmp_path), receipt_dir=receipts)
    assert decision(r.stdout) == "DEFER"


def test_slack_create_draft_without_receipt_is_blocked(tmp_path):
    receipts = str(tmp_path / "receipts")
    write_body(tmp_path, "dm.md", "Theo - can you take a look at the pattern?")
    r = run([], stdin=bash_payload("node slack.js --create-draft --channel=DAQPLK5PD --body-file=dm.md"),
            cwd=str(tmp_path), receipt_dir=receipts)
    assert decision(r.stdout) == "DENY"


def test_slack_list_drafts_not_gated(tmp_path):
    receipts = str(tmp_path / "receipts")
    r = run([], stdin=bash_payload("node slack.js --list-drafts --channel=DAQPLK5PD"),
            cwd=str(tmp_path), receipt_dir=receipts)
    assert decision(r.stdout) != "DENY"


def test_slack_send_draft_not_gated(tmp_path):
    """--send-draft sends a draft --create-draft already gated, like gmail.js --send-draft."""
    receipts = str(tmp_path / "receipts")
    r = run([], stdin=bash_payload("node slack.js --send-draft=Dr0CRA0BP71C --keep-unread --json"),
            cwd=str(tmp_path), receipt_dir=receipts)
    assert decision(r.stdout) != "DENY"


@pytest.mark.parametrize("flag", ["--body-file dm.md", "--body-file=dm.md"])
def test_teams_send_needs_a_receipt(tmp_path, flag):
    receipts = str(tmp_path / "receipts")
    body = write_body(tmp_path, "dm.md", "Theo - can you take a look at the pattern?")
    command = f"node teams-chat.js send 19:abc@thread.v2 {flag}"
    r = run([], stdin=bash_payload(command), cwd=str(tmp_path), receipt_dir=receipts)
    assert decision(r.stdout) == "DENY"
    run(["mint", str(body)], receipt_dir=receipts)
    r = run([], stdin=bash_payload(command), cwd=str(tmp_path), receipt_dir=receipts)
    assert decision(r.stdout) == "DEFER"


def test_teams_read_not_gated(tmp_path):
    r = run([], stdin=bash_payload("node teams-chat.js messages 19:abc@thread.v2 --top 20"),
            cwd=str(tmp_path), receipt_dir=str(tmp_path / "receipts"))
    assert decision(r.stdout) == "DEFER"


# --- things that must NOT be gated ---

def test_send_draft_not_gated(tmp_path):
    receipts = str(tmp_path / "receipts")
    r = run([], stdin=bash_payload("node gmail.js --send-draft --draft-id=ABC"),
            cwd=str(tmp_path), receipt_dir=receipts)
    assert decision(r.stdout) == "DEFER"


def test_pure_reaction_exempt(tmp_path):
    receipts = str(tmp_path / "receipts")
    write_body(tmp_path, "react.md", "👍")
    r = run([], stdin=bash_payload("node gmail.js --reply --message-id=X --body-file=react.md"),
            cwd=str(tmp_path), receipt_dir=receipts)
    assert decision(r.stdout) == "DEFER"


def test_unrelated_bash_defers(tmp_path):
    receipts = str(tmp_path / "receipts")
    r = run([], stdin=bash_payload("git status && ls -la"), cwd=str(tmp_path), receipt_dir=receipts)
    assert decision(r.stdout) == "DEFER"


def test_missing_body_file_fails_open(tmp_path):
    receipts = str(tmp_path / "receipts")
    r = run([], stdin=bash_payload("node gmail.js --reply --message-id=X --body-file=nope.md"),
            cwd=str(tmp_path), receipt_dir=receipts)
    assert decision(r.stdout) == "DEFER"


def test_unparseable_command_defers(tmp_path):
    receipts = str(tmp_path / "receipts")
    r = run([], stdin=bash_payload('node gmail.js --reply --body-file="unbalanced'),
            cwd=str(tmp_path), receipt_dir=receipts)
    assert decision(r.stdout) == "DEFER"


# --- MCP native Gmail ---

def test_native_gmail_create_draft_blocked(tmp_path):
    r = run([], stdin=mcp_payload("mcp__claude_ai_Gmail__create_draft"))
    assert decision(r.stdout) == "DENY"
    assert "gmail.js" in r.stdout


def test_native_gmail_send_blocked(tmp_path):
    r = run([], stdin=mcp_payload("mcp__claude_ai_Gmail__send_message"))
    assert decision(r.stdout) == "DENY"


def test_native_gmail_readonly_defers(tmp_path):
    r = run([], stdin=mcp_payload("mcp__claude_ai_Gmail__search_threads"))
    assert decision(r.stdout) == "DEFER"


def test_other_mcp_defers(tmp_path):
    r = run([], stdin=mcp_payload("mcp__playwright__browser_click"))
    assert decision(r.stdout) == "DEFER"


# --- check subcommand ---

def test_check_fails_without_receipt(tmp_path):
    receipts = str(tmp_path / "receipts")
    body = write_body(tmp_path, "t.md", "Prose needing review.")
    r = run(["check", str(body)], receipt_dir=receipts)
    assert r.returncode == 1


def test_check_passes_after_mint(tmp_path):
    receipts = str(tmp_path / "receipts")
    body = write_body(tmp_path, "t.md", "Prose needing review.")
    run(["mint", str(body)], receipt_dir=receipts)
    r = run(["check", str(body)], receipt_dir=receipts)
    assert r.returncode == 0


def test_check_reaction_passes_without_receipt(tmp_path):
    receipts = str(tmp_path / "receipts")
    body = write_body(tmp_path, "t.md", "✅")
    r = run(["check", str(body)], receipt_dir=receipts)
    assert r.returncode == 0


def test_compound_command_is_gated(tmp_path):
    receipts = str(tmp_path / "receipts")
    write_body(tmp_path, "reply.md", "A real reply with prose.")
    r = run([], stdin=bash_payload("echo staging && node gmail.js --reply --message-id=X --body-file=reply.md"),
            cwd=str(tmp_path), receipt_dir=receipts)
    assert decision(r.stdout) == "DENY"


def test_grep_mentioning_script_not_gated(tmp_path):
    receipts = str(tmp_path / "receipts")
    r = run([], stdin=bash_payload("grep --reply gmail.js"), cwd=str(tmp_path), receipt_dir=receipts)
    assert decision(r.stdout) == "DEFER"


def test_browser_composer_with_body_file_gated(tmp_path):
    receipts = str(tmp_path / "receipts")
    write_body(tmp_path, "teams-body.md", "Hey folks - here is the update.")
    r = run([], stdin=bash_payload("node .tmp/compose-teams.js --cdp-port=9222 --body-file=teams-body.md"),
            cwd=str(tmp_path), receipt_dir=receipts)
    assert decision(r.stdout) == "DENY"


def test_browser_composer_mint_then_pass(tmp_path):
    receipts = str(tmp_path / "receipts")
    body = write_body(tmp_path, "teams-body.md", "Hey folks - here is the update.")
    run(["mint", str(body)], receipt_dir=receipts)
    r = run([], stdin=bash_payload("node .tmp/compose-teams.js --cdp-port=9222 --body-file=teams-body.md"),
            cwd=str(tmp_path), receipt_dir=receipts)
    assert decision(r.stdout) == "DEFER"


def test_browser_screenshot_run_not_gated(tmp_path):
    receipts = str(tmp_path / "receipts")
    r = run([], stdin=bash_payload("node .tmp/screenshot.js --cdp-port=9222"),
            cwd=str(tmp_path), receipt_dir=receipts)
    assert decision(r.stdout) == "DEFER"


def test_body_file_without_cdp_or_known_script_not_gated(tmp_path):
    receipts = str(tmp_path / "receipts")
    write_body(tmp_path, "x.md", "Some prose in a file.")
    r = run([], stdin=bash_payload("node .tmp/other.js --body-file=x.md"),
            cwd=str(tmp_path), receipt_dir=receipts)
    assert decision(r.stdout) == "DEFER"


def test_malformed_stdin_defers(tmp_path):
    r = run([], stdin="not json")
    assert decision(r.stdout) == "DEFER"


# --- PR prose gate ---
#
# These build a throwaway git repo with a `main` base and a feature branch, so the hook's
# own `git diff` runs against real history exactly as it would at PR time.

def git(repo, *args):
    subprocess.run(["git", "-C", repo, *args], check=True, capture_output=True, text=True)


def make_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    r = str(repo)
    git(r, "init", "-q", "-b", "main")
    git(r, "config", "user.email", "t@t.t")
    git(r, "config", "user.name", "T")
    (repo / "seed.txt").write_text("seed\n", encoding="utf-8")
    git(r, "add", "-A")
    git(r, "commit", "-qm", "seed")
    git(r, "checkout", "-q", "-b", "feature")
    return repo


def commit_file(repo, relpath, text):
    p = repo / relpath
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    git(str(repo), "add", "-A")
    git(str(repo), "commit", "-qm", f"add {relpath}")
    return p


def test_pr_create_with_unreviewed_skill_blocked(tmp_path):
    receipts = str(tmp_path / "receipts")
    repo = make_repo(tmp_path)
    commit_file(repo, "plugins/x/skills/y/SKILL.md", "# Y\n\nReal shipped prose here.\n")
    r = run([], stdin=bash_payload("gh pr create --base main --title T --body B"),
            cwd=str(repo), receipt_dir=receipts)
    assert decision(r.stdout) == "DENY"
    assert "SKILL.md" in r.stdout


def test_pr_create_after_mint_passes(tmp_path):
    receipts = str(tmp_path / "receipts")
    repo = make_repo(tmp_path)
    body = commit_file(repo, "plugins/x/skills/y/SKILL.md", "# Y\n\nReal shipped prose here.\n")
    run(["mint", str(body)], receipt_dir=receipts)
    r = run([], stdin=bash_payload("gh pr create --base main --title T --body B"),
            cwd=str(repo), receipt_dir=receipts)
    assert decision(r.stdout) == "DEFER"


def post_payload(command, stdout):
    return json.dumps({"tool_name": "Bash", "tool_input": {"command": command},
                       "tool_response": {"stdout": stdout, "stderr": "", "interrupted": False},
                       "session_id": "sess-1"})


def test_post_hook_stages_an_opened_pr_as_a_code_draft(tmp_path):
    url = "https://github.com/Owner/Repo/pull/7"
    r = run(["post"], stdin=post_payload("gh pr create --base main --title T --body B", url + "\n"))
    assert r.returncode == 0 and r.stdout == ""
    data = tmp_path / "sc-data"
    (log,) = list(data.glob("code-log-*.jsonl"))
    staged = json.loads(log.read_text(encoding="utf-8").splitlines()[0])
    assert staged["event"] == "staged" and staged["message_type"] == "code"
    assert (staged["url"], staged["session_id"]) == (url, "sess-1")
    assert not list(data.glob("log-*.jsonl"))


@pytest.mark.parametrize("command,stdout", [
    ("gh pr create --base main", "pull request create failed: no commits\n"),
    ("gh pr view 7", "https://github.com/o/r/pull/7\n"),
    ("echo 'gh pr create' https://github.com/o/r/pull/7", "https://github.com/o/r/pull/7\n"),
    ("gh pr create --base main && gh pr list", "https://github.com/o/r/pull/7\nhttps://github.com/o/r/pull/5\n"),
])
def test_post_hook_records_only_a_pr_that_opened(tmp_path, command, stdout):
    r = run(["post"], stdin=post_payload(command, stdout))
    assert r.returncode == 0 and r.stdout == ""
    assert not list((tmp_path / "sc-data").glob("code-log-*.jsonl"))


@pytest.mark.parametrize("command, stdout, closed", [
    ("gh pr close 7 --delete-branch", "\u2713 Closed pull request Owner/Repo#7 (Add x)\n\u2713 Deleted branch b\n", ["7"]),
    ("gh pr close 7 && gh pr close 8", "\u2713 Closed pull request Owner/Repo#7 (X)\n\u2713 Closed pull request Owner/Repo#8 (Y)\n",
     ["7", "8"]),
    ("gh pr close 7", "! Pull request Owner/Repo#7 (X) is already closed\n", []),
    ("cat log.txt", "\u2713 Closed pull request Owner/Repo#7 (X)\n", []),
])
def test_post_hook_reads_the_outcome_of_each_pr_it_sees_closed(monkeypatch, command, stdout, closed):
    hooks = os.path.dirname(HOOK)
    monkeypatch.syspath_prepend(hooks)
    monkeypatch.syspath_prepend(os.path.join(os.path.dirname(hooks), "send-confidence"))
    import code_confidence
    import verify_gate
    seen = []
    monkeypatch.setattr(code_confidence, "record_pr_closed", seen.append)
    monkeypatch.delenv("SEND_CONFIDENCE_AUTO", raising=False)
    failed = {**json.loads(post_payload(command, "")), "error": "Exit code 1\n" + stdout + "failed to delete local branch b"}
    del failed["tool_response"]
    for payload in (post_payload(command, stdout), json.dumps(failed)):
        seen.clear()
        monkeypatch.setattr(sys, "stdin", io.StringIO(payload))
        assert verify_gate.run_post_hook() == 0
        assert seen == [f"https://github.com/Owner/Repo/pull/{n}" for n in closed]


def test_post_hook_survives_a_malformed_payload():
    r = run(["post"], stdin="not json")
    assert r.returncode == 0 and r.stdout == ""


def test_pr_create_reblocks_after_edit(tmp_path):
    receipts = str(tmp_path / "receipts")
    repo = make_repo(tmp_path)
    body = commit_file(repo, "docs/guide.md", "# Guide\n\nOriginal reviewed prose.\n")
    run(["mint", str(body)], receipt_dir=receipts)
    commit_file(repo, "docs/guide.md", "# Guide\n\nEdited prose after the review.\n")
    r = run([], stdin=bash_payload("gh pr create --base main"),
            cwd=str(repo), receipt_dir=receipts)
    assert decision(r.stdout) == "DENY"


def test_pr_ready_not_gated(tmp_path):
    # `gh pr ready` acts on an already-open PR whose prose reached Russell at create time,
    # so it is the time-to-merge step and is not gated - even with unreviewed prose present.
    receipts = str(tmp_path / "receipts")
    repo = make_repo(tmp_path)
    commit_file(repo, "README.md", "# Readme\n\nUnreviewed shipped prose.\n")
    r = run([], stdin=bash_payload("gh pr ready"), cwd=str(repo), receipt_dir=receipts)
    assert decision(r.stdout) == "DEFER"


def test_pr_merge_not_gated(tmp_path):
    receipts = str(tmp_path / "receipts")
    repo = make_repo(tmp_path)
    commit_file(repo, "README.md", "# Readme\n\nUnreviewed shipped prose.\n")
    r = run([], stdin=bash_payload("gh pr merge --squash"), cwd=str(repo), receipt_dir=receipts)
    assert decision(r.stdout) == "DEFER"


def test_pr_create_repo_flag_other_repo_defers(tmp_path):
    # `-R owner/other` names a DIFFERENT repo than the cwd's own (origin here), so the cwd
    # diff would gate the wrong repo's prose - defer.
    receipts = str(tmp_path / "receipts")
    repo = make_repo(tmp_path)
    git(str(repo), "remote", "add", "origin", "https://github.com/rrrutledge/mine.git")
    commit_file(repo, "README.md", "# Readme\n\nUnreviewed shipped prose.\n")
    r = run([], stdin=bash_payload("gh pr create -R owner/other --base main"),
            cwd=str(repo), receipt_dir=receipts)
    assert decision(r.stdout) == "DEFER"


def test_pr_create_repo_flag_same_repo_gates(tmp_path):
    # `-R <cwd's own owner/repo>` (the redundant defensive habit) targets this same repo, so
    # the cwd diff IS the PR's diff - gate it, denying when the changed prose has no receipt.
    receipts = str(tmp_path / "receipts")
    repo = make_repo(tmp_path)
    git(str(repo), "remote", "add", "origin", "https://github.com/rrrutledge/personal-ai-pod.git")
    commit_file(repo, "README.md", "# Readme\n\nUnreviewed shipped prose.\n")
    r = run([], stdin=bash_payload("gh pr create -R rrrutledge/personal-ai-pod --base main"),
            cwd=str(repo), receipt_dir=receipts)
    assert decision(r.stdout) == "DENY"
    assert "README.md" in r.stdout


def test_pr_create_repo_flag_same_repo_url_form_gates(tmp_path):
    # The `--repo` value is a full https URL while origin is an ssh URL for the same repo;
    # both normalize to the same `owner/repo`, so this still gates.
    receipts = str(tmp_path / "receipts")
    repo = make_repo(tmp_path)
    git(str(repo), "remote", "add", "origin", "git@github.com:rrrutledge/personal-ai-pod.git")
    commit_file(repo, "README.md", "# Readme\n\nUnreviewed shipped prose.\n")
    r = run([], stdin=bash_payload("gh pr create --repo https://github.com/rrrutledge/personal-ai-pod --base main"),
            cwd=str(repo), receipt_dir=receipts)
    assert decision(r.stdout) == "DENY"


def test_pr_create_repo_flag_no_remote_defers(tmp_path):
    # Flag present but the cwd repo has no remote to resolve, so the target can't be verified
    # as this same repo - defer (fail-open) rather than gate possibly-wrong prose.
    receipts = str(tmp_path / "receipts")
    repo = make_repo(tmp_path)
    commit_file(repo, "README.md", "# Readme\n\nUnreviewed shipped prose.\n")
    r = run([], stdin=bash_payload("gh pr create -R owner/other --base main"),
            cwd=str(repo), receipt_dir=receipts)
    assert decision(r.stdout) == "DEFER"


def test_pr_create_unreviewed_code_blocked(tmp_path):
    receipts = str(tmp_path / "receipts")
    repo = make_repo(tmp_path)
    commit_file(repo, "src/app.py", "print('hi')\n")
    r = run([], stdin=bash_payload("gh pr create --base main"),
            cwd=str(repo), receipt_dir=receipts)
    assert decision(r.stdout) == "DENY"
    assert "src/app.py" in r.stdout
    assert "pr-code-review" in r.stdout
    assert "mint --kind code" in r.stdout


def test_pr_create_after_code_mint_passes(tmp_path):
    receipts = str(tmp_path / "receipts")
    repo = make_repo(tmp_path)
    code = commit_file(repo, "src/app.py", "print('hi')\n")
    run(["mint", "--kind", "code", str(code)], receipt_dir=receipts)
    r = run([], stdin=bash_payload("gh pr create --base main"),
            cwd=str(repo), receipt_dir=receipts)
    assert decision(r.stdout) == "DEFER"


def test_prose_receipt_does_not_satisfy_code_gate(tmp_path):
    # A writing-review of a script's docstrings is not a code review of its logic.
    receipts = str(tmp_path / "receipts")
    repo = make_repo(tmp_path)
    code = commit_file(repo, "src/app.py", "print('hi')\n")
    run(["mint", str(code)], receipt_dir=receipts)
    r = run([], stdin=bash_payload("gh pr create --base main"),
            cwd=str(repo), receipt_dir=receipts)
    assert decision(r.stdout) == "DENY"


def test_code_mint_keeps_prior_prose_kind(tmp_path):
    receipts = str(tmp_path / "receipts")
    body = write_body(tmp_path, "tool.py", "def f():\n    return 1\n")
    run(["mint", str(body)], receipt_dir=receipts)
    run(["mint", "--kind", "code", str(body)], receipt_dir=receipts)
    receipt = read_receipt_for_test(receipts, body)
    assert receipt["kinds"] == ["code", "prose"]


def test_legacy_receipt_without_kinds_counts_as_prose(tmp_path):
    receipts = tmp_path / "receipts"
    receipts.mkdir()
    body = write_body(tmp_path, "reply.md", "Confirmed - see you Tuesday.")
    h = content_hash_for_test(normalized_text_for_test(body))
    (receipts / f"{h}.json").write_text(json.dumps({"sha256": h}), encoding="utf-8")
    r = run(["check", str(body)], receipt_dir=str(receipts))
    assert r.returncode == 0


def test_pr_create_mixed_diff_lists_both_kinds_in_one_denial(tmp_path):
    receipts = str(tmp_path / "receipts")
    repo = make_repo(tmp_path)
    commit_file(repo, "docs/guide.md", "# Guide\n\nUnreviewed prose.\n")
    commit_file(repo, "src/app.py", "print('hi')\n")
    r = run([], stdin=bash_payload("gh pr create --base main"),
            cwd=str(repo), receipt_dir=receipts)
    assert decision(r.stdout) == "DENY"
    assert "docs/guide.md" in r.stdout and "src/app.py" in r.stdout


def test_mint_several_code_files_at_once(tmp_path):
    receipts = str(tmp_path / "receipts")
    repo = make_repo(tmp_path)
    a = commit_file(repo, "src/a.py", "A = 1\n")
    b = commit_file(repo, "src/b.js", "export const b = 2;\n")
    r = run(["mint", "--kind", "code", str(a), str(b)], receipt_dir=receipts)
    assert r.returncode == 0
    r = run([], stdin=bash_payload("gh pr create --base main"),
            cwd=str(repo), receipt_dir=receipts)
    assert decision(r.stdout) == "DEFER"


def test_mint_rejects_unknown_kind(tmp_path):
    body = write_body(tmp_path, "a.py", "A = 1\n")
    r = run(["mint", "--kind", "config", str(body)], receipt_dir=str(tmp_path / "receipts"))
    assert r.returncode == 2


@pytest.mark.parametrize("relpath,text", [
    ("config/settings.json", '{"a": 1}\n'),
    ("package-lock.json", '{"lockfileVersion": 3}\n'),
    ("ci/workflow.yml", "on: push\n"),
    ("src/gen.py", "# @generated by protoc\nX = 1\n"),
    ("src/gen.go", "// Code generated by mockgen. DO NOT EDIT.\npackage x\n"),
    ("notes.txt", "Plain notes.\n"),
])
def test_pr_create_non_code_files_not_gated(tmp_path, relpath, text):
    receipts = str(tmp_path / "receipts")
    repo = make_repo(tmp_path)
    commit_file(repo, relpath, text)
    r = run([], stdin=bash_payload("gh pr create --base main"),
            cwd=str(repo), receipt_dir=receipts)
    assert decision(r.stdout) == "DEFER"


def test_pr_create_extensionless_shebang_script_is_code(tmp_path):
    receipts = str(tmp_path / "receipts")
    repo = make_repo(tmp_path)
    commit_file(repo, "bin/tool", "#!/usr/bin/env bash\necho hi\n")
    r = run([], stdin=bash_payload("gh pr create --base main"),
            cwd=str(repo), receipt_dir=receipts)
    assert decision(r.stdout) == "DENY"
    assert "bin/tool" in r.stdout


def test_pr_create_tmp_code_not_gated(tmp_path):
    receipts = str(tmp_path / "receipts")
    repo = make_repo(tmp_path)
    commit_file(repo, ".tmp/scratch.py", "print('scratch')\n")
    r = run([], stdin=bash_payload("gh pr create --base main"),
            cwd=str(repo), receipt_dir=receipts)
    assert decision(r.stdout) == "DEFER"


def test_pending_lists_unreviewed_by_kind(tmp_path):
    receipts = str(tmp_path / "receipts")
    repo = make_repo(tmp_path)
    commit_file(repo, "docs/guide.md", "# Guide\n\nUnreviewed prose.\n")
    code = commit_file(repo, "src/app.py", "print('hi')\n")
    r = run(["pending", "--base", "main"], cwd=str(repo), receipt_dir=receipts)
    assert r.returncode == 1
    lines = r.stdout.splitlines()
    assert any(l.startswith("prose: ") and l.endswith("/docs/guide.md") for l in lines)
    code_line = next(l for l in lines if l.startswith("code: "))
    assert code_line.endswith("/src/app.py")
    # pending prints paths mint can take as-is, from any cwd.
    run(["mint", "--kind", "code", code_line[len("code: "):]], receipt_dir=receipts)
    r = run(["pending", "--base", "main"], cwd=str(repo), receipt_dir=receipts)
    assert "src/app.py" not in r.stdout


def test_pr_create_head_flag_gates_named_branch(tmp_path):
    # `--head feature` from a checkout sitting on main still opens a PR of feature's commits.
    receipts = str(tmp_path / "receipts")
    repo = make_repo(tmp_path)
    commit_file(repo, "src/app.py", "print('hi')\n")
    git(str(repo), "checkout", "-q", "main")
    r = run([], stdin=bash_payload("gh pr create --head feature --base main"),
            cwd=str(repo), receipt_dir=receipts)
    assert decision(r.stdout) == "DENY"
    assert "src/app.py" in r.stdout


def test_hand_written_do_not_edit_comment_is_still_code(tmp_path):
    receipts = str(tmp_path / "receipts")
    repo = make_repo(tmp_path)
    commit_file(repo, "src/trust.py", "# Do not edit this set without updating tests\nX = 1\n")
    r = run([], stdin=bash_payload("gh pr create --base main"),
            cwd=str(repo), receipt_dir=receipts)
    assert decision(r.stdout) == "DENY"


def test_head_flag_mints_from_the_branch_worktree(tmp_path):
    # The branch is checked out in another worktree; the block message names files there,
    # so minting exactly what it prints lets the PR through.
    receipts = str(tmp_path / "receipts")
    repo = make_repo(tmp_path)
    commit_file(repo, "src/app.py", "print('hi')\n")
    git(str(repo), "checkout", "-q", "main")
    wt = tmp_path / "wt"
    git(str(repo), "worktree", "add", "-q", str(wt), "feature")
    r = run(["pending", "--head", "feature", "--base", "main"], cwd=str(repo),
            receipt_dir=receipts)
    path = r.stdout.strip()[len("code: "):]
    assert os.path.isfile(path) and "wt" in path
    run(["mint", "--kind", "code", path], receipt_dir=receipts)
    r = run([], stdin=bash_payload("gh pr create --head feature --base main"),
            cwd=str(repo), receipt_dir=receipts)
    assert decision(r.stdout) == "DEFER"


def test_writes_generated_output_comment_is_still_code(tmp_path):
    receipts = str(tmp_path / "receipts")
    repo = make_repo(tmp_path)
    commit_file(repo, "src/gen_config.py",
                "# Writes generated config - do not edit the output by hand\nX = 1\n")
    r = run([], stdin=bash_payload("gh pr create --base main"),
            cwd=str(repo), receipt_dir=receipts)
    assert decision(r.stdout) == "DENY"


def test_unshowable_file_is_skipped_rest_still_gated(tmp_path):
    receipts = str(tmp_path / "receipts")
    repo = make_repo(tmp_path)
    (tmp_path / "subsrc").mkdir()
    sub = make_repo(tmp_path / "subsrc")
    git(str(repo), "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "vendor/sub")
    git(str(repo), "commit", "-qm", "add submodule")
    commit_file(repo, "src/app.py", "print('hi')\n")
    r = run([], stdin=bash_payload("gh pr create --base main"),
            cwd=str(repo), receipt_dir=receipts)
    assert decision(r.stdout) == "DENY"
    assert "src/app.py" in r.stdout


def test_mint_pending_code_mints_only_pending_code(tmp_path):
    receipts = str(tmp_path / "receipts")
    repo = make_repo(tmp_path)
    commit_file(repo, "docs/guide.md", "# Guide\n\nUnreviewed prose.\n")
    commit_file(repo, "src/a.py", "A = 1\n")
    commit_file(repo, "src/b.py", "B = 2\n")
    r = run(["mint", "--kind", "code", "--pending", "--base", "main"], cwd=str(repo),
            receipt_dir=receipts)
    assert r.returncode == 0
    r = run(["pending", "--base", "main"], cwd=str(repo), receipt_dir=receipts)
    assert "code:" not in r.stdout
    assert "docs/guide.md" in r.stdout


def test_mint_kind_without_value_fails(tmp_path):
    body = write_body(tmp_path, "a.py", "A = 1\n")
    r = run(["mint", str(body), "--kind"], receipt_dir=str(tmp_path / "receipts"))
    assert r.returncode == 2


def test_makefile_is_code(tmp_path):
    receipts = str(tmp_path / "receipts")
    repo = make_repo(tmp_path)
    commit_file(repo, "Makefile", "all:\n\techo hi\n")
    r = run([], stdin=bash_payload("gh pr create --base main"),
            cwd=str(repo), receipt_dir=receipts)
    assert decision(r.stdout) == "DENY"


def test_pending_clean_branch_exits_zero(tmp_path):
    repo = make_repo(tmp_path)
    commit_file(repo, "config/settings.json", '{"a": 1}\n')
    r = run(["pending", "--base", "main"], cwd=str(repo), receipt_dir=str(tmp_path / "r"))
    assert r.returncode == 0 and r.stdout.strip() == ""


def test_pr_create_tmp_markdown_not_gated(tmp_path):
    receipts = str(tmp_path / "receipts")
    repo = make_repo(tmp_path)
    commit_file(repo, ".tmp/handoff-seed.md", "# Handoff\n\nA change-explanation, not shipped.\n")
    r = run([], stdin=bash_payload("gh pr create --base main"),
            cwd=str(repo), receipt_dir=receipts)
    assert decision(r.stdout) == "DEFER"


def test_pr_create_handoffs_dir_not_gated(tmp_path):
    receipts = str(tmp_path / "receipts")
    repo = make_repo(tmp_path)
    commit_file(repo, "handoffs/next.md", "# Next session\n\nSeed prose for a handoff.\n")
    r = run([], stdin=bash_payload("gh pr create --base main"),
            cwd=str(repo), receipt_dir=receipts)
    assert decision(r.stdout) == "DEFER"


def test_pr_create_default_base_resolves(tmp_path):
    receipts = str(tmp_path / "receipts")
    repo = make_repo(tmp_path)
    commit_file(repo, "docs/g.md", "# G\n\nUnreviewed prose with no --base flag.\n")
    r = run([], stdin=bash_payload("gh pr create --title T"),
            cwd=str(repo), receipt_dir=receipts)
    assert decision(r.stdout) == "DENY"


def test_pr_create_multi_file_lists_only_unreviewed(tmp_path):
    receipts = str(tmp_path / "receipts")
    repo = make_repo(tmp_path)
    reviewed = commit_file(repo, "docs/a.md", "# A\n\nReviewed prose.\n")
    commit_file(repo, "docs/b.md", "# B\n\nUnreviewed prose.\n")
    run(["mint", str(reviewed)], receipt_dir=receipts)
    r = run([], stdin=bash_payload("gh pr create --base main"),
            cwd=str(repo), receipt_dir=receipts)
    assert decision(r.stdout) == "DENY"
    assert "docs/b.md" in r.stdout
    assert "docs/a.md" not in r.stdout


def test_pr_create_pure_reaction_markdown_defers(tmp_path):
    receipts = str(tmp_path / "receipts")
    repo = make_repo(tmp_path)
    commit_file(repo, "docs/emoji.md", "👍\n")
    r = run([], stdin=bash_payload("gh pr create --base main"),
            cwd=str(repo), receipt_dir=receipts)
    assert decision(r.stdout) == "DEFER"


def test_grep_mentioning_gh_pr_create_not_gated(tmp_path):
    receipts = str(tmp_path / "receipts")
    repo = make_repo(tmp_path)
    commit_file(repo, "docs/g.md", "# G\n\nUnreviewed prose.\n")
    r = run([], stdin=bash_payload('grep -r "gh pr create" docs/g.md'),
            cwd=str(repo), receipt_dir=receipts)
    assert decision(r.stdout) == "DEFER"


def test_gh_pr_list_not_gated(tmp_path):
    receipts = str(tmp_path / "receipts")
    repo = make_repo(tmp_path)
    commit_file(repo, "docs/g.md", "# G\n\nUnreviewed prose.\n")
    r = run([], stdin=bash_payload("gh pr list"), cwd=str(repo), receipt_dir=receipts)
    assert decision(r.stdout) == "DEFER"


def test_pr_create_outside_git_repo_fails_open(tmp_path):
    receipts = str(tmp_path / "receipts")
    plain = tmp_path / "plain"
    plain.mkdir()
    r = run([], stdin=bash_payload("gh pr create --base main"),
            cwd=str(plain), receipt_dir=receipts)
    assert decision(r.stdout) == "DEFER"


def test_pr_create_base_uses_remote_not_stale_local(tmp_path):
    # gh diffs --base main against the REMOTE main. A local `main` that lags origin/main
    # must not drag unrelated files (changed on origin since) into this PR's diff.
    receipts = str(tmp_path / "receipts")
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)

    repo = make_repo(tmp_path)  # on `feature`, at the seed commit
    r = str(repo)
    git(r, "checkout", "-q", "main")
    git(r, "remote", "add", "origin", str(origin))
    # An unrelated prose file lands on the real (remote) main after our branch diverged.
    commit_file(repo, "docs/other.md", "# Other\n\nSomeone else's unreviewed prose.\n")
    git(r, "push", "-q", "origin", "main")  # origin/main = seed -> other
    git(r, "checkout", "-q", "feature")  # clean switch: other.md is committed, removed here
    git(r, "branch", "-f", "main", "feature")  # local main lags at seed, off HEAD so no dirt
    # Our branch changes only our own file, which we review + mint.
    body = commit_file(repo, "docs/mine.md", "# Mine\n\nMy reviewed prose.\n")
    run(["mint", str(body)], receipt_dir=receipts)
    r2 = run([], stdin=bash_payload("gh pr create --base main"),
             cwd=r, receipt_dir=receipts)
    assert decision(r2.stdout) == "DEFER"


# --- mint: review metadata on the receipt ---

def read_receipt_for_test(receipts, body):
    h = content_hash_for_test(normalized_text_for_test(body))
    with open(os.path.join(receipts, h + ".json"), encoding="utf-8") as fh:
        return json.load(fh)


def test_mint_records_rule_coverage_and_uncertain_spots(tmp_path):
    receipts = str(tmp_path / "receipts")
    body = write_body(tmp_path, "reply.md", "Confirmed - see you Tuesday at 2pm.")
    spots = write_body(tmp_path, "spots.txt", "- whether to thank them twice\n")
    r = run(["mint", str(body), "--rule-coverage", "4", "--uncertain-spots-file", str(spots)],
            receipt_dir=receipts)
    assert r.returncode == 0
    receipt = read_receipt_for_test(receipts, body)
    assert receipt["rule_coverage"] == 4
    assert receipt["uncertain_spots"] == "- whether to thank them twice"


def test_plain_mint_writes_no_log_row_and_null_review_fields(tmp_path):
    receipts = str(tmp_path / "receipts")
    body = write_body(tmp_path, "reply.md", "Confirmed - see you Tuesday at 2pm.")
    r = run(["mint", str(body)], receipt_dir=receipts)
    assert r.returncode == 0
    assert "send-confidence" not in r.stdout
    assert not (tmp_path / "sc-data").exists()
    receipt = read_receipt_for_test(receipts, body)
    assert receipt["rule_coverage"] is None and receipt["uncertain_spots"] is None


def test_mint_rejects_out_of_range_rule_coverage(tmp_path):
    body = write_body(tmp_path, "reply.md", "Confirmed - see you Tuesday at 2pm.")
    r = run(["mint", str(body), "--rule-coverage", "7"], receipt_dir=str(tmp_path / "receipts"))
    assert r.returncode == 2
    assert "1-5" in r.stderr


def test_mint_ignores_score_context_and_still_mints(tmp_path):
    receipts = str(tmp_path / "receipts")
    body = write_body(tmp_path, "reply.md", "Confirmed - see you Tuesday at 2pm.")
    r = run(["mint", str(body), "--score-context", str(tmp_path / "ctx.json")], receipt_dir=receipts)
    assert r.returncode == 0
    assert "prose review receipt minted" in r.stdout
    assert "--score-context is ignored" in r.stderr
    assert not (tmp_path / "sc-data").exists()
    read_receipt_for_test(receipts, body)


def normalized_text_for_test(path):
    with open(path, "rb") as fh:
        raw = fh.read()
    text = raw.decode("utf-8", errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()


def content_hash_for_test(text):
    import hashlib
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_pr_create_after_compound_command_gated(tmp_path):
    receipts = str(tmp_path / "receipts")
    repo = make_repo(tmp_path)
    commit_file(repo, "docs/g.md", "# G\n\nUnreviewed prose.\n")
    r = run([], stdin=bash_payload("git push -u origin feature && gh pr create --base main"),
            cwd=str(repo), receipt_dir=receipts)
    assert decision(r.stdout) == "DENY"


# --- every passed stage is logged and scored (send-confidence) ---

def sc_events(tmp_path, kind=None):
    events = []
    for path in (tmp_path / "sc-data").glob("log-*.jsonl"):
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                events.append(json.loads(line))
    return [e for e in events if kind is None or e.get("event") == kind]


def wait_for(predicate, timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.2)
    return False


def stage_payload(command, session_id="sess-1"):
    return json.dumps({"tool_name": "Bash", "session_id": session_id,
                       "tool_input": {"command": command}})


def minted_body(tmp_path, name, text):
    body = write_body(tmp_path, name, text)
    run(["mint", str(body)], receipt_dir=str(tmp_path / "receipts"))
    return body


def test_passed_stage_logs_staged_event_and_auto_scores(tmp_path):
    minted_body(tmp_path, "reply.md", "Hi Dana - Tuesday at 2pm works for me.")
    r = run([], stdin=stage_payload("node gmail.js --reply --message-id=M1 --account=isc --body-file=reply.md"),
            cwd=str(tmp_path), receipt_dir=str(tmp_path / "receipts"))
    assert decision(r.stdout) == "DEFER"
    staged = sc_events(tmp_path, "staged")
    assert len(staged) == 1
    s = staged[0]
    assert (s["channel"], s["account"], s["thread_ref"], s["session_id"], s["stage_kind"]) == \
        ("gmail", "isc", "M1", "sess-1", "draft")
    assert wait_for(lambda: sc_events(tmp_path, "scored"))
    scored = sc_events(tmp_path, "scored")
    assert len(scored) == 1
    assert scored[0]["source"] == "gate"
    assert scored[0]["sha256"] == s["sha256"]
    assert scored[0]["factors"]["content_latitude"] is None
    assert scored[0]["factors"]["fact_support"] is None
    assert wait_for(lambda: not list((tmp_path / "sc-data" / "pending").glob("*.json")))


def test_scorer_outlives_the_hook(tmp_path, monkeypatch):
    monkeypatch.setenv("SEND_CONFIDENCE_AUTO_DELAY", "3")
    minted_body(tmp_path, "reply.md", "Thanks - I'll send the deck over tomorrow morning.")
    started = time.time()
    r = run([], stdin=stage_payload("node gmail.js --reply --message-id=M2 --body-file=reply.md"),
            cwd=str(tmp_path), receipt_dir=str(tmp_path / "receipts"))
    elapsed = time.time() - started
    assert decision(r.stdout) == "DEFER"
    assert elapsed < 3, "the hook waited on the scorer"
    assert not sc_events(tmp_path, "scored")
    assert wait_for(lambda: sc_events(tmp_path, "scored"))


def test_same_draft_staged_twice_scores_once(tmp_path):
    receipts = str(tmp_path / "receipts")
    minted_body(tmp_path, "reply.md", "Confirmed - see you Tuesday at 2pm.")
    cmd = "node gmail.js --reply --message-id=M3 --body-file=reply.md"
    run([], stdin=stage_payload(cmd), cwd=str(tmp_path), receipt_dir=receipts)
    assert wait_for(lambda: sc_events(tmp_path, "scored"))
    run([], stdin=stage_payload(cmd), cwd=str(tmp_path), receipt_dir=receipts)
    assert len(sc_events(tmp_path, "staged")) == 2
    time.sleep(1)
    assert len(sc_events(tmp_path, "scored")) == 1


def test_stage_scores_with_receipt_coverage_and_transcript(tmp_path):
    receipts = str(tmp_path / "receipts")
    body = write_body(tmp_path, "reply.md", "Tuesday at 2pm works - see you then.")
    run(["mint", str(body), "--rule-coverage", "5"], receipt_dir=receipts)
    transcript = tmp_path / "transcript.jsonl"
    transcript.write_text("\n".join(json.dumps(e) for e in [
        {"type": "user", "message": {"role": "user", "content": "Reply to Dana confirming Tuesday."}},
        {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t", "content": "Dana: Tuesday at 2pm?"}]}},
    ]) + "\n", encoding="utf-8")
    payload = json.dumps({"tool_name": "Bash", "session_id": "s9", "transcript_path": str(transcript),
                          "tool_input": {"command": "node gmail.js --reply --message-id=M4 --body-file=reply.md"}})
    r = run([], stdin=payload, cwd=str(tmp_path), receipt_dir=receipts)
    assert decision(r.stdout) == "DEFER"
    assert wait_for(lambda: sc_events(tmp_path, "scored"))
    scored = sc_events(tmp_path, "scored")[0]
    assert scored["factors"]["rule_coverage"] == 100
    assert scored["turns_before_draft"] == 0


def test_denied_stage_logs_nothing(tmp_path):
    write_body(tmp_path, "reply.md", "Unreviewed text.")
    r = run([], stdin=stage_payload("node gmail.js --reply --message-id=X --body-file=reply.md"),
            cwd=str(tmp_path), receipt_dir=str(tmp_path / "receipts"))
    assert decision(r.stdout) == "DENY"
    assert not sc_events(tmp_path)


def test_slack_send_is_a_direct_send_stage(tmp_path):
    minted_body(tmp_path, "msg.md", "Shipped - the fix is live now.")
    r = run([], stdin=stage_payload("node slack.js --send --channel=C123 --thread-ts=171.5 --body-file=msg.md"),
            cwd=str(tmp_path), receipt_dir=str(tmp_path / "receipts"))
    assert decision(r.stdout) == "DEFER"
    s = sc_events(tmp_path, "staged")[0]
    assert (s["channel"], s["recipient"], s["thread_ref"], s["stage_kind"]) == ("slack", "C123", "171.5", "send")
    assert wait_for(lambda: sc_events(tmp_path, "scored"))
    assert sc_events(tmp_path, "scored")[0]["stage_kind"] == "send"


def test_teams_send_is_a_direct_send_stage(tmp_path):
    minted_body(tmp_path, "msg.md", "Shipped - the fix is live now.")
    r = run([], stdin=stage_payload("node teams-chat.js send 19:abc@thread.v2 --body-file msg.md"),
            cwd=str(tmp_path), receipt_dir=str(tmp_path / "receipts"))
    assert decision(r.stdout) == "DEFER"
    s = sc_events(tmp_path, "staged")[0]
    assert (s["channel"], s["recipient"], s["stage_kind"]) == ("teams", "19:abc@thread.v2", "send")
    assert wait_for(lambda: sc_events(tmp_path, "scored"))


def test_outlook_work_reply_reads_recipient_and_scores_the_body(tmp_path):
    payload = {"comment": "<p>Happy to join on Thursday.</p>", "to": ["pat@corp.com"]}
    minted_body(tmp_path, "reply.json", json.dumps(payload))
    r = run([], stdin=stage_payload("node outlook-mail.js create-reply-all AAMk123 --json reply.json"),
            cwd=str(tmp_path), receipt_dir=str(tmp_path / "receipts"))
    assert decision(r.stdout) == "DEFER"
    s = sc_events(tmp_path, "staged")[0]
    assert (s["channel"], s["recipient"], s["thread_ref"]) == ("outlook-work", "pat@corp.com", "AAMk123")
    assert wait_for(lambda: sc_events(tmp_path, "scored"))
    draft_id = sc_events(tmp_path, "scored")[0]["draft_id"]
    snapshot = (tmp_path / "sc-data" / "drafts" / f"{draft_id}.txt").read_text(encoding="utf-8")
    assert snapshot == "Happy to join on Thursday."


def test_teams_composer_stage_is_logged_as_teams(tmp_path):
    minted_body(tmp_path, "teams.md", "Sounds good, I'll take that one.")
    r = run([], stdin=stage_payload("node teams-compose.js --cdp-port=9222 --body-file=teams.md"),
            cwd=str(tmp_path), receipt_dir=str(tmp_path / "receipts"))
    assert decision(r.stdout) == "DEFER"
    assert sc_events(tmp_path, "staged")[0]["channel"] == "teams"


def test_revised_restage_supersedes_the_earlier_draft(tmp_path):
    receipts = str(tmp_path / "receipts")
    cmd = "node gmail.js --reply --message-id=M9 --body-file=reply.md"
    minted_body(tmp_path, "reply.md", "First version of the reply.")
    run([], stdin=stage_payload(cmd), cwd=str(tmp_path), receipt_dir=receipts)
    assert wait_for(lambda: len(sc_events(tmp_path, "scored")) == 1)
    first_id = sc_events(tmp_path, "scored")[0]["draft_id"]
    minted_body(tmp_path, "reply.md", "Second, revised version of the reply.")
    run([], stdin=stage_payload(cmd), cwd=str(tmp_path), receipt_dir=receipts)
    assert wait_for(lambda: len(sc_events(tmp_path, "scored")) == 2)
    outcomes = sc_events(tmp_path, "outcome")
    assert [(o["draft_id"], o["disposition"]) for o in outcomes] == [(first_id, "superseded")]


def test_auto_off_logs_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("SEND_CONFIDENCE_AUTO", "off")
    minted_body(tmp_path, "reply.md", "Hi - all set on my end.")
    r = run([], stdin=stage_payload("node gmail.js --reply --message-id=X --body-file=reply.md"),
            cwd=str(tmp_path), receipt_dir=str(tmp_path / "receipts"))
    assert decision(r.stdout) == "DEFER"
    assert not sc_events(tmp_path)


def test_unwritable_log_still_passes_the_stage(tmp_path, monkeypatch):
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setenv("SEND_CONFIDENCE_DIR", str(blocker))
    minted_body(tmp_path, "reply.md", "Hi - all set on my end.")
    r = run([], stdin=stage_payload("node gmail.js --reply --message-id=X --body-file=reply.md"),
            cwd=str(tmp_path), receipt_dir=str(tmp_path / "receipts"))
    assert r.returncode == 0
    assert decision(r.stdout) == "DEFER"


# --- a direct send posts only text the gate has checked ---

SEND = "node slack.js --send --channel=D1 --body-file="


def gate(tmp_path, command, cwd=None, payload_cwd=None):
    payload = {"tool_name": "Bash", "tool_input": {"command": command}}
    if payload_cwd:
        payload["cwd"] = str(payload_cwd)
    r = run([], stdin=json.dumps(payload), cwd=str(cwd or tmp_path),
            receipt_dir=str(tmp_path / "receipts"))
    return decision(r.stdout), r.stdout


def test_send_tilde_path_is_blocked(tmp_path):
    # bash expands `~` in `--body-file ~/x` but not in `--body-file=~/x`, so the gate can't
    # know which file the send reads.
    minted_body(tmp_path, "msg.md", "Theo - the fix is live.")
    assert gate(tmp_path, SEND + "~/msg.md")[0] == "DENY"
    assert gate(tmp_path, "node slack.js --send --channel=D1 --body-file ~/msg.md")[0] == "DENY"


def test_send_variable_path_is_blocked_with_the_fix(tmp_path):
    minted_body(tmp_path, "msg.md", "Theo - the fix is live.")
    verdict, out = gate(tmp_path, "F=msg.md; " + SEND + "$F")
    assert verdict == "DENY"
    assert "literal path" in out


@pytest.mark.skipif(os.name != "nt", reason="MSYS drive paths exist only on Windows")
def test_send_msys_drive_path_is_resolved(tmp_path):
    body = write_body(tmp_path, "msg.md", "Theo - the fix is live.")
    drive, rest = os.path.splitdrive(str(body))
    msys = "/" + drive[0].lower() + rest.replace("\\", "/")
    assert gate(tmp_path, SEND + msys)[0] == "DENY"
    run(["mint", str(body)], receipt_dir=str(tmp_path / "receipts"))
    assert gate(tmp_path, SEND + msys)[0] == "DEFER"


def test_send_with_glued_semicolon_is_gated(tmp_path):
    write_body(tmp_path, "msg.md", "Theo - the fix is live.")
    assert gate(tmp_path, SEND + "msg.md; echo done")[0] == "DENY"
    assert gate(tmp_path, SEND + "msg.md;")[0] == "DENY"


def test_send_after_cd_is_blocked(tmp_path):
    (tmp_path / "sub").mkdir()
    minted_body(tmp_path, "msg.md", "Theo - the fix is live.")
    write_body(tmp_path / "sub", "msg.md", "Unreviewed other text.")
    verdict, out = gate(tmp_path, "cd sub && " + SEND + "msg.md")
    assert verdict == "DENY"
    assert "its own Bash command" in out


def test_send_after_file_rewrite_in_same_command_is_blocked(tmp_path):
    minted_body(tmp_path, "reviewed.md", "Theo - the fix is live.")
    write_body(tmp_path, "new.md", "Unreviewed replacement text.")
    assert gate(tmp_path, "cp new.md reviewed.md && " + SEND + "reviewed.md")[0] == "DENY"


def test_send_with_command_substitution_is_blocked(tmp_path):
    minted_body(tmp_path, "msg.md", "Theo - the fix is live.")
    assert gate(tmp_path, SEND + "msg.md --channel=$(cp new.md msg.md)")[0] == "DENY"


def test_send_of_missing_file_is_blocked(tmp_path):
    assert gate(tmp_path, SEND + "nope.md")[0] == "DENY"


def test_second_send_in_one_command_is_blocked(tmp_path):
    minted_body(tmp_path, "a.md", "Theo - the fix is live.")
    write_body(tmp_path, "b.md", "Unreviewed second message.")
    assert gate(tmp_path, SEND + "a.md && " + SEND + "b.md")[0] == "DENY"


def test_send_self_after_another_command_is_blocked(tmp_path):
    minted_body(tmp_path, "s.md", "A note to myself with words.")
    assert gate(tmp_path, "echo hi\nnode mail.js --send-self --subject=N --body-file=s.md")[0] == "DENY"


def test_send_after_commented_line_is_blocked(tmp_path):
    minted_body(tmp_path, "msg.md", "Theo - the fix is live.")
    assert gate(tmp_path, "cp new.md msg.md # prep\n" + SEND + "msg.md")[0] == "DENY"


def test_send_to_hash_channel_is_gated(tmp_path):
    write_body(tmp_path, "msg.md", "Unreviewed text.")
    assert gate(tmp_path, "node slack.js --send --channel=#general --body-file=msg.md")[0] == "DENY"


@pytest.mark.parametrize("joiner", [" & ", " | ", " && "])
def test_send_with_command_after_it_is_blocked(tmp_path, joiner):
    minted_body(tmp_path, "msg.md", "Theo - the fix is live.")
    assert gate(tmp_path, SEND + "msg.md" + joiner + "cp new.md msg.md")[0] == "DENY"


@pytest.mark.parametrize("command", [
    "bash -c 'cp new.md msg.md; " + SEND + "msg.md'",
    "eval '" + SEND + "msg.md'",
    SEND + "msg.md --thread-ts=$'a\\'b'",
])
def test_send_the_parse_cannot_reach_is_blocked(tmp_path, command):
    minted_body(tmp_path, "msg.md", "Theo - the fix is live.")
    assert gate(tmp_path, command)[0] == "DENY"


@pytest.mark.parametrize("command", [
    "node slack.js --create-draft --send --channel=D1 --body-file=$F",
    "node slack.js --send=1 --channel=D1 --body-file=new.md",
    "node mail.js --send-self=1 --subject=x --body-file=new.md",
    "node teams-chat.js send 19:abc --body-file <(cat new.md)",
    "node slack.js --send --channel=D1 --body-file=<(cat new.md)",
    "eval cp new.md msg.md\\; " + SEND + "msg.md",
    "bash -lc 'cp new.md msg.md; " + SEND + "msg.md'",
    "node slack.js --send --channel=D1 '#note' --body-file=new.md",
])
def test_send_review_round_two_gaps_are_blocked(tmp_path, command):
    minted_body(tmp_path, "msg.md", "Theo - the fix is live.")
    write_body(tmp_path, "new.md", "Unreviewed replacement text.")
    assert gate(tmp_path, command)[0] == "DENY"


@pytest.mark.parametrize("command", [
    'echo "' + SEND + 'new.md" | bash',
    'bash <<< "' + SEND + 'new.md"',
    'cmd /C "' + SEND + 'new.md"',
    "node -p \"require('child_process').execSync('" + SEND + "new.md')\"",
    "node Slack.JS --send --channel=D1 --body-file=new.md",
])
def test_send_review_round_three_gaps_are_blocked(tmp_path, command):
    write_body(tmp_path, "new.md", "Unreviewed replacement text.")
    assert gate(tmp_path, command)[0] == "DENY"


@pytest.mark.parametrize("command", [
    'grep -c "slack.js --send" SKILL.md',
    'python .tmp/probe.py "slack.js --send"',
])
def test_mentioning_a_send_without_running_one_defers(tmp_path, command):
    assert gate(tmp_path, command)[0] == "DEFER"


def test_quoted_hash_word_does_not_hide_a_draft(tmp_path):
    write_body(tmp_path, "new.md", "Unreviewed draft text.")
    cmd = 'node gmail.js --draft-new --to=x --subject "#1 update" --body-file=new.md'
    assert gate(tmp_path, cmd)[0] == "DENY"


def test_send_with_body_flag_twice_is_blocked(tmp_path):
    minted_body(tmp_path, "a.md", "Theo - the fix is live.")
    write_body(tmp_path, "b.md", "Unreviewed text.")
    assert gate(tmp_path, SEND + "a.md --body-file=b.md")[0] == "DENY"


def test_unreviewed_send_is_told_it_posts(tmp_path):
    write_body(tmp_path, "msg.md", "Unreviewed text.")
    verdict, out = gate(tmp_path, SEND + "msg.md")
    assert verdict == "DENY"
    assert "posts a message directly" in out


def test_quoted_send_mention_in_other_command_defers(tmp_path):
    assert gate(tmp_path, 'git commit -m "gate slack.js --send better"')[0] == "DEFER"


TEAMS_SEND = "node teams-chat.js send 19:abc@thread.v2 --body-file "


@pytest.mark.parametrize("command", [
    "cp new.md msg.md && " + TEAMS_SEND + "msg.md",
    TEAMS_SEND + "msg.md && " + TEAMS_SEND + "other.md",
    TEAMS_SEND + "~/msg.md",
    TEAMS_SEND + "$F",
    "bash -c '" + TEAMS_SEND + "msg.md'",
])
def test_teams_send_holes_are_blocked(tmp_path, command):
    minted_body(tmp_path, "msg.md", "Theo - the fix is live.")
    assert gate(tmp_path, command)[0] == "DENY"


def test_reviewed_teams_send_on_its_own_passes(tmp_path):
    minted_body(tmp_path, "msg.md", "Theo - the fix is live.")
    assert gate(tmp_path, TEAMS_SEND + "msg.md;")[0] == "DEFER"


def test_send_resolves_relative_path_against_payload_cwd(tmp_path):
    sub = tmp_path / "sub"
    sub.mkdir()
    write_body(sub, "msg.md", "Unreviewed text in the shell's directory.")
    minted_body(tmp_path, "msg.md", "Reviewed text in the hook's directory.")
    assert gate(tmp_path, SEND + "msg.md", payload_cwd=sub)[0] == "DENY"


def test_reviewed_send_on_its_own_passes(tmp_path):
    minted_body(tmp_path, "msg.md", "Theo - the fix is live.")
    assert gate(tmp_path, SEND + "msg.md 2>&1")[0] == "DEFER"


def test_every_draft_stage_in_one_command_is_gated(tmp_path):
    minted_body(tmp_path, "a.md", "A reviewed reply.")
    write_body(tmp_path, "b.md", "An unreviewed reply.")
    cmd = ("node gmail.js --reply --message-id=X --body-file=a.md && "
           "node gmail.js --reply --message-id=Y --body-file=b.md")
    assert gate(tmp_path, cmd)[0] == "DENY"


def test_every_passed_draft_stage_is_logged(tmp_path):
    minted_body(tmp_path, "a.md", "A reviewed reply.")
    minted_body(tmp_path, "b.md", "Another reviewed reply.")
    cmd = ("node gmail.js --reply --message-id=X --body-file=a.md && "
           "node gmail.js --reply --message-id=Y --body-file=b.md")
    assert gate(tmp_path, cmd)[0] == "DEFER"
    assert sorted(s["thread_ref"] for s in sc_events(tmp_path, "staged")) == ["X", "Y"]


def test_draft_with_unresolvable_path_fails_open(tmp_path):
    # A draft that slips past lands in front of Russell unsent, so the gate keeps its
    # fail-open stance there rather than blocking a stage it cannot read.
    assert gate(tmp_path, "cd sub && node gmail.js --reply --message-id=X --body-file=$F")[0] == "DEFER"
