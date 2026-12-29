"""Tests for the duplicate-session check every fresh launch gets: the brief or prompt file ends with the
before-you-start section, listing the live sessions (the launcher left out and named as the parent),
whichever way the launch comes in (ensure-session.py's flags or bg_session.ensure_session called directly), and a
resume of an existing session is left alone.

Runs in-process with `claude agents` and the `claude --bg` launch stubbed, so nothing is scanned or launched.
Run directly: python plugins/session-mgr/tests/test_duplicate_check.py
"""
import importlib.util
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.abspath(os.path.join(HERE, "..", "skills", "resume-sessions", "scripts"))
sys.path.insert(0, SCRIPTS)
import bg_session  # noqa: E402
import launch_marker  # noqa: E402

bg_session.PAUSED_PATH = os.path.join(tempfile.mkdtemp(), "paused.json")  # no machine paused record in the lists
launch_marker.session_registry.REGISTRY_DIR = tempfile.mkdtemp()
launch_marker.session_registry.REGISTRY_PATH = os.path.join(launch_marker.session_registry.REGISTRY_DIR, "live-sessions.json")

spec = importlib.util.spec_from_file_location("ensure_session_cli", os.path.join(SCRIPTS, "ensure-session.py"))
ensure_session_cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ensure_session_cli)

HEADING = bg_session.DUPLICATE_CHECK_HEADING
GUID = "11111111-2222-3333-4444-555555555555"
AGENTS = [
    {"sessionId": GUID, "name": "Launcher session", "pid": 1, "status": "busy"},
    {"sessionId": "a", "name": "Send the\nnewsletter", "pid": 2, "state": "working"},
    {"sessionId": "b", "name": "Russell's own work", "pid": 3, "status": "idle"},
    {"sessionId": "c", "name": "Dead entry", "state": "stopped"},
    {"sessionId": "d", "name": "", "pid": 4},
]
failures = []


def check(name, condition, detail=""):
    print(f"  {'PASS' if condition else 'FAIL'}: {name}" + (f" - {detail}" if detail and not condition else ""))
    if not condition:
        failures.append(name)


class Stubbed:
    """`claude agents` returns `agents` (a callable may raise), `claude --bg` is recorded instead of run,
    and the launching session is GUID."""

    def __init__(self, agents):
        self.agents, self.spawned = agents, []

    def __enter__(self):
        self.real = (bg_session.claude_agents, bg_session.spawn_bg, bg_session.write_receipt,
                     os.environ.get("CLAUDE_CODE_SESSION_ID"))
        bg_session.claude_agents = self.agents if callable(self.agents) else (lambda: self.agents)
        bg_session.spawn_bg = lambda seed, model, cwd, name, resume=None, scratch_only=False, account=None: (
            self.spawned.append({"seed": seed, "resume": resume, "scratch_only": scratch_only}) or "deadbeef")
        bg_session.write_receipt = lambda anchor, short_id: short_id
        os.environ["CLAUDE_CODE_SESSION_ID"] = GUID
        return self

    def __exit__(self, *exc):
        bg_session.claude_agents, bg_session.spawn_bg, bg_session.write_receipt = self.real[:3]
        if self.real[3] is None:
            os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
        else:
            os.environ["CLAUDE_CODE_SESSION_ID"] = self.real[3]


def run(argv, agents):
    """ensure_session_cli.main with the scan and the launch stubbed; returns (exit code, spawned seeds)."""
    with Stubbed(agents) as s:
        rc = ensure_session_cli.main(argv)
    return rc, s.spawned


def write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def fresh(tmp, brief, *extra):
    return ["--title", "Do thing", "--cwd", tmp, "--brief", brief, "--model", "m", *extra]


def test_fresh_launch_lists_peers():
    print("test: a fresh --brief launch lists live peers, names the parent, once")
    with tempfile.TemporaryDirectory() as tmp:
        brief = write(os.path.join(tmp, "handoff.md"), "# Do the thing\n")
        rc, _ = run(fresh(tmp, brief), AGENTS)
        run(fresh(tmp, brief), AGENTS)
        text = read(brief)
        check("exit 0", rc == 0, rc)
        check("body kept", text.startswith("# Do the thing"))
        check("peers listed one line each with state",
              "- Send the newsletter (working)" in text and "- Russell's own work (idle)" in text, text)
        check("dead and nameless entries left out", "Dead entry" not in text and text.count("\n- ") == 2, text)
        check("launcher not in the list", "- Launcher session" not in text, text)
        check("launcher named as parent", "handed off from `Launcher session`" in text, text)
        check("points at the settle doc", "duplicate-sessions.md" in text, text)
        check("appended once", text.count(HEADING) == 1)


def test_resume_me_tail_stays_last():
    print("test: with --resume-me the duplicate section comes before the resume instruction; kind is shown")
    agents = AGENTS + [{"sessionId": "e", "name": "Mine", "pid": 9, "kind": "interactive", "status": "idle"}]
    with tempfile.TemporaryDirectory() as tmp:
        brief = write(os.path.join(tmp, "handoff.md"), "# Do the thing\n")
        run(fresh(tmp, brief, "--resume-me"), agents)
        text = read(brief)
        dup, res = text.find(HEADING), text.find(ensure_session_cli.RESUME_ME_HEADING)
        check("duplicate section precedes resume tail", 0 <= dup < res, f"{dup} {res}")
        check("appended once", text.count(HEADING) == 1)
        check("kind shown", "- Mine (interactive, idle)" in text, text)


