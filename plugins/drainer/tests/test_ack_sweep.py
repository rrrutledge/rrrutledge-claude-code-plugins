"""Tests for the 48-hour acknowledgement sweep (scripts/ack_sweep.py): the business-hours clock, the
eligibility vetoes, the live-thread verdict and the ack ledger, the once-a-day sweep that writes the due
list, the review's re-check / send / skip / hand-done steps, the worker's ledger lookup, the reserved
seen.json key, and the digest launcher starting the review only when something is due.

Run directly:
    python plugins/drainer/tests/test_ack_sweep.py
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
PLUGIN_ROOT = os.path.abspath(os.path.join(HERE, ".."))
SCRIPTS = os.path.join(PLUGIN_ROOT, "skills", "drainer", "scripts")
sys.path.insert(0, SCRIPTS)

import ack_sweep  # noqa: E402
import pending  # noqa: E402
from provider_base import ProviderBase, ProviderError, draft_body, load_seen, load_ack_ledger, received_dt  # noqa: E402

failures = []


def check(name, got, want):
    if got == want:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}\n         got:  {got!r}\n         want: {want!r}")
        failures.append(name)


def local(y, mo, d, h, mi=0):
    """A moment in the machine's local zone, the zone the clock counts business hours in."""
    return datetime(y, mo, d, h, mi).astimezone()


# 2026-10-16 is a Friday.
FRI_9 = local(2026, 10, 16, 9)


# --- the business-hours clock --------------------------------------------------------------------------
print("business-hours clock")
check("Friday 9am to Tuesday 9am is 48 business hours",
      round(ack_sweep.business_hours_between(FRI_9, local(2026, 10, 20, 9)), 3), 48.0)
check("Friday 9am to Monday 9am is only 24 (the weekend doesn't count)",
      round(ack_sweep.business_hours_between(FRI_9, local(2026, 10, 19, 9)), 3), 24.0)
check("a Saturday-to-Sunday span counts nothing",
      ack_sweep.business_hours_between(local(2026, 10, 17, 8), local(2026, 10, 18, 20)), 0.0)
check("Wednesday 9am to Friday 9am is 48",
      round(ack_sweep.business_hours_between(local(2026, 10, 14, 9), FRI_9), 3), 48.0)
check("an end before the start is zero", ack_sweep.business_hours_between(FRI_9, FRI_9 - timedelta(hours=1)), 0.0)

# Thanksgiving 2026 is Thursday Nov 26.
TUE_11PM = local(2026, 11, 24, 23)
check("a message from Tuesday 11pm before Thanksgiving reaches 48 business hours only the next Monday 11pm "
      "(Thursday and Friday don't count)",
      round(ack_sweep.business_hours_between(TUE_11PM, local(2026, 11, 30, 23)), 3), 48.0)
check("on the Saturday after Thanksgiving the Tuesday 11pm message has waited 25 business hours",
      round(ack_sweep.business_hours_between(TUE_11PM, local(2026, 11, 28, 17)), 3), 25.0)
check("2026's holidays, with Independence Day observed on Friday Jul 3 and two weeks off from Monday Dec 21",
      sorted(d.isoformat() for d in ack_sweep.us_holidays(2026)),
      ["2026-01-01", "2026-05-25", "2026-07-03", "2026-09-07", "2026-11-26", "2026-11-27"]
      + [f"2026-12-{d}" for d in range(21, 32)] + ["2027-01-01", "2027-01-02", "2027-01-03"])
check("Friday Jul 3, 2026 (Independence Day observed) doesn't count",
      round(ack_sweep.business_hours_between(local(2026, 7, 2, 9), local(2026, 7, 6, 9)), 3), 24.0)
check("a Sunday holiday is observed the Monday after (Jul 5, 2027)",
      ack_sweep.business_hours_between(local(2027, 7, 5, 0), local(2027, 7, 6, 0)), 0.0)
check("the clock runs on both sides of the weeks of Christmas and New Year's, Dec 21, 2026 through Jan 3, 2027",
      round(ack_sweep.business_hours_between(local(2026, 12, 18, 0), local(2027, 1, 5, 0)), 3), 48.0)
check("a Monday Christmas puts the week after it in January (Jan 5, 2024)",
      ack_sweep.business_hours_between(local(2024, 1, 5, 0), local(2024, 1, 6, 0)), 0.0)
check("a Sunday New Year's Day is observed the Monday after the two weeks (Jan 2, 2023)",
      ack_sweep.business_hours_between(local(2023, 1, 2, 0), local(2023, 1, 3, 0)), 0.0)


# --- a fake source -----------------------------------------------------------------------------------------
ack_sweep.SOURCES.add("demo")


class Demo(ProviderBase):
    name = "demo"

    def conversation_key(self, item):
        return f"{self.name}|{item['conv']}" if item.get("conv") else None

    def __init__(self):
        self.thread_calls, self.threads, self.sent, self.cleared, self.listing = [], {}, [], [], []

    def correspondent(self, item):
        return item.get("corr")

    def thread_state(self, item):
        self.thread_calls.append(item["_id"])
        if item["conv"] == "unreadable":
            return None
        return self.threads.get(item["conv"], {"messages": [], "hasDraft": False, "listUnsubscribe": False,
                                               "link": f"https://x/{item['conv']}"})

    def triage_text(self, item):
        return f"text of {item['_id']}"

    def reply_target(self, item):
        return {"message-id": item["_id"]}

    draft_text = "Thanks for sending this - I'll take a look."
    send_error = None

    def send_reply(self, item, draft_id):
        if self.send_error:
            raise ProviderError(self.send_error)
        self.sent.append((item["_id"], draft_id))
        return {"draftId": draft_id, "text": self.draft_text}

    def clear(self, item):
        self.cleared.append(item["_id"])
        return True

    def enumerate(self, limit):
        return [dict(it) for it in self.listing]

    def stable_id(self, item):
        return item["sid"]


def item(iid, conv, received, corr=None, **kw):
    it = {"_id": iid, "sid": iid, "_source": "demo", "conv": conv, "received": received.astimezone(timezone.utc).isoformat(),
          "from": f"{iid} person <{iid}@example.com>", "fromAddress": f"{iid}@example.com", "subject": f"about {iid}",
          "_bucket": "needs-you", "_sender": "person", "corr": corr or f"{iid}@example.com"}
    it.update(kw)
    return it


