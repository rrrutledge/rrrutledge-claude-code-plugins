"""Tests for the wake note run-poller sends a woken orphan session once it is reachable.

Every test stubs the session helpers, so nothing launches claude or touches real sessions.
Run directly:
    python plugins/drainer/tests/test_orphan_wake.py
"""
import os
import shutil
import sys
import tempfile
import threading
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT = os.path.abspath(os.path.join(HERE, ".."))
SCRIPTS = os.path.join(PLUGIN_ROOT, "skills", "drainer", "scripts")

sys.path.insert(0, SCRIPTS)  # run-poller imports its siblings by bare name
from load_script import load_poller  # noqa: E402
poller = load_poller()
import provider_base  # noqa: E402

failures = []


def check(name, got, want):
    if got == want:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}\n         got:  {got!r}\n         want: {want!r}")
        failures.append(name)


print("delivering the wake note")
fakes = ((provider_base, "session_address"), (provider_base, "send_note"), (poller.launching, "_notes_in_transcript"))
saved = [(module, n, getattr(module, n)) for module, n in fakes]
real_live_agent = provider_base.live_agent
tmp = tempfile.mkdtemp(prefix="test-orphan-wake-")
try:
    notes_seen = {"guid-b": 1}  # b's note already landed; the others hold none yet
    sent = []
    poller.launching._notes_in_transcript = lambda guid: notes_seen.get(guid, 0)
    provider_base.live_agent = lambda short, agents: next((a for a in agents if a["id"] == short), None)
    # c is listed but has no inbox yet; d is not listed at all.
    provider_base.session_address = lambda short, agents: (
        ("pipe-" + short, None) if short != "c" and provider_base.live_agent(short, agents) else None)
    messages = []
    provider_base.send_note = lambda address, message, cwd: sent.append(address) or messages.append(message) or True
    now = datetime.now(timezone.utc)
    agents = [{"id": short, "sessionId": "guid-" + short, "pid": 1} for short in "abc"]
    poller.launching.owe_wake_note(tmp, "a", {"session_id": "guid-a", "_id": "orphan-a", "waiting": False}, agents,
                         ("guid-a", 0))
    poller.launching.owe_wake_note(tmp, "w", {"session_id": "guid-w", "_id": "orphan-w", "waiting": True}, agents, ("guid-w", 0))
    owed = poller.launching.load_wake_notes_owed(tmp)
    check("a session waiting on Russell is owed none", sorted(owed), ["a"])
    with open(owed["a"]["note_file"], encoding="utf-8") as f:
        check("owing writes session-mgr's orphan wake note to a file", f.read(),
              poller.capacity.bg_session.orphan_wake_note(agents))
    check("with the baseline read before the wake", owed["a"]["notes"], 0)
    owed.update({short: {"session_id": "guid-" + short, "item": "orphan-" + short, "note_file": "n.md",
                         "woken_at": now.isoformat(), "notes": 0}
                 for short in "bc"})
    expired_note = os.path.join(tmp, "wake-d.md")
    open(expired_note, "w").close()
    owed["d"] = {"session_id": "guid-d", "item": "orphan-d", "note_file": expired_note,
                 "woken_at": (now - timedelta(hours=1)).isoformat(), "notes": 0}
    owed["junk"] = "x"
    poller.write_json_atomic(os.path.join(tmp, poller.launching.WAKE_NOTES_OWED_FILE), owed)
    owed_file = os.path.join(tmp, poller.launching.WAKE_NOTES_OWED_FILE)
    with open(owed_file, encoding="utf-8") as f:
        before = f.read()
    awaiting = poller.launching.sessions_awaiting_wake_note
    check("awaiting: the unexpired entries whose note hasn't landed, listed or not", awaiting(tmp, agents, now),
          {"a", "c"})
    check("and the same with no scan", awaiting(tmp, None, now), {"a", "c"})
    check("none once they are all past the limit", awaiting(tmp, agents, now + poller.launching.WAKE_NOTE_TTL * 2),
          set())
    notes_seen["guid-resumed"] = 1
    check("a session now under a new id is checked in that transcript",
          awaiting(tmp, [{"id": "a", "sessionId": "guid-resumed", "pid": 1}], now), {"c"})
    with open(owed_file, encoding="utf-8") as f:
        check("asking changes nothing", (f.read() == before, os.path.exists(expired_note)), (True, True))
    check("no record, nothing awaiting", awaiting(os.path.join(tmp, "absent"), None, now), set())
    poller.launching.deliver_wake_notes(tmp, ".", agents, now, 1)
    check("a reachable session gets the note", sent, [("pipe-a", None)])
    check("it is sent a short pointer to the note's file",
          messages and messages[0].startswith(poller.launching.WAKE_MARK) and owed["a"]["note_file"].replace("\\", "/")
          in messages[0], True)
    left = poller.launching.load_wake_notes_owed(tmp)
    check("the sent one waits to show up, the unreachable one stays owed, the landed, expired and malformed ones are dropped",
          sorted(left), ["a", "c"])
    check("the expired one's note file is removed", os.path.exists(expired_note), False)
    poller.launching.deliver_wake_notes(tmp, ".", agents, now, 1)
    check("a confirmed send isn't repeated while it waits to show up", sent, [("pipe-a", None)])
    notes_seen["guid-a"] = 1
    poller.launching.deliver_wake_notes(tmp, ".", agents, now, 1)
    check("once it shows up it leaves the owed list", sorted(poller.launching.load_wake_notes_owed(tmp)), ["c"])

    print("\nmany owed at once")
    many = [f"m{n}" for n in range(12)]
    agents = [{"id": short, "sessionId": "guid-" + short, "pid": 1} for short in [*many, "late"]]

    def owe(short):
        poller.launching.owe_wake_note(tmp, short, {"session_id": "guid-" + short, "_id": "orphan-" + short}, agents,
                                       ("guid-" + short, 0))

    threads = [threading.Thread(target=owe, args=(short,)) for short in many]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    check("sessions resumed beside each other are all owed one", sorted(set(poller.launching.load_wake_notes_owed(tmp)) - {"c"}),
          sorted(many))
    poller.sessions.all_agents = lambda rt: agents
    cfg = {"runtime_dir": tmp, "target_reviewable": 1, "worker_model": "sonnet", "providers": []}
    sent.clear()
    poller.dispatch.dispatch_pass(cfg, {}, ".", ".", [])
    check("a pass sends one", len(sent), 1)
    owe("again")
    poller.launching._change_wake_notes_owed(
        tmp, lambda owed: owed["again"].update(woken_at=(now - timedelta(hours=1)).isoformat()))
    provider_base.send_note = lambda address, message, cwd: (
        sent.append(address) or (len(sent) > 2 or owe("late") or owe("again")) or True)
    poller.dispatch.dispatch_pass({**cfg, "wake_note_sends": float("inf")}, {}, ".", ".", [])
    check("one told to send them all sends the rest", len(sent), 12)
    left = poller.launching.load_wake_notes_owed(tmp)
    check("and one owed meanwhile is kept", "sent" in left["late"], False)
    check("as is a second wake's, whose first note expired",
          (left["again"]["woken_at"] >= now.isoformat(), os.path.exists(left["again"]["note_file"])), (True, True))
finally:
    for module, n, v in saved:
        setattr(module, n, v)
    provider_base.live_agent = real_live_agent
    shutil.rmtree(tmp, ignore_errors=True)


if failures:
    print(f"\n{len(failures)} FAILED: {failures}")
    sys.exit(1)
print("\nall passed")
