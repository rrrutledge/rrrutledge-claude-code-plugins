"""End this Claude Code session the way a clean exit would, then close it for good.

A session that force-kills its own host process (`taskkill /T /F`) dies before
Claude Code can fire the SessionEnd hook event, so anything wired to that event
never runs. In particular the live-session registry (hooks/session_registry.py)
keeps the session listed as open, and resume-sessions later resurrects a tab
that closed itself on purpose - and every resurrection re-registers it, so the
stale entry comes back forever.

This script is the correct self-close primitive. It fires this plugin's
SessionEnd hooks exactly as the harness would - the same commands from
hooks/hooks.json, the same JSON payload on stdin - rather than presuming what
the event does, and only then tears the session down.

There are two kinds of session to close, and the first question is always
"is this a background session?" (bg_session.is_background_session):

    Background session - a `claude --bg` session run by the background
        service, with no hosting tab. Force-killing its own claude process
        does not close it: the service respawns it under a new pid. Its clean
        close is `claude rm <short id>`, which ends the session and removes it
        from Agent View along with its job dir and worktree, keeping the
        transcript resumable. It runs in a process that outlives the session
        (`--remove`, below). It falls back to `claude stop <short id>` when
        `removal_blocker` names a reason (--pause, uncommitted or untracked
        files, or another live session in the same directory), or when
        `claude rm` refuses for any reason other than commits a merged PR
        already holds. This holds even when CLAUDE_HOST_PID is set: a
        service started from a profile-loaded PowerShell passes that
        terminal's host pid on to every background session, and killing it
        would take down an unrelated terminal.
    Terminal session (not background, numeric CLAUDE_HOST_PID) - a session
        Russell started by hand in a PowerShell tab. Its close is the
        force-kill of that hosting process tree.

A session that is not background and has no host pid, but does carry
CLAUDE_PID and a session id, also closes as a
background session (the `claude rm` close above, with the same stop fallback), so a
background session whose job state can't be read still closes cleanly.

Usage, from inside the session that wants to close (via the Bash tool):

    python "<this file>" [--pause]

Pass --pause when the session will be resumed later (a coordinator waiting on workers, a
resume-on-completion): it keeps the session's worktree.

`--remove <short id>` is how this script starts itself outside the session to finish a removal
(bg_session.remove_session says why). A worktree that is still there afterwards gets a line in
CLOSE_LOG saying why, since the session that would have read it is gone.

Everything needed comes from the session's own environment:

    CLAUDE_CODE_SESSION_ID - set by Claude Code for its child processes
    CLAUDE_JOB_DIR         - a background session's job dir, whose
                             state.json marks it as background
    CLAUDE_HOST_PID        - the tab's hosting PID, set by the user's
                             PowerShell profile when the tab launched
    CLAUDE_PID             - the session's own claude process pid, set by
                             Claude Code for its child processes
    CLAUDE_CONFIG_DIR      - the session's account, whose sessions the
                             shared-directory check lists (unset for main)

If it is none of these, the exit code is 1: nothing is killed, the session
keeps running, and the real SessionEnd fires whenever it actually ends.
"""
import argparse
import datetime
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from background_process import spawn_background  # noqa: E402
from bg_session import (find_job, is_background_session, list_agents, record_pause, record_resume,  # noqa: E402
                        remove_session, session_worktree, stop_session)

PLUGIN_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                           "..", "..", ".."))
HOOKS_JSON = os.path.join(PLUGIN_ROOT, "hooks", "hooks.json")
DEFAULT_HOOK_TIMEOUT = 10
CLOSE_LOG = os.path.expanduser("~/.claude/session-mgr/close.log")


def pid_is_ancestor(pid, label):
    """The only session this script may close is its own - the same self-target
    rule safe-compounds proves for a literal `taskkill /PID`. Walk our own
    ancestry to confirm the claimed pid (the tab host, or the worker's own claude
    process) is really upstream of us, so a stale or hand-set CLAUDE_HOST_PID /
    CLAUDE_PID can never take down an unrelated session. `label` names which pid
    for the refusal message."""
    try:
        import psutil
    except ImportError:
        print(f"end-session: psutil unavailable - cannot verify the {label} PID is "
              "this session's own ancestor; refusing to close. Close it manually.")
        return False
    try:
        proc = psutil.Process(os.getpid())
        while proc is not None:
            if proc.pid == pid:
                return True
            proc = proc.parent()
    except psutil.Error:
        pass
    return False


