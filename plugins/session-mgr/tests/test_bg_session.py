"""Test for scripts/bg_session.py (the one session launcher) and ensure-session.py (its CLI).

Every subprocess call but git's is stubbed (bg_session.run_bounded, shutil.which), the registry read is
stubbed (bg_session._user_env), and the Claude accounts are fake dirs in a temp dir, so no real
claude ever launches and no real account is read.
Run directly: python plugins/session-mgr/tests/test_bg_session.py
"""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.abspath(os.path.join(HERE, "..", "skills", "resume-sessions", "scripts"))
sys.path.insert(0, SCRIPTS)
import bg_session  # noqa: E402

bg_session.PAUSED_PATH = os.path.join(tempfile.mkdtemp(), "paused.json")  # not the machine's record
_spec = importlib.util.spec_from_file_location("ensure_session_cli", os.path.join(SCRIPTS, "ensure-session.py"))
ensure_session_cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ensure_session_cli)

GUID = "1a2b3c4d-1111-2222-3333-444455556666"
SHORT = "1a2b3c4d"

REAL_LIST_AGENTS = bg_session.list_agents

failures = []


def check(name, condition, detail=""):
    status = "PASS" if condition else "FAIL"
    print(f"  {status}: {name}" + (f" - {detail}" if detail and not condition else ""))
    if not condition:
        failures.append(name)


@contextlib.contextmanager
def sandbox(registry=None, stdout=f"backgrounded · {SHORT} · name\n", returncode=0, agents=None, stderr=""):
    """Fake accounts (main + backup under a temp dir), a fake registry, a recording run_bounded, and
    a stubbed claude_agents. Yields a namespace with the temp paths and the recorded calls."""
    tmp = tempfile.mkdtemp(prefix="test-bg-session-")
    main_dir, backup_dir = os.path.join(tmp, "main"), os.path.join(tmp, "backup")
    os.makedirs(main_dir)
    os.makedirs(backup_dir)
    registry = dict(registry or {})
    calls = []

    real_run = bg_session.run_bounded

    def fake_run(args, timeout, **kw):
        if args[0] == "git":  # linked_worktree's read-only lookup
            return real_run(args, timeout, **kw)
        calls.append((list(args), kw))
        return subprocess.CompletedProcess(args, returncode, stdout, stderr)

    saved_attrs = {name: getattr(bg_session, name) for name in (
        "run_bounded", "_user_env", "_user_env_all", "DEFAULT_CONFIG_DIR", "ACCOUNTS_PATH", "claude_agents",
        "REGISTRY_PATH", "WAKES_PATH", "PAUSED_PATH", "stop_session", "list_agents", "_carry_history")}
    bg_session.PAUSED_PATH = os.path.join(tmp, "paused.json")
    bg_session.REGISTRY_PATH = os.path.join(tmp, "live-sessions.json")
    bg_session.WAKES_PATH = os.path.join(tmp, "wakes.json")
    bg_session.ACCOUNTS_PATH = os.path.join(tmp, "accounts.json")
    with open(bg_session.ACCOUNTS_PATH, "w", encoding="utf-8") as f:
        json.dump([backup_dir], f)
    saved_env = {k: os.environ.get(k) for k in (*bg_session._SESSION_ENV, "CLAUDE_CONFIG_DIR")}
    bg_session.run_bounded = fake_run
    bg_session._user_env = lambda name: (True, registry.get(name))
    bg_session._user_env_all = lambda: dict(registry)
    bg_session.DEFAULT_CONFIG_DIR = main_dir
    bg_session.claude_agents = lambda: agents
    bg_session.list_agents = lambda config_dir: agents or []
    # A launch from inside a session inherits these; the launcher must clear every one.
    for k in bg_session._SESSION_ENV:
        os.environ[k] = "inherited-" + k
    os.environ["CLAUDE_HOST_PID"] = "31337"
    os.environ.pop("CLAUDE_CONFIG_DIR", None)
    ns = type("NS", (), {})()
    ns.tmp, ns.main, ns.backup, ns.calls, ns.registry = tmp, main_dir, backup_dir, calls, registry
    try:
        yield ns
    finally:
        for name, value in saved_attrs.items():
            setattr(bg_session, name, value)
        for k, v in saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(tmp, ignore_errors=True)


def flag_value(args, flag):
    return args[args.index(flag) + 1] if flag in args else None


def write_transcript(account_dir, guid=GUID):
    project = os.path.join(account_dir, "projects", "C--repo")
    os.makedirs(project, exist_ok=True)
    with open(os.path.join(project, guid + ".jsonl"), "w", encoding="utf-8") as f:
        f.write("{}\n")


