"""Tests for running each item on its own Claude account: where an item's account comes from, which login and
usage breaker its AI calls use, what its launch, hand-over, and batch do with it, the wait while a named account
is out of usage, and the digest, ack review, and "Sent without you" split.

The accounts are fake dirs registered in a temp file, and nothing calls Claude or launches.
Run directly: python plugins/drainer/tests/test_account_routing.py
"""
import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.abspath(os.path.join(HERE, "..", "skills", "drainer"))
SCRIPTS = os.path.join(SKILL, "scripts")
sys.path.insert(0, SCRIPTS)


def load(name, *path):
    spec = importlib.util.spec_from_file_location(name, os.path.join(SKILL, *path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


poller = load("run_poller", "scripts", "run-poller.py")
digest = load("run_digest", "scripts", "run-digest.py")
trello = load("trello_adapter", "providers", "trello-adapter.py")
orphans = load("orphan_adapter", "providers", "orphan-sessions-adapter.py")
import ack_sweep  # noqa: E402
import auto_sent  # noqa: E402
import headless  # noqa: E402
import opening  # noqa: E402
import pending  # noqa: E402
import provider_base  # noqa: E402
from provider_base import GENERAL, bg_session  # noqa: E402

failures = []


def check(name, got, want):
    if got == want:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}\n         got:  {got!r}\n         want: {want!r}")
        failures.append(name)


def quiet(fn, *args, **kw):
    with contextlib.redirect_stdout(io.StringIO()) as out:
        result = fn(*args, **kw)
    return result, out.getvalue()


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


TMP = tempfile.mkdtemp(prefix="account-routing-")
MAIN, ACME = os.path.join(TMP, "main"), os.path.join(TMP, "acme")
os.makedirs(MAIN)
os.makedirs(ACME)
bg_session.DEFAULT_CONFIG_DIR = MAIN
bg_session.ACCOUNTS_PATH = os.path.join(TMP, "accounts.json")
bg_session.ACCOUNT_NAMES_PATH = os.path.join(TMP, "account-names.json")
bg_session.PAUSED_PATH = os.path.join(TMP, "paused.json")
bg_session._user_env = lambda name: (True, None)
opening.modes_on = lambda: []


def register(**names):
    write(bg_session.ACCOUNT_NAMES_PATH, json.dumps(names))


ACME_SESSION, OWN_SESSION = "aaaaaaaa-1111-2222-3333-444455556666", "bbbbbbbb-1111-2222-3333-444455556666"
write(os.path.join(ACME, "projects", "p", f"{ACME_SESSION}.jsonl"), "{}\n")
write(os.path.join(MAIN, "projects", "p", f"{OWN_SESSION}.jsonl"), "{}\n")


class Provider(provider_base.ProviderBase):
    def __init__(self, name, account=None):
        self.name, self.account = name, account

    def account_for(self, item):
        return self.account

    def conversation_key(self, it):
        return it.get("key")

    def correspondent(self, it):
        return None

    def capture(self, it, iid, runtime_dir):
        return write(os.path.join(runtime_dir, "items", f"{iid}.json"), json.dumps({"id": iid, "source": self.name}))


def item(iid, source="mail", **fields):
    return {"id": iid, "_id": iid, "_source": source, "subject": f"about {iid}", "from": "x", "preview": iid,
            "received": "2026-12-01T09:00Z", "_bucket": "needs-you", "_kind": "reply", "_complexity": "simple", **fields}


# --- where an item's account comes from ------------------------------------------------------------------
print("where an item's account comes from")
config = os.path.join(TMP, "config")
write(os.path.join(config, ".claude", "drainer.local.md"),
      "providers:\n  mail:\n    skip: [a]\n  acme-mail:\n    limits:\n      account: nested\n    account: acme  # theirs\n"
      "  trello:\n    skip_lists: [Done]\n")
write(os.path.join(config, "trello-boards.yaml"),
      "boards:\n  - name: \"Acme Board\"\n    id: b-acme\n    account: acme\n  - name: Home\n    id: b-home\n")


class Plain(provider_base.ProviderBase):
    config_repo = config

    def __init__(self, name):
        self.name = name


cards = trello.Provider.__new__(trello.Provider)
cards.config_repo = config
sessions = orphans.Provider()
account = provider_base.item_account
check("with no account registered, everything is general",
      [account({}, Plain("acme-mail")), account({"_account": "acme"}, Plain("mail"))], [GENERAL, GENERAL])
register(acme=ACME)
check("the source's block names it, a nested key aside", account({}, Plain("acme-mail")), "acme")
check("a source with no name is general", account({}, Plain("mail")), GENERAL)
check("triage's answer counts there", account({"_account": "acme"}, Plain("mail")), "acme")
check("the config wins over triage's answer", account({"_account": "other"}, Plain("acme-mail")), "acme")
check("a card takes its board's name", account({"boardId": "b-acme"}, cards), "acme")
check("a card on a board with no name is general", account({"boardId": "b-home"}, cards), GENERAL)
check("an orphan takes the named account holding it", account({"session_id": ACME_SESSION}, sessions), "acme")
check("an orphan any other account holds is general", account({"session_id": OWN_SESSION}, sessions), GENERAL)
check("an orphan no account holds is general", account({"session_id": "gone"}, sessions), GENERAL)
write(os.path.join(config, ".claude", "drainer.local.md"), "providers:\n  mail:\n    account: acme\n")
check("an edited config is read at the next look", account({}, Plain("mail")), "acme")
register(other=ACME)
check("a name nobody registered is general", account({"_account": "acme"}, Provider("m", "acme")), GENERAL)
provider_base.NAMED_ACCOUNTS = False
check("on a session-mgr without named accounts, everything is general and launches pass no account",
      (account({"_account": "other"}, Plain("mail")), provider_base.launch_on("x")),
      (GENERAL, {}))
provider_base.NAMED_ACCOUNTS = True
register(acme=ACME)

# --- the AI calls ----------------------------------------------------------------------------------------
print("\neach item's AI calls run on its account")
calls = []  # (what, item id, config dir)
brains = {}  # item id -> the triage brain it was judged with
answers = {}  # item id -> triage's account answer
limited = set()  # config dirs that refuse every call
LIMIT = "You've hit your weekly limit"


def fake_ask(iid, what, prompt, brain_file, model, cwd, config_dir=None, timeout=None):
    calls.append((what, iid, config_dir))
    if config_dir in limited:
        raise headless.UsageLimitReached(LIMIT, "usage-limit", datetime.now().astimezone() + timedelta(hours=3))
    if what == "screen":
        return json.dumps({"id": iid, "flagged": False})
    if what == "triage":
        with open(brain_file, encoding="utf-8") as f:
            brains[iid] = f.read()
        return json.dumps([{"id": iid, "bucket": "needs-you", "kind": "reply",
                            **(answers.get(iid, {}) if "## Account" in brains[iid] else {})}])
    return "OK"


headless.ask = fake_ask
BG = os.path.join(TMP, "background")
providers = {"mail": Provider("mail"), "acme-mail": Provider("acme-mail", "acme")}


def judge(items, rt):
    calls.clear()
    brains.clear()
    cache = poller.VerdictCache(rt)
    cfg_ = {"background_config_dir": BG, "local_dir": rt, "triage_model": "m", "runtime_dir": rt}
    out, printed = quiet(poller.judge_items, items, "R", cfg_, providers, cache, headless.UsageBreaker(rt))
    cache.save()
    return out, printed


rt = tempfile.mkdtemp(dir=TMP)
answers.update({"m-acme": {"account": "acme"}, "m-odd": {"account": "nobody"}, "m-own": {"account": None}})
fresh = [item("m-acme"), item("m-odd"), item("m-own"), item("a1", "acme-mail")]
(verdicts, _, _, _), _ = judge(fresh, rt)
check("triage runs on the account the config names, else on the background account",
      sorted(c for c in calls if c[0] == "triage"),
      sorted([("triage", "a1", ACME)] + [("triage", i, BG) for i in ("m-acme", "m-odd", "m-own")]))
check("the screen also follows triage's answer", sorted(c for c in calls if c[0] == "screen"),
      sorted([("screen", "a1", ACME), ("screen", "m-acme", ACME), ("screen", "m-odd", BG), ("screen", "m-own", BG)]))
check("triage is asked for the account where the config names none",
      {i: "give account = acme | null" in b for i, b in brains.items()},
      {"m-acme": True, "m-odd": True, "m-own": True, "a1": False})
check("only a registered answer names an account",
      {i: account({"_account": v.get("account")}, Provider("mail")) for i, v in verdicts.items()},
      {"m-acme": "acme", "m-odd": GENERAL, "m-own": GENERAL, "a1": GENERAL})
stamped = item("m-acme")
poller._apply_triage(stamped, verdicts["m-acme"])
own = item("a1", "acme-mail")
poller._apply_triage(own, verdicts["a1"])
check("the pending entry holds triage's answer, and no config name", (stamped.get("_account"), "_account" in own),
      ("acme", False))
judge(fresh, rt)
check("a cached verdict keeps its account and asks nothing again", calls, [])

register()
rt = tempfile.mkdtemp(dir=TMP)
judge([item("m-acme")], rt)
check("with no account registered, triage isn't asked for one", "## Account" in brains["m-acme"], False)
register(acme=ACME)
(verdicts, _, _, _), _ = judge([item("m-acme")], rt)
check("a verdict cached before the name was registered stays general", (calls, verdicts["m-acme"].get("account")),
      ([], None))

print("\neach account has its own usage breaker")
rt = tempfile.mkdtemp(dir=TMP)
limited.add(ACME)
(verdicts, held, _, unscreened), printed = judge([item("m-own"), item("a1", "acme-mail")], rt)
check("the named account's refusal holds only its own items", (sorted(verdicts), held, unscreened),
      (["m-own"], {"a1"}, {"a1"}))
check("and is saved in its own file", (os.path.exists(os.path.join(rt, "background-backoff-acme.json")),
                                       os.path.exists(os.path.join(rt, headless.BACKOFF_FILE))), (True, False))
judge([item("m-own2"), item("a2", "acme-mail")], rt)
check("later cycles call it for nothing", sorted({c[2] for c in calls}), [BG])

print("\nwhether a named account can take work")
rt = tempfile.mkdtemp(dir=TMP)


def can_serve():
    calls.clear()
    return quiet(headless.UsageBreaker(rt, account="acme").can_serve, ACME, "R")[0]


limited.clear()
check("it is asked on its own login, and takes work", (can_serve(), [c[2] for c in calls]), (True, [ACME]))
check("the answer holds for a while", (can_serve(), calls), (True, []))
check_every, headless.CHECK_EVERY = headless.CHECK_EVERY, timedelta(0)
limited.add(ACME)
check("a refusal means no", can_serve(), False)
check("and holds until the reset with no further call", (can_serve(), calls), (False, []))
rt = tempfile.mkdtemp(dir=TMP)
headless.ask = lambda *a, **k: (_ for _ in ()).throw(headless.Unavailable("network"))
check("a call that fails any other way lets the work go ahead", can_serve(), True)
rt = tempfile.mkdtemp(dir=TMP)
headless.ask = lambda *a, **k: headless.UsageBreaker(rt, account="acme").trip(
    "usage-limit", datetime.now().astimezone() + timedelta(hours=3), LIMIT)
shared, asks = headless.UsageBreaker(rt, account="acme"), []
refused = headless.ask
headless.ask = lambda *a, **k: asks.append(1) or refused(*a, **k)
check("a refusal another process meets during the check stands, and one call learns it",
      ([quiet(shared.can_serve, ACME, "R")[0] for _ in range(2)], len(asks), can_serve()), ([False, False], 1, False))
headless.ask = fake_ask
headless.CHECK_EVERY = check_every
limited.clear()

# --- dispatch --------------------------------------------------------------------------------------------
print("\ndispatch")
launched = []  # (item id, account, work key, batch ids)
peer_dirs = {}
seen = {}
holders = {}
scan = [[]]


def fake_spawn(iid, json_file, repo, rt_, model, local, cfg_repo, it, peers=None, batch=(), work=None,
               account=None, **k):
    peer_dirs[iid] = [(p["name"], p.get("configDir")) for p in peers or []]
    if it.get("_handTo"):
        launched.append((iid, "handed to " + it["_handTo"]))
        return poller.HANDED
    launched.append((iid, account, work, [b[0] for b in batch]))
    return True


poller.spawn_worker = fake_spawn
poller.spawn_resume = lambda sid, cwd, repo: launched.append((sid, "resumed")) or "short"
poller.owe_wake_note = lambda *a, **k: None
poller.seen_state = lambda cmd, rt_, source, iid, label: seen.setdefault(source, {}).__setitem__(iid, label)
poller.load_seen = lambda rt_, source: dict(seen.get(source, {}))
poller._claude_agents = lambda: scan[0]
poller.work_holders = lambda prefix, agents: {prefix + k: v for k, v in holders.items()}
poller._worker_title = lambda iid, json_file: f"title {iid}"
poller._spawn_scan_diagnostic = lambda *a: None


def dispatch(*entries):
    rt_ = tempfile.mkdtemp(dir=TMP)
    for e in entries:
        pending.put(rt_, e)
    for record in (launched, seen, peer_dirs, calls):
        record.clear()
    cfg_ = {"runtime_dir": rt_, "target_reviewable": 9, "max_concurrent": 18, "worker_model": "s",
            "worker_model_complex": "o", "local_dir": rt_}
    _, printed = quiet(poller.dispatch_pass, cfg_, {**providers, "orphan-sessions": sessions}, "R", "R",
                       pending.load_all(rt_))
    return rt_, printed


def record(rt_, iid):
    with open(os.path.join(rt_, "items", f"{iid}.json"), encoding="utf-8") as f:
        return json.load(f)


rt, _ = dispatch(item("m1", key="k1"), item("a1", "acme-mail", key="k2"), item("m2", key="k3", _account="acme"),
                 item("auto", "acme-mail", _bucket="auto-handle"))
check("each worker launches on its item's account", {entry[0]: entry[1] for entry in launched},
      {"m1": GENERAL, "a1": "acme", "m2": "acme", "auto": "acme"})
check("the captured record says so, for the digest", {i: record(rt, i).get("account") for i in ("m1", "a1", "m2", "auto")},
      {"m1": None, "a1": "acme", "m2": "acme", "auto": "acme"})
check("a named account's work key carries its name", {entry[0]: entry[2] for entry in launched},
      {"m1": "k1", "a1": "k2|account=acme", "m2": "k3|account=acme", "auto": None})
check("one usage check covers the account's three launches", [c for c in calls if c[0] == "usage"],
      [("usage", "the 'acme' account", ACME)])
check("the duplicate check's list says which account each launching worker is on",
      sorted({p for peers in peer_dirs.values() for p in peers if p[0] in ("title auto", "title m1")}),
      [("title auto", ACME), ("title m1", None)])

dispatch(item("m1", key="k"), item("m2", key="k"), item("a1", key="k", _account="acme"))
check("a batch holds one account's items", sorted((e[1], sorted([e[0], *e[3]])) for e in launched),
      [(GENERAL, ["m1", "m2"]), ("acme", ["a1"])])

scan[0] = [{"id": "w1", "sessionId": "g1", "pid": 1, "kind": "background", "status": "idle", "name": "holder"}]
holders["k"] = ("g1", "live")
dispatch(item("m1", key="k"), item("a1", key="k", _account="acme"))
check("a follow-up goes to a live worker on its own account alone", sorted(launched),
      sorted([("m1", "handed to g1"), ("a1", "acme", "k|account=acme", [])]))
holders.clear()
holders["k|account=acme"] = ("g1", "live")
scan[0][0]["configDir"] = ACME
dispatch(item("m1", key="k"), item("a1", key="k", _account="acme"))
check("in either direction", sorted(launched), sorted([("a1", "handed to g1"), ("m1", GENERAL, "k", [])]))
holders.clear()
holders["k"] = ("g1", "live")
check("it still shows as holding the conversation", poller.open_conversations(scan[0]), {"k": ("g1", "live")})
dispatch(item("m1", key="k"))
check("a general conversation's worker whose folder has since been named takes no more general items", launched,
      [("m1", GENERAL, "k", [])])
holders.clear()
check("the conversation reads back out of either work key",
      [poller.conversation_of(k) for k in ("mail|a@b.c", "mail|a@b.c|account=acme")], ["mail|a@b.c"] * 2)

limited.add(ACME)
rt, printed = dispatch(item("m1"), item("a1", "acme-mail"), item("auto", "acme-mail", _bucket="auto-handle"),
                       item("o1", "orphan-sessions", session_id=ACME_SESSION, cwd="."))
check("while the account is out of usage only its own work waits",
      ([e[0] for e in launched], sorted(e["_id"] for e in pending.load_all(rt))), (["m1"], ["a1", "auto", "o1"]))
check("and the summary line counts it", "3 account out of usage" in printed, True)
limited.clear()

scan[0] = None
rt, printed = dispatch(item("m1"), item("auto", _bucket="auto-handle"))
check("a failed session scan opens nothing, auto-handle included",
      (launched, len(pending.load_all(rt)), "held 2" in printed), ([], 2, True))
scan[0] = []

asked = []
real_agents, poller.claude_agents = poller.claude_agents, lambda **kw: asked.append(kw)
poller_scan = load("run_poller_scan", "scripts", "run-poller.py")
poller_scan.claude_agents = poller.claude_agents
poller_scan._claude_agents()
register()
poller_scan._claude_agents()
register(acme=ACME)
check("the drainer's scan has to read every account once one is registered", asked, [{"every_account": True}, {}])

# --- the launches themselves -----------------------------------------------------------------------------
print("\nwhat reaches session-mgr")
kept = []
poller_scan.ensure_session = lambda **kw: kept.append(kw) or ("id", "id")
poller_scan._skill_dirs_block = lambda: ""
rt = tempfile.mkdtemp(dir=TMP)
json_file = write(os.path.join(rt, "items", "a1.json"), json.dumps({"id": "a1", "source": "acme-mail"}))
agents = [{"name": "Own work", "pid": 1, "kind": "background", "state": "working", "sessionId": OWN_SESSION,
           "configDir": None},
          {"name": "Acme work", "pid": 2, "kind": "background", "state": "working", "sessionId": ACME_SESSION,
           "configDir": ACME}]
quiet(poller_scan.spawn_worker, "a1", json_file, "R", rt, "m", rt, "R", item("a1", "acme-mail"), peers=agents,
      account="acme")
with open(kept[0]["prompt_file"], encoding="utf-8") as f:
    seed = f.read()
check("the worker launches under the name", kept[0]["account"], "acme")
check("and is shown that account's sessions alone", ("Acme work" in seed, "Own work" in seed), (True, False))

started = []
background = provider_base._load_session_mgr("background_process")
background.spawn_background = lambda args, cwd=None, env=None: started.append((env or {}).get("CLAUDE_CONFIG_DIR"))
provider_base.spawn_silent("p", "m", "R", "acme")
check("a silent worker runs under the account's login", started, [ACME])

# --- the daily sessions ----------------------------------------------------------------------------------
print("\nthe daily sessions")
rt = tempfile.mkdtemp(dir=TMP)
write(os.path.join(rt, "digest-queue.json"), json.dumps(
    [{"id": "q-own", "source": "mail", "item": {"triage": "fyi"}},
     {"id": "q-acme", "source": "acme-mail", "item": {"triage": "fyi", "account": "acme"}},
     {"id": "q-gone", "source": "mail", "item": {"triage": "fyi", "account": "retired"}}]))


def queue(name):
    return [e["id"] for e in digest._load_queue(rt, name)]


check("each digest reads its own items, an unregistered name's going to the general one",
      (queue(GENERAL), queue("acme")), (["q-own", "q-gone"], ["q-acme"]))
register()
check("with no name registered the general digest reads them all", queue(GENERAL), ["q-own", "q-acme", "q-gone"])
register(acme=ACME)

seeds = {}
cfg = {"local_dir": rt, "runtime_dir": rt, "digest_model": "m"}


def fake_launch(name, prompt_file, account=None, **k):
    with open(prompt_file, encoding="utf-8") as f:
        seeds[name] = (account, f.read())
    return "id", "id"


digest.ensure_session = fake_launch
digest.measure_backlog = lambda rt_, cfg_: "BACKLOG"
blocks = {GENERAL: ("SENT-OWN", ["d1"]), "acme": ("SENT-ACME", ["d2"])}
digest.measure_auto_sent = lambda queue_, account=GENERAL: blocks[account]
for name in (GENERAL, "acme"):
    quiet(digest.launch_digest, rt, "R", cfg, name)
check("one digest per account, on that account", {n: s[0] for n, s in seeds.items()},
      {"Drainer EOD digest": GENERAL, "Drainer EOD digest (acme)": "acme"})
own_seed, acme_seed = seeds["Drainer EOD digest"][1], seeds["Drainer EOD digest (acme)"][1]
check("each seed holds its own queue command", ('"--except" "acme"' in own_seed, '"--account" "acme"' in acme_seed),
      (True, True))
check("provider health and backlog stay in the general digest",
      ["BACKLOG" in own_seed, "provider-health file" in own_seed, "BACKLOG" in acme_seed,
       "provider-health file" in acme_seed], [True, True, False, False])
check("each lists its own sends", ("SENT-ACME" in own_seed, "SENT-OWN" in acme_seed), (False, False))
seeds.clear()
blocks["acme"] = (auto_sent.NOTHING, [])
write(os.path.join(rt, "digest-queue.json"), "[]")
check("a named account with nothing to digest launches none",
      (quiet(digest.launch_digest, rt, "R", cfg, "acme")[0], seeds), (True, {}))
limited.add(ACME)
check("nor does one out of usage", quiet(digest.accounts_serving, rt, "R")[0], [GENERAL])
quiet(digest.launch_digest, rt, "R", cfg)
check("and the general digest says it is stopped, and why",
      "Stopped account (digest-core step 0): 'acme'" in seeds["Drainer EOD digest"][1]
      and "`usage-limit`" in seeds["Drainer EOD digest"][1], True)

reviewed = []
real = {name: getattr(digest, name) for name in ("launch_digest", "launch_ack_review", "accounts_serving")}
digest.ensure_main_worktree = lambda repo: repo
digest.read_config = lambda repo, runtime_root=None: cfg
digest.opening.modes_on = lambda: []
digest.accounts_serving = lambda *a: [GENERAL, "acme"]
digest.launch_digest = lambda rt_, repo, cfg_, account: account != "acme"
digest.launch_ack_review = lambda *a, accounts: reviewed.append(accounts)
argv, sys.argv = sys.argv, ["run-digest.py", "--repo", TMP]
try:
    digest.main()
    code = 0
except SystemExit as e:
    code = e.code
sys.argv = argv
for name, function in real.items():
    setattr(digest, name, function)
check("one account's failed digest leaves the others their ack review, and the run reports it", (reviewed, code),
      ([[GENERAL]], 1))
limited.clear()


class Confidence:
    EVERY_LOG = "*"

    def load_events(self, _):
        return [{"event": "outcome", "disposition": "auto-sent", "draft_id": d, "ts": "2026-12-01T09:00:00+00:00"}
                for d in ("own", "acme", "unknown")]

    def fold_drafts(self, _):
        by = {"own": OWN_SESSION, "acme": ACME_SESSION, "unknown": None}
        return {d: {"seen": False, "unsettled": None, "outcome": None, "scored": {"session_id": s}} for d, s in by.items()}


check("a send without him is listed by the account of the session that sent it",
      {name: [s["draft_id"] for s in auto_sent.collect(Confidence(), name)] for name in (GENERAL, "acme")},
      {GENERAL: ["own", "unknown"], "acme": ["acme"]})

seeds.clear()
due = [{"key": "k1"}, {"key": "k2", "account": "acme"}, {"key": "k3", "account": "retired"}]
quiet(digest.launch_ack_review, rt, "R", cfg, sweep=lambda repo: due, accounts=[GENERAL, "acme"])
check("one ack review per account with someone waiting",
      {n: (s[0], f"found {k} conversation" in s[1]) for (n, s), k in zip(seeds.items(), (2, 1))},
      {"Drainer ack review": (GENERAL, True), "Drainer ack review (acme)": ("acme", True)})
check("a named one's seed names its batch", '--account "acme"' in seeds["Drainer ack review (acme)"][1], True)


class Review:
    runtime_dir = rt

    def recheck(self, entry):
        return None, "gone", None


write(os.path.join(rt, ack_sweep.DUE_FILE), json.dumps(
    {"due": [{**e, "source": "mail", "sendPath": "api"} for e in due]}))


def batch(name):
    return [(row["n"], row["key"]) for row in json.loads(quiet(ack_sweep.cmd_prepare, Review(), name)[1])]


check("each review re-checks its own batch, numbered so no two share a number", (batch(GENERAL), batch("acme")),
      ([(1, "k1"), (3, "k3")], [(2, "k2")]))

print(f"\n{'FAILED: ' + ', '.join(failures) if failures else 'all checks passed'}")
sys.exit(1 if failures else 0)
