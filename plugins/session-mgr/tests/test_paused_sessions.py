"""Tests for session-mgr's paused-session record: a paused close is recorded, a resume clears it and
follows the continuation, the record counts only within its bound and while the session isn't running,
the duplicate check lists paused sessions with their resume id, and a resume with no --cwd finds the
paused session's own directory.

Runs in-process against a temp record, with every launch stubbed, so nothing is scanned or launched.
Run directly: python plugins/session-mgr/tests/test_paused_sessions.py
"""
import datetime
import importlib.util
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.abspath(os.path.join(HERE, "..", "skills", "resume-sessions", "scripts"))
sys.path.insert(0, SCRIPTS)
import bg_session  # noqa: E402

TMP = tempfile.mkdtemp()
bg_session.PAUSED_PATH = os.path.join(TMP, "paused.json")
bg_session.REGISTRY_PATH = os.path.join(TMP, "live-sessions.json")

A, B, C = ("aaaaaaaa-0000-0000-0000-000000000001", "bbbbbbbb-0000-0000-0000-000000000002",
           "cccccccc-0000-0000-0000-000000000003")
failures = []


def check(name, condition, detail=""):
    print(f"  {'PASS' if condition else 'FAIL'}: {name}" + (f" - {detail}" if detail and not condition else ""))
    if not condition:
        failures.append(name)


