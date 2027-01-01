"""Tests for workers on another computer (engine/poller-core.md, "Workers on another computer"): where a new
worker opens, a launch whose answer is lost, a connection the other computer's SSH server turns away, a follow-up to a worker there, the views that cover both computers,
the sessions that crashed there, a computer that goes silent or leaves the config, and each computer's plugin updates.

The other computer is a second copy of the poller with its own runtime folder, asked through a stand-in for SSH.
Run directly:
    python plugins/drainer/tests/test_other_computer.py
"""
import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import threading
import time
import types
from concurrent.futures import wait
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "skills", "drainer", "scripts")
sys.path.insert(0, SCRIPTS)


from load_script import load_poller  # noqa: E402
def load_quiet_poller(name):
    module = load_poller(name, own=("sessions", "reconcile", "launching", "capacity", "launch_holds", "remote_workers", "dispatch"))
    module.opening.modes_on = lambda: []  # never this machine's own modes
    return module


here, there = load_quiet_poller("poller_here"), load_quiet_poller("poller_there")
import computers  # noqa: E402
import drainer_config  # noqa: E402
import judging  # noqa: E402
import pending  # noqa: E402
import provider_base  # noqa: E402

failures = []
PC = "OTHER-PC"


def check(name, got, want):
    if got == want:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}\n         got:  {got!r}\n         want: {want!r}")
        failures.append(name)


def item(iid, key=None, who=None, **fields):
    return {"id": iid, "subject": f"subject {iid}", "received": "2026-12-01T09:00Z", "_id": iid, "_source": "sheet",
            "_bucket": "needs-you", "_kind": "reply", "_complexity": "simple", "key": key, "who": who, **fields}


class Provider(provider_base.ProviderBase):
    name = "sheet"
    holds_by_correspondent = True

    def __init__(self):
        self.finished = {}

    def conversation_key(self, it):
        return it.get("key")

    def correspondent(self, it):
        return it.get("who")

    def capture(self, it, iid, runtime_dir):
        path = os.path.join(runtime_dir, "items", f"{iid}.json")
        os.makedirs(os.path.join(runtime_dir, "items", f"{iid}.files"), exist_ok=True)
        body = os.path.join(runtime_dir, "items", f"{iid}.files", "body.txt")
        with open(body, "w", encoding="utf-8") as f:
            f.write(f"the body of {iid}")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"id": iid, "source": "sheet", "subject": it["subject"], "correspondent": it.get("who"),
                       "messageId": f"m-{iid}", "bodyFile": body}, f)
        return path

    def clear(self, it):
        return None

    def still_in_inbox_ids(self):
        return {f"m-{iid}" for iid in seen}

    def finished_since(self, recs):
        return {iid: when for iid, when in self.finished.items() if iid in recs}


class Computer:
    """One computer's sessions, and the stubs that make a poller see them."""

    def __init__(self, poller, prefix):
        self.poller, self.prefix = poller, prefix
        poller.sessions.claude_agents = lambda: None if self.agents is None else list(self.agents)
        poller.sessions.work_holders = lambda _, agents: {
            "drainer:" + key: (sid, "live") for key, sid in self.work.items()
            if any(a["sessionId"] == sid and a.get("pid") for a in agents)}
        poller.launching.spawn_worker = self.spawn
        self.reset()

    def reset(self):
        self.rt = tempfile.mkdtemp(prefix=f"{self.prefix}-")
        self.agents, self.work, self.spawned, self.result, self.delay = [], {}, [], True, 0

    def session(self, sid, status="blocked", **fields):
        self.agents.append({"sessionId": sid, "id": sid[:8], "pid": 100 + len(self.agents), "kind": "background",
                            "status": status, "name": f"session {sid}", **fields})

    def spawn(self, iid, json_file, repo, rt, model, local, config, it, peers=None, batch=(), title=None, work=None,
              **rest):
        time.sleep(self.delay)
        self.spawned.append(types.SimpleNamespace(iid=iid, json_file=json_file, batch=[b[0] for b in batch],
                                                  model=model, title=title, note=rest.get("mode_note"), work=work, peers=peers or [], it=it))
        if isinstance(self.result, Exception):
            raise self.result
        if self.result is True:
            sid = f"{self.prefix}-guid-{len(self.spawned)}"
            self.session(sid, status="busy", name=title or iid)
            if work:
                self.work[work] = sid
            os.makedirs(os.path.join(rt, "seeds"), exist_ok=True)
            for one in [iid, *(b[0] for b in batch)]:
                with open(os.path.join(rt, "seeds", f"{one}.prompt.txt.session"), "w", encoding="utf-8") as f:
                    f.write(sid)
        return self.result

    def ids(self):
        return [s.iid for s in self.spawned]


laptop, other = Computer(here, "here"), Computer(there, "there")

seen, queued = {}, {}


def seen_state(cmd, rt, *args):
    if cmd == "record":
        seen[args[1]] = args[2]
    elif cmd == "requeue":
        seen.pop(args[1], None)
    elif cmd == "queue-add":
        with open(args[2], encoding="utf-8") as f:
            queued[args[1]] = json.load(f)
    return types.SimpleNamespace(stdout=json.dumps([{"id": i} for i in queued]), returncode=0)


here.sessions.seen_state = seen_state
real_load_seen = provider_base.load_seen
provider_base.load_seen = lambda rt, source: dict(seen) if rt == laptop.rt else real_load_seen(rt, source)

QUIET = {"cpu": 10, "free_physical_gb": 16, "free_commit_gb": 16}
load, laptop_load = dict(QUIET), dict(QUIET)  # the other computer's, and this one's
computers.load = lambda rt: dict(laptop_load)
measured_afresh = []
computers.measure_afresh = measured_afresh.append

asked, resumed = [], []  # each request's flags, and each session a resume was tried on there
unresumable = set()  # crashed sessions there that a resume fails on
link = {"up": True, "lose": set(), "drop": set()}  # `lose`: the flag runs there and its answer is lost; `drop`: it never runs
there._desktop = lambda: None
there.read_config = lambda repo, runtime_root=None: {"runtime_dir": other.rt, "local_dir": other.rt, "providers": []}
there.ensure_main_worktree = lambda repo: repo
mu = threading.Lock()


def ask(computer, flags, request=None, timeout=90):
    """Run the request in the other poller, both ways through JSON as SSH carries it."""
    flags = [str(f) for f in flags]
    asked.append(flags)
    if not link["up"] or flags[0] in link["drop"]:
        return None
    if flags[0] == "--once":
        return {"code": 0}
    answers = []
    with mu:
        there.computers = types.SimpleNamespace(**{
            **vars(computers), "answer": answers.append,
            "read_request": lambda path: json.loads(json.dumps(request or {}, default=str))})
        there.answer_request(types.SimpleNamespace(status=flags[0] == "--status", stop=flags[0] == "--stop", search=False,
                                                   open="-" if flags[0] == "--open" else None), "R")
    return None if flags[0] in link["lose"] else json.loads(json.dumps(answers[0], default=str))


real_ask, computers.ask = computers.ask, ask
updates = []
real_update, computers.update_plugins = computers.update_plugins, lambda rt, mark=None: updates.append((rt, mark)) or "ERR: offline"
accounts = [tempfile.mkdtemp(), tempfile.mkdtemp()]  # never this machine's own plugins
computers.bg_session = types.SimpleNamespace(DEFAULT_CONFIG_DIR=accounts[0], account_config_dirs=lambda: [None, accounts[1]])
there.capacity.computers = types.SimpleNamespace(**{**vars(computers), "load": lambda rt: dict(load)})
prov = {}


def setup(entries=(), target=5, full=False, skip=(), block=True):
    """Both computers with nothing open and `entries` pending; `full`: this one has no room."""
    laptop.reset()
    other.reset()
    for table in (seen, queued):
        table.clear()
    asked.clear()
    measured_afresh.clear()
    load.update(QUIET)
    laptop_load.update(QUIET, cpu=95 if full else 10)
    link.update(up=True, lose=set(), drop=set())
    here.launch_holds._IN_FLIGHT.clear()
    prov.clear()
    prov["sheet"] = Provider()
    for e in entries:
        pending.put(laptop.rt, e)
    cfg = {"runtime_dir": laptop.rt, "target_reviewable": target, "worker_model": "sonnet",
           "worker_model_complex": "opus", "local_dir": laptop.rt, "providers": ["sheet"], "orphan_grace_minutes": 0}
    if block:
        cfg["computers"] = {PC: {"host": "h", "python": "p", "repo": "R", "skip_sources": list(skip)}}
    return cfg


