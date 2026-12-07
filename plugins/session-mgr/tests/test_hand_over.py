"""Tests for the launch-time hand-over: a launch given the receipts of sessions already on the same work
hands its note to the live one carrying it (following resumes and handoffs), starts nothing on a
verified delivery, and launches as usual otherwise. Also spawn-session's --hand-to / --note front end
and its exit code.

Run directly: python plugins/session-mgr/tests/test_hand_over.py
"""
import importlib.util
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.abspath(os.path.join(HERE, "..", "skills", "resume-sessions", "scripts"))
sys.path.insert(0, SCRIPTS)
import bg_session  # noqa: E402

bg_session.PAUSED_PATH = os.path.join(tempfile.mkdtemp(), "paused.json")  # not the machine's record
spec = importlib.util.spec_from_file_location("spawn_session", os.path.join(SCRIPTS, "spawn-session.py"))
spawn_session = importlib.util.module_from_spec(spec)
spec.loader.exec_module(spawn_session)

failures = []


def check(name, got, want):
    if got == want:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}\n         got:  {got!r}\n         want: {want!r}")
        failures.append(name)


LAUNCHED = "aaaa1111-launch"
RESUMED = "bbbb2222-resumed"
HANDOFF = "cccc3333-handoff"
live = set()
sent, spawned = [], []
deliver = [True]
real = {n: getattr(bg_session, n) for n in ("claude_agents", "session_address", "send_note", "spawn_bg",
                                            "add_duplicate_check", "write_receipt")}
bg_session.claude_agents = lambda: [{"sessionId": s, "pid": 1} for s in live]
mute = set()  # live sessions with no messaging address
bg_session.session_address = lambda ident, agents: (
    (f"pipe-{ident}", None) if ident in live and ident not in mute else None)
bg_session.send_note = lambda address, note, cwd: sent.append((address[0], note)) or deliver[0]
bg_session.spawn_bg = lambda seed, model, cwd, name, **k: spawned.append(name) or "eeee5555"
bg_session.add_duplicate_check = lambda path, parent_id=None: None
bg_session.write_receipt = lambda anchor, short_id: short_id


def reset(*sessions):
    live.clear()
    live.update(sessions)
    sent.clear()
    spawned.clear()
    deliver[0] = True


def receipt(path):
    try:
        with open(path + ".session", encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None


tmp = tempfile.mkdtemp(prefix="hand-over-")
brief = os.path.join(tmp, "brief.md")
open(brief, "w").close()
os.environ.pop("CLAUDE_CODE_SESSION_ID", None)

try:
    print("launch with hand_to: a live holder gets the note and nothing starts")
    reset(LAUNCHED)
    got = bg_session.launch(cwd=tmp, model="sonnet", name="t", prompt_file=brief, hand_to=[LAUNCHED], note="N")
    check("returns HANDED and the holder", got, (bg_session.HANDED, LAUNCHED))
    check("one note, to the holder", sent, [(f"pipe-{LAUNCHED}", "N")])
    check("no session started", spawned, [])
    check("the receipt names the holder", receipt(brief), LAUNCHED)

    print("\nlaunch with hand_to: the holder is found through a resume and a handoff")
    bg_session.record_resume(LAUNCHED, continued_as=RESUMED)
    reset(RESUMED)
    check("a resumed session holds it", bg_session.launch(cwd=tmp, model="sonnet", name="t", prompt_file=brief,
                                                          hand_to=[LAUNCHED], note="N"), (bg_session.HANDED, RESUMED))
    bg_session.record_handoff(RESUMED, HANDOFF)
    reset(HANDOFF)
    check("the session it handed off to holds it",
          bg_session.launch(cwd=tmp, model="sonnet", name="t", prompt_file=brief, hand_to=[LAUNCHED], note="N"),
          (bg_session.HANDED, HANDOFF))

    print("\nlaunch with hand_to: no live holder, or an undelivered note, launches as usual")
    reset()
    check("nobody live -> launched", bg_session.launch(cwd=tmp, model="sonnet", name="t", prompt_file=brief,
                                                       hand_to=[LAUNCHED], note="N"), ("eeee5555", "eeee5555"))
    check("no note sent", sent, [])
    reset(HANDOFF)
    deliver[0] = False
    check("undelivered -> launched in the same call",
          bg_session.launch(cwd=tmp, model="sonnet", name="t", prompt_file=brief, hand_to=[LAUNCHED], note="N"),
          ("eeee5555", "eeee5555"))
    check("after one attempt", len(sent), 1)
    reset(RESUMED, HANDOFF)
    mute.add(RESUMED)
    check("a live holder with no address -> launched, not handed past it to its handoff",
          (bg_session.launch(cwd=tmp, model="sonnet", name="t", prompt_file=brief, hand_to=[LAUNCHED],
                             note="N")[0], sent), ("eeee5555", []))
    mute.clear()
    reset(LAUNCHED)
    check("no hand_to -> no note, a launch", (bg_session.launch(cwd=tmp, model="sonnet", name="t",
                                                                prompt_file=brief)[0], sent), ("eeee5555", []))

    print("\nspawn-session --hand-to: exit 3 on a hand-over, 0 on a launch")
    note = os.path.join(tmp, "note.txt")
    with open(note, "w", encoding="utf-8") as f:
        f.write("Take this call.\n")
    args = ["--title", "t", "--cwd", tmp, "--prompt-file", brief, "--model", "sonnet", "--keep-open",
            "--hand-to", LAUNCHED, "--note", note]
    reset(HANDOFF)
    check("handed -> 3", spawn_session.main(args), 3)
    check("the note file's text was sent", sent[-1][1], "Take this call.")
    reset()
    check("launched -> 0", spawn_session.main(args), 0)
    check("--hand-to without --note is refused", spawn_session.main(args[:-2]), 1)
    check("--hand-to with --resume-me is refused", spawn_session.main([a for a in args if a != "--keep-open"] + ["--resume-me"]), 1)
finally:
    for n, f in real.items():
        setattr(bg_session, n, f)

if failures:
    print(f"\n{len(failures)} failure(s)")
    sys.exit(1)
print("\nall passed")
