"""Tests for the pending list (pending.py) and the dispatch pass that works it (dispatch.py):
storing and pruning entries, reusing a held item's stored verdicts, and a pass that opens workers only up to
the free slots, keeps the correspondent hold, drops already-dispatched items, and fails closed on a failed
session scan.

Run directly:
    python plugins/drainer/tests/test_pending_dispatch.py
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "skills", "drainer", "scripts")
sys.path.insert(0, SCRIPTS)
from load_script import load_poller  # noqa: E402
poller = load_poller()
import provider_base  # noqa: E402
import sessions  # noqa: E402
import judging  # noqa: E402
poller.opening.modes_on = lambda: []  # never this machine's own modes
import pending  # noqa: E402
from provider_base import ProviderBase  # noqa: E402

failures = []


def check(name, got, want):
    if got == want:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}\n         got:  {got!r}\n         want: {want!r}")
        failures.append(name)


def item(iid, source="gmail", bucket="needs-you", **fields):
    it = {"id": iid, "subject": f"subject {iid}", "received": fields.pop("received", f"2026-11-11T0{len(iid)}:00Z"),
          "_id": iid, "_source": source, "_bucket": bucket, "_kind": "reply", "_complexity": "simple"}
    it.update(fields)
    return it


def ids(entries):
    return sorted(e["_id"] for e in entries)


# ---------------------------------------------------------------------------- the store
print("\npending store: put, get, load_all, remove")
rt = tempfile.mkdtemp(prefix="pending-")
check("an empty list reads as empty", pending.load_all(rt), [])
check("a first put writes", pending.put(rt, item("a:1/x")), True)
first = pending.get(rt, "gmail", "a:1/x")
check("an id with : and / round-trips", (first or {}).get("_id"), "a:1/x")
check("the entry is stamped with when it joined", bool((first or {}).get("_pendingSince")), True)
check("an unchanged put skips the write", pending.put(rt, item("a:1/x")), False)
pending.put(rt, item("a:1/x", subject="edited"))
check("a changed put keeps the original join time",
      pending.get(rt, "gmail", "a:1/x")["_pendingSince"], first["_pendingSince"])
pending.put(rt, item("b"))
pending.put(rt, item("c", source="slack"))
check("load_all lists every entry", ids(pending.load_all(rt)), ["a:1/x", "b", "c"])
check("remove reports a removal", pending.remove(rt, "gmail", "b"), True)
check("remove of a missing entry is a no-op", pending.remove(rt, "gmail", "b"), False)
with open(os.path.join(rt, "pending", "junk.json"), "w", encoding="utf-8") as f:
    f.write("{not json")
check("an unreadable entry reads as absent", ids(pending.load_all(rt)), ["a:1/x", "c"])

print("\nprune drops only the named source's entries it no longer offers")
pending.put(rt, item("d"))
check("two gmail entries go, one stays", pending.prune(rt, "gmail", {"d"}, pending.load_all(rt)), 1)
check("slack is untouched", ids(pending.load_all(rt)), ["c", "d"])

# ---------------------------------------------------------------------------- verdict reuse
print("\nreuse_pending_verdicts: a held item keeps its stored verdicts while its listing is unchanged")
rt = tempfile.mkdtemp(prefix="pending-")
stored = item("m1", _screen={"flag": True, "reason": "odd"}, _triageReason="asks for a reply")
pending.put(rt, stored)
fresh = {"id": "m1", "subject": "subject m1", "received": stored["received"], "_id": "m1", "_source": "gmail"}
check("an unchanged listing reuses", judging.reuse_pending_verdicts(rt, fresh), True)
check("the bucket comes back", fresh.get("_bucket"), "needs-you")
check("the screen verdict comes back", fresh.get("_screen"), {"flag": True, "reason": "odd"})
check("the join time is not copied onto the item", "_pendingSince" in fresh, False)
changed = {"id": "m1", "subject": "a new subject", "received": stored["received"], "_id": "m1", "_source": "gmail"}
check("a changed listing is judged again", judging.reuse_pending_verdicts(rt, changed), False)
check("an item not on the list is judged",
      judging.reuse_pending_verdicts(rt, {"id": "zz", "_id": "zz", "_source": "gmail"}), False)

judged = {"id": "m2", "subject": "subject m2", "_id": "m2", "_source": "gmail"}
judging.apply_triage(judged, {"bucket": "needs-you", "kind": "reply", "sender": "person", "chaser": True})
pending.put(rt, judged)
entry = pending.get(rt, "gmail", "m2")
check("triage's sender and chaser calls reach the pending entry, where the ack sweep reads them",
      (entry["_sender"], entry["_chaser"]), ("person", True))

# ---------------------------------------------------------------------------- feed_pending
print("\nfeed_pending: store needs-you and auto-handle, drop no-worker items, prune what a clean listing no "
      "longer offers")
rt = tempfile.mkdtemp(prefix="pending-")
pending.put(rt, item("gone"))          # dispatched or archived since: gmail no longer offers it
pending.put(rt, item("now-fyi"))       # re-judged fyi this cycle
pending.put(rt, item("t1", source="trello"))  # trello's listing failed this cycle
pending.put(rt, item("s1", source="slack"))   # slack listed cleanly and still offers it
pending.put(rt, item("s2", source="slack"))   # slack listed cleanly and no longer offers it
pending.put(rt, item("x1", source="teams"))   # teams is no longer enabled
t1_since = pending.get(rt, "trello", "t1")["_pendingSince"]
poller.feed_pending(rt, {"gmail": {"new", "auto", "now-fyi"}, "slack": {"s1"}},
                    {"gmail", "slack", "trello"},
                    [item("new"), item("auto", bucket="auto-handle")], [item("now-fyi", bucket="fyi")])
check("new items, the offered slack item and the failed source's item stay; the rest go",
      ids(pending.load_all(rt)), ["auto", "new", "s1", "t1"])
t1 = pending.get(rt, "trello", "t1") or {}
check("the failed source's entry keeps its verdicts and join time",
      (t1.get("_bucket"), t1.get("_pendingSince")), ("needs-you", t1_since))
poller.feed_pending(rt, {"gmail": {"new", "auto"}, "slack": {"s1"}}, {"gmail", "slack"}, [], [])
check("a source no longer enabled loses its entries even without a clean listing",
      ids(pending.load_all(rt)), ["auto", "new", "s1"])
poller.feed_pending(rt, {}, {"gmail", "slack"}, [], [])
check("a cycle where every source failed to list keeps every entry",
      ids(pending.load_all(rt)), ["auto", "new", "s1"])

# ---------------------------------------------------------------------------- dispatch_pass
print("\ndispatch_pass: opens workers up to --max-launches and leaves the rest pending")


class Provider(ProviderBase):
    holds_by_correspondent = True

    def __init__(self, name):
        self.name = name

    def conversation_key(self, it):
        return None

    def correspondent(self, it):
        return it.get("who")

    def capture(self, it, iid, runtime_dir):
        return os.path.join(runtime_dir, "items", f"{iid}.json")

    def clear(self, it):
        return None


seen = {}
launched = []
sessions.seen_state = lambda cmd, rt_, source, iid, label: seen.setdefault(source, {}).__setitem__(iid, label)
provider_base.load_seen = lambda rt_, source: dict(seen.get(source, {}))
poller.launching.spawn_worker = lambda iid, *a, **k: launched.append(iid) or True
poller.launching.stamp_item_fields = lambda *a, **k: None
sessions.work_holders = lambda prefix, agents: {}  # no conversation held, and never the machine's record
poller.launching.worker_title = lambda iid, jf: iid
agents_scan = [{"pid": 1, "status": "idle", "kind": "interactive"}]
sessions.all_agents = lambda rt: agents_scan


def setup(entries):
    rt_ = tempfile.mkdtemp(prefix="dispatch-")
    for e in entries:
        pending.put(rt_, e)
    seen.clear()
    launched.clear()
    cfg = {"runtime_dir": rt_, "target_reviewable": 3, "max_launches": 2, "worker_model": "sonnet",
           "worker_model_complex": "opus", "local_dir": rt_}
    return rt_, cfg


prov = {"gmail": Provider("gmail"), "slack": Provider("slack")}
rt, cfg = setup([item("a", received="2026-11-11T05:00Z"), item("b", received="2026-11-11T04:00Z"),
                 item("c", received="2026-11-11T03:00Z"), item("d", received="2026-11-11T02:00Z")])
n = poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
check("two workers open, newest first", launched, ["a", "b"])
check("the pass reports two", n, 2)
check("both are recorded seen", sorted(seen.get("gmail", {})), ["a", "b"])
check("the two held items stay pending", ids(pending.load_all(rt)), ["c", "d"])

print("\ndispatch_pass: an item already dispatched leaves the list without a worker")
rt, cfg = setup([item("a"), item("b")])
seen["gmail"] = {"a": "needs-you"}
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
check("only b opens", launched, ["b"])
check("the list is empty", pending.load_all(rt), [])

print("\ndispatch_pass: a second item from a correspondent with an open worker waits")
rt, cfg = setup([item("a", who="addie", received="2026-11-11T05:00Z"),
                 item("b", who="addie", received="2026-11-11T04:00Z"),
                 item("c", who="bo", received="2026-11-11T03:00Z")])
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
check("one worker per correspondent", launched, ["a", "c"])
check("Addie's second item stays pending", ids(pending.load_all(rt)), ["b"])


class SenderProvider(Provider):
    """An email or Slack source: it has a correspondent but doesn't hold dispatch on it."""
    holds_by_correspondent = False


