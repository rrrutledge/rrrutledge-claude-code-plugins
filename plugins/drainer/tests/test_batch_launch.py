"""Tests for the batch launch: pending needs-you items sharing a conversation key launch together as
one worker, up to BATCH_MAX, skipping screen-flagged items and items whose correspondent already has an
open worker; a live holder at the cap takes no more forwarded items; a forward waits while its
correspondent has an open worker outside the conversation; on demand, a worker on a DM's thread leaves the
DM's top-level item free; and the batch seed, receipts, and title.

Run directly:
    python plugins/drainer/tests/test_batch_launch.py
"""
import json
import os
import sys
import tempfile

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


def item(iid, key=None, who=None, received="2026-12-01T09:00Z", **fields):
    it = {"id": iid, "subject": f"subject {iid}", "received": received, "_id": iid, "_source": "sheet",
          "_bucket": "needs-you", "_kind": "reply", "_complexity": "simple", "key": key, "who": who}
    it.update(fields)
    return it


class Provider(provider_base.ProviderBase):
    name = "sheet"
    subject = None
    holds_by_correspondent = True

    def conversation_key(self, it):
        return it.get("key")

    def correspondent(self, it):
        return it.get("who")

    def capture(self, it, iid, runtime_dir):
        path = os.path.join(runtime_dir, "items", f"{iid}.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"id": iid, "source": "sponsorship-sheet", "subject": it["subject"],
                       "correspondent": it.get("_correspondent")}, f)
        return path

    def clear(self, it):
        return None

    def batch_title(self, items):
        return self.subject


launches = []  # (lead id, [swept ids], title)
forwarded = []  # items whose launch handed them to their conversation's live worker
deliver = [True]  # whether that hand-over's note is delivered
seen = {}
sessions.seen_state = lambda cmd, rt_, source, iid, label: seen.setdefault(source, {}).__setitem__(iid, label)
provider_base.load_seen = lambda rt_, source: dict(seen.get(source, {}))


launch_work = {}  # lead id -> (work, own_only) its launch named


def fake_spawn(iid, json_file, repo, rt_, model, local, config, it, batch=(), title=None, work=None,
               own_only=False, **k):
    if it.get("_handTo") and deliver[0]:
        forwarded.append(iid)
        return poller.HANDED
    launches.append((iid, [b[0] for b in batch], title))
    launch_work[iid] = (work, own_only)
    return True


poller.launching.spawn_worker = fake_spawn
agents_scan = []
sessions.all_agents = lambda rt: agents_scan
# session-mgr's answer to who holds each conversation, as `hold` below sets it up.
conv_holders = {}
sessions.work_holders = lambda prefix, agents: {sessions.WORK_PREFIX + k: v for k, v in conv_holders.items()}

prov = {"sheet": Provider()}


def setup(entries):
    rt_ = tempfile.mkdtemp(prefix="batch-")
    for e in entries:
        pending.put(rt_, e)
    seen.clear()
    launches.clear()
    conv_holders.clear()
    cfg = {"runtime_dir": rt_, "target_reviewable": 3, "max_launches": 3, "worker_model": "sonnet",
           "worker_model_complex": "opus", "local_dir": rt_}
    return rt_, cfg


def ids(entries):
    return sorted(e["_id"] for e in entries)


def hold(rt_, iid, guid, rec):
    """Leave the receipt and captured item a worker `guid` holding item `iid` leaves behind, with
    session-mgr reporting it the live holder of the item's conversation."""
    if rec.get("conversationKey"):
        conv_holders.setdefault(rec["conversationKey"], (guid, "live"))
    for sub in ("seeds", "items"):
        os.makedirs(os.path.join(rt_, sub), exist_ok=True)
    with open(os.path.join(rt_, "seeds", f"{iid}.prompt.txt.session"), "w", encoding="utf-8") as f:
        f.write(guid)
    with open(os.path.join(rt_, "items", f"{iid}.json"), "w", encoding="utf-8") as f:
        json.dump(rec, f)


