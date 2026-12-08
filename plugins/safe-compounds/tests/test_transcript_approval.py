"""transcript_approval.py: message selection, the script checks, and the approve
path with the AI stubbed. The hook-level fail-closed cases (AI off) are corpus
cases in corpus_def.py."""
import json
import os

import pytest

from safe_compounds import commands, transcript_approval as ta

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
TRANSCRIPT = os.path.join(FIX, "transcript_session.jsonl")
COMMAND = "glab mr note draft publish 42 -R example/widgets"


@pytest.fixture
def ai_on(monkeypatch, tmp_path):
    """AI reported available, the approvals file in a temp folder, and the
    reply the stubbed ai.ask returns set through `replies`."""
    monkeypatch.setenv("SAFE_COMPOUNDS_TRANSCRIPT_APPROVALS", str(tmp_path / "approvals.jsonl"))
    monkeypatch.setattr(ta.ai, "enabled", lambda: True)
    replies = {"text": 'AUTHORIZED: "Yeah, looks good, do it."', "prompts": []}

    def ask(prompt, **kwargs):
        replies["prompts"].append((prompt, kwargs))
        return replies["text"]
    monkeypatch.setattr(ta.ai, "ask", ask)
    return replies


def data(command=COMMAND, transcript=TRANSCRIPT, session="s1"):
    return {"tool_name": "Bash", "tool_input": {"command": command}, "transcript_path": transcript,
            "session_id": session, "cwd": FIX}


def write_transcript(tmp_path, rows):
    path = tmp_path / "t.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return str(path)


def human(uuid, text, **extra):
    return {"type": "user", "uuid": uuid, "origin": {"kind": "human"}, "promptSource": "queued",
            "message": {"role": "user", "content": text}, **extra}


def claude(text, stop="end_turn"):
    return {"type": "assistant", "message": {"role": "assistant", "stop_reason": stop,
                                             "content": [{"type": "text", "text": text}]}}


# ------------------------------------------------------- message selection ---

def test_current_turn_holds_only_russells_messages():
    current, lead_up = ta.read_conversation(TRANSCRIPT)
    assert [m["uuid"] for m in current] == ["u-now", "u-also"]
    assert current[0]["text"] == "Yeah, looks good, do it."   # pasted content stripped
    texts = " ".join(text for _, text in lead_up)
    assert "MR 99" not in texts and "Base directory" not in texts   # peer and meta left out
    assert [speaker for speaker, _ in lead_up] == ["Claude", "Russell", "Claude"]


def test_background_launch_message_is_left_out():
    current, lead_up = ta.read_conversation(TRANSCRIPT)
    assert not any("Resume from the handoff" in text for _, text in lead_up)
    assert all(m["uuid"] != "u-launch" for m in current)


def test_interactive_first_message_counts(tmp_path):
    path = write_transcript(tmp_path, [human("u1", "publish MR 42")])
    current, _ = ta.read_conversation(path)
    assert [m["uuid"] for m in current] == ["u1"]


def test_background_first_message_alone_authorizes_nothing(tmp_path):
    path = write_transcript(tmp_path, [dict(human("u1", "publish MR 42"), sessionKind="bg")])
    assert ta.read_conversation(path)[0] == []


def test_lead_up_keeps_three_exchanges(tmp_path):
    rows = []
    for n in range(5):
        rows += [human(f"u{n}", f"message {n}"), claude(f"reply {n}")]
    rows.append(human("now", "do it"))
    _, lead_up = ta.read_conversation(write_transcript(tmp_path, rows))
    assert lead_up[0] == ("Russell", "message 2") and len(lead_up) == 6


@pytest.mark.parametrize("ending", [
    claude("partial", stop="max_tokens"),
    {"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": "[Request interrupted by user]"}]}},
])
def test_an_interrupted_turn_ends(tmp_path, ending):
    rows = [human("u1", "publish the notes on 42"), claude("on it", stop="tool_use"), ending,
            human("u2", "actually let me read them first")]
    current, _ = ta.read_conversation(write_transcript(tmp_path, rows))
    assert [m["uuid"] for m in current] == ["u2"]


