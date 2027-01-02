"""Test for scripts/trello_utils.py's cascade_unblock and sweep_unblock.

Run directly: python plugins/trello/tests/test_unblock.py
"""
import os
import sys

sys.stdout.reconfigure(encoding="utf-8")

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS_DIR = os.path.abspath(os.path.join(HERE, "..", "skills", "trello", "scripts"))
sys.path.insert(0, SCRIPTS_DIR)

import trello_utils  # noqa: E402

failures = []


def check(name, condition):
    print(f"  {'PASS' if condition else 'FAIL'}: {name}")
    if not condition:
        failures.append(name)


def card(shortlink, list_id="L-todo", closed=False, blocked_by=None):
    return {"id": f"id-{shortlink}", "shortLink": shortlink, "idList": list_id, "closed": closed,
            "desc": f"**Blocked-by:** {', '.join(blocked_by)}" if blocked_by else "",
            "labels": [{"id": "LB", "name": "⛔ Blocked"}] if blocked_by else []}


def fake_trello(cards, writes):
    """Board reads list open cards only, as Trello does; a single-card read finds archived ones too."""
    def request(method, path, session, params=None, body=None, upload=None):
        if method != "GET":
            writes.append((method, path))
            return None
        if path.endswith("/cards"):
            return [c for c in cards if not c["closed"]]
        if path.endswith("/lists"):
            return [{"id": "L-todo", "name": "To Do"}, {"id": "L-done", "name": "Finished"}]
        ref = path.removeprefix("/cards/")
        for c in cards:
            if ref in (c["id"], c["shortLink"]):
                return c
        raise OSError("404")
    return request


def freed(cards, finished="BlockerA"):
    """Return (sweep result, cascade result) for the same board."""
    trello_utils.trello_request = fake_trello(cards, [])
    return (trello_utils.sweep_unblock(["B1"], None),
            trello_utils.cascade_unblock("B1", finished, None))


waiting = card("Waiting1", blocked_by=["BlockerA", "BlockerB"])
both = (["id-Waiting1"], ["id-Waiting1"])
neither = ([], [])

check("archived blockers count as finished",
      freed([waiting, card("BlockerA", closed=True), card("BlockerB", list_id="L-done")]) == both)
check("cascade accepts the finished card by id",
      freed([waiting, card("BlockerA", closed=True), card("BlockerB", closed=True)], "id-BlockerA") == both)
check("an open blocker holds the card",
      freed([waiting, card("BlockerA", closed=True), card("BlockerB")]) == neither)
check("a blocker whose lookup fails holds the card",
      freed([waiting, card("BlockerA", closed=True)]) == neither)

writes = []
trello_utils.trello_request = fake_trello(
    [waiting, card("BlockerA", closed=True), card("BlockerB", closed=True)], writes)
check("a dry run names the card it would free and writes nothing",
      trello_utils.sweep_unblock(["B1"], None, dry_run=True) == ["id-Waiting1"] and writes == [])
check("a real run then writes", trello_utils.sweep_unblock(["B1"], None) == ["id-Waiting1"] and writes != [])

print()
if failures:
    print(f"Verification FAILED - {len(failures)} errors")
    sys.exit(1)
print("Verification passed ✅")
