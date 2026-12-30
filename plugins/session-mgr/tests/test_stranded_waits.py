"""Tests for a session that paused to wait on another and is never resumed: how each way of arranging a
resume records the wait, when find-orphans.py gives up on it, what its wake note says, and what a resume
command that comes after the wake does.

Runs in-process against a temp record and a fake account folder, with every launch stubbed.
Run directly: python plugins/session-mgr/tests/test_stranded_waits.py
"""
import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.abspath(os.path.join(HERE, "..", "skills", "resume-sessions", "scripts"))
sys.path.insert(0, SCRIPTS)
import bg_session  # noqa: E402
import launch_marker  # noqa: E402

TMP = tempfile.mkdtemp()
bg_session.PAUSED_PATH = os.path.join(TMP, "paused.json")
bg_session.REGISTRY_PATH = launch_marker.session_registry.REGISTRY_PATH = os.path.join(TMP, "live-sessions.json")
bg_session.DEFAULT_CONFIG_DIR = os.path.join(TMP, "account")
bg_session.account_config_dirs = lambda: [None]


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), os.path.join(SCRIPTS, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


find_orphans, ensure_cli, schedule_resume = load("find-orphans"), load("ensure-session"), load("schedule-resume")
A, B, C, D = (f"{c * 8}-0000-0000-0000-000000000000" for c in "abcd")
NOW = datetime.now(timezone.utc)
failures = []


def check(name, got, want=True):
    print(f"  {'PASS' if got == want else 'FAIL'}: {name}" + ("" if got == want else f"\n     got  {got!r}\n     want {want!r}"))
    if got != want:
        failures.append(name)


def turn(at, **message):
    return {"type": "assistant" if "model" in message else "user", "timestamp": at.isoformat(), "message": message}


class World:
    """One made-up machine: sessions with a transcript and a job record, pauses, and waits."""

    def __init__(self):
        for path in (bg_session.PAUSED_PATH, bg_session._waits_path()):
            if os.path.exists(path):
                os.remove(path)
        self.jobs, self.active = {}, set()
        for path in bg_session.transcript_files().values():
            os.remove(path)

    def session(self, sid, state, last_turn, running=False, extra=()):
        self.jobs[sid] = {"sessionId": sid, "state": state, "updatedAt": last_turn.isoformat(), "createdAt": "x"}
        folder = os.path.join(bg_session.DEFAULT_CONFIG_DIR, "projects", "p")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, sid + ".jsonl"), "w", encoding="utf-8") as f:
            f.writelines(json.dumps(r) + "\n" for r in [turn(last_turn), *extra])
        if running:
            self.active.add(sid)
        return self

    def paused(self, sid, *awaited, ago=timedelta(hours=1), last_turn=None):
        at = NOW - ago
        self.session(sid, "stopped", last_turn or at)
        bg_session.record_pause(sid, sid[:8], "C:/repo")
        for other in awaited:
            bg_session.record_wait(sid, other, f"title {other[0]}")

        def backdate(waits):
            for wait in waits.get(sid, []):
                wait["at"] = at.isoformat()
        bg_session.update_record(bg_session._waits_path(), backdate)
        bg_session._update_paused(lambda d: d["paused"][sid].__setitem__("pausedAt", at.isoformat()))
        return self

    def woken(self, orphans=()):
        found = find_orphans.stranded_waits([(None, j) for j in self.jobs.values()], self.active,
                                            [{"session_id": s} for s in orphans], NOW)
        return {o["session_id"][0]: o["no_answer_from"] for o in found}