def test_unreadable_transcript_is_none(tmp_path):
    assert ta.read_conversation(str(tmp_path / "missing.jsonl")) is None


# ------------------------------------------------------- the script checks ---

@pytest.mark.parametrize("segment, shape", [
    ("glab mr note draft publish 42", "glab mr note draft publish"),
    ("glab mr note draft publish", "glab mr note draft publish"),
    ("glab mr approve 42 -R example/widgets 2>&1", "glab mr approve"),
    ("gh pr comment 12 --body 'Thanks'", "gh pr comment"),
    ("gh pr review 12 --approve", "gh pr review"),
    ("gh issue comment 3 -b done", "gh issue comment"),
    ("gh -R example/widgets pr comment 12 --body x", "gh pr comment"),
])
def test_eligible_shapes(segment, shape):
    assert ta._parse_bash(segment)[0] == shape


@pytest.mark.parametrize("segment", [
    "gh pr comment 12 --delete-last",          # an option outside the entry's list
    "gh pr comment 12 13 --body x",            # a second target
    "gh issue comment --body x",               # no issue named, and no resolver
    "gh pr comment $N --body x",               # a word bash fills in
    "gh pr comment {12,13} --body x",          # a brace bash expands
    "gh pr comment 12 --body done?",           # a glob bash expands
    "timeout 30 gh pr comment 12 --body x",    # a wrapper
    "gh --hostname h pr comment 12",           # a flag before the group gh's entry doesn't list
    "gh pr merge 12",
    "glab mr note draft delete 42",
])
def test_ineligible_shapes(segment):
    assert ta._parse_bash(segment) is None


@pytest.mark.parametrize("value, kind, text, named", [
    ("42", "positional", "publish MR !42 now", True),
    ("42", "positional", "MR 1423", False),
    ("example/widgets", "repo", "in widgets", True),
    ("example/widgets", "repo", "in widgetsmith", False),
])
def test_target_named(value, kind, text, named):
    assert ta.target_named(value, kind, text) is named


def test_quote_must_come_from_a_current_message():
    current = [{"uuid": "u1", "text": "Yeah,  looks good,\ndo it."}, {"uuid": "u2", "text": "Yes."},
               {"uuid": "u3", "text": "Check the token"}]
    assert ta.quote_source('"yeah, looks good, do it."', current)["uuid"] == "u1"
    assert ta.quote_source("Yes", current)["uuid"] == "u2"
    assert ta.quote_source("publish them", current) is None
    assert ta.quote_source("ok", current) is None          # inside a word
    assert ta.quote_source("good", current) is None        # one word of a longer message
    assert ta.quote_source("", current) is None


@pytest.mark.parametrize("reply, parsed", [
    ('AUTHORIZED: "do it"', ("AUTHORIZED", '"do it"')),
    ("**AUTHORIZED:** do it", ("AUTHORIZED", "do it")),
    ("NOT: names another MR", ("NOT", "names another MR")),
    ("AUTHORIZED: do it\nNOT: actually no", (None, None)),
    ("Sure, go ahead", (None, None)),
    (None, (None, None)),
])
def test_parse_reply(reply, parsed):
    assert ta.parse_reply(reply) == parsed


def test_judge_skips_an_eligible_shape(monkeypatch):
    monkeypatch.setattr(commands.ai, "call_ai", lambda *a, **k: pytest.fail("the judge was asked"))
    assert commands.judge_command("glab", "glab mr approve 42") is False


# -------------------------------------------------------- the approve path ---

