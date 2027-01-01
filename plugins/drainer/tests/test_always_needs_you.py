"""Tests for ProviderBase.always_needs_you: the poller files such a source's items needs-you under its kind
with no AI call, and sends any other source's items to triage.

Run directly:
    python plugins/drainer/tests/test_always_needs_you.py
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "skills", "drainer", "scripts"))

from load_script import load_poller  # noqa: E402
poller = load_poller()
import judging  # noqa: E402
import opening  # noqa: E402
import pending  # noqa: E402
import provider_base  # noqa: E402
import reconcile  # noqa: E402
import sessions  # noqa: E402

failures = []


def check(name, got, want):
    if got == want:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}\n         got:  {got!r}\n         want: {want!r}")
        failures.append(name)


def source(source_name, kind):
    class Fake(provider_base.ProviderBase):
        name = source_name
        always_needs_you = kind

        def enumerate(self, limit):
            return [{"subject": source_name, "received": "2026-09-21T05:00:00+00:00"}]

        def stable_id(self, item):
            return f"{source_name}-1"

    return Fake()


print("a feed cycle")
asked = []


def fake_judge(items, *args):
    asked.extend(it["_id"] for it in items)
    return {it["_id"]: {"bucket": "needs-you", "kind": "reply"} for it in items}, set(), {}, set()


with tempfile.TemporaryDirectory() as rt:
    poller.ensure_main_worktree = lambda repo: repo
    poller.read_config = lambda repo, runtime_root=None: {"runtime_dir": rt, "providers": ["ruled", "judged"]}
    poller.load_providers = lambda cfg, health: [source("ruled", "resume"), source("judged", None)]
    poller.sweep_lock_leftovers = lambda: 0  # a feed cycle would sweep this machine's real config dirs
    sessions.all_agents = lambda runtime_dir: []
    reconcile.reconcile_unhandled = reconcile.close_finished_workers = lambda *a, **k: 0
    judging.judge_items = fake_judge
    opening.judge_pending = lambda *a, **k: None
    sys.argv = ["run-poller.py", "--repo", rt, "--feed"]
    poller.main()
    filed = {e["_source"]: (e["_bucket"], e["_kind"], e.get("_complexity")) for e in pending.load_all(rt)}
check("only the other source's item reaches the AI", asked, ["judged-1"])
check("the ruled item is filed under its source's kind", filed.get("ruled"), ("needs-you", "resume", "simple"))
check("the judged item is filed by its verdict", (filed.get("judged") or ())[:2], ("needs-you", "reply"))

print(f"\n{'FAILED: ' + ', '.join(failures) if failures else 'all checks passed'}")
sys.exit(1 if failures else 0)