def test_fresh_launch_flags():
    print("test: a fresh launch carries every load-bearing flag, and `--` before the seed")
    with sandbox(registry={"CLAUDE_NOTIFY_SOUND": "chime"}) as s:
        short = bg_session.spawn_bg("do the thing", "claude-sonnet-5", s.tmp, "My session")
        check("returns the short id", short == SHORT, f"got {short}")
        check("one launch", len(s.calls) == 1, s.calls)
        args, kw = s.calls[0]
        check("--bg", "--bg" in args, args)
        check("--remote-control", "--remote-control" in args, args)
        check("--permission-mode manual", flag_value(args, "--permission-mode") == "manual", args)
        check("--name", flag_value(args, "--name") == "My session", args)
        check("--model", flag_value(args, "--model") == "claude-sonnet-5", args)
        check("--disallowedTools", flag_value(args, "--disallowedTools") == bg_session.BG_DISALLOWED_TOOLS, args)
        settings = json.loads(flag_value(args, "--settings") or "{}")
        check("--settings clears CLAUDE_HOST_PID", settings.get("env", {}).get("CLAUDE_HOST_PID") == "",
              settings)
        check("--settings carries CLAUDE_NOTIFY_SOUND from the registry",
              settings.get("env", {}).get("CLAUDE_NOTIFY_SOUND") == "chime", settings)
        check("`--` then the seed, last", args[-2:] == ["--", "do the thing"], args)
        check("`--` after --disallowedTools", args.index("--") > args.index("--disallowedTools"), args)
        check("runs in the given cwd", kw.get("cwd") == s.tmp, kw)
        env = kw.get("env") or {}
        leaked = [k for k in bg_session._SESSION_ENV if k in env]
        check("session env vars cleared from the launch env", not leaked, leaked)
        check("registry unset -> CLAUDE_CONFIG_DIR removed", "CLAUDE_CONFIG_DIR" not in env)


def test_notify_sound_absent_when_unset():
    print("test: no CLAUDE_NOTIFY_SOUND in the registry -> not in --settings, CLAUDE_HOST_PID still cleared")
    with sandbox() as s:
        bg_session.spawn_bg("x", "m", s.tmp, "n")
        settings = json.loads(flag_value(s.calls[0][0], "--settings"))
        check("env is just the cleared host pid", settings == {"env": {"CLAUDE_HOST_PID": ""}}, settings)


def test_scratch_only_turns_off_worktree_guard():
    print("test: scratch_only=True -> --settings sets worktree.bgIsolation none; the default leaves the guard on")
    with sandbox() as s:
        bg_session.spawn_bg("x", "m", s.tmp, "n", scratch_only=True)
        bg_session.spawn_bg("x", "m", s.tmp, "n")
        scratch = json.loads(flag_value(s.calls[0][0], "--settings"))
        default = json.loads(flag_value(s.calls[1][0], "--settings"))
        check("scratch_only launch turns the guard off", scratch.get("worktree") == {"bgIsolation": "none"}, scratch)
        check("scratch_only launch still clears the host pid", scratch.get("env", {}).get("CLAUDE_HOST_PID") == "",
              scratch)
        check("default launch keeps the guard", "worktree" not in default, default)


def test_config_dir_follows_registry():
    print("test: CLAUDE_CONFIG_DIR in the launch env follows the registry")
    with sandbox() as s:
        s.registry["CLAUDE_CONFIG_DIR"] = s.backup
        os.environ["CLAUDE_CONFIG_DIR"] = s.main
        bg_session.spawn_bg("x", "m", s.tmp, "n")
        env = s.calls[0][1]["env"]
        check("registry set -> that dir", env.get("CLAUDE_CONFIG_DIR") == s.backup, env.get("CLAUDE_CONFIG_DIR"))
    with sandbox() as s:
        os.environ["CLAUDE_CONFIG_DIR"] = s.backup  # stale inherited value; the registry says main
        bg_session.spawn_bg("x", "m", s.tmp, "n")
        env = s.calls[0][1]["env"]
        check("registry unset -> removed even when inherited", "CLAUDE_CONFIG_DIR" not in env,
              env.get("CLAUDE_CONFIG_DIR"))


def test_launch_env_takes_user_vars_from_registry():
    print("test: the launch env re-reads User variables from the registry, so a daemon it starts is current")
    with sandbox(registry={"TEST_BG_WP_URL": "https://new.example", "PATH": "user-only-path",
                           "CLAUDE_HOST_PID": "999", "TEST_BG_ADDED": "added"}) as s:
        os.environ["TEST_BG_WP_URL"] = "https://stale.example"
        os.environ["TEST_BG_PROCESS_ONLY"] = "kept"
        try:
            bg_session.spawn_bg("x", "m", s.tmp, "n")
        finally:
            for k in ("TEST_BG_WP_URL", "TEST_BG_PROCESS_ONLY"):
                os.environ.pop(k, None)
        env = s.calls[0][1]["env"]
        check("stale inherited value replaced by the registry's", env.get("TEST_BG_WP_URL") == "https://new.example",
              env.get("TEST_BG_WP_URL"))
        check("a registry-only variable is added", env.get("TEST_BG_ADDED") == "added", env.get("TEST_BG_ADDED"))
        check("a process-only variable is kept", env.get("TEST_BG_PROCESS_ONLY") == "kept")
        check("PATH stays the merged process PATH", env.get("PATH") != "user-only-path")
        check("CLAUDE_HOST_PID never comes from the registry", env.get("CLAUDE_HOST_PID") != "999",
              env.get("CLAUDE_HOST_PID"))