def fire_session_end(session_id):
    """Run every SessionEnd hook command from this plugin's hooks.json with the
    payload the harness itself would send."""
    try:
        with open(HOOKS_JSON, encoding="utf-8") as f:
            hooks_config = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        print(f"end-session: could not read {HOOKS_JSON} ({e}); no hooks fired.")
        return

    payload = json.dumps({
        "hook_event_name": "SessionEnd",
        "session_id": session_id,
        "cwd": os.getcwd(),
        "reason": "self_close",
    })

    for matcher_group in hooks_config.get("hooks", {}).get("SessionEnd", []):
        for hook in matcher_group.get("hooks", []):
            if hook.get("type") != "command":
                continue
            command = hook["command"].replace("${CLAUDE_PLUGIN_ROOT}", PLUGIN_ROOT)
            timeout = hook.get("timeout", DEFAULT_HOOK_TIMEOUT)
            try:
                subprocess.run(command, shell=True, input=payload, text=True,
                               timeout=timeout, check=False)
                print(f"end-session: fired SessionEnd hook: {command}")
            except (OSError, subprocess.TimeoutExpired) as e:
                print(f"end-session: SessionEnd hook failed ({e}): {command}")


def _git(args):
    """Stdout of a git call in the current directory, or None when git fails."""
    try:
        res = subprocess.run(["git"] + args, capture_output=True, text=True, check=False)
    except OSError:
        return None
    return res.stdout.strip() if res.returncode == 0 else None


def _norm(path):
    return os.path.normcase(os.path.abspath(path))


def other_live_session_in(folder, session_id):
    """True when another live session on this session's account is working in `folder`."""
    agents = list_agents(os.environ.get("CLAUDE_CONFIG_DIR")) or []
    here = _norm(folder)
    return any(isinstance(a, dict) and a.get("sessionId") != session_id
               and a.get("cwd") and _norm(a["cwd"]) == here for a in agents)


def removal_blocker(session_id, pause):
    """Why this close must stop the session instead of removing it, or None when removal is safe.
    `claude rm` deletes the session's worktree, ignored .tmp/ files included, so a session that will
    be resumed, or whose worktree holds unsaved or shared work, is only stopped."""
    if pause:
        return "--pause was passed (the session will be resumed)"
    worktree = session_worktree(find_job(session_id.split("-", 1)[0])[1] or {})
    if worktree:
        status = _git(["-C", worktree, "status", "--porcelain"])
        if status is None:
            return "git could not read its worktree's status"
        if status:
            return "its worktree has uncommitted or untracked files"
        if other_live_session_in(worktree, session_id):
            return "another live session is working in the same directory"
    return None


def stop_own_bg_session(session_id, pause=False):
    """Close a headless `claude --bg` worker by asking the background service to
    end this session. Force-killing the worker's own claude process only makes
    the service respawn it under a new pid, so the service's own commands are the
    clean teardown. By default that is `claude rm`: it drops the session from the
    list (`claude agents`) and deletes its job dir and worktree, keeping the
    transcript, so `claude --resume <guid>` still works. `claude stop` leaves the
    session in Agent View as Stopped, and is the fallback when `removal_blocker`
    names a reason; bg_session.remove_session handles a refusal by `claude rm`. The handle
    both take is the short id: the session guid's first hyphen-delimited segment
    (its 8-hex prefix); the full guid is rejected. The removal works from the home
    folder, since Windows won't delete a folder a process is working in."""
    short_id = session_id.split("-", 1)[0]
    blocker = removal_blocker(session_id, pause)
    if blocker is None:
        spawn_background([sys.executable, os.path.abspath(__file__), "--remove", short_id],
                         cwd=os.path.expanduser("~"))
        print(f"end-session: removing headless background session {short_id}; it ends in a moment, "
              f"so end your turn now. If its worktree has to stay, {CLOSE_LOG} says why.")
        return 0
    print(f"end-session: stopping (not removing) headless background session {short_id}: {blocker}.")
    error = stop_session(short_id, os.environ.get("CLAUDE_CONFIG_DIR"))
    if error:
        print(f"end-session: `claude stop` failed, so the session is still running: {error}")
    return 1 if error else 0