NOW = local(2026, 10, 21, 10)  # Wednesday
OLD = local(2026, 10, 16, 9)   # past 48 business hours by NOW
NEW = local(2026, 10, 20, 15)  # Tuesday afternoon: under the threshold


# --- vetoes --------------------------------------------------------------------------------------------
print("\nvetoes")
demo = Demo()
check("a plain person's needs-you item passes", ack_sweep.veto(demo, item("a", "c1", OLD)), None)
check("triage saying automated rules it out", ack_sweep.veto(demo, item("a", "c1", OLD, _sender="automated")),
      "sender not judged a person")
check("an old verdict with no sender field rules it out (fail closed)",
      ack_sweep.veto(demo, item("a", "c1", OLD, _sender=None)), "sender not judged a person")
check("a no-reply address is vetoed even when triage says person",
      ack_sweep.veto(demo, item("a", "c1", OLD, fromAddress="no-reply@shop.example")), "no-reply sender")
check("a donotreply relay with a person behind it is not vetoed",
      ack_sweep.veto(demo, item("a", "c1", OLD, fromAddress="donotreply@jpay.com", corr="relay|securus|sam rivera")), None)
check("a bot sender is vetoed", ack_sweep.veto(demo, item("a", "c1", OLD, fromBot=True)), "bot or app sender")
check("a self-email is vetoed", ack_sweep.veto(demo, item("a", "c1", OLD, fromMe=True, toMe=True)), "self-email")
check("a screen-flagged item is vetoed",
      ack_sweep.veto(demo, item("a", "c1", OLD, _screen={"flagged": True})), "flagged by the security screen")
check("an fyi item is vetoed", ack_sweep.veto(demo, item("a", "c1", OLD, _bucket="fyi")), "not needs-you")


# --- the live-thread verdict ------------------------------------------------------------------------------
print("\nlive-thread verdict and the ledger")
clock = OLD.astimezone(timezone.utc)


def mine(dt, draft=False):
    return {"fromMe": True, "sent": dt.astimezone(timezone.utc).isoformat(), "isDraft": draft}


empty = {"messages": [], "listUnsubscribe": False}
check("no reply, no ledger entry: eligible", ack_sweep.thread_verdict(empty, clock, None), None)
check("a reply from Russell after arrival rules it out",
      ack_sweep.thread_verdict({"messages": [mine(OLD + timedelta(hours=3))]}, clock, None), "Russell already answered")
check("a staged draft from Russell is not a reply",
      ack_sweep.thread_verdict({"messages": [mine(OLD + timedelta(hours=3), draft=True)]}, clock, None), None)
check("a reply from before the message arrived doesn't count",
      ack_sweep.thread_verdict({"messages": [mine(OLD - timedelta(days=2))]}, clock, None), None)
sent_entry = {"status": "sent", "at": (OLD - timedelta(days=3)).astimezone(timezone.utc).isoformat()}
check("a ledger entry blocks the conversation",
      ack_sweep.thread_verdict({"messages": [mine(OLD - timedelta(days=3))]}, clock, sent_entry),
      "already in the ack ledger (sent)")
check("a real reply after the ledger entry supersedes it, so a new wait can be acked",
      ack_sweep.thread_verdict({"messages": [mine(OLD - timedelta(days=3)), mine(OLD - timedelta(days=1))]},
                               clock, sent_entry), None)
check("a skipped entry stays skipped with no reply since",
      ack_sweep.thread_verdict(empty, clock, {"status": "skipped", "at": sent_entry["at"]}),
      "already in the ack ledger (skipped)")


def theirs(dt, reacted=False):
    return {"fromMe": False, "sent": dt.astimezone(timezone.utc).isoformat(), "isDraft": False, "reactedByMe": reacted}


QUESTION = OLD - timedelta(hours=1)
SAM = OLD - timedelta(minutes=30)
span_item = item("s", "c-s", OLD, fromId="U-PAT", unread=[
    {"received": QUESTION.isoformat(), "fromId": "U-PAT"}, {"received": SAM.isoformat(), "fromId": "U-SAM"},
    {"received": OLD.isoformat(), "fromId": "U-PAT"}])
waiting = ack_sweep.waited_on(span_item)
check("the messages waited on are the person's own in the span, not another poster's",
      sorted(waiting), [QUESTION, OLD, OLD])
check("Russell's reaction on the waiting message rules it out",
      ack_sweep.thread_verdict({"messages": [theirs(OLD, reacted=True)]}, clock, None, waiting=waiting),
      "Russell already answered")
check("a reaction on the person's earlier message leaves the newer ask unanswered",
      ack_sweep.thread_verdict({"messages": [theirs(QUESTION, reacted=True), theirs(OLD)]}, clock, None,
                               waiting=waiting), None)
check("a reaction on a message from before the span doesn't count",
      ack_sweep.thread_verdict({"messages": [theirs(OLD - timedelta(days=2), reacted=True), theirs(OLD)]}, clock, None,
                               waiting=waiting), None)
check("nor one on another poster's message in the span",
      ack_sweep.thread_verdict({"messages": [theirs(SAM, reacted=True), theirs(OLD)]}, clock - timedelta(hours=1),
                               None, waiting=waiting), None)
check("nor one on another person's later message in the channel",
      ack_sweep.thread_verdict({"messages": [theirs(OLD), theirs(OLD + timedelta(hours=1), reacted=True)]}, clock,
                               None, waiting=waiting), None)
check("a reaction counts only on someone else's message, not on Russell's own",
      ack_sweep.thread_verdict({"messages": [dict(mine(OLD - timedelta(days=1)), reactedByMe=True), theirs(OLD)]},
                               clock, None, waiting=waiting), None)
check("someone else's message with no reaction of his leaves it eligible",
      ack_sweep.thread_verdict({"messages": [theirs(OLD)]}, clock, None, waiting=waiting), None)
check("List-Unsubscribe rules a direct sender out",
      ack_sweep.thread_verdict({"messages": [], "listUnsubscribe": True}, clock, None), "bulk mail (List-Unsubscribe)")