def test_orphan_wake_note_carries_the_launch_check():
    print("test: the orphan wake note is the launch prompt's before-you-start section between a wake opening "
          "and the wake choices, and keeps the status check with nothing to list")
    note = bg_session.orphan_wake_note(AGENTS)
    shared = bg_session.duplicate_check_section(AGENTS)
    check("shared section carried whole", bg_session.ORPHAN_WAKE_INTRO + shared + bg_session.ORPHAN_WAKE_OUTCOMES == note)
    check("shared section has the status check and the peers",
          bg_session.STATUS_CHECK in shared and "- Send the newsletter (working)" in shared, shared)
    check("a wake with nothing to list still gets the status check",
          bg_session.STATUS_CHECK in bg_session.orphan_wake_note(None))


def test_cap():
    print("test: the list is capped at 40")
    many = [{"sessionId": str(i), "name": f"s{i}", "pid": i + 10, "state": "working"} for i in range(60)]
    with tempfile.TemporaryDirectory() as tmp:
        brief = write(os.path.join(tmp, "handoff.md"), "# Do the thing\n")
        run(fresh(tmp, brief), many)
        check("40 lines", read(brief).count("\n- s") == 40, read(brief).count("\n- s"))


def test_every_fresh_launch_gets_it():
    print("test: a --prompt-file launch, a worker, and a failed scan all get the section")
    with tempfile.TemporaryDirectory() as tmp:
        prompt = write(os.path.join(tmp, "p.md"), "# p\n")
        rc, _ = run(["--title", "t", "--cwd", tmp, "--prompt-file", prompt, "--model", "m"], AGENTS)
        text = read(prompt)
        check("prompt-file launch gets the peers", rc == 0 and HEADING in text and "- Send the newsletter" in text, text)

        brief = write(os.path.join(tmp, "handoff.md"), "# Do the thing\n")
        rc, _ = run(fresh(tmp, brief), None)
        text = read(brief)
        check("failed scan -> launches with the status check alone",
              rc == 0 and bg_session.STATUS_CHECK in text and "\n- " not in text, text)

        def boom():
            raise OSError("no claude")
        brief = write(os.path.join(tmp, "handoff2.md"), "# Do the thing\n")
        rc, spawned = run(fresh(tmp, brief), boom)
        check("scan that raises still launches", rc == 0 and len(spawned) == 1, rc)

        job = os.path.join(tmp, "job")
        os.makedirs(job)
        write(os.path.join(job, "job.json"), '{"job": "j", "workers": []}')
        brief = write(os.path.join(tmp, "worker-brief.md"), "# Do the thing\n")
        rc, spawned = run(fresh(tmp, brief, "--worker-of", job), AGENTS)
        check("worker launch: original brief untouched", read(brief) == "# Do the thing\n", rc)
        seed_file = os.path.join(job, "do-thing.brief.md")
        text = read(seed_file) if os.path.exists(seed_file) else ""
        dup, contract = text.find(HEADING), text.find("## Worker contract")
        check("worker launch: section precedes the worker contract, once",
              0 <= dup < contract and text.count(HEADING) == 1, text)


def test_resume_is_left_alone():
    print("test: a resume with a follow-up file is not a fresh launch")
    with tempfile.TemporaryDirectory() as tmp:
        brief = write(os.path.join(tmp, "handoff.md"), "# Do the thing\n")
        rc, _ = run(["--cwd", tmp, "--resume", GUID, "--brief", brief], AGENTS)
        check("resume with follow-up brief untouched", read(brief) == "# Do the thing\n", rc)


def test_direct_launch_gets_it():
    print("test: bg_session.ensure_session called directly adds the section to a fresh launch's file")
    with tempfile.TemporaryDirectory() as tmp:
        prompt = write(os.path.join(tmp, "p.txt"), "Do the thing.\n")
        with Stubbed(AGENTS) as s:
            short, _ = bg_session.ensure_session(cwd=tmp, model="m", name="n", prompt_file=prompt, lead="Lead",
                                         scratch_only=True)
        text = read(prompt)
        check("launched", short == "deadbeef" and len(s.spawned) == 1)
        check("scratch_only passed through", s.spawned and s.spawned[0]["scratch_only"] is True)
        check("section added with the parent named",
              HEADING in text and "handed off from `Launcher session`" in text, text)

        placed = write(os.path.join(tmp, "q.txt"), "Body\n" + bg_session.duplicate_check_section([])
                       + "\n## Tail that stays last\n")
        with Stubbed(AGENTS):
            bg_session.ensure_session(cwd=tmp, model="m", name="n", prompt_file=placed)
        text = read(placed)
        check("a section the launcher placed is kept where it is",
              text.count(HEADING) == 1 and text.rstrip().endswith("## Tail that stays last"), text)


if __name__ == "__main__":
    test_fresh_launch_lists_peers()
    test_resume_me_tail_stays_last()
    test_orphan_wake_note_carries_the_launch_check()
    test_cap()
    test_every_fresh_launch_gets_it()
    test_resume_is_left_alone()
    test_direct_launch_gets_it()
    print(f"\n{'ALL PASS' if not failures else f'{len(failures)} FAILED: {failures}'}")
    sys.exit(1 if failures else 0)