def dispatch(cfg, config_repo="MAIN", **kw):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        here.dispatch.dispatch_pass(cfg, prov, "L", config_repo, None, **kw)
    return out.getvalue()


def left():
    return sorted(e["_id"] for e in pending.load_all(laptop.rt))


def where():
    return laptop.ids(), other.ids()


def holds():
    return {h.items[0]: h for h in here.launch_holds.Holds(laptop.rt, datetime.now(timezone.utc)).running}


def backdate(minutes):
    """Make the in-flight records and the saved answers this much older."""
    def change(saved, now):
        for entry in saved["inflight"].values():
            entry["since"] = (datetime.fromisoformat(entry["since"]) - timedelta(minutes=minutes)).isoformat()
    here.launch_holds._write(laptop.rt, change)


def silent_for(minutes):
    when = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    computers.save(laptop.rt, PC, asked=when.isoformat())


def opens():
    return [f for f in asked if f[0] == "--open"]


print("where a new worker opens")
cfg = setup([item("a")])
dispatch(cfg)
check("this computer has room: here", where(), (["a"], []))

cfg = setup([item("a")], full=True)
line = dispatch(cfg)
check("this computer is full: there", where(), ([], ["a"]))
check("recorded, and off the pending list", (seen, left(), holds()), ({"a": "needs-you"}, [], {}))
check("the summary line names the computer", ("1 launched and 0 held for another computer" in line, f"{PC} CPU 10%, 16.0 GB free" in line),
      (True, True))
check("this computer's receipt names the session there", here.sessions.session_guid(laptop.rt, "a")[0], "there-guid-1")
with open(other.spawned[0].json_file, encoding="utf-8") as f:
    record = json.load(f)
check("its record's paths point into the other computer's folder",
      os.path.normcase(os.path.normpath(record["bodyFile"])),
      os.path.normcase(os.path.join(other.rt, "items", "a.files", "body.txt")))
with open(record["bodyFile"], encoding="utf-8") as f:
    check("and its attached file is there", f.read(), "the body of a")
check("its seed names the computer most sessions run on", os.environ["COMPUTERNAME"] in other.spawned[0].note, True)
check("the saved request is gone", [n for n in os.listdir(os.path.join(laptop.rt, "opens"))], [])

for name, change, room in (
        ("a session would take its CPU over the limit", {"cpu": 80.1}, False),
        ("a session would take its CPU to the limit", {"cpu": 80}, True),
        ("its CPU isn't measured yet", {"cpu": None}, False),
        ("it is short of physical memory", {"free_physical_gb": 4.4}, False),
        ("it is short of commit memory", {"free_commit_gb": 1.3}, False)):
    cfg = setup([item("a")])
    laptop_load.update(change)
    dispatch(cfg)
    check(f"{name}: {'here' if room else 'there'}", where(), (["a"], []) if room else ([], ["a"]))
for name, change, room in (
        ("too close to its own limit", {"cpu": 80.1}, False), ("just within its own limit", {"cpu": 80}, True),
        ("not measured yet", {"cpu": None}, False), ("short of physical memory", {"free_physical_gb": 3.9}, False),
        ("short of commit memory", {"free_commit_gb": 1.3}, False)):
    cfg = setup([item("a"), item("b", _bucket="auto-handle")], full=True)
    load.update(change)
    line = dispatch(cfg)
    check(f"this computer has no room, and the other is {name}: {'one opens there' if room else 'nothing opens'}",
          (where(), left()), (([], ["a"]), ["b"]) if room else (([], []), ["a", "b"]))
check("the summary line says so", "2 no room" in line, True)

cfg = setup([item("a")], full=True, skip=["sheet"])
dispatch(cfg)
check("a skipped source waits for this computer", (where(), left()), (([], []), ["a"]))
cfg = setup([item("a", needsThisComputer=True)], full=True)
dispatch(cfg)
check("so does an item that needs this computer", (where(), left()), (([], []), ["a"]))
cfg = setup([item("a")], full=True)
link["up"] = False
line = dispatch(cfg)
check("and any item while the other can't be reached", (where(), left()), (([], []), ["a"]))
check("which the summary line says", f"{PC} out of reach" in line, True)
cfg = setup([item("a")], target=0, full=True)
dispatch(cfg)
check("a full waiting pile holds it on both", (where(), left()), (([], []), ["a"]))
cfg = setup([item(i) for i in "abcdef"], target=9)
laptop_load["cpu"], load["cpu"] = 70, 74
line = dispatch(cfg)
check("three fit here and two there, all in one pass, and the sixth waits",
      (len(laptop.spawned), len(other.spawned), len(left())), (3, 2, 1))
check("the summary line says how many fitted", f"room for 3 on {os.environ['COMPUTERNAME']}, 2 on {PC};" in line, True)
check("each computer's load is measured afresh for its launch", set(measured_afresh), {laptop.rt, other.rt})
cfg = setup([item(i) for i in "abc"], block=False)
laptop_load["free_physical_gb"] = 5
dispatch(cfg)
check("memory bounds a batch too", (len(laptop.spawned), len(left())), (2, 1))
HUNG = '{"type":"custom-title"}\n{"type":"mode"}\n'
transcript = os.path.join(tempfile.mkdtemp(prefix="transcript-"), "s1.jsonl")
for name, minutes, written, room in (
        ("with no transcript yet", 10, None, False), ("stuck starting", 10, HUNG, False),
        ("begun", 10, HUNG + '{"type":"user","message":{}}\n', True),
        ("connected and waiting for a first message", 10, HUNG + '{"type":"system","subtype":"bridge_status"}\n', True),
        ("only just opened", 1, HUNG, True), ("dead for hours", 90, HUNG, True)):
    with open(transcript, "w", encoding="utf-8") as f:
        f.write(written or "")
    for module, computer, there_too in ((here, laptop, False), (there, other, True)):
        cfg = setup([item("a")], full=there_too, block=there_too)
        computer.session("s1", startedAt=int((time.time() - 60 * minutes) * 1000))
        real_file = module.capacity.bg_session.transcript_file
        module.capacity.bg_session.transcript_file = lambda sid: transcript if written else None
        dispatch(cfg)
        module.capacity.bg_session.transcript_file = real_file
        check(f"with a session {name} {'there' if there_too else 'here'}, {'one opens' if room else 'nothing opens'}",
              len(computer.spawned), int(room))
cfg = setup([item("a")])
laptop.result = False
dispatch(cfg)
check("and when a launch fails, so a slow one is never overlapped", measured_afresh, [laptop.rt])
cfg = setup([item("a")], full=True)
other.result = False
dispatch(cfg)
check("a launch that failed on another computer goes behind the others",
      here.launch_holds.Holds(laptop.rt, here.datetime.now(here.timezone.utc)).failed, {"a"})
cfg = setup([item("a")], full=True)
laptop.agents = None
dispatch(cfg)
check("a failed scan here opens nothing anywhere", (where(), left()), (([], []), ["a"]))
cfg = setup([item("a", _bucket="auto-handle")], block=False)
laptop.agents = None
dispatch(cfg)
check("not even an auto-handle item here", (where(), left()), (([], []), ["a"]))

cfg = setup([item("a")], block=False)
line = dispatch(cfg)
check("no computers block: no request, and nothing about another in the line",
      (where(), asked, "another computer" in line), ((["a"], []), [], False))
cfg = setup([item("a")], full=True, block=False)
dispatch(cfg)
check("and with no room here, it waits", (where(), left()), (([], []), ["a"]))

print("\nauto-handle items, on-demand runs and batches")
cfg = setup([item("a", _bucket="auto-handle")], target=0, full=True)
dispatch(cfg)
check("an auto-handle item goes there when this computer has no room, however many wait for Russell",
      (where(), seen), (([], ["a"]), {"a": "auto-handle"}))