check("List-Unsubscribe on a relay notification (LinkedIn) doesn't",
      ack_sweep.thread_verdict({"messages": [], "listUnsubscribe": True}, clock, None, relay=True), None)


# --- the poller-side sweep --------------------------------------------------------------------------------
print("\nsweep")


def runtime(ledger=None):
    rt = tempfile.mkdtemp(prefix="acksweep-")
    with open(os.path.join(rt, "seen.json"), "w", encoding="utf-8") as f:
        json.dump({"demo": {}, "_acks": ledger or {}}, f)
    return rt


demo = Demo()
rt = runtime()
held = [item("old", "c-old", OLD), item("fresh", "c-fresh", NEW)]
due = ack_sweep.sweep(held, {"demo": demo}, rt, set(), now=NOW)
check("only the item past 48 business hours is due", [d["itemId"] for d in due], ["old"])
check("the thread is read only for the item past the threshold", demo.thread_calls, ["old"])
with open(os.path.join(rt, ack_sweep.DUE_FILE), encoding="utf-8") as f:
    written = json.load(f)
check("the due list is written to the runtime dir", [d["key"] for d in written["due"]], ["demo|c-old"])
check("the entry carries the link, wait, and send path",
      (written["due"][0]["link"], written["due"][0]["businessHours"] >= 48, written["due"][0]["sendPath"]),
      ("https://x/c-old", True, "api"))

demo = Demo()
rt = runtime()
due = ack_sweep.sweep([item("old", "c-old", OLD, corr="pat@example.com")], {"demo": demo}, rt,
                      {"pat@example.com": "Reply to Pat"}, now=NOW)
check("an item whose person has a session open gets no ack", due, [])
due = ack_sweep.sweep([item("old", "c-old", OLD)], {"demo": Demo()}, runtime(), {"demo|c-old": "Capture Rate next wave"},
                      now=NOW)
check("nor one whose conversation a handoff session holds", due, [])

demo = Demo()
rt = runtime()
due = ack_sweep.sweep([item("u", "unreadable", OLD)], {"demo": demo}, rt, set(), now=NOW)
check("an unreadable thread is skipped, not acked on a guess", due, [])

demo = Demo()
rt = runtime({"demo|c-old": {"status": "sent", "at": OLD.astimezone(timezone.utc).isoformat()}})
due = ack_sweep.sweep([item("old", "c-old", OLD)], {"demo": demo}, rt, set(), now=NOW)
check("an already-acked conversation isn't proposed again", due, [])

demo = Demo()
rt = runtime()
demo.threads["c-replied"] = {"messages": [mine(OLD + timedelta(hours=1))], "hasDraft": False,
                             "listUnsubscribe": False, "link": ""}
due = ack_sweep.sweep([item("r", "c-replied", OLD)], {"demo": demo}, rt, set(), now=NOW)
check("a conversation Russell answered from his phone isn't proposed", due, [])

demo = Demo()
rt = runtime()
demo.threads["c-thumbs"] = {"messages": [theirs(OLD, reacted=True)], "hasDraft": False, "listUnsubscribe": False,
                            "link": ""}
due = ack_sweep.sweep([item("t", "c-thumbs", OLD)], {"demo": demo}, rt, set(), now=NOW)
check("a conversation Russell answered with a reaction isn't proposed", due, [])
ack_sweep.sweep([item("t", "c-thumbs", OLD)], {"demo": demo}, rt, set(), now=NOW)
check("and is remembered as answered, so the next sweep doesn't read its thread again", demo.thread_calls, ["t"])

demo = Demo()
rt = runtime()
held = [item("p1", "c-a", OLD, corr="pat@example.com"),
        item("p2", "c-b", OLD + timedelta(hours=2), corr="pat@example.com")]
due = ack_sweep.sweep(held, {"demo": demo}, rt, set(), now=NOW)
check("one ack per person, on their most recent waiting thread", [d["itemId"] for d in due], ["p2"])
check("their other waiting thread rides along as covered", [c["key"] for c in due[0]["covers"]], ["demo|c-a"])

demo = Demo()
rt = runtime()
held = [item("m1", "c-same", OLD), item("m2", "c-same", OLD + timedelta(days=1), corr="m1@example.com")]
due = ack_sweep.sweep(held, {"demo": demo}, rt, set(), now=NOW)
check("two waiting messages in one conversation make one entry", len(due), 1)
check("it replies to the newest and clocks from the newest",
      (due[0]["itemId"], due[0]["clockStart"]), ("m2", (OLD + timedelta(days=1)).astimezone(timezone.utc).isoformat()))

demo = Demo()
rt = runtime()
held = [item("e1", "c-cc", OLD), item("e2", "c-cc", NEW, corr="other@example.com")]
due = ack_sweep.sweep(held, {"demo": demo}, rt, set(), now=NOW)
check("a newer reply-all from another recipient restarts an email thread's wait", due, [])

# A Slack group DM, Wed 2026-10-28 to Sun 11-01: two status updates from the sender, another
# participant's reply, a "done today", then the actual ask on Sunday. Russell never wrote in that span.
group_span = [{"received": t} for t in ("2026-10-28T17:06:14Z", "2026-10-28T17:06:58Z", "2026-10-29T12:30:00Z",
                                        "2026-10-29T14:39:49Z", "2026-11-01T13:06:58Z")]
group = item("mpim", "c-mpim", datetime(2026, 11, 1, 13, 6, 58, tzinfo=timezone.utc), corr="slack|sender",
             unread=group_span)
check("a group DM clocks from the span's newest message, the Sunday ask",
      ack_sweep.wait_started(group), datetime(2026, 11, 1, 13, 6, 58, tzinfo=timezone.utc))
due = ack_sweep.sweep([group], {"demo": Demo()}, runtime(), set(), now=local(2026, 11, 2, 15))
check("so it is not due the Monday after, though the span began the Wednesday before", due, [])
due = ack_sweep.sweep([group], {"demo": Demo()}, runtime(), set(), now=local(2026, 11, 4, 8))
check("it comes due 48 business hours after that ask (Wednesday morning)", [d["itemId"] for d in due], ["mpim"])


