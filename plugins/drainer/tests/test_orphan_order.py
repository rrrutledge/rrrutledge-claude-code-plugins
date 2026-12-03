"""Test for run-poller's order_needs: recent orphans dispatch ahead of every other source, older
orphans wait behind every other needs-you item, and each group runs most recently ended first; within a
priority band, a person owed a reply who has waited REPLY_AGING leads, longest-waiting first.

Run directly:
    python plugins/drainer/tests/test_orphan_order.py
"""
import importlib.util
import os
import sys
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.abspath(os.path.join(HERE, "..")), "skills", "drainer", "scripts")
sys.path.insert(0, SCRIPTS)  # run-poller imports its siblings by bare name
spec = importlib.util.spec_from_file_location("run_poller", os.path.join(SCRIPTS, "run-poller.py"))
poller = importlib.util.module_from_spec(spec)
spec.loader.exec_module(poller)
import provider_base  # noqa: E402

failures = []
NOW = datetime(2026, 11, 5, 3, 0, tzinfo=timezone.utc)


def check(name, got, want):
    if got == want:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}\n         got:  {got!r}\n         want: {want!r}")
        failures.append(name)


def days_ago(d):
    return (NOW - timedelta(days=d)).isoformat().replace("+00:00", "Z")


def orphan(name, received):
    return {"_id": name, "_source": "orphan-sessions", "received": received}


def mail(name, received):
    return {"_id": name, "_source": "gmail", "received": received}


items = [orphan("old-orphan", days_ago(20)), mail("mail-older", days_ago(3)),
         orphan("recent-orphan", days_ago(2)), orphan("newest-orphan", days_ago(0.1)),
         mail("mail-newer", days_ago(1)), orphan("older-orphan", days_ago(10)),
         orphan("undated-orphan", "")]

print("order_needs")
check("recent orphans, then other sources, then older orphans",
      [it["_id"] for it in poller.order_needs(items, now=NOW)],
      ["newest-orphan", "recent-orphan", "undated-orphan", "mail-newer", "mail-older",
       "older-orphan", "old-orphan"])
check("with no orphans, other sources keep their own order",
      [it["_id"] for it in poller.order_needs([mail("a", days_ago(5)), mail("b", days_ago(1))], now=NOW)],
      ["b", "a"])


def hours_ago(h):
    return (NOW - timedelta(hours=h)).isoformat()


def reply(name, received, pending_hours, kind="reply", sender="person"):
    return {"_id": name, "_source": "gmail", "received": received, "_kind": kind, "_sender": sender,
            "_pendingSince": hours_ago(pending_hours)}


print("order_needs: a person owed a reply who has waited REPLY_AGING leads the band")
# Replies owed to people that have waited REPLY_AGING lead newer mail and neutral cards.
card = {"_id": "neutral-card", "_source": "trello", "received": days_ago(0.05)}
items = [mail("newer-mail", days_ago(0.1)), card,
         reply("aged-reply", days_ago(0.5), 9), reply("fresh-reply", days_ago(0.02), 1)]
check("the aged reply beats a newer email and a neutral card; a fresh reply keeps its date place",
      [it["_id"] for it in poller.order_needs(items, now=NOW)],
      ["aged-reply", "fresh-reply", "neutral-card", "newer-mail"])
items = [reply("dec-2", days_ago(0.5), 9), reply("nov-5", days_ago(27), 27 * 24),
         reply("nov-13", days_ago(20), 20 * 24, kind="work-then-reply")]
check("aged replies run longest-waiting first, work-then-reply included",
      [it["_id"] for it in poller.order_needs(items, now=NOW)], ["nov-5", "nov-13", "dec-2"])
items = [mail("newer-mail", days_ago(0.1)), reply("flagged", days_ago(1), 30) | {"_screen": {"flag": True}}]
check("a screen-flagged item never takes the lead",
      [it["_id"] for it in poller.order_needs(items, now=NOW)], ["newer-mail", "flagged"])
items = [reply("bot", days_ago(3), 30, sender="automated"), mail("newer-mail", days_ago(0.1)),
         reply("work", days_ago(2), 30, kind="work"), reply("undated", days_ago(1), 0) | {"_pendingSince": None}]
check("a non-person, a work item and an undated entry keep newest-first",
      [it["_id"] for it in poller.order_needs(items, now=NOW)], ["newer-mail", "undated", "work", "bot"])
top = {"_id": "top-card", "_source": "trello", "received": days_ago(3),
       "_priority_band": provider_base.TOP_PRIORITY_BAND}
items = [reply("aged-reply", days_ago(0.5), 9), top, orphan("recent-orphan", days_ago(1))]
check("a recent orphan and a higher band still lead",
      [it["_id"] for it in poller.order_needs(items, now=NOW)], ["recent-orphan", "top-card", "aged-reply"])

print()
if failures:
    print(f"{len(failures)} check(s) FAILED: {failures}")
    sys.exit(1)
print("all checks passed")
