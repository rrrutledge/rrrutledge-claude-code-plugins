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
from safe_compounds import commands, journal, rules, session_mgr, unknown_flags  # noqa: E402

TRUST = "TRUSTED_COMMANDS = {\n    'awk',\n    'cat', 'cd',\n    'ls',\n}\n"
CMDS = "NPM_TRUSTED_SUBCOMMANDS = {'audit', 'ci'}\nGH_AI_TRUSTED_PAIRS_BASE = {\n    'label:*',\n}\n"
FLAGS = "NOT_CHECKED = {\n    'awk',\n    'xxd',\n}\n"


def files(rules_json="{}", cases="[]"):
    return {sl.TRUST_PATH: TRUST, sl.COMMANDS_PATH: CMDS, sl.RULES_PATH: rules_json, sl.FLAGS_PATH: FLAGS,
            sl.CASES_PATH: cases}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("SAFE_COMPOUNDS_JOURNAL", str(tmp_path / "journal.jsonl"))
    monkeypatch.setenv("SAFE_COMPOUNDS_LEARNED_JSON", str(tmp_path / "learned.json"))
    monkeypatch.setenv("SAFE_COMPOUNDS_CONFIG_JSON", str(tmp_path / "config.json"))
    monkeypatch.setenv("CLAUDE_CWD", str(tmp_path))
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


# ----------------------------------------------------------------- branch ---
class FakeRepo:
    """The git refs and PRs `prepare_branch` reads and writes through `gh api`."""

    def __init__(self, branch_sha=None, prs=(), merge_error=None):
        self.refs = {"main": "main-sha"}
        if branch_sha:
            self.refs[sl.BRANCH] = branch_sha
        self.prs, self.merge_error = list(prs), merge_error

    def gh_api(self, *args, payload=None):
        path, method = args[-1], args[1] if args[0] == "-X" else "GET"
        if "/pulls?" in path:
            return self.prs
        if path.endswith("/merges"):
            if self.merge_error:
                raise RuntimeError(self.merge_error)
            self.refs[payload["base"]] = "merged-sha"
            return {}
        if method == "POST":
            name = payload["ref"].removeprefix("refs/heads/")
            if name in self.refs:
                raise RuntimeError("gh: Reference already exists (HTTP 422)")
            self.refs[name] = payload["sha"]
            return {}
        name = path.split("heads/", 1)[1]
        if name not in self.refs:
            raise RuntimeError("gh: Not Found (HTTP 404)")
        if method == "DELETE":
            del self.refs[name]
            return {}
        return {"object": {"sha": self.refs[name]}}


CONFLICT = "gh: Merge conflict (HTTP 409)"
OLD = "931f6381a12fa05f53275017e3a26101c89d79a0"
ASIDE = f"{sl.BRANCH}-conflicted-931f6381a12f"


@pytest.mark.parametrize("already_aside", [False, True])
def test_conflicted_branch_without_a_pr_is_set_aside_and_restarted(env, monkeypatch, already_aside):
    repo = FakeRepo(OLD, merge_error=CONFLICT)
    if already_aside:
        repo.refs[ASIDE] = OLD
    monkeypatch.setattr(sl, "gh_api", repo.gh_api)
    assert sl.prepare_branch() == ("main-sha", ASIDE)
    assert repo.refs == {"main": "main-sha", sl.BRANCH: "main-sha", ASIDE: OLD}


def test_branch_that_moves_while_set_aside_is_left_alone(env, monkeypatch):
    repo = FakeRepo(OLD, merge_error=CONFLICT)

    def gh_api(*args, payload=None):
        out = repo.gh_api(*args, payload=payload)
        if payload and payload.get("ref") == f"refs/heads/{ASIDE}":
            repo.refs[sl.BRANCH] = "other-machine-sha"
        return out

    monkeypatch.setattr(sl, "gh_api", gh_api)
    with pytest.raises(RuntimeError, match="moved"):
        sl.prepare_branch()
    assert repo.refs[sl.BRANCH] == "other-machine-sha"