def finish_removal(short_id):
    """Remove the closed session from outside it, and log why when its worktree is still there."""
    reason = remove_session(short_id)
    if reason:
        when = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        with open(CLOSE_LOG, "a", encoding="utf-8") as f:
            f.write(f"{when} {short_id} {' '.join(reason.split())}\n")
    return 0


def close_headless(session_id, claude_pid, pause=False):
    """Deregister and end a background session. When CLAUDE_PID is known, the
    same self-target guard as the tab path, pointed at the session's own claude
    process, first confirms we are really running inside it."""
    if claude_pid and claude_pid.isdigit() and not pid_is_ancestor(int(claude_pid), "worker"):
        print(f"end-session: PID {claude_pid} is not an ancestor of this process - "
              "refusing to stop the session. Close it manually.")
        return 1
    fire_session_end(session_id)
    if pause:
        _record_pause(session_id)
    else:
        record_resume(session_id)  # closed for good: a pause it was resumed from by hand no longer holds
    return stop_own_bg_session(session_id, pause)


def _record_pause(session_id):
    """Record the paused close (bg_session.record_pause), named and placed from the session's own job
    record, so other sessions can tell it apart from a finished one that also stopped."""
    state = {}
    job_dir = os.environ.get("CLAUDE_JOB_DIR")
    if job_dir:
        try:
            with open(os.path.join(job_dir, "state.json"), encoding="utf-8") as f:
                state = json.load(f)
        except (OSError, ValueError):
            pass
    state = state if isinstance(state, dict) else {}
    record_pause(session_id, state.get("name"), state.get("cwd") or os.getcwd())


def main(argv=None):
    ap = argparse.ArgumentParser(description="Close this Claude Code session.")
    ap.add_argument("--pause", action="store_true",
                    help="stop a background session instead of removing it, keeping its worktree "
                         "for a later resume")
    ap.add_argument("--remove", metavar="SHORT_ID", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args.remove:
        return finish_removal(args.remove)
    pause = args.pause
    session_id = os.environ.get("CLAUDE_CODE_SESSION_ID")
    claude_pid = os.environ.get("CLAUDE_PID")

    if is_background_session():
        # Background session: `claude rm` (or `claude stop`), whatever CLAUDE_HOST_PID says - a
        # host pid here was inherited from the terminal that started the background service.
        if not session_id:
            print("end-session: background session, but CLAUDE_CODE_SESSION_ID is unset - "
                  "no short id to close it by. Close it manually.")
            return 1
        return close_headless(session_id, claude_pid, pause)

    host_pid = os.environ.get("CLAUDE_HOST_PID")
    if host_pid and host_pid.isdigit():
        # Terminal session: close by force-killing the hosting PowerShell process tree.
        if not pid_is_ancestor(int(host_pid), "host"):
            print(f"end-session: PID {host_pid} is not an ancestor of this process - "
                  "refusing to kill it. Close the tab manually.")
            return 1
        if session_id:
            fire_session_end(session_id)
        else:
            print("end-session: CLAUDE_CODE_SESSION_ID is unset - killing the tab "
                  "without firing SessionEnd (nothing to deregister it by).")
        print(f"end-session: killing host process tree (PID {host_pid}).")
        subprocess.run(["taskkill", "/PID", host_pid, "/T", "/F"], check=False)
        return 0

    if claude_pid and claude_pid.isdigit() and session_id:
        # No job state and no hosting tab, but a claude pid and session id: close it as
        # a background session (`claude rm`, or `claude stop` when removal is blocked) rather than
        # a process kill.
        return close_headless(session_id, claude_pid, pause)

    print("end-session: not a background session, and neither CLAUDE_HOST_PID (a tab) nor "
          "CLAUDE_PID plus a session id is set - nothing to close. Stop normally instead; "
          "SessionEnd will fire on the real exit.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