def theirs(dt):
    return {"fromMe": False, "sent": dt.astimezone(timezone.utc).isoformat(), "isDraft": False}


# A chaser ("Russell, any update?") on Tuesday afternoon, two business days after the real ask.
chase = item("chase", "c-chase", NEW, _chaser=True)
chase_thread = {"messages": [theirs(OLD), theirs(NEW - timedelta(minutes=1))], "hasDraft": False,
                "listUnsubscribe": False, "link": ""}
check("a chaser steps the clock back to the message before it",
      ack_sweep.wait_clock(chase, chase_thread), OLD.astimezone(timezone.utc))
check("a message that moves things forward keeps its own time",
      ack_sweep.wait_clock(dict(chase, _chaser=False), chase_thread), received_dt(chase))
check("a chaser with nothing before it keeps its own time",
      ack_sweep.wait_clock(chase, {"messages": []}), received_dt(chase))

demo = Demo()
demo.threads["c-chase"] = chase_thread
due = ack_sweep.sweep([chase], {"demo": demo}, runtime(), set(), now=NOW)
check("so a chaser doesn't restart the wait: the conversation is still due from the real ask",
      [(d["itemId"], d["clockStart"]) for d in due], [("chase", OLD.astimezone(timezone.utc).isoformat())])

demo = Demo()
demo.threads["c-chase"] = dict(chase_thread, messages=[theirs(OLD), mine(OLD + timedelta(hours=2)),
                                                       theirs(NEW - timedelta(minutes=1))])
due = ack_sweep.sweep([chase], {"demo": demo}, runtime(), set(), now=NOW)
check("a chaser pressing on a conversation Russell already answered gets no ack", due, [])

demo = Demo()
due = ack_sweep.sweep([dict(chase, _chaser=False)], {"demo": demo}, runtime(), set(), now=NOW)
check("an under-threshold message that isn't a chaser never reads the thread", (due, demo.thread_calls), ([], []))

demo = Demo()
rt = runtime()
due = ack_sweep.sweep([item("li", "c-li", OLD, corr="relay|linkedin|sam rivera", fromAddress="messages-noreply@linkedin.com")],
                      {"demo": demo}, rt, set(), now=NOW)
check("a relayed person's message is due and sent by hand", [d["sendPath"] for d in due], ["by-hand"])

rt = runtime()
ack_sweep.sweep([item("old", "c-old", OLD)], {"demo": Demo()}, rt, set(), now=NOW, dry_run=True)
check("a dry run writes no due list", os.path.exists(os.path.join(rt, ack_sweep.DUE_FILE)), False)

out_of_scope = ProviderBase()
out_of_scope.name = "trello"
rt = runtime()
due = ack_sweep.sweep([{"_id": "card", "_source": "trello", "_bucket": "needs-you", "_sender": "person",
                        "received": OLD.isoformat()}], {"trello": out_of_scope}, rt, set(), now=NOW)
check("a source with no conversation (Trello) is out of scope", due, [])


# --- the reserved seen.json key --------------------------------------------------------------------------
print("\nreserved seen.json key")
rt = runtime({"demo|c": {"status": "sent", "at": "x"}})
check("the ledger reads back from seen.json", load_ack_ledger(rt), {"demo|c": {"status": "sent", "at": "x"}})
check("load_seen never returns the ledger as a source", load_seen(rt, "_acks"), {})
check("a real source still reads normally", load_seen(rt, "demo"), {})
with open(os.path.join(rt, "seen.json"), "w", encoding="utf-8") as f:
    f.write("{ corrupt")
check("a corrupt seen.json reads as an empty ledger", load_ack_ledger(rt), {})


# --- the review's re-check, send, skip, and hand-done ----------------------------------------------------
print("\nreview")
sent_outcomes = []


def fake_outcome(*args):
    if "--sent-file" in args:
        with open(args[args.index("--sent-file") + 1], encoding="utf-8") as f:
            args += (f.read(),)
    sent_outcomes.append(args)
    return "recorded"


ack_sweep.record_outcome = fake_outcome


def review_for(due_entries, listing, opened=None):
    rt = runtime()
    with open(os.path.join(rt, ack_sweep.DUE_FILE), "w", encoding="utf-8") as f:
        json.dump({"due": due_entries}, f)
    demo = Demo()
    demo.listing = listing
    r = object.__new__(ack_sweep.Review)
    r.runtime_dir, r.providers, r._listings, r._open, r._dispatched = rt, {"demo": demo}, {}, dict(opened or {}), None
    return r, demo


def capture(rt, it, ts=None):
    """Write a dispatched item's captured record the way the poller does: the adapter's fixed fields (`ts`, the
    capture time, defaults to just after the item arrived) plus the `ackItem` the poller stamps at dispatch."""
    os.makedirs(os.path.join(rt, "items"), exist_ok=True)
    path = os.path.join(rt, "items", f"{it['_id']}.json")
    ts = ts or received_dt(it) + timedelta(hours=1)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"id": it["_id"], "source": it["_source"], "triage": "needs-you", "ts": ts.isoformat(),
                   "ackItem": it}, f)
    return path


def due_entry(it, covers=()):
    return {"key": f"demo|{it['conv']}", "source": "demo", "itemId": it["_id"], "from": it["from"],
            "subject": it["subject"], "correspondent": it["corr"], "clockStart": received_dt(it).isoformat(),
            "businessHours": 72.0, "link": "", "hasDraft": False, "sendPath": "api", "item": it,
            "covers": list(covers)}


waiting = item("w", "c-w", OLD)
r, demo = review_for([due_entry(waiting)], [waiting])
current, reason, _ = r.recheck(r.entry("demo|c-w"))
check("a still-waiting item re-checks as eligible", (current and current["_id"], reason), ("w", None))

r, demo = review_for([due_entry(waiting)], [])
check("an item gone from the source is dropped", r.recheck(r.entry("demo|c-w"))[1],
      "no longer waiting (handled, or read)")

r, demo = review_for([due_entry(waiting)], [waiting], opened={"w@example.com": "Reply to W"})
check("an item whose person now has a session open is dropped", r.recheck(r.entry("demo|c-w"))[1],
      "a session holds it now ('Reply to W')")

