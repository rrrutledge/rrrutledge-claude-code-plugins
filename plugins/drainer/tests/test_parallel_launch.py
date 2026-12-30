"""Tests for the concurrent launch: a dispatch pass decides every item first, then runs the launches it
chose together, at most LAUNCH_PARALLEL at once. Covers the overlap and its cap; the correspondent hold
and the batch sweep holding across launches decided in one pass; a failed launch (left pending on demand,
recorded for reconcile in a keeper pass, its batch left pending either way); a launch that raises; a
hand-over among the launches; each seed listing the other workers launching beside it; and the one
summary line each pass writes to the keeper's log.

Run directly:
    python plugins/drainer/tests/test_parallel_launch.py
"""
import json
import os
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "skills", "drainer", "scripts")
sys.path.insert(0, SCRIPTS)
from load_script import load_poller  # noqa: E402
poller = load_poller()
import sessions  # noqa: E402
poller.opening.modes_on = lambda: []  # never this machine's own modes
import pending  # noqa: E402
import provider_base  # noqa: E402

failures = []


def check(name, got, want):
    if got == want:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}\n         got:  {got!r}\n         want: {want!r}")
        failures.append(name)


LEAD = "2026-12-01T10:00Z"  # newer than the default, so an item carrying it ranks first


def item(iid, key=None, who=None, received="2026-12-01T09:00Z", **fields):
    it = {"id": iid, "subject": f"subject {iid}", "received": received, "_id": iid, "_source": "sheet",
          "_bucket": "needs-you", "_kind": "reply", "_complexity": "simple", "key": key, "who": who}
    it.update(fields)
    return it


class Provider(provider_base.ProviderBase):
    name = "sheet"
    holds_by_correspondent = True

    def conversation_key(self, it):
        return it.get("key")

    def correspondent(self, it):
        return it.get("who")

    def capture(self, it, iid, runtime_dir):
        path = os.path.join(runtime_dir, "items", f"{iid}.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"id": iid, "source": "sponsorship-sheet", "subject": it["subject"]}, f)
        return path

    def clear(self, it):
        return None


seen = {}
sessions.seen_state = lambda cmd, rt_, source, iid, label: seen.setdefault(source, {}).__setitem__(iid, label)
provider_base.load_seen = lambda rt_, source: dict(seen.get(source, {}))
sessions.all_agents = lambda rt: []
sessions.work_holders = lambda prefix, agents: {}

# The fake launch: how long each takes, what each returns, and what the pass handed it.
delay = [0.0]
outcome = {}  # lead id -> result to return (default True); an Exception instance is raised
launched = []  # (lead id, [swept ids], title, peer names)
mu = threading.Lock()
running = [0, 0]  # launches in flight now, most ever in flight at once


def fake_spawn(iid, json_file, repo, rt_, model, local, config, it, peers=None, batch=(), title=None, **k):
    with mu:
        running[0] += 1
        running[1] = max(running[1], running[0])
    try:
        time.sleep(delay[0])
        result = outcome.get(iid, True)
        if isinstance(result, Exception):
            raise result
        if result is True:
            with mu:
                launched.append((iid, [b[0] for b in batch], title or poller.launching.worker_title(iid, json_file),
                                 [p["name"] for p in peers or []]))
        return result
    finally:
        with mu:
            running[0] -= 1


poller.launching.spawn_worker = fake_spawn
prov = {"sheet": Provider()}


def setup(entries, target=5):
    rt_ = tempfile.mkdtemp(prefix="parallel-")
    for e in entries:
        pending.put(rt_, e)
    seen.clear()
    launched.clear()
    outcome.clear()
    running[:] = [0, 0]
    delay[0] = 0.0
    cfg = {"runtime_dir": rt_, "target_reviewable": target, "max_launches": target, "worker_model": "sonnet",
           "worker_model_complex": "opus", "local_dir": rt_}
    return rt_, cfg


def ids(entries):
    return sorted(e["_id"] for e in entries)


print("dispatch_pass: the chosen launches run together, never more than LAUNCH_PARALLEL at once")
rt, cfg = setup([item(f"i{n}", None, f"who{n}") for n in range(8)], target=8)
delay[0] = 1.0  # long enough that two rounds (2s) stay well under eight in a row (8s) on a busy machine
t0 = time.monotonic()
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
took = time.monotonic() - t0
check("all eight launched", len(launched), 8)
check("as many in flight at once as the cap allows", running[1], poller.dispatch.LAUNCH_PARALLEL)
check("the pass took two rounds of launches, not eight in a row", took < 8 * 1.0 / 2, True)
check("all eight recorded and off the pending list", (len(seen["sheet"]), pending.load_all(rt)), (8, []))

print("\ndispatch_pass: items decided together still hold behind a correspondent and a batch")
rt, cfg = setup([item("a1", None, "acme", received="2026-12-01T10:00Z"), item("a2", None, "acme"),
                 item("k1", "sheet|k", "bolt"), item("k2", "sheet|k", "cora")])
delay[0] = 0.2
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
check("one worker for Acme, one batch for the conversation",
      sorted((entry[0], entry[1]) for entry in launched), [("a1", []), ("k1", ["k2"])])
check("Acme's second item waits", ids(pending.load_all(rt)), ["a2"])

print("\ndispatch_pass: each seed lists the workers decided before it this pass, so the later one defers")
rt, cfg = setup([item("x", None, "eon", received="2026-12-01T11:00Z"), item("y", None, "fay", received=LEAD),
                 item("z", None, "gus")])
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
titles = {entry[0]: entry[2] for entry in launched}
peers_of = {entry[0]: entry[3] for entry in launched}
check("x, decided first, lists none", peers_of["x"], [])
check("z, decided last, lists x and y", sorted(peers_of["z"]), sorted([titles["x"], titles["y"]]))

print("\ndispatch_pass on demand: a failed launch stays pending with its batch; the others still record")
rt, cfg = setup([item("ok", None, "hal"), item("bad", "sheet|b", "ivy", received=LEAD), item("bad2", "sheet|b", "jon")])
outcome["bad"] = False
lines = []
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt), channel="C1", now=True, on_demand=lines)
check("the good one launched and recorded", ([e[0] for e in launched], sorted(seen.get("sheet", {}))), (["ok"], ["ok"]))
check("the failed lead and its batch stay pending", ids(pending.load_all(rt)), ["bad", "bad2"])
check("the failure is reported", "drain failed - the worker for bad did not launch" in lines, True)
check("the failed batch's conversation is not launched again this pass", [e[0] for e in launched], ["ok"])

