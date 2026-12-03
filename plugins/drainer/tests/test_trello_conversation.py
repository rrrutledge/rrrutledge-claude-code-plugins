"""Tests for providers/trello-adapter.py: every card is its own conversation, keyed on the card id, so two
cards on one board never route to each other's worker and a card that resurfaces goes to its own; and
capture's related-cards lookup.

No network or Trello credentials. Run directly:
    python plugins/drainer/tests/test_trello_conversation.py
"""
import importlib.util
import json
import os
import sys
import tempfile

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT = os.path.abspath(os.path.join(HERE, ".."))
ADAPTER = os.path.join(PLUGIN_ROOT, "skills", "drainer", "providers", "trello-adapter.py")
SCRIPTS = os.path.join(PLUGIN_ROOT, "skills", "drainer", "scripts")
POLLER = os.path.join(SCRIPTS, "run-poller.py")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

spec = importlib.util.spec_from_file_location("trello_adapter", ADAPTER)
adapter_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter_mod)

pspec = importlib.util.spec_from_file_location("run_poller", POLLER)
poller = importlib.util.module_from_spec(pspec)
pspec.loader.exec_module(poller)

failures = []


def check(name, condition, detail=""):
    status = "PASS" if condition else "FAIL"
    print(f"  {status}: {name}" + (f" - {detail}" if detail and not condition else ""))
    if not condition:
        failures.append(name)


def make_provider():
    p = adapter_mod.Provider.__new__(adapter_mod.Provider)
    p.name = "trello"
    p._fetch_comments = lambda card_id: "(none)"
    p._snapshots = {}
    p._utils = object()  # no trello_utils: capture's related-cards lookup reports it was skipped
    return p


def card_item(card_id, board="Job Search Outreach"):
    return {"cardId": card_id, "board": board, "name": f"card {card_id}", "contacts": [],
            "from": board, "list": "To Do"}


def test_each_card_is_its_own_conversation():
    print("test: each card is its own conversation, and no card is held by correspondent")
    p = make_provider()
    a, b = card_item("5f0000000000000000000001"), card_item("5f0000000000000000000002")
    check("two cards on one board -> two conversations", p.conversation_key(a) != p.conversation_key(b))
    check("the same card -> the same conversation every time", p.conversation_key(a) == p.conversation_key(dict(a)))
    check("no hold identity", poller.hold_identity(p, a) is None)


def test_resurfaced_card_routes_to_its_worker():
    print("test: a card that resurfaces while its worker is open goes to that worker")
    p = make_provider()
    key = p.conversation_key(card_item("5f0000000000000000000001"))
    route = poller.conversation_route(key, {key: ("w1", "live")}, set(), False)
    check("forwarded to the live worker", route == "forward", route)


def test_capture_writes_related_cards():
    print("test: capture writes the related-cards lookup, and a failed lookup says so")
    p = make_provider()
    row = {"name": "HEB - Same role", "list": "Abandoned", "url": "u/dup", "closed": True, "decided": True,
           "older": True, "why": "shares link id 251065"}
    sib = {"name": "HEB - Other role", "list": "Identified", "url": "u/sib", "closed": False, "decided": False,
           "older": False, "why": "same name head"}
    snapshots = []

    class Utils:
        @staticmethod
        def get_board_snapshot(board_id, session):
            snapshots.append(board_id)
            return {}, []

        @staticmethod
        def find_related_cards(card, snapshot):
            return [row], [sib] * 12

    p._utils, p._session, p._snapshots = Utils, ("k", "t"), {}
    it = dict(card_item("5f0000000000000000000001"), boardId="B1")
    with tempfile.TemporaryDirectory() as rt:
        with open(json.load(open(p.capture(it, "trello-x-000001-nodue", rt), encoding="utf-8"))["bodyFile"],
                  encoding="utf-8") as f:
            body = f.read()
    check("the section is present", "## Related cards on this board" in body)
    check("the same-item card shows its list, state, age, and reason",
          "- [HEB - Same role](u/dup) - Abandoned, archived - decided, older than this card - shares link id 251065"
          in body, body)
    check("siblings are counted and capped", "Same employer or person (12):" in body and "...and 2 more" in body)
    p._related_cards(dict(it, cardId="5f0000000000000000000002"))
    check("a second card on the same board reuses the board snapshot", snapshots == ["B1"], snapshots)

    class Broken:
        @staticmethod
        def get_board_snapshot(board_id, session):
            raise RuntimeError("boom")

    p._utils, p._snapshots = Broken, {}
    check("a failed lookup is reported, not raised", p._related_cards(it) == "(lookup failed: boom)")
    p._utils = object()
    check("an older trello plugin is named as the cause", "predates the related-cards lookup" in p._related_cards(it))


if __name__ == "__main__":
    test_each_card_is_its_own_conversation()
    test_resurfaced_card_routes_to_its_worker()
    test_capture_writes_related_cards()
    print()
    if failures:
        print(f"{len(failures)} FAILED: {failures}")
        sys.exit(1)
    print("all tests passed")