cfg = setup([item("a", _bucket="auto-handle"), item("n")], block=False)
laptop_load["cpu"] = 80
dispatch(cfg)
check("with nothing waiting for Russell, a needs-you item takes the one opening", (where(), left()), ((["n"], []), ["a"]))
cfg = setup([item("a", None, "ann", _bucket="auto-handle"), item("n", None, "ann")], block=False)
dispatch(cfg)
check("and an auto-handle item from the same person waits behind it", (where(), left()), ((["n"], []), ["a"]))
cfg = setup([item("a", _bucket="auto-handle"), item("n")], block=False)
laptop.session("s1")
laptop_load["cpu"] = 80
dispatch(cfg)
check("with something waiting, the auto-handle item does", (where(), left()), ((["a"], []), ["n"]))
for bucket in ("needs-you", "auto-handle"):
    cfg = setup([item("a", _bucket=bucket)], full=True)
    load["cpu"] = 95
    dispatch(cfg, channel="C", now=True, on_demand=[])
    check(f"--now opens a {bucket} item here though no computer has room", where(), (["a"], []))
cfg = setup([item("a")], full=True)
dispatch(cfg, channel="C", now=True, launcher_id="x", on_demand=[])
check("a run that resumes its launcher opens here", where(), (["a"], []))
cfg = setup([item("k1", "sheet|k", received="2026-12-01T10:00Z"), item("k2", "sheet|k"),
             item("k3")], full=True)
load["cpu"] = 80
dispatch(cfg)
check("one conversation's items go along as one worker, and the next waits for room",
      (where(), other.spawned[0].batch, sorted(seen), left()), (([], ["k1"]), ["k2"], ["k1", "k2"], ["k3"]))

print("\na launch that fails there")
for name, result in (("returns nothing", False), ("raises", RuntimeError("no claude"))):
    cfg = setup([item("a")], full=True)
    other.result = result
    dispatch(cfg)
    check(f"{name}: pending, unrecorded, not in flight", (left(), seen, holds()), (["a"], {}, {}))
    other.result = True
    dispatch(cfg)
    check("  the computer gets nothing more for now", (len(opens()), left()), (1, ["a"]))
    computers.save(laptop.rt, PC, failed=(datetime.now(timezone.utc) - timedelta(minutes=16)).isoformat())
    dispatch(cfg)
    check("  and then it does", (len(opens()), left()), (2, []))

print("\na launch whose answer is lost")
cfg = setup([item("a", "sheet|k", "ann", received="2026-12-01T10:00Z"), item("b", None, "ann")], full=True)
link["lose"] = {"--open"}
dispatch(cfg)
check("it opened there, and stays in flight here", (other.ids(), list(holds()), left()), (["a"], ["a"], ["a", "b"]))
link["lose"] = set()
dispatch(cfg)
check("not asked again within five minutes, and its correspondent holds", (len(opens()), left()), (1, ["a", "b"]))
backdate(6)
pending.remove(laptop.rt, "sheet", "b")
here.launch_holds._IN_FLIGHT.clear()  # a new keeper has none of the old one's launches
dispatch(cfg)
check("asked again: the same launch, one worker", (len(opens()), other.ids()), (2, ["a"]))
check("and settled as launched", (seen, left(), holds()), ({"a": "needs-you"}, [], {}))

cfg = setup([item("a")], full=True)
link["drop"] = {"--open"}
dispatch(cfg)
check("a request that never arrived is in flight too", (other.ids(), list(holds())), ([], ["a"]))
backdate(45)
link["up"] = False
dispatch(cfg)
check("past 30 minutes with no answer, still held", (list(holds()), left()), (["a"], ["a"]))
link.update(up=True, drop=set())
backdate(6)
dispatch(cfg)
check("it opens when the computer is back", (other.ids(), left(), holds()), (["a"], [], {}))

cfg = setup([item("a")], target=1, full=True)
link["drop"] = {"--open"}
dispatch(cfg)
laptop_load.update(QUIET)
pending.put(laptop.rt, item("b"))
dispatch(cfg)
check("an unanswered launch counts as one that will wait for Russell", (laptop.ids(), left()), ([], ["a", "b"]))
laptop.session("listed", status="busy", name=holds()["a"].title)
dispatch(cfg)
check("until the scan lists its session, which is busy", laptop.ids(), ["b"])

cfg = setup([item("a")], full=True)
link["lose"], other.result = {"--open"}, False
dispatch(cfg)
link["lose"] = set()
backdate(6)
dispatch(cfg)
check("a lost answer that was a failure leaves the item pending", (other.ids(), left(), holds()), (["a"], ["a"], {}))

cfg = setup([item("a")], full=True)
link["lose"] = {"--open"}
lines = []
dispatch(cfg, channel="C", on_demand=lines)
check("an on-demand run reports it as still launching", (lines, list(holds())),
      (["held a - its worker is still launching, retry shortly"], ["a"]))

cfg = setup([item("a")], full=True)
other.delay = 1
real_wait, here.launch_holds.LAUNCH_WAIT = here.launch_holds.LAUNCH_WAIT, 0
dispatch(cfg, leave_running=True)
check("a slow launch there is in flight",
      [(h.items, h.computer) for h in here.launch_holds.Holds(laptop.rt, datetime.now(timezone.utc)).running], [(["a"], PC)])
here.launch_holds.LAUNCH_WAIT = real_wait
wait([future for _, future in here.launch_holds._IN_FLIGHT])
other.delay = 0
dispatch(cfg, leave_running=True)
check("and a later pass finishes it", (other.ids(), len(opens()), left(), holds()), (["a"], 1, [], {}))

cfg = setup([item("a")], full=True)
link["lose"] = {"--open"}
dispatch(cfg)
link["lose"] = set()
backdate(6)
dispatch(cfg, channel="C", on_demand=[])
check("an on-demand run doesn't ask again about it", (len(opens()), list(holds())), (1, ["a"]))
loaded = prov.pop("sheet")
dispatch(cfg)
check("held while its source's adapter doesn't load", (len(opens()), list(holds())), (1, ["a"]))
cfg["providers"] = ["trello"]
dispatch(cfg)
check("and dropped once its source leaves the config", (len(opens()), holds()), (1, {}))
prov["sheet"] = loaded

print("\nan item on a named account")
real_named, real_states, real_serve = there.named_account, there.headless.account_states, there.headless.can_serve
states = {"here": True, "there": True}  # whether the account can take work on each computer
registered = {"there": True}


def can_serve(account, rt):
    return states["here" if rt == laptop.rt else "there"]


for poller in (here, there):
    poller.headless.can_serve = can_serve
real_dir, here.launching.account_dir = here.launching.account_dir, lambda it: None
here.dispatch.named_account = here.remote_workers.named_account = lambda it: it.get("account")
there.named_account = lambda it: it.get("account") if registered["there"] else None
there.headless.account_states = lambda rt: (["acme"], {}) if registered["there"] and states["there"] else (
    [], {"acme": "auth"} if registered["there"] else {})


def acme(iid, **fields):
    return item(iid, account="acme", **fields)


dispatch(setup([acme("a")], full=True))
check("opens there when its account can take work there", (where(), left()), (([], ["a"]), []))
states["there"] = False
dispatch(setup([acme("a"), item("b")], full=True))
check("waits when the account is stopped there, while other work goes", (where(), left()), (([], ["b"]), ["a"]))
registered["there"] = False
dispatch(setup([acme("a")], full=True))
check("  or isn't registered there", (where(), left()), (([], []), ["a"]))
registered["there"], states["there"], states["here"] = True, True, False
dispatch(setup([acme("a")]))
check("goes there when its account is stopped here, with room on both", (where(), left()), (([], ["a"]), []))
dispatch(setup([acme("a")], skip=["sheet"]), now=True)
check("and waits when no computer can take it, --now included", (where(), left()), (([], []), ["a"]))
load_full = setup([acme("a")])
load.update(cpu=95)
dispatch(load_full, now=True)
check("--now never opens it here while its account is stopped here", (where(), left()), (([], []), ["a"]))
capped = setup([acme("a")])
capped["max_launches"] = 1
dispatch(capped)
check("nor does a run capped by --max-launches", (where(), left()), (([], []), ["a"]))
dispatch(setup([acme("a", needsThisComputer=True)]))
check("a crashed session on it waits for this computer", (where(), left()), (([], []), ["a"]))
states["here"] = True

