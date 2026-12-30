"""Tests for a session paused on one computer that a session on another one resumes: the command it hands over, the
request that command leaves, its delivery on the first computer, and how long the wait counts.

Plays both computers in one process by changing COMPUTERNAME, with a temp shared folder and every launch stubbed.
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
from datetime import datetime, timedelta, timezone

SCRIPTS = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "skills", "resume-sessions", "scripts"))
sys.path.insert(0, SCRIPTS)
import bg_session  # noqa: E402
import resume_requests  # noqa: E402

TMP = tempfile.mkdtemp()
bg_session.PAUSED_PATH = os.path.join(TMP, "paused.json")
bg_session.REGISTRY_PATH = os.path.join(TMP, "live-sessions.json")
bg_session.DEFAULT_CONFIG_DIR = os.path.join(TMP, "account")
bg_session.account_config_dirs = lambda: [None]
bg_session.claude_agents = lambda: []
resume_requests.SHARED = TMP
resume_requests.FOLDER = os.path.join(TMP, "session-resumes")
resume_requests.LOCK_PATH = os.path.join(TMP, "resume-requests.lock")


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


def on(computer):
    os.environ["COMPUTERNAME"] = computer


def pause(title="Trial on the other one"):
    """A on HOME hands over its command and pauses. Returns the command's arguments."""
    on("HOME")
    with contextlib.redirect_stdout(io.StringIO()) as out:
        code = schedule_resume.main(["--session-id", A, "--cwd", TMP, "--note-file", NOTE, "--done-title", title, "--elsewhere"])
    bg_session.record_pause(A, "A", TMP)
    return code, shlex.split(out.getvalue())[2:]


def launches_on(computer, run, short_id="deadbeef"):
    """Call `run` there. Returns what it returned and what it launched."""
    on(computer)
    launched = []

    def spawn(seed, *a, **kw):
        launched.append(kw["resume"])
        if short_id:
            bg_session.record_resume(kw["resume"], continued_as=B)
        return short_id
    with contextlib.redirect_stdout(io.StringIO()):
        real, ensure_cli.bg_session.spawn_bg = bg_session.spawn_bg, spawn
        try:
            return run(), launched
        finally:
            bg_session.spawn_bg = real


def run_on(computer, args):
    return launches_on(computer, lambda: ensure_cli.main(args))


def deliver_on(computer, short_id="deadbeef"):
    return launches_on(computer, resume_requests.deliver, short_id)[1]


def files():
    return sorted(os.listdir(resume_requests.FOLDER)) if os.path.isdir(resume_requests.FOLDER) else []


def reset():
    for path in (bg_session.PAUSED_PATH, bg_session._waits_path(), *(os.path.join(resume_requests.FOLDER, f) for f in files())):
        if os.path.exists(path):
            os.remove(path)


def test_round_trip():
    print("test: the command run on another computer resumes the session on its own")
    reset()
    code, args = pause()
    check("the command is handed over", code, 0)
    check("asking again replaces the wait", (pause()[0], len(bg_session._load_waits()[A])), (0, 1))
    with open(REPORT, "w", encoding="utf-8") as f:
        f.write("The trial passed.\n")
    check("a report that isn't there is refused, and nothing is sent",
          (run_on("AWAY", args + ["--report-file", REPORT + "x"])[0], files()), (1, []))
    check("run elsewhere, it launches nothing there", run_on("AWAY", args + ["--report-file", REPORT]), (0, []))
    check("it takes the report along", os.path.exists(REPORT), False)
    check("the other computer has nothing to deliver", deliver_on("AWAY"), [])
    check("the first one resumes the session", deliver_on("Home"), [A])
    with open(NOTE, encoding="utf-8") as f:
        note = f.read()
    check("its note says the wait is over, with the report", "wait is over" in note and "The trial passed." in note)
    check("no wait and no request is left", (bg_session._load_waits(), files()), ({}, []))
    reset()
    check("run at home, it resumes at once", run_on("HOME", pause()[1]), (0, [A]))
    check("and ends the wait", bg_session._load_waits(), {})


def test_failures():
    print("test: a request outlives a failed delivery")
    reset()
    args = pause()[1]
    run_on("AWAY", args)
    lock = bg_session.lock_file(resume_requests.LOCK_PATH)
    check("a second delivery leaves it to the first", deliver_on("HOME"), [])
    bg_session.unlock_file(lock)
    check("the resume fails", (deliver_on("HOME", short_id=None), len(files())), ([A], 1))
    check("and no longer counts as an answer on its way", resume_requests.answered(), set())
    run_on("AWAY", args)
    check("a second answer sits beside it", len(files()), 2)
    check("one is delivered per scan", (len(deliver_on("HOME")), len(files())), (1, 1))
    check("and the other on the next", (len(deliver_on("HOME")), files()), (1, []))
    run_on("AWAY", pause()[1])
    path = os.path.join(resume_requests.FOLDER, files()[0])
    with open(path, "w", encoding="utf-8") as f:
        f.write('{"args": [')
    check("a half-synced one waits", (deliver_on("HOME"), len(files())), ([], 1))
    check("and doesn't count as an answer on its way", resume_requests.answered(), set())
    home, session, _, ending = files()[0].split(".")
    old = time.time_ns() - (resume_requests.KEPT_FOR + 1) * 10**9
    os.rename(path, os.path.join(resume_requests.FOLDER, f"{home}.{session}.{old}.{ending}"))
    check("an old one is dropped", (deliver_on("HOME"), files()), ([], []))


def test_no_shared_folder():
    print("test: without the shared folder, no session pauses on another computer's")
    reset()
    args = pause()[1]
    resume_requests.SHARED = os.path.join(TMP, "gone")
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            check("the command is refused", pause()[0], 1)
        check("a peer without it is told", run_on("AWAY", args), (1, []))
    finally:
        resume_requests.SHARED = TMP


def test_no_answer():
    print("test: a wait on another computer counts for PAUSE_HOLD")
    now = datetime.now(timezone.utc)
    folder = os.path.join(bg_session.DEFAULT_CONFIG_DIR, "projects", "p")
    os.makedirs(folder, exist_ok=True)

    def woken(ago, answered=False):
        reset()
        args = pause()[1]
        if answered:
            run_on("AWAY", args)
            on("HOME")
        at = (now - ago).isoformat()
        bg_session.update_record(bg_session._waits_path(), lambda w: w[A][0].update(at=at))
        bg_session._update_paused(lambda d: d["paused"][A].update(pausedAt=at))
        with open(os.path.join(folder, A + ".jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "user", "timestamp": at, "message": {}}) + "\n")
        job = {"sessionId": A, "state": "stopped", "updatedAt": at}
        return [o["no_answer_from"] for o in find_orphans.stranded_waits([(None, job)], set(), [], now)]
    check("asleep a day later", woken(timedelta(days=1)), [])
    check("asleep while its answer waits to be delivered", woken(timedelta(days=9), answered=True), [])
    check("woken after that", woken(bg_session.PAUSE_HOLD + timedelta(hours=1)), [["Trial on the other one"]])


if __name__ == "__main__":
    for test in (test_round_trip, test_failures, test_no_shared_folder, test_no_answer):
        test()
    print(f"\n{'ALL PASS' if not failures else f'{len(failures)} FAILED: {failures}'}")
    sys.exit(1 if failures else 0)