def test_resume_uses_current_account():
    print("test: a resume adds --resume <guid>, runs in the given cwd, on the current account")
    with sandbox() as s:
        s.registry["CLAUDE_CONFIG_DIR"] = s.backup
        write_transcript(s.backup)
        short = bg_session.spawn_bg(None, None, s.tmp, None, resume=GUID)
        args, kw = s.calls[0]
        check("returns the short id", short == SHORT, f"got {short}")
        check("--resume guid", flag_value(args, "--resume") == GUID, args)
        check("no seed, no `--`", "--" not in args, args)
        check("keeps its own name and model", "--name" not in args and "--model" not in args, args)
        check("--bg still present", "--bg" in args and "--remote-control" in args, args)
        check("runs in the given cwd", kw.get("cwd") == s.tmp, kw)
        check("on the current account", kw["env"].get("CLAUDE_CONFIG_DIR") == s.backup,
              kw["env"].get("CLAUDE_CONFIG_DIR"))
        bg_session.spawn_bg("follow up", None, s.tmp, None, resume=GUID)
        check("follow-up seed after `--`", s.calls[1][0][-2:] == ["--", "follow up"], s.calls[1][0])
        check("no job on another account -> no fork", "--fork-session" not in args, args)


def account_of(s, guid=GUID):
    """The accounts whose projects folder holds the transcript, by sandbox name."""
    return [name for name in ("main", "backup")
            if os.path.isfile(os.path.join(getattr(s, name), "projects", "C--repo", guid + ".jsonl"))]


def test_resume_carries_history_to_current_account():
    print("test: a session held by another account moves to the current one, in either direction, and its old job is stopped")
    for source, dest in (("main", "backup"), ("backup", "main")):
        with sandbox() as s:
            src, dst = getattr(s, source), getattr(s, dest)
            if dest == "backup":
                s.registry["CLAUDE_CONFIG_DIR"] = s.backup
            write_transcript(src)
            worktree = os.path.join(s.tmp, "tree")
            os.makedirs(worktree)
            write_job(src, worktreePath=worktree)
            companions = [os.path.join("projects", "C--repo", GUID, "tool-results", "a.txt"),
                          os.path.join("file-history", GUID, "b"), os.path.join("tasks", GUID, "1.json")]
            for rel in companions:
                os.makedirs(os.path.dirname(os.path.join(src, rel)))
                with open(os.path.join(src, rel), "w", encoding="utf-8") as f:
                    f.write("x")
            stopped = []
            bg_session.stop_session = lambda short, cfg: stopped.append((short, cfg))
            bg_session.spawn_bg(None, None, s.tmp, None, resume=GUID)
            label = f"{source} -> {dest}"
            args, kw = s.calls[0]
            check(f"{label}: transcript held by the current account alone", account_of(s) == [dest], account_of(s))
            check(f"{label}: companion folders copied, originals kept",
                  all(os.path.isfile(os.path.join(d, rel)) for d in (src, dst) for rel in companions))
            check(f"{label}: launched on the current account",
                  kw["env"].get("CLAUDE_CONFIG_DIR") == s.registry.get("CLAUDE_CONFIG_DIR"))
            check(f"{label}: a continuation with every flag, under a new session id, not a wake",
                  "--remote-control" in args and "--fork-session" in args, args)
            check(f"{label}: launched in the session's worktree", kw.get("cwd") == worktree, kw.get("cwd"))
            check(f"{label}: old job stopped on its own account",
                  stopped == [(SHORT, None if source == "main" else s.backup)], stopped)


def test_session_that_cannot_move_stays():
    print("test: a session running on another account is resumed there; one whose account can't be listed, or "
          "whose history can't be carried, launches nothing and stays as it was")
    with sandbox() as s:
        write_transcript(s.backup)
        write_job(s.backup)
        bg_session.list_agents = lambda d: [{"sessionId": GUID, "pid": 1}]
        bg_session.spawn_bg("follow up", None, s.tmp, None, resume=GUID)
        check("running: history stays", account_of(s) == ["backup"], account_of(s))
        check("running: resumed on its own account, job not stopped",
              [c[1]["env"].get("CLAUDE_CONFIG_DIR") for c in s.calls] == [s.backup], s.calls)

    def refuse(*_a):
        raise OSError("file in use")
    for label, name, stub, reason in (("unlisted", "list_agents", lambda d: None, "could not tell whether"),
                                      ("not carried", "_carry_history", refuse, "file in use")):
        with sandbox() as s:
            write_transcript(s.backup)
            write_job(s.backup)
            setattr(bg_session, name, stub)
            short = bg_session.spawn_bg(None, None, s.tmp, None, resume=GUID)
            check(f"{label}: nothing launched or stopped", short is None and not s.calls, s.calls)
            check(f"{label}: history stays", account_of(s) == ["backup"], account_of(s))
            check(f"{label}: says why", reason in bg_session.last_launch_error, bg_session.last_launch_error)