cfg = setup([acme("a", key="k")], full=True)
dispatch(cfg)
states["there"] = False
pending.put(laptop.rt, acme("b", key="k"))
dispatch(cfg)
check("a follow-up waits while the account is stopped on its worker's computer", (where(), left()), (([], ["a"]), ["b"]))
states["there"] = True
dispatch(cfg)
check("  and goes to that worker after", (other.ids(), left()), (["a", "b"], []))

# The status listed the account, and by the launch it can't take work.
states["there"] = False
there.headless.account_states = lambda rt: (["acme"], {})
cfg = setup([acme("a")], full=True)
line = dispatch(cfg)
check("a launch that finds it stopped starts nothing", (where(), left(), holds()), (([], []), ["a"], {}))
check("  the log says why", "the acme account isn't registered here" in line, True)
pending.put(laptop.rt, item("b"))
there.headless.account_states = lambda rt: ([], {"acme": "auth"})
dispatch(cfg)
check("  and that computer still takes other work", (where(), left()), (([], ["b"]), ["a"]))
states["there"], registered["there"] = True, False
there.headless.account_states = lambda rt: (["acme"], {})
dispatch(setup([acme("a")], full=True))
check("nor does one for a name no longer registered there", (where(), left()), (([], []), ["a"]))
here.dispatch.named_account = here.remote_workers.named_account = lambda it: None
dispatch(setup([acme("a")], full=True))
check("a name nobody registered goes there as general work", (where(), left()), (([], ["a"]), []))
here.launching.account_dir = real_dir
here.dispatch.named_account = here.remote_workers.named_account = there.named_account = real_named
for poller in (here, there):
    poller.headless.can_serve, poller.headless.account_states = real_serve, real_states

print("\none launch id opens one worker")
request = {"launch": "L1", "runtime_dir": laptop.rt, "items": [item("z")], "model": "sonnet", "files": {},
           "acks": {"sheet|z": {"status": "sent"}}, "spawn": {"peers": [], "title": "Z", "mode_note": ""}}
setup()
other.delay = 0.5
answers = []
threads = [threading.Thread(target=lambda: answers.append(there.open_here(
    request, {"runtime_dir": other.rt, "local_dir": other.rt}, "R", "R"))) for _ in range(2)]
for t in threads:
    t.start()
for t in threads:
    t.join()
other.delay = 0
answers.append(there.open_here(request, {"runtime_dir": other.rt, "local_dir": other.rt}, "R", "R"))
check("two at once and one after", (other.ids(), {(a["result"], a["session"]) for a in answers}),
      (["z"], {("launched", "there-guid-1")}))
check("the acknowledgement entry came along", there.remote_workers.load_ack_ledger(other.rt), {"sheet|z": {"status": "sent"}})
request["launch"] = "L2"
with open(there.remote_workers.open_file(other.rt, "L2", "result"), "w", encoding="utf-8") as f:
    json.dump({"began": time.time() - 60}, f)
again = there.open_here(request, {"runtime_dir": other.rt, "local_dir": other.rt}, "R", "R")
check("a try that died after its receipt counts as launched", (again["result"], other.ids()), ("launched", ["z"]))
with open(there.remote_workers.open_file(other.rt, "L3", "result"), "w", encoding="utf-8") as f:
    json.dump({"began": time.time() - 60}, f)
handover = {**request, "launch": "L3", "items": [{**request["items"][0], "_handTo": "there-guid-1"}]}
again = there.open_here(handover, {"runtime_dir": other.rt, "local_dir": other.rt}, "R", "R")
check("and one that died after handing its item over, as handed", (again["result"], other.ids()), ("handed", ["z"]))


def through_desktop(launch, output, code):
    """The answer to --open from outside the desktop, when the desktop launch ends with `output` and `code`."""
    got, submitted = [], []
    there._desktop = lambda: types.SimpleNamespace(
        NOTHING_LAUNCHED=1, submit=lambda args, script: submitted.append(args) or (code, output))
    there.computers = types.SimpleNamespace(**{**vars(computers), "answer": got.append,
                                               "read_request": lambda path: {**request, "launch": launch}})
    with contextlib.redirect_stdout(io.StringIO()):
        there.answer_request(types.SimpleNamespace(status=False, stop=False, open="-", search=False), "R")
    there._desktop = lambda: None
    return [a["result"] for a in got], len(submitted)


NOTHING = "desktop_launch: the task did not start"
check("a desktop that starts nothing is a failure", through_desktop("L4", NOTHING, 1), (["failed"], 1))
check("any other silence is no answer", through_desktop("L4", "Traceback", 1), ([], 1))
with open(there.remote_workers.open_file(other.rt, "L5", "result"), "w", encoding="utf-8") as f:
    json.dump({"began": time.time()}, f)
check("nor is it a failure once an earlier try has begun", through_desktop("L5", NOTHING, 1), ([], 1))
check("and a saved result is answered without the desktop", through_desktop("L2", NOTHING, 1), (["launched"], 0))
check("paths move whatever their slashes, and only whole folder names",
      there.remote_workers.moved(rb"C:\\Lap\\rt\\items c:/lap/RT/x C:\Lap\rt2", "C:/Lap/rt", r"D:\far"),
      rb"D:/far\\items D:/far/x C:\Lap\rt2")

print("\na worker there is in every view here")
cfg = setup([item("a", "sheet|k", "ann")], full=True)
dispatch(cfg)
agents = here.sessions.all_agents(laptop.rt)
check("its conversation, its correspondent and its session",
      (here.sessions.open_conversations(laptop.rt, agents), here.sessions.open_correspondents(laptop.rt, here.sessions.live_session_ids(agents))),
      ({"sheet|k": ("there-guid-1", "live")}, {"ann"}))
check("while it works it doesn't count as waiting", here.sessions.waiting_count(agents), 0)
other.agents[0]["status"] = "blocked"
pending.put(laptop.rt, item("n1", None, "ann"))
dispatch(cfg)
check("another item from the same person waits", left(), ["n1"])
pending.remove(laptop.rt, "sheet", "n1")
agents = here.sessions.all_agents(laptop.rt)
check("once it waits for Russell it counts as waiting", here.sessions.waiting_count(agents), 1)
seen["a"] = "needs-you"
cfg_r = {**cfg, "orphan_grace_minutes": -1}
with contextlib.redirect_stdout(io.StringIO()):
    check("reconcile leaves its item alone",
          here.reconcile.reconcile_unhandled(laptop.rt, cfg_r, [prov["sheet"]], here.sessions.live_session_ids(agents)), 0)
stops = []
there.reconcile.stop_finished_worker = lambda agent, finished_at: stops.append((agent["sessionId"], finished_at)) or True
prov["sheet"].finished = {"a": datetime.now(timezone.utc)}
with contextlib.redirect_stdout(io.StringIO()):
    check("a dry run stops nothing", (here.reconcile.close_finished_workers(
        laptop.rt, [prov["sheet"]], agents, dry_run=True, others=cfg["computers"]), stops), (1, []))
    check("a finished worker is stopped there", (here.reconcile.close_finished_workers(
        laptop.rt, [prov["sheet"]], agents, others=cfg["computers"]), stops),
        (1, [("there-guid-1", prov["sheet"].finished["a"])]))

pending.put(laptop.rt, item("b", "sheet|k", "ann"))
other.result = there.HANDED
dispatch(cfg)
check("a hand-over starts no new measurement", measured_afresh.count(other.rt), 1)
check("a follow-up goes to it there", (where(), other.spawned[1].work, seen.get("b"), left()),
      (([], ["a", "b"]), "sheet|k", "needs-you", []))
pending.put(laptop.rt, item("c", "sheet|k", "ann"))
link["up"] = False
dispatch(cfg)
check("and waits while that computer can't be reached", (where(), left()), (([], ["a", "b"]), ["c"]))

