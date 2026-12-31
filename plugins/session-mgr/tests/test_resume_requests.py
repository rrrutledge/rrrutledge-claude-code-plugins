"""Tests for a session paused on one computer that a session on another one resumes: the command it hands over, the
request that command sends over SSH, its retries, its run on the first computer, and how long the wait counts.

Plays both computers in one process: HOME holds the session's transcript and AWAY doesn't. The ssh connection, the
desktop task, the clock and every launch are stubbed.
Run directly: python plugins/session-mgr/tests/test_resume_requests.py
"""
import contextlib
import importlib.util
import io
import json
import os
import shlex
import sys
import tempfile
import time
import types
from datetime import datetime, timedelta, timezone

SCRIPTS = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "skills", "resume-sessions", "scripts"))
sys.path.insert(0, SCRIPTS)
import bg_session  # noqa: E402
import desktop_launch  # noqa: E402
import resume_requests  # noqa: E402

TMP = tempfile.mkdtemp()
bg_session.PAUSED_PATH = os.path.join(TMP, "paused.json")
bg_session.REGISTRY_PATH = os.path.join(TMP, "live-sessions.json")
bg_session.DEFAULT_CONFIG_DIR = os.path.join(TMP, "account")
bg_session.account_config_dirs = lambda: [None]
bg_session.claude_agents = lambda: []
resume_requests.FOLDER = os.path.join(TMP, "resume-requests")
resume_requests.RUN_LOCK = os.path.join(TMP, "run.lock")
resume_requests.DONE_PATH = os.path.join(TMP, "done.json")
real_this_computer, resume_requests.this_computer = resume_requests.this_computer, lambda: "home"


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), os.path.join(SCRIPTS, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


find_orphans, ensure_cli, schedule_resume = load("find-orphans"), load("ensure-session"), load("schedule-resume")
A, B = "aaaaaaaa-0000-0000-0000-000000000000", "bbbbbbbb-0000-0000-0000-000000000000"
NOTE, REPORT = os.path.join(TMP, "note.md"), os.path.join(TMP, "it.report.md")
failures = []


def check(name, got, want=True):
    print(f"  {'PASS' if got == want else 'FAIL'}: {name}" + ("" if got == want else f"\n     got  {got!r}\n     want {want!r}"))
    if got != want:
        failures.append(name)


class World:
    """What the stubs read and record."""
    here = "HOME"
    launched, sent, started = [], [], 0
    launches = True     # whether a launch at HOME works
    link = []           # what happens to each connection in turn: "down", "cut" (ran, answer lost), else it works
    clock = 0.0
    woken = None        # when the session HOME continued under the new id started, on World.clock


def reset():
    World.here, World.launched, World.sent, World.started, World.launches, World.link = "HOME", [], [], 0, True, []
    World.woken = None
    for path in (bg_session.PAUSED_PATH, bg_session._waits_path(), resume_requests.DONE_PATH, REPORT, *resume_requests.pending()):
        if os.path.exists(path):
            os.remove(path)


@contextlib.contextmanager
def on(computer):
    was, World.here = World.here, computer
    try:
        yield
    finally:
        World.here = was


def spawn_bg(seed, *a, **kw):
    World.launched.append((World.here, kw["resume"]))
    if World.launches:
        bg_session.record_resume(kw["resume"], continued_as=B)
        World.woken = World.clock
        return "deadbeef"
    return None


def submit(args, script):
    with contextlib.redirect_stdout(io.StringIO()) as out:
        return resume_requests.main(args), out.getvalue()


def run_there(host, command, input, timeout):
    World.sent.append((host, command[0], command[2]))
    outcome = World.link.pop(0) if World.link else "up"
    code = 255
    if outcome != "down":
        with on("HOME"):
            code = resume_requests.receive(input)[0]
    return types.SimpleNamespace(returncode=255 if outcome == "cut" else code)


def find_job(short_id, session_guid=None):
    """The job of the session HOME continued under the new id, started as long ago as the clock says."""
    if session_guid != B or World.woken is None:
        return False, None
    started = datetime.now(timezone.utc) - timedelta(seconds=World.clock - World.woken)
    return None, {"createdAt": started.isoformat()}


def sleep(seconds):
    World.clock += seconds


bg_session.spawn_bg = spawn_bg
bg_session.transcript_file = lambda guid: "it.jsonl" if World.here == "HOME" else None
bg_session.find_job = find_job
desktop_launch.submit = submit
resume_requests.subprocess = types.SimpleNamespace(
    run=lambda command, **kw: types.SimpleNamespace(returncode=ensure_cli.main(command[2:])))
resume_requests.run_there = run_there
resume_requests.time = types.SimpleNamespace(sleep=sleep, time_ns=time.time_ns)


def start_delivery():
    World.started += 1


real_start, resume_requests.start_delivery = resume_requests.start_delivery, start_delivery


def pause(*flags, title="Trial on the other one"):
    """A on HOME hands over its command and pauses. Returns the exit code and the command's arguments."""
    with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
        code = schedule_resume.main(["--session-id", A, "--cwd", TMP, "--note-file", NOTE, "--done-title", title, *flags])
    bg_session.record_pause(A, "A", TMP)
    return code, shlex.split(out.getvalue())[2:]


def run_on(computer, args):
    with on(computer), contextlib.redirect_stdout(io.StringIO()):
        return ensure_cli.main(args)


def deliver():
    """Run the process of every saved request, oldest first."""
    with on("AWAY"), contextlib.redirect_stdout(io.StringIO()):
        for path in sorted(resume_requests.pending()):
            resume_requests.deliver(path)


def age_done(by):
    """Make every success at HOME this much older."""
    def change(done):
        for key, at in done.items():
            done[key] = (datetime.fromisoformat(at) - by).isoformat()
    bg_session.update_record(resume_requests.DONE_PATH, change)


def saved():
    return len(resume_requests.pending())


def test_command():
    print("test: the command names this computer only for a peer on another one")
    reset()
    code, args = pause("--elsewhere")
    check("it is handed over", code, 0)
    check("with this computer's name and Python", ("home" in args, sys.executable.replace("\\", "/") in args), (True, True))
    check("asking again replaces the wait", (pause("--elsewhere")[0], len(bg_session._load_waits()[A])), (0, 1))
    check("one for a peer here names neither", {"--home", "--home-python", "--answers"} & set(pause("--waiting-on", B)[1]), set())
    reset()

    def missing():
        raise resume_requests.NotReachable("no SSH server answers")
    real, resume_requests.this_computer = resume_requests.this_computer, missing
    try:
        check("it is refused when this computer can't be reached, and no wait is recorded",
              (pause("--elsewhere"), bg_session._load_waits()), ((1, []), {}))
    finally:
        resume_requests.this_computer = real


def test_reachable():
    print("test: this computer is reachable with Tailscale, an SSH server and the desktop task")

    class Conn(io.BytesIO):
        recv = io.BytesIO.read

    def answer(state="Running", banner=b"SSH-2.0", task=True):
        status = json.dumps({"BackendState": state, "Self": {"DNSName": "home.example.ts.net."}})
        resume_requests.run_subprocess_bounded = lambda *a, **kw: types.SimpleNamespace(stdout=status)
        # Only the full name shows that Tailscale's DNS works: Windows finds its own short name without it.
        resume_requests.socket = types.SimpleNamespace(
            create_connection=lambda address, **kw: Conn(banner if address[0] == "home.example.ts.net" else b""))
        desktop_launch.installed = lambda: task
        try:
            return real_this_computer()
        except resume_requests.NotReachable as e:
            return str(e).split(" ")[0]
    check("its short name", answer(), "home")
    check("Tailscale stopped", answer(state="Stopped"), "Tailscale")
    check("no SSH server", answer(banner=b""), "no")
    check("no task", answer(task=False), "the")


def test_round_trip():
    print("test: the command run on another computer resumes the session on its own")
    reset()
    args = pause("--elsewhere")[1]
    with open(REPORT, "w", encoding="utf-8") as f:
        f.write("The trial passed.\n")
    check("a command cut short is refused, and nothing is saved",
          (run_on("AWAY", args[:args.index("--home-python")]), saved()), (1, 0))
    check("run elsewhere, it saves the request and starts sending it",
          (run_on("AWAY", args + ["--report-file", REPORT]), saved(), World.started, World.launched), (0, 1, 1, []))
    check("it takes the report along", os.path.exists(REPORT), False)
    deliver()
    check("it goes to the computer the command names",
          World.sent, [("home", sys.executable.replace("\\", "/"), "receive")])
    check("which resumes the session", World.launched, [("HOME", A)])
    with open(NOTE, encoding="utf-8") as f:
        note = f.read()
    check("its note says the wait is over, with the report", "wait is over" in note and "The trial passed." in note)
    check("no wait and no request is left", (bg_session._load_waits(), saved()), ({}, 0))
    reset()
    run_on("AWAY", pause("--elsewhere")[1] + ["--report-file", REPORT + "x"])
    deliver()
    check("a report that isn't there still lets the resume run", World.launched, [("HOME", A)])
    reset()
    check("run at home, it resumes at once", (run_on("HOME", pause("--elsewhere")[1]), World.launched, World.sent), (0, [("HOME", A)], []))
    check("and ends the wait", bg_session._load_waits(), {})


def test_retries():
    print("test: a request outlives every failure")
    reset()
    run_on("AWAY", pause("--elsewhere")[1])
    World.link, start = ["down", "down"], World.clock
    deliver()
    check("tried again until the computer answers", (len(World.sent), World.launched, saved()), (3, [("HOME", A)], 0))
    check("a few minutes apart", World.clock - start, 2 * resume_requests.RETRY_EVERY)
    check("leaving no lock file", os.listdir(resume_requests.FOLDER), [])
    reset()
    run_on("AWAY", pause("--elsewhere")[1])
    World.link = ["cut"]
    deliver()
    check("a lost answer doesn't resume the session twice", (len(World.sent), World.launched, saved()), (2, [("HOME", A)], 0))
    reset()
    run_on("AWAY", pause("--elsewhere")[1])
    World.launches, real = False, resume_requests.time.sleep

    def recover(seconds):
        World.launches = True
        real(seconds)
    resume_requests.time.sleep = recover
    deliver()
    resume_requests.time.sleep = real
    check("a failed resume is tried again", (World.launched, saved()), ([("HOME", A)] * 2, 0))


def test_two_requests():
    print("test: a session that has just started again, two senders, and starting to send")
    reset()
    args = pause("--elsewhere")[1]
    run_on("AWAY", args)
    run_on("AWAY", args)
    start = World.clock
    deliver()
    check("a second answer waits until the resumed session can take a message",
          (len(World.sent), len(World.launched), saved(), World.clock - start), (3, 2, 0, resume_requests.RETRY_EVERY))
    reset()
    run_on("AWAY", pause("--elsewhere")[1])
    spawn_bg(None, resume=A)
    deliver()
    check("so does an answer to one the drainer has just woken", (len(World.sent), len(World.launched), saved()), (2, 2, 0))
    reset()
    run_on("AWAY", pause("--elsewhere")[1])
    path = resume_requests.pending()[0]
    lock = bg_session.lock_file(path + ".lock")
    deliver()
    check("a second sender leaves it to the first", (World.sent, saved()), ([], 1))
    bg_session.unlock_file(lock)
    started = []

    def spawn(args, cwd):
        started.append((args[2:], cwd))
        raise OSError("no memory")
    real_spawn, resume_requests.spawn_background = resume_requests.spawn_background, spawn
    resume_requests.start_delivery = real_start
    try:
        check("a request whose sending couldn't start is still saved", (run_on("AWAY", pause("--elsewhere")[1]), saved()), (0, 2))
    finally:
        resume_requests.spawn_background, resume_requests.start_delivery = real_spawn, start_delivery
    check("sending runs in a process of its own, outside the caller's folder",
          (started[0][0][0], started[0][1]), ("deliver", os.path.expanduser("~")))


def test_old_marks():
    print("test: a success is forgotten once it is DONE_KEPT old")
    reset()
    run_on("AWAY", pause("--elsewhere")[1])
    deliver()
    age_done(resume_requests.DONE_KEPT + timedelta(days=1))
    run_on("AWAY", pause("--elsewhere")[1])
    deliver()
    check("only the new one is kept", len(bg_session._load_record(resume_requests.DONE_PATH)), 1)


def test_no_answer():
    print("test: a wait on another computer counts for PAUSE_HOLD")
    now = datetime.now(timezone.utc)
    folder = os.path.join(bg_session.DEFAULT_CONFIG_DIR, "projects", "p")
    os.makedirs(folder, exist_ok=True)

    def woken(ago):
        reset()
        pause("--elsewhere")
        at = (now - ago).isoformat()
        bg_session.update_record(bg_session._waits_path(), lambda w: w[A][0].update(at=at))
        bg_session._update_paused(lambda d: d["paused"][A].update(pausedAt=at))
        with open(os.path.join(folder, A + ".jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "user", "timestamp": at, "message": {}}) + "\n")
        job = {"sessionId": A, "state": "stopped", "updatedAt": at}
        return [o["no_answer_from"] for o in find_orphans.stranded_waits([(None, job)], set(), [], now)]
    check("asleep a day later", woken(timedelta(days=1)), [])
    check("woken after that", woken(bg_session.PAUSE_HOLD + timedelta(hours=1)), [["Trial on the other one"]])


if __name__ == "__main__":
    for test in (test_command, test_reachable, test_round_trip, test_retries, test_two_requests, test_old_marks, test_no_answer):
        test()
    print(f"\n{'ALL PASS' if not failures else f'{len(failures)} FAILED: {failures}'}")
    sys.exit(1 if failures else 0)
