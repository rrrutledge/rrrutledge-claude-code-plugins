"""Tests for run-poller's handling of woken orphan sessions: the batched judge call that sorts retired
sessions labeled done into finished and waiting, and the wake note a woken session receives once reachable.

Every test stubs the claude call and the session helpers, so nothing launches claude or touches real
sessions.
Run directly:
    python plugins/drainer/tests/test_orphan_wake.py
"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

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


CFG = {"background_config_dir": "", "triage_model": "haiku"}


def item(iid, sid="11111111-aaaa"):
    return {"_id": iid, "_source": "orphan-sessions", "session_id": sid, "name": iid,
            "recent": [{"from": "user", "text": "order the bedsheets"},
                       {"from": "session", "text": "Waiting on checkout."}]}


def replying(stdout, returncode=0, stderr=""):
    """A stand-in for run_subprocess_bounded that records the prompt and returns one result."""
    calls = []

    def fake(args, input=None, **kw):
        calls.append(input)
        return SimpleNamespace(stdout=stdout, stderr=stderr, returncode=returncode, timed_out=False)
    return fake, calls


def envelope(result):
    return json.dumps({"type": "result", "is_error": False, "result": result})


saved_run = poller.run_subprocess_bounded
try:
    print("judging retired done orphans")
    a, b, c = item("orphan-a"), item("orphan-b"), item("orphan-c")
    fake, calls = replying(envelope(json.dumps([
        {"id": "orphan-a", "verdict": "finished", "needs": ""},
        {"id": "orphan-b", "verdict": "waiting", "needs": "Check out the cart"},
        {"id": "orphan-c", "verdict": "maybe"}])))
    poller.run_subprocess_bounded = fake
    verdicts, held = poller.judge_orphans([a, b, c], ".", CFG, poller.UsageBreaker())
    check("one call for the whole batch", len(calls), 1)
    check("the excerpt reaches the judge", "order the bedsheets" in calls[0], True)
    check("finished verdict", verdicts.get("orphan-a"), {"verdict": "finished", "needs": ""})
    check("waiting verdict carries the need", verdicts.get("orphan-b"),
          {"verdict": "waiting", "needs": "Check out the cart"})
    check("an unknown verdict defaults to waiting", verdicts.get("orphan-c", {}).get("verdict"), "waiting")
    check("a working call holds nothing", held, set())

    fake, calls = replying(envelope('Here are [the] results: [{"id": "orphan-a", "verdict": "finished"}]'))
    poller.run_subprocess_bounded = fake
    verdicts, held = poller.judge_orphans([a], ".", CFG, poller.UsageBreaker())
    check("a bracket in leading prose doesn't break parsing", verdicts["orphan-a"]["verdict"], "finished")

    fake, calls = replying(envelope('{"id": "orphan-a", "verdict": "finished"}'))
    poller.run_subprocess_bounded = fake
    verdicts, held = poller.judge_orphans([a], ".", CFG, poller.UsageBreaker())
    check("a lone object is accepted", verdicts["orphan-a"]["verdict"], "finished")

    fake, calls = replying(envelope("I could not decide."))
    poller.run_subprocess_bounded = fake
    check("a reply with no JSON holds the batch",
          poller.judge_orphans([a, b], ".", CFG, poller.UsageBreaker()), ({}, {"orphan-a", "orphan-b"}))

    fake, calls = replying("", returncode=1, stderr="network down")
    poller.run_subprocess_bounded = fake
    verdicts, held = poller.judge_orphans([a, b], ".", CFG, poller.UsageBreaker())
    check("a failed call holds every item", (verdicts, held), ({}, {"orphan-a", "orphan-b"}))

    breaker = poller.UsageBreaker()
    breaker.tripped = True
    fake, calls = replying(envelope("[]"))
    poller.run_subprocess_bounded = fake
    check("a tripped breaker makes no call and holds all",
          (poller.judge_orphans([a], ".", CFG, breaker), calls), (({}, {"orphan-a"}), []))
finally:
    poller.run_subprocess_bounded = saved_run


print("delivering the wake note")
names = ("live_agent", "session_address", "send_note", "record_note", "_notes_in_transcript")
saved = {n: getattr(poller, n) for n in names}
saved_turns = poller.bg_session.human_turns
tmp = tempfile.mkdtemp(prefix="test-orphan-wake-")
try:
    notes_seen = {"guid-b": 1}  # b's note already landed; the others hold none yet
    sent, noted = [], []
    poller._notes_in_transcript = lambda guid: notes_seen.get(guid, 0)
    poller.bg_session.human_turns = lambda guid: {"guid-a": 4, "guid-b": 5}.get(guid, 0)
    poller.live_agent = lambda short, agents: next((a for a in agents if a["id"] == short), None)
    # c is listed but has no inbox yet; d is not listed at all.
    poller.session_address = lambda short, agents: (
        ("pipe-" + short, None) if short != "c" and poller.live_agent(short, agents) else None)
    messages = []
    poller.send_note = lambda address, message, cwd: sent.append(address) or messages.append(message) or True
    poller.record_note = lambda guid, n: noted.append((guid, n))
    now = datetime.now(timezone.utc)
    agents = [{"id": short, "sessionId": "guid-" + short, "pid": 1} for short in "abc"]
    poller.owe_wake_note(tmp, "a", {"session_id": "guid-a", "_id": "orphan-a"}, agents)
    owed = poller._load_wake_notes_owed(tmp)
    with open(owed["a"]["note_file"], encoding="utf-8") as f:
        check("owing writes session-mgr's orphan wake note to a file", f.read(),
              poller.bg_session.orphan_wake_note(agents))
    owed["a"]["typed"] = 3
    owed.update({short: {"session_id": "guid-" + short, "item": "orphan-" + short, "note_file": "n.md",
                         "woken_at": now.isoformat(), "notes": 0, "typed": typed}
                 for short, typed in (("b", 4), ("c", 0))})
    owed["d"] = {"session_id": "guid-d", "item": "orphan-d", "woken_at": (now - timedelta(hours=1)).isoformat(),
                 "notes": 0}
    poller.write_json_atomic(os.path.join(tmp, poller.WAKE_NOTES_OWED_FILE), owed)
    poller.deliver_wake_notes(tmp, ".", agents, now)
    check("a reachable session gets the note", sent, [("pipe-a", None)])
    check("it is sent a short pointer to the note's file",
          messages and messages[0].startswith(poller.WAKE_MARK) and owed["a"]["note_file"].replace("\\", "/")
          in messages[0], True)
    check("a note already in the transcript is logged with its count, not sent again", noted, [("guid-b", 5)])
    left = poller._load_wake_notes_owed(tmp)
    check("the sent one waits to show up, the unreachable one stays owed, the expired one is dropped",
          sorted(left), ["a", "c"])
    poller.deliver_wake_notes(tmp, ".", agents, now)
    check("a confirmed send isn't repeated while it waits to show up", sent, [("pipe-a", None)])
    notes_seen["guid-a"] = 1
    poller.deliver_wake_notes(tmp, ".", agents, now)
    check("once it shows up it is logged with the count that includes it", noted[-1], ("guid-a", 4))
    check("and leaves the owed list", sorted(poller._load_wake_notes_owed(tmp)), ["c"])
    owed_e = {"e": {"session_id": "guid-e", "item": "orphan-e", "woken_at": now.isoformat(), "notes": 0, "typed": 2}}
    poller.write_json_atomic(os.path.join(tmp, poller.WAKE_NOTES_OWED_FILE), owed_e)
    notes_seen["guid-e"] = 1
    poller.bg_session.human_turns = lambda guid: 4  # the note, then a reply from Russell, before this pass
    poller.deliver_wake_notes(tmp, ".", agents, now)
    check("a reply that arrived before the pass isn't folded into the logged count", noted[-1], ("guid-e", 3))
finally:
    for n, v in saved.items():
        setattr(poller, n, v)
    poller.bg_session.human_turns = saved_turns
    shutil.rmtree(tmp, ignore_errors=True)


if failures:
    print(f"\n{len(failures)} FAILED: {failures}")
    sys.exit(1)
print("\nall passed")
