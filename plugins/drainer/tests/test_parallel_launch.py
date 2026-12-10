"""Tests for the concurrent launch: a dispatch pass decides every item first, then runs the launches it
chose together, at most LAUNCH_PARALLEL at once. Covers the overlap and its cap; the correspondent hold
and the batch sweep holding across launches decided in one pass; a failed launch (left pending on demand,
recorded for reconcile in a keeper pass, its batch left pending either way); a launch that raises; a
hand-over among the launches; each seed listing the other workers launching beside it; and the one
summary line each pass writes to the keeper's log.

Run directly:
    python plugins/drainer/tests/test_parallel_launch.py
"""
import importlib.util
import json
import os
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "skills", "drainer", "scripts")
sys.path.insert(0, SCRIPTS)
spec = importlib.util.spec_from_file_location("run_poller", os.path.join(SCRIPTS, "run-poller.py"))
poller = importlib.util.module_from_spec(spec)
spec.loader.exec_module(poller)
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
poller.seen_state = lambda cmd, rt_, source, iid, label: seen.setdefault(source, {}).__setitem__(iid, label)
poller.load_seen = lambda rt_, source: dict(seen.get(source, {}))
poller._claude_agents = lambda: []
poller.work_holders = lambda prefix, agents: {}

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
                launched.append((iid, [b[0] for b in batch], title or poller._worker_title(iid, json_file),
                                 [p["name"] for p in peers or []]))
        return result
    finally:
        with mu:
            running[0] -= 1


poller.spawn_worker = fake_spawn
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
    cfg = {"runtime_dir": rt_, "target_reviewable": target, "max_concurrent": 40, "worker_model": "sonnet",
           "worker_model_complex": "opus", "local_dir": rt_}
    return rt_, cfg


def ids(entries):
    return sorted(e["_id"] for e in entries)


print("dispatch_pass: the chosen launches run together, never more than LAUNCH_PARALLEL at once")
rt, cfg = setup([item(f"i{n}", None, f"who{n}") for n in range(8)], target=8)
delay[0] = 1.0  # long enough that two rounds (2s) stay well under eight in a row (8s) on a busy machine
t0 = time.monotonic()
poller.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
took = time.monotonic() - t0
check("all eight launched", len(launched), 8)
check("as many in flight at once as the cap allows", running[1], poller.LAUNCH_PARALLEL)
check("the pass took two rounds of launches, not eight in a row", took < 8 * 1.0 / 2, True)
check("all eight recorded and off the pending list", (len(seen["sheet"]), pending.load_all(rt)), (8, []))

print("\ndispatch_pass: items decided together still hold behind a correspondent and a batch")
rt, cfg = setup([item("a1", None, "acme", received="2026-12-01T10:00Z"), item("a2", None, "acme"),
                 item("k1", "sheet|k", "bolt"), item("k2", "sheet|k", "cora")])
delay[0] = 0.2
poller.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
check("one worker for Acme, one batch for the conversation",
      sorted((entry[0], entry[1]) for entry in launched), [("a1", []), ("k1", ["k2"])])
check("Acme's second item waits", ids(pending.load_all(rt)), ["a2"])

print("\ndispatch_pass: each seed lists the workers decided before it this pass, so the later one defers")
rt, cfg = setup([item("x", None, "eon", received="2026-12-01T11:00Z"), item("y", None, "fay", received=LEAD),
                 item("z", None, "gus")])
poller.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
titles = {entry[0]: entry[2] for entry in launched}
peers_of = {entry[0]: entry[3] for entry in launched}
check("x, decided first, lists none", peers_of["x"], [])
check("z, decided last, lists x and y", sorted(peers_of["z"]), sorted([titles["x"], titles["y"]]))

print("\ndispatch_pass on demand: a failed launch stays pending with its batch; the others still record")
rt, cfg = setup([item("ok", None, "hal"), item("bad", "sheet|b", "ivy", received=LEAD), item("bad2", "sheet|b", "jon")])
outcome["bad"] = False
lines = []
poller.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt), channel="C1", now=True, on_demand=lines)
check("the good one launched and recorded", ([e[0] for e in launched], sorted(seen.get("sheet", {}))), (["ok"], ["ok"]))
check("the failed lead and its batch stay pending", ids(pending.load_all(rt)), ["bad", "bad2"])
check("the failure is reported", "drain failed - the worker for bad did not launch" in lines, True)
check("the failed batch's conversation is not launched again this pass", [e[0] for e in launched], ["ok"])

print("\ndispatch_pass: a failed keeper launch is recorded for reconcile, as before; its batch stays pending")
rt, cfg = setup([item("bad", "sheet|b", "ivy", received=LEAD), item("bad2", "sheet|b", "jon")])
outcome["bad"] = False
poller.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
check("lead recorded, batch row left pending", (sorted(seen.get("sheet", {})), ids(pending.load_all(rt))),
      (["bad"], ["bad2"]))

