"""SessionStart and SessionEnd hook: keeps each session's entry in the live-session registry.

hooks.json gives the SessionStart run no `timeout`, so Claude Code's 600-second default applies. On a busy
computer, starting Python alone can take longer than 10 seconds, and a run cancelled before it writes leaves
the session unregistered. The run stays synchronous so a session can't end before its entry is written, which
would leave the entry of a closed session behind.
"""
import json
import os
import sys
import datetime

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "skills", "resume-sessions", "scripts"))
from bg_session import is_background_session, records_lock, remember_account, update_record  # noqa: E402

REGISTRY_DIR = os.path.expanduser("~/.claude/session-mgr")
REGISTRY_PATH = os.path.join(REGISTRY_DIR, "live-sessions.json")


def load_registry():
    if not os.path.exists(REGISTRY_PATH):
        return {}
    try:
        with open(REGISTRY_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return {}


def update_registry(mutate):
    """Apply `mutate` to the registry under session-mgr's records lock, so sessions starting and ending
    together, and launchers writing beside them, never lose each other's entry. Raises when the
    registry can't be written, since a session missing from it is invisible to find-orphans."""
    if not update_record(REGISTRY_PATH, mutate):
        raise OSError(f"could not write {REGISTRY_PATH}")


def find_claude_ancestor_pid():
    """Walk this hook process's own ancestry to find the claude.exe PID that launched it.
    A bare `claude` launch (no --resume/--session-id) exposes its session id neither on its
    command line nor - confirmed empirically - in its own process environment (Claude Code
    only passes CLAUDE_CODE_SESSION_ID to the child processes it spawns, e.g. this hook and
    the Bash tool, never setting it on itself). Recording the launching PID directly lets
    find-orphans.py confirm such a session is still alive by PID liveness instead, sidestepping
    that gap entirely. None if psutil is unavailable or no claude.exe ancestor is found."""
    try:
        import psutil
    except ImportError:
        return None
    try:
        proc = psutil.Process(os.getpid())
        while proc is not None:
            proc = proc.parent()
            if proc is not None and (proc.name() or "").lower() == "claude.exe":
                return proc.pid
    except psutil.Error:
        pass
    return None


def main():
    payload = json.load(sys.stdin)
    event = payload.get("hook_event_name")
    session_id = payload.get("session_id")
    cwd = payload.get("cwd")

    if not session_id:
        return

    if event == "SessionStart":
        pid = find_claude_ancestor_pid()
        # CLAUDE_HOST_PID is set by the PowerShell profile for a session Russell starts by hand in
        # a terminal tab. Recording it marks which registry entries are real user tabs: the ones a
        # resume should bring back after an abrupt close, as opposed to runs that should stay
        # closed. A background (`claude --bg`) session records None whatever its env holds - the
        # background service, when started from a profile-loaded PowerShell, passes that terminal's
        # host pid on to every session it runs, and keeping it would leave a stale entry behind.
        host_pid = None if is_background_session() else os.environ.get("CLAUDE_HOST_PID") or None

        def add(registry):
            registry[session_id] = {
                "cwd": cwd,
                "started_at": datetime.datetime.now().astimezone().isoformat(),
                "pid": pid,
                "host_pid": host_pid,
            }
        # One hold of the records lock covers both writes, so the hook waits on it at most once.
        with records_lock():
            update_registry(add)
            # Every session, on every account, runs this hook - so recording its account here is how
            # the launcher and crash detection learn which accounts to read sessions from.
            remember_account(os.environ.get("CLAUDE_CONFIG_DIR"))
    elif event == "SessionEnd":
        # How a session ends decides whether it stays resumable. A deliberate end - /exit, /clear,
        # logout, or the plugin's own self_close primitive (end-session.py) - deregisters the
        # session, so it is done. A tab closed abruptly with the window/tab X instead reports
        # reason "other"; for a real user tab (one carrying a host_pid) the entry is LEFT in place
        # so find-orphans resumes it - the user parked the tab and wants it back. A reason-"other"
        # end with no host_pid is a background/ephemeral session and deregisters like any deliberate
        # close, so those are never resurrected.
        reason = payload.get("reason")

        def resolve(registry):
            entry = registry.get(session_id)
            if reason == "other" and entry and entry.get("host_pid"):
                return  # abrupt close of a real tab - keep it as a resumable orphan
            registry.pop(session_id, None)
        update_registry(resolve)


if __name__ == "__main__":
    main()
