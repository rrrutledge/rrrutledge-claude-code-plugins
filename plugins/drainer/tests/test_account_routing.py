"""Tests for running an item on the Claude account its source names (engine/poller-core.md, "Which account an item
runs on"): where the name comes from, what it does to the launch, the wait while that account can't serve, and
what the digest is told.

The accounts are fake dirs registered in a temp file, and nothing calls Claude or launches.
Run directly:
    python plugins/drainer/tests/test_account_routing.py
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
sys.path.insert(0, os.path.join(SKILL, "scripts"))


def load(name, *path):
    spec = importlib.util.spec_from_file_location(name, os.path.join(SKILL, *path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


from load_script import load_poller  # noqa: E402
poller = load_poller()
import sessions  # noqa: E402
digest = load("run_digest", "scripts", "run-digest.py")
trello = load("trello_adapter", "providers", "trello-adapter.py")
orphans = load("orphan_adapter", "providers", "orphan-sessions-adapter.py")
import headless  # noqa: E402
import pending  # noqa: E402
import provider_base  # noqa: E402
import usage_limit  # noqa: E402

bg_session = provider_base.bg_session
failures = []


def check(name, got, want):
    if got == want:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}\n         got:  {got!r}\n         want: {want!r}")
        failures.append(name)


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


TMP = tempfile.mkdtemp(prefix="account-routing-")
MAIN, ACME = os.path.join(TMP, "main"), os.path.join(TMP, "acme")
os.makedirs(ACME)
bg_session.DEFAULT_CONFIG_DIR = MAIN
for name, file in (("ACCOUNTS_PATH", "accounts.json"), ("ACCOUNT_NAMES_PATH", "account-names.json"),
                   ("PAUSED_PATH", "paused.json")):
    setattr(bg_session, name, os.path.join(TMP, file))
bg_session._user_env = lambda name: (True, None)
poller.opening.modes_on = lambda: []


def register(**names):
    write(bg_session.ACCOUNT_NAMES_PATH, json.dumps(names))


print("where an item's account comes from")
config = os.path.join(TMP, "config")
write(os.path.join(config, "drainer-local", "config.md"),
      "providers:\n  mail:\n    skip: [a]\n  acme-mail:\n    account: acme  # theirs\n  own: {}\n")
adapters = os.path.join(TMP, "adapters")
for name in ("mail", "acme-mail", "own"):
    write(os.path.join(adapters, f"{name}-adapter.py"),
          f"from provider_base import ProviderBase\n\n\nclass Provider(ProviderBase):\n    name = {name!r}\n")
loaded = provider_base.load_providers(["mail", "acme-mail", "own"], [adapters], cfg={"repo": config})
check("its source's `account:` line", {p.name: p.account_for({}) for p in loaded},
      {"mail": None, "acme-mail": "acme", "own": None})
boards = trello.Provider._parse_registry(
    'boards:\n  - name: "Acme Board"\n    id: b-acme\n    account: acme  # theirs\n  - name: Home\n    id: b-home\n')
cards = trello.Provider.__new__(trello.Provider)
cards.board_accounts = {b["id"]: b["account"] for b in boards if b.get("account")}
check("a card's board", [cards.account_for({"boardId": b}) for b in ("b-acme", "b-home")], ["acme", None])
cards.account = "other"
check("  ahead of the source's own line", [cards.account_for({"boardId": b}) for b in ("b-acme", "b-home")],
      ["acme", "other"])
write(os.path.join(ACME, "projects", "p", "held-there.jsonl"), "{}\n")
write(os.path.join(MAIN, "projects", "p", "held-here.jsonl"), "{}\n")
register(acme=ACME)
check("a crashed session's holder", [orphans.Provider().account_for({"session_id": s}) for s in ("held-there", "held-here")],
      ["acme", "general"])


class Provider(provider_base.ProviderBase):
    def __init__(self, name, account=None):
        self.name, self.account = name, account

    def enumerate(self, limit):
        return [{"id": "1", "subject": "s"}]

    def stable_id(self, it):
        return f"{self.name}-{it['id']}"

    def conversation_key(self, it):
        return None

    def capture(self, it, iid, runtime_dir):
        return write(os.path.join(runtime_dir, "items", f"{iid}.json"),
                     json.dumps({"id": iid, "source": self.name, "subject": it.get("subject")}))


def listed(provider):
    it = poller.collect_new(provider, {"runtime_dir": TMP})[0][0]
    return it.get("account")


check("the feed stamps it", listed(Provider("acme-mail", "acme")), "acme")
check("a source without one stamps nothing", listed(Provider("mail")), None)
register(acme=os.path.join(TMP, "missing"))
check("a mistake in the names file leaves the feed running", listed(Provider("acme-mail", "acme")), "acme")
register(acme=ACME)
rt = tempfile.mkdtemp(prefix="account-capture-")
with open(poller.launching.capture_item(Provider("mail"), {"_id": "i", "account": "acme"}, rt), encoding="utf-8") as f:
    check("the captured record carries it, for the digest", json.load(f).get("account"), "acme")

print("\nthe launch")
AGENTS = [{"sessionId": "p", "id": "p", "name": "Plan the garden", "pid": 1, "kind": "background", "status": "busy",
           "configDir": None},
          {"sessionId": "w", "id": "w", "name": "Write the Acme report", "pid": 2, "kind": "background",
           "status": "busy", "configDir": ACME}]
launches, asks, answer = [], [], [None]


def fake_ensure(**kw):
    with open(kw["prompt_file"], encoding="utf-8") as f:
        seed = f.read()
    launches.append((os.path.basename(kw["prompt_file"]).split(".")[0], kw.get("account"),
                     [t for t in ("Plan the garden", "Write the Acme report", "about acme-1") if t in seed]))
    return f"id-{len(launches)}", f"id-{len(launches)}"


def fake_ask(item_id, what, prompt, brain_file, model, cwd, config_dir=None, timeout=None):
    asks.append(config_dir)
    if answer[0]:
        raise answer[0]
    return "OK"


poller.provider_base.ensure_session = fake_ensure
sessions.all_agents = lambda rt: AGENTS
headless.ask = fake_ask
accounts = {"mail": None, "acme-mail": "acme", "new-mail": "nobody"}
prov = {name: Provider(name, account) for name, account in accounts.items()}


def item(iid, source, bucket="needs-you"):
    return {"id": iid, "_id": iid, "_source": source, "subject": f"about {iid}", "received": "2026-12-01T09:00Z",
            "_bucket": bucket, "_kind": "reply", "_complexity": "simple",
            **({"account": accounts[source]} if accounts[source] else {})}


def dispatch(*items, fresh=True, room=True, **more):
    global rt
    if fresh:
        rt = tempfile.mkdtemp(prefix="account-dispatch-")
        headless._checked.clear()
        for it in items:
            pending.put(rt, it)
    launches.clear()
    asks.clear()
    cfg = {"runtime_dir": rt, "target_reviewable": 20, "worker_model": "sonnet",
           "worker_model_complex": "opus", "local_dir": rt, "providers": list(prov), **({"max_launches": 40} if room else {}), **more}
    with contextlib.redirect_stdout(io.StringIO()) as out:
        poller.dispatch.dispatch_pass(cfg, prov, TMP, TMP, pending.load_all(rt))
    return out.getvalue()


def went():
    return {iid: account for iid, account, _ in launches}


def left():
    return sorted(e["_id"] for e in pending.load_all(rt))


dispatch(item("acme-1", "acme-mail"), item("acme-2", "acme-mail"), item("auto-1", "acme-mail", "auto-handle"),
         item("own-1", "mail"), item("new-1", "new-mail"))
check("each worker runs where its source says, auto-handle included", went(),
      {"acme-1": "acme", "acme-2": "acme", "auto-1": "acme", "own-1": None, "new-1": None})
titles = {iid: names for iid, _, names in launches}
check("a named account's worker is shown that account's sessions alone, one still launching included",
      "Plan the garden" in titles["acme-1"] + titles["acme-2"], False)
check("  and both workers of the pair see the running one",
      ["Write the Acme report" in titles[i] for i in ("acme-1", "acme-2")], [True, True])
check("  and the later one sees the earlier", ["about acme-1" in titles[i] for i in ("acme-1", "acme-2")], [False, True])
check("a general worker is shown every session", {"Plan the garden", "Write the Acme report"} <= set(titles["own-1"]), True)
check("one usage check covers the pass, on that account", asks, [ACME])
register()
dispatch(item("acme-1", "acme-mail"))
check("with no account registered, everything is general and nothing is asked", (went(), asks), ({"acme-1": None}, []))
register(acme=ACME)

reachable = {"asked": datetime.now(timezone.utc).isoformat(), "status": {
    "agents": [], "cpu": 1, "free_physical_gb": 64, "free_commit_gb": 64, "stuck": 0}}
real = poller.remote_workers.refresh_computers, poller.computers.load_all, poller.computers.ask
poller.remote_workers.refresh_computers = lambda cfg, merged=True, log=None: {"PC"} if cfg.get("computers") else set()
poller.computers.load_all = lambda rt: {"PC": reachable}
sent = []
poller.computers.ask = lambda computer, flags, request=None, timeout=0: sent.append(request["items"][0]["_id"])
dispatch(item("acme-1", "acme-mail"), item("own-1", "mail"), room=False,
         computers={"PC": {"host": "h", "python": "p", "repo": "r", "skip_sources": []}})
poller.remote_workers.refresh_computers, poller.computers.load_all, poller.computers.ask = real
check("with this computer full, its items wait here while another item goes to the second computer",
      (sent, went(), "acme-1" in left()), (["own-1"], {}, True))

print("\nwhile the account is out of usage")
until = datetime.now(timezone.utc) + timedelta(hours=2)
answer[0] = headless.UsageLimitReached("limit hit, resets 5pm", usage_limit.USAGE_LIMIT, until)
line = dispatch(item("acme-1", "acme-mail"), item("own-1", "mail"))
check("its items wait and the others go ahead", (went(), left()), ({"own-1": None}, ["acme-1"]))
check("the summary line counts them", "1 on a named account that can't serve" in line, True)
line = dispatch(fresh=False)
check("the next pass holds them without asking again", (went(), left(), asks), ({}, ["acme-1"], []))
check("  and still says why nothing opened", "1 on a named account that can't serve" in line, True)
check("the background account's calls go on", headless.UsageBreaker(rt).check(datetime.now(timezone.utc)), None)
check("the digest names the account and the reason",
      [part in digest.stopped_accounts(rt) for part in ("acme: usage-limit", "limit hit, resets 5pm")], [True, True])
other = os.path.join(TMP, "acme-new")
os.makedirs(other)
register(acme=other)
check("a name pointed at another account starts clean", digest.stopped_accounts(rt), "")
register(acme=ACME)
answer[0] = None
headless.UsageBreaker(rt, config_dir=ACME).trip(usage_limit.USAGE_LIMIT, datetime.now(timezone.utc) - timedelta(minutes=1), "over")
headless._checked.clear()
dispatch(fresh=False)
check("after the reset one check lets them go", (went(), left(), asks), ({"acme-1": "acme"}, [], [ACME]))
check("  and the digest has nothing to say", digest.stopped_accounts(rt), "")
answer[0] = headless.Unavailable("timed out")
dispatch(item("acme-1", "acme-mail"))
check("a check that fails any other way holds nothing", went(), {"acme-1": "acme"})
register(acme=os.path.join(TMP, "missing"))
dispatch(item("acme-1", "acme-mail"), item("own-1", "mail"))
check("a mistake in the names file holds named work alone", (went(), left()), ({"own-1": None}, ["acme-1"]))
check("  and the digest says so", "account-names.json" in digest.stopped_accounts(rt), True)

print("\nFAILED: " + ", ".join(failures) if failures else "\nAll passed.")
sys.exit(1 if failures else 0)
