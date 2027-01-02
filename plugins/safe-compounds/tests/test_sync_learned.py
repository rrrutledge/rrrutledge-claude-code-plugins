"""Unit tests for the rule proposer and the per-program rules (no gh/network)."""
import json
import os
import sys

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
PLUGIN_DIR = os.path.dirname(TESTS_DIR)
sys.path.insert(0, os.path.join(PLUGIN_DIR, "tools"))
sys.path.insert(0, PLUGIN_DIR)

import sync_learned as sl  # noqa: E402
from safe_compounds import commands, journal, prompts, rules, session_mgr  # noqa: E402

TRUST = "TRUSTED_COMMANDS = {\n    'awk',\n    'cat', 'cd',\n    'ls',\n}\n"
CMDS = "NPM_TRUSTED_SUBCOMMANDS = {'audit', 'ci'}\nGH_AI_TRUSTED_PAIRS_BASE = {\n    'label:*',\n}\n"


def files(rules_json="{}", cases="[]"):
    return {sl.TRUST_PATH: TRUST, sl.COMMANDS_PATH: CMDS, sl.RULES_PATH: rules_json, sl.CASES_PATH: cases}


@pytest.fixture
def env(tmp_path, tmp_path_factory, monkeypatch):
    monkeypatch.setenv("SAFE_COMPOUNDS_JOURNAL", str(tmp_path / "journal.jsonl"))
    monkeypatch.setenv("SAFE_COMPOUNDS_LEARNED_JSON", str(tmp_path / "learned.json"))
    monkeypatch.setenv("SAFE_COMPOUNDS_CONFIG_JSON", str(tmp_path / "config.json"))
    monkeypatch.setenv("CLAUDE_CWD", str(tmp_path))
    home = tmp_path_factory.mktemp("home")  # outside the working folder, which may not hold the home folder
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    (home / ".claude").mkdir()
    monkeypatch.setattr(sl, "log_debug", lambda message: None)
    return tmp_path


# ----------------------------------------------------------------- launch ---
@pytest.mark.parametrize("verdicts,no_launch,runs", [
    ([True, False, True], False, 1),
    ([False], False, 0),
    ([None], False, 0),
    ([True], True, 0),
])
def test_a_safe_verdict_starts_one_proposer_run(env, monkeypatch, verdicts, no_launch, runs):
    launcher = session_mgr.load_module("background_process")
    started = []
    monkeypatch.setattr(launcher, "spawn_background", lambda args, cwd=None: started.append(args))
    monkeypatch.setattr(session_mgr, "load_module", lambda name: launcher)
    monkeypatch.setattr(journal, "_recorded_safe", False)
    if not no_launch:
        monkeypatch.delenv("SAFE_COMPOUNDS_NO_LAUNCH")
    for verdict in verdicts:
        journal.record("foo", "foo a", verdict)
    journal.start_proposer()
    assert started == [[sys.executable, os.path.abspath(sl.__file__)]] * runs


@pytest.mark.parametrize("versions,newest", [([], None), (["1.9.0", "1.10.1"], "1.10.1")])
def test_session_mgr_picks_the_highest_installed_version(tmp_path, monkeypatch, versions, newest):
    for version in versions:
        scripts = tmp_path / "session-mgr" / version / "skills" / "resume-sessions" / "scripts"
        scripts.mkdir(parents=True)
        (scripts / "background_process.py").write_text(f"VERSION = '{version}'\n", encoding="utf-8")
    monkeypatch.setattr(session_mgr, "PLUGIN_DIR", str(tmp_path / "safe-compounds" / "2.0.0"))
    (tmp_path / "safe-compounds" / "2.0.0").mkdir(parents=True)
    module = session_mgr.load_module("background_process")
    assert (module and module.VERSION) == newest