print("\ndispatch_pass: a failed keeper launch is recorded for reconcile, as before; its batch stays pending")
rt, cfg = setup([item("bad", "sheet|b", "ivy", received=LEAD), item("bad2", "sheet|b", "jon")])
outcome["bad"] = False
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
check("lead recorded, batch row left pending", (sorted(seen.get("sheet", {})), ids(pending.load_all(rt))),
      (["bad"], ["bad2"]))

print("\ndispatch_pass: a launch that raises stays pending even in a keeper pass, and the rest still record")
rt, cfg = setup([item("boom", None, "kim"), item("fine", None, "lou")])
outcome["boom"] = RuntimeError("claude not found")
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
check("the other launched and recorded", sorted(seen.get("sheet", {})), ["fine"])
check("the raising one stays pending", ids(pending.load_all(rt)), ["boom"])

print("\ndispatch_pass: a hand-over among the launches is recorded as handed, and takes no slot")
real_open, real_live = sessions.open_conversations, sessions.live_session_ids
sessions.open_conversations = lambda rt, agents: {"sheet|live": ("guid-live", "live")}
sessions.live_session_ids = lambda agents: {"guid-live"}
try:
    rt, cfg = setup([item("fwd", "sheet|live", "max"), item("new1", None, "ned")], target=1)
    outcome["fwd"] = poller.HANDED
    poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
    check("the one slot still went to the new item", [e[0] for e in launched], ["new1"])
    check("both recorded, nothing pending", (sorted(seen["sheet"]), pending.load_all(rt)), (["fwd", "new1"], []))
    check("the hand-over is not listed as a peer launching this pass", launched[0][3], [])

    print("\ndispatch_pass: an item routed to a live worker holds its correspondent, since it may fall back")
    rt, cfg = setup([item("fwd", "sheet|live", "max", received=LEAD), item("other", None, "max")])
    outcome["fwd"] = True  # the note isn't delivered, so the routed item launches its own worker
    poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
    check("one worker for Max; his other item waits", ([e[0] for e in launched], ids(pending.load_all(rt))),
          (["fwd"], ["other"]))

    print("\ndispatch_pass: hand-overs decided in one pass count toward a batch holder's BATCH_MAX")
    rt, cfg = setup([item(f"late{n}", "sheet|live", f"co{n}") for n in range(4)])
    os.makedirs(os.path.join(rt, "seeds"))
    os.makedirs(os.path.join(rt, "items"))
    for n in range(poller.dispatch.BATCH_MAX - 2):
        with open(os.path.join(rt, "seeds", f"h{n}.prompt.txt.session"), "w", encoding="utf-8") as f:
            f.write("guid-live")
        with open(os.path.join(rt, "items", f"h{n}.json"), "w", encoding="utf-8") as f:
            json.dump({"conversationKey": "sheet|live", "correspondent": f"old{n}", "batch": True}, f)
    for n in range(4):
        outcome[f"late{n}"] = poller.HANDED
    poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
    check("two handed to fill the holder, two held at the cap", len(pending.load_all(rt)), 2)