def test_carry_never_overwrites_or_loses_history():
    print("test: a transcript the current account already holds is used and never overwritten, a companion file that "
          "can't be copied doesn't hold up the resume, and history carried to an account that never launched a "
          "session is still found after switching back")
    with sandbox() as s:
        s.registry["CLAUDE_CONFIG_DIR"] = s.backup
        write_transcript(s.main)
        write_transcript(s.backup)
        bg_session.spawn_bg(None, None, s.tmp, None, resume=GUID)
        check("two copies: resumed on the current account, nothing moved",
              s.calls[0][1]["env"].get("CLAUDE_CONFIG_DIR") == s.backup and account_of(s) == ["main", "backup"],
              (s.calls, account_of(s)))
    with sandbox() as s:
        write_transcript(s.backup)
        os.makedirs(os.path.join(s.backup, "tasks", GUID))
        os.makedirs(os.path.join(s.main, "tasks"))
        with open(os.path.join(s.main, "tasks", GUID), "w", encoding="utf-8"):
            pass  # a file where the folder would go, so the copy fails
        short = bg_session.spawn_bg(None, None, s.tmp, None, resume=GUID)
        check("companion copy fails: still resumed on the current account",
              short == SHORT and account_of(s) == ["main"], (short, account_of(s)))
    with sandbox(returncode=1) as s:
        os.remove(bg_session.ACCOUNTS_PATH)
        s.registry["CLAUDE_CONFIG_DIR"] = s.backup
        write_transcript(s.main)
        bg_session.spawn_bg(None, None, s.tmp, None, resume=GUID)
        s.registry.pop("CLAUDE_CONFIG_DIR")
        check("found on the new account after the launch failed", bg_session.transcript_account(GUID) == s.backup)


def test_failed_stop_keeps_the_launch():
    print("test: when the old job can't be stopped, the new session's id is still returned, on a stdout that can't "
          "encode claude's text")
    with sandbox() as s:
        write_transcript(s.backup)
        write_job(s.backup)
        bg_session.stop_session = lambda short, cfg: "\u2717 refused"
        out = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
        with contextlib.redirect_stdout(out):
            short = bg_session.spawn_bg(None, None, s.tmp, None, resume=GUID)
        out.flush()
        check("id returned and the failure printed", short == SHORT and b"could not be stopped" in out.buffer.getvalue())


def test_retry_after_failed_launch_stays_on_current_account():
    print("test: when the launch after a move fails, the old job is left for a retry, which runs on the "
          "current account rather than waking the old job")
    with sandbox() as s:
        write_transcript(s.backup)
        write_job(s.backup)
        real = bg_session._run_claude_bg
        bg_session._run_claude_bg = lambda *_a: None
        try:
            check("the launch fails", bg_session.spawn_bg(None, None, s.tmp, None, resume=GUID) is None)
        finally:
            bg_session._run_claude_bg = real
        check("old job not stopped", not s.calls, s.calls)
        bg_session.spawn_bg(None, None, s.tmp, None, resume=GUID)
        args, kw = s.calls[0]
        check("retry runs on main with every flag",
              "CLAUDE_CONFIG_DIR" not in kw["env"] and "--remote-control" in args, args)
        check("then the old job is stopped", s.calls[1][0] == ["claude", "stop", SHORT], s.calls[1:])


def write_job(account_dir, guid=GUID, flags=("--remote-control", "--permission-mode", "manual", "--name", "n"), **fields):
    job = os.path.join(account_dir, "jobs", guid.split("-")[0])
    os.makedirs(job, exist_ok=True)
    with open(os.path.join(job, "state.json"), "w", encoding="utf-8") as f:
        json.dump({"sessionId": guid, "state": "done", "respawnFlags": list(flags), **fields}, f)


def test_resume_wakes_background_job_in_place():
    print("test: reopening a background job of the current account with nothing queued wakes it in place - the bare "
          "`claude --bg --resume <guid>` on that account - and logs the wake")
    with sandbox() as s:
        s.registry["CLAUDE_CONFIG_DIR"] = s.backup
        write_transcript(s.backup)
        write_job(s.backup)
        with open(bg_session.REGISTRY_PATH, "w", encoding="utf-8") as f:
            json.dump({GUID: {"cwd": "C:/repo"}}, f)
        short = bg_session.spawn_bg(None, None, s.tmp, "Ignored title", resume=GUID)
        args, kw = s.calls[0]
        check("returns the short id", short == SHORT, f"got {short}")
        check("bare resume, no other flag", args == ["claude", "--bg", "--resume", GUID], args)
        check("on the job's account", kw["env"].get("CLAUDE_CONFIG_DIR") == s.backup,
              kw["env"].get("CLAUDE_CONFIG_DIR"))
        leaked = [k for k in bg_session._SESSION_ENV if k in kw["env"]]
        check("session env vars cleared", not leaked, leaked)
        check("wake logged", GUID in bg_session.load_wakes(), bg_session.load_wakes())
        with open(bg_session.REGISTRY_PATH, encoding="utf-8") as f:
            check("same id continues, so the registry entry stays", GUID in json.load(f))


def test_resume_copies_when_wake_does_not_fit():
    print("test: a follow-up seed, or saved flags without --remote-control / manual mode, resumes as a "
          "fresh launch with every load-bearing flag instead of a wake")
    cases = {
        "follow-up seed": (("--remote-control", "--permission-mode", "manual"), "follow up"),
        "no --remote-control": (("--permission-mode", "manual"), None),
        "not manual mode": (("--remote-control", "--permission-mode", "auto"), None),
    }
    for label, (flags, seed) in cases.items():
        with sandbox() as s:
            write_transcript(s.main)
            write_job(s.main, flags=flags)
            bg_session.spawn_bg(seed, None, s.tmp, None, resume=GUID)
            args = s.calls[0][0]
            check(f"{label}: --remote-control added", "--remote-control" in args, args)
            check(f"{label}: --resume guid", flag_value(args, "--resume") == GUID, args)
            check(f"{label}: no wake logged", not bg_session.load_wakes(), bg_session.load_wakes())