# ------------------------------------------------------------------ rules ---
@pytest.mark.parametrize("rule,args,ok", [
    ({"subcommands": ["list", "search"]}, ["search", "vscode"], True),
    ({"subcommands": ["list", "search"]}, ["install", "vscode"], False),
    ({"subcommands": ["list"]}, [], False),
    ({"subcommands": ["list"]}, ["--source", "list", "uninstall", "Foo"], False),
    ({"unless_flags": ["-d"]}, ["-fd", "target"], False),
    ({"unless_flags": ["-d"]}, ["--dry-run", "target"], True),
    ({"paths_inside_repo": True}, ["in.pdf", "-o../../outside.txt"], False),
    ({"paths_inside_repo": True}, ["in.pdf", "-o/etc/target"], False),
    ({"paths_inside_repo": True}, ["in.pdf", "-o.tmp/out.txt"], True),
    ({"paths_inside_repo": True}, ["in.pdf", "-out:C:/Windows/x.dll"], False),
    ({"unless_flags": ["--compress-program"]}, ["--compress-prog=./evil", "big.txt"], False),
    ({"unless_flags": ["--pre"]}, ["--pretty", "foo"], True),
    ({"unless_flags": ["--delete"]}, ["-delete", "x"], False),
    ({"paths_inside_repo": True}, ["-i", "in.mp4", "$HOME/.bashrc"], False),
    ({"paths_inside_repo": True}, ["-i", "in.mp4", "%USERPROFILE%/x"], False),
    ({"unless_flags": ["--pre"]}, ["foo", "src"], True),
    ({"unless_flags": ["--pre"]}, ["--pre", "x", "foo"], False),
    ({"unless_flags": ["--pre"]}, ["--pre=x", "foo"], False),
    ({"unless_flags": ["-o"]}, ["-oout.txt", "in"], False),
    ({"paths_inside_repo": True}, ["-i", "in.mp4", "-b:a", "192k", ".tmp/out.mp3"], True),
    ({"paths_inside_repo": True}, ["-i", "in.mp4", "../out.mp3"], False),
    ({"paths_inside_repo": True}, ["-i", "in.mp4", "rtmp://host/live"], False),
    ({"paths_inside_repo": True}, ["--output=../x"], False),
    ({"paths_inside_repo": True}, ["-co../x", "in"], False),
    ({"paths_inside_repo": True}, ["-co.tmp/x", "in"], True),
    ({"paths_inside_repo": True}, ["-o../x=y", "in"], False),
    ({"paths_inside_repo": True}, ["in", "--", "-/../../x"], False),
    ({"paths_inside_repo": True}, ["-o", "-/../../x", "in"], False),
    ({"paths_inside_repo": True}, ["-", "in", "--", "-x"], True),
    ({"paths_inside_repo": True}, ["-c_o../x", "in"], False),
    ({"paths_inside_repo": True}, ["in", "--", "-o../x"], False),
    ({"paths_inside_repo": True}, ["-#/x", "in"], False),
    ({"paths_inside_repo": True}, ["-./x", "in"], False),
    ({"paths_inside_repo": True}, ["-o$OUT", "in"], False),
    ({"paths_inside_repo": True}, ["-i", "in.mp4", "-filter:v", "scale=1", "-qscale:a", "2", "out.mp4"], True),
    ({"unless_flags": ["--output"]}, ["--o=x", "in"], False),
    ({}, ["x"], False),
    ({"unless_flags": ["-D"], "windows_switches": True}, ["//d", "x"], False),
])
def test_rule_passes(env, rule, args, ok):
    assert rules.passes(rule, args) is ok


def test_rule_allows_reads_the_rules_file(env, monkeypatch):
    monkeypatch.setattr(rules, "_RULES", {"winget": {"subcommands": ["list"]}})
    assert rules.rule_allows("winget.exe", "winget list")
    assert not rules.rule_allows("winget", "winget install x")
    assert not rules.rule_allows("other", "other list")


# ---------------------------------------------------------------- journal ---
def test_judge_command_records_and_never_remembers(env, monkeypatch):
    monkeypatch.setattr(commands.ai, "call_ai", lambda prompt, **_: (True, None))
    assert commands.judge_command("npm", "npm exec cowsay hi")
    entries = sl._read_lines(journal.journal_path())
    assert entries[0]["program"] == "npm" and entries[0]["verdict"] == "SAFE"
    assert not os.path.exists(env / "learned.json")


def test_undecided_verdict_not_recorded(env, monkeypatch):
    monkeypatch.setattr(commands.ai, "call_ai", lambda prompt, **_: (None, None))
    assert not commands.judge_command("foo", "foo bar")
    assert not os.path.exists(journal.journal_path())


def test_claim_and_put_back(env):
    journal.record("foo", "foo a", True)
    entries, claimed = sl.claim_journal()
    assert len(entries) == 1 and not os.path.exists(journal.journal_path())
    journal.record("bar", "bar b", False)
    sl.release_claim(claimed, entries, done=False)
    programs = [e["program"] for e in sl._read_lines(journal.journal_path())]
    assert sorted(programs) == ["bar", "foo"]
    assert not any(os.path.exists(p) for p in claimed)