r, demo = review_for([due_entry(waiting)], [waiting])
demo.threads["c-w"] = {"messages": [mine(NOW - timedelta(minutes=10))], "listUnsubscribe": False}
check("a reply Russell sent while reading drops the ack", r.recheck(r.entry("demo|c-w"))[1], "Russell already answered")

newer = item("w2", "c-w", datetime.now(timezone.utc) - timedelta(hours=1), corr="w@example.com")
r, demo = review_for([due_entry(waiting)], [waiting, newer])
check("a newer message with no pending entry hasn't been judged, so the re-check drops the ack",
      r.recheck(r.entry("demo|c-w"))[1], "a newer message isn't on the pending list (not judged yet, or held out this cycle)")
pending.put(r.runtime_dir, newer)
check("a message that arrived after the sweep restarts the wait, so the re-check drops the ack",
      r.recheck(r.entry("demo|c-w"))[1].startswith("a newer message restarted the wait"), True)

print("\ndaily sweep")


def bare(iid, conv, received):
    """An enumerated item as the source lists it: no verdict fields until the sweep reads its pending entry."""
    it = item(iid, conv, received)
    for k in ("_bucket", "_sender", "_id", "_source"):
        it.pop(k)
    return it


r, demo = review_for([], [bare("judged", "c-j", OLD), bare("unjudged", "c-u", OLD), bare("done", "c-d", OLD),
                          bare("bot", "c-b", OLD), bare("flagged", "c-f", OLD), bare("legacy", "c-l", OLD)])
for held in (item("judged", "c-j", OLD), item("done", "c-d", OLD), item("bot", "c-b", OLD, _sender="automated"),
             item("flagged", "c-f", OLD, _screen={"flagged": True, "reason": "injection"}),
             {k: v for k, v in item("legacy", "c-l", OLD).items() if k != "_sender"}):
    pending.put(r.runtime_dir, held)
with open(os.path.join(r.runtime_dir, "seen.json"), "w", encoding="utf-8") as f:
    json.dump({"demo": {"done": {"triage": "needs-you"}}}, f)
due = ack_sweep.daily_sweep(r, now=NOW)
check("the daily sweep acks only the held, still-waiting person's item, judged days before it came due",
      [d["itemId"] for d in due], ["judged"])
check("it writes the due list", [d["itemId"] for d in ack_sweep.load_due(r.runtime_dir)], ["judged"])

r, demo = review_for([], [bare("judged", "c-j", OLD)])
r._open = None
r.open_holders = lambda: None
check("a failed open-worker scan finds nothing due", ack_sweep.daily_sweep(r, now=NOW), [])


# --- items a worker already took ----------------------------------------------------------------------------
# Justin's case: a worker took the item, recorded it seen and archived it, then handed the reply to another
# session that sat on a draft for days. Nothing is in the listing or on the pending list any more.
print("\ndispatched items")
r, demo = review_for([], [])
capture(r.runtime_dir, item("taken", "c-taken", OLD, _kind="reply"), ts=datetime.now(timezone.utc))
due = ack_sweep.daily_sweep(r, now=NOW)
check("a dispatched item past 48 business hours whose worker has closed, with no reply from Russell, surfaces",
      [d["itemId"] for d in due], ["taken"])

r, demo = review_for([], [])
capture(r.runtime_dir, item("answered", "c-answered", OLD, _kind="reply"))
demo.threads["c-answered"] = {"messages": [mine(OLD + timedelta(hours=5))], "hasDraft": False,
                              "listUnsubscribe": False, "link": ""}
check("a dispatched item Russell replied to drops out", ack_sweep.daily_sweep(r, now=NOW), [])
r._dispatched = None
ack_sweep.daily_sweep(r, now=NOW)
check("and its thread isn't read again for the same wait", demo.thread_calls, ["answered"])

r, demo = review_for([], [], opened={"demo|c-parked": "Capture Rate next wave"})
capture(r.runtime_dir, item("parked", "c-parked", OLD, _kind="work-then-reply"))
due = ack_sweep.daily_sweep(r, now=NOW)
check("a dispatched item past the threshold whose session is still open waits for that session", due, [])

r, demo = review_for([], [])
capture(r.runtime_dir, item("chore", "c-chore", OLD, _kind="work"))
capture(r.runtime_dir, item("stale", "c-stale", OLD - timedelta(days=30), _kind="reply"))
os.makedirs(os.path.join(r.runtime_dir, "items"), exist_ok=True)
with open(os.path.join(r.runtime_dir, "items", "legacy.json"), "w", encoding="utf-8") as f:
    json.dump({"id": "legacy", "source": "demo", "triage": "needs-you", "kind": "reply"}, f)
refiled = capture(r.runtime_dir, item("refiled", "c-refiled", OLD, _kind="reply"))
with open(refiled, encoding="utf-8") as f:
    rec = json.load(f)
with open(refiled, "w", encoding="utf-8") as f:
    json.dump(dict(rec, triage="fyi"), f)
check("a work item, one captured outside the lookback, one captured before the stamp, and one its worker "
      "re-filed as needing no reply are not watched",
      ack_sweep.daily_sweep(r, now=NOW), [])

held_copy = item("both", "c-both", OLD, _kind="reply")
r, demo = review_for([], [bare("both", "c-both", OLD)])
pending.put(r.runtime_dir, held_copy)
capture(r.runtime_dir, held_copy)
check("an item both captured and still pending counts once", [d["itemId"] for d in ack_sweep.daily_sweep(r, now=NOW)],
      ["both"])

taken = item("taken", "c-taken", OLD, _kind="reply", _dispatched=True)
r, demo = review_for([due_entry(taken)], [])
capture(r.runtime_dir, item("taken", "c-taken", OLD, _kind="reply"), ts=datetime.now(timezone.utc))
current, reason, _ = r.recheck(r.entry("demo|c-taken"))
check("the review re-checks a dispatched item from its captured record", (current and current["_id"], reason),
      ("taken", None))
BODY = os.path.join(tempfile.mkdtemp(), "ack.md")
with open(BODY, "w", encoding="utf-8") as f:
    f.write("Thanks, Justin - I'll take a look.\n")
with contextlib.redirect_stdout(io.StringIO()):
    ack_sweep.cmd_send(r, "demo|c-taken", "D-taken", BODY)