def test_continuation_keeps_name_and_guard_setting():
    print("test: a continuation passes the session's own name and its worktree-guard setting again, "
          "unless the caller overrides the name")
    scratch = json.dumps({"env": {"CLAUDE_HOST_PID": ""}, "worktree": {"bgIsolation": "none"}})
    flags = ("--remote-control", "--permission-mode", "manual", "--name", "Trello: Grafana", "--settings", scratch)
    with sandbox() as s:
        write_transcript(s.main)
        job = os.path.join(s.main, "jobs", SHORT)
        os.makedirs(job)
        with open(os.path.join(job, "state.json"), "w", encoding="utf-8") as f:
            json.dump({"sessionId": GUID, "name": "Trello: Grafana", "nameSource": "user",
                       "respawnFlags": list(flags)}, f)
        bg_session.spawn_bg("follow up", None, s.tmp, None, resume=GUID)
        bg_session.spawn_bg("follow up", None, s.tmp, "New title", resume=GUID)
        kept, renamed = s.calls[0][0], s.calls[1][0]
        check("own name passed again", flag_value(kept, "--name") == "Trello: Grafana", kept)
        settings = json.loads(flag_value(kept, "--settings"))
        check("guard stays off", settings.get("worktree") == {"bgIsolation": "none"}, settings)
        check("--title overrides the name", flag_value(renamed, "--name") == "New title", renamed)
    with sandbox() as s:
        write_transcript(s.main)
        bg_session.record_pause(GUID, "Paused title", s.tmp)
        try:
            bg_session.spawn_bg("follow up", None, s.tmp, None, resume=GUID)
        finally:
            bg_session.record_resume(GUID)
        args = s.calls[0][0]
        check("no job -> the paused record's name", flag_value(args, "--name") == "Paused title", args)
        check("no job -> guard on", "worktree" not in json.loads(flag_value(args, "--settings")), args)
    with sandbox() as s:
        write_transcript(s.main)
        job = os.path.join(s.main, "jobs", SHORT)
        os.makedirs(job)
        with open(os.path.join(job, "state.json"), "w", encoding="utf-8") as f:
            json.dump({"sessionId": GUID, "name": "x resume note", "nameSource": "auto"}, f)
        bg_session.record_pause(GUID, "x resume note", s.tmp)  # the paused record copies the job's name
        try:
            bg_session.spawn_bg("follow up", None, s.tmp, None, resume=GUID)
        finally:
            bg_session.record_resume(GUID)
        check("a service-generated name is not carried forward", "--name" not in s.calls[0][0], s.calls[0][0])


def test_resume_keeps_guard_setting_after_job_removed():
    print("test: a scratch_only launch stays unguarded when resumed after its job record is removed")
    with sandbox() as s:
        write_transcript(s.main)
        job = os.path.join(s.main, "jobs", SHORT)
        os.makedirs(job)
        with open(os.path.join(job, "state.json"), "w", encoding="utf-8") as f:
            json.dump({"sessionId": GUID}, f)
        bg_session.spawn_bg("x", "m", s.tmp, "n", scratch_only=True)
        shutil.rmtree(job)
        bg_session.spawn_bg("follow up", None, s.tmp, None, resume=GUID)
        settings = json.loads(flag_value(s.calls[-1][0], "--settings"))
        check("guard stays off", settings.get("worktree") == {"bgIsolation": "none"}, settings)


def test_resume_adds_report_to_note():
    print("test: a resume's --report-file is appended to its --prompt-file under ## Report; a missing one "
          "still resumes")
    with sandbox() as s:
        write_transcript(s.main)
        note = os.path.join(s.tmp, "handoff-x.md.resume-note.md")
        with open(note, "w", encoding="utf-8") as f:
            f.write("Your wait is over.\n")
        report = os.path.join(s.tmp, "handoff-x.md.report.md")
        with open(report, "w", encoding="utf-8") as f:
            f.write("Russell replied to Jagannathan.\n")
        rc = ensure_session_cli.main(["--resume", GUID, "--cwd", s.tmp, "--prompt-file", note, "--report-file", report])
        check("resume -> 0", rc == 0, f"rc {rc}")
        with open(note, encoding="utf-8") as f:
            body = f.read()
        check("report appended under ## Report",
              body == "Your wait is over.\n\n## Report\n\nRussell replied to Jagannathan.\n", body)
        check("report consumed after the launch", not os.path.exists(report))
        with open(report, "w", encoding="utf-8") as f:
            f.write("A retry's report.\n")
        ensure_session_cli.main(["--resume", GUID, "--cwd", s.tmp, "--prompt-file", note, "--report-file", report])
        with open(note, encoding="utf-8") as f:
            body = f.read()
        check("a retried resume carries only the latest report",
              body.count("## Report") == 1 and "A retry's report." in body, body)
        rc = ensure_session_cli.main(["--resume", GUID, "--cwd", s.tmp, "--prompt-file", note,
                                 "--report-file", report + ".missing"])
        check("missing report -> still resumes", rc == 0 and len(s.calls) == 3, f"rc {rc}")


