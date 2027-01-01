"""Tests for one-conversation-one-live-worker routing: each provider's conversation key, the live-holder
scan, the route decision (forward / same-pass hold / dispatch), the hand-over's records, and the
live-session list a new worker's seed carries.

Run directly:
    python plugins/drainer/tests/test_conversation_routing.py
"""
import importlib.util
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT = os.path.abspath(os.path.join(HERE, ".."))
SCRIPTS = os.path.join(PLUGIN_ROOT, "skills", "drainer", "scripts")
PROVIDERS = os.path.join(PLUGIN_ROOT, "skills", "drainer", "providers")

sys.path.insert(0, SCRIPTS)
import provider_base  # noqa: E402

provider_base.bg_session.PAUSED_PATH = os.path.join(tempfile.mkdtemp(), "paused.json")  # not the machine's record


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


from load_script import load_poller  # noqa: E402
poller = load_poller()
import sessions  # noqa: E402
failures = []


def check(name, got, want):
    if got == want:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}\n         got:  {got!r}\n         want: {want!r}")
        failures.append(name)


def adapter(file, name):
    """An adapter's Provider class built without its __init__, which locates a helper script."""
    cls = load(os.path.join(PROVIDERS, file), name).Provider
    return cls.__new__(cls)


slack = adapter("slack-adapter.py", "slack_adapter")
gmail = adapter("gmail-adapter.py", "gmail_adapter")
outlook = adapter("outlook-graph-adapter.py", "outlook_adapter")
teams = adapter("teams-adapter.py", "teams_adapter")

print("slack: a thread's @mention and its later replies share one key (the 2026-11-03 #isc-treasurer burst)")
CH, ROOT = "C03782DSK88", "1793724695.518669"
mention = {"channel": CH, "channelType": "thread", "ts": "1793726307.979309", "threadTs": ROOT}
reply1 = {"channel": CH, "channelType": "thread", "ts": "1793729462.312419", "threadTs": ROOT}
reply2 = {"channel": CH, "channelType": "thread", "ts": "1793730756.421599", "threadTs": ROOT}
keys = {slack.conversation_key(i) for i in (mention, reply1, reply2)}
check("three thread items -> one key", keys, {f"slack|{CH}|{ROOT}"})
top_a = {"channel": CH, "channelType": "channel", "ts": "1793723372.599409", "threadTs": ""}
top_b = {"channel": CH, "channelType": "channel", "ts": "1793725772.527749", "threadTs": ""}
check("a channel's top-level messages are one conversation, apart from its threads",
      {slack.conversation_key(top_a), slack.conversation_key(top_b)}, {f"slack|{CH}"})
dm_a = {"channel": "D061W7Y6M6V", "channelType": "im", "ts": "1.1", "threadTs": ""}
dm_thread = {"channel": "D061W7Y6M6V", "channelType": "thread", "ts": "1.3", "threadTs": "1.1"}
check("a DM is one conversation, a thread in it another",
      (slack.conversation_key(dm_a), slack.conversation_key(dm_thread)), ("slack|D061W7Y6M6V", "slack|D061W7Y6M6V|1.1"))
check("no channel -> no key", slack.conversation_key({}), None)

print("\nemail and Teams: the thread / conversation id, namespaced by provider")
check("gmail thread", gmail.conversation_key({"threadId": "18f"}), "gmail|18f")
check("outlook conversation", outlook.conversation_key({"conversationId": "AAQk"}), "outlook-graph|AAQk")
check("teams chat", teams.conversation_key({"id": "19:abc@thread.v2"}), "teams|19:abc@thread.v2")
check("no id -> no key", (gmail.conversation_key({}), outlook.conversation_key({})), (None, None))
check("a source with no conversation keys nothing", provider_base.ProviderBase().conversation_key({"x": 1}), None)

print("\nack sweep: keys by the provider's own conversation_key, in its own sources only")
import ack_sweep  # noqa: E402
check("the ledger key is the provider's key", ack_sweep.conversation_key(slack, mention), f"slack|{CH}|{ROOT}")
check("the ledger's persisted form holds for email", ack_sweep.conversation_key(gmail, {"threadId": "18f"}), "gmail|18f")
check("Teams stays out of the ack sweep", ack_sweep.conversation_key(teams, {"id": "19:abc"}), None)


def workspace(sessions):
    """A runtime_dir holding, per (iid, receipt, record), the receipt and captured json a worker leaves."""
    rt = tempfile.mkdtemp(prefix="conv-route-")
    os.makedirs(os.path.join(rt, "seeds"))
    os.makedirs(os.path.join(rt, "items"))
    for iid, receipt, rec in sessions:
        with open(os.path.join(rt, "seeds", f"{iid}.prompt.txt.session"), "w", encoding="utf-8") as f:
            f.write(receipt)
        with open(os.path.join(rt, "items", f"{iid}.json"), "w", encoding="utf-8") as f:
            json.dump({"id": iid, **rec}, f)
    return rt


print("\nopen_conversations: read from session-mgr's work record, under the drainer's prefix")
KEY = f"slack|{CH}|{ROOT}"
bg = provider_base.bg_session
bg.WORK_STARTING = bg.datetime.timedelta(0)
bg.record_work(sessions.WORK_PREFIX + KEY, "guid-live")
bg.record_work(sessions.WORK_PREFIX + "gmail|t2", "guid-dead")
bg.record_work("safe-compounds:git push", "guid-live")
live_scan = [{"sessionId": "guid-live", "pid": 1}]
check("the live holder is found, with the drainer's prefix taken off, and nothing else",
      sessions.open_conversations(HERE, live_scan), {KEY: ("guid-live", "live")})