def test_when_it_gives_up():
    print("test: a paused session is woken once nothing it waits on can act")
    hour, week = NOW - timedelta(hours=1), NOW - timedelta(days=7)
    check("the awaited session is gone", World().paused(A, B).woken(), {"a": ["title b"]})
    check("it stopped", World().paused(A, B).session(B, "stopped", hour).woken(), {"a": ["title b"]})
    check("it runs", World().paused(A, B).session(B, "blocked", hour, running=True).woken(), {})
    check("a short id names it too", World().paused(A, B.split("-")[0]).session(B, "working", hour, running=True).woken(), {})
    check("it is open and silent for a week, whatever a respawn wrote since",
          World().paused(A, B, ago=timedelta(days=8)).session(
              B, "done", week, running=True, extra=[turn(hour, model="<synthetic>"), {"type": "cost-state"}]).woken(),
          {"a": ["title b"]})
    check("it crashed, and this scan resumes it", World().paused(A, B).session(B, "working", hour).woken(orphans=[B]), {})
    check("it crashed a minute ago", World().paused(A, B).session(B, "working", NOW - timedelta(minutes=1)).woken(), {})
    check("one of several still runs", World().paused(A, B, C).session(C, "working", hour, running=True).woken(), {})
    check("none of several does", World().paused(A, B, C).woken(), {"a": ["title b", "title c"]})
    check("the wait was arranged just now", World().paused(A, B, ago=timedelta(minutes=1)).woken(), {})
    old = World().paused(A, B, ago=timedelta(days=40))
    bg_session.record_wait(C, B, "x")
    check("so is one past HANDOFF_KEEP", old.woken(), {"a": ["title b"]})
    check("a wait past PAUSE_HOLD is still found", World().paused(A, B, ago=timedelta(days=9)).woken(), {"a": ["title b"]})

    world = World().paused(A, B)
    bg_session.record_handoff(B, C)
    check("it handed off to a running session", world.session(C, "working", hour, running=True).woken(), {})
    world = World().paused(A, B)
    bg_session.record_resume(B, continued_as=C)
    check("it runs on under a new id", world.session(C, "working", hour, running=True).woken(), {})


def test_chains_and_loops():
    print("test: a chain wakes its last link, and a loop wakes every session in it")
    hour = NOW - timedelta(hours=1)
    check("A waits on B waits on C, C gone", World().paused(A, B).paused(B, C).woken(), {"b": ["title c"]})
    check("the same chain with C running",
          World().paused(A, B).paused(B, C).session(C, "working", hour, running=True).woken(), {})
    check("A and B wait on each other", sorted(World().paused(A, B).paused(B, A).woken()), ["a", "b"])
    check("D waits on that loop, and stays asleep", sorted(World().paused(A, B).paused(B, A).paused(D, A).woken()), ["a", "b"])
    check("a loop with a way out stays asleep",
          World().paused(A, B).paused(B, A, C).session(C, "working", hour, running=True).woken(), {})


def test_left_asleep():
    print("test: a paused session that waits on nobody, or was reopened or removed, is left asleep")
    check("paused only to keep its worktree", World().paused(A).woken(), {})
    world = World().paused(A)
    bg_session.record_handoff(A, B)
    check("handed off, then paused to keep its worktree", world.woken(), {})
    world = World().paused(A, B)
    brief = os.path.join(TMP, "handoff.md")
    with open(brief, "w", encoding="utf-8") as f:
        f.write("# do\n")
    launch_marker.session_registry.update_registry(lambda r: r.update({A: {}}))
    with inside(A, spawn_bg=lambda *a, **kw: "deadbeef"):
        ensure_cli.main(["--title", "Carry on", "--cwd", TMP, "--brief", brief, "--model", "m"])
    check("waited, then handed its work off", world.woken(), {})
    bg_session.update_record(bg_session._waits_path(), lambda w: w.update({A: "junk", B: [{"at": "x"}, 3]}))
    check("a malformed record", World.woken(world), {})
    check("took a turn after it paused", World().paused(A, B, last_turn=NOW - timedelta(minutes=10)).woken(), {})
    world = World().paused(A, B)
    del world.jobs[A]
    check("removed", (world.woken(), list(waits())), ({}, [A]))
    world = World().paused(A, B, ago=timedelta(days=4))
    del world.jobs[A]
    check("removed days ago: its record is dropped", (world.woken(), waits()), ({}, {}))
    world = World().paused(A, B)
    bg_session.record_resume(A, continued_as=C)
    check("resumed, and still waiting under its new id", (world.woken(), waits()), ({}, {C: [(B, "title b")]}))