def stamped(rt_, iid, field):
    with open(os.path.join(rt_, "items", f"{iid}.json"), encoding="utf-8") as f:
        return json.load(f).get(field)


K = "sheet|batch|Capture Rate|Contacted"

print("dispatch_pass: items sharing a key launch as one batch worker in one slot")
rt, cfg = setup([item("r1", K, "acme"), item("r2", K, "bolt"), item("r3", K, "cora"),
                 item("solo", None, "dyna"), item("other", "sheet|batch|X|Prospect", "eon")])
n = poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
batch = next(entry for entry in launches if entry[0] in ("r1", "r2", "r3"))
check("one launch holds all three rows", sorted([batch[0], *batch[1]]), ["r1", "r2", "r3"])
check("the other key and the keyless item get their own workers", len(launches), 3)
check("three workers, three slots", n, 3)
check("every row is recorded seen", sorted(seen.get("sheet", {})), ["other", "r1", "r2", "r3", "solo"])
check("nothing stays pending", pending.load_all(rt), [])
check("each swept row carries the key, so later passes find its worker",
      [stamped(rt, i, "conversationKey") for i in batch[1]], [K, K])
check("each swept row's correspondent is held",
      sorted(poller.launch_holds.load_launch_holds(rt, poller.datetime.now(poller.timezone.utc))["corrs"]),
      ["acme", "bolt", "cora", "dyna", "eon"])

print("\ndispatch_pass: the batch title is the source label plus the provider's subject")
prov["sheet"].subject = "Capture Rate check-ins"
rt, cfg = setup([item("r1", K, "acme"), item("r2", K, "bolt")])
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
check("provider subject", launches[0][2], "Sponsorship: Capture Rate check-ins")
prov["sheet"].subject = None
rt, cfg = setup([item("r1", K, "acme"), item("r2", K, "bolt"), item("r3", K, "cora")])
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
check("no subject -> the lead's title plus (+N more)", launches[0][2].endswith(" (+2 more)"), True)
long_title = poller.launching.batch_title(None, 29, "a", os.path.join(rt, "items", "r1.json"))
check("the fallback title keeps its (+N more) within 50 characters",
      (len(long_title) <= 50, long_title.endswith(" (+29 more)")), (True, True))

print("\ndispatch_pass: the sweep skips a flagged row and a row whose correspondent is already open")
rt, cfg = setup([item("r1", K, "acme"), item("r2", K, "bolt", _screen={"flag": True, "reason": "odd"}),
                 item("r3", K, "cora"), item("f1", "sheet|foundation", "cora", received="2026-12-01T10:00Z")])
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
by_lead = {entry[0]: entry[1] for entry in launches}
check("Cora's other row launched first, so her batch row waits", "r3" in by_lead.get("r1", []), False)
check("the flagged row gets its own worker", by_lead.get("r2"), [])
check("the batch is the lead alone", by_lead.get("r1"), [])
check("Cora's batch row stays pending", ids(pending.load_all(rt)), ["r3"])

print("\ndispatch_pass: the sweep stops at BATCH_MAX; the rest wait for the full worker")
rows = [item(f"r{i:02d}", K, f"co{i}") for i in range(poller.dispatch.BATCH_MAX + 3)]
rt, cfg = setup(rows)
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
check("one launch", len(launches), 1)
check("it holds BATCH_MAX items", 1 + len(launches[0][1]), poller.dispatch.BATCH_MAX)
check("the 3 over the cap stay pending, held behind the launch", len(pending.load_all(rt)), 3)

print("\ndispatch_pass: a live holder at BATCH_MAX takes no more forwarded items")
rt, cfg = setup([item("late", K, "zed")])
for i in range(poller.dispatch.BATCH_MAX):
    hold(rt, f"h{i}", "guid-batch", {"conversationKey": K, "correspondent": f"co{i}", "batch": True})