def test_finished_branch_that_moved_is_not_deleted(env, monkeypatch):
    repo = FakeRepo(OLD, [{"state": "closed", "number": 7, "head": {"sha": OLD}}])

    def gh_api(*args, payload=None):
        out = repo.gh_api(*args, payload=payload)
        if "/pulls?" in args[-1]:
            repo.refs[sl.BRANCH] = "other-run-sha"
        return out

    monkeypatch.setattr(sl, "gh_api", gh_api)
    with pytest.raises(RuntimeError, match="moved"):
        sl.prepare_branch()
    assert repo.refs[sl.BRANCH] == "other-run-sha"


@pytest.mark.parametrize("prs,merge_error,tip", [
    ([{"state": "open", "number": 7, "head": {"sha": OLD}}], CONFLICT, OLD),
    ([], "gh: Server Error (HTTP 500)", OLD),
    ([], None, "merged-sha"),
])
def test_branch_is_reused(env, monkeypatch, prs, merge_error, tip):
    repo = FakeRepo(OLD, prs, merge_error)
    monkeypatch.setattr(sl, "gh_api", repo.gh_api)
    assert sl.prepare_branch() == (tip, None)
    assert set(repo.refs) == {"main", sl.BRANCH}


@pytest.mark.parametrize("branch_sha,prs", [
    (None, []),
    (OLD, [{"state": "closed", "number": 7, "head": {"sha": OLD}}]),
])
def test_branch_starts_from_main(env, monkeypatch, branch_sha, prs):
    repo = FakeRepo(branch_sha, prs)
    monkeypatch.setattr(sl, "gh_api", repo.gh_api)
    assert sl.prepare_branch() == ("main-sha", None)
    assert repo.refs == {"main": "main-sha", sl.BRANCH: "main-sha"}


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


# ------------------------------------------------------------- validation ---
PROGRAMS = {"winget": {"kind": "program"}, "npm": {"kind": "subcommand tool"}, "gh": {"kind": "subcommand tool"},
            "pdfinfo": {"kind": "program"}}


def test_validate_rule_filters_examples(env):
    p = sl.validate({"program": "winget", "scope": "rule", "rule": {"subcommands": ["list", "search"]},
                     "reason": "r", "allow": ["winget list", "winget install x", "winget search C:/Users/a"],
                     "prompt": ["winget install x", "winget list"]}, PROGRAMS)
    assert p["rule"] == {"subcommands": ["list", "search"]}
    assert p["allow"] == ["winget list"]
    assert p["prompt"] == ["winget install x"]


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
                     "reason": "r", "allow": ["gh pr update-branch", "gh ruleset list", "gh pr merge 1"],
                     "prompt": ["gh pr merge 1"]}, PROGRAMS)
    assert p["subcommands"] == ["pr:update-branch", "ruleset:*", "run:watch"]
    assert p["allow"] == ["gh pr update-branch", "gh ruleset list"]
    assert p["prompt"] == []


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


def test_reason_with_a_path_is_withheld():
    p = sl.validate({"program": "winget", "scope": "needs_checker", "reason": "safe for C:/Users/x/cfg"}, PROGRAMS)
    assert "withheld" in p["reason"]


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
    reply = {"program": "arp", "scope": "rule", "reason": "r", "allow": ["arp //d 192.0.2.1", "arp -a"],
             "rule": {"unless_flags": ["-d", "-s"], "refused": "prompt"}}
    assert sl.validate({**reply, "scope": "program"}, programs) is None
    proposal = sl.validate(reply, programs)
    assert proposal["rule"] == {"unless_flags": ["-d", "-s"], "windows_switches": True, "refused": "prompt"}
    assert proposal["allow"] == ["arp -a"]


def test_rule_skips_a_leading_assignment(env, monkeypatch):
    monkeypatch.setattr(rules, "_RULES", {"rg": {"unless_flags": ["--pre"]}})
    assert rules.rule_allows("rg", "rg foo")
    assert not rules.rule_allows("rg", "RIPGREP_CONFIG_PATH=cfg rg foo")


def test_has_own_checker_any_spelling():
    from safe_compounds.approve import has_own_checker
    assert has_own_checker("GIT.exe") and has_own_checker("Curl") and has_own_checker("cp")
    assert not has_own_checker("winget")


def test_examples_scrubbed():
    assert sl._clean_examples("rg", ["rg foo | sh", "rg foo", "grep foo", "rg a@b.c", "rg foo ~/x"]) == ["rg foo"]


