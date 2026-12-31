"""Tests for named accounts (bg_session.account_names): which account a launch and a resume run on, and which
sessions a named account's session is shown.

The accounts are fake dirs in a temp dir, and nothing launches.
Run directly: python plugins/session-mgr/tests/test_account_routing.py
"""
import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.abspath(os.path.join(HERE, "..", "skills", "resume-sessions", "scripts"))
sys.path.insert(0, SCRIPTS)
import bg_session  # noqa: E402

_spec = importlib.util.spec_from_file_location("ensure_session_cli", os.path.join(SCRIPTS, "ensure-session.py"))
cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cli)

GUID = "1a2b3c4d-1111-2222-3333-444455556666"
OTHER = "2b3c4d5e-1111-2222-3333-444455556666"
SHORT = "9f8e7d6c"
failures = []


def check(name, got, want):
    print(f"  {'ok  ' if got == want else 'FAIL'} {name}" + ("" if got == want else f"\n     got:  {got!r}\n     want: {want!r}"))
    if got != want:
        failures.append(name)


TMP = tempfile.mkdtemp(prefix="test-account-routing-")
MAIN, BACKUP, WORK = (os.path.join(TMP, d) for d in ("main", "backup", "work"))
for d in (MAIN, BACKUP, WORK):
    os.makedirs(d)
for name, file in (("ACCOUNTS_PATH", "accounts.json"), ("ACCOUNT_NAMES_PATH", "account-names.json"),
                   ("PAUSED_PATH", "paused.json"), ("REGISTRY_PATH", "live-sessions.json"),
                   ("RECORDS_LOCK_PATH", "records.lock")):
    setattr(bg_session, name, os.path.join(TMP, file))
bg_session.DEFAULT_CONFIG_DIR = MAIN
current = [None]
bg_session._user_env = lambda name: (True, current[0] if name == "CLAUDE_CONFIG_DIR" else None)
bg_session._user_env_all = lambda: {}
launches = []
listings = {}  # config dir (None = main) -> its `claude agents` list, None when it can't be read


def fake_run(args, timeout, **kw):
    if args[0] == "git":
        return subprocess.CompletedProcess(args, 1, "", "")
    launches.append((args, kw["env"].get("CLAUDE_CONFIG_DIR")))
    return subprocess.CompletedProcess(args, 0, f"backgrounded · {SHORT} · name\n", "")


bg_session.run_subprocess_bounded = fake_run
bg_session.list_agents = lambda d: listings.get(d, [])


def write_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)


def register(**names):
    write_json(bg_session.ACCOUNT_NAMES_PATH, names)


@contextlib.contextmanager
def inside(config_dir):
    """The environment of a launch run from a session on `config_dir`; False is outside any session."""
    keys = ("CLAUDE_CODE_SESSION_ID", "CLAUDE_CONFIG_DIR")
    saved = {k: os.environ.pop(k, None) for k in keys}
    if config_dir is not False:
        os.environ["CLAUDE_CODE_SESSION_ID"] = OTHER
        if config_dir:
            os.environ["CLAUDE_CONFIG_DIR"] = config_dir
    try:
        yield
    finally:
        for k, v in saved.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v


def launched_on(account=bg_session.GENERAL, session=False, resume=None, seed="x"):
    launches.clear()
    with inside(session), contextlib.redirect_stdout(io.StringIO()) as out:
        bg_session.spawn_bg(seed, "m", TMP, "n", resume=resume, account=account)
    launched_on.said = out.getvalue()
    return launches[-1][1] if launches else "nothing launched"


def handoff_account():
    with inside(None):
        return cli._launch_account(None, TMP)


def transcript(config_dir, guid=GUID):
    return os.path.join(config_dir, "projects", "C--repo", guid + ".jsonl")


def hold(config_dir, guid=GUID):
    """Put `guid`'s transcript in `config_dir` alone."""
    for d in (MAIN, BACKUP, WORK):
        with contextlib.suppress(OSError):
            os.remove(transcript(d, guid))
    os.makedirs(os.path.dirname(transcript(config_dir)), exist_ok=True)
    with open(transcript(config_dir, guid), "w", encoding="utf-8") as f:
        f.write("{}\n")