check("a failed scan -> nothing held, every item launches", sessions.open_conversations(HERE, None), {})
rt = workspace([("w1", "guid-live", {"conversationKey": KEY, "correspondent": "georg"}),
                ("w3", "guid-live2", {"correspondent": "x@y.z"})])
check("open_correspondents still reads the workers' items",
      sessions.open_correspondents(rt, {"guid-live", "guid-live2"}), {"georg", "x@y.z"})

print("\nconversation_route: forward to a live holder, hold behind a new launch or a paused holder")
check("live holder -> forward", sessions.conversation_route(KEY, {KEY: ("g", "live")}, set()), "forward")
check("paused holder -> held for it", sessions.conversation_route(KEY, {KEY: ("g", "paused")}, set()), "paused")
check("claimed by a launch this pass -> hold", sessions.conversation_route(KEY, {}, {KEY}), "hold")
check("a holder still starting -> hold", sessions.conversation_route(KEY, {KEY: ("g", "starting")}, set()), "hold")
check("unheld conversation -> dispatch", sessions.conversation_route(KEY, {}, set()), None)
check("no key -> dispatch", sessions.conversation_route(None, {KEY: ("g", "live")}, {KEY}), None)
check("a screen-flagged item gets its own worker",
      sessions.conversation_route(KEY, {KEY: ("g", "live")}, set(), True), None)
check("a screen-flagged item is not held behind a paused holder",
      sessions.conversation_route(KEY, {KEY: ("g", "paused")}, set(), True), None)
check("a screen-flagged item is not held behind a same-pass launch",
      sessions.conversation_route(KEY, {}, {KEY}, True), None)

print("\nforward_note: built from code values only, with a forward-slashed path")
note = poller.launching.forward_note("slack-x", "C:\\rt\\items\\slack-x.json", "needs-you")
check("names the item and its path", ("slack-x" in note, "C:/rt/items/slack-x.json" in note), (True, True))
check("carries no backslash", "\\" in note, False)


print("\nlaunched_peer: a worker launching this pass shows in the shared duplicate check")
check("listed as launching this pass",
      "- Slack: x (background, launching this pass, may not have started)" in poller.provider_base.duplicate_check_section([poller.dispatch.launched_peer(poller.launch_holds.Hold(title="Slack: x"))]),
      True)

launch_calls = []


def seed_for(item, result=("abc12345", "abc12345"), **kw):
    """The seed spawn_worker writes for `item`, with the launch stubbed out to return `result`."""
    real_spawn, bg = poller.provider_base.ensure_session, sys.modules["bg_session"]
    real_agents = bg.claude_agents
    seed_for.returned = None
    poller.provider_base.ensure_session = lambda **k: launch_calls.append(k) or result
    bg.claude_agents = lambda: []
    try:
        with tempfile.TemporaryDirectory() as tmp:
            json_file = os.path.join(tmp, "item.json")
            with open(json_file, "w", encoding="utf-8") as f:
                json.dump({"id": "x1", "source": "slack", "subject": "Thread reply", "triage": "needs-you"}, f)
            local = os.path.join(tmp, "config")
            os.makedirs(local)
            seed_for.returned = poller.launching.spawn_worker(
                "item-x1", json_file, tmp, os.path.join(tmp, "rt"), "sonnet", local, tmp,
                {"_bucket": "needs-you", **item},
                peers=[{"name": "Newsletter", "pid": 1, "kind": "interactive", "status": "idle"}], **kw)
            with open(os.path.join(tmp, "rt", "seeds", "item-x1.prompt.txt"), encoding="utf-8") as f:
                return f.read()
    finally:
        poller.provider_base.ensure_session, bg.claude_agents = real_spawn, real_agents


print("\nspawn_worker seed: the live sessions to compare against, and a conversation holder it couldn't reach")
seed = seed_for({"_source": "slack", "subject": "Thread reply"})
check("carries the shared duplicate check with the live sessions",
      ("- Newsletter (interactive, idle)" in seed, "duplicate-sessions.md" in seed), (True, True))
check("no holder line without a failed hand-over", "already on this item's conversation" in seed, False)
seed = seed_for({"_source": "slack", "subject": "Thread reply", "_conversationHolder": "Slack: @mention in #t"})
check("names the holder after a failed hand-over", "`Slack: @mention in #t`" in seed, True)

print("\nspawn_worker: the launch names the conversation as its work, and a routed item carries the note")
launch_calls.clear()
seed_for({"_source": "slack", "subject": "Thread reply"})
check("no conversation -> no work, no note", (launch_calls[0].get("work"), launch_calls[0].get("note")), (None, None))
launch_calls.clear()
seed_for({"_source": "slack", "subject": "Thread reply"}, work=KEY, own_only=True)
check("an unrouted item names its work, with no note",
      (launch_calls[0]["work"], launch_calls[0]["own_only"], launch_calls[0].get("note")),
      (sessions.WORK_PREFIX + KEY, True, None))
launch_calls.clear()
seed_for({"_source": "slack", "_handTo": "guid-live", "_conversationHolder": "Slack: t"},
         result=(poller.HANDED, "guid-live"), work=KEY)
check("a routed item names its work", launch_calls[0]["work"], sessions.WORK_PREFIX + KEY)
check("with the forward note, which tells it to clear the source",
      ("item-x1" in launch_calls[0]["note"], "CLEAR" in launch_calls[0]["note"]), (True, True))
check("a delivered note returns HANDED", seed_for.returned, poller.HANDED)
launch_calls.clear()
seed_for({"_source": "slack", "_handTo": "guid-live", "_conversationHolder": "Slack: t"}, work=KEY)
check("an undelivered note launches the worker", seed_for.returned, True)

print(f"\n{'FAILED: ' + ', '.join(failures) if failures else 'all checks passed'}")
sys.exit(1 if failures else 0)