def test_wake_that_copies_the_job_is_replaced():
    print("test: a wake that comes back as a new job with no saved flags is stopped and the session "
          "continued with every flag")
    with sandbox(stdout="backgrounded · deadbeef · name\n") as s:
        write_transcript(s.main)
        write_job(s.main)
        copy = os.path.join(s.main, "jobs", "deadbeef")
        os.makedirs(copy)
        with open(os.path.join(copy, "state.json"), "w", encoding="utf-8") as f:
            json.dump({"sessionId": "deadbeef-0", "respawnFlags": ["--model", "sonnet"]}, f)
        stopped = []
        bg_session.stop_session = lambda short, cfg: stopped.append(short)
        bg_session.spawn_bg(None, None, s.tmp, None, resume=GUID)
        check("the copy is stopped", stopped == ["deadbeef"], stopped)
        check("two launches: the wake, then the full-flag continuation", len(s.calls) == 2, s.calls)
        full = s.calls[1][0]
        check("continuation carries --remote-control and manual mode",
              "--remote-control" in full and flag_value(full, "--permission-mode") == "manual", full)
        check("continuation resumes the same guid", flag_value(full, "--resume") == GUID, full)


def test_respawn_session_runs_claude_respawn():
    print("test: respawn_session runs `claude respawn <short id>` on the job's account")
    with sandbox() as s:
        bg_session.respawn_session(SHORT, s.backup)
        args, kw = s.calls[0]
        check("respawn command", args == ["claude", "respawn", SHORT], args)
        check("on the job's account", kw["env"].get("CLAUDE_CONFIG_DIR") == s.backup,
              kw["env"].get("CLAUDE_CONFIG_DIR"))


def test_failed_wake_returns_none():
    print("test: a wake that fails returns None and logs nothing")
    with sandbox(returncode=1) as s:
        write_transcript(s.main)
        write_job(s.main)
        check("None", bg_session.spawn_bg(None, None, s.tmp, None, resume=GUID) is None)
        check("no wake logged", not bg_session.load_wakes())


def test_accounts_discovered_not_named():
    print("test: accounts come from the known-accounts list, which launches and remember_account fill in")
    with sandbox() as s:
        os.remove(bg_session.ACCOUNTS_PATH)
        check("no list -> main account only", bg_session.account_config_dirs() == [None],
              bg_session.account_config_dirs())
        bg_session.remember_account(None)
        bg_session.remember_account(s.main)
        check("main account is never recorded", not os.path.exists(bg_session.ACCOUNTS_PATH))
        s.registry["CLAUDE_CONFIG_DIR"] = s.backup
        bg_session.spawn_bg("x", "m", s.tmp, "n")
        s.registry.pop("CLAUDE_CONFIG_DIR")
        check("a launch on an account records it",
              bg_session.account_config_dirs() == [None, os.path.abspath(s.backup)],
              bg_session.account_config_dirs())
        bg_session.remember_account(s.backup)
        with open(bg_session.ACCOUNTS_PATH, encoding="utf-8") as f:
            check("recorded once", len(json.load(f)) == 1)
        shutil.rmtree(s.backup)
        check("a recorded dir that no longer exists is skipped", bg_session.account_config_dirs() == [None],
              bg_session.account_config_dirs())


def test_resume_forgets_old_registry_entry():
    print("test: a successful resume drops the resumed guid from the live-session registry; a failed one keeps it")
    other = "11111111-2222-3333-4444-555555555555"
    for returncode, kept in ((0, False), (1, True)):
        with sandbox(returncode=returncode) as s:
            with open(bg_session.REGISTRY_PATH, "w", encoding="utf-8") as f:
                json.dump({GUID: {"cwd": "C:/repo"}, other: {"cwd": "C:/other"}}, f)
            bg_session.spawn_bg(None, None, s.tmp, None, resume=GUID)
            with open(bg_session.REGISTRY_PATH, encoding="utf-8") as f:
                registry = json.load(f)
            label = "failed resume keeps it" if kept else "resumed guid removed"
            check(label, (GUID in registry) == kept, registry)
            check("other entries untouched", other in registry, registry)


def test_short_id_parsing():
    print("test: the short id parses with and without ANSI color codes; failures give None")
    cases = {
        "plain": (f"backgrounded · {SHORT} · name", 0, SHORT),
        "ansi": (f"\x1b[32mbackgrounded\x1b[0m · \x1b[36m{SHORT}\x1b[39m · name", 0, SHORT),
        "no id": ("something else entirely", 0, None),
        "nonzero exit": (f"backgrounded · {SHORT}", 1, None),
    }
    for label, (stdout, rc, want) in cases.items():
        with sandbox(stdout=stdout, returncode=rc) as s:
            got = bg_session.spawn_bg("x", "m", s.tmp, "n")
            check(label, got == want, f"got {got!r}")