print("\ndispatch_pass: an email source gives one sender's two items their own workers")
rt, cfg = setup([item("a", who="raimund", received="2026-11-11T05:00Z"),
                 item("b", who="raimund", received="2026-11-11T04:00Z")])
poller.dispatch.dispatch_pass(cfg, {"gmail": SenderProvider("gmail")}, rt, rt, pending.load_all(rt))
check("both launch", launched, ["a", "b"])
check("and claim no correspondent", poller.launch_holds.Holds(rt, poller.datetime.now(poller.timezone.utc)).corrs, set())

print("\ndispatch_pass: auto-handle opens when no more may wait for Russell")
rt, cfg = setup([item("x", bucket="auto-handle"), item("y")])
del cfg["max_launches"]
cfg["target_reviewable"] = 0
real_load = poller.computers.load
poller.computers.load = lambda rt: {"cpu": 10, "free_physical_gb": 16, "free_commit_gb": 16}
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
poller.computers.load = real_load
check("only the auto-handle item opens", launched, ["x"])
check("its seen label is auto-handle", seen.get("gmail", {}).get("x"), "auto-handle")

print("\ndispatch_pass: --max-launches bounds auto-handle and needs-you workers together")
for most, opened in ((0, 0), (1, 1), (2, 2)):
    rt, cfg = setup([item("x", bucket="auto-handle"), item("y"), item("w", bucket="auto-handle")])
    cfg["max_launches"] = most
    poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
    check(f"at most {most}", len(launched), opened)

