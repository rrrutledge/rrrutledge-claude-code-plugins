"""Tests for the trello adapter's split between writing and listing: `maintain` frees a card whose blockers
finished and moves a missed `Recurs:` card, a dry run of it only reports them, and `enumerate` and
`pending_summary` write nothing. No network.

Run directly:
    python plugins/drainer/tests/test_listing_changes_nothing.py
"""
import contextlib
import importlib.util
import io
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGINS = os.path.abspath(os.path.join(HERE, "..", ".."))
DRAINER = os.path.join(PLUGINS, "drainer", "skills", "drainer")
sys.path.insert(0, os.path.join(DRAINER, "scripts"))
sys.path.insert(0, os.path.join(PLUGINS, "trello", "skills", "trello", "scripts"))

import trello_utils  # noqa: E402

spec = importlib.util.spec_from_file_location("trello_adapter", os.path.join(DRAINER, "providers", "trello-adapter.py"))
trello = importlib.util.module_from_spec(spec)
spec.loader.exec_module(trello)
Provider = trello.Provider

failures = []


def check(name, got, want):
    if got == want:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}\n         got:  {got!r}\n         want: {want!r}")
        failures.append(name)


BLOCKED = "aaaaaaaa0000000000blocked"
MISSED = "aaaaaaaa00000000000missed"
HELD = "aaaaaaaa0000000000000held"
THEIRS = "aaaaaaaa00000000000theirs"
writes = []


def card(cid, list_id="L-todo", desc="", labels=(), members=()):
    return {"id": cid, "shortLink": cid[-8:], "name": cid[-6:], "idList": list_id, "desc": desc,
            "start": "2026-01-01T12:00:00.000Z", "labels": list(labels), "idMembers": list(members)}


CARDS = [
    card("aaaaaaaa00000000000Blocker", "L-done"),
    card(BLOCKED, desc="**Blocked-by:** 0Blocker", labels=[{"id": "LB", "name": "⛔ Blocked"}]),
    card(MISSED, desc="Recurs: weekly"),
    card(HELD, "L-held", desc="Recurs: weekly", labels=[{"name": "Job Search", "color": "yellow"}]),
    card(THEIRS, desc="Recurs: weekly", members=["someone-else"]),
]


def request(method, path, session, params=None, body=None, upload=None):
    if method != "GET":
        writes.append((method, path))
        return {}
    if path.endswith("/cards"):
        return [dict(c) for c in CARDS]
    if path.endswith("/lists"):
        return [{"id": "L-todo", "name": "To Do"}, {"id": "L-done", "name": "Finished"},
                {"id": "L-held", "name": "Identified"}]
    raise OSError("404")


trello_utils.trello_request = request


def make_provider(utils=trello_utils):
    original = Provider._import_trello_utils
    Provider._import_trello_utils = staticmethod(lambda: utils)
    try:
        p = Provider()
    finally:
        Provider._import_trello_utils = original
    p._session, p._my_member_id, p.boards = object(), "me", [{"id": "B1", "name": "Board"}]
    p._hold_lists = lambda: {"job-search": {"identified"}}
    return p


def written(call):
    """`call`'s writes as `(method, card id)` pairs, and what it printed."""
    writes.clear()
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        call()
    return [(m, path.split("/")[2]) for m, path in writes], out.getvalue()


def cards_written(pairs):
    return sorted({cid for _, cid in pairs})


print("listing writes nothing")
check("enumerate", written(lambda: make_provider().enumerate(50))[0], [])
check("pending_summary", written(lambda: make_provider().pending_summary())[0], [])

print("\na dry run of maintain reports both cards and writes nothing")
pairs, printed = written(lambda: make_provider().maintain(dry_run=True))
check("no writes", pairs, [])
check("names the card it would free and the one it would move, and no other",
      [c for c in (BLOCKED, MISSED, HELD, THEIRS) if c in printed], [BLOCKED, MISSED])

print("\nmaintain frees and moves them, leaving a held card and another member's card alone")
BOTH = sorted([BLOCKED, MISSED])
check("cards written", cards_written(written(lambda: make_provider().maintain())[0]), BOTH)


class OlderUtils:
    """A trello_utils whose sweep_unblock has no `dry_run`."""

    def __getattr__(self, name):
        return getattr(trello_utils, name)

    def sweep_unblock(self, board_ids, session):
        return trello_utils.sweep_unblock(board_ids, session)


print("\nwith a trello plugin that predates dry_run")
pairs, printed = written(lambda: make_provider(OlderUtils()).maintain(dry_run=True))
check("a dry run writes nothing", pairs, [])
check("and says blocked cards went unchecked", "blocked cards not checked" in printed, True)
check("and still reports the recurring move", MISSED in printed, True)
check("a live poll still frees and moves",
      cards_written(written(lambda: make_provider(OlderUtils()).maintain())[0]), BOTH)

print("\na failed sweep is a typed auth error")
broken = make_provider()
broken._my_id = lambda: 1 / 0
try:
    written(lambda: broken.maintain())
    kind = None
except trello.ProviderError as e:
    kind = e.kind
check("kind", kind, "auth")

print(f"\n{'FAILED: ' + ', '.join(failures) if failures else 'all checks passed'}")
sys.exit(1 if failures else 0)
