"""Resume a session that is paused on another computer, over SSH.

A resume command made for a peer on another computer names the paused session's own computer, its home
(`ensure-session.py --home`). Run where the session isn't, it saves a request on that disk (`leave`) and a process of
the request's own sends it (`deliver`): at once, then every RETRY_EVERY until the home computer says the resume
succeeded. A find-orphans.py scan starts that process again after a restart. A request is never dropped, since the
paused session has no other way to get its answer; deleting its file withdraws it.

On the home computer, `receive` moves the request from the SSH login into the signed-in desktop, where `run` resumes
the session. The sender can miss the answer to a request that went through and send it again, so `run` remembers the
ones that succeeded and answers a repeat with success.

    python resume_requests.py deliver FILE  send the request saved in FILE until it gets through
    python resume_requests.py receive       run the request on stdin in this computer's desktop
    python resume_requests.py run FILE      run the request in FILE here

desktop_launch is imported where it is used, because it needs psutil and every session launch imports this file.
"""
import contextlib
import datetime
import glob
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bg_session  # noqa: E402
from background_process import spawn_background  # noqa: E402
from bounded_process import NO_WINDOW, run_subprocess_bounded  # noqa: E402
from other_computer import run_there  # noqa: E402

FOLDER = os.path.expanduser("~/.claude/session-mgr/resume-requests")
RUN_LOCK = os.path.join(FOLDER, "run.lock")
DONE_PATH = os.path.expanduser("~/.claude/session-mgr/resume-requests-done.json")  # request id -> when it succeeded
DONE_KEPT = datetime.timedelta(days=30)
RETRY_EVERY = 300     # seconds
SEND_TIMEOUT = 300    # seconds: the desktop's launch task can take 90 to answer, and a resume a minute or two
# session-mgr's scripts in the marketplace checkout, at one path on every computer. Relative, as run_there reads it.
MARKETPLACE_SCRIPTS = ".claude/plugins/marketplaces/rrrutledge-claude-code-plugins/plugins/session-mgr/skills/resume-sessions/scripts"
RECEIVER = MARKETPLACE_SCRIPTS + "/resume_requests.py"


class NotReachable(Exception):
    """Another computer couldn't resume a session here. The text says what is missing."""


def this_computer():
    """This computer's short Tailscale name, once everything that a resume from another computer needs here is in place.
    Raises NotReachable otherwise. The other computer's ~/.ssh/config entry for this one goes under that short name, with
    an IdentityFile when the other computer's key isn't a default one. Whether this computer accepts that key can't be
    seen here."""
    import desktop_launch
    tailscale = shutil.which("tailscale") or r"C:\Program Files\Tailscale\tailscale.exe"
    try:
        status = json.loads(run_subprocess_bounded([tailscale, "status", "--json"], 15, creationflags=NO_WINDOW).stdout)
        name = status["Self"]["DNSName"].rstrip(".") if status["BackendState"] == "Running" else ""
    except (OSError, ValueError, KeyError, TypeError):
        name = ""
    if not name:
        raise NotReachable("Tailscale isn't running here")
    try:
        with socket.create_connection((name, 22), timeout=10) as conn:
            answers = conn.recv(4) == b"SSH-"
    except OSError:
        answers = False
    if not answers:
        raise NotReachable(f"no SSH server answers on {name}")
    if not desktop_launch.installed():
        raise NotReachable(f"the {desktop_launch.TASK} task isn't installed here (desktop_launch.py install)")
    return name.split(".")[0]


def leave(home, python, session, args, report):
    """Save the request that the computer `home` run ensure-session.py with `args`, which resume `session`, adding the
    text `report` when there is one, and start sending it. `python` is the Python there. Raises OSError when the
    request can't be saved."""
    request_id = f"{time.time_ns()}-{uuid.uuid4().hex[:8]}"
    os.makedirs(FOLDER, exist_ok=True)
    path = os.path.join(FOLDER, request_id + ".json")
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"id": request_id, "home": home, "python": python, "session": session, "args": args,
                   "report": report}, f, indent=2)
    os.replace(path + ".tmp", path)
    with contextlib.suppress(OSError):  # the next find-orphans.py scan starts it
        start_delivery()