print("\ndispatch_pass: an item whose source isn't loaded waits for a pass that has it")
rt, cfg = setup([item("z", source="teams")])
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
check("nothing opens", launched, [])
check("the entry stays", ids(pending.load_all(rt)), ["z"])

print("\ndispatch_pass: an orphan whose session is running again leaves the list without a resume")
resumed = []
real_spawn_resume, real_wake_baseline = poller.launching.spawn_resume, poller.launching.wake_baseline
poller.launching.spawn_resume = lambda sid, cwd, repo, note_file=None: resumed.append(sid) or None
successors = {"guid-old": "guid-successor"}
poller.launching.wake_baseline = lambda sid: (successors.get(sid, sid), 0, 0)
prov["orphan-sessions"] = Provider("orphan-sessions")
agents_scan = [{"pid": 1, "status": "idle", "kind": "interactive"},
               {"pid": 2, "status": "busy", "kind": "interactive", "sessionId": "guid-live"},
               {"pid": 3, "status": "busy", "kind": "interactive", "sessionId": "guid-successor"}]
rt, cfg = setup([item("o-live", source="orphan-sessions", session_id="guid-live", cwd="."),
                 item("o-old", source="orphan-sessions", session_id="guid-old", cwd="."),
                 item("o-dead", source="orphan-sessions", session_id="guid-dead", cwd=".")])
cfg["max_launches"] = 5
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
check("only the session with no process is resumed", resumed, ["guid-dead"])
check("the running ones' entries are gone, a successor's included; the failed resume stays",
      ids(pending.load_all(rt)), ["o-dead"])

print("\ndispatch_pass: a session that waited in vain is resumed with its note as the prompt, while its pause stands")
bg = poller.launching.bg_session
real_spawn, real_paused, bg.PAUSED_PATH = poller.launching.spawn_resume, bg.PAUSED_PATH, os.path.join(tempfile.mkdtemp(), "paused.json")
notes = {}
poller.launching.spawn_resume = lambda sid, cwd, repo, note_file=None: notes.update({sid: note_file}) or "short"
bg.record_pause("guid-waits", "Waits", ".")
rt, cfg = setup([item("o-waits", source="orphan-sessions", session_id="guid-waits", cwd=".", noAnswerFrom=["The peer"]),
                 item("o-answered", source="orphan-sessions", session_id="guid-answered", cwd=".", noAnswerFrom=["The peer"])])
