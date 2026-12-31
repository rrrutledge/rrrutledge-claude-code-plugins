"""Tests for the work record and the launch-time hand-over: a launch names its work by a key, session-mgr
records it there, answers who holds each key now (following resumes and handoffs), hands a note to a
running holder instead of launching, and launches as usual otherwise. Also ensure-session's --work /
--note front end and its exit code.

Run directly: python plugins/session-mgr/tests/test_hand_over.py
"""
import datetime
import importlib.util
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.abspath(os.path.join(HERE, "..", "skills", "resume-sessions", "scripts"))
sys.path.insert(0, SCRIPTS)
import bg_session  # noqa: E402

bg_session.PAUSED_PATH = os.path.join(tempfile.mkdtemp(), "paused.json")  # not the machine's record
spec = importlib.util.spec_from_file_location("ensure_session_cli", os.path.join(SCRIPTS, "ensure-session.py"))
ensure_session_cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ensure_session_cli)

failures = []


def check(name, got, want):
    if got == want:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}\n         got:  {got!r}\n         want: {want!r}")
        failures.append(name)


KEY = "test:work"
LAUNCHED = "aaaa1111-launch"
RESUMED = "bbbb2222-resumed"
HANDOFF = "cccc3333-handoff"
OTHER = "dddd4444-other"
NEW = "eeee5555"
live = set()
sent, spawned = [], []
deliver = [True]
mute = set()  # live sessions with no messaging address
real = {n: getattr(bg_session, n) for n in ("claude_agents", "session_address", "send_note", "spawn_bg",
                                            "add_duplicate_check", "write_receipt", "WORK_STARTING", "_session_record")}
waiting = {}  # live session -> seconds it has waited at a prompt, None when its record can't be read
bg_session.claude_agents = lambda: [
    {"sessionId": s, "pid": 1, "name": f"n-{s}",
     **({"status": "waiting", "waitingFor": "permission prompt"} if s in waiting else {"status": "idle"})}
    for s in live]
bg_session._session_record = lambda a: ({} if waiting.get(a["sessionId"]) is None else {
    "statusUpdatedAt": (time.time() - waiting[a["sessionId"]]) * 1000, "bridgeSessionId": "session_x"})
bg_session.session_address = lambda ident, agents: (
    (f"pipe-{ident}", None) if ident in live and ident not in mute else None)
bg_session.send_note = lambda address, note, cwd: sent.append((address[0], note)) or deliver[0]
bg_session.spawn_bg = lambda seed, model, cwd, name, **k: spawned.append(name) or NEW
bg_session.add_duplicate_check = lambda path, **_: None
bg_session.write_receipt = lambda anchor, short_id: short_id
bg_session.WORK_STARTING = datetime.timedelta(0)  # a launch is past starting at once, except where a test says


def reset(*sessions, work=()):
    """Live sessions `sessions`, and the work record holding exactly `work` (session, own_only) on KEY."""
    live.clear()
    live.update(sessions)
    sent.clear()
    spawned.clear()
    mute.clear()
    waiting.clear()
    deliver[0] = True
    bg_session._update_paused(lambda d: d.update(work={}, handoffs={}, successors={}, paused={}))
    for session, own_only in work:
        bg_session.record_work(KEY, session, own_only)


def holders():
    return bg_session.work_holders("test:", bg_session.claude_agents())