pending.remove(laptop.rt, "sheet", "c")
link["up"] = True
with open(other.spawned[1].json_file, encoding="utf-8") as f:
    check("the follow-up's record there names the conversation, so it counts against a batch's cap",
          json.load(f).get("conversationKey"), "sheet|k")

cfg = setup([item("p", None, "pat"), item("q", None, "quin")])
laptop_load["cpu"] = 80
laptop.session("mine", status="busy", name="my session", state="working")
other.session("theirs", status="busy", name="their session", state="working")
dispatch(cfg)
mine = {p["name"]: p["state"] for p in laptop.spawned[0].peers}
theirs = {p["name"]: p["state"] for p in other.spawned[0].peers}
check("a seed here says which sessions are there", (mine["my session"], mine["their session"]),
      ("working", f"working, on {PC}"))
check("and a seed there, which are here", (theirs["their session"], theirs["my session"]),
      ("working", f"working, on {os.environ['COMPUTERNAME']}"))

print("\na computer that goes silent")
cfg = setup([item("a", "sheet|k")], full=True)
dispatch(cfg)
other.agents[0]["status"] = "blocked"
dispatch(cfg)
link["up"] = False
silent_for(29)
check("under 30 minutes its session still waits for Russell", here.sessions.waiting_count(here.sessions.all_agents(laptop.rt)), 1)
silent_for(31)
agents = here.sessions.all_agents(laptop.rt)
check("past it, no longer", here.sessions.waiting_count(agents), 0)
check("and it still holds its conversation", here.sessions.open_conversations(laptop.rt, agents), {"sheet|k": ("there-guid-1", "live")})
spec = importlib.util.spec_from_file_location("run_digest", os.path.join(SCRIPTS, "run-digest.py"))
digest = importlib.util.module_from_spec(spec)
spec.loader.exec_module(digest)
check("the digest names it and what it holds", (PC in digest.silent_computers(laptop.rt),
                                                "holding 1 item(s): a" in digest.silent_computers(laptop.rt)),
      (True, True))
silent_for(5)
check("and says nothing of one in reach", digest.silent_computers(laptop.rt), "")

print("\nits digest queue, and taking it out of the config")
cfg = setup([item("a")], full=True)
dispatch(cfg)
there.sessions.seen_state("queue-add", other.rt, "sheet", "a", os.path.join(other.rt, "items", "a.json"))
dispatch(cfg)
check("an entry moves to this computer's queue, its paths moved back",
      os.path.normcase(os.path.normpath(queued["a"]["bodyFile"])),
      os.path.normcase(os.path.join(laptop.rt, "items", "a.files", "body.txt")))
check("still on the queue there until the next request", len(there.own_status(other.rt)["queue"]), 1)
queued.clear()
dispatch(cfg)
check("which clears it there, and adds nothing twice", (there.own_status(other.rt)["queue"], queued), ([], {}))
link["lose"] = {"--open"}
pending.put(laptop.rt, item("b"))
dispatch(cfg)
check("a launch is in flight there", list(holds()), ["b"])
cfg["computers"] = {}
cfg["providers"] = []
dispatch(cfg)
check("a config that couldn't be read forgets nothing", (list(computers.load_all(laptop.rt)), list(holds())), ([PC], ["b"]))
cfg["providers"] = ["sheet"]
dispatch(cfg, config_repo="L")
check("nor does one read from the checkout, whatever branch that is on", list(computers.load_all(laptop.rt)), [PC])
dispatch(cfg)
check("out of the config: forgotten, and its held item is on the digest queue",
      (computers.load_all(laptop.rt), queued["a"]["leftOn"]), ({}, PC))
check("its unanswered launch is dropped, and the item waits here", (holds(), left()), ({}, ["b"]))

print("\nwork sent back from there")
spec = importlib.util.spec_from_file_location("send_back", os.path.join(SCRIPTS, "send-back.py"))
send_back = importlib.util.module_from_spec(spec)
spec.loader.exec_module(send_back)
send_back.sessions = there.sessions


def sends_back(sid="there-guid-1", closes=True, done=()):
    """The worker `sid` over there runs send-back.py; without `closes` its session is still open after."""
    notes = os.path.join(other.rt, "notes.txt")
    with open(notes, "w", encoding="utf-8") as f:
        f.write("found the thread")
    send_back.close = lambda: other.agents.clear() or 0 if closes else 0
    os.environ["CLAUDE_CODE_SESSION_ID"] = sid
    with contextlib.redirect_stdout(io.StringIO()):
        return send_back.main(["--runtime-dir", other.rt, "--notes-file", notes, *(a for iid in done for a in ("--done", iid))])


def record_here(iid):
    with open(os.path.join(laptop.rt, "items", f"{iid}.json"), encoding="utf-8") as f:
        return json.load(f)


real_session_id = os.environ.get("CLAUDE_CODE_SESSION_ID")
NOTES = f"Sent back from {os.environ['COMPUTERNAME']}.\n\nfound the thread"
cfg = setup([item("a")], full=True)
dispatch(cfg)
check("a worker there is pointed to send-back.md", "send-back.md" in other.spawned[-1].note, True)
with open(record_here("a")["bodyFile"], "w", encoding="utf-8") as f:
    f.write("the first capture")
sends_back(closes=False)
dispatch(cfg)
check("while its session is still open, nothing comes back", (left(), seen, queued), ([], {"a": "needs-you"}, {}))
other.agents.clear()
dispatch(cfg)
check("then it is pending again, off the digest queue, and never goes back there",
      (left(), seen, queued, other.ids()), (["a"], {}, {}, ["a"]))
laptop_load.update(QUIET)
dispatch(cfg)
check("it opens here once there is room", (where(), left()), ((["a"], ["a"]), []))
check("with the notes, and where from", record_here("a")["sentBack"], NOTES)
with open(record_here("a")["bodyFile"], encoding="utf-8") as f:
    check("and its first capture", f.read(), "the first capture")
check("its entry there is cleared", there.own_status(other.rt)["queue"], [])
cfg = setup([item("k1", "sheet|k", received="2026-12-01T10:00Z"), item("k2", "sheet|k")], full=True)
dispatch(cfg)
other.result = there.HANDED
pending.put(laptop.rt, item("k3", "sheet|k"))
dispatch(cfg)
with open(os.path.join(other.rt, "seeds", "k3.prompt.txt.session"), "w", encoding="utf-8") as f:
    f.write("there-guid-1")  # as a hand-over leaves it
other.result = True
sends_back()
dispatch(cfg)
check("a batch and the follow-up handed to it come back together", left(), ["k1", "k2", "k3"])
laptop_load.update(QUIET)
dispatch(cfg)
check("and open as one worker", (laptop.ids(), laptop.spawned[0].batch, left()), (["k1"], ["k2", "k3"], []))

cfg = setup([item("k1", "sheet|k", received="2026-12-01T10:00Z"), item("k2", "sheet|k")], full=True)
dispatch(cfg)
check("a --done id it doesn't hold sends nothing", (sends_back(done=["k9"]), there.own_status(other.rt)["queue"]), (1, []))
sends_back(done=["k1"])
dispatch(cfg)
check("a finished item of a batch stays finished", (left(), seen), (["k2"], {"k1": "needs-you"}))
pending.put(laptop.rt, item("k3", "sheet|k", received="2026-12-05T10:00Z"))
pending.put(laptop.rt, item("k4", "sheet|k", received="2026-12-05T10:00Z", _bucket="auto-handle"))
dispatch(cfg)
check("a later message in its conversation waits behind it, an auto-handle one too",
      (left(), other.ids()), (["k2", "k3", "k4"], ["k1"]))
pending.put(laptop.rt, item("k5", "sheet|k", received="2026-12-06T10:00Z", _screen="flagged"))
dispatch(cfg)
check("one the security screen flagged doesn't", (left(), other.ids()), (["k2", "k3", "k4"], ["k1", "k5"]))

