"""Tests for `providers.slack.skip_posts`: chosen bot posts never become drainer items. Runs the real
`slack.js --list-unread` against a stubbed `fetch`, checks what slack-adapter.py does with the listing,
and that run-poller.py only clears what a provider set aside.

Run directly:
    python plugins/drainer/tests/test_slack_skip_posts.py
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGINS = os.path.abspath(os.path.join(HERE, "..", ".."))
DRAINER = os.path.join(PLUGINS, "drainer", "skills", "drainer")
SLACKJS = os.path.join(PLUGINS, "slack", "skills", "slack", "scripts", "slack.js")
sys.path.insert(0, os.path.join(DRAINER, "scripts"))

import provider_base  # noqa: E402


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


slack_adapter = load("slack_adapter", os.path.join(DRAINER, "providers", "slack-adapter.py"))
from load_script import load_poller  # noqa: E402
poller = load_poller()
import reconcile  # noqa: E402
import sessions  # noqa: E402
poller.opening.modes_on = lambda: []  # never this machine's own modes

failures = []


def check(name, got, want):
    if got == want:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}\n         got:  {got!r}\n         want: {want!r}")
        failures.append(name)


BOT = "UBOT"
SKIP = [f"{BOT}:Meeting recap", f"{BOT}:Full notes"]


def msg(ts, user, text):
    return {"ts": ts, "user": user, "text": text}


# CMIX: a person's message, a newer recap, and the bot's other post. CRECAP: recaps only. CTHREAD threads:
# notes only, notes plus a reply.
HISTORY = {
    "CMIX": {"messages": [msg("130.0", BOT, "Meeting recap - Sync"), msg("120.0", BOT, "Welcome, new member"),
                          msg("110.0", "UANN", "Full notes are attached")]},
    "CRECAP": {"messages": [msg("220.0", BOT, "Meeting recap - Sync"), msg("210.0", BOT, "Meeting recap - Old")]},
}


def thread(root_ts, *replies):
    return {"root_msg": {"channel": "CTHREAD", "thread_ts": root_ts, "latest_reply": replies[0]["ts"],
                         "last_read": root_ts}, "unread_replies": list(replies)}


THREADS = [thread("400.0", msg("410.0", BOT, "Full notes")),
           thread("500.0", msg("520.0", BOT, "Full notes"), msg("510.0", "UANN", "Thanks"))]

STUB = """
const HISTORY = %s, THREADS = %s;
global.fetch = async (url, opts) => {
  const method = url.split('/api/')[1];
  const p = Object.fromEntries(new URLSearchParams(opts.body));
  if (method.endsWith('.mark')) process.stderr.write(`MARK ${p.channel}\\n`);
  const replies = {
    'auth.test': { user_id: 'UME' },
    'client.counts': { channels: Object.keys(HISTORY).map(id => ({ id, last_read: '100.0', has_unreads: true })) },
    'conversations.history': HISTORY[p.channel],
    'conversations.info': { channel: { name: p.channel } },
    'subscriptions.thread.getView': { threads: THREADS },
  };
  return { json: async () => ({ ok: true, ...replies[method] }) };
};
""" % (json.dumps(HISTORY), json.dumps(THREADS))


def list_unread(*flags):
    with tempfile.TemporaryDirectory() as tmp:
        stub = os.path.join(tmp, "stub.js")
        with open(stub, "w", encoding="utf-8") as f:
            f.write(STUB)
        env = {**os.environ, "SLACK_BOT_TOKEN": "t", "SLACK_COOKIE_D": "c"}
        res = subprocess.run(["node", "--require", stub, SLACKJS, "--list-unread", *flags],
                             capture_output=True, text=True, encoding="utf-8", env=env, timeout=60)
    check("the listing writes nothing", "MARK" in res.stderr, False)
    return res.stdout


def keyed(out):
    return {(i["channel"], i["threadTs"]): i for i in json.loads(out)}


skip = f"--skip-posts={json.dumps(SKIP)}"

print("no --skip-posts: every unread message lists")
items = keyed(list_unread("--json"))
check("every conversation lists", sorted(items),
      [("CMIX", ""), ("CRECAP", ""), ("CTHREAD", "400.0"), ("CTHREAD", "500.0")])
check("none is flagged skipped", [k for k, i in items.items() if i.get("skipped")], [])

print("\n--skip-posts: recaps and their notes drop out, everything else stays")
listed = list_unread("--json", skip)
items = keyed(listed)
check("only skipped-only conversations are flagged", sorted(k for k, i in items.items() if i.get("skipped")),
      [("CRECAP", ""), ("CTHREAD", "400.0")])
check("a flagged entry carries what clearing needs",
      (items[("CTHREAD", "400.0")]["ts"], items[("CRECAP", "")]["ts"]), ("410.0", "220.0"))
mix = items[("CMIX", "")]
check("span keeps the bot's other post and a person's message", [m["ts"] for m in mix["unread"]],
      ["110.0", "120.0"])
check("item keys to the newest kept message", (mix["ts"], mix["unreadCount"]), ("120.0", 2))
check("the recap is out of the preview", "Meeting recap" in mix["preview"], False)
check("a thread keeps the person's reply", [m["ts"] for m in items[("CTHREAD", "500.0")]["unread"]], ["510.0"])
check("the text listing omits flagged entries", list_unread(skip).splitlines()[0],
      "2 unread item(s) (newest first):")


print("\nthe adapter reads skip_posts, lists the rest, and holds the flagged entries aside")


class Result:
    returncode, stdout, stderr = 0, listed, ""


calls = []
slack_adapter.run_node = lambda cmd, **kw: calls.append(cmd) or Result()


def adapter(block):
    with tempfile.TemporaryDirectory() as repo:
        os.makedirs(os.path.join(repo, "drainer-local"))
        with open(os.path.join(repo, "drainer-local", "config.md"), "w", encoding="utf-8") as f:
            f.write(f"providers:\n  slack:{block}\n  trello: {{}}\n")
        p = slack_adapter.Provider()
        p.configure({"repo": repo})
        return p


p = adapter(f"  # the workspace\n    skip_posts: [{', '.join(SKIP)}]  # recap bot")
check("enumerate returns only real items", sorted(i["channel"] for i in p.enumerate(10)), ["CMIX", "CTHREAD"])
check("the entries reach slack.js", calls[-1][4:], [skip])
check("skipped() holds the rest", sorted(i["channel"] for i in p.skipped()), ["CRECAP", "CTHREAD"])
adapter(" {}").enumerate(10)
check("no config adds no flag", calls[-1][4:], [])
try:
    adapter("\n    skip_posts: [UBOT]")
    kind = None
except provider_base.ProviderError as e:
    kind = e.kind
check("an entry without a prefix is a config error", kind, "config")


print("\nthe poller only clears what a provider set aside, and a dry run leaves it alone")
cleared, calls_made = [], []


class Fake(provider_base.ProviderBase):
    name = "slack"

    def maintain(self, dry_run=False):
        calls_made.append(("maintain", dry_run))

    def enumerate(self, limit):
        calls_made.append("enumerate")
        return []

    def skipped(self):
        return [{"channel": "CRECAP", "ts": "220.0"}]

    def clear(self, item):
        cleared.append(item["channel"])
        return True


with tempfile.TemporaryDirectory() as rt:
    poller.ensure_main_worktree = lambda repo: repo
    poller.read_config = lambda repo, runtime_root=None: {"runtime_dir": rt, "providers": ["slack"]}
    poller.load_providers = lambda cfg, health: [Fake()]
    sessions.all_agents = lambda rt: []
    poller.sweep_lock_leftovers = lambda: 0  # a feed cycle would sweep this machine's real config dirs
    reconcile.reconcile_unhandled = reconcile.close_finished_workers = lambda *a, **k: 0
    for mode, want in (("--dry-run", []), ("--feed", ["CRECAP"])):
        cleared.clear()
        calls_made.clear()
        sys.argv = ["run-poller.py", "--repo", rt, mode]
        poller.main()
        check(f"{mode} clears {want}", cleared, want)
        check(f"{mode} maintains before listing", calls_made,
              [("maintain", mode == "--dry-run"), "enumerate"])

if failures:
    print(f"\n{len(failures)} failure(s)")
    sys.exit(1)
print("\nVerification passed")