@contextlib.contextmanager
def inside(session_id, agents=(), **stubs):
    """Run as session `session_id`, with `agents` running and the named bg_session functions replaced."""
    stubs = {"claude_agents": lambda: list(agents), **stubs}
    saved, env = {n: getattr(bg_session, n) for n in stubs}, os.environ.get("CLAUDE_CODE_SESSION_ID")
    for n, v in stubs.items():
        setattr(bg_session, n, v)
    os.environ["CLAUDE_CODE_SESSION_ID"] = session_id
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            yield out
    finally:
        for n, v in saved.items():
            setattr(bg_session, n, v)
        os.environ.pop("CLAUDE_CODE_SESSION_ID")
        if env is not None:
            os.environ["CLAUDE_CODE_SESSION_ID"] = env


def waits():
    return {g: [(e["on"], e["title"]) for e in on] for g, on in bg_session._load_record(bg_session._waits_path()).items()}


def test_recording():
    print("test: each way of arranging a resume records the wait")
    World()
    brief = os.path.join(TMP, "brief.md")
    launch = ["--title", "Build it", "--cwd", TMP, "--brief", brief, "--model", "m"]
    for flags, want in ((["--resume-me"], {A: [("deadbeef", "Build it")]}), ([], {}), (["--keep-open"], {})):
        World()
        launch_marker.session_registry.update_registry(lambda r: r.update({A: {}}))
        with open(brief, "w", encoding="utf-8") as f:
            f.write("# do\n")
        with inside(A, spawn_bg=lambda *a, **kw: "deadbeef"):
            ensure_cli.main(launch + flags)
        check(f"a launch with {flags or 'no flag'}", waits(), want)
        if flags == ["--resume-me"]:
            with inside(A):
                launch_marker.main(["keep-open"])
            check("declaring it a side quest drops the wait", waits(), {})

    note = os.path.join(TMP, "note.md")
    agents = [{"sessionId": B, "name": "Trello: Susan's checking acc", "pid": 1}, {"sessionId": C, "name": "Twin", "pid": 2},
              {"sessionId": D, "name": "Twin", "pid": 3}, {"sessionId": A, "name": "Me", "pid": 4}]

    def schedule(*args):
        World().paused("99999999-peer")
        bg_session._update_paused(lambda d: [d["paused"]["99999999-peer"].update(pausedAt=datetime.now(timezone.utc).isoformat(), name="Paused peer")])
        with inside(A, agents) as out:
            code = schedule_resume.main(["--note-file", note, *args])
        return code, waits(), out.getvalue()
    check("by hand, by a title a listing cut short",
          schedule("--done-title", "Trello: Susan's checking account")[:2], (0, {A: [(B, "Trello: Susan's checking account")]}))
    code, recorded, out = schedule("--done-title", "Twin")
    check("a title two sessions share is refused, listing both", (code, recorded, C in out and D in out), (1, {}, True))
    check("a paused one", schedule("--done-title", "Paused peer")[:2], (0, {A: [("99999999-peer", "Paused peer")]}))
    check("a short title that only begins it is not a cut one", schedule("--done-title", "Twins and more")[:2], (1, {}))
    check("a title nobody has is refused", schedule("--done-title", "Nobody")[:2], (1, {}))
    World()
    with inside(A, claude_agents=lambda: None) as out:
        code = schedule_resume.main(["--note-file", note, "--done-title", "Twin"])
    check("a listing that failed says so", (code, "couldn't be listed" in out.getvalue()), (1, True))
    check("a coordinator, before its workers launch", schedule("--done-title", "The workers", "--workers")[:2], (0, {}))
    check("--waiting-on names it", schedule("--done-title", "Twin", "--waiting-on", D)[:2], (0, {A: [(D, "Twin")]}))