def test_claim_consumed_when_done(env):
    journal.record("foo", "foo a", True)
    entries, claimed = sl.claim_journal()
    sl.release_claim(claimed, entries, done=True)
    assert not os.path.exists(journal.journal_path())


# -------------------------------------------------------------- old store ---
def test_old_store_drops_parse_artifacts(env):
    store = {"commands": ["pdftotext"], "subcommands": {
        "GH_AI_TRUSTED_PAIRS": ["--repo:*", "-C:*", "run:watch", "codespace:*"],
        "NPM_TRUSTED_SUBCOMMANDS": ["view", ".tmp/x", "C:\\Users\\x"],
        "CURL_AI_TRUSTED_ENDPOINTS": ["https://h/p?#d"]}}
    commands_seen = {e["command"] for e in sl.old_store_entries(store)}
    assert commands_seen == {None, "gh run watch", "gh codespace", "npm view"}
    (env / "learned.json").write_text(json.dumps(store), encoding="utf-8")
    sl.clear_old_store()
    assert json.loads((env / "learned.json").read_text()) == {
        "subcommands": {"CURL_AI_TRUSTED_ENDPOINTS": ["https://h/p?#d"]}}


def test_group_filters(env):
    (env / "config.json").write_text('{"trusted_commands": ["mycli"]}', encoding="utf-8")
    entries = [
        {"program": "winget", "command": "winget list", "verdict": "SAFE"},
        {"program": "winget", "command": "winget install x", "verdict": "DANGEROUS"},
        {"program": "shutdown", "command": "shutdown /s", "verdict": "DANGEROUS"},
        {"program": "mycli", "command": "mycli go", "verdict": "SAFE"},
        {"program": "terraform", "command": "terraform plan", "verdict": "SAFE"},
        {"program": "identify.EXE", "command": "identify a.png", "verdict": "SAFE"},
        {"program": "npm", "command": "npm view x", "verdict": "SAFE"},
    ]
    groups = sl.group_by_program(entries, sl.share_exclusions())
    assert set(groups) == {"winget", "identify", "npm"}
    assert len(groups["winget"]) == 2


def test_coverage():
    f = files('{"rg": {"unless_flags": ["--pre"]}}')
    assert sl.coverage("ls", f) is None
    assert sl.coverage("npm", f)["allowed_subcommands"] == ["audit", "ci"]
    assert sl.coverage("rg", f)["current_rule"] == {"unless_flags": ["--pre"]}
    assert sl.coverage("winget", f) == {"kind": "program", "current_rule": None}


@pytest.mark.parametrize("program,command,needed", [
    ("rg", "rg foo", False), ("rg", "rg --pre x foo", True), ("npm", "npm ci", False), ("npm", "npm view x", True),
    ("gh", "gh label list", False), ("gh", "gh run watch 5", True), ("winget", None, True), ("winget", "winget list", True),
    ("rg", 'rg "--pre" x foo', True), ("rg", "RIPGREP_CONFIG_PATH=x rg foo", True),
])
def test_a_command_main_allows_already_needs_no_rule(program, command, needed):
    groups = {program: [{"command": command, "verdict": "SAFE"}, {"command": f"{program} --bad", "verdict": "DANGEROUS"}]}
    assert (program in sl.find_programs(groups, files('{"rg": {"unless_flags": ["--pre"]}}'))) is needed


# ------------------------------------------------------------- validation ---
PROGRAMS = {"winget": {"kind": "program"}, "npm": {"kind": "subcommand tool"}, "gh": {"kind": "subcommand tool"},
            "pdfinfo": {"kind": "program"}}


def test_validate_rule(env):
    p = sl.validate({"program": "winget", "scope": "rule", "rule": {"subcommands": ["list", "search"]},
                     "reason": "r"}, PROGRAMS)
    assert p["rule"] == {"subcommands": ["list", "search"]}