cfg = setup([item("k1", "sheet|k")], full=True)
dispatch(cfg)
pending.put(laptop.rt, item("k2", "sheet|k", received="2026-12-05T10:00Z"))
sends_back()
real = here.keeper.run, here.read_config, here.load_providers, here.ensure_main_worktree, here.announce_modes
here.keeper.run = lambda rt, dispatch_round, *a, **k: dispatch_round()
here.read_config = lambda repo, runtime_root=None: cfg
prov["sheet"].name = "sheet"
here.load_providers = lambda c, health: [prov["sheet"]]
here.ensure_main_worktree, here.announce_modes = lambda repo: "MAIN", lambda log: None
with contextlib.redirect_stdout(io.StringIO()):
    here.serve("L")
here.keeper.run, here.read_config, here.load_providers, here.ensure_main_worktree, here.announce_modes = real
check("so does one already waiting when it comes back, in the scheduled run", (left(), other.ids()), (["k1", "k2"], ["k1"]))
laptop_load.update(QUIET)
laptop.result = False
dispatch(cfg)
check("a returned item whose worker doesn't launch here stays pending", (left(), "k1" in seen), (["k1", "k2"], False))
laptop.result = True
dispatch(cfg)
check("and opens at the next pass, still ahead of the later one", (laptop.ids()[-1], left()), ("k1", ["k2"]))
check("with the notes on its record", record_here("k1")["sentBack"], NOTES)
here.launching.capture_item(prov["sheet"], item("k1", "sheet|k"), laptop.rt)
check("which a later launch of the same item, no longer a returned one, starts without", "sentBack" in record_here("k1"), False)

cfg = setup([item("k1", "sheet|k"), item("k2", "sheet|k")], full=True)
dispatch(cfg)
real_seen_state = send_back.sessions.seen_state


def k2_fails(command, *args):
    if command == "queue-add" and "k2" in args:
        return types.SimpleNamespace(returncode=1, stderr="locked")
    return real_seen_state(command, *args)


send_back.sessions.seen_state = k2_fails
check("a send-back that can't queue every item sends none", (sends_back(), there.own_status(other.rt)["queue"]), (1, []))
send_back.sessions.seen_state = real_seen_state

cfg = setup([item("a", _bucket="auto-handle")], full=True)
dispatch(cfg)
sends_back()
dispatch(cfg)
check("an auto-handle item comes back as one", [e["_bucket"] for e in pending.load_all(laptop.rt)], ["auto-handle"])


def feed(listed):
    with contextlib.redirect_stdout(io.StringIO()):
        here.feed_pending(laptop.rt, {"sheet": {it["_id"] for it in listed}}, {"sheet"}, listed, [])


judged = {"calm": {"fits": True, "reason": "", "asked": "now"}}
cfg = setup([item("a", received="2026-11-01T09:00Z", _modeVerdicts=judged)], full=True)
dispatch(cfg)
sends_back()
dispatch(cfg)
check("it keeps what the session modes judged", pending.get(laptop.rt, "sheet", "a")["_modeVerdicts"], judged)
feed([item("n")])
check("one its source no longer lists stays pending", left(), ["a", "n"])
laptop_load["cpu"], load["cpu"] = 80, 95
dispatch(cfg)
check("and goes ahead of newer work", (laptop.ids(), left()), (["a"], ["n"]))

cfg = setup([item("a")], full=True)
dispatch(cfg)
with open(record_here("a")["bodyFile"], "w", encoding="utf-8") as f:
    f.write("the first capture")
sends_back()
dispatch(cfg)
edited = item("a", subject="edited")
check("one whose listing changed isn't judged again", judging.reuse_pending_verdicts(laptop.rt, edited), True)
feed([edited])
laptop_load.update(QUIET)
dispatch(cfg)
check("and opens with its notes", (laptop.ids(), record_here("a")["sentBack"]), (["a"], NOTES))
with open(record_here("a")["bodyFile"], encoding="utf-8") as f:
    check("and its first capture", f.read(), "the first capture")

cfg = setup([item("a")], full=True)
link["lose"] = {"--open"}
dispatch(cfg)
link["lose"] = set()
sends_back()
dispatch(cfg)
check("one whose launch is unsettled here stays queued there", len(there.own_status(other.rt)["queue"]), 1)
backdate(6)
dispatch(cfg)
dispatch(cfg)
check("and comes back once it settles", (left(), seen, holds()), (["a"], {}, {}))
pending.remove(laptop.rt, "sheet", "a")
status = there.own_status(other.rt)
status["queue"] = [{"id": "a", "source": "sheet", "item": {"sentBack": NOTES, "ackItem": item("a")}}]
computers.save(laptop.rt, PC, taken=["a"])
here.remote_workers.save_status(laptop.rt, PC, status)
check("an entry already taken isn't taken twice", left(), [])
status["at"] = datetime.now(timezone.utc).isoformat()
status["items"] = [[[["side-job", 1]], {"id": "b"}], [[["side-job", 1]], {"id": "c", "batch": True}]]
status["queue"] = [{"id": i, "source": "sheet", "item": {"sentBack": NOTES, "ackItem": item(i)}} for i in "bc"]
here.remote_workers.save_status(laptop.rt, PC, status)
check("a session its worker handed work to keeps an item there, but not the rest of a named batch", left(), ["c"])

cfg = setup([item("a", "sheet|k")], full=True)
dispatch(cfg)
sends_back()
other.session("later")
other.work["sheet|k"] = "later"
dispatch(cfg)
dispatch(cfg)
check("a later worker there on its conversation isn't handed it", (left(), other.ids()), (["a"], ["a"]))

setup()
other.session("empty-handed")
check("a session with no item sends nothing, and stays open",
      (sends_back("empty-handed"), len(other.agents), there.own_status(other.rt)["queue"]), (1, 1, []))
check("nor does one the scan doesn't list", sends_back("unknown"), 1)
if real_session_id is None:
    del os.environ["CLAUDE_CODE_SESSION_ID"]
else:
    os.environ["CLAUDE_CODE_SESSION_ID"] = real_session_id

print("\ncrashed sessions there")


RECENT = (datetime.now(timezone.utc) - timedelta(hours=5)).isoformat()
OLD = (datetime.now(timezone.utc) - timedelta(days=9)).isoformat()


def crash(*ids, ended=RECENT, **fields):
    """Put crashed sessions on the other computer's pending list."""
    for iid in ids:
        pending.put(other.rt, {"_id": iid, "_source": "orphan-sessions", "_bucket": "needs-you", "session_id": f"guid-{iid}",
                               "cwd": HERE, "received": ended, "needsThisComputer": True, **fields})


def crash_setup(entries=(), ids=("c1", "c2"), **kw):
    cfg = setup(entries, **kw)
    cfg["providers"].append("orphan-sessions")
    unresumable.clear()
    resumed.clear()
    crash(*ids)
    return cfg


def resume_there(session_id, cwd, repo, note_file=None):
    time.sleep(other.delay)
    prompted[session_id[5:]] = note_file
    resumed.append(session_id[5:])
    if session_id[5:] in unresumable:
        return None
    other.session(session_id, status="busy")
    return session_id[5:]


prompted = {}
there.launching.spawn_resume = resume_there
there.launching.wake_baseline = lambda session_id: (session_id, 0)


def still_crashed():
    return sorted(e["_id"] for e in pending.load_all(other.rt))


cfg = setup(full=True)
other.session("s1")
dispatch(cfg)
check("nothing pending or crashed: only its status is read", asked, [["--status"]])
check("which has it update its plugins when this computer's have changed", updates[-1],
      (other.rt, computers.update_mark(laptop.rt)))
logged = []
dispatch(cfg, log=logged.append)
check("and its update errors are logged here", f"plugin update on {PC}: ERR: offline" in logged, True)

cfg = crash_setup()
line = dispatch(cfg)
check("with nothing pending here, both resume there", (sorted(resumed), still_crashed(), where()), (["c1", "c2"], [], ([], [])))
check("which the summary line counts", ("launched 2 worker(s)" in line, "2 launched and 0 held for another" in line), (True, True))
check("they are recorded there and not here, and nothing stays in flight",
      (sorted(real_load_seen(other.rt, "orphan-sessions")), seen, holds()), (["c1", "c2"], {}, {}))
owed = there.launching.load_wake_notes_owed(other.rt)
with open(owed["c1"]["note_file"], encoding="utf-8") as f:
    note = f.read()