agents_scan = [{"id": "guid-batch", "sessionId": "guid-batch", "pid": 9, "kind": "background", "status": "busy"}]
real_live, real_resolver = sessions.live_session_ids, sessions.holder_resolver
sessions.live_session_ids = lambda agents: {"guid-batch"}
sessions.holder_resolver = lambda: lambda guid: [(guid, 0)]
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
check("not forwarded, not launched", (forwarded, launches), ([], []))
check("stays pending", ids(pending.load_all(rt)), ["late"])
os.remove(os.path.join(rt, "items", "h0.json"))
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
check("below the cap it forwards", forwarded, ["late"])
check("a handed item is recorded seen and leaves the pending list",
      (seen.get("sheet", {}).get("late"), pending.load_all(rt)), ("needs-you", []))
check("a handed item names its conversation, so it counts against the holder",
      stamped(rt, "late", "conversationKey"), K)

print("\ndispatch_pass: a forward whose note can't be delivered launches its own worker, whether or not there is room")
rt, cfg = setup([item("miss", "sheet|thread", "acme")])
hold(rt, "t0", "guid-batch", {"conversationKey": "sheet|thread", "correspondent": "acme"})
cfg["max_launches"] = 0
forwarded.clear()
deliver[0] = False
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
deliver[0] = True
check("launched beside the holder", ([e[0] for e in launches], forwarded), (["miss"], []))
check("it does not claim the conversation the holder keeps", stamped(rt, "miss", "conversationKey"), None)
check("recorded seen", seen.get("sheet", {}).get("miss"), "needs-you")

print("\ndispatch_pass: an ordinary conversation's worker takes every follow-up, past BATCH_MAX")
rt, cfg = setup([item("dm-26", K, "zed")])
for i in range(poller.dispatch.BATCH_MAX):
    hold(rt, f"m{i}", "guid-batch", {"conversationKey": K, "correspondent": "zed"})
forwarded.clear()
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
check("forwarded", forwarded, ["dm-26"])

print("\ndispatch_pass: a forward to a batch waits while its correspondent has an open worker outside it")
rt, cfg = setup([item("acme-cr", K, "acme"), item("bolt-cr", K, "co1")])
hold(rt, "h1", "guid-batch", {"conversationKey": K, "correspondent": "co1", "batch": True})
hold(rt, "acme-f", "guid-other", {"conversationKey": "sheet|foundation", "correspondent": "acme"})
sessions.live_session_ids = lambda agents: {"guid-batch", "guid-other"}
forwarded.clear()
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
check("Acme waits for its Foundation worker; the holder's own correspondent still forwards",
      (forwarded, ids(pending.load_all(rt))), (["bolt-cr"], ["acme-cr"]))

print("\ndispatch_pass: a forward to an ordinary conversation ignores the correspondent's other workers")
rt, cfg = setup([item("thread-reply", "sheet|thread", "acme")])
hold(rt, "t1", "guid-batch", {"conversationKey": "sheet|thread", "correspondent": "bolt"})
hold(rt, "acme-b", "guid-other", {"conversationKey": K, "correspondent": "acme", "batch": True})
forwarded.clear()
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
check("forwarded", forwarded, ["thread-reply"])


class SlackProvider(Provider):
    name = "slack"
    holds_by_correspondent = False

    def conversation_key(self, it):
        thread = it.get("threadTs")
        return f"slack|{it['channel']}|{thread}" if thread else f"slack|{it['channel']}"


print("\ndispatch_pass on demand: a worker on a thread in the DM leaves its top-level item free to launch")
rt, cfg = setup([item("dm-top", None, "acme", _source="slack", channel="D1")])
hold(rt, "t1", "guid-batch", {"conversationKey": "slack|D1|1700.1", "correspondent": "bolt"})
forwarded.clear()
on_demand = []
poller.dispatch.dispatch_pass(cfg, {"slack": SlackProvider()}, rt, rt, pending.load_all(rt), channel="D1", now=True,
                     on_demand=on_demand)