def test_several_waits():
    print("test: an answer from one session leaves the waits on the others")
    World().paused(A, B, C)
    bg_session.record_handoff(B, "eeeeeeee-1")
    with inside("eeeeeeee-1"):
        bg_session.record_resume(A, continued_as=D)
    check("the session B handed to answers; C is still awaited", waits(), {D: [(C, "title c")]})
    with inside(C, session_address=lambda *a: ("pipe", None), send_note=lambda *a: True):
        bg_session._hand_to_continuation(A, "x", TMP, None)
    check("then C answers the running one", waits(), {})
    World().paused(A, B, C)
    with inside("ffffffff-1"):
        bg_session.record_resume(A, continued_as=D)
    check("a resume by a session with a question of its own keeps them all", waits(), {D: [(B, "title b"), (C, "title c")]})
    bg_session.record_resume(D, continued_as=D)
    check("so does a wake in place", waits(), {D: [(B, "title b"), (C, "title c")]})
    bg_session.record_resume(D)
    check("closing for good ends them", waits(), {})


def test_wake_note():
    print("test: the wake note says no answer came")
    note = bg_session.orphan_wake_note(None, no_answer_from=["Build it", "Other"])
    check("names who was waited on", "`Build it`, `Other`" in note)
    check("offers pausing again, by a doc that exists",
          "resume-on-completion.md" in note and os.path.isfile(bg_session.RESUME_DOC))
    World().paused(A, B).paused(C, B)
    listed = bg_session.orphan_wake_note([], no_answer_from=["x"], reader=A)
    check("lists the other paused sessions, and not the reader", (C in listed, A in listed), (True, False))
    check("a crashed session's note is its own", "without an answer" not in bg_session.orphan_wake_note(None))


def test_late_resume():
    print("test: a resume command that comes after the wake reaches the woken session")
    note = os.path.join(TMP, "late.md")
    with open(note, "w", encoding="utf-8") as f:
        f.write("done\n")

    def resume(delivered, running):
        World()
        bg_session.record_resume(A, continued_as=B)
        sent, launched = [], []
        with inside(C, session_address=lambda sid, agents: ("pipe", None) if sid in running else None,
                    send_note=lambda address, text, cwd: sent.append(text) or delivered,
                    spawn_bg=lambda *a, **kw: launched.append(kw["resume"]) or "deadbeef"):
            code = ensure_cli.main(["--resume", A, "--cwd", TMP, "--prompt-file", note])
        return code, len(sent), launched
    check("running under its new id: handed the note, nothing launched", resume(True, {B}), (0, 1, []))
    check("a delivery that can't be confirmed launches", resume(False, {B}), (0, 1, [A]))
    check("the new one has closed: launched", resume(True, set()), (0, 0, [A]))
    World().paused(B)
    bg_session.record_resume(A, continued_as=B)
    launched = []
    with inside(C, session_address=lambda sid, agents: ("pipe", None), send_note=lambda *a: True,
                spawn_bg=lambda *a, **kw: launched.append(kw["resume"]) or "deadbeef"):
        ensure_cli.main(["--resume", A, "--cwd", TMP, "--prompt-file", note])
    check("nor is a new one closing paused", launched, [A])
    World()
    launched = []
    with inside(C, session_address=lambda sid, agents: ("pipe", None), send_note=lambda *a: True,
                spawn_bg=lambda *a, **kw: launched.append(kw["resume"]) or "deadbeef"):
        ensure_cli.main(["--resume", A, "--cwd", TMP, "--prompt-file", note])
    check("a session still closing is never sent a note", launched, [A])


if __name__ == "__main__":
    for test in (test_when_it_gives_up, test_chains_and_loops, test_left_asleep, test_recording, test_several_waits, test_wake_note,
                 test_late_resume):
        test()
    print(f"\n{'ALL PASS' if not failures else f'{len(failures)} FAILED: {failures}'}")
    sys.exit(1 if failures else 0)