def test_failed_launch_says_why():
    print("test: a failed launch leaves claude's own words in last_launch_error, and ensure-session prints them")
    cases = {
        "stderr and exit code": (dict(returncode=1, stdout="noise", stderr="\x1b[31mWorkspace not trusted.\x1b[0m\n"),
                                 "claude exited 1: Workspace not trusted."),
        "stdout when stderr is empty": (dict(returncode=2, stdout="bad flag\n"), "claude exited 2: bad flag"),
        "exit 0 with no id": (dict(stdout="something else"), "claude exited 0: something else"),
        "silent failure": (dict(returncode=1, stdout=""), "claude exited 1: no output"),
        "color codes alone on stderr": (dict(returncode=1, stdout="refused", stderr="\x1b[0m"),
                                        "claude exited 1: refused"),
    }
    for label, (outcome, want) in cases.items():
        with sandbox(**outcome) as s:
            bg_session.spawn_bg("x", "m", s.tmp, "n")
            check(label, bg_session.last_launch_error == want, repr(bg_session.last_launch_error))
    with sandbox(returncode=1, stderr="wake refused") as s:
        write_transcript(s.main)
        write_job(s.main)
        bg_session.spawn_bg(None, None, s.tmp, None, resume=GUID)
        check("a failed wake says why", bg_session.last_launch_error == "claude exited 1: wake refused",
              repr(bg_session.last_launch_error))
    with sandbox() as s:
        def missing(args, timeout, **kw):
            raise FileNotFoundError("claude not found")
        bg_session.run_bounded = missing
        brief = os.path.join(s.tmp, "handoff.md")
        with open(brief, "w", encoding="utf-8") as f:
            f.write("brief")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = ensure_session_cli.main(["--brief", brief, "--title", "t", "--model", "m", "--cwd", s.tmp])
        check("ensure-session prints an OSError's reason",
              rc == 1 and "could not run claude: claude not found" in out.getvalue(), out.getvalue())


def test_launch_cwd_uses_on_disk_case():
    print("test: a launch cwd typed in the wrong case runs under the on-disk spelling")
    if os.name != "nt":
        print("  SKIP: case-insensitive paths are a Windows concern")
        return
    with sandbox() as s:
        real = os.path.join(s.tmp, "MixedCaseDir")
        os.makedirs(real)
        swapped = os.path.join(s.tmp.swapcase(), "mixedCASEdir")
        bg_session.spawn_bg("x", "m", swapped, "n")
        got = s.calls[-1][1].get("cwd")
        check("on-disk case restored", os.path.basename(got) == "MixedCaseDir", got)
        check("drive letter upper-cased", got[:1] == got[:1].upper(), got)
        missing = os.path.join(s.tmp, "no-such-dir")
        check("a missing path is left alone", bg_session.canonical_cwd(missing) == missing, missing)


def test_write_receipt():
    print("test: write_receipt writes the full guid when claude_agents lists it, else the short id")
    for label, agents, want in (
            ("listed -> full guid", [{"id": SHORT, "sessionId": GUID}], GUID),
            ("not listed -> short id", [{"id": "ffffffff", "sessionId": "ffffffff-0"}], SHORT),
            ("unreadable -> short id", None, SHORT)):
        with sandbox(agents=agents) as s:
            anchor = os.path.join(s.tmp, "brief.md")
            wrote = bg_session.write_receipt(anchor, SHORT)
            with open(anchor + ".session", encoding="utf-8") as f:
                on_disk = f.read()
            check(label, wrote == want and on_disk == want, f"returned {wrote}, file {on_disk}")


def test_claude_agents_merges_accounts():
    print("test: claude_agents merges every account, dedupes, tags configDir, None when all fail")
    real_agents = bg_session.claude_agents
    with sandbox() as s:
        bg_session.claude_agents, bg_session.list_agents = real_agents, REAL_LIST_AGENTS
        outputs = {None: (0, json.dumps([{"sessionId": "a", "id": "a"}, {"sessionId": "shared"}])),
                   s.backup: (0, json.dumps([{"sessionId": "shared"}, {"sessionId": "b"}]))}

        def per_account(args, timeout, **kw):
            rc, out = outputs[kw["env"].get("CLAUDE_CONFIG_DIR")]
            return subprocess.CompletedProcess(args, rc, out, "")
        bg_session.run_bounded = per_account
        saved_which = shutil.which
        shutil.which = lambda name: "claude"
        try:
            merged = bg_session.claude_agents()
            ids = [a["sessionId"] for a in merged or []]
            check("merged and deduped", sorted(ids) == ["a", "b", "shared"], ids)
            tags = {a["sessionId"]: a["configDir"] for a in merged or []}
            check("tagged configDir", tags.get("a") is None and tags.get("b") == s.backup, tags)
            outputs[s.backup] = (1, "")
            check("one account failing still returns the other",
                  sorted(a["sessionId"] for a in bg_session.claude_agents() or []) == ["a", "shared"])
            outputs[None] = (0, "not json")
            check("all failing -> None", bg_session.claude_agents() is None)
        finally:
            shutil.which = saved_which