check("and sends its staged draft into the live thread", demo.sent, [("taken", "D-taken")])
r, demo = review_for([due_entry(taken)], [], opened={"demo|c-taken": "Capture Rate next wave"})
capture(r.runtime_dir, item("taken", "c-taken", OLD, _kind="reply"), ts=datetime.now(timezone.utc))
try:
    with contextlib.redirect_stdout(io.StringIO()):
        ack_sweep.cmd_send(r, "demo|c-taken", "D-taken", BODY)
    code = 0
except SystemExit as e:
    code = e.code
check("send refuses a conversation a session now holds", (code, demo.sent), (3, []))

r, demo = review_for([], [])
capture(r.runtime_dir, item("moved", "c-moved", OLD, _kind="reply"))
demo.threads["c-moved"] = {"messages": [theirs(OLD), mine(OLD + timedelta(hours=2)), theirs(OLD + timedelta(hours=3))],
                           "hasDraft": False, "listUnsubscribe": False, "link": ""}
check("a 'thanks' after Russell's reply doesn't reopen a conversation he answered", ack_sweep.daily_sweep(r, now=NOW), [])

r, demo = review_for([], [])
slack_rec = capture(r.runtime_dir, item("dm", "c-dm", OLD, _kind="reply"))
with open(slack_rec, encoding="utf-8") as f:
    rec = json.load(f)
with open(slack_rec, "w", encoding="utf-8") as f:
    json.dump(dict(rec, ts="1761690000.000100", ts_captured=rec["ts"]), f)
check("a Slack record, whose ts is the message's own, is held to its capture time instead",
      [d["itemId"] for d in ack_sweep.daily_sweep(r, now=NOW)], ["dm"])

r, demo = review_for([], [])
capture(r.runtime_dir, item("dark", "c-dark", OLD, _kind="reply"))


def dark(limit):
    raise ack_sweep.ProviderError("listing down")


demo.enumerate = dark
check("a source whose listing failed contributes no dispatched items", ack_sweep.daily_sweep(r, now=NOW), [])
r, demo = review_for([due_entry(taken)], [])
capture(r.runtime_dir, item("taken", "c-taken", OLD, _kind="reply"), ts=datetime.now(timezone.utc))
demo.threads["c-taken"] = {"messages": [mine(NOW - timedelta(minutes=5))], "listUnsubscribe": False}
check("a dispatched item Russell answered after the sweep drops at re-check", r.recheck(r.entry("demo|c-taken"))[1],
      "Russell already answered")

r, demo = review_for([due_entry(waiting), due_entry(item("gone", "c-gone", OLD))], [waiting])
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    ack_sweep.cmd_prepare(r)
rows = json.loads(buf.getvalue())
check("prepare marks the waiting entry ready and the vanished one dropped",
      [(row["key"], row["status"]) for row in rows], [("demo|c-w", "ready"), ("demo|c-gone", "dropped")])
check("a ready row carries what the person said", rows[0]["message"], "text of w")
check("and where a staged reply goes", rows[0]["replyTo"], {"message-id": "w"})

spec = importlib.util.spec_from_file_location(
    "slack_adapter", os.path.join(PLUGIN_ROOT, "skills", "drainer", "providers", "slack-adapter.py"))
slack_adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(slack_adapter)
slack = object.__new__(slack_adapter.Provider)
check("a Slack DM reply posts top-level", slack.reply_target({"channel": "D1", "ts": "1.0", "channelType": "im"}),
      {"channel": "D1"})
check("a Slack channel reply goes in the message's thread",
      slack.reply_target({"channel": "C1", "ts": "1.0", "channelType": "channel"}), {"channel": "C1", "thread-ts": "1.0"})


class Ran:
    def __init__(self, code, out):
        self.returncode, self.stdout, self.stderr = code, json.dumps(out), "boom"


slack.slackjs, slack_calls = "slack.js", []


def slack_runs(code, out):
    slack_adapter.run_node = lambda cmd: slack_calls.append(cmd) or Ran(code, out)


slack_runs(3, {"status": "sent", "draftDeleted": True, "text": "Thanks!", "channel": "D1", "ts": "2.0"})
ref = slack.send_reply({"channel": "D1", "ts": "1.0", "channelType": "im"}, "Dr1")
check("a Slack ack sends its staged draft, keeping the conversation unread",
      slack_calls[-1][1:], ["--send-draft=Dr1", "--keep-unread", "--json", "--channel=D1"])
check("a post whose read cursor couldn't be put back is sent, with a warning",
      (ref["text"], "read cursor" in ref.get("warning", "")), ("Thanks!", True))
slack_runs(2, {"status": "gone", "draftId": "Dr1"})
try:
    slack.send_reply({"channel": "D1", "ts": "1.0", "channelType": "im"}, "Dr1")
    raised = False
except ProviderError as e:
    raised = "gone" in str(e)
check("a draft no longer there is a failed send naming why", raised, True)

slack_adapter.run_node = lambda cmd: Ran(0, [
    {"isMe": False, "received": "2026-12-15T14:46:00Z", "reactions": [{"name": "+1", "mine": True}]},
    {"isMe": False, "received": "2026-12-15T14:47:00Z", "reactions": [{"name": "eyes", "mine": False}]},
    {"isMe": True, "received": "2026-12-14T10:00:00Z"},
] if "--history" in cmd else {} if "--show" in cmd else [])
check("the Slack thread read marks each message Russell reacted to",
      [m["reactedByMe"] for m in slack.thread_state({"channel": "D1", "ts": "1.0", "channelType": "im"})["messages"]],
      [True, False, False])

body_dir = tempfile.mkdtemp()
body = os.path.join(body_dir, "ack.md")
with open(body, "w", encoding="utf-8") as f:
    f.write("Thanks for sending this - I'll take a look.\n")

covered = item("w0", "c-w0", OLD)
r, demo = review_for([due_entry(waiting, covers=[{"key": "demo|c-w0", "itemId": "w0", "subject": "x"}])], [waiting])
with contextlib.redirect_stdout(io.StringIO()):
    ack_sweep.cmd_send(r, "demo|c-w", "D1", body)