def reset():
    if os.path.exists(bg_session.PAUSED_PATH):
        os.remove(bg_session.PAUSED_PATH)


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), os.path.join(SCRIPTS, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_record_and_bound():
    print("test: a paused close counts while stopped and within the bound")
    reset()
    bg_session.record_pause(A, "Waiting on PR", "C:/repo")
    check("listed", A in bg_session.paused_sessions([]), bg_session.paused_sessions([]))
    check("name and cwd kept", bg_session.paused_sessions([])[A]["cwd"] == "C:/repo")
    check("a running session is not paused", A not in bg_session.paused_sessions([{"sessionId": A, "pid": 7}]))
    check("a stopped listing still counts", A in bg_session.paused_sessions([{"sessionId": A}]))
    old = datetime.datetime.now(datetime.timezone.utc) - bg_session.PAUSE_HOLD - datetime.timedelta(minutes=1)
    bg_session._update_paused(lambda d: d["paused"][A].__setitem__("pausedAt", old.isoformat()))
    check("past the bound it no longer holds", A not in bg_session.paused_sessions([]))


def test_resume_clears_and_follows():
    print("test: a resume clears the pause and records the continuation, followed by later resumes")
    reset()
    bg_session.record_pause(A, "x", "C:/repo")
    bg_session.record_resume(A, continued_as=B)
    check("no longer paused", A not in bg_session.paused_sessions([]))
    check("A continues as B", bg_session.latest_session(A) == B)
    bg_session.record_pause(B, "x", "C:/repo")
    bg_session.record_resume(B, continued_as=C)
    check("the chain is followed", bg_session.latest_session(A) == C)
    check("an unknown guid is itself", bg_session.latest_session("zzz") == "zzz")
    check("the resolver follows the same chain", bg_session.session_resolver()(A) == C)
    bg_session.record_pause(A, "x", "C:/repo")
    check("a close that loses the race to a resume records no pause", A not in bg_session.paused_sessions([]))
    bg_session.record_resume(C, continued_as=C)
    check("a wake in place records no successor", bg_session.latest_session(C) == C)


def test_launch_resumes_the_latest():
    print("test: launch resumes the newest continuation and records the new one")
    reset()
    bg_session.record_pause(A, "x", "C:/repo")
    bg_session.record_resume(A, continued_as=B)
    bg_session.record_pause(B, "x", "C:/repo")
    calls = []
    real = (bg_session.run_subprocess_bounded, bg_session._wake_account, bg_session.session_guid, bg_session._resume_account)
    bg_session.run_subprocess_bounded = lambda args, **kw: calls.append(args) or type(
        "R", (), {"returncode": 0, "stdout": "backgrounded · cccccccc · x", "stderr": ""})()
    bg_session._wake_account = lambda guid: False
    bg_session.session_guid = lambda short, agents=None: C
    bg_session._resume_account = lambda guid: None
    try:
        note = os.path.join(TMP, "note.md")
        open(note, "w").close()
        short, receipt = bg_session.ensure_session(cwd=TMP, prompt_file=note, resume=A)
    finally:
        bg_session.run_subprocess_bounded, bg_session._wake_account, bg_session.session_guid, bg_session._resume_account = real
    resumed = next((c[c.index("--resume") + 1] for c in calls if "--resume" in c), None)
    check("resumed the newest guid, not the old one", resumed == B, resumed)
    check("B is no longer paused", B not in bg_session.paused_sessions([]))
    check("the new continuation is followed", bg_session.latest_session(A) == C)


def test_successor_from_job_record():
    print("test: a continuation too new for `claude agents` takes its guid from its job record")
    reset()
    real = (bg_session.run_subprocess_bounded, bg_session._wake_account, bg_session.session_guid, bg_session._resume_account,
            bg_session.find_job)
    bg_session.run_subprocess_bounded = lambda args, **kw: type(
        "R", (), {"returncode": 0, "stdout": "backgrounded · cccccccc · x", "stderr": ""})()
    bg_session._wake_account = lambda guid: False
    bg_session.session_guid = lambda short, agents=None: None
    bg_session._resume_account = lambda guid: None
    bg_session.find_job = lambda short, session_guid=None: (None, {"sessionId": C})
    try:
        bg_session.spawn_bg("seed", None, TMP, None, resume=A)
    finally:
        (bg_session.run_subprocess_bounded, bg_session._wake_account, bg_session.session_guid, bg_session._resume_account,
         bg_session.find_job) = real
    check("successor recorded from the job record", bg_session.latest_session(A) == C)


def test_duplicate_check_lists_paused():
    print("test: the duplicate check lists a paused session with its resume id")
    reset()
    bg_session.record_pause(A, "Slack: thread in #ops", "C:/repo")
    text = bg_session.duplicate_check_section([{"sessionId": "l", "name": "Live one", "pid": 1, "state": "working"}])
    check("live peer listed", "- Live one (working)" in text, text)
    check("paused peer listed with resume id", f"- Slack: thread in #ops (paused, resume id {A})" in text, text)
    reset()
    check("nothing live or paused -> the status check alone",
          bg_session.duplicate_check_section([]) == bg_session.DUPLICATE_CHECK.format(peers_part=""))


def test_resume_cwd_defaults_to_paused_record():
    print("test: ensure-session --resume with no --cwd uses the paused session's own directory")
    reset()
    repo = tempfile.mkdtemp()
    bg_session.record_pause(A, "x", repo)
    ensure_session_cli = load("ensure-session")
    seen = []
    ensure_session_cli.ensure_session = lambda **kw: seen.append(kw) or ("deadbeef", "receipt")
    note = os.path.join(TMP, "note.md")
    open(note, "w").close()
    saved = os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
    try:
        rc = ensure_session_cli.main(["--resume", A, "--prompt-file", note])
    finally:
        if saved:
            os.environ["CLAUDE_CODE_SESSION_ID"] = saved
    check("launched", rc == 0, rc)
    check("in the paused session's cwd", seen and seen[0]["cwd"] == repo, seen)


def test_handoff_launch_records_link():
    print("test: a handoff or resume-me launch from a session links it to the new session; a side quest doesn't")
    reset()
    ensure_session_cli = load("ensure-session")
    D, E, F = "dddddddd-0000-0000-0000-000000000004", "eeeeeeee", "ffffffff-0000-0000-0000-000000000006"
    launched = iter([B, D, F])
    ensure_session_cli.ensure_session = lambda **kw: ("short", next(launched))
    ensure_session_cli.bg_session.claude_agents = lambda: None
    ensure_session_cli.launch_marker.write = lambda *a, **kw: True
    ensure_session_cli._append_resume_me = lambda brief, sid, cwd, title: "resume command"
    brief = os.path.join(TMP, "handoff.md")
    saved = os.environ.get("CLAUDE_CODE_SESSION_ID")
    try:
        for sid, extra in ((A, []), (C, ["--keep-open"]), (E, ["--resume-me"])):
            open(brief, "w").close()
            os.environ["CLAUDE_CODE_SESSION_ID"] = sid
            ensure_session_cli.main(["--title", "Apply", "--model", "opus", "--cwd", TMP, "--brief", brief] + extra)
    finally:
        if saved is None:
            os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
        else:
            os.environ["CLAUDE_CODE_SESSION_ID"] = saved
    holders = bg_session.holder_resolver()
    short = A.split("-", 1)[0]
    check("a handoff reaches the new session", holders(A) == [(A, 0), (B, 1)], holders(A))
    check("a short-id receipt reaches it too", holders(short) == [(short, 0), (B, 1)], holders(short))
    check("a keep-open side quest records no link", holders(C) == [(C, 0)], holders(C))
    check("a resume-me launch records a link", holders(E) == [(E, 0), (F, 1)], holders(E))
    bg_session.record_resume(A, continued_as=D)
    check("a resumed launcher keeps its earlier link", bg_session.holder_resolver()(A) == [(A, 0), (D, 0), (B, 1)],
          bg_session.holder_resolver()(A))
    old = datetime.datetime.now(datetime.timezone.utc) - bg_session.HANDOFF_KEEP - datetime.timedelta(minutes=1)
    bg_session._update_paused(lambda d: d["handoffs"][A][0].__setitem__("at", old.isoformat()))
    check("a link past the keep bound is dropped", bg_session.holder_resolver()(A) == [(A, 0), (D, 0)])
    with open(bg_session.PAUSED_PATH, "w", encoding="utf-8") as f:  # a hand edit, past _update_paused's prune
        json.dump({"handoffs": {C: "not a list"}}, f)
    ensure_session_cli.ensure_session = lambda **kw: ("short", F)
    os.environ["CLAUDE_CODE_SESSION_ID"] = C
    try:
        open(brief, "w").close()
        rc = ensure_session_cli.main(["--title", "Apply", "--model", "opus", "--cwd", TMP, "--brief", brief])
    finally:
        if saved is None:
            os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
        else:
            os.environ["CLAUDE_CODE_SESSION_ID"] = saved
    check("a malformed record never fails a launch that already happened", rc == 0, rc)
    check("a malformed entry is replaced by the new link", bg_session.holder_resolver()(C) == [(C, 0), (F, 1)],
          bg_session.holder_resolver()(C))
    with open(bg_session.PAUSED_PATH, "w", encoding="utf-8") as f:
        json.dump({"handoffs": {C: 5, A: [{"at": "x"}]}}, f)
    check("a malformed record still resolves", bg_session.holder_resolver()(C) == [(C, 0)])
    bg_session.record_pause(B, "x", TMP)
    check("and never blocks a pause write", B in bg_session.paused_sessions([]))
    with open(bg_session.PAUSED_PATH, "w", encoding="utf-8") as f:
        json.dump({"handoffs": ["not", "a", "map"]}, f)
    check("a handoffs list instead of a map reads as empty", bg_session.holder_resolver()(C) == [(C, 0)])
    with open(bg_session.PAUSED_PATH, "w", encoding="utf-8") as f:
        json.dump({"handoffs": {C: [{"to": ["x"], "at": "2026-11-16T10:00:00+00:00"},
                                    {"to": D, "at": "2026-11-16T10:00:00"}]}}, f)
    check("an unhashable link target is skipped", bg_session.holder_resolver()(C)[0] == (C, 0))
    bg_session.record_pause(B, "x", TMP)
    check("a naive timestamp never blocks a write", B in bg_session.paused_sessions([]))

    print("test: a launch declared keep-open after the fact drops its handoff link")
    reset()
    bg_session.record_handoff(A, B)
    bg_session.record_handoff(A, E)
    marker = load("launch_marker")
    marker.read = lambda sid: {"mode": "handoff", "title": "Apply", "short_id": B.split("-", 1)[0]}
    marker.write = lambda *a: True
    saved = os.environ.get("CLAUDE_CODE_SESSION_ID")
    os.environ["CLAUDE_CODE_SESSION_ID"] = A
    try:
        marker.main(["keep-open"])
    finally:
        if saved is None:
            os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
        else:
            os.environ["CLAUDE_CODE_SESSION_ID"] = saved
    check("only that launch's link is dropped", bg_session.holder_resolver()(A) == [(A, 0), (E, 1)],
          bg_session.holder_resolver()(A))


def test_end_session_records_pause():
    print("test: end-session --pause records the pause from the session's job record")
    reset()
    end_session = load("end-session")
    job = tempfile.mkdtemp()
    with open(os.path.join(job, "state.json"), "w", encoding="utf-8") as f:
        json.dump({"name": "Waiting worker", "cwd": "C:/work"}, f)
    saved = os.environ.get("CLAUDE_JOB_DIR")
    os.environ["CLAUDE_JOB_DIR"] = job
    stops = []
    end_session.fire_session_end = lambda sid: None
    end_session.stop_own_bg_session = lambda sid, pause=False: stops.append(pause) or 0
    try:
        end_session.close_headless(A, None, pause=True)
        end_session.close_headless(B, None, pause=False)
        bg_session.record_pause(C, "reopened by hand", "C:/work")
        end_session.close_headless(C, None, pause=False)
        os.environ.pop("CLAUDE_JOB_DIR")
        end_session.close_headless(B, None, pause=True)
    finally:
        if saved is None:
            os.environ.pop("CLAUDE_JOB_DIR", None)
        else:
            os.environ["CLAUDE_JOB_DIR"] = saved
    paused = bg_session.paused_sessions([])
    check("paused close recorded with name and cwd",
          paused.get(A, {}).get("name") == "Waiting worker" and paused[A]["cwd"] == "C:/work", paused)
    check("a plain close clears a pause the session was reopened from", C not in paused, paused)
    check("with no job dir, the cwd stands in and no stray state.json is read",
          paused.get(B, {}).get("name") == "" and paused[B]["cwd"] == os.getcwd(), paused)
    check("every close still stops", stops == [True, False, False, True], stops)


if __name__ == "__main__":
    test_record_and_bound()
    test_resume_clears_and_follows()
    test_launch_resumes_the_latest()
    test_successor_from_job_record()
    test_duplicate_check_lists_paused()
    test_resume_cwd_defaults_to_paused_record()
    test_handoff_launch_records_link()
    test_end_session_records_pause()
    print(f"\n{'ALL PASS' if not failures else f'{len(failures)} FAILED: {failures}'}")
    sys.exit(1 if failures else 0)