def receipt(path):
    try:
        with open(path + ".session", encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None


def go(**kw):
    return bg_session.ensure_session(cwd=tmp, model="sonnet", name="t", prompt_file=brief, **kw)


tmp = tempfile.mkdtemp(prefix="hand-over-")
brief = os.path.join(tmp, "brief.md")
open(brief, "w").close()
os.environ.pop("CLAUDE_CODE_SESSION_ID", None)

try:
    print("work_holders: who holds a key now")
    reset(LAUNCHED, work=[(LAUNCHED, False)])
    check("the launched session, live", holders(), {KEY: (LAUNCHED, "live")})
    reset(work=[(LAUNCHED, False)])
    check("ended -> nothing holds it", holders(), {})
    bg_session.record_resume(LAUNCHED, continued_as=RESUMED)
    live.add(RESUMED)
    check("a resume continues it", holders(), {KEY: (RESUMED, "live")})
    bg_session.record_handoff(RESUMED, HANDOFF)
    live.clear()
    live.add(HANDOFF)
    check("a live handoff holds it once its launcher ended", holders(), {KEY: (HANDOFF, "handoff")})
    live.add(RESUMED)
    check("the live launcher holds it over its handoff", holders(), {KEY: (RESUMED, "live")})
    live.clear()
    bg_session.record_pause(HANDOFF, "h", tmp)
    check("paused down its handoffs", holders(), {KEY: (HANDOFF, "paused")})
    reset(HANDOFF, work=[(LAUNCHED, True)])
    bg_session.record_handoff(LAUNCHED, HANDOFF)
    check("own_only: a handoff never holds it", holders(), {})
    reset(LAUNCHED, OTHER, work=[(LAUNCHED, False), (OTHER, False)])
    check("two live launches: the earlier holds it", holders(), {KEY: (LAUNCHED, "live")})
    reset(OTHER, work=[(LAUNCHED, False), (OTHER, False)])
    bg_session.record_pause(LAUNCHED, "l", tmp)
    check("a live launch beats an earlier paused one", holders(), {KEY: (OTHER, "live")})
    bg_session.WORK_STARTING = datetime.timedelta(minutes=5)
    reset(work=[(LAUNCHED, False)])
    check("a launch still starting holds it, listed or not", holders(), {KEY: (LAUNCHED, "starting")})
    bg_session.WORK_STARTING = datetime.timedelta(0)
    check("other prefixes are left out", bg_session.work_holders("other:", []), {})

    print("\nlaunch with work and a note: a running holder gets the note and nothing starts")
    reset(LAUNCHED, work=[(LAUNCHED, False)])
    check("returns HANDED and the holder", go(work=KEY, note="N"), (bg_session.HANDED, LAUNCHED))
    check("one note, to the holder", sent, [(f"pipe-{LAUNCHED}", "N")])
    check("no session started", spawned, [])
    check("the receipt names the holder", receipt(brief), LAUNCHED)
    reset(HANDOFF, work=[(LAUNCHED, False)])
    bg_session.record_handoff(LAUNCHED, HANDOFF)
    check("a live handoff takes the note", go(work=KEY, note="N"), (bg_session.HANDED, HANDOFF))

    reset(HANDOFF, OTHER, work=[(LAUNCHED, False)])
    bg_session.record_handoff(LAUNCHED, HANDOFF)
    bg_session.record_handoff(LAUNCHED, OTHER)
    check("of two live handoffs, the one work_holders names takes it",
          go(work=KEY, note="N"), (bg_session.HANDED, holders()[KEY][0]))

    print("\nlaunch with work: otherwise it launches and records the key")
    reset()
    check("nobody holds it -> launched", go(work=KEY, note="N"), (NEW, NEW))
    check("no note sent", sent, [])
    check("the launch now holds the key", bg_session.work_holders("test:", [{"sessionId": NEW, "pid": 1}]),
          {KEY: (NEW, "live")})
    reset(LAUNCHED, work=[(LAUNCHED, False)])
    deliver[0] = False
    check("undelivered -> launched in the same call", go(work=KEY, note="N"), (NEW, NEW))
    check("after one attempt", len(sent), 1)
    live.add(NEW)
    check("the holder that refused keeps the work", holders(), {KEY: (LAUNCHED, "live")})
    reset(LAUNCHED, work=[(LAUNCHED, False)])
    mute.add(LAUNCHED)
    check("a live holder with no address -> launched", (go(work=KEY, note="N")[0], sent), (NEW, []))
    bg_session.WORK_STARTING = datetime.timedelta(minutes=5)
    reset(LAUNCHED, work=[(LAUNCHED, False)])
    check("a holder still starting, reachable -> the note", go(work=KEY, note="N"), (bg_session.HANDED, LAUNCHED))
    reset(work=[(LAUNCHED, False)])
    check("a holder still starting, not listed yet -> launched", (go(work=KEY, note="N")[0], sent), (NEW, []))
    reset(LAUNCHED, work=[(LAUNCHED, False)])
    waiting[LAUNCHED] = 600
    check("one still starting can be stuck", [f["id"] for f in bg_session.stuck_holders(KEY)], [LAUNCHED])
    bg_session.WORK_STARTING = datetime.timedelta(0)
    reset(LAUNCHED, work=[(LAUNCHED, False)])
    check("work with no note -> no note, a launch", (go(work=KEY)[0], sent), (NEW, []))
    reset(LAUNCHED)
    check("no work -> no note, a launch, nothing recorded", (go(note="N")[0], sent, holders()), (NEW, [], {}))

    print("\na holder stuck at a prompt only Russell can answer")
    reset(LAUNCHED, work=[(LAUNCHED, False)])
    check("an idle holder isn't stuck", bg_session.stuck_holders(KEY), [])
    waiting[LAUNCHED] = 10
    check("nor one that just stopped at a prompt", bg_session.stuck_holders(KEY), [])
    waiting[LAUNCHED] = None
    check("nor one whose record can't be read", bg_session.stuck_holders(KEY), [])
    waiting[LAUNCHED] = 600
    [facts] = bg_session.stuck_holders(KEY)
    check("its facts", (facts.get("id"), facts.get("name"), facts.get("waiting_for"), facts.get("link")),
          (LAUNCHED, f"n-{LAUNCHED}", "permission prompt", "https://claude.ai/code/session_x"))
    check("when it stopped", abs(time.time() - facts.get("since", 0) - 600) < 5, True)
    check("the drainer still sees it as live", holders(), {KEY: (LAUNCHED, "live")})
    check("a note still goes to it when it is the only one", go(work=KEY, note="N"), (bg_session.HANDED, LAUNCHED))
    check("a launch with no note starts beside it", go(work=KEY)[0], NEW)
    live.add(OTHER)
    bg_session.record_work(KEY, OTHER)
    check("a later holder that can act -> not stuck", bg_session.stuck_holders(KEY), [])
    check("and it gets the note", go(work=KEY, note="N"), (bg_session.HANDED, OTHER))
    waiting.clear()
    check("once answered, the earlier one gets it again", go(work=KEY, note="N"), (bg_session.HANDED, LAUNCHED))
    reset(HANDOFF, work=[(LAUNCHED, False)])
    bg_session.record_handoff(LAUNCHED, HANDOFF)
    waiting[HANDOFF] = 600
    check("a stuck handoff counts too", [f["id"] for f in bg_session.stuck_holders(KEY)], [HANDOFF])
    waiting.clear()
    live.add(LAUNCHED)
    waiting[LAUNCHED] = 600
    check("a stuck session keeps a note from its handoff, which may hold only part of the work",
          go(work=KEY, note="N"), (bg_session.HANDED, LAUNCHED))
    check("so the work counts as stuck", [f["id"] for f in bg_session.stuck_holders(KEY)], [LAUNCHED])
    reset(LAUNCHED, OTHER, work=[(LAUNCHED, False), (OTHER, False)])
    waiting.update({LAUNCHED: 600, OTHER: 300})
    check("every stuck holder is named, the earlier launch first",
          [f["id"] for f in bg_session.stuck_holders(KEY)], [LAUNCHED, OTHER])
    check("nothing holds the key -> not stuck", bg_session.stuck_holders("test:none"), [])

    print("\nensure-session --work: exit 3 on a hand-over, 0 on a launch")
    note = os.path.join(tmp, "note.txt")
    with open(note, "w", encoding="utf-8") as f:
        f.write("Take this call.\n")
    args = ["--title", "t", "--cwd", tmp, "--prompt-file", brief, "--model", "sonnet", "--keep-open",
            "--work", KEY, "--note", note]
    reset(HANDOFF, work=[(HANDOFF, False)])
    check("handed -> 3", ensure_session_cli.main(args), 3)
    check("the note file's text was sent", sent[-1][1], "Take this call.")
    reset()
    check("launched -> 0", ensure_session_cli.main(args), 0)
    check("--note without --work is refused", ensure_session_cli.main(args[:-4] + args[-2:]), 1)
    check("--note with --resume-me is refused",
          ensure_session_cli.main([a for a in args if a != "--keep-open"] + ["--resume-me"]), 1)
    check("--work with --resume is refused", ensure_session_cli.main(["--resume", LAUNCHED, "--work", KEY]), 1)
finally:
    for n, f in real.items():
        setattr(bg_session, n, f)

if failures:
    print(f"\n{len(failures)} failure(s)")
    sys.exit(1)
print("\nall passed")
