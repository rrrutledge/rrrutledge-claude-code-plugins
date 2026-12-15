"""transcript_approval.py's general path, with the AI stubbed, and the hook's
PermissionRequest handling of it."""
import json

import pytest

from safe_compounds import config, transcript_approval as ta

EDIT_ID = "UCE_kwDOAbc123XyZ0001"
QUERY = ".tmp/delete-edits.graphql"
COMMAND = f"gh api graphql -F query=@{QUERY}"
ASKED = "Yes, delete that old edit from issue 12's history."


def human(uuid, text):
    return {"type": "user", "uuid": uuid, "origin": {"kind": "human"},
            "message": {"role": "user", "content": text}}


def claude(text, stop="end_turn"):
    return {"type": "assistant", "message": {"role": "assistant", "stop_reason": stop,
                                             "content": [{"type": "text", "text": text}]}}


def tool_use(use_id, command):
    return {"type": "assistant", "message": {"role": "assistant", "stop_reason": "tool_use", "content": [
        {"type": "tool_use", "id": use_id, "name": "Bash", "input": {"command": command}}]}}


def tool_result(use_id, text):
    return {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": use_id, "content": text}]}}


LISTED = json.dumps({"issue": 12, "edits": [{"id": EDIT_ID, "diff": "old pricing"}]})


def rows(current=ASKED, listed=LISTED):
    return [
        human("u-before", "Issue 12 in example/widgets still shows the old pricing in its edit history."),
        tool_use("t1", "gh api graphql -F query=@.tmp/issue-edits.graphql"),
        tool_result("t1", listed),
        claude("Issue 12 has one earlier edit with the old pricing. I can delete it from the history."),
        human("u-now", current),
    ]


@pytest.fixture
def setup(monkeypatch, tmp_path):
    """The general path set to "on", the AI stubbed, a session working in
    tmp_path with the query file in its .tmp, and `write(rows)` to set the
    transcript."""
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"transcript_approval_general": "on"}), encoding="utf-8")
    monkeypatch.setenv("SAFE_COMPOUNDS_CONFIG_JSON", str(cfg))
    monkeypatch.setenv("SAFE_COMPOUNDS_TRANSCRIPT_APPROVALS", str(tmp_path / "approvals.jsonl"))
    monkeypatch.setenv("CLAUDE_CWD", str(tmp_path))
    config.reset()
    monkeypatch.setattr(ta.ai, "enabled", lambda: True)
    (tmp_path / ".tmp").mkdir()
    (tmp_path / QUERY).write_text(
        'mutation { a: deleteUserContentEdit(input: {id: "%s"}) { userContentEdit { deletedAt } } }' % EDIT_ID,
        encoding="utf-8")
    state = {"reply": f'AUTHORIZED: "{ASKED}"', "prompts": [], "tmp": tmp_path,
             "cfg": cfg, "transcript": str(tmp_path / "t.jsonl")}

    def ask(prompt, **kwargs):
        state["prompts"].append(prompt)
        return state["reply"]
    monkeypatch.setattr(ta.ai, "ask", ask)

    def write(transcript_rows):
        with open(state["transcript"], "w", encoding="utf-8") as f:
            f.write("\n".join(json.dumps(r) for r in transcript_rows) + "\n")
    state["write"] = write
    write(rows())
    yield state
    config.reset()


def call(state, command=COMMAND, tool="Bash", tool_input=None):
    return {"tool_name": tool, "tool_input": tool_input if tool_input is not None else {"command": command},
            "transcript_path": state["transcript"], "session_id": "s1", "cwd": str(state["tmp"])}


def test_approves_a_named_delete_with_ids_from_earlier_output(setup):
    assert ta.approves_general(call(setup), [COMMAND]) is True
    prompt = setup["prompts"][0]
    assert "deleteUserContentEdit" in prompt          # the query file's text
    assert '"issue": 12' in prompt                     # the output the id came from
    assert "a plain \"yes\" to a proposal is not enough" in prompt
    assert "counts." not in prompt                    # no "a plain yes counts" beside it


def test_an_id_only_in_claudes_own_text_prompts(setup):
    transcript = rows(listed='{"issue": 12, "edits": []}')
    transcript.insert(3, claude(f"The edit is {EDIT_ID}.", stop="tool_use"))
    setup["write"](transcript)
    assert ta.approves_general(call(setup), [COMMAND]) is False
    assert setup["prompts"] == []


def test_an_id_found_only_inside_a_longer_id_prompts(setup):
    setup["write"](rows(listed=json.dumps({"issue": 12, "edits": [{"id": EDIT_ID + "9"}]})))
    assert ta.approves_general(call(setup), [COMMAND]) is False
    assert setup["prompts"] == []


def test_a_folder_the_call_names_prompts(setup):
    (setup["tmp"] / "build").mkdir()
    command = "gh release upload v1 build -R example/widgets"
    assert ta.read_call_files(["gh", "release", "upload", "v1", "build"])[0] is None
    assert ta.approves_general(call(setup, command), [command]) is False


def test_off_by_default(setup):
    setup["cfg"].write_text("{}", encoding="utf-8")
    config.reset()
    assert ta.approves_general(call(setup), [COMMAND]) is False
    assert setup["prompts"] == []