def pending():
    """The files of the requests saved here."""
    return glob.glob(os.path.join(glob.escape(FOLDER), "*.json"))


def start_delivery():
    """Start sending each pending request, in a process of its own since that can outlast the caller. The process of
    one already being sent ends at once."""
    for path in pending():
        # python.exe, since each console program a pythonw process starts opens a window of its own. In the home
        # folder, since a process holds the folder it runs in, and the caller's may be a worktree about to go.
        spawn_background([os.path.join(os.path.dirname(sys.executable), "python.exe"), os.path.abspath(__file__), "deliver", path],
                         cwd=os.path.expanduser("~"))


def deliver(path):
    """Send the request in the file `path` until it gets through, unless another process is at it."""
    lock = bg_session.lock_file(path + ".lock")
    if not lock:
        return
    try:
        while not _send(path):
            time.sleep(RETRY_EVERY)
    finally:
        bg_session.unlock_file(lock)
    with contextlib.suppress(OSError):
        os.remove(path + ".lock")


def _send(path):
    """Send the request once. True when nothing is left to send: it got through, or its file is gone."""
    try:
        with open(path, encoding="utf-8") as f:
            request = json.load(f)
        res = run_there(request["home"], [request["python"], RECEIVER, "receive"], json.dumps(request), SEND_TIMEOUT)
        if res.returncode == 0:
            os.remove(path)
        return res.returncode == 0
    except FileNotFoundError:
        return not os.path.exists(path)  # when it is still there, ssh is what's missing
    except (OSError, ValueError, KeyError):
        return False


def receive(text):
    """Run the request `text` in this computer's desktop. Returns `(exit code, output)`; any code but 0 has the sender
    try again."""
    import desktop_launch
    os.makedirs(FOLDER, exist_ok=True)
    # In FOLDER, since an administrator's SSH login makes temporary folders that the desktop, without those rights, can't read.
    path = os.path.join(FOLDER, uuid.uuid4().hex + ".received")
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return desktop_launch.submit(["run", path], script=os.path.abspath(__file__))
    finally:
        os.remove(path)


def run(path):
    """Run the request in the file `path`, one at a time. Returns the exit code."""
    with open(path, encoding="utf-8") as f:
        request = json.load(f)
    lock = bg_session.lock_file(RUN_LOCK, wait=SEND_TIMEOUT)
    if not lock:
        print("resume_requests: another request is running.")
        return 1
    try:
        if request["id"] in bg_session._load_record(DONE_PATH):
            print("resume_requests: this request already ran.")
            return 0
        if bg_session.just_continued(request["session"]):
            print("resume_requests: that session has only just started again, and can't take a message yet.")
            return 1
        code = _resume(request)
        if code == 0:
            now = datetime.datetime.now(datetime.timezone.utc)

            def add(done):
                for key in [k for k, at in done.items() if now - datetime.datetime.fromisoformat(at) > DONE_KEPT]:
                    del done[key]
                done[request["id"]] = now.isoformat()
            bg_session.update_record(DONE_PATH, add)
        return code
    finally:
        bg_session.unlock_file(lock)


def _resume(request):
    """Run the request's resume. Returns ensure-session.py's exit code."""
    with tempfile.TemporaryDirectory() as folder:
        args = list(request["args"])
        if request["report"] is not None:
            args += ["--report-file", os.path.join(folder, "report.md")]
            with open(args[-1], "w", encoding="utf-8") as f:
                f.write(request["report"])
        # stdout is named because a program started with NO_WINDOW otherwise prints to a hidden console of its own.
        return subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "ensure-session.py"),
                               *args], stdout=sys.stdout, stderr=sys.stdout, creationflags=NO_WINDOW).returncode


def main(argv):
    if len(argv) == 2 and argv[0] == "deliver":
        deliver(argv[1])
        return 0
    if argv == ["receive"]:
        code, output = receive(sys.stdin.buffer.read().decode("utf-8"))
        print(output)
        return code
    if len(argv) == 2 and argv[0] == "run":
        return run(argv[1])
    print(__doc__)
    return 2


if __name__ == "__main__":
    if sys.stdout:  # None under pythonw
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main(sys.argv[1:]))