print("\ndispatch_pass: a launch that raises stays pending even in a keeper pass, and the rest still record")
rt, cfg = setup([item("boom", None, "kim"), item("fine", None, "lou")])
outcome["boom"] = RuntimeError("claude not found")
poller.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
check("the other launched and recorded", sorted(seen.get("sheet", {})), ["fine"])
check("the raising one stays pending", ids(pending.load_all(rt)), ["boom"])

print("\ndispatch_pass: a hand-over among the launches is recorded as handed, and takes no slot")
real_open, real_live = poller.open_conversations, poller.live_session_ids
poller.open_conversations = lambda agents: {"sheet|live": ("guid-live", "live")}
poller.live_session_ids = lambda agents: {"guid-live"}
try:
    rt, cfg = setup([item("fwd", "sheet|live", "max"), item("new1", None, "ned")], target=1)
    outcome["fwd"] = poller.HANDED
    poller.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
    check("the one slot still went to the new item", [e[0] for e in launched], ["new1"])
    check("both recorded, nothing pending", (sorted(seen["sheet"]), pending.load_all(rt)), (["fwd", "new1"], []))
    check("the hand-over is not listed as a peer launching this pass", launched[0][3], [])

    print("\ndispatch_pass: an item routed to a live worker holds its correspondent, since it may fall back")
    rt, cfg = setup([item("fwd", "sheet|live", "max", received=LEAD), item("other", None, "max")])
    outcome["fwd"] = True  # the note isn't delivered, so the routed item launches its own worker
    poller.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
    check("one worker for Max; his other item waits", ([e[0] for e in launched], ids(pending.load_all(rt))),
          (["fwd"], ["other"]))

    print("\ndispatch_pass: hand-overs decided in one pass count toward a batch holder's BATCH_MAX")
    rt, cfg = setup([item(f"late{n}", "sheet|live", f"co{n}") for n in range(4)])
    os.makedirs(os.path.join(rt, "seeds"))
    os.makedirs(os.path.join(rt, "items"))
    for n in range(poller.BATCH_MAX - 2):
        with open(os.path.join(rt, "seeds", f"h{n}.prompt.txt.session"), "w", encoding="utf-8") as f:
            f.write("guid-live")
        with open(os.path.join(rt, "items", f"h{n}.json"), "w", encoding="utf-8") as f:
            json.dump({"conversationKey": "sheet|live", "correspondent": f"old{n}", "batch": True}, f)
    for n in range(4):
        outcome[f"late{n}"] = poller.HANDED
    poller.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
    check("two handed to fill the holder, two held at the cap", len(pending.load_all(rt)), 2)
finally:
    poller.open_conversations, poller.live_session_ids = real_open, real_live

print("\ndispatch_pass: an item whose capture fails is skipped, and the rest of the pass launches")


class Flaky(Provider):
    def capture(self, it, iid, runtime_dir):
        if iid == "broken":
            raise OSError("disk full")
        return super().capture(it, iid, runtime_dir)


rt, cfg = setup([item("broken", None, "rae", received=LEAD), item("works", None, "sal")])
log = []
poller.dispatch_pass(cfg, {"sheet": Flaky()}, rt, rt, pending.load_all(rt), log=log.append)
check("the other item launched", [e[0] for e in launched], ["works"])
check("the broken one stays pending", ids(pending.load_all(rt)), ["broken"])
check("the skip is logged", any("broken skipped this pass" in line for line in log), True)

print("\ndispatch_pass: each pass writes one summary line to the keeper's log")
rt, cfg = setup([item("p1", None, "oz"), item("p2", None, "pam"), item("p3", None, "quin")], target=2)
outcome["p2"] = False
log = []
poller.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt), log=log.append)
check("one line", len(log), 1)
line = log[0] if log else ""
for part in ("2 slot(s) open", "launched 1 worker(s)", "1 failed", "held 1:", "1 no slot",
             "buffer 0/2 waiting, 0/40 total"):
    check(f"says {part!r}", part in line, True)
rt, cfg = setup([item("h1", None, "zed"), item("h2", None, "zed")], target=0)
log = []
poller.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt), log=log.append)
poller.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt), log=log.append)
check("two identical held passes log once", len(log), 1)
rt, cfg = setup([])
log = []
poller.dispatch_pass(cfg, prov, rt, rt, [], log=log.append)
check("an empty pass stays out of the log", log, [])

print("\nrun_launches: finishes in decided order, and a finish that raises leaves the rest to finish")
order = []


def job(name, wait, fail=False):
    def finish(result):
        if fail:
            raise ValueError("bad record")
        order.append((name, result))
    return poller.Launch(name, None, lambda j: (time.sleep(wait), name)[1], finish)


poller.run_launches([job("slow", 0.3), job("raises", 0.0, fail=True), job("fast", 0.0)])
check("decided order, past the failed finish", order, [("slow", "slow"), ("fast", "fast")])

print(f"\n{'FAILED: ' + ', '.join(failures) if failures else 'all checks passed'}")
sys.exit(1 if failures else 0)