@pytest.mark.parametrize("raw", [
    {"program": "nope", "scope": "program"},
    {"program": "npm", "scope": "program"},
    {"program": "winget", "scope": "subcommands", "subcommands": ["list"]},
    {"program": "winget", "scope": "rule", "rule": {"run_code": True}},
    {"program": "winget", "scope": "rule", "rule": {"unless_flags": ["; rm"]}},
    {"program": "npm", "scope": "subcommands", "subcommands": ["view x"]},
])
def test_validate_rejects(raw):
    assert sl.validate(raw, PROGRAMS) is None


def test_validate_gh_pairs_match_what_the_hook_consults():
    p = sl.validate({"program": "gh", "scope": "subcommands",
                     "subcommands": ["pr update-branch", "ruleset", "run watch", "pr", "label create", "api"],
                     "reason": "r"}, PROGRAMS)
    assert p["subcommands"] == ["pr:update-branch", "ruleset:*", "run:watch"]


def test_validate_skips_guarded_and_private_subcommands():
    gh = sl.validate({"program": "gh", "scope": "subcommands", "subcommands": ["repo sync", "secret:list", "ruleset"],
                      "reason": "r"}, PROGRAMS)
    assert gh["subcommands"] == ["ruleset:*"]
    npm = sl.validate({"program": "npm", "scope": "subcommands", "subcommands": ["cache", "view", "acme-build"],
                       "reason": "r"}, PROGRAMS, exclude={"acme-build"})
    assert npm["subcommands"] == ["view"]


def test_validate_tolerates_neutral_rule_values():
    p = sl.validate({"program": "winget", "scope": "rule", "reason": "r",
                     "rule": {"subcommands": ["list"], "unless_flags": [], "paths_inside_repo": False}}, PROGRAMS)
    assert p["rule"] == {"subcommands": ["list"]}


def test_private_subcommand_never_reaches_the_ai(env):
    entries = [{"program": "yarn", "command": "yarn build:acme", "verdict": "SAFE"}]
    assert sl.group_by_program(entries, {"build:acme"}) == {}


def test_rule_holds_when_settings_trust_the_name(env, monkeypatch):
    from safe_compounds import approve
    monkeypatch.setattr(rules, "_RULES", {"winget": {"subcommands": ["list"]}})
    monkeypatch.setattr(commands, "is_unknown_command_safe", lambda word, seg: False)
    assert approve.is_segment_trusted("winget list", {"winget"})
    assert not approve.is_segment_trusted("winget install x", {"winget"})


def test_refused_prompt_never_asks_the_judge(env, monkeypatch):
    from safe_compounds import approve
    asked = []
    monkeypatch.setattr(rules, "_RULES", {"arp": {"unless_flags": ["-d"], "windows_switches": True,
                                                  "refused": "prompt"}})
    monkeypatch.setattr(commands, "is_unknown_command_safe", lambda word, seg: asked.append(seg) or True)
    assert not approve.is_segment_trusted("arp //D 192.0.2.1", set())
    assert not asked


def test_a_new_proposal_keeps_the_reviewers_keys():
    current = {"unless_flags": ["-d"], "windows_switches": True, "refused": "prompt"}
    programs = {"arp": {"kind": "program", "current_rule": current}}
    reply = {"program": "arp", "scope": "rule", "reason": "r",
             "rule": {"unless_flags": ["-d", "-s"], "refused": "prompt"}}
    assert sl.validate({**reply, "scope": "program"}, programs) is None
    proposal = sl.validate(reply, programs)
    assert proposal["rule"] == {"unless_flags": ["-d", "-s"], "windows_switches": True, "refused": "prompt"}


def test_rule_skips_a_leading_assignment(env, monkeypatch):
    monkeypatch.setattr(rules, "_RULES", {"rg": {"unless_flags": ["--pre"]}})
    assert rules.rule_allows("rg", "rg foo")
    assert not rules.rule_allows("rg", "RIPGREP_CONFIG_PATH=cfg rg foo")


def test_has_own_checker_any_spelling():
    from safe_compounds.approve import has_own_checker
    assert has_own_checker("GIT.exe") and has_own_checker("Curl") and has_own_checker("cp")
    assert not has_own_checker("winget")


# ------------------------------------------------------------------- reply ---
def test_unparseable_reply_is_a_failed_call(monkeypatch):
    monkeypatch.setattr(sl.ai, "ask", lambda *a, **k: '[{"program": "winget", "scope": "no')
    assert sl.ask_for_proposals(PROGRAMS, set()) is None