# ---------------------------------------------------------------- writing ---
def test_insert_name_letter_line():
    text, added = sl.insert_name(TRUST, "TRUSTED_COMMANDS", "comm")
    assert added and "    'cat', 'cd', 'comm',\n" in text


def test_insert_name_new_letter_line():
    text, _ = sl.insert_name(TRUST, "TRUSTED_COMMANDS", "jq")
    ns = {}
    exec(text, ns)
    assert "jq" in ns["TRUSTED_COMMANDS"]
    assert text.index("'jq'") < text.index("'ls'")


def test_insert_name_adds_missing_comma_and_keeps_comments():
    text = "S = {\n    'cat',  # reads\n    'yes'\n}\n"
    out, _ = sl.insert_name(text, "S", "zstd")
    ns = {}
    exec(out, ns)
    assert ns["S"] == {"cat", "yes", "zstd"}
    out, _ = sl.insert_name(text, "S", "cut")
    exec(out, ns)
    assert ns["S"] == {"cat", "yes", "cut"} and "# reads" in out


def test_unparseable_reply_is_a_failed_call(monkeypatch):
    monkeypatch.setattr(sl.ai, "ask", lambda *a, **k: '[{"program": "winget", "scope": "no')
    assert sl.ask_for_proposals(PROGRAMS, set()) is None


def test_insert_name_one_line_set_and_idempotent():
    text, added = sl.insert_name(CMDS, "NPM_TRUSTED_SUBCOMMANDS", "view")
    assert added and "{'audit', 'ci', 'view'}" in text
    assert sl.insert_name(text, "NPM_TRUSTED_SUBCOMMANDS", "view") == (text, False)


def test_apply_proposals_writes_each_scope():
    proposals = [
        {"program": "pdfinfo", "scope": "program", "reason": "reads", "allow": ["pdfinfo in.pdf"], "prompt": []},
        {"program": "winget", "scope": "rule", "rule": {"subcommands": ["list"]}, "reason": "r",
         "allow": ["winget list"], "prompt": ["winget install x"]},
        {"program": "gh", "scope": "subcommands", "subcommands": ["run:watch"], "reason": "r",
         "allow": ["gh run watch 5"], "prompt": []},
        {"program": "odd", "scope": "needs_checker", "reason": "needs a checker"},
        {"program": "rm", "scope": "none", "reason": "deletes"},
    ]
    out, summary, notes = sl.apply_proposals(proposals, files())
    ns = {}
    exec(out[sl.TRUST_PATH], ns)
    assert "pdfinfo" in ns["TRUSTED_COMMANDS"]
    exec(out[sl.COMMANDS_PATH], ns)
    assert "run:watch" in ns["GH_AI_TRUSTED_PAIRS_BASE"]
    assert json.loads(out[sl.RULES_PATH]) == {"winget": {"subcommands": ["list"]}}
    cases = json.loads(out[sl.CASES_PATH])
    assert {(c["command"], c["expect"]) for c in cases} == {
        ("pdfinfo in.pdf", "ALLOW"), ("winget list", "ALLOW"), ("winget install x", "PROMPT"),
        ("gh run watch 5", "ALLOW")}
    assert len(summary) == 3 and notes == ["- `odd`: needs a checker"]


def test_apply_skips_unchanged_rule():
    proposals = [{"program": "rg", "scope": "rule", "rule": {"unless_flags": ["--pre"]}, "reason": "r",
                  "allow": ["rg x"], "prompt": []}]
    _, summary, _ = sl.apply_proposals(proposals, files('{"rg": {"unless_flags": ["--pre"]}}'))
    assert summary == []


@pytest.mark.parametrize("program,listed", [("zstd", True), ("pandoc", False)])
def test_a_program_with_no_flag_check_is_listed_as_unchecked(program, listed):
    """pandoc has a check, and a program may not be in both lists."""
    proposal = {"program": program, "scope": "rule", "rule": {"unless_flags": ["-o"]}, "reason": "r"}
    out, _, _ = sl.apply_proposals([proposal], files())
    assert (program in sl.set_items(out[sl.FLAGS_PATH], "NOT_CHECKED")) is listed


def test_a_program_with_a_rule_on_the_branch_keeps_its_flag_check_decision():
    proposal = {"program": "zstd", "scope": "rule", "rule": {"unless_flags": ["-o"]}, "reason": "r"}
    out, summary, _ = sl.apply_proposals([proposal], files('{"zstd": {"unless_flags": ["-f"]}}'))
    assert summary and out[sl.FLAGS_PATH] == FLAGS