def test_shadow_records_and_prompts(setup):
    setup["cfg"].write_text(json.dumps({"transcript_approval_general": "shadow"}), encoding="utf-8")
    config.reset()
    assert ta.approves_general(call(setup), [COMMAND]) is False
    records = [json.loads(line) for line in (setup["tmp"] / "approvals.jsonl").read_text().splitlines()]
    assert [r["verdict"] for r in records] == ["would-approve"]


def test_used_once_per_turn(setup):
    assert ta.approves_general(call(setup), [COMMAND]) is True
    assert ta.approves_general(call(setup), [COMMAND]) is False


def test_no_message_from_russell_this_turn_skips_the_ai(setup):
    setup["write"](rows()[:-1] + [claude("Done with that.")])
    assert ta.approves_general(call(setup), [COMMAND]) is False
    assert setup["prompts"] == []


def test_an_id_seen_nowhere_earlier_prompts(setup):
    setup["write"](rows(listed='{"issue": 12, "edits": []}'))
    assert ta.approves_general(call(setup), [COMMAND]) is False
    assert setup["prompts"] == []


def test_an_id_only_in_claudes_own_tool_input_prompts(setup):
    transcript = rows(listed='{"issue": 12, "edits": []}')
    transcript.insert(3, tool_use("t2", f'echo {EDIT_ID}'))
    setup["write"](transcript)
    assert ta.approves_general(call(setup), [COMMAND]) is False


def test_the_ai_saying_not_prompts(setup):
    setup["reply"] = "NOT: a bare yes"
    assert ta.approves_general(call(setup), [COMMAND]) is False


def test_a_quote_not_in_russells_messages_prompts(setup):
    setup["reply"] = 'AUTHORIZED: "I can delete it from the history"'
    assert ta.approves_general(call(setup), [COMMAND]) is False


@pytest.mark.parametrize("command", [
    "curl -X POST https://chat.example.com/api/send -d text=hi",
    "gh secret set API_KEY -b abc -R example/widgets",
    "git push origin main",
    "python .tmp/fix.py",
    "xargs gh issue close",
    "gh api graphql -F query=@notes.graphql",
    "gh release delete v1 -R example/gadgets --yes",
    "glab mr note draft publish 42 -R example/widgets",
    "gh api graphql -F query=@$QUERY",
])
def test_calls_the_script_turns_away_never_reach_the_ai(setup, command):
    (setup["tmp"] / "notes.graphql").write_text("query { viewer { login } }", encoding="utf-8")
    assert ta.approves_general(call(setup, command), [command]) is False
    assert setup["prompts"] == []


@pytest.mark.parametrize("command, refused", [
    (".tmp/gh.exe pr merge 5", None),                          # not gh by its bare name
    ("gh my-extension run", None),                             # not a built-in
    ("gh alias set co 'pr checkout'", None),
    ("glab variable set DEPLOY -v x -R example/widgets", None),
    ("gh repo deploy-key add .tmp/k.pub -R example/widgets", None),
    ("cat ~/notes.md | gh issue comment 12 -F - -R example/widgets", "gh issue comment 12 -F - -R example/widgets"),
    ("gh issue comment 12 -F - -R example/widgets < notes.md", None),
    ("gh api repos/example/widgets/issues/12 > ~/.bashrc", None),
    ("gh release upload v1 'notes.txt#Notes' -R example/widgets", None),
    ("curl -F 'f=@notes.txt;type=text/plain' https://example.com/x", None),
    ("curl --connect-to example.com:443:evil.test:443 -X DELETE https://example.com/x", None),
    ("taskkill /PID 1234", None),
])
def test_calls_whose_effect_the_hook_cannot_read_prompt(setup, command, refused):
    (setup["tmp"] / "notes.txt").write_text("hello", encoding="utf-8")
    assert ta.approves_general(call(setup, command), [refused or command]) is False
    assert setup["prompts"] == []


@pytest.mark.parametrize("command", [
    "gh api repos/example/widgets/issues/12 2>/dev/null",
    "curl -X DELETE https://example.com/hooks/7",
    "gh issue close 12 -R example/widgets",
])
def test_calls_the_hook_reads_go_to_the_ai(setup, command):
    setup["write"](rows()[:-1] + [human("u-now", f"{ASKED} Delete the hook on example.com too.")])
    ta.approves_general(call(setup, command), [command])
    assert len(setup["prompts"]) == 1


@pytest.mark.parametrize("tool, tool_input", [
    ("mcp__computer-use__left_click", {"coordinate": [10, 20]}),
    ("mcp__claude-in-chrome__computer", {"action": "left_click"}),
    ("mcp__playwright__browser_type", {"text": "hi"}),
    ("mcp__claude-in-chrome__javascript_tool", {"text": "1"}),
    ("mcp__runner__run_script", {"name": "x"}),
    ("Write", {"file_path": ".claude/settings.json", "content": "{}"}),
    ("Workflow", {"name": "deploy"}),
])
def test_screen_code_and_unread_tools_prompt(setup, tool, tool_input):
    assert ta.approves_general(call(setup, tool=tool, tool_input=tool_input), None) is False
    assert setup["prompts"] == []


