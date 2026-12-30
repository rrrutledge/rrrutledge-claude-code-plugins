"""Tests for the gate before a session opens (opening.py), and for what asks it: the feed cycle's judging, a
dispatch pass, the dry-run report, the digest and the ack review, the scan repair, and the command line.

The modes and the AI calls are stubbed, and nothing launches.
Run directly: python plugins/drainer/tests/test_opening.py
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
SCRIPTS = os.path.join(HERE, "..", "skills", "drainer", "scripts")
sys.path.insert(0, SCRIPTS)


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(SCRIPTS, filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


from load_script import load_poller  # noqa: E402
poller = load_poller()
import provider_base  # noqa: E402
import reconcile  # noqa: E402
import sessions  # noqa: E402
digest = load("run_digest", "run-digest.py")
import headless  # noqa: E402
import opening  # noqa: E402
import pending  # noqa: E402
from provider_base import ProviderBase, modes as session_modes  # noqa: E402

failures = []


def check(name, got, want):
    if got == want:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}\n         got:  {got!r}\n         want: {want!r}")
        failures.append(name)


NOW = datetime.now().astimezone()
BEGAN = NOW - timedelta(hours=3)
window = [BEGAN]


class On(session_modes.Mode):
    """A mode whose window began three hours ago, whatever day the test runs."""
    def window(self, now):
        return window[0], NOW + timedelta(hours=3)


def mode(name="focus", judges="work", test="Is it deep work?"):
    return On(name, None, "tuesday", judges, test)


on = [mode()]
session_modes.active = lambda now=None: list(on)

asked = []      # (item id, the work as the model reads it, the brain)
answers = {}    # item id -> the reply text, or an exception to raise


def fake_ask(iid, what, prompt, brain_file, model, cwd, config_dir=None):
    with open(brain_file, encoding="utf-8") as f:
        asked.append((iid, json.loads(prompt.partition("\n")[2]), f.read()))
    reply = answers.get(iid, '{"fits": false, "reason": "a chore"}')
    if isinstance(reply, Exception):
        raise reply
    return reply


headless.ask = fake_ask
FITS = 'Sure: {"fits": true, "reason": "it suits"}'


class Provider(ProviderBase):
    def __init__(self, name):
        self.name = name

    def triage_text(self, it):
        if it["_id"] == "unreadable":
            raise RuntimeError("source is down")
        return f"text of {it['_id']}"

    def correspondent(self, it):
        return None

    def capture(self, it, iid, runtime_dir):
        return os.path.join(runtime_dir, "items", f"{iid}.json")


prov = {name: Provider(name) for name in ("gmail", "trello", "orphan-sessions")}


def item(iid, source="gmail", bucket="needs-you", **fields):
    return {"id": iid, "subject": f"subject {iid}", "from": "pat", "received": "2026-11-11T01:00Z", "_id": iid,
            "_source": source, "_bucket": bucket, "_kind": "reply", "_complexity": "simple", **fields}


def setup(*entries):
    rt = tempfile.mkdtemp(prefix="opening-")
    for e in entries:
        pending.put(rt, e)
    asked.clear()
    answers.clear()
    launched.clear()
    seen.clear()
    return {"runtime_dir": rt, "triage_model": "m", "background_config_dir": "", "worker_model": "sonnet",
            "worker_model_complex": "opus", "local_dir": rt, "target_reviewable": 9, "max_launches": 9,
            "digest_model": "m"}


def quiet(fn, *args, **kw):
    """(result, printed output)"""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        result = fn(*args, **kw)
    return result, out.getvalue()


def judge(cfg):
    asked.clear()
    quiet(opening.judge_pending, pending.load_all(cfg["runtime_dir"]), prov, cfg, "R")
    return sorted(iid for iid, _, _ in asked)


def dispatch(cfg, **kw):
    launched.clear()
    _, out = quiet(poller.dispatch.dispatch_pass, cfg, prov, "R", "R", pending.load_all(cfg["runtime_dir"]), **kw)
    return sorted(launched), out


def ids(cfg):
    return sorted(e["_id"] for e in pending.load_all(cfg["runtime_dir"]))


launched, seen = [], {}
sessions.seen_state = lambda cmd, rt, source, iid, label: seen.setdefault(source, {}).__setitem__(iid, label)
provider_base.load_seen = lambda rt, source: dict(seen.get(source, {}))
notes = []
poller.launching.spawn_worker = lambda iid, *a, mode_note="", **k: launched.append(iid) or notes.append(mode_note) or True
poller.launching.spawn_resume = lambda sid, cwd, repo, note_file=None: launched.append(sid)
poller.launching.wake_baseline = lambda sid: (sid, 0)
poller.launching.stamp_item_fields = lambda *a, **k: None
sessions.work_holders = lambda prefix, agents: {}
poller.launching.worker_title = lambda iid, jf: iid
sessions.all_agents = lambda rt: [{"pid": 1, "status": "idle", "kind": "interactive"}]

print("dispatch: an item opens only once a verdict says it fits")
cfg = setup(item("a"), item("b"), item("rule", bucket="auto-handle"), item("card", source="trello"))
opened, out = dispatch(cfg)
check("nothing judged yet, so nothing opens, auto-handle included", (opened, len(ids(cfg))), ([], 4))
check("the summary line counts them", "held 4:" in out and "4 by a session mode" in out, True)
answers["a"] = answers["rule"] = FITS
check("the feed judges every pending item", judge(cfg), ["a", "b", "card", "rule"])
check("the work as the model reads it", next(work for iid, work, _ in asked if iid == "a"),
      {"today": NOW.strftime("%A, %B %d, %Y"), "source": "gmail", "from": "pat", "subject": "subject a",
       "text": "text of a"})
check("against the mode's own test", all("Is it deep work?" in brain for _, _, brain in asked), True)
check("the ones that fit open, the rest stay pending", (dispatch(cfg)[0], ids(cfg)), (["a", "rule"], ["b", "card"]))

print("\na verdict lasts while the item and the test are unchanged")
check("nothing is judged twice", judge(cfg), [])
for source in ("gmail", "trello"):
    pending.put(cfg["runtime_dir"], item("b" if source == "gmail" else "card", source=source))
check("not after a feed cycle stores the same listing again", judge(cfg), [])
pending.put(cfg["runtime_dir"], item("card", source="trello", subject="edited"))
check("a changed listing is judged again", judge(cfg), ["card"])
on[:] = [mode(test="Is it a chore?")]
check("an edited test holds what it hasn't judged", dispatch(cfg)[0], [])
check("and judges everything again", judge(cfg), ["b", "card"])
window[0] = BEGAN + timedelta(minutes=1)
check("so does the mode's next window", (dispatch(cfg)[0], judge(cfg)), ([], ["b", "card"]))
window[0] = BEGAN
on[:] = [mode()]

print("\na call that fails leaves its item waiting, and keeps the others' verdicts")
cfg = setup(item("a"), item("b"), item("c"), item("unreadable"))
answers.update(a=FITS, b="I would say yes", c=headless.Unavailable("c: timed out"))
judge(cfg)
check("only the answered one opens", (dispatch(cfg)[0], ids(cfg)), (["a"], ["b", "c", "unreadable"]))
check("the next cycle asks the others again", judge(cfg), ["b", "c"])

cfg = setup(item("a"), item("b"))
answers["b"] = RuntimeError("killed")
with contextlib.suppress(RuntimeError):
    opening.judge_pending([item("a"), item("b")], prov, cfg, "R")
check("a cycle cut off part way keeps what it judged",
      [bool(e.get("_verdicts")) for e in sorted(pending.load_all(cfg["runtime_dir"]), key=lambda e: e["_id"])],
      [True, False])

cfg = setup(item("a"), item("b"))
answers["a"] = answers["b"] = headless.UsageLimitReached("refused", "usage",
                                                         datetime.now(timezone.utc) + timedelta(hours=1))
check("a refusal stops the calls", len(judge(cfg)), 1)
check("and the next cycle makes none until the account is back", judge(cfg), [])
check("so both wait", dispatch(cfg)[0], [])

cfg = setup(item("a"))
stale = item("a")
pending.put(cfg["runtime_dir"], item("a", subject="edited"))
pending.put_verdict(cfg["runtime_dir"], stale, "focus", {"fits": True})
pending.put_verdict(cfg["runtime_dir"], item("gone"), "focus", {"fits": True})
check("a verdict on a listing since replaced, or an entry since gone, is dropped",
      [("_verdicts" in e) for e in pending.load_all(cfg["runtime_dir"])], [False])

print("\ntwo modes: an item passes both, and a mode that asks about steps holds nothing here")
on[:] = [mode(), mode("quiet", test="Is it quiet?"), mode("phone", judges="step")]
cfg = setup(item("a"))
answers["a"] = FITS
check("asked once by each mode that judges the work", judge(cfg), ["a", "a"])
entry = pending.load_all(cfg["runtime_dir"])[0]
check("both let it through", opening.held_by(entry, opening.modes_on()), {})
entry["_verdicts"]["quiet"].update(fits=False, reason="loud")
check("one that doesn't is named", opening.held_by(entry, opening.modes_on()), {"quiet": "loud"})
on[:] = [mode()]

print("\norphans: one that started since the mode came on resumes; an older one is judged")
cfg = setup(item("o-new", source="orphan-sessions", session_id="new", cwd=".",
                 started_at=(BEGAN + timedelta(hours=1)).isoformat()),
            item("o-old", source="orphan-sessions", session_id="old", cwd=".",
                 started_at=(BEGAN - timedelta(hours=1)).isoformat()),
            item("o-unknown", source="orphan-sessions", session_id="unknown", cwd="."))
check("judged", judge(cfg), ["o-old", "o-unknown"])
check("resumed", dispatch(cfg)[0], ["new"])

print("\na note Russell sent himself since the mode came on passes; an older one is judged")


def to_self(iid, received, proven=True):
    return item(iid, fromMe=True, toMe=True, _selfAuthenticated=proven) | {"received": received.isoformat()}


cfg = setup(to_self("mine", BEGAN + timedelta(hours=1)), to_self("mine-old", BEGAN - timedelta(hours=1)),
            to_self("forged", BEGAN + timedelta(hours=1), proven=False))
check("judged, along with one whose sender isn't proven", judge(cfg), ["forged", "mine-old"])
check("opened", dispatch(cfg)[0], ["mine"])

print("\nwork someone asked for, and no mode on, never ask")
cfg = setup(item("a"))
check("an on-demand run isn't gated", dispatch(cfg, channel="D1")[0], ["a"])
check("and its worker is told Russell asked", "Russell asked" in notes[-1], True)
cfg = setup(item("a"))
answers["a"] = FITS
judge(cfg)
dispatch(cfg)
check("a worker the gate let open is told which mode let it through", "Focus mode's check already let" in notes[-1], True)
on.clear()
cfg = setup(item("a"))
check("no mode: nothing is judged and everything opens", (judge(cfg), dispatch(cfg)[0]), ([], ["a"]))
check("and its worker is told nothing", notes[-1], "")
real, opening.session_modes = opening.session_modes, None
check("a session-mgr with no modes reads as none on", opening.modes_on(), [])
opening.session_modes = real

print("\nanother computer that lacks something: each item that could open there is asked about once")
many = [item(f"i{n:02}") for n in range(25)]
cfg = setup(*many)


def ask_about(lacking):
    asked.clear()
    waiting = sorted(pending.load_all(cfg["runtime_dir"]), key=lambda e: e["_id"])
    quiet(opening.judge_computers, {"SPARE": waiting}, {"SPARE": lacking}, prov, cfg, "R")
    return sorted(iid for iid, _, _ in asked)


check("nothing lacking: no call", ask_about([]), [])
answers["i00"] = FITS
check("the first 20", ask_about(["Outlook"]), [it["_id"] for it in many[:20]])
check("told what the computer lacks", "- Outlook\n" in asked[0][2], True)
check("the rest next cycle", ask_about(["Outlook"]), [it["_id"] for it in many[20:]])
check("then none", ask_about(["Outlook"]), [])
entries = {e["_id"]: e for e in pending.load_all(cfg["runtime_dir"])}
check("a no keeps the item away, and a yes doesn't",
      [opening.suits(entries[iid], "SPARE", ["Outlook"]) for iid in ("i00", "i01")], [True, False])
check("the no holds while that is still lacking, whatever else is",
      [opening.suits(entries["i01"], "SPARE", lacking) for lacking in (["Outlook", "Zoom"], ["Zoom"], [])],
      [False, True, True])
asked_again = ask_about(["Outlook", "Zoom"])
check("a longer list is asked about again, but for a no that still holds", asked_again, ["i00"])
cfg = setup(item("a"))

print("\nmay_open: one session about to launch")
check("no mode on: yes, with no call", (quiet(opening.may_open, "T", "w", cfg, "R")[0], asked), (True, []))
on[:] = [mode()]
answers["T"] = FITS
check("it fits: yes", quiet(opening.may_open, "T", "the work", cfg, "R")[0], True)
check("judged on its title and its work", {k: v for k, v in asked[-1][1].items() if k != "today"},
      {"subject": "T", "text": "the work"})
answers["T"] = '{"fits": false, "reason": "a chore"}'
ok, out = quiet(opening.may_open, "T", "w", cfg, "R")
check("it doesn't: no, and it says why", (ok, "focus mode" in out, "a chore" in out), (False, True, True))
answers["T"] = headless.Unavailable("down")
check("unavailable: neither yes nor no", quiet(opening.may_open, "T", "w", cfg, "R")[0], None)

print("\nthe digest and the ack review wait on any mode that judges the work, with no AI call")
opened = []
digest.ensure_main_worktree = lambda repo: repo
digest.read_config = lambda repo, runtime_root=None: cfg
digest.measure_auto_sent = lambda queue: ("", [])
digest.measure_backlog = lambda rt, c: None
digest.ensure_session = lambda name, **kw: opened.append(name) or ("id", "id")
digest.launch_ack_review = lambda *a: opened.append("ack review")
sys.argv = ["run-digest.py", "--repo", cfg["runtime_dir"]]
asked.clear()
quiet(digest.main)
check("neither opens", (opened, asked), ([], []))
on.clear()
quiet(digest.main)
check("both open with the mode off", opened, ["Drainer EOD digest", "ack review"])
on[:] = [mode()]

print("\nthe scan repair waits too")
poller.provider_health.SCAN_FAILURE_ALERT_THRESHOLD = 1
poller.provider_health.spawn_scan_diagnostic = lambda *a: opened.append("repair")
real_agents, sessions.all_agents = sessions.all_agents, lambda rt: None
for modes_now in ([mode()], []):
    on[:] = modes_now
    opened.clear()
    dispatch(setup(item("a")))
    check(f"with {len(on)} mode(s) on", opened, [] if on else ["repair"])
sessions.all_agents = real_agents
on[:] = [mode()]

print("\nthe command line: 0 opens, 3 waits")
prompt = os.path.join(cfg["runtime_dir"], "prompt.txt")
with open(prompt, "w", encoding="utf-8") as f:
    f.write("watch a price")
opening.ensure_main_worktree = lambda repo: repo
opening.read_config = lambda repo, runtime_root=None: cfg
argv = ["ask", "--repo", ".", "--title", "Watch", "--prompt-file", prompt]
check("it waits", quiet(opening.main, argv)[0], 3)
check("judged on the prompt", asked[-1][1]["text"], "watch a price")
answers["Watch"] = headless.Unavailable("down")
check("it could not be judged", quiet(opening.main, argv)[0], 4)
answers["Watch"] = FITS
check("it opens", quiet(opening.main, argv)[0], 0)
on.clear()
opening.read_config = None  # reading the config would fail here
check("with no mode on it opens without reading the config", quiet(opening.main, argv)[0], 0)

print("\nthe keeper tells the open sessions, and logs a definition it can't use once")
log = []
real = (session_modes.load, session_modes.announce)
session_modes.load = lambda: ({}, ["x.md has no frontmatter"])
session_modes.announce = lambda say: say("focus mode is on.")
poller.announce_modes(log.append)
poller.announce_modes(log.append)
check("the problem once, the note each time it is due", log,
      ["modes: x.md has no frontmatter", "focus mode is on.", "focus mode is on."])


def broken(say):
    raise OSError("locked")


session_modes.announce = broken
log.clear()
poller.announce_modes(log.append)
check("a failure is logged, and the pass goes on", log, ["modes: telling the open sessions failed: OSError: locked"])
session_modes.load, session_modes.announce = real

print("\na feed cycle judges what it stored, and the dry run shows the same holds")
on[:] = [mode()]
cfg = setup()
cfg["providers"] = ["trello"]


class Cards(Provider):
    def enumerate(self, limit):
        return [{k: v for k, v in item(i, source="trello").items() if not k.startswith("_")} for i in ("yes", "no")]

    def stable_id(self, it):
        return it["id"]


poller.ensure_main_worktree = lambda repo: repo
poller.read_config = lambda repo, runtime_root=None: cfg
poller.load_providers = lambda c, health: [Cards("trello")]
poller.sweep_lock_leftovers = lambda: 0
poller.computers.load = lambda rt: {"cpu": 1, "free_physical_gb": 16, "free_commit_gb": 16}
reconcile.reconcile_unhandled = reconcile.close_finished_workers = lambda *a, **k: 0


def cycle(flag):
    sys.argv = ["run-poller.py", "--repo", cfg["runtime_dir"], flag]
    return quiet(poller.main)[1]


def holds(report):
    return [line.split("]")[1].strip() for line in report.splitlines() if "HOLD" in line]


answers["yes"] = FITS
check("before any judging, a dry run holds both and asks nothing", (holds(cycle("--dry-run")), asked),
      (["yes  ->  HOLD (focus mode: not judged yet)", "no  ->  HOLD (focus mode: not judged yet)"], []))
cycle("--feed")
check("the feed judges both", sorted(iid for iid, _, _ in asked), ["no", "yes"])
check("the dry run holds the one that waits, with the reason", holds(cycle("--dry-run")),
      ["no  ->  HOLD (focus mode: a chore)"])
check("and dispatch does the same", dispatch(cfg | {"providers": ["trello"]})[0], ["yes"])

check("an item handed to an open worker carries the note too",
      poller.launching.forward_note("a", "C:/a.json", "needs-you", "Let through.\n").endswith("\nLet through.\n"), True)

if failures:
    print(f"\n{len(failures)} check(s) FAILED")
    sys.exit(1)
print("\nall checks passed")