def test_trusting_a_whole_program_removes_its_rule():
    out, _, _ = sl.apply_proposals([PDFINFO], files('{"pdfinfo": {"paths_inside_repo": true}, "rg": {}}'))
    assert json.loads(out[sl.RULES_PATH]) == {"rg": {}}


def test_two_proposals_for_a_program_become_one(monkeypatch):
    reply = [{"program": "winget", "scope": "program", "reason": "r"},
             {"program": "winget", "scope": "rule", "rule": {"subcommands": ["list"]}, "reason": "r"}]
    monkeypatch.setattr(sl.ai, "ask", lambda *a, **k: json.dumps(reply))
    assert [p["scope"] for p in sl.ask_for_proposals(PROGRAMS, set())] == ["rule"]


def test_the_proposer_can_edit_the_real_flag_list():
    with open(unknown_flags.__file__, encoding="utf-8") as f:
        text, added = sl.insert_name(f.read(), "NOT_CHECKED", "zz-no-such-program")
    assert added and sl.set_items(text, "NOT_CHECKED") == unknown_flags.NOT_CHECKED | {"zz-no-such-program"}


def test_a_replaced_rule_keeps_its_cases_and_repeats_none():
    old = [{"id": "rule_ruff_allow_1", "tool": "Bash", "command": "ruff check .", "expect": "ALLOW"},
           {"id": "rule_ruff_prompt_1", "tool": "Bash", "command": "ruff format .", "expect": "PROMPT"}]
    proposal = {"program": "ruff", "scope": "rule", "rule": {"subcommands": ["check", "format"]}, "reason": "r",
                "allow": ["ruff check .", "ruff format ."], "prompt": []}
    out, _, _ = sl.apply_proposals([proposal], files('{"ruff": {"subcommands": ["check"]}}', json.dumps(old)))
    added = {"id": "rule_ruff_allow_2", "tool": "Bash", "command": "ruff format .", "expect": "ALLOW"}
    assert json.loads(out[sl.CASES_PATH]) == [old[0], added, old[1]]


def test_the_cases_on_file_are_sorted_as_the_proposer_writes_them():
    """So a proposal's diff shows its own cases alone."""
    with open(os.path.join(TESTS_DIR, "rule_cases.json"), encoding="utf-8") as f:
        text = f.read()
    out, _, _ = sl.apply_proposals([], files(cases=text))
    assert out[sl.CASES_PATH] == text


# ------------------------------------------------------- before the push ---
WINGET = {"program": "winget", "scope": "rule", "rule": {"subcommands": ["list"]}, "reason": "r", "allow": [], "prompt": []}
NPM = {"program": "npm", "scope": "subcommands", "subcommands": ["view"], "reason": "r", "allow": [], "prompt": []}
PDFINFO = {"program": "pdfinfo", "scope": "program", "reason": "r", "allow": [], "prompt": []}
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


def test_an_unsafe_command_that_names_the_user_is_not_published(monkeypatch):
    reply = [{"program": "pdfinfo", "command": "pdfinfo C:/Users/someone/x", "effect": "reads C:/Users/someone",
              "dangerous": True}]
    monkeypatch.setattr(sl.ai, "ask", lambda *a, **k: json.dumps(reply))
    kept, notes = sl.drop_unsafe([PDFINFO], settled())
    assert not kept and "someone" not in notes[0]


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


@pytest.fixture
def batch(env, monkeypatch):
    """A judged winget command and a stubbed GitHub; yields what was pushed."""
    pushed = []
    journal.record("winget", "winget list", True)
    monkeypatch.setattr(sl.ai, "enabled", lambda: True)
    monkeypatch.setattr(sl, "can_push", lambda: True)
    monkeypatch.setattr(sl, "prepare_branch", lambda: ("tip", None))
    monkeypatch.setattr(sl, "open_pr", lambda: 7)
    monkeypatch.setattr(sl, "branch_prs", lambda: [])
    monkeypatch.setattr(sl, "read_file", lambda sha, path: files()[path])
    monkeypatch.setattr(sl, "ask_for_proposals", lambda programs, exclude: [WINGET])
    monkeypatch.setattr(sl, "drop_unsafe", lambda proposals, programs: (proposals, []))
    monkeypatch.setattr(sl, "failing_tests", lambda sha: [])
    monkeypatch.setattr(sl, "commit_files", lambda tip, original, edited, message: "batch-sha")
    monkeypatch.setattr(sl, "gh_api", lambda *a, payload=None: pushed.append((a[-1], payload)))
    monkeypatch.setattr(sl, "gh_cli", lambda *a: "")
    return pushed


