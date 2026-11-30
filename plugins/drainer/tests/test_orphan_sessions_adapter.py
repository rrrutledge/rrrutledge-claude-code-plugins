"""Test for providers/orphan-sessions-adapter.py's resolver + find-orphans.py integration.

Runs against the real ~/.claude/session-mgr/live-sessions.json using a unique throwaway
session id (seeded and removed within the test). Run directly:
    python plugins/drainer/tests/test_orphan_sessions_adapter.py
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT = os.path.abspath(os.path.join(HERE, ".."))
ADAPTER = os.path.join(PLUGIN_ROOT, "skills", "drainer", "providers", "orphan-sessions-adapter.py")
REGISTRY_HOOK = os.path.abspath(os.path.join(
    PLUGIN_ROOT, "..", "session-mgr", "hooks", "session_registry.py"))
REGISTRY_PATH = os.path.expanduser("~/.claude/session-mgr/live-sessions.json")

spec = importlib.util.spec_from_file_location("orphan_sessions_adapter", ADAPTER)
adapter_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter_mod)

failures = []


def check(name, condition, detail=""):
    status = "PASS" if condition else "FAIL"
    print(f"  {status}: {name}" + (f" - {detail}" if detail and not condition else ""))
    if not condition:
        failures.append(name)


def fire_event(event, session_id, cwd="C:/fake/repo"):
    payload = json.dumps({"hook_event_name": event, "session_id": session_id, "cwd": cwd})
    subprocess.run([sys.executable, REGISTRY_HOOK], input=payload, text=True, check=True)


def registry_has(session_id):
    if not os.path.exists(REGISTRY_PATH):
        return False
    with open(REGISTRY_PATH, encoding="utf-8") as f:
        return session_id in json.load(f)


def test_resolver_finds_find_orphans():
    print("test: adapter resolver locates a real find-orphans.py")
    script = adapter_mod._find_orphans_script()
    check("path exists", os.path.isfile(script), script)
    check("correct filename", os.path.basename(script) == "find-orphans.py", script)


def test_enumerate_returns_seeded_orphan():
    print("test: enumerate() surfaces a seeded registry entry via the real find-orphans.py")
    session_id = f"test-adapter-{uuid.uuid4()}"
    fire_event("SessionStart", session_id, cwd="C:/fake/repo/adapter-test")
    # The hook records the nearest claude.exe ancestor's pid - the live session running this test,
    # when there is one - which would make the seeded entry look alive. Clear it so the entry reads
    # as a session whose process is gone.
    with open(REGISTRY_PATH, encoding="utf-8") as f:
        registry = json.load(f)
    registry[session_id]["pid"] = None
    with open(REGISTRY_PATH, "w", encoding="utf-8") as f:
        json.dump(registry, f, indent=2)
    try:
        provider = adapter_mod.Provider()
        items = provider.enumerate(50)
        ids = {it["session_id"] for it in items}
        check("seeded orphan present", session_id in ids, f"got {len(items)} items")
        match = next((it for it in items if it["session_id"] == session_id), None)
        check("cwd carried through", bool(match) and match["cwd"] == "C:/fake/repo/adapter-test")
        check("stable_id is deterministic",
              bool(match) and provider.stable_id(match) == provider.stable_id(match))
        check("stable_id has orphan- prefix",
              bool(match) and provider.stable_id(match).startswith("orphan-"))
    finally:
        if registry_has(session_id):
            fire_event("SessionEnd", session_id)


def test_capture_writes_json():
    print("test: capture() writes items/<id>.json with the documented shape")
    provider = adapter_mod.Provider()
    item = {"session_id": "abc-123", "cwd": "C:/fake/repo", "started_at": "2026-07-20T00:00:00",
            "_bucket": "needs-you", "_kind": "resume"}
    iid = provider.stable_id(item)
    with tempfile.TemporaryDirectory() as runtime_dir:
        json_file = provider.capture(item, iid, runtime_dir)
        check("file created", os.path.isfile(json_file))
        with open(json_file, encoding="utf-8") as f:
            record = json.load(f)
        check("source field", record.get("source") == "orphan-sessions")
        check("session_id carried", record.get("session_id") == "abc-123")
        check("triage needs-you", record.get("triage") == "needs-you")


def test_stable_id_follows_retirement():
    print("test: a retired background session's id follows its retirement time, so each retirement "
          "is a new item; without one, started_at keys it as before")
    provider = adapter_mod.Provider()
    base = {"session_id": "abc-123", "cwd": "C:/fake/repo", "started_at": "2026-10-01T00:00:00.000Z"}
    first = provider.stable_id({**base, "ended_at": "2026-10-14T20:09:25.380Z"})
    again = provider.stable_id({**base, "ended_at": "2026-10-14T20:09:25.380Z"})
    later = provider.stable_id({**base, "ended_at": "2026-10-16T04:00:00.000Z"})
    check("same retirement -> same id", first == again, f"{first} vs {again}")
    check("next retirement -> new id", first != later, first)
    check("no ended_at -> started_at id", provider.stable_id(base) == provider.stable_id({**base, "ended_at": None}))
    with tempfile.TemporaryDirectory() as runtime_dir:
        with open(provider.capture({**base, "ended_at": "2026-10-14T20:09:25.380Z"}, first, runtime_dir),
                  encoding="utf-8") as f:
            check("capture records ended_at", json.load(f).get("ended_at") == "2026-10-14T20:09:25.380Z")


def test_timeout_is_its_own_transient_kind():
    print("test: a scan that outlives its limit raises kind=timeout, with a limit that covers the "
          "scan's own inner waits")
    check("limit covers a 60s respawn plus listing", adapter_mod.SCAN_TIMEOUT_SECONDS >= 90)
    saved = adapter_mod.run_subprocess_bounded
    timed_out = subprocess.CompletedProcess([], 1, "", "timed out")
    timed_out.timed_out = True
    seen = {}

    def fake(args, timeout, **kw):
        seen["timeout"] = timeout
        return timed_out
    adapter_mod.run_subprocess_bounded = fake
    try:
        adapter_mod.Provider().enumerate(5)
        check("raises", False, "no ProviderError")
    except adapter_mod.ProviderError as e:
        check("kind is timeout", e.kind == "timeout", e.kind)
        check("message names the limit", str(adapter_mod.SCAN_TIMEOUT_SECONDS) in str(e), str(e))
    finally:
        adapter_mod.run_subprocess_bounded = saved
    check("bounded call got the scan limit", seen.get("timeout") == adapter_mod.SCAN_TIMEOUT_SECONDS, seen)


CARD_ITEM = {"session_id": "8aa435c4-59cc-4b69-a911-76a2925cf1f5", "cwd": "C:/fake/pod", "card": True,
             "short_id": "8aa435c4", "name": "Outlook: New dresser drawers", "detail": "Cart not checked out",
             "result": "Session left open", "last_message": "Cart filled.\nWaiting on you to check out."}


class FakeTrello:
    def __init__(self):
        self.calls = []

    def get_trello_session(self):
        return "session"

    def get_board_lists(self, board, session):
        return [{"id": "L1", "name": "In Progress"}, {"id": "L2", "name": "To Do"}]

    def create_card(self, list_id, data, session):
        self.calls.append(("create", list_id, data))
        return {"id": "NEW", "shortUrl": "https://trello.com/c/new"}

    def add_comment(self, card_id, text, session):
        self.calls.append(("comment", card_id, text))

    def update_card(self, card_id, updates, session):
        self.calls.append(("update", card_id, updates))
        return {"id": card_id, "shortUrl": "https://trello.com/c/old"}


def test_card_fields_pass_through():
    print("test: enumerate carries find-orphans' card fields onto the item, and capture marks it a card")
    saved = adapter_mod.run_subprocess_bounded
    adapter_mod.run_subprocess_bounded = lambda *a, **kw: subprocess.CompletedProcess(
        [], 0, json.dumps([{**CARD_ITEM, "ended_at": "2026-11-30T12:25:51.155Z"}]), "")
    try:
        items = adapter_mod.Provider().enumerate(5)
    finally:
        adapter_mod.run_subprocess_bounded = saved
    check("card fields carried", all(items[0].get(k) == CARD_ITEM[k] for k in adapter_mod._CARD_FIELDS), items)
    provider = adapter_mod.Provider()
    with tempfile.TemporaryDirectory() as runtime_dir:
        with open(provider.capture(items[0], provider.stable_id(items[0]), runtime_dir), encoding="utf-8") as f:
            check("captured kind is card", json.load(f).get("kind") == "card")


def test_configure_reads_card_target():
    print("test: configure reads card_board / card_list from the orphan-sessions block only")
    with tempfile.TemporaryDirectory() as repo:
        os.makedirs(os.path.join(repo, ".claude"))
        with open(os.path.join(repo, ".claude", "drainer.local.md"), "w", encoding="utf-8") as f:
            f.write("---\nproviders:\n  orphan-sessions:\n    card_board: \"B123\"\n    card_list: To Do  # where\n"
                    "  trello:\n    card_list: Wrong\n---\n")
        provider = adapter_mod.Provider()
        provider.configure({"repo": repo})
        check("board read", provider.card_board == "B123", provider.card_board)
        check("list read, comment dropped", provider.card_list == "To Do", provider.card_list)


def test_card_creates_or_updates():
    print("test: card() makes a new card on the configured list, or comments on and restarts a known one")
    provider = adapter_mod.Provider()
    provider._trello = fake = FakeTrello()
    try:
        provider.card(CARD_ITEM)
        check("unconfigured -> config error", False)
    except adapter_mod.ProviderError as e:
        check("unconfigured -> config error", e.kind == "config", e.kind)
    provider.card_board, provider.card_list = "B123", "To Do"
    check("new card returned", provider.card(CARD_ITEM) == ("NEW", "https://trello.com/c/new"))
    kind, list_id, data = fake.calls[-1]
    check("created on the named list", (kind, list_id) == ("create", "L2"), fake.calls[-1])
    check("card named for the session", data["title"] == "Unfinished session: Outlook: New dresser drawers", data)
    for part in ("Waiting on: Cart not checked out", "> Waiting on you to check out.", "claude attach 8aa435c4",
                 f"claude --resume {CARD_ITEM['session_id']}", "C:/fake/pod"):
        check(f"description has {part!r}", part in data["description"], data["description"])
    check("start set", bool(data.get("start")))
    fake.calls.clear()
    check("known card returned", provider.card(CARD_ITEM, "OLD") == ("OLD", "https://trello.com/c/old"))
    check("comment then start", [c[0] for c in fake.calls] == ["comment", "update"], fake.calls)
    check("no new card", not any(c[0] == "create" for c in fake.calls))


if __name__ == "__main__":
    test_card_fields_pass_through()
    test_configure_reads_card_target()
    test_card_creates_or_updates()
    test_timeout_is_its_own_transient_kind()
    test_resolver_finds_find_orphans()
    test_enumerate_returns_seeded_orphan()
    test_capture_writes_json()
    test_stable_id_follows_retirement()
    print()
    if failures:
        print(f"{len(failures)} FAILED: {failures}")
        sys.exit(1)
    print("all tests passed")