def test_two_proposals_for_a_program_become_one(monkeypatch):
    reply = [{"program": "winget", "scope": "program", "reason": "r"},
             {"program": "winget", "scope": "rule", "rule": {"subcommands": ["list"]}, "reason": "r"}]
    monkeypatch.setattr(sl.ai, "ask", lambda *a, **k: json.dumps(reply))
    assert [p["scope"] for p in sl.ask_for_proposals(PROGRAMS, set())] == ["rule"]


# ------------------------------------------------------------ safety check ---
WINGET = {"program": "winget", "scope": "rule", "rule": {"subcommands": ["list"]}, "reason": "r"}
NPM = {"program": "npm", "scope": "subcommands", "subcommands": ["view"], "reason": "r"}
PDFINFO = {"program": "pdfinfo", "scope": "program", "reason": "r"}
NONE = {"program": "rm", "scope": "none", "reason": "deletes"}


def settled(**commands):
    """The programs of a batch, with the commands the tests say must prompt."""
    return {name: {"must_prompt": commands.get(name, [])} for name in ("winget", "npm", "pdfinfo", "rm")}


@pytest.mark.parametrize("proposal,command,dangerous,left_out", [
    (WINGET, "winget list --run x", True, True),
    (WINGET, "winget list", False, False),
    (WINGET, "winget install x", True, False),
    (WINGET, None, True, False),
    (WINGET, "WINGET_X=1 winget list", True, False),
    (PDFINFO, "rm -rf x", True, False),
    (NPM, "npm view x", True, True),
    (NPM, "npm publish", True, False),
    (PDFINFO, "pdfinfo -x", True, True),
])
def test_a_rule_is_left_out_for_an_unsafe_command_it_approves(monkeypatch, proposal, command, dangerous, left_out):
    reply = [{"program": proposal["program"], "command": command, "effect": "runs code", "dangerous": dangerous},
             "junk", {"program": "rm", "dangerous": True}]
    monkeypatch.setattr(sl.ai, "ask", lambda *a, **k: json.dumps(reply))
    kept, notes = sl.drop_unsafe([proposal, NONE], settled())
    assert kept == ([NONE] if left_out else [proposal, NONE])
    assert notes == ([f"- `{proposal['program']}`: the rule would approve `{command}` - runs code"] if left_out else [])


@pytest.mark.parametrize("reply", [[], [{"program": "winget"}], [{"program": "winget", "dangerous": "no"}]])
def test_a_rule_the_check_does_not_rate_is_left_out(monkeypatch, reply):
    monkeypatch.setattr(sl.ai, "ask", lambda *a, **k: json.dumps(reply))
    assert sl.drop_unsafe([WINGET, NONE], settled()) == ([NONE], ["- `winget`: the safety check gave no answer"])


def test_a_second_rating_does_not_clear_a_dangerous_one(monkeypatch):
    reply = [{"program": "winget", "command": "winget list --run x", "effect": "e", "dangerous": True},
             {"program": "winget", "command": "winget list", "effect": "e", "dangerous": False}]
    monkeypatch.setattr(sl.ai, "ask", lambda *a, **k: json.dumps(reply))
    assert sl.drop_unsafe([WINGET], settled())[0] == []


def test_a_rule_that_approves_a_settled_form_is_left_out_alone(monkeypatch):
    reply = [{"program": "npm", "command": "npm view x", "effect": "reads", "dangerous": False}]
    monkeypatch.setattr(sl.ai, "ask", lambda *a, **k: json.dumps(reply))
    programs = settled(winget=["winget install x", "winget list --all"], npm=["npm view x && npm publish"])
    assert sl.drop_unsafe([WINGET, NPM], programs) == (
        [NPM], ["- `winget`: the rule would approve `winget list --all`, which must prompt"])


def test_nothing_to_check_makes_no_call(monkeypatch):
    monkeypatch.setattr(sl.ai, "ask", lambda *a, **k: pytest.fail("no rule to check"))
    assert sl.drop_unsafe([NONE], settled()) == ([NONE], [])


def test_the_ai_sees_the_forms_the_tests_say_must_prompt():
    dropped = [{"id": "a", "tool": "Bash", "command": "arp --new-form", "expect": "PROMPT"},
               {"id": "b", "tool": "Bash", "command": "arp -a", "expect": "ALLOW"}]
    shown = sl.must_prompt("arp", files(cases=json.dumps(dropped)))
    assert "arp -D 192.0.2.1" in shown and "arp --new-form" in shown and "arp -a" not in shown
    assert all(c.startswith("arp ") for c in shown)
    assert sl.must_prompt("nosuchprogram", files()) == []


