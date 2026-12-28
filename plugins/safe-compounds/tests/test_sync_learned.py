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
from safe_compounds import commands, journal, rules, session_mgr  # noqa: E402

TRUST = "TRUSTED_COMMANDS = {\n    'awk',\n    'cat', 'cd',\n    'ls',\n}\n"
CMDS = "NPM_TRUSTED_SUBCOMMANDS = {'audit', 'ci'}\nGH_AI_TRUSTED_PAIRS_BASE = {\n    'label:*',\n}\n"


def files(rules_json="{}", cases="[]"):
    return {sl.TRUST_PATH: TRUST, sl.COMMANDS_PATH: CMDS, sl.RULES_PATH: rules_json, sl.CASES_PATH: cases}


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
    assert sl.prepare_branch() == ("main-sha", None, ASIDE)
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


@pytest.mark.parametrize("prs,merge_error,tip,pr", [
    ([{"state": "open", "number": 7, "head": {"sha": OLD}}], CONFLICT, OLD, 7),
    ([], "gh: Server Error (HTTP 500)", OLD, None),
    ([], None, "merged-sha", None),
])
def test_branch_is_reused(env, monkeypatch, prs, merge_error, tip, pr):
    repo = FakeRepo(OLD, prs, merge_error)
    monkeypatch.setattr(sl, "gh_api", repo.gh_api)
    assert sl.prepare_branch() == (tip, pr, None)
    assert set(repo.refs) == {"main", sl.BRANCH}


@pytest.mark.parametrize("branch_sha,prs", [
    (None, []),
    (OLD, [{"state": "closed", "number": 7, "head": {"sha": OLD}}]),
])
def test_branch_starts_from_main(env, monkeypatch, branch_sha, prs):
    repo = FakeRepo(branch_sha, prs)
    monkeypatch.setattr(sl, "gh_api", repo.gh_api)
    assert sl.prepare_branch() == ("main-sha", None, None)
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
        {"program": "ffprobe.EXE", "command": "ffprobe a.mp4", "verdict": "SAFE"},
        {"program": "npm", "command": "npm view x", "verdict": "SAFE"},
    ]
    groups = sl.group_by_program(entries, sl.share_exclusions())
    assert set(groups) == {"winget", "ffprobe", "npm"}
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
                     "subcommands": ["pr update-branch", "codespace", "run watch", "pr", "label create", "api"],
                     "reason": "r", "allow": ["gh pr update-branch", "gh codespace list", "gh pr merge 1"],
                     "prompt": ["gh pr merge 1"]}, PROGRAMS)
    assert p["subcommands"] == ["codespace:*", "pr:update-branch", "run:watch"]
    assert p["allow"] == ["gh pr update-branch", "gh codespace list"]
    assert p["prompt"] == []


def test_validate_skips_guarded_and_private_subcommands():
    gh = sl.validate({"program": "gh", "scope": "subcommands", "subcommands": ["repo sync", "secret:list", "codespace"],
                      "reason": "r"}, PROGRAMS)
    assert gh["subcommands"] == ["codespace:*"]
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
    monkeypatch.setattr(sl, "commit_files", lambda *a: None)
    monkeypatch.setattr(sl, "gh_api", lambda *a, **k: {"ahead_by": 1})
    monkeypatch.setattr(sl, "open_pr", lambda: 7)
    _, url = sl.publish([proposal], "tip", None if lost_the_create else 7, None, files())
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


def test_fresh_claim_is_not_taken_as_stale(env):
    journal.record("foo", "foo a", True)
    old = os.path.getmtime(journal.journal_path()) - 2 * sl.STALE_CLAIM_SECONDS
    os.utime(journal.journal_path(), (old, old))
    _, first = sl.claim_journal()
    entries, second = sl.claim_journal()
    assert first and not second and not entries