check("each is owed its wake note, which says where it runs, and nothing of a worker's rules there",
      (sorted(owed), f"does not run on {os.environ['COMPUTERNAME']}" in note, "send-back.md" in note),
      (["c1", "c2"], True, False))
crash("c1")
dispatch(cfg)
check("one resumed already isn't asked for again, though an overlapping listing put it back", len(resumed), 2)

cfg = crash_setup(ids=("c1",), )
crash("waits", waiting=True)
dispatch(cfg)
check("one waiting on Russell resumes with no note", (sorted(resumed), sorted(there.launching.load_wake_notes_owed(other.rt))),
      (["c1", "waits"], ["c1"]))

real_paused, there.launching.bg_session.paused_record = there.launching.bg_session.paused_record, lambda sid: sid == "guid-c1"
cfg = crash_setup(ids=())
crash("c1", "c2", noAnswerFrom=["the peer"])
dispatch(cfg)
there.launching.bg_session.paused_record = real_paused
check("one whose wait got no answer resumes with its note, and is owed none; one resumed since just leaves the list",
      (resumed, os.path.basename(prompted["c1"] or ""), there.launching.load_wake_notes_owed(other.rt), still_crashed()),
      (["c1"], "wake-guid.md", {}, []))

cfg = crash_setup()
other.session("guid-c1")
dispatch(cfg)
check("one that is running again is left as it is, and leaves the list", (resumed, still_crashed()), (["c2"], []))
cfg = crash_setup()
real_agents, there.sessions.all_agents = there.sessions.all_agents, lambda rt: None
got = there.open_here({"launch": "scan", "items": [{"_id": "c1", "_source": "orphan-sessions", "session_id": "guid-c1"}], "spawn": {}},
                      {"runtime_dir": other.rt}, "R", "R")
there.sessions.all_agents = real_agents
check("while its sessions can't be listed, nothing resumes there, for any of them", (got["result"], got["itemOnly"], resumed), ("failed", False, []))
cfg = crash_setup(ids=())
crash("c1", account="work")
real_names, provider_base.account_names = provider_base.account_names, lambda: {"work": "D"}
there.headless.account_names = provider_base.account_names
real_serve, there.headless.can_serve = there.headless.can_serve, lambda account, rt: rt != other.rt
measured_afresh.clear()
dispatch(cfg)
check("nor on an account that is stopped there", (resumed, still_crashed(), other.rt in measured_afresh), ([], ["c1"], False))
pending.put(laptop.rt, item("a"))
laptop_load["cpu"], load["cpu"] = 95, 80
dispatch(cfg)
check("which leaves that computer open to other work", where(), ([], ["a"]))
real_states, there.headless.account_states = there.headless.account_states, lambda rt: ([], {"work": "usage-limit"})
check("and once that is known, it isn't listed", there.own_status(other.rt)["crashed"], [])
there.headless.account_states = real_states
cfg = crash_setup(ids=())
crash("c1", account="work")
there.headless.can_serve = lambda account, rt: rt == other.rt
dispatch(cfg)
check("an account stopped here says nothing of one there", resumed, ["c1"])
provider_base.account_names, there.headless.can_serve = real_names, real_serve
there.headless.account_names = real_names

cfg = crash_setup([item("a"), item("b")], full=True)
load["cpu"] = 74
dispatch(cfg)
check("they take that computer's openings ahead of new work", (len(resumed), where(), left()), (2, ([], []), ["a", "b"]))
cfg = crash_setup([item("a")], ids=("c1", "c2", "c3"), full=True)
load["cpu"] = 74
dispatch(cfg)
check("as many as fit there", (len(resumed), len(still_crashed())), (2, 1))
cfg = crash_setup([item("a")], target=2)
dispatch(cfg)
check("and as many as may wait for Russell, ahead of new work here", (len(resumed), left()), (2, ["a"]))
cfg = crash_setup([item("a")], target=3)
dispatch(cfg)
check("new work takes what is left", (len(resumed), where()), (2, (["a"], [])))
cfg = crash_setup([item("a")], ids=())
crash("old", ended=OLD)
load["cpu"] = 80
laptop_load["cpu"] = 95
dispatch(cfg)
check("one that crashed over a week ago goes behind new work", (resumed, where()), ([], ([], ["a"])))
cfg = crash_setup(ids=())
crash("old", ended=OLD)
dispatch(cfg)
check("and resumes once there is none", (resumed, still_crashed()), (["old"], []))
cfg = crash_setup([item("a")])
load["cpu"] = 90
dispatch(cfg)
check("with no room there they wait, and new work still opens here", (resumed, laptop.ids(), len(still_crashed())), ([], ["a"], 2))

for name, change in (
        ("with orphan-sessions skipped there", lambda: cfg["computers"][PC].update(skip_sources=["orphan-sessions"])),
        ("with orphan-sessions turned off here", lambda: cfg["providers"].remove("orphan-sessions")),
        ("with enough waiting for Russell", lambda: cfg.update(target_reviewable=0)),
        ("just after a launch failed there", lambda: computers.save(laptop.rt, PC, failed=datetime.now(timezone.utc).isoformat())),
        ("while it can't be reached", lambda: link.update(up=False)),
        ("on a --max-launches run", lambda: cfg.update(max_launches=5))):
    cfg = crash_setup()
    change()
    dispatch(cfg)
    check(f"{name}, none", (resumed, len(still_crashed())), ([], 2))
cfg = crash_setup()
dispatch(cfg, channel="C", on_demand=[])
check("on an on-demand run, none", resumed, [])
real_modes = here.opening.modes_on
here.opening.modes_on = lambda: [types.SimpleNamespace(name="focus", title=lambda: "Focus", window=lambda now: None)]
dispatch(cfg)
here.opening.modes_on = real_modes
check("with a mode on that hasn't judged them, none", resumed, [])
real_held, there.opening.held_by = there.opening.held_by, lambda it, modes: it["_id"] == "c1"
dispatch(cfg)
there.opening.held_by = real_held
check("nor one that a mode on there holds", resumed, ["c2"])

cfg = crash_setup([item("a")], full=True)
unresumable.add("c1")
load["cpu"] = 74
dispatch(cfg)
check("one that doesn't come back stays on the list there, and no longer in flight", (still_crashed(), holds()), (["c1"], {}))
load["cpu"] = 80
dispatch(cfg)
check("and that computer gets nothing more for a while", (len(resumed), where()), (2, ([], [])))
computers.save(laptop.rt, PC, failed=(datetime.now(timezone.utc) - timedelta(minutes=16)).isoformat())
dispatch(cfg)
check("and then new work goes ahead of it", (len(resumed), where()), (2, ([], ["a"])))
cfg = crash_setup([item("a")], full=True, ids=())
crash("c1", cwd=os.path.join(HERE, "gone"))
load["cpu"] = 80
dispatch(cfg)
dispatch(cfg)
check("one whose folder is gone isn't tried, and other work opens there", (resumed, where()), ([], ([], ["a"])))
cfg = crash_setup(ids=("c1",))
real_record = there.launching.record_resumed


def broken_record(*args):
    raise PermissionError("the list is open")


there.launching.record_resumed = broken_record
line = dispatch(cfg)
there.launching.record_resumed = real_record
check("one that resumed counts as resumed though recording it there failed",
      (resumed, "launched 1 worker(s)" in line), (["c1"], True))

cfg = crash_setup([item("a")], full=True, ids=("c1",))
link["lose"], load["cpu"] = {"--open"}, 80
dispatch(cfg)
link["lose"] = set()
crash("newer")
dispatch(cfg)
check("with its answer lost, it stays in flight and nothing more opens there", (resumed, sorted(holds()), left()), (["c1"], ["c1"], ["a"]))
backdate(6)
line = dispatch(cfg)
check("the same request is answered later, without a second resume, though its source isn't loaded here",
      (resumed, sorted(holds()), "launched 1 worker(s)" in line), (["c1"], [], True))
dispatch(cfg)
check("and one that crashed meanwhile resumes next", resumed, ["c1", "newer"])