check("launched, not held behind the thread's worker",
      ([entry[0] for entry in launches], forwarded, ids(pending.load_all(rt))), (["dm-top"], [], []))
sessions.live_session_ids, sessions.holder_resolver = real_live, real_resolver

print("\ndispatch_pass: a batch the provider names marks every item as a batch's; an unnamed one marks none")
prov["sheet"].subject = "Capture Rate check-ins"
rt, cfg = setup([item("r1", K, "acme"), item("r2", K, "bolt")])
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
check("named: lead and swept row both carry batch", [stamped(rt, i, "batch") for i in ("r1", "r2")], [True, True])
prov["sheet"].subject = None
rt, cfg = setup([item("m1", "sheet|thread", "acme"), item("m2", "sheet|thread", "bolt")])
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
check("unnamed: still one launch holding both",
      (len(launches), sorted([launches[0][0], *launches[0][1]])), (1, ["m1", "m2"]))
check("unnamed: no batch mark", [stamped(rt, i, "batch") for i in ("m1", "m2")], [None, None])

print("\ndispatch_pass: each launch names its conversation as its work; a named batch holds it for itself alone")
prov["sheet"].subject = "Capture Rate check-ins"
rt, cfg = setup([item("r1", K, "acme"), item("r2", K, "bolt"), item("t1", "sheet|thread", "cora"),
                 item("x1", "sheet|flagged", "dyna", _screen={"flag": True, "reason": "odd"}),
                 item("solo", None, "eon")])
cfg["max_launches"] = 5
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
prov["sheet"].subject = None
check("named batch: own_only, so a session it hands one item to never holds the conversation",
      launch_work["r1"], (K, True))
check("an ordinary conversation: its key, handoffs included", launch_work["t1"], ("sheet|thread", False))
check("a flagged item and a keyless one name no work", (launch_work["x1"][0], launch_work["solo"][0]), (None, None))

print("\ndispatch_pass: a conversation whose worker is still starting holds its next item")
rt, cfg = setup([item("next", "sheet|thread", "acme")])
conv_holders["sheet|thread"] = ("guid-new", "starting")
forwarded.clear()
poller.dispatch.dispatch_pass(cfg, prov, rt, rt, pending.load_all(rt))
check("held, not forwarded or launched", (forwarded, launches, ids(pending.load_all(rt))), ([], [], ["next"]))

print("\nspawn_worker: a batch seed lists every item and each swept item gets the worker's receipt")
real = load_poller("run_poller_real", own=("launching",))
def fake_launch(prompt_file, **kw):
    with open(prompt_file + ".session", "w", encoding="utf-8") as f:
        f.write("abc12345")
    return "abc12345", "abc12345"


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


real.provider_base.ensure_session = fake_launch
with tempfile.TemporaryDirectory() as tmp:
    rt = os.path.join(tmp, "rt")
    files = [Provider().capture(item(i), i, rt) for i in ("r1", "r2", "r3")]
    real.launching.spawn_worker("r1", files[0], tmp, rt, "sonnet", tmp, tmp, item("r1"), peers=[],
                      batch=[("r2", files[1], item("r2")), ("r3", files[2], item("r3"))], title="Sponsorship: batch")
    with open(os.path.join(rt, "seeds", "r1.prompt.txt"), encoding="utf-8") as f:
        seed = f.read()
    check("says it is a batch of 3", "handling a batch of 3 items" in seed, True)
    check("lists every captured path", all(f"`{p}`" in seed for p in files), True)
    check("points at worker-core's batch section", '"Working a batch"' in seed, True)
    receipts = [read(os.path.join(rt, "seeds", f"{i}.prompt.txt.session")) for i in ("r1", "r2", "r3")]
    check("every item's receipt names the one worker", receipts, ["abc12345"] * 3)

print(f"\n{'FAILED: ' + ', '.join(failures) if failures else 'all checks passed'}")
sys.exit(1 if failures else 0)
