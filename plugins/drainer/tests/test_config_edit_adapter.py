"""Tests for the config-edit provider: which PRs it offers, one item per PR, a failed listing raising instead of
reading as empty, and the hooks that tell the poller which PRs are still open and which are settled.

Run directly:
    python plugins/drainer/tests/test_config_edit_adapter.py
"""
import importlib.util
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGINS = os.path.abspath(os.path.join(HERE, "..", ".."))
SKILL = os.path.join(PLUGINS, "drainer", "skills", "drainer")
sys.path.insert(0, os.path.join(SKILL, "scripts"))

from load_script import load_poller  # noqa: E402
load_poller()
import launching  # noqa: E402
from provider_base import ProviderError  # noqa: E402


def load(name, *path):
    spec = importlib.util.spec_from_file_location(name, os.path.join(*path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


adapter = load("config_edit_adapter", SKILL, "providers", "config-edit-adapter.py")
config_sync = load("config_sync", PLUGINS, "ship-plugin", "skills", "ship-plugin", "scripts", "config_sync.py")

failures = []


def check(name, got, want):
    if got == want:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}\n         got:  {got!r}\n         want: {want!r}")
        failures.append(name)


def pr(number, branch="live-edit/abc", title="Live edit on PC: settings.json", fork=False):
    return {"number": number, "title": title, "url": f"https://github.com/o/r/pull/{number}", "body": "- `global/settings.json`",
            "createdAt": "2026-09-21T05:00:00Z", "headRefName": branch, "isCrossRepository": fork}


def provider(open_prs=(), closed=None, fail=None):
    """A provider whose gh lists `open_prs`, and views a PR as closed at `closed[number]`."""
    calls = []

    def gh(cmd, **kw):
        calls.append((cmd, kw.get("cwd")))
        if isinstance(fail, Exception):
            raise fail
        if fail:
            return fail
        if cmd[2] == "view" and cmd[3] not in (closed or {}):
            return SimpleNamespace(returncode=1, stdout="", stderr="could not read it")
        out = list(open_prs) if cmd[2] == "list" else {"closedAt": closed[cmd[3]]}
        return SimpleNamespace(returncode=0, stdout=json.dumps(out), stderr="")

    adapter.run_subprocess_bounded = gh
    p = adapter.Provider()
    p.configure({"repo": "the-project"})
    p.calls = calls
    return p


print("what it offers")
p = provider([pr(7), pr(8, branch="some-feature"), pr(9, fork=True)])
items = p.enumerate(50)
check("the reconcile sees the same PRs as still open", p.still_in_inbox_ids(), {"7"})
check("only PRs on the repo's own live-edit branches", [p.stable_id(i) for i in items], ["config-edit-7"])
check("dated by when the PR opened, so it takes its turn among dated items", items[0]["received"], "2026-09-21T05:00:00Z")
check("gh runs in the drainer's project", p.calls[0][1], "the-project")
check("the branch prefix is the sync's own", adapter.BRANCHES, config_sync.BRANCHES)
check("no open PR, no item", provider([]).enumerate(50), [])
grown = provider([pr(7, title="Live edit on PC: settings.json, CLAUDE.md")])
check("a PR that gains an edit is the same item", grown.stable_id(grown.enumerate(50)[0]), "config-edit-7")
check("and the same conversation, so a paused session keeps it", grown.conversation_key(grown.enumerate(50)[0]), "config-edit|7")

print("\na gh that fails raises, so its items are kept")
for what, fail, kind in (
        ("signed out", SimpleNamespace(returncode=4, stdout="", stderr="gh auth login"), "auth"),
        ("hung", SimpleNamespace(returncode=1, stdout="", stderr="", timed_out=True), "timeout"),
        ("missing", FileNotFoundError("gh"), "config")):
    try:
        got = provider(fail=fail).enumerate(50)
    except ProviderError as e:
        got = e.kind
    check(what, got, kind)

print("\ncapture")
with tempfile.TemporaryDirectory() as rt:
    path = p.capture({**items[0], "_bucket": "needs-you", "_kind": "work"}, "config-edit-7", rt)
    with open(path, encoding="utf-8") as f:
        record = json.load(f)
    check("the record names the PR", (record["url"], record["messageId"]), ("https://github.com/o/r/pull/7", "7"))
    check("the session's title", launching.worker_title("config-edit-7", path), "Config: Live edit on PC: settings.json")

print("\na PR settled elsewhere is finished, so the poller stops its parked session")
records = {f"config-edit-{n}": {"messageId": str(n)} for n in (7, 8, 9)}
check("the settled one, with its time; the open and the unreadable ones are left out", provider([pr(7)], closed={"9": "2026-09-22T05:00:00Z"}).finished_since(records),
      {"config-edit-9": datetime(2026, 9, 22, 5, tzinfo=timezone.utc)})

print(f"\n{'FAILED: ' + ', '.join(failures) if failures else 'all checks passed'}")
sys.exit(1 if failures else 0)