cfg = crash_setup([item("a")], target=3)
other.delay = 1
real_wait, here.launch_holds.LAUNCH_WAIT = here.launch_holds.LAUNCH_WAIT, 0
dispatch(cfg, leave_running=True)
here.launch_holds.LAUNCH_WAIT = real_wait
check("while slow ones run, both are in flight", sorted(set(holds()) & {"c1", "c2"}), ["c1", "c2"])
wait([future for _, future in here.launch_holds._IN_FLIGHT])
other.delay = 0
dispatch(cfg, leave_running=True)
check("and a later pass finishes them", (sorted(resumed), still_crashed(), holds()), (["c1", "c2"], [], {}))

cfg = crash_setup()
asked.clear()
here.remote_workers.list_crashed(cfg)
check("a feed cycle has it list its crashed sessions, and resumes none",
      (asked, resumed), ([["--once", "--source", "orphan-sessions", "--max-launches", "0", "--all-wake-notes"]], []))

cfg = setup([item("a")], full=True)
del cfg["computers"]
computers.save(laptop.rt, PC, asked="2026-12-01T00:00:00+00:00", status={"agents": [], "items": []})
dispatch(cfg)
check("a run asked for by another computer asks none, and forgets none", (asked, list(computers.load_all(laptop.rt))), ([], [PC]))

print("\na computer's plugin update")
rt, started = tempfile.mkdtemp(), []
background = types.SimpleNamespace(spawn_background=started.append)
real_load, computers._load_session_mgr = computers._load_session_mgr, lambda name: background
real_errors, computers.UPDATE_ERRORS = computers.UPDATE_ERRORS, os.path.join(rt, "errors.log")


def update(mark=None):
    """What an update_plugins call returned, and how many updates have started."""
    return real_update(rt, mark), len(started)


check("starts at the first call", update(), ("", 1))
check("runs ship-plugin's own update", [os.path.basename(started[0][1]), *started[0][2:]], ["ship.py", "--sync-only"])
check("and not again within the interval", update(), (None, 1))
with open(computers.UPDATE_ERRORS, "w", encoding="utf-8") as f:
    f.write("ERR: offline: clone [-]")
real_every, computers.UPDATE_EVERY = computers.UPDATE_EVERY, timedelta(0)
check("once the interval passes, the next starts and hands back what the last left",
      update(), ("ERR: offline: clone [-]", 2))
computers.UPDATE_EVERY = real_every
marks = [computers.update_mark(rt)]
for account in accounts:
    os.mkdir(os.path.join(account, "plugins"))
    with open(os.path.join(account, "plugins", "installed_plugins.json"), "w", encoding="utf-8") as f:
        f.write("{}")
    marks.append(computers.update_mark(rt))
first = marks[-1]
check("the mark changes when any account's installed plugins do", [len(changed) for _, changed in marks], [0, 1, 2])
asked_rt, rt = rt, tempfile.mkdtemp()
check("a computer sent a mark starts at the first one", update(first)[1], 3)
check("and not again for the same one", update(first), (None, 3))
computers.UPDATE_EVERY = timedelta(0)
check("however long ago that was", update(first), (None, 3))
real_update(asked_rt)
check("the next update started here changes the mark", computers.update_mark(asked_rt) == first, False)
check("which starts one there, however recent its last", update(computers.update_mark(asked_rt))[1], 5)
computers._load_session_mgr = lambda name: None
check("a start that fails is handed back, not raised", update()[0].startswith("it failed to start: AttributeError"), True)
computers.UPDATE_EVERY, computers.UPDATE_ERRORS, computers._load_session_mgr = real_every, real_errors, real_load

print("\nthe versions a run accepts")
spec = importlib.util.spec_from_file_location("launch_drainer", os.path.join(SCRIPTS, "launch-drainer.py"))
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)
installed, commands = {"version": "1.9.3"}, []
launcher._registered = lambda key: installed
launcher._plugin_command = lambda *args, timeout: commands.append(args[0])
check("the named one or a newer one runs as it is",
      (launcher._bring_to(["drainer@1.9.3"]), launcher._bring_to(["drainer@1.9.2"]), commands), ([], [], []))
check("an older one is updated first, and named when that doesn't help",
      (launcher._bring_to(["drainer@1.10.0"]), commands), (["drainer@1.10.0"], ["marketplace", "update"]))

print("\nthe config block")
BLOCK = """providers:
  - sheet
computers:
  # the spare
  OTHER-PC:
    host: other-pc          # an ssh host
    python: "C:/Py 3/python.exe"
    repo: C:/dev/pod
    skip_sources: [outlook-graph, 'zoom']

  THIS-PC:
    host: this-pc
    python: p
    repo: r
  HALF:
    host: half
  THIRD:
    host: t
    python: p
    repo: r
    runs_drainer: true
target: 9
"""
real_name, os.environ["COMPUTERNAME"] = os.environ["COMPUTERNAME"], "this-pc"
parsed = drainer_config.parse_computers(BLOCK)
real_text, drainer_config.config_text = drainer_config.config_text, lambda repo: BLOCK
block_cfg = drainer_config.read_config("R")
drainer_config.config_text = real_text
os.environ["COMPUTERNAME"] = real_name
check("read, without this computer", (sorted(parsed), parsed["OTHER-PC"]), (["HALF", "OTHER-PC", "THIRD"], {
    "host": "other-pc", "python": "C:/Py 3/python.exe", "repo": "C:/dev/pod",
    "skip_sources": ["outlook-graph", "zoom"], "runs_drainer": False}))
check("the one that runs the drainer is searched, and never opened on or asked for its status",
      (sorted(block_cfg["computers"]), sorted(block_cfg["searched_computers"])),
      (["HALF", "OTHER-PC"], ["HALF", "OTHER-PC", "THIRD"]))
check("a missing field reads as empty, so it doesn't look removed", parsed["HALF"]["python"], "")
with contextlib.redirect_stdout(io.StringIO()):
    check("a half-filled one can't be asked", real_ask(parsed["HALF"], ["--status"]), None)
check("indented by four", sorted(drainer_config.parse_computers(BLOCK.replace("  ", "    "))),
      sorted([*parsed, "THIS-PC"]))
check("no block", drainer_config.parse_computers("providers:\n  - sheet\n"), {})
check("a commented-out block", drainer_config.parse_computers("# computers:\n#   A:\n#     host: h\n"), {})
check("an answer is found among other output, and a cut-off one is none",
      (computers.read_answer('x\ndrainer-answer: {"a": 1}\nbye'), computers.read_answer('drainer-answer: {"a"')), ({"a": 1}, None))

print("\nask: a connection turned away before the login is made again; no other failure is, since it may have run")
clock = [0.0]
computers.other_computer.time = types.SimpleNamespace(monotonic=lambda: clock[0],
                                                      sleep=lambda s: clock.__setitem__(0, clock[0] + s))
turned_away = types.SimpleNamespace(stdout="", stderr="kex_exchange_identification: read: Unknown error")
answered = types.SimpleNamespace(stdout=computers.ANSWER_MARK + '{"result": "launched"}', stderr="")


def connections(*results, timeout=30):
    """What ask returned, and the timeout each connection got, when they end as `results`; the last one repeats."""
    clock[0], timeouts = 0.0, []

    def run(args, timeout, **kw):
        timeouts.append(timeout)
        return results[min(len(timeouts), len(results)) - 1]
    computers.other_computer.run_subprocess_bounded = run
    with contextlib.redirect_stdout(io.StringIO()):
        return real_ask({"host": "h", "python": "p", "repo": "R"}, ["--open"], timeout=timeout), timeouts


check("until it gets through, each within the time left",
      connections(turned_away, turned_away, answered), ({"result": "launched"}, [30, 29, 28]))
check("or until the timeout", connections(turned_away, timeout=3), (None, [3, 2, 1]))
for name, stderr in (("one that dropped later", "client_loop: send disconnect: Connection reset"),
                     ("a computer that can't be reached", "ssh: connect to host h port 22: Connection timed out")):
    check(name, connections(types.SimpleNamespace(stdout="", stderr=stderr)), (None, [30]))

if failures:
    print(f"\n{len(failures)} failure(s)")
    sys.exit(1)
print("\nall checks passed")