finally:
    sessions.open_conversations, sessions.live_session_ids = real_open, real_live

print("\ndispatch_pass: an item whose capture fails is skipped, and the rest of the pass launches")


class Flaky(Provider):
    def capture(self, it, iid, runtime_dir):
        if iid == "broken":
            raise OSError("disk full")
        return super().capture(it, iid, runtime_dir)


rt, cfg = setup([item("broken", None, "rae", received=LEAD), item("works", None, "sal")])
log = []
poller.dispatch.dispatch_pass(cfg, {"sheet": Flaky()}, rt, rt, pending.load_all(rt), log=log.append)
check("the other item launched", [e[0] for e in launched], ["works"])
check("the broken one stays pending", ids(pending.load_all(rt)), ["broken"])
check("the skip is logged", any("broken skipped this pass" in line for line in log), True)

print("\ndispatch_pass: each pass writes one summary line to the keeper's log")
rt, cfg = setup([item("p1", None, "oz"), item("p2", None, "pam"), item("p3", None, "quin")], target=2)
outcome["p2"] = False
log = []
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt), log=log.append)
check("one line", len(log), 1)
line = log[0] if log else ""
for part in ("launched 1 worker(s)", "1 failed", "held 1:", "1 enough waiting for Russell",
             "0/2 waiting for Russell", "GB free"):
    check(f"says {part!r}", part in line, True)
rt, cfg = setup([item("h1", None, "zed"), item("h2", None, "zed")], target=0)
log = []
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt), log=log.append)
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt), log=log.append)
check("two identical held passes log once", len(log), 1)
rt, cfg = setup([])
log = []
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, [], log=log.append)
check("an empty pass stays out of the log", log, [])

print("\nrun_launches: finishes each as it returns, and a finish that raises leaves the rest to finish")
order = []


def job(name, wait, fail=False):
    def finish(result, tally):
        if fail:
            raise ValueError("bad record")
        order.append((name, result))
    return poller.dispatch.Launch(name, None, lambda j: (time.sleep(wait), name)[1], finish, {"items": [name]})


poller.dispatch.run_launches([job("slow", 0.5), job("raises", 0.0, fail=True), job("fast", 0.0)],
                    tempfile.mkdtemp(prefix="parallel-"), poller.dispatch.Counter())
check("the fast one is not held behind the slow one", order, [("fast", "fast"), ("slow", "slow")])

print("\ndispatch_pass in the keeper: a slow launch keeps running while the next pass goes ahead")
real_wait, slow = poller.dispatch.LAUNCH_WAIT, threading.Event()
poller.dispatch.LAUNCH_WAIT = 0.5
real_spawn = poller.launching.spawn_worker


def gated_spawn(iid, *a, **k):
    if iid == "slow":
        slow.wait(10)
    return fake_spawn(iid, *a, **k)