class Batch:
    """The sessions a run starts, and what it is told is already under way (`held`, `prs`)."""

    def __init__(self):
        self.started, self.held, self.prs, self.fail = [], {}, {}, set()

    def briefs(self):
        out = {}
        for shape, title, brief in self.started:
            with open(brief, encoding="utf-8") as f:
                out[shape] = f.read()
        return out


def git_result(stdout="", code=0):
    return type("R", (), {"returncode": code, "stdout": stdout, "stderr": ""})()


@pytest.fixture
def batch(env, monkeypatch):
    """Judged winget and npm commands, a stubbed repo and session-mgr, and the sessions started."""
    state = Batch()
    journal.record("winget", "winget list --id Private.Tool", True, "only lists")
    journal.record("npm", "npm view x", True)
    monkeypatch.setattr(sl.ai, "enabled", lambda: True)
    monkeypatch.setattr(sl, "can_push", lambda: True)
    monkeypatch.setattr(sl, "ask_for_proposals", lambda programs, exclude: [
        p for p in (WINGET, NPM) if p["program"] in programs])
    monkeypatch.setattr(sl, "drop_unsafe", lambda proposals, programs: (proposals, []))
    monkeypatch.setattr(sl.config, "get_config", lambda: {"auto_explain_repo": str(env / "repo")})
    monkeypatch.setattr(sl.explain, "git", lambda repo, *args, **kw: git_result(
        files()[args[1].split(":", 1)[1]] if args[0] == "show" else ""))
    monkeypatch.setattr(sl.explain, "lesson_prs", lambda repo: state.prs)
    bg = type("B", (), {"work_holders": staticmethod(lambda prefix: state.held)})
    records = session_mgr.load_module("session_records")
    monkeypatch.setattr(sl.explain.session_mgr, "load_module", lambda name: records if name == "session_records" else bg)

    def spawn(repo, shape, title, brief):
        if shape in state.fail:
            return None
        state.started.append((shape, title, brief))
        return "guid"

    monkeypatch.setattr(sl.explain, "spawn", spawn)
    return state


def ledger():
    return prompts.read_lines(prompts.ledger_path())


def test_each_approved_rule_starts_one_session(batch, capsys):
    sl.run()
    assert sorted(shape for shape, _, _ in batch.started) == ["npm view *", "winget *"]
    assert {e["status"] for e in ledger()} == {"launched"}
    assert "session started" in capsys.readouterr().out
    assert not os.path.exists(journal.journal_path())


def test_the_brief_holds_the_rule_and_the_commands_that_led_to_it(batch):
    sl.run()
    brief = batch.briefs()["winget *"]
    assert "carry-out-rule.md" in brief and "Russell has not seen it" in brief
    assert "winget list --id Private.Tool" in brief and "only lists" in brief
    assert '{"winget": {"subcommands": ["list"]}}' in brief
    [branch] = [e["branch"] for e in ledger() if e["shape"] == "winget *"]
    assert branch.startswith("safe-compounds-lesson/") and branch in brief


@pytest.mark.parametrize("settle", [
    lambda batch: batch.held.update({"safe-compounds:winget *": ("guid", "live")}),
    lambda batch: batch.prs.update({sl.explain.branch_id("winget *"): "OPEN"}),
    lambda batch: batch.prs.update({sl.explain.branch_id("winget *"): "CLOSED"}),
    lambda batch: sl.explain.append(prompts.ledger_path(), {"shape": "winget *", "status": "stays-prompt"}),
])
def test_a_rule_under_way_or_turned_down_starts_no_session(batch, settle):
    settle(batch)
    sl.run()
    assert [shape for shape, _, _ in batch.started] == ["npm view *"]
    assert not os.path.exists(journal.journal_path())


def test_a_dropped_subcommand_leaves_the_tool_open_to_others(batch, monkeypatch):
    journal.record("npm", "npm ping", True)
    monkeypatch.setattr(sl, "ask_for_proposals", lambda programs, exclude: [{**NPM, "subcommands": ["ping", "view"]}])
    batch.prs[sl.explain.branch_id("npm view *")] = "CLOSED"
    asked = []
    monkeypatch.setattr(sl, "drop_unsafe", lambda proposals, programs: asked.extend(programs["npm"]["observed"])
                        or (proposals, []))
    sl.run()
    assert [o["command"] for o in asked] == ["npm ping"]  # the dropped one never reaches the AI
    assert [shape for shape, _, _ in batch.started] == ["npm ping *"]
    brief = batch.briefs()["npm ping *"]
    assert "npm ping" in brief and "npm view x" not in brief