ledger = load_ack_ledger(r.runtime_dir)
check("send sends the staged draft by its id", demo.sent, [("w", "D1")])
check("the ledger records the sent ack with its reference and text",
      (ledger["demo|c-w"]["status"], ledger["demo|c-w"]["ref"], ledger["demo|c-w"]["text"]),
      ("sent", {"draftId": "D1"}, "Thanks for sending this - I'll take a look."))
check("the person's other waiting thread is written as covered", ledger["demo|c-w0"]["status"], "covered")
check("the item itself is left alone (not cleared, not recorded seen)",
      (demo.cleared, load_seen(r.runtime_dir, "demo")), ([], {}))
check("the outcome compares the staged body with the text that went out",
      (sent_outcomes[-1][:2], sent_outcomes[-1][-1]), (("--body-file", body), "Thanks for sending this - I'll take a look."))

r, demo = review_for([due_entry(waiting)], [waiting])
demo.draft_text = "Thanks so much for this - I'll dig in this week."
with contextlib.redirect_stdout(io.StringIO()):
    ack_sweep.cmd_send(r, "demo|c-w", "D1", body)
check("a draft Russell edited is recorded as he sent it, so a worker still knows his ack",
      (load_ack_ledger(r.runtime_dir)["demo|c-w"]["text"], sent_outcomes[-1][-1]),
      ("Thanks so much for this - I'll dig in this week.",) * 2)

r, demo = review_for([due_entry(waiting)], [waiting])
demo.draft_text = ('<div dir="ltr">Thanks - I\'ll take a look.</div><br><div class="gmail_quote">'
                   '<div dir="ltr" class="gmail_attr">On Mon, Dec 7, 2026 at 9:00 AM Dana &lt;d@x.test&gt; wrote:<br></div>'
                   '<blockquote class="gmail_quote">the deck</blockquote></div>')
with contextlib.redirect_stdout(io.StringIO()):
    ack_sweep.cmd_send(r, "demo|c-w", "D1", body)
check("an email's ledger text is the ack alone, without markup or the quoted original",
      load_ack_ledger(r.runtime_dir)["demo|c-w"]["text"], "Thanks - I'll take a look.")

r, demo = review_for([due_entry(waiting)], [waiting])
with contextlib.redirect_stdout(io.StringIO()):
    ack_sweep.cmd_send(r, "demo|c-w", "D1", body, handles=True)
check("a reply that handles the item clears it", demo.cleared, ["w"])
check("and records it seen so it never dispatches", "w" in load_seen(r.runtime_dir, "demo"), True)
check("and never reaches the ledger", load_ack_ledger(r.runtime_dir), {})

r, demo = review_for([due_entry(waiting)], [waiting])
demo.send_error = "draft D1 is gone"
buf = io.StringIO()
try:
    with contextlib.redirect_stdout(buf):
        ack_sweep.cmd_send(r, "demo|c-w", "D1", body)
    code = 0
except SystemExit as e:
    code = e.code
check("a draft that can't be sent exits 3 with the reason and writes no ledger",
      (code, json.loads(buf.getvalue())["reason"], load_ack_ledger(r.runtime_dir)), (3, "draft D1 is gone", {}))

r, demo = review_for([due_entry(waiting)], [])
try:
    with contextlib.redirect_stdout(io.StringIO()):
        ack_sweep.cmd_send(r, "demo|c-w", "D1", body)
    code = 0
except SystemExit as e:
    code = e.code
check("the pre-send re-check stops a send for an item no longer waiting", (code, demo.sent), (3, []))

r, demo = review_for([dict(due_entry(waiting), sendPath="by-hand")], [waiting])
try:
    ack_sweep.cmd_send(r, "demo|c-w", "D1", body)
    refused = False
except SystemExit:
    refused = True
check("a by-hand entry has no programmatic send", (refused, demo.sent), (True, []))
ack_sweep.cmd_hand_done(r, "demo|c-w")
check("hand-done records it sent by hand", load_ack_ledger(r.runtime_dir)["demo|c-w"]["ref"], {"byHand": True})

r, demo = review_for([due_entry(waiting)], [waiting])
ack_sweep.cmd_hand_done(r, "demo|c-w", body)
check("hand-done with the sent text records it, so a worker can tell the ack from a real reply",
      load_ack_ledger(r.runtime_dir)["demo|c-w"]["text"], "Thanks for sending this - I'll take a look.")

r, demo = review_for([due_entry(waiting)], [waiting])
ack_sweep.cmd_skip(r, "demo|c-w", body)
check("skip writes a skipped ledger entry", load_ack_ledger(r.runtime_dir)["demo|c-w"]["status"], "skipped")
check("and records the draft as discarded and moot", ("--moot" in sent_outcomes[-1], "--discarded" in sent_outcomes[-1]),
      (True, True))

check("a draft read's body is what follows its header block",
      draft_body("*** DRAFT - NOT SENT ***\r\nSubject: Re: x\r\nTo: a@b\r\n\r\n<p>Thanks</p>\n\nmore"),
      "<p>Thanks</p>\n\nmore")


# --- a forwarded copy is answered from the mailbox it was forwarded from -----------------------------------
print("\nforwarded copies")


class Origin(Demo):
    """The mailbox that auto-forwarded a copy to the demo source (ISC Gmail, forwarding to Outlook)."""
    name = "origin"

    def __init__(self, held=None):
        super().__init__()
        self.held, self.lookups = held or {}, []

    def find_message(self, message_id):
        self.lookups.append(message_id)
        return self.held.get(message_id)


ack_sweep.SOURCES.add("origin")
KING_ID = "<king@example.cn>"
fwd = item("fwd", "c-fwd", OLD)
original = {"_id": "orig", "conv": "c-orig", "id": KING_ID}


def forwarded_demo():
    demo = Demo()
    demo.threads["c-fwd"] = {"messages": [], "hasDraft": False, "listUnsubscribe": False, "link": "https://x/c-fwd",
                             "forwarded": True, "rfc822MessageId": KING_ID}
    return demo


origin = Origin({KING_ID: original})
due = ack_sweep.sweep([fwd], {"demo": forwarded_demo(), "origin": origin}, runtime(), set(), now=NOW)
check("a forwarded copy is looked up in the other mailbox by its Message-ID", origin.lookups, [KING_ID])
check("and its due entry links to the original's thread", [d["link"] for d in due], ["https://x/c-orig"])