poller.launching.spawn_worker = gated_spawn
try:
    rt, cfg = setup([item("slow", "sheet|s", "uma", received=LEAD), item("s2", "sheet|s", "uma2"),
                     item("quick", None, "val")], target=2)
    poller.computers._save_readings(rt, [(poller.datetime.now(poller.timezone.utc) - poller.dispatch.timedelta(minutes=5), 0, 0)])
    measured = poller.computers.load(rt)["cpu"] is not None
    t0 = time.monotonic()
    poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt), leave_running=True)
    check("the pass returned without waiting for the slow launch", time.monotonic() - t0 < 5, True)
    check("the quick one is recorded at once", sorted(seen.get("sheet", {})), ["quick"])
    holds = poller.dispatch.load_launch_holds(rt, poller.datetime.now(poller.timezone.utc))
    check("the slow one is recorded in flight with its batch",
          (list(holds["inflight"]), holds["inflight"].get("slow", {}).get("items")), (["slow"], ["slow", "s2"]))

    # The next pass: the slow launch's items wait, its correspondent and conversation stay held, and
    # nothing more opens here until it finishes.
    for e in [item("uma-again", None, "uma"), item("conv-again", "sheet|s", "wes"),
              item("n1", None, "xia", received=LEAD), item("n2", None, "yul")]:
        pending.put(rt, e)
    launched.clear()
    del cfg["max_launches"]
    poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt), leave_running=True)
    check("a launch here started the CPU average over, so this computer has no room",
          (measured, poller.computers.load(rt)["cpu"], launched), (True, None, []))
    real_load, poller.computers.load = poller.computers.load, lambda rt: {
        "cpu": 1, "free_physical_gb": 16, "free_commit_gb": 16}
    poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt), leave_running=True)
    check("and it has none while the launch runs, whatever the CPU reads", launched, [])
    still_running, poller.dispatch.IN_FLIGHT[:] = poller.dispatch.IN_FLIGHT[:], []
    rt2, cfg2 = setup([item("alone", None, "zed")])
    del cfg2["max_launches"]
    poller.dispatch._write_holds(rt2, lambda h, now: h["inflight"].update(
        dead={"items": ["dead"], "corrs": [], "slot": "needs", "since": now.isoformat()}))
    poller.dispatch.dispatch_pass(cfg2, prov, rt2, rt2, pending.load_all(rt2), leave_running=True)
    check("a record a dead keeper left doesn't close this computer", [e[0] for e in launched], ["alone"])
    launched.clear()
    poller.dispatch.IN_FLIGHT[:] = still_running
    poller.computers.load = real_load
    cfg["max_launches"] = 1
    log = []
    poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt), leave_running=True, log=log.append)
    check("a new worker opens beside it", [e[0] for e in launched], ["n1"])
    check("the slow launch's items, correspondent and conversation all wait",
          ids(pending.load_all(rt)), ["conv-again", "n2", "s2", "slow", "uma-again"])
    check("the summary counts the held launch", "2 launch still running" in (log[0] if log else ""), True)

    # A launch still running past INFLIGHT_MAX keeps its record: each keeper pass restamps the launches it
    # takes over. Later passes' own launches wait long, so the timing check shows a pass never waits on a
    # leftover past its own wait.
    poller.dispatch.LAUNCH_WAIT = 30
    stale = (poller.datetime.now(poller.timezone.utc) - poller.dispatch.INFLIGHT_MAX - poller.dispatch.timedelta(minutes=1))
    poller.dispatch._write_holds(rt, lambda h, now: h["inflight"]["slow"].__setitem__("since", stale.isoformat()))
    t0 = time.monotonic()
    launched.clear()
    poller.dispatch.dispatch_pass(cfg, prov, rt, rt, [e for e in pending.load_all(rt) if e["_id"] in ("slow", "s2")],
                         leave_running=True)
    check("a leftover whose record had lapsed still holds its items", launched, [])
    check("a pass with only the leftover doesn't wait for it", time.monotonic() - t0 < 5, True)
    check("a running launch's record is restamped, not lapsed",
          list(poller.dispatch.load_launch_holds(rt, poller.datetime.now(poller.timezone.utc))["inflight"]), ["slow"])

    cfg["max_launches"] = 2
    pending.put(rt, item("n3", None, "zak"))
    launched.clear()
    t0 = time.monotonic()
    poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt), leave_running=True)
    check("a pass's own quick launches don't make it wait for the leftover", time.monotonic() - t0 < 5, True)

    # The next pass takes the returned launch over and records and counts it as one of its own.
    slow.set()
    poller.dispatch.futures_wait([f for _, f in poller.dispatch.IN_FLIGHT], timeout=5)
    log = []
    poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt), leave_running=True, log=log.append)
    check("the late launch is recorded once it returns, with its batch",
          sorted(k for k in seen["sheet"] if k in ("slow", "s2")), ["s2", "slow"])
    check("its in-flight record is gone",
          poller.dispatch.load_launch_holds(rt, poller.datetime.now(poller.timezone.utc))["inflight"], {})
    line = log[0] if log else ""
    check("the pass that took it over counts it in its summary",
          ("launched 1 worker(s) (+1 batched" in line, "0 still launching" in line), (True, True))
    check("nothing left in flight", poller.dispatch.IN_FLIGHT, [])