def test_list_agents_placeholder_token():
    print("test: a listing runs under its account with a placeholder token, and a launch never carries it")
    with sandbox(stdout="[]") as s:
        check("an empty list is a list, not a failure", REAL_LIST_AGENTS(s.backup) == [])
        env = s.calls[-1][1]["env"]
        check("runs under the account", env.get("CLAUDE_CONFIG_DIR") == s.backup, env.get("CLAUDE_CONFIG_DIR"))
        placeholder = env.get("CLAUDE_CODE_OAUTH_TOKEN")
        check("carries a placeholder token", bool(placeholder), placeholder)
        check("this process's environment is untouched", os.environ.get("CLAUDE_CODE_OAUTH_TOKEN") != placeholder)
        bg_session.spawn_bg("x", "m", s.tmp, "n")
        check("a launch never carries it", s.calls[-1][1]["env"].get("CLAUDE_CODE_OAUTH_TOKEN") != placeholder)
    for label, outcome in (("nonzero exit", dict(returncode=1, stdout="[]")), ("not JSON", dict(stdout="oops")),
                           ("not a list", dict(stdout="{}"))):
        with sandbox(**outcome):
            check(f"{label} -> None", REAL_LIST_AGENTS(None) is None)


def test_is_background_session():
    print("test: is_background_session reads the job dir's state.json")
    with tempfile.TemporaryDirectory() as job:
        state = os.path.join(job, "state.json")
        check("no state.json -> False", bg_session.is_background_session({"CLAUDE_JOB_DIR": job}) is False)
        with open(state, "w", encoding="utf-8") as f:
            json.dump({"backend": "daemon", "state": "working"}, f)
        check("backend daemon -> True", bg_session.is_background_session({"CLAUDE_JOB_DIR": job}) is True)
        with open(state, "w", encoding="utf-8") as f:
            json.dump({"backend": "local"}, f)
        check("other backend -> False", bg_session.is_background_session({"CLAUDE_JOB_DIR": job}) is False)
    check("no job dir -> False", bg_session.is_background_session({"CLAUDE_HOST_PID": "4242"}) is False)


def test_ensure_session_cli():
    print("test: ensure-session.py main()")
    with sandbox(agents=None) as s:
        rc = ensure_session_cli.main(["--brief", os.path.join(s.tmp, "missing.md"), "--title", "t",
                                 "--model", "m", "--cwd", s.tmp])
        check("missing file -> 1, nothing launched", rc == 1 and not s.calls, f"rc {rc}, calls {s.calls}")

        brief = os.path.join(s.tmp, "handoff.md")
        with open(brief, "w", encoding="utf-8") as f:
            f.write("brief")
        rc = ensure_session_cli.main(["--brief", brief, "--title", "t", "--cwd", s.tmp])
        check("fresh launch without --model -> 1, nothing launched", rc == 1 and not s.calls,
              f"rc {rc}, calls {s.calls}")

        prompt = os.path.join(s.tmp, "prompt.md")
        summary = os.path.join(s.tmp, "summary.txt")
        with open(prompt, "w", encoding="utf-8") as f:
            f.write("instructions")
        with open(summary, "w", encoding="utf-8") as f:
            f.write("Daily digest\n  for today\n")
        rc = ensure_session_cli.main(["--prompt-file", prompt, "--summary-file", summary,
                                 "--model", "claude-sonnet-5", "--cwd", s.tmp])
        check("prompt-file launch -> 0", rc == 0, f"rc {rc}")
        args = s.calls[-1][0] if s.calls else []
        seed = args[-1] if args else ""
        check("summary leads the seed", seed.startswith("Daily digest for today Your task instructions are in"),
              seed)
        check("seed points at the prompt file", prompt in seed, seed)
        check("summary names the session", flag_value(args, "--name") == "Daily digest for today", args)
        with open(prompt + ".session", encoding="utf-8") as f:
            check("receipt written beside the prompt file", f.read() == SHORT)


if __name__ == "__main__":
    test_fresh_launch_flags()
    test_notify_sound_absent_when_unset()
    test_scratch_only_turns_off_worktree_guard()
    test_config_dir_follows_registry()
    test_resume_uses_current_account()
    test_resume_carries_history_to_current_account()
    test_session_that_cannot_move_stays()
    test_carry_never_overwrites_or_loses_history()
    test_failed_stop_keeps_the_launch()
    test_retry_after_failed_launch_stays_on_current_account()
    test_resume_forgets_old_registry_entry()
    test_resume_wakes_background_job_in_place()
    test_resume_copies_when_wake_does_not_fit()
    test_continuation_keeps_name_and_guard_setting()
    test_resume_keeps_guard_setting_after_job_removed()
    test_resume_adds_report_to_note()
    test_wake_that_copies_the_job_is_replaced()
    test_respawn_session_runs_claude_respawn()
    test_failed_wake_returns_none()
    test_accounts_discovered_not_named()
    test_launch_env_takes_user_vars_from_registry()
    test_short_id_parsing()
    test_failed_launch_says_why()
    test_launch_cwd_uses_on_disk_case()
    test_write_receipt()
    test_claude_agents_merges_accounts()
    test_list_agents_placeholder_token()
    test_is_background_session()
    test_ensure_session_cli()
    print()
    if failures:
        print(f"{len(failures)} FAILED: {failures}")
        sys.exit(1)
    print("all tests passed")