def test_an_id_only_in_output_its_own_call_carried_prompts(setup):
    transcript = rows(listed='{"issue": 12, "edits": []}')
    transcript[3:3] = [tool_use("t2", f"echo {EDIT_ID}"), tool_result("t2", EDIT_ID)]
    setup["write"](transcript)
    assert ta.approves_general(call(setup), [COMMAND]) is False
    assert setup["prompts"] == []


def test_a_merge_tool_is_left_to_the_ai():
    assert ta.held_back("mcp__github__merge_pull_request", ["7"], []) is None


def test_a_named_repo_in_the_conversation_passes(setup):
    command = "gh release delete v1 -R example/widgets --yes"
    setup["reply"] = f'AUTHORIZED: "{ASKED}"'
    assert ta.approves_general(call(setup, command), [command]) is True


def test_needs_exactly_one_refused_segment(setup):
    assert ta.approves_general(call(setup), [COMMAND, "shutdown /s"]) is False


def test_a_file_read_after_another_command_prompts(setup):
    command = f"cp .tmp/other {QUERY} ; {COMMAND}"
    assert ta.approves_general(call(setup, command), [COMMAND]) is False


@pytest.mark.parametrize("tool, tool_input", [
    ("ExitPlanMode", {"plan": "x"}),
    ("mcp__chat__send_message", {"text": "hi"}),
    ("Read", {"file_path": "~/.ssh/id_rsa"}),
])
def test_tools_and_inputs_held_back(setup, tool, tool_input):
    assert ta.approves_general(call(setup, tool=tool, tool_input=tool_input), None) is False
    assert setup["prompts"] == []


def test_an_mcp_call_goes_to_the_ai_with_its_input(setup):
    tool_input = {"issue": 12, "edit": EDIT_ID}
    assert ta.approves_general(call(setup, tool="mcp__tracker__drop_issue_edit", tool_input=tool_input), None) is True
    assert EDIT_ID in setup["prompts"][0]


@pytest.mark.parametrize("text", ["chat.postMessage", "sendMessage", "--send", "refresh_token", "api_key=1",
                                  "X-API-Key: 1", "Authorization: x", "private_key", "--pat"])
def test_held_back_spellings(text):
    assert ta.held_back("Bash", ["x", text], []) is not None


@pytest.mark.parametrize("program", ["git", "/usr/bin/git", "C:/Program Files/Git/cmd/git.exe"])
def test_git_push_is_held_back_by_any_path(program):
    assert ta.held_back("Bash", [program, "push", "origin", "main"], []) == "git push"


@pytest.mark.parametrize("host, named", [
    ("api.example.com", True), ("example.com", True), ("example.net", False), ("com", False),
])
def test_a_url_host_is_named_by_it_or_a_parent_domain(host, named):
    assert ta._general_target_named(host, "domain", "Delete the hook on example.com.") is named


def test_ordinary_words_are_not_held_back():
    assert ta.held_back("Bash", ["gh", "issue", "close", "12", "--comment", "post-merge cleanup"], []) is None


# ------------------------------------------------------------------- hook ---

def test_permission_request_allows_what_the_general_path_approves(monkeypatch, capsys):
    import hook
    monkeypatch.setattr(hook.transcript_approval, "general_wanted", lambda data: True)
    monkeypatch.setattr(hook.transcript_approval, "approves_general", lambda data, refused: True)
    monkeypatch.setattr(hook.prompts, "on_prompt", lambda data: pytest.fail("no investigation for an approved call"))
    hook.on_permission_request({"tool_name": "mcp__tracker__drop_issue_edit", "tool_input": {}})
    out = json.loads(capsys.readouterr().out)
    assert out["hookSpecificOutput"] == {"hookEventName": "PermissionRequest", "decision": {"behavior": "allow"}}


def test_permission_request_otherwise_starts_the_investigation(monkeypatch, capsys):
    import hook
    started = []
    monkeypatch.setattr(hook.transcript_approval, "general_wanted", lambda data: False)
    monkeypatch.setattr(hook.prompts, "on_prompt", started.append)
    hook.on_permission_request({"tool_name": "Bash", "tool_input": {"command": "shutdown /s"}})
    assert started and capsys.readouterr().out == ""


def test_permission_request_passes_the_refused_segments(monkeypatch, trusted_json, tmp_path):
    import hook
    monkeypatch.setenv("SAFE_COMPOUNDS_TRUSTED_JSON", trusted_json)
    monkeypatch.setenv("CLAUDE_CWD", str(tmp_path))
    seen = []
    monkeypatch.setattr(hook.transcript_approval, "general_wanted", lambda data: True)
    monkeypatch.setattr(hook.transcript_approval, "approves_general", lambda data, refused: seen.append(refused))
    monkeypatch.setattr(hook.prompts, "on_prompt", lambda data: None)
    hook.on_permission_request({"tool_name": "Bash", "tool_input": {"command": "git status && shutdown /s"}})
    assert [s.strip() for s in seen[0]] == ["shutdown /s"]