origin = Origin({KING_ID: original})
origin.threads["c-orig"] = {"messages": [mine(OLD + timedelta(hours=1))], "hasDraft": False,
                            "listUnsubscribe": False, "link": ""}
due = ack_sweep.sweep([fwd], {"demo": forwarded_demo(), "origin": origin}, runtime(), set(), now=NOW)
check("a reply Russell sent from the original mailbox counts as an answer", due, [])

due = ack_sweep.sweep([fwd], {"demo": forwarded_demo(), "origin": Origin()}, runtime(), set(), now=NOW)
check("a copy forwarded from a mailbox no loaded source holds is answered here",
      [(d["itemId"], d["link"]) for d in due], [("fwd", "https://x/c-fwd")])


class Failing(Origin):
    def find_message(self, message_id):
        raise ack_sweep.ProviderError("token expired")


due = ack_sweep.sweep([fwd], {"demo": forwarded_demo(), "bad": Failing(), "origin": Origin({KING_ID: original})},
                      runtime(), set(), now=NOW)
check("one mailbox's failed lookup doesn't stop another from finding the original", [d["link"] for d in due],
      ["https://x/c-orig"])
due = ack_sweep.sweep([fwd], {"demo": forwarded_demo(), "bad": Failing()}, runtime(), set(), now=NOW)
check("a forwarded copy whose lookup failed with no original found gets no ack", due, [])

origin = Origin({KING_ID: original})
ack_sweep.sweep([item("plain", "c-plain", OLD)], {"demo": Demo(), "origin": origin}, runtime(), set(), now=NOW)
check("a copy that wasn't forwarded never searches another mailbox", origin.lookups, [])

r, demo = review_for([due_entry(fwd)], [fwd])
demo.threads = forwarded_demo().threads
origin = Origin({KING_ID: original})
r.providers["origin"] = origin
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    ack_sweep.cmd_prepare(r)
row = json.loads(buf.getvalue())[0]
check("prepare names the mailbox the reply goes out from, and the original's message to reply to",
      (row["repliesFrom"], row["replyTo"]), ("origin", {"message-id": "orig"}))
with contextlib.redirect_stdout(io.StringIO()):
    ack_sweep.cmd_send(r, "demo|c-fwd", "D-orig", body)
check("the ack goes out from the original mailbox, not the forwarded copy's", (origin.sent, demo.sent),
      ([("orig", "D-orig")], []))
ledger = load_ack_ledger(r.runtime_dir)
check("the ledger records it under both copies' conversations",
      (ledger["demo|c-fwd"]["ref"], ledger["origin|c-orig"]["itemId"]), ({"draftId": "D-orig"}, "orig"))

r, demo = review_for([due_entry(fwd)], [fwd])
demo.threads = forwarded_demo().threads
r.providers["origin"] = Origin({KING_ID: original})
with contextlib.redirect_stdout(io.StringIO()):
    ack_sweep.cmd_hand_done(r, "demo|c-fwd", body)
ledger = load_ack_ledger(r.runtime_dir)
check("a forwarded copy Russell answered himself is recorded under both conversations",
      (ledger["demo|c-fwd"]["text"], ledger["origin|c-orig"]["text"]),
      ("Thanks for sending this - I'll take a look.",) * 2)

r, demo = review_for([due_entry(fwd)], [fwd])
demo.threads = forwarded_demo().threads
origin = Origin({KING_ID: original})
r.providers["origin"] = origin
with contextlib.redirect_stdout(io.StringIO()):
    ack_sweep.cmd_send(r, "demo|c-fwd", "D-orig", body, handles=True)
check("a reply that handles a forwarded copy clears both copies", (demo.cleared, origin.cleared), (["fwd"], ["orig"]))
check("and records both seen", ("fwd" in load_seen(r.runtime_dir, "demo"), "orig" in load_seen(r.runtime_dir, "origin")),
      (True, True))


# --- the worker's ledger lookup ----------------------------------------------------------------------------
print("\nworker lookup")
rt = runtime({"demo|c-w": {"status": "sent", "at": "t", "text": "Thanks"}})
check("a captured record finds its conversation's ack",
      ack_sweep.lookup(rt, {"demo": Demo()}, {"source": "demo", "conv": "c-w"}),
      {"key": "demo|c-w", "status": "sent", "at": "t", "text": "Thanks"})
check("a conversation with no ack finds nothing", ack_sweep.lookup(rt, {"demo": Demo()}, {"source": "demo", "conv": "c-z"}), None)


# --- the digest launcher starts the review only when something is due ------------------------------------
print("\ndigest launcher")
spec = importlib.util.spec_from_file_location("run_digest", os.path.join(SCRIPTS, "run-digest.py"))
digest = importlib.util.module_from_spec(spec)
spec.loader.exec_module(digest)
launches = []
digest.ensure_session = lambda name, **kw: launches.append(name) or ("bg-1", "bg-1")
rt = runtime()
check("nothing due: no review session",
      (digest.launch_ack_review(rt, "R", {"digest_model": "m"}, sweep=lambda repo: []), launches), (None, []))
check("something due launches the review",
      digest.launch_ack_review(rt, "R", {"digest_model": "m"}, sweep=lambda repo: [due_entry(waiting)]), "bg-1")
real_review = digest.ack_sweep.Review


def broken_review(repo):
    raise RuntimeError("listing blew up")


digest.ack_sweep.Review = broken_review
try:
    check("a failing sweep launches nothing and never raises",
          digest.launch_ack_review(rt, "R", {"digest_model": "m"}), None)
finally:
    digest.ack_sweep.Review = real_review
check("named for the session list", launches, ["Drainer ack review"])
with open(os.path.join(rt, "seeds", "ack-review.prompt.txt"), encoding="utf-8") as f:
    seed = f.read()
check("the seed points at the ack-review engine doc and the script", ("ack-review.md" in seed, "ack_sweep.py" in seed),
      (True, True))

print(f"\n{'FAILED: ' + ', '.join(failures) if failures else 'all checks passed'}")
sys.exit(1 if failures else 0)