def test_a_batch_that_passes_is_pushed(batch, capsys):
    sl.run()
    assert batch == [(f"repos/{sl.REPO}/git/refs/heads/{sl.BRANCH}", {"sha": "batch-sha", "force": False})]
    assert "Proposed:" in capsys.readouterr().out
    assert not os.path.exists(journal.journal_path())


def test_a_batch_that_fails_a_test_is_dropped(batch, monkeypatch, capsys):
    monkeypatch.setattr(sl, "failing_tests", lambda sha: ["FAILED test_x"])
    sl.run()
    out = capsys.readouterr().out
    assert not batch and "`winget`" in out and "FAILED test_x" in out
    assert not os.path.exists(journal.journal_path())


def test_a_pr_closed_during_the_tests_puts_the_batch_back(batch, monkeypatch):
    monkeypatch.setattr(sl, "branch_prs", lambda: [{"state": "closed", "head": {"sha": "tip"}}])
    sl.run()
    assert not batch and os.path.exists(journal.journal_path())


def test_a_batch_of_unsafe_rules_runs_no_tests(batch, monkeypatch, capsys):
    monkeypatch.setattr(sl, "drop_unsafe", lambda proposals, programs: ([], ["- `winget`: unsafe"]))
    monkeypatch.setattr(sl, "failing_tests", lambda *a: pytest.fail("no rule was written"))
    sl.run()
    assert not batch and "- `winget`: unsafe" in capsys.readouterr().out


@pytest.mark.parametrize("name,value", [
    ("ask_for_proposals", lambda programs, exclude: None),
    ("drop_unsafe", lambda proposals, programs: None),
])
def test_a_failed_ai_call_puts_the_batch_back(batch, monkeypatch, name, value):
    monkeypatch.setattr(sl, name, value)
    sl.run()
    assert not batch and os.path.exists(journal.journal_path())


TEST_BRANCH = f"{sl.BRANCH}-test-0123456789ab"
FAILED_LOG = ("job\tstep\t2026-12-28T10:38:49.2Z FAILED tests/a.py::test_a[x y] - boom\n"
              "job\tstep\t2026-12-28T10:38:49.2Z E   assert 0\njob\tstep\t2026-12-28T10:38:49.2Z ERROR tests/b.py\n")


@pytest.fixture
def github_run(monkeypatch):
    """A stubbed test run: set its jobs' results and log; `calls` records each request."""
    run = {"jobs": ["success"], "log": "", "calls": []}

    def gh_cli(*args, timeout=None):
        run["calls"].append(args)
        if args[:2] == ("workflow", "run"):
            return "https://github.com/o/r/actions/runs/55\n"
        if "--json" not in args:
            return run["log"]
        # A test branch's run reads as passed even when its job failed.
        answer = {"conclusion": "success", "jobs": [{"conclusion": c} for c in run["jobs"]]}
        return json.dumps({field: answer[field] for field in args[args.index("--json") + 1].split(",")})

    monkeypatch.setattr(sl, "gh_cli", gh_cli)
    monkeypatch.setattr(sl, "gh_api", lambda *a, payload=None: run["calls"].append((a[1], a[-1], payload)))
    return run


@pytest.mark.parametrize("jobs,log,failed", [
    (["success"], "", []),
    (["failure"], FAILED_LOG, ["FAILED tests/a.py::test_a[x y] - boom", "ERROR tests/b.py",
                               "https://github.com/o/r/actions/runs/55"]),
])
def test_a_batch_is_tested_on_github_under_a_branch_that_is_removed(github_run, jobs, log, failed):
    github_run.update(jobs=jobs, log=log)
    assert sl.failing_tests("0123456789abcdef") == failed
    refs = f"repos/{sl.REPO}/git/refs"
    calls = github_run["calls"]
    assert calls[0] == ("POST", refs, {"ref": f"refs/heads/{TEST_BRANCH}", "sha": "0123456789abcdef"})
    assert calls[1] == ("workflow", "run", sl.TEST_WORKFLOW, "--repo", sl.REPO, "--ref", TEST_BRANCH)
    assert calls[2][:3] == ("run", "watch", "55")
    assert calls[3] == ("DELETE", f"{refs}/heads/{TEST_BRANCH}", None)


