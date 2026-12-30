"""Resume a session that is paused on another computer, through a OneDrive folder both computers sync.

A resume command names the computer its session is on (`ensure-session.py --home`). Run anywhere else, it leaves
a request here (`leave`), and that computer's next find-orphans.py scan starts `deliver`, which runs the same
command there. A request stays in the folder until its resume succeeds or it is KEPT_FOR old, so one that failed,
or whose delivery was cut off, is tried again on a later scan.

    python resume_requests.py        deliver every request for this computer now
"""
import glob
import importlib.util
import json
import os
import sys
import tempfile
import time

import bg_session
from background_process import spawn_background

SHARED = os.path.expanduser("~/OneDrive/Claude")
FOLDER = os.path.join(SHARED, "session-resumes")
LOCK_PATH = os.path.expanduser("~/.claude/session-mgr/resume-requests.lock")
FAILED = ".failed"           # ends the name of a request whose resume has failed
KEPT_FOR = 30 * 24 * 3600    # seconds


def this_computer():
    return os.environ.get("COMPUTERNAME", "").lower()


def is_elsewhere(home):
    return bool(home) and home.lower() != this_computer()


def can_reach():
    """Whether this computer has the shared folder."""
    return os.path.isdir(SHARED)


def leave(home, session, args, report_file=None):
    """Ask the computer `home` to run ensure-session.py with `args`, which resume `session`, adding the text of
    `report_file`. Raises OSError when the report can't be read or the request can't be written."""
    report = None
    if report_file:
        with open(report_file, encoding="utf-8") as f:
            report = f.read()
    if not can_reach():
        raise FileNotFoundError(f"{SHARED} is not on this computer")
    os.makedirs(FOLDER, exist_ok=True)
    path = os.path.join(FOLDER, f"{home.lower()}.{session}.{time.time_ns()}.json")
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"args": args, "report": report}, f, indent=2)
    os.replace(path + ".tmp", path)


def _name_part(path, part):
    """Part 1 of a request's name is its session, and part 2 the time it was left."""
    return os.path.basename(path).split(".")[part]


def _read(path):
    """The request at `path`, or None when it can't be read, as while it is still syncing."""
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def pending():
    """The requests for this computer, oldest first."""
    mine = os.path.join(FOLDER, f"{glob.escape(this_computer())}.*.json")
    return sorted(glob.glob(mine) + glob.glob(mine + FAILED), key=lambda path: _name_part(path, 2))


def answered():
    """The sessions here with an answer still to be delivered, less those whose resume has failed."""
    return {bg_session.latest_session(_name_part(path, 1)) for path in pending()
            if path.endswith(".json") and _read(path)}


def start_delivery():
    """Deliver in a process of its own when anything is pending: a resume can outlast the caller's time limit."""
    if pending():
        # python.exe, since each console program a pythonw process starts opens a window of its own.
        spawn_background([os.path.join(os.path.dirname(sys.executable), "python.exe"), os.path.abspath(__file__)])


def _resume(request):
    """Run the request's resume. True when it succeeded."""
    args = list(request["args"])
    spec = importlib.util.spec_from_file_location(
        "ensure_session_cli", os.path.join(os.path.dirname(os.path.abspath(__file__)), "ensure-session.py"))
    ensure_session = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ensure_session)
    with tempfile.TemporaryDirectory() as folder:
        if request["report"] is not None:
            args += ["--report-file", os.path.join(folder, "report.md")]
            with open(args[-1], "w", encoding="utf-8") as f:
                f.write(request["report"])
        try:
            return ensure_session.main(args) == 0
        except (Exception, SystemExit):  # argparse exits on a flag this version doesn't know
            return False


def _remove(path):
    for _ in range(20):  # OneDrive can hold the file open, and a request left behind would run again
        try:
            os.remove(path)
            return
        except FileNotFoundError:
            return
        except OSError:
            time.sleep(0.5)


def deliver():
    """Run every pending request, unless another delivery is at it. A session with several gets one now and each
    other on a later scan, because a session that has just started can't take a message yet."""
    lock = bg_session.lock_file(LOCK_PATH)
    if not lock:
        return
    os.environ.pop("CLAUDE_CODE_SESSION_ID", None)  # the scan can run inside a session, which isn't the one that answers
    resumed = set()
    try:
        for path in pending():
            if time.time() - int(_name_part(path, 2)) / 1e9 > KEPT_FOR:
                _remove(path)
                continue
            session, request = _name_part(path, 1), _read(path)
            if session in resumed or not request:
                continue
            resumed.add(session)
            if _resume(request):
                _remove(path)
            elif path.endswith(".json"):
                os.rename(path, path + FAILED)
    finally:
        bg_session.unlock_file(lock)


if __name__ == "__main__":
    if sys.stdout:  # None under pythonw with no redirected handles
        sys.stdout.reconfigure(errors="replace")  # a session title can hold characters the console can't encode
    deliver()