finally:
    poller.dispatch.LAUNCH_WAIT, poller.launching.spawn_worker = real_wait, real_spawn
    slow.set()

print("\nserve: a recycling keeper records the leftovers that returned, then exits past the one still running")
poller.dispatch.LAUNCH_WAIT, poller.launching.spawn_worker = 0.2, gated_spawn
slow.clear()
real = (poller.ensure_main_worktree, poller.read_config, poller.load_providers, poller._newer_version_check,
        poller.computers.update_plugins, poller.keeper.run, poller.os._exit)
exits = []
try:
    rt, cfg = setup([item("slow", None, "ana", received=LEAD), item("late", None, "bo")])

    def late_spawn(iid, *a, **k):  # "late" returns just after its pass stops waiting; "slow" never does
        if iid == "late":
            time.sleep(0.5)
        return gated_spawn(iid, *a, **k)

    poller.launching.spawn_worker = late_spawn

    def fake_run(runtime_dir, dispatch, feed_cmd, **k):
        dispatch()
        poller.dispatch.futures_wait([f for j, f in poller.dispatch.IN_FLIGHT if j.iid == "late"], timeout=5)
        pending.put(rt, item("fresh", None, "cy"))  # still pending, so a pass over the pending list would launch it
        launched.clear()
        return "ran 4.0h"

    poller.ensure_main_worktree = lambda repo: repo
    poller.read_config = lambda repo, runtime_root=None: cfg
    poller.load_providers = lambda c, extra: list(prov.values())
    poller._newer_version_check = lambda: (lambda: False)
    updates = []
    poller.computers.update_plugins = updates.append
    poller.keeper.run = fake_run
    poller.os._exit = exits.append
    poller.serve(rt)
    check("a pass has this computer update its plugins", updates, [rt])
    check("the returned leftover is recorded", sorted(seen.get("sheet", {})), ["late"])
    check("the takeover pass starts no launch", launched, [])
    check("the process ends, leaving the stuck launch to its record", (exits, [j.iid for j, _ in poller.dispatch.IN_FLIGHT]),
          ([0], ["slow"]))
    check("its in-flight record stays",
          list(poller.dispatch.load_launch_holds(rt, poller.datetime.now(poller.timezone.utc))["inflight"]), ["slow"])
finally:
    (poller.ensure_main_worktree, poller.read_config, poller.load_providers, poller._newer_version_check,
     poller.computers.update_plugins, poller.keeper.run, poller.os._exit) = real
    poller.dispatch.LAUNCH_WAIT, poller.launching.spawn_worker = real_wait, real_spawn
    slow.set()
    poller.dispatch.IN_FLIGHT.clear()

print("\nload_launch_holds: an in-flight record lapses after INFLIGHT_MAX")
rt, cfg = setup([])
old = (poller.datetime.now(poller.timezone.utc) - poller.dispatch.INFLIGHT_MAX - poller.dispatch.timedelta(minutes=1)).isoformat()
with open(os.path.join(rt, poller.dispatch.LAUNCH_HOLDS_FILE), "w", encoding="utf-8") as f:
    json.dump({"inflight": {"gone": {"items": ["gone"], "since": old}}}, f)
check("dropped", poller.dispatch.load_launch_holds(rt, poller.datetime.now(poller.timezone.utc))["inflight"], {})

print(f"\n{'FAILED: ' + ', '.join(failures) if failures else 'all checks passed'}")
sys.exit(1 if failures else 0)