cfg["max_launches"] = 5
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
check("only the one still paused is resumed", list(notes), ["guid-waits"])
with open(notes["guid-waits"], encoding="utf-8") as f:
    check("its note says no answer came, and from whom", "waiting on `The peer`" in f.read(), True)
check("no second note is owed", poller.launching.load_wake_notes_owed(rt), {})
check("neither stays on the list", ids(pending.load_all(rt)), [])
poller.launching.spawn_resume, bg.PAUSED_PATH = real_spawn, real_paused

print("\ndispatch_pass: an item whose launch failed lets the others go first")
now = poller.datetime.now(poller.timezone.utc)
rt, cfg = setup([item("o-dead", source="orphan-sessions", session_id="guid-dead", cwd=".", received=now.isoformat()),
                 item("other")])
cfg["max_launches"] = 1
resumed.clear()
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
check("the crashed session is tried first, and fails", (resumed, launched), (["guid-dead"], []))
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
check("the next pass opens the other item", (resumed, launched), (["guid-dead"], ["other"]))
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
check("then the crashed session is tried again", resumed, ["guid-dead"] * 2)
check("the failure outlasts LAUNCH_HOLD", poller.launch_holds.Holds(rt, now + 2 * poller.launch_holds.LAUNCH_HOLD).failed, {"o-dead"})
check("and lapses after FAILED_BEHIND", poller.launch_holds.Holds(rt, now + 2 * poller.launch_holds.FAILED_BEHIND).failed, set())
poller.launching.spawn_resume, poller.launching.wake_baseline = real_spawn_resume, real_wake_baseline
agents_scan = [{"pid": 1, "status": "idle", "kind": "interactive"}]

print("\ndispatch_pass: a launch keeps holding its correspondent on later passes for LAUNCH_HOLD")
rt, cfg = setup([item("a", who="addie")])
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
check("the first item opens", launched, ["a"])
holds = poller.launch_holds.Holds(rt, poller.datetime.now(poller.timezone.utc))
check("its correspondent is in the shared record", sorted(holds.corrs), ["addie"])
# The session scan doesn't list the new worker yet, so only the recorded claim can hold the follow-up.
pending.put(rt, item("b", who="addie"))
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
check("the follow-up waits on the next pass", (launched, ids(pending.load_all(rt))), (["a"], ["b"]))
later = poller.datetime.now(poller.timezone.utc) + poller.launch_holds.LAUNCH_HOLD
check("the claim lapses after LAUNCH_HOLD", poller.launch_holds.Holds(rt, later).corrs, set())

print("\nsave_feed_health keeps the scan fields a dispatch pass wrote meanwhile")
rt = tempfile.mkdtemp(prefix="health-")
poller.provider_health.save_health(rt, {poller.provider_health.POLLER_KEY: {"tab_scan_consecutive_failures": 2, "last_run_ts": "old"},
                        "gmail": {"consecutive_failures": 3}})
poller.provider_health.save_feed_health(rt, {poller.provider_health.POLLER_KEY: {"last_run_ts": "new", "last_drained_ts": "new"},
                             "gmail": {"consecutive_failures": 0}})
h = poller.provider_health.load_health(rt)
check("the scan count survives", h[poller.provider_health.POLLER_KEY].get("tab_scan_consecutive_failures"), 2)
check("the heartbeat updates", h[poller.provider_health.POLLER_KEY].get("last_run_ts"), "new")
check("the provider outcome updates", h["gmail"]["consecutive_failures"], 0)

print("\ndispatch_pass: a failed session scan opens nothing (fail-closed)")
agents_scan = None
rt, cfg = setup([item("a"), item("b")])
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
check("no worker opens", launched, [])
check("both stay pending", ids(pending.load_all(rt)), ["a", "b"])
check("the scan failure is counted",
      poller.provider_health.load_health(rt).get(poller.provider_health.POLLER_KEY, {}).get("tab_scan_consecutive_failures"), 1)
agents_scan = [{"pid": 1, "status": "idle", "kind": "interactive"}]

print("\ndispatch_lock: one pass at a time")
rt = tempfile.mkdtemp(prefix="lock-")
with poller.dispatch.dispatch_lock(rt) as first_got:
    with poller.dispatch.dispatch_lock(rt, timeout=0) as second_got:
        check("the first holder gets it, a second does not", (first_got, second_got), (True, False))
with poller.dispatch.dispatch_lock(rt, timeout=0) as again:
    check("it is free once released", again, True)

if failures:
    print(f"\n{len(failures)} check(s) FAILED")
    sys.exit(1)
print("\nall checks passed")
