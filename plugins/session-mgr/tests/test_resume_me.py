"""Tests for ensure-session.py --resume-me: the launcher appends the resume-the-launcher instruction to
the brief, once, and refuses the launches it does not fit.

Runs in-process with the `claude --bg` launch stubbed, so nothing is launched.
Run directly: python plugins/session-mgr/tests/test_resume_me.py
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

bg_session.PAUSED_PATH = os.path.join(tempfile.mkdtemp(), "paused.json")  # handoff links stay off the machine's record

launch_marker.session_registry.REGISTRY_DIR = tempfile.mkdtemp()
launch_marker.session_registry.REGISTRY_PATH = os.path.join(launch_marker.session_registry.REGISTRY_DIR, "live-sessions.json")

spec = importlib.util.spec_from_file_location("ensure_session_cli", os.path.join(SCRIPTS, "ensure-session.py"))
ensure_session_cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ensure_session_cli)

GUID = "11111111-2222-3333-4444-555555555555"
failures = []


def check(name, condition, detail=""):
    print(f"  {'PASS' if condition else 'FAIL'}: {name}" + (f" - {detail}" if detail and not condition else ""))
    if not condition:
        failures.append(name)


def run(argv, session_id=GUID):
    """ensure_session_cli.main with the launch stubbed and $CLAUDE_CODE_SESSION_ID set to session_id
    (unset when None). Returns (rc, launched briefs)."""
    launched = []
    real_launch, real_env = ensure_session_cli.ensure_session, os.environ.get("CLAUDE_CODE_SESSION_ID")
    real_agents = ensure_session_cli.bg_session.claude_agents
    ensure_session_cli.bg_session.claude_agents = lambda: None
    ensure_session_cli.ensure_session = lambda **kw: launched.append(kw.get("brief")) or ("deadbeef", "receipt")
    if session_id:
        os.environ["CLAUDE_CODE_SESSION_ID"] = session_id
    else:
        os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
    try:
        rc = ensure_session_cli.main(argv)
    finally:
        ensure_session_cli.ensure_session = real_launch
        ensure_session_cli.bg_session.claude_agents = real_agents
        if real_env is None:
            os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
        else:
            os.environ["CLAUDE_CODE_SESSION_ID"] = real_env
    return rc, launched


def test_appends_resume_command_once():
    print("test: --resume-me appends the launcher's resume command to the brief, once")
    with tempfile.TemporaryDirectory() as tmp:
        brief = os.path.join(tmp, "handoff-form.md")
        with open(brief, "w", encoding="utf-8") as f:
            f.write("# Fill the form\n")
        argv = ["--title", "Fill form", "--cwd", tmp, "--brief", brief, "--model", "m", "--resume-me"]
        rc, launched = run(argv)
        rc2, _ = run(argv)
        text = open(brief, encoding="utf-8").read()
        check("exit 0", rc == 0 and rc2 == 0, f"{rc} {rc2}")
        check("launched from the brief itself", launched == [os.path.abspath(brief)], launched)
        check("brief keeps its body", text.startswith("# Fill the form"))
        check("brief carries the resume command", f"--resume {GUID}" in text and "ensure-session.py" in text, text)
        check("resume runs in the launcher's own directory",
              f'--cwd "{os.getcwd().replace(chr(92), "/")}"' in text, text)
        check("appended only once", text.count(ensure_session_cli.RESUME_ME_HEADING) == 1)
        check("brief asks for Russell's remaining steps in the report", "`Russell still to do:`" in text, text)


def test_command_carries_wake_note():
    print("test: --resume-me writes a wake note and the resume command passes it as --prompt-file")
    with tempfile.TemporaryDirectory() as tmp:
        brief = os.path.join(tmp, "handoff-form.md")
        with open(brief, "w", encoding="utf-8") as f:
            f.write("# Fill the form\n")
        rc, _ = run(["--title", "Fill form", "--cwd", tmp, "--brief", brief, "--model", "m", "--resume-me"])
        note = os.path.abspath(brief) + ".resume-note.md"
        text = open(brief, encoding="utf-8").read()
        check("exit 0", rc == 0, rc)
        check("note file written beside the brief", os.path.isfile(note), note)
        body = open(note, encoding="utf-8").read() if os.path.isfile(note) else ""
        check("note names the launched session and says the wait is over",
              "Fill form" in body and "your wait is over" in body, body)
        report = ".tmp/handoff-form.md.report.md"
        check("brief tells the launched session to write its report in its own working directory",
              f"`{report}`" in text, text)
        check("resume command adds that report to the note", f'--report-file "{report}"' in text, text)
        check("resume command passes the note as the follow-up prompt",
              f'--prompt-file "{note.replace(chr(92), "/")}"' in text, text)


def test_schedule_resume_note_option():
    print("test: schedule-resume's by-hand path takes a note file")
    spec = importlib.util.spec_from_file_location("schedule_resume", os.path.join(SCRIPTS, "schedule-resume.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    bare = mod.resume_command(GUID, os.getcwd())
    withnote = mod.resume_command(GUID, os.getcwd(), note_file="/x/note.md")
    check("no note -> no --prompt-file", "--prompt-file" not in bare, bare)
    check("note -> --prompt-file", '--prompt-file "' in withnote and "note.md" in withnote, withnote)


def test_refusals():
    print("test: --resume-me refuses a resume launch, a prompt-file launch, and a missing session id")
    with tempfile.TemporaryDirectory() as tmp:
        brief = os.path.join(tmp, "b.md")
        with open(brief, "w", encoding="utf-8") as f:
            f.write("# b\n")
        rc, launched = run(["--cwd", tmp, "--resume", GUID, "--resume-me"])
        check("resume launch -> 1, nothing launched", rc == 1 and not launched, rc)
        rc, launched = run(["--title", "t", "--cwd", tmp, "--prompt-file", brief, "--model", "m", "--resume-me"])
        check("prompt-file launch -> 1, nothing launched", rc == 1 and not launched, rc)
        rc, launched = run(["--title", "t", "--cwd", tmp, "--brief", brief, "--model", "m", "--resume-me"],
                           session_id=None)
        check("no session id -> 1, nothing launched", rc == 1 and not launched, rc)
        check("brief untouched by the refusals", open(brief, encoding="utf-8").read() == "# b\n")


if __name__ == "__main__":
    test_appends_resume_command_once()
    test_command_carries_wake_note()
    test_schedule_resume_note_option()
    test_refusals()
    print(f"\n{'ALL PASS' if not failures else f'{len(failures)} FAILED: {failures}'}")
    sys.exit(1 if failures else 0)
