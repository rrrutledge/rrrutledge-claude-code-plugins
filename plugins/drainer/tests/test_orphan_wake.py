"""Tests for the wake note run-poller sends a woken orphan session once it is reachable.

Every test stubs the session helpers, so nothing launches claude or touches real sessions.
Run directly:
    python plugins/drainer/tests/test_orphan_wake.py
"""
import importlib.util
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT = os.path.abspath(os.path.join(HERE, ".."))
SCRIPTS = os.path.join(PLUGIN_ROOT, "skills", "drainer", "scripts")
POLLER = os.path.join(SCRIPTS, "run-poller.py")

sys.path.insert(0, SCRIPTS)  # run-poller imports its siblings by bare name
spec = importlib.util.spec_from_file_location("run_poller", POLLER)
poller = importlib.util.module_from_spec(spec)
spec.loader.exec_module(poller)

failures = []


def check(name, got, want):
    if got == want:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}\n         got:  {got!r}\n         want: {want!r}")
        failures.append(name)


print("delivering the wake note")
names = ("live_agent", "session_address", "send_note", "record_note", "_notes_in_transcript")
saved = {n: getattr(poller, n) for n in names}
tmp = tempfile.mkdtemp(prefix="test-orphan-wake-")
try:
    notes_seen = {"guid-b": 1}  # b's note already landed; the others hold none yet
    sent, noted = [], []
    poller._notes_in_transcript = lambda guid: notes_seen.get(guid, 0)
    poller.live_agent = lambda short, agents: next((a for a in agents if a["id"] == short), None)
    # c is listed but has no inbox yet; d is not listed at all.
    poller.session_address = lambda short, agents: (
        ("pipe-" + short, None) if short != "c" and poller.live_agent(short, agents) else None)
    messages = []
    poller.send_note = lambda address, message, cwd: sent.append(address) or messages.append(message) or True
    poller.record_note = lambda guid, n: noted.append((guid, n))
    now = datetime.now(timezone.utc)
    agents = [{"id": short, "sessionId": "guid-" + short, "pid": 1} for short in "abc"]
    poller.owe_wake_note(tmp, "a", {"session_id": "guid-a", "_id": "orphan-a"}, agents, ("guid-a", 0, 3))
    owed = poller._load_wake_notes_owed(tmp)
    with open(owed["a"]["note_file"], encoding="utf-8") as f:
        check("owing writes session-mgr's orphan wake note to a file", f.read(),
              poller.bg_session.orphan_wake_note(agents))
    check("with the baseline read before the wake", (owed["a"]["notes"], owed["a"]["typed"]), (0, 3))
    owed.update({short: {"session_id": "guid-" + short, "item": "orphan-" + short, "note_file": "n.md",
                         "woken_at": now.isoformat(), "notes": 0, "typed": typed}
                 for short, typed in (("b", 4), ("c", 0))})
    expired_note = os.path.join(tmp, "wake-d.md")
    open(expired_note, "w").close()
    owed["d"] = {"session_id": "guid-d", "item": "orphan-d", "note_file": expired_note,
                 "woken_at": (now - timedelta(hours=1)).isoformat(), "notes": 0}
    owed["junk"] = "x"
    poller.write_json_atomic(os.path.join(tmp, poller.WAKE_NOTES_OWED_FILE), owed)
    poller.deliver_wake_notes(tmp, ".", agents, now)
    check("a reachable session gets the note", sent, [("pipe-a", None)])
    check("it is sent a short pointer to the note's file",
          messages and messages[0].startswith(poller.WAKE_MARK) and owed["a"]["note_file"].replace("\\", "/")
          in messages[0], True)
    check("a note already in the transcript is logged with the count as of the wake, not sent again",
          noted, [("guid-b", 4)])
    left = poller._load_wake_notes_owed(tmp)
    check("the sent one waits to show up, the unreachable one stays owed, the expired and malformed ones are dropped",
          sorted(left), ["a", "c"])
    check("the expired one's note file is removed", os.path.exists(expired_note), False)
    poller.deliver_wake_notes(tmp, ".", agents, now)
    check("a confirmed send isn't repeated while it waits to show up", sent, [("pipe-a", None)])
    notes_seen["guid-a"] = 1
    poller.deliver_wake_notes(tmp, ".", agents, now)
    check("once it shows up it is logged with the count as of the wake", noted[-1], ("guid-a", 3))
    check("and leaves the owed list", sorted(poller._load_wake_notes_owed(tmp)), ["c"])
finally:
    for n, v in saved.items():
        setattr(poller, n, v)
    shutil.rmtree(tmp, ignore_errors=True)


if failures:
    print(f"\n{len(failures)} FAILED: {failures}")
    sys.exit(1)
print("\nall passed")