def test_approves_what_russell_asked_for(ai_on):
    assert ta.approves(data(), [COMMAND]) is True
    prompt, kwargs = ai_on["prompts"][0]
    assert kwargs["model"] == ta.MODEL and kwargs["timeout"] == ta.TIMEOUT
    assert "Yeah, looks good, do it." in prompt and "MR 99" not in prompt
    record = json.loads(open(os.environ["SAFE_COMPOUNDS_TRANSCRIPT_APPROVALS"]).read())
    assert record["message_uuid"] == "u-now" and record["verdict"] == "transcript-authorized"


def test_approval_is_used_once(ai_on):
    assert ta.approves(data(), [COMMAND]) is True
    assert ta.approves(data(), [COMMAND]) is False
    reworded = "glab mr note draft publish 42"
    assert ta.approves(data(reworded), [reworded]) is False     # same shape and target, same turn
    assert ta.approves(data(session="s2"), [COMMAND]) is True


def test_body_file_from_tmp_goes_to_the_ai(ai_on, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CLAUDE_CWD", str(tmp_path))
    (tmp_path / ".tmp").mkdir()
    (tmp_path / ".tmp" / "body.md").write_text("Shipped in the next release.", encoding="utf-8")
    command = "glab mr note draft publish 42 -R example/widgets"
    monkeypatch.setitem(ta.load_entries(), "glab mr note draft publish",
                        dict(ta.load_entries()["glab mr note draft publish"],
                             options={"-R": "value", "-F": "value"}, body_file_options=["-F"]))
    with_file = command + " -F .tmp/body.md"
    assert ta.approves(data(with_file), [with_file]) is True
    assert "Shipped in the next release." in ai_on["prompts"][0][0]


@pytest.mark.parametrize("body", ["-F notes.md", "-F -", "-F ~/.ssh/id_rsa"])
def test_body_file_outside_tmp_prompts(ai_on, monkeypatch, body):
    command = f"gh pr comment 42 -R example/widgets {body}"
    assert ta.approves(data(command), [command]) is False
    assert ai_on["prompts"] == []


def test_resolver_needs_the_command_alone(ai_on, monkeypatch):
    monkeypatch.setitem(ta.RESOLVERS, "current_change", lambda entry, parsed, cwd: "42")
    command = "cd ../other && glab mr note draft publish"
    assert ta.approves(data(command), ["glab mr note draft publish"]) is False


def test_bare_number_needs_the_command_alone(ai_on):
    assert ta.approves(data("cd ../other && glab mr note draft publish 42"),
                       ["glab mr note draft publish 42"]) is False
    assert ta.approves(data("cd ../other && " + COMMAND), [COMMAND]) is True   # -R names the repo
    bare = "glab mr note draft publish 42"
    assert ta.approves(data(bare, session="s2"), [bare]) is True
    assert f'"cwd": {json.dumps(FIX)}' in ai_on["prompts"][-1][0]


def test_long_body_file_prompts(ai_on, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CLAUDE_CWD", str(tmp_path))
    (tmp_path / ".tmp").mkdir()
    (tmp_path / ".tmp" / "body.md").write_text("x" * (ta._MESSAGE_CHARS + 1), encoding="utf-8")
    command = "gh pr comment 42 -R example/widgets -F .tmp/body.md"
    assert ta.approves(data(command), [command]) is False
    assert ai_on["prompts"] == []


def test_a_torn_line_is_skipped(tmp_path):
    path = write_transcript(tmp_path, [human("u1", "publish MR 42")])
    with open(path, "a", encoding="utf-8") as f:
        f.write('{"type": "assist')
    assert [m["uuid"] for m in ta.read_conversation(path)[0]] == ["u1"]


def test_ai_saying_not_prompts(ai_on):
    ai_on["text"] = "NOT: deferred"
    assert ta.approves(data(), [COMMAND]) is False


def test_quote_only_in_claudes_text_prompts(ai_on):
    ai_on["text"] = "AUTHORIZED: Should I publish them"
    assert ta.approves(data(), [COMMAND]) is False


def test_target_missing_from_conversation_prompts_without_ai(ai_on):
    command = "glab mr note draft publish 77 -R example/widgets"
    assert ta.approves(data(command), [command]) is False
    assert ai_on["prompts"] == []


def test_strict_tier_needs_the_target_in_russells_words(ai_on, monkeypatch):
    entries = {k: dict(v) for k, v in ta.load_entries().items()}
    entries["glab mr note draft publish"]["tier"] = "strict"
    monkeypatch.setattr(ta, "_entries", entries)
    assert ta.approves(data(), [COMMAND]) is False
    assert ai_on["prompts"] == []


def test_resolver_supplies_the_target(ai_on, monkeypatch):
    monkeypatch.setitem(ta.RESOLVERS, "current_change", lambda entry, parsed, cwd: "42")
    command = "glab mr note draft publish"
    assert ta.approves(data(command), [command]) is True
    assert '"acts_on": "42"' in ai_on["prompts"][0][0]


def test_resolver_failure_prompts(ai_on, monkeypatch):
    monkeypatch.setitem(ta.RESOLVERS, "current_change", lambda entry, parsed, cwd: None)
    command = "glab mr note draft publish"
    assert ta.approves(data(command), [command]) is False


@pytest.mark.parametrize("refused", [None, [], [COMMAND, "shutdown /s"]])
def test_needs_exactly_one_refused_segment(ai_on, refused):
    assert ta.approves(data(), refused) is False


def test_no_transcript_prompts(ai_on):
    assert ta.approves(data(transcript=None), [COMMAND]) is False


def test_ai_off_prompts(ai_on, monkeypatch):
    monkeypatch.setattr(ta.ai, "enabled", lambda: False)
    assert ta.approves(data(), [COMMAND]) is False


@pytest.mark.parametrize("command, refused", [
    ("glab mr note draft publish 42 && git status", ["glab mr note draft publish 42"]),
    ("glab mr note draft publish 42 && shutdown /s", ["glab mr note draft publish 42", "shutdown /s"]),
    ("shutdown /s && glab mr note draft publish 42", None),
])
def test_hook_collects_refused_segments(command, refused, monkeypatch, trusted_json, tmp_path):
    import hook
    from safe_compounds.shell import split_segments
    from safe_compounds.trust import get_trusted
    monkeypatch.setenv("SAFE_COMPOUNDS_TRUSTED_JSON", trusted_json)
    monkeypatch.setenv("CLAUDE_CWD", str(tmp_path))
    segments = [s.strip() for s in split_segments(command) if s.strip()]
    trusted = get_trusted()
    untrusted = next(s for s in segments if not hook.is_segment_trusted(s, trusted))
    found = hook.refused_segments(segments, untrusted, trusted)
    assert (found and [s.strip() for s in found]) == refused


def test_eval_cases_run_the_shipped_check(ai_on):
    """Each shipped eval case is an eligible call that judge_eval reads."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("judge_eval", os.path.join(FIX, "..", "..", "tools", "judge_eval.py"))
    judge_eval = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(judge_eval)
    for case in judge_eval.load([os.path.join(FIX, "transcript_cases.jsonl")]):
        assert ta._parse_bash(case["command"]), case["id"]
        assert judge_eval.transcript_judge(case)["verdict"] in ("AUTHORIZED", "NOT")


def test_mcp_entry(ai_on, monkeypatch):
    monkeypatch.setattr(ta, "_entries", {"widget publish": {
        "tool": "mcp__widgets__publish_note", "target_fields": ["mr"], "tier": "standard"}})
    call = {"tool_name": "mcp__widgets__publish_note", "tool_input": {"mr": 42},
            "transcript_path": TRANSCRIPT, "session_id": "s1"}
    assert ta.approves(call) is True
    call["tool_input"] = {"mr": 77}
    assert ta.approves(call) is False