@pytest.mark.parametrize("program,command,name", [
    ("rg", "rg foo", "rg"),
    ("npm", "npm view x", "npm view"),
    ("npm", "npm --silent view x", "npm view"),
    ("npm", "npm --prefix dir ls", "npm ls"),
    ("npm", "CI=1 npm view x", "npm view"),
    ("gh", "gh -R o/r repo sync", "gh repo sync"),
    ("gh", "gh repo sync a/b", "gh repo sync"),  # a group judged by action
    ("gh", "gh ruleset list", "gh ruleset"),
    ("npm", None, "npm"),
])
def test_a_command_names_the_rule_that_would_cover_it(program, command, name):
    assert sl.rule_name(program, command) == name


def test_a_merged_rule_leaves_its_program_open_to_another(batch):
    batch.prs[sl.explain.branch_id("winget *")] = "MERGED"
    sl.run()
    assert len(batch.started) == 2


def test_the_newest_lesson_pr_of_a_shape_gives_its_state(monkeypatch):
    head = sl.explain.LESSON_PREFIX + "abc-"
    listed = [{"headRefName": head + "2", "state": "OPEN", "createdAt": "2027-01-02"},
              {"headRefName": head + "1", "state": "CLOSED", "createdAt": "2027-01-01"},
              {"headRefName": "other/abc-3", "state": "OPEN", "createdAt": "2027-01-03"}]
    monkeypatch.setattr(sl.explain.subprocess, "run", lambda *a, **k: git_result(json.dumps(listed)))
    assert sl.explain.lesson_prs("repo") == {"abc": "OPEN"}
    monkeypatch.setattr(sl.explain.subprocess, "run", lambda *a, **k: git_result(code=1))
    assert sl.explain.lesson_prs("repo") is None


def test_a_failed_launch_puts_the_batch_back(batch, capsys):
    batch.fail.add("winget *")
    sl.run()
    assert [shape for shape, _, _ in batch.started] == ["npm view *"]
    assert os.path.exists(journal.journal_path())
    assert "did not start" in capsys.readouterr().out


def test_a_rule_main_already_holds_starts_no_session(batch, monkeypatch):
    same = {"program": "rg", "scope": "rule", "rule": {"unless_flags": ["--pre"]}, "reason": "r"}
    journal.record("rg", "rg --pre x foo", True)
    monkeypatch.setattr(sl.explain, "git", lambda repo, *args, **kw: git_result(
        files('{"rg": {"unless_flags": ["--pre"]}}')[args[1].split(":", 1)[1]] if args[0] == "show" else ""))
    monkeypatch.setattr(sl, "ask_for_proposals", lambda programs, exclude: [same])
    sl.run()
    assert not batch.started


@pytest.mark.parametrize("failing", ["fetch", "prs"])
def test_an_unreadable_repo_puts_the_batch_back(batch, monkeypatch, failing):
    if failing == "fetch":
        monkeypatch.setattr(sl.explain, "git", lambda repo, *args, **kw: git_result(code=1))
    else:
        monkeypatch.setattr(sl.explain, "lesson_prs", lambda repo: None)
    sl.run()
    assert not batch.started and os.path.exists(journal.journal_path())


def test_with_no_checkout_the_batch_is_dropped_before_any_ai_call(batch, monkeypatch, capsys):
    monkeypatch.setattr(sl.config, "get_config", lambda: {})
    monkeypatch.setattr(sl, "ask_for_proposals", lambda *a: pytest.fail("no AI call without a checkout"))
    sl.run()
    assert not os.path.exists(journal.journal_path())
    assert "auto_explain_repo" in capsys.readouterr().out


def test_a_dangerous_relative_path_is_seen_from_the_home_folder(batch, monkeypatch):
    monkeypatch.setenv("CLAUDE_CWD", os.path.expanduser("~"))
    seen = []
    monkeypatch.setattr(sl, "drop_unsafe", lambda proposals, programs: seen.append(
        [sl._approves({"scope": "rule", "rule": {"paths_inside_repo": True}}, c) for c in ("foo evil.cfg", "foo ../evil.cfg")])
        or (proposals, []))
    sl.run()
    assert seen == [[True, False]]
    assert os.environ["CLAUDE_CWD"] == os.path.expanduser("~")  # a session it starts inherits its own value