@pytest.mark.parametrize("jobs,log", [
    ([], ""), (["cancelled"], ""), (["failure"], "job\tstep\t2026Z pip install failed\n")])
def test_a_run_with_no_failed_test_gives_no_answer(github_run, jobs, log):
    github_run.update(jobs=jobs, log=log)
    with pytest.raises(RuntimeError):
        sl.failing_tests("0123456789abcdef")


def test_the_workflow_lets_a_test_branchs_run_pass():
    path = os.path.join(TESTS_DIR, "..", "..", "..", ".github", "workflows", sl.TEST_WORKFLOW)
    with open(path, encoding="utf-8") as f:
        workflow = f.read()
    assert f"continue-on-error: ${{{{ startsWith(github.ref_name, '{sl.BRANCH}-test-') }}}}" in workflow


def test_a_branch_that_cannot_be_deleted_keeps_the_answer(env, github_run, monkeypatch):
    def gh_api(*args, payload=None):
        if args[1] == "DELETE":
            raise RuntimeError("HTTP 502")

    monkeypatch.setattr(sl, "gh_api", gh_api)
    assert sl.failing_tests("0123456789abcdef") == []


def test_a_run_that_never_finishes_leaves_no_branch(github_run, monkeypatch):
    answer = sl.gh_cli

    def gh_cli(*args, timeout=None):
        if args[:2] == ("run", "watch"):
            raise TimeoutError(timeout)
        return answer(*args)

    monkeypatch.setattr(sl, "gh_cli", gh_cli)
    with pytest.raises(TimeoutError):
        sl.failing_tests("0123456789abcdef")
    assert github_run["calls"][-1][0] == "DELETE"


def test_a_test_run_with_no_answer_puts_the_batch_back(batch, monkeypatch):
    def failing_tests(sha):
        raise RuntimeError("cancelled")

    monkeypatch.setattr(sl, "failing_tests", failing_tests)
    sl.run()
    assert not batch and os.path.exists(journal.journal_path())


@pytest.mark.parametrize("proposal,comments", [
    ({"program": "odd", "scope": "needs_checker", "reason": "r"}, 0),
    ({"program": "pdfinfo", "scope": "program", "reason": "r", "allow": [], "prompt": []}, 1),
])
@pytest.mark.parametrize("lost_the_create", [False, True])
def test_the_pr_is_commented_only_for_a_written_rule(env, monkeypatch, proposal, comments, lost_the_create):
    calls = []

    def gh_cli(*args):
        calls.append(args[1])
        if args[1] == "create":
            raise RuntimeError("a pull request already exists")
        return ""

    monkeypatch.setattr(sl, "gh_cli", gh_cli)
    monkeypatch.setattr(sl, "gh_api", lambda *a, **k: {"ahead_by": 1})
    found = iter([None, 7] if lost_the_create else [7])
    monkeypatch.setattr(sl, "open_pr", lambda: next(found))
    _, summary, notes = sl.apply_proposals([proposal], files())
    _, url = sl.publish("sha" if summary else None, summary, notes, None)
    assert calls.count("comment") == comments
    assert url.endswith("/pull/7")


def test_run_without_entries_touches_nothing(env, monkeypatch):
    monkeypatch.setattr(sl, "gh_api", lambda *a, **k: pytest.fail("nothing to propose"))
    sl.run()


def test_run_puts_batch_back_when_ai_unavailable(env, monkeypatch, capsys):
    journal.record("winget", "winget list", True)
    monkeypatch.setattr(sl.ai, "enabled", lambda: False)
    sl.run()
    assert [e["program"] for e in sl._read_lines(journal.journal_path())] == ["winget"]
    assert "No AI credentials" in capsys.readouterr().out


def test_run_drops_batch_without_push_access(env, monkeypatch, capsys):
    journal.record("winget", "winget list", True)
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
    assert not batch and os.path.exists(journal.journal_path())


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