write_json(bg_session.ACCOUNTS_PATH, [BACKUP])

print("\nthe account a fresh launch runs on")
register(acme=WORK)
check("a registered name gets its own account", launched_on("acme"), WORK)
check("the general pool, asked for, gets the main account", launched_on(bg_session.GENERAL), None)
check("a name nobody registered gets the general account", launched_on("nobody"), None)
check("and the launch says so", "no account is registered as 'nobody'" in launched_on.said, True)
check("the general pool, asked for inside a session on the named account, leaves it", launched_on(session=WORK), None)
current[0] = BACKUP
check("the general account is the current one", launched_on(), BACKUP)
check("a name still gets its own account", launched_on("acme"), WORK)
current[0] = WORK
check("while the current account is named, general work runs on the main one", launched_on(), None)
current[0] = None
with open(bg_session.ACCOUNT_NAMES_PATH, "w", encoding="utf-8-sig") as f:
    json.dump({"acme": WORK}, f)
check("a file saved with a byte-order mark reads the same", bg_session.account_names(), {"acme": WORK})
hold(WORK)
for mistake, content in (("bad JSON", '{"acme": "x",}'),
                         ("something other than names", '["x"]'),
                         ("a missing folder", json.dumps({"acme": os.path.join(TMP, "missing")})),
                         ("the main account's folder", json.dumps({"acme": MAIN}))):
    with open(bg_session.ACCOUNT_NAMES_PATH, "w", encoding="utf-8") as f:
        f.write(content)
    for what, kwargs in (("launch", {"account": "acme"}), ("resume", {"resume": GUID})):
        try:
            stopped = launched_on(**kwargs)
        except ValueError as e:
            stopped = "account-names" in str(e) and launches == []
        check(f"a names file with {mistake} stops a named {what}", stopped, True)
    check("  while general work still launches, a general session's handoff included",
          (launched_on(), handoff_account()), (None, bg_session.GENERAL))
check("while sessions are still read, on the accounts already known", bg_session.account_config_dirs()[:2], [None, BACKUP])
check("and leaves the named account's history where it was", os.path.exists(transcript(WORK)), True)
register(acme=WORK)
with open(bg_session.ACCOUNTS_PATH, encoding="utf-8") as f:
    check("the launches left accounts.json a plain list, the named account's folder on it",
          json.load(f), [BACKUP, WORK])
os.remove(bg_session.ACCOUNTS_PATH)
check("a named account's sessions are read before anything has run there",
      bg_session.account_config_dirs(), [None, WORK])
write_json(bg_session.ACCOUNTS_PATH, [BACKUP])

print("\nthe account a resume runs on")
hold(WORK)
for now in (None, BACKUP):
    current[0] = now
    check(f"a named account's session stays there while {os.path.basename(now or MAIN)} is current",
          (launched_on(resume=GUID), os.path.exists(transcript(WORK))), (WORK, True))
current[0] = WORK
hold(BACKUP)
check("no history moves onto a named account, the current one included",
      (launched_on(resume=GUID), os.path.exists(transcript(WORK)), os.path.exists(transcript(MAIN))),
      (None, False, True))
current[0] = BACKUP
check("between general accounts the history follows the current one",
      (launched_on(resume=GUID), os.path.exists(transcript(BACKUP))), (BACKUP, True))
hold(WORK)
write_json(bg_session.ACCOUNTS_PATH, [BACKUP, WORK])
register()
check("once the name is removed, its sessions resume on the general account",
      (launched_on(resume=GUID), os.path.exists(transcript(BACKUP))), (BACKUP, True))
register(acme=WORK)
current[0] = None