def test_a_batch_of_unsafe_rules_starts_nothing(batch, monkeypatch, capsys):
    monkeypatch.setattr(sl, "drop_unsafe", lambda proposals, programs: ([], ["- `winget`: unsafe"]))
    sl.run()
    assert not batch.started and "- `winget`: unsafe" in capsys.readouterr().out


@pytest.mark.parametrize("name,value", [
    ("ask_for_proposals", lambda programs, exclude: None),
    ("drop_unsafe", lambda proposals, programs: None),
])
def test_a_failed_ai_call_puts_the_batch_back(batch, monkeypatch, name, value):
    monkeypatch.setattr(sl, name, value)
    sl.run()
    assert not batch.started and os.path.exists(journal.journal_path())


def test_run_without_entries_touches_nothing(env, monkeypatch):
    monkeypatch.setattr(sl, "can_push", lambda: pytest.fail("nothing to propose"))
    sl.run()


def test_run_puts_batch_back_when_ai_unavailable(env, monkeypatch, capsys):
    journal.record("winget", "winget list", True)
    monkeypatch.setattr(sl.config, "get_config", lambda: {"auto_explain_repo": str(env)})
    monkeypatch.setattr(sl.ai, "enabled", lambda: False)
    sl.run()
    assert [e["program"] for e in sl._read_lines(journal.journal_path())] == ["winget"]
    assert "No AI credentials" in capsys.readouterr().out


def test_run_drops_batch_without_push_access(env, monkeypatch, capsys):
    journal.record("winget", "winget list", True)
    monkeypatch.setattr(sl.config, "get_config", lambda: {"auto_explain_repo": str(env)})
    monkeypatch.setattr(sl.ai, "enabled", lambda: True)
    monkeypatch.setattr(sl, "can_push", lambda: False)
    monkeypatch.setattr(sl, "ask_for_proposals", lambda *a: pytest.fail("no AI call without push access"))
    sl.run()
    assert not os.path.exists(journal.journal_path())
    assert "can't push" in capsys.readouterr().out


def test_a_second_run_leaves_the_journal_to_the_first(batch):
    sl.claim_journal()
    journal.record("winget", "winget list", True)
    sl.run()
    assert not batch.started and os.path.exists(journal.journal_path())


def test_fresh_claim_is_not_taken_as_stale(env):
    journal.record("foo", "foo a", True)
    old = os.path.getmtime(journal.journal_path()) - 2 * sl.STALE_CLAIM_SECONDS
    os.utime(journal.journal_path(), (old, old))
    _, first = sl.claim_journal()
    entries, second = sl.claim_journal()
    assert first and not second and not entries


@pytest.mark.parametrize("proposed", [
    {"paths_inside_repo": True},
    {"unless_flags": ["-/", "-fpre"]},
    {"unless_flags": ["-report"]},
])
def test_a_proposal_keeps_every_refused_flag(proposed):
    current = rules.load_rules()["ffmpeg"]
    programs = {"ffmpeg": {"kind": "program", "current_rule": current}}
    raw = {"program": "ffmpeg", "scope": "rule", "rule": proposed, "reason": "x", "allow": [], "prompt": []}
    rule = sl.validate(raw, programs)["rule"]
    assert rule == {**current, "unless_flags": sorted({*current["unless_flags"], *proposed.get("unless_flags", [])})}


def test_a_proposal_never_trusts_a_program_with_refused_flags():
    programs = {"rg": {"kind": "program", "current_rule": rules.load_rules()["rg"]}}
    raw = {"program": "rg", "scope": "program", "reason": "x", "allow": ["rg foo"], "prompt": []}
    assert sl.validate(raw, programs) is None


def test_a_proposal_keeps_the_keys_it_cannot_set():
    current = rules.load_rules()["gcc"]
    raw = {"program": "gcc", "scope": "rule", "rule": {"paths_inside_repo": True}, "reason": "x", "allow": [], "prompt": []}
    assert sl.validate(raw, {"gcc": {"kind": "program", "current_rule": current}})["rule"] == current
