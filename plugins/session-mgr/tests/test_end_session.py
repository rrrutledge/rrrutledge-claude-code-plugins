"""End-to-end + unit test for scripts/end-session.py and the drainer's close-session.py resolver.

The tab path (CLAUDE_HOST_PID set) is exercised end-to-end against the real
~/.claude/session-mgr/live-sessions.json using a unique throwaway session id. The branch choice -
background session first, then a terminal tab by CLAUDE_HOST_PID, then the CLAUDE_PID fallback - is
exercised in-process with the background check, the ancestor check, the kill and SessionEnd firing
stubbed, so the test never spawns or stops a real background session.
Run directly: python plugins/session-mgr/tests/test_end_session.py
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import types
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT = os.path.abspath(os.path.join(HERE, ".."))
END_SESSION = os.path.join(PLUGIN_ROOT, "skills", "resume-sessions", "scripts", "end-session.py")
REGISTRY_HOOK = os.path.join(PLUGIN_ROOT, "hooks", "session_registry.py")
CLOSE_SESSION = os.path.abspath(os.path.join(
    PLUGIN_ROOT, "..", "drainer", "skills", "drainer", "scripts", "close-session.py"))
REGISTRY_PATH = os.path.expanduser("~/.claude/session-mgr/live-sessions.json")

# Load end-session.py as a module (hyphenated filename) for the in-process headless-branch tests.
_spec = importlib.util.spec_from_file_location("end_session", END_SESSION)
end_session = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(end_session)
sys.modules["bg_session"].PAUSED_PATH = os.path.join(tempfile.mkdtemp(), "paused.json")  # not the machine's record

failures = []


def check(name, condition, detail=""):
    status = "PASS" if condition else "FAIL"
    print(f"  {status}: {name}" + (f" - {detail}" if detail and not condition else ""))
    if not condition:
        failures.append(name)


def scrubbed_env(**overrides):
    # CLAUDE_JOB_DIR goes too: run from inside a background session, it would mark the child as that
    # background session, and end-session.py would `claude stop` the test runner's own session.
    env = {k: v for k, v in os.environ.items()
           if k not in ("CLAUDE_HOST_PID", "CLAUDE_CODE_SESSION_ID", "CLAUDE_PID", "CLAUDE_JOB_DIR")}
    env.update(overrides)
    return env


def registry_has(session_id):
    if not os.path.exists(REGISTRY_PATH):
        return False
    with open(REGISTRY_PATH, encoding="utf-8") as f:
        return session_id in json.load(f)


def fire_event(event, session_id):
    payload = json.dumps({"hook_event_name": event, "session_id": session_id, "cwd": os.getcwd()})
    subprocess.run([sys.executable, REGISTRY_HOOK], input=payload, text=True, check=True)


def test_nothing_to_close_refuses():
    print("test: neither a tab nor a headless worker -> exit 1, nothing killed")
    result = subprocess.run([sys.executable, END_SESSION], env=scrubbed_env(),
                            capture_output=True, text=True)
    check("exit code 1", result.returncode == 1, f"got {result.returncode}")
    check("explains nothing to close", "nothing to close" in result.stdout, result.stdout)


def test_non_ancestor_pid_refuses():
    print("test: non-ancestor CLAUDE_HOST_PID -> refuses to kill")
    victim = subprocess.Popen(["powershell", "-NoProfile", "-Command", "Start-Sleep -Seconds 30"])
    try:
        result = subprocess.run(
            [sys.executable, END_SESSION],
            env=scrubbed_env(CLAUDE_HOST_PID=str(victim.pid),
                             CLAUDE_CODE_SESSION_ID="test-non-ancestor"),
            capture_output=True, text=True)
        check("exit code 1", result.returncode == 1, f"got {result.returncode}")
        check("explains refusal", "not an ancestor" in result.stdout, result.stdout)
        check("victim still alive", victim.poll() is None)
    finally:
        victim.kill()


def test_self_close_fires_session_end_then_kills():
    print("test: tab self-close -> SessionEnd fired (registry entry removed), host tree dead")
    session_id = f"test-end-session-{uuid.uuid4()}"
    fire_event("SessionStart", session_id)
    check("registry seeded", registry_has(session_id))
    try:
        host = subprocess.Popen(
            ["powershell", "-NoProfile", "-Command",
             f"$env:CLAUDE_HOST_PID = $PID; "
             f"$env:CLAUDE_CODE_SESSION_ID = '{session_id}'; "
             f"python '{END_SESSION}'; "
             "Start-Sleep -Seconds 30"],
            env=scrubbed_env())
        deadline = time.time() + 20
        while time.time() < deadline and host.poll() is None:
            time.sleep(0.5)
        check("host process tree killed (did not reach its 30s sleep)", host.poll() is not None)
        check("registry entry removed by SessionEnd hook", not registry_has(session_id))
    finally:
        if registry_has(session_id):
            fire_event("SessionEnd", session_id)


def _run_main_headless(ancestor, session_id="6997ef2f-1111-2222-3333-444455556666",
                       claude_pid="4242", host_pid=None, background=True, pause=False,
                       blocker=None, rm_returncode=0, rm_output=""):
    """Call end_session.main() in-process, with the background check, the ancestor check, the
    SessionEnd firing, the removal guards and every subprocess call stubbed. `blocker` is what the
    guards report (None = safe to remove); `rm_returncode`/`rm_output` are what `claude rm` answers.
    Returns (rc, fired_session_ids, subprocess_argvs)."""
    fired, calls = [], []
    real_run = end_session.subprocess.run
    real_fire = end_session.fire_session_end
    real_anc = end_session.pid_is_ancestor
    real_bg = end_session.is_background_session
    real_blocker = end_session.removal_blocker

    def fake_run(argv, **kw):
        calls.append(argv)
        if argv[:2] == ["claude", "rm"]:
            return types.SimpleNamespace(returncode=rm_returncode, stdout=rm_output, stderr="")
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    end_session.subprocess.run = fake_run
    end_session.fire_session_end = lambda sid: fired.append(sid)
    end_session.pid_is_ancestor = lambda pid, label: ancestor
    end_session.is_background_session = lambda env=None: background
    end_session.removal_blocker = lambda sid, p: "--pause was passed" if p else blocker
    saved = {k: os.environ.get(k) for k in ("CLAUDE_HOST_PID", "CLAUDE_PID", "CLAUDE_CODE_SESSION_ID")}
    os.environ.pop("CLAUDE_HOST_PID", None)
    if host_pid is not None:
        os.environ["CLAUDE_HOST_PID"] = host_pid
    os.environ.pop("CLAUDE_PID", None)
    if claude_pid is not None:
        os.environ["CLAUDE_PID"] = claude_pid
    os.environ["CLAUDE_CODE_SESSION_ID"] = session_id
    try:
        rc = end_session.main(["--pause"] if pause else [])
    finally:
        end_session.removal_blocker = real_blocker
        end_session.subprocess.run = real_run
        end_session.fire_session_end = real_fire
        end_session.pid_is_ancestor = real_anc
        end_session.is_background_session = real_bg
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    return rc, fired, calls


def test_headless_branch_fires_then_removes():
    print("test: headless self-close -> SessionEnd fired, `claude rm <short id>`, no stop, no taskkill")
    rc, fired, calls = _run_main_headless(ancestor=True)
    check("exit code 0", rc == 0, f"got {rc}")
    check("fired SessionEnd with the full session id", fired == ["6997ef2f-1111-2222-3333-444455556666"], fired)
    check("removed its own session by short id", ["claude", "rm", "6997ef2f"] in calls, calls)
    check("did not stop it", not any(argv[:2] == ["claude", "stop"] for argv in calls), calls)
    check("never taskkilled (headless closes via claude rm)",
          not any(argv and argv[0] == "taskkill" for argv in calls), calls)


def test_pause_stops_instead_of_removing():
    print("test: --pause -> SessionEnd fired, `claude stop`, never `claude rm`")
    rc, fired, calls = _run_main_headless(ancestor=True, pause=True)
    check("exit code 0", rc == 0, f"got {rc}")
    check("fired SessionEnd", fired == ["6997ef2f-1111-2222-3333-444455556666"], fired)
    check("stopped by short id", ["claude", "stop", "6997ef2f"] in calls, calls)
    check("never removed", not any(argv[:2] == ["claude", "rm"] for argv in calls), calls)


def test_guard_blocker_falls_back_to_stop():
    print("test: a removal guard fires (dirty or shared worktree) -> stop, no rm")
    rc, fired, calls = _run_main_headless(ancestor=True, blocker="its worktree has uncommitted files")
    check("exit code 0", rc == 0, f"got {rc}")
    check("stopped by short id", ["claude", "stop", "6997ef2f"] in calls, calls)
    check("never removed", not any(argv[:2] == ["claude", "rm"] for argv in calls), calls)


def test_rm_refusal_falls_back_to_stop():
    print("test: `claude rm` refuses (unpushed commits) -> falls back to `claude stop`")
    rc, fired, calls = _run_main_headless(ancestor=True, rm_returncode=1,
                                          rm_output="refusing: 2 unpushed commits")
    check("exit code 0", rc == 0, f"got {rc}")
    check("tried rm first", ["claude", "rm", "6997ef2f"] in calls, calls)
    check("then stopped by short id", ["claude", "stop", "6997ef2f"] in calls, calls)


def _blocker_with(linked, porcelain, agents, pause=False, asked=None):
    """Run the real removal_blocker with git and the session listing stubbed. `asked`, when given,
    collects the account each listing was for."""
    real_git, real_linked, real_list = end_session._git, end_session.in_linked_worktree, end_session.list_agents
    end_session._git = lambda args: porcelain
    end_session.in_linked_worktree = lambda: linked

    def list_agents(config_dir):
        if asked is not None:
            asked.append(config_dir)
        return agents
    end_session.list_agents = list_agents
    try:
        return end_session.removal_blocker("6997ef2f-1111", pause)
    finally:
        end_session._git, end_session.in_linked_worktree = real_git, real_linked
        end_session.list_agents = real_list


def test_removal_blocker_rules():
    print("test: removal_blocker - pause, dirty worktree, shared cwd, clean worktree, main checkout")
    here = os.getcwd()
    peer = [{"sessionId": "other-1", "cwd": here}]
    me_only = [{"sessionId": "6997ef2f-1111", "cwd": here}]
    check("pause blocks", "--pause" in (_blocker_with(True, "", [], pause=True) or ""))
    check("dirty linked worktree blocks", "uncommitted" in (_blocker_with(True, "?? x", me_only) or ""))
    check("shared linked worktree blocks", "another live session" in (_blocker_with(True, "", peer) or ""))
    check("clean unshared linked worktree is removable", _blocker_with(True, "", me_only) is None)
    check("main checkout ignores dirt and peers (rm deletes no worktree there)",
          _blocker_with(False, "?? x", peer) is None)
    check("an unreadable listing doesn't block", _blocker_with(True, "", None) is None)
    saved, asked = os.environ.get("CLAUDE_CONFIG_DIR"), []
    os.environ["CLAUDE_CONFIG_DIR"] = "C:/x/.claude-backup"
    try:
        _blocker_with(True, "", me_only, asked=asked)
    finally:
        if saved is None:
            del os.environ["CLAUDE_CONFIG_DIR"]
        else:
            os.environ["CLAUDE_CONFIG_DIR"] = saved
    check("the listing is for this session's own account", asked == ["C:/x/.claude-backup"], asked)


def test_rm_failure_is_not_silent():
    print("test: a refused `claude rm` prints its reason before falling back")
    import io
    import contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        _run_main_headless(ancestor=True, rm_returncode=1, rm_output="refusing: 2 unpushed commits")
    check("reason shown", "refusing: 2 unpushed commits" in buf.getvalue() and "refused" in buf.getvalue(),
          buf.getvalue())


def test_headless_non_ancestor_refuses():
    print("test: headless CLAUDE_PID not an ancestor -> refuses, no fire, no stop")
    rc, fired, calls = _run_main_headless(ancestor=False)
    check("exit code 1", rc == 1, f"got {rc}")
    check("did not fire SessionEnd", fired == [], fired)
    check("did not stop anything", calls == [], calls)


def test_background_with_host_pid_stops_not_kills():
    print("test: background session carrying an inherited CLAUDE_HOST_PID -> `claude rm`, never taskkill")
    rc, fired, calls = _run_main_headless(ancestor=True, host_pid="31337", background=True)
    check("exit code 0", rc == 0, f"got {rc}")
    check("fired SessionEnd", fired == ["6997ef2f-1111-2222-3333-444455556666"], fired)
    check("removed its own session by short id", ["claude", "rm", "6997ef2f"] in calls, calls)
    check("never taskkilled the inherited host pid",
          not any(argv and argv[0] == "taskkill" for argv in calls), calls)


def test_background_without_claude_pid_still_stops():
    print("test: background session with no CLAUDE_PID -> skips the ancestor check, still `claude rm`")
    rc, fired, calls = _run_main_headless(ancestor=False, claude_pid=None, background=True)
    check("exit code 0", rc == 0, f"got {rc}")
    check("removed by short id", ["claude", "rm", "6997ef2f"] in calls, calls)


def test_terminal_session_takes_tab_branch():
    print("test: not background, numeric CLAUDE_HOST_PID -> tab branch (taskkill the host), no claude stop")
    rc, fired, calls = _run_main_headless(ancestor=True, host_pid="31337", background=False)
    check("exit code 0", rc == 0, f"got {rc}")
    check("fired SessionEnd", fired == ["6997ef2f-1111-2222-3333-444455556666"], fired)
    check("killed the host tree", ["taskkill", "/PID", "31337", "/T", "/F"] in calls, calls)
    check("did not claude stop or rm", not any(argv[:1] == ["claude"] for argv in calls), calls)


def test_headless_fallback_without_job_state():
    print("test: not background, no host pid, CLAUDE_PID + session id -> `claude rm` fallback")
    rc, fired, calls = _run_main_headless(ancestor=True, background=False)
    check("exit code 0", rc == 0, f"got {rc}")
    check("removed by short id", ["claude", "rm", "6997ef2f"] in calls, calls)


def test_resolver_forwards():
    print("test: drainer close-session.py resolves and forwards to end-session.py")
    # Forwards to the NEWEST INSTALLED end-session.py, which may predate this branch, so assert only the
    # forwarding contract (a refusal exit and end-session's own output), not a version-specific message.
    result = subprocess.run([sys.executable, CLOSE_SESSION], env=scrubbed_env(),
                            capture_output=True, text=True)
    check("exit code 1 (forwarded refusal)", result.returncode == 1, f"got {result.returncode}")
    check("end-session output came through", "end-session:" in result.stdout,
          result.stdout + result.stderr)


def test_resolver_forwards_pause():
    print("test: drainer close-session.py forwards --pause (no argparse rejection, exit 1 not 2)")
    result = subprocess.run([sys.executable, CLOSE_SESSION, "--pause"], env=scrubbed_env(),
                            capture_output=True, text=True)
    check("exit code 1 (nothing to close, flag accepted)", result.returncode == 1,
          f"got {result.returncode}: {result.stderr}")


if __name__ == "__main__":
    test_resolver_forwards_pause()
    test_nothing_to_close_refuses()
    test_non_ancestor_pid_refuses()
    test_self_close_fires_session_end_then_kills()
    test_headless_branch_fires_then_removes()
    test_pause_stops_instead_of_removing()
    test_guard_blocker_falls_back_to_stop()
    test_rm_refusal_falls_back_to_stop()
    test_removal_blocker_rules()
    test_rm_failure_is_not_silent()
    test_headless_non_ancestor_refuses()
    test_background_with_host_pid_stops_not_kills()
    test_background_without_claude_pid_still_stops()
    test_terminal_session_takes_tab_branch()
    test_headless_fallback_without_job_state()
    test_resolver_forwards()
    print()
    if failures:
        print(f"{len(failures)} FAILED: {failures}")
        sys.exit(1)
    print("all tests passed")