print("\nthe sessions a launch is shown")
AGENTS = [{"sessionId": "p", "name": "Plan the garden", "pid": 1, "configDir": None},
          {"sessionId": OTHER, "name": "Launching session", "pid": 2, "configDir": None},
          {"sessionId": "w", "name": "Write the Acme report", "pid": 3, "configDir": WORK}]
write_json(bg_session.PAUSED_PATH, {"paused": {
    GUID: {"pausedAt": bg_session.datetime.datetime.now(bg_session.datetime.timezone.utc).isoformat(),
           "name": "Paused garden work"},
    SHORT: {"pausedAt": bg_session.datetime.datetime.now(bg_session.datetime.timezone.utc).isoformat(),
            "name": "Paused Acme work"}}})
hold(MAIN)
hold(WORK, SHORT)
TITLES = ("Plan the garden", "Launching session", "Paused garden work", "Write the Acme report", "Paused Acme work")


def shown(section):
    return [t for t in TITLES if t in section]


check("on a named account: that account's alone, live and paused, and no parent from another account",
      shown(bg_session.duplicate_check_section(AGENTS, OTHER, "acme")), list(TITLES[3:]))
check("on a general account: every session", shown(bg_session.duplicate_check_section(AGENTS, OTHER)),
      list(TITLES))
check("a parent on the same named account is named",
      "handed off from `Write the Acme report`" in bg_session.duplicate_check_section(AGENTS, "w", "acme"), True)
check("the wake note of a named account's session follows the same rule",
      shown(bg_session.orphan_wake_note(AGENTS, bg_session.session_account(SHORT))), list(TITLES[3:]))
check("the wake note of a general session lists every session",
      shown(bg_session.orphan_wake_note(AGENTS, bg_session.session_account(GUID))), list(TITLES))

bg_session.claude_agents = lambda: AGENTS


def cli_launch(*flags, session=False, cwd=TMP):
    """ensure-session.py on a fresh brief; returns (exit code, the account launched on, the titles its brief lists)."""
    brief = os.path.join(TMP, "brief.md")
    with open(brief, "w", encoding="utf-8") as f:
        f.write("Do it.\n")
    launches.clear()
    with inside(session), contextlib.redirect_stdout(io.StringIO()):
        code = cli.main(["--brief", brief, "--title", "t", "--model", "m", "--cwd", cwd, "--keep-open", *flags])
    with open(brief, encoding="utf-8") as f:
        return code, launches[-1][1] if launches else "nothing launched", shown(f.read())


check("--account NAME launches there, with that account's titles", cli_launch("--account", "acme"),
      (0, WORK, list(TITLES[3:])))
check("a handoff from inside the named account stays there", cli_launch(session=WORK), (0, WORK, list(TITLES[3:])))
check("--account general from inside it runs on the general account",
      cli_launch("--account", "general", session=WORK)[:2], (0, None))
plugin_repo = os.path.join(TMP, "clone", ".claude", "worktrees", "fix")
os.makedirs(os.path.join(plugin_repo, "plugins", "session-mgr", ".claude-plugin"))
os.makedirs(os.path.join(plugin_repo, "docs"))
write_json(os.path.join(plugin_repo, "plugins", "session-mgr", ".claude-plugin", "plugin.json"), {})
for cwd in (plugin_repo, os.path.join(plugin_repo, "docs")):
    check("a handoff from inside it into a checkout of the plugins repo is general",
          cli_launch(session=WORK, cwd=cwd)[:2], (0, None))
check("unless it names the account", cli_launch("--account", "acme", session=WORK, cwd=plugin_repo)[:2], (0, WORK))
check("a handoff from inside a general session is general", cli_launch(session=BACKUP)[:2], (0, None))
check("any other launch is general", cli_launch(), (0, None, list(TITLES)))
launches.clear()
with contextlib.redirect_stdout(io.StringIO()):
    code = cli.main(["--resume", GUID, "--cwd", TMP, "--account", "acme"])
check("--account with --resume is refused", (code, launches), (1, []))

print("\nFAILED: " + ", ".join(failures) if failures else "\nAll passed.")
sys.exit(1 if failures else 0)
