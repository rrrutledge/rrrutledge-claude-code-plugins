"""Tests for the zoom source's fan-out dispatch guarantee.

A meeting fans out into one needs-you item per owner-assigned next step plus one recap. Every candidate
carries the meeting topic as its `from`, so the default correspondent (which keys on `from`) gives all of
them one shared identity. The zoom source doesn't hold dispatch by correspondent, so that shared identity
never throttles a meeting's action items to one open worker at a time.

This test drives the real adapter and the poller's `hold_identity` / `held_for_correspondent` to prove the
whole meeting's items dispatch in one pass instead of one per pass.

No network or Zoom credentials. Run directly:
    python plugins/drainer/tests/test_zoom_correspondent_fanout.py
"""
import importlib.util
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT = os.path.abspath(os.path.join(HERE, ".."))
ADAPTER = os.path.join(PLUGIN_ROOT, "skills", "drainer", "providers", "zoom-adapter.py")
SCRIPTS = os.path.join(PLUGIN_ROOT, "skills", "drainer", "scripts")
POLLER = os.path.join(SCRIPTS, "run-poller.py")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

spec = importlib.util.spec_from_file_location("zoom_adapter", ADAPTER)
adapter_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter_mod)

pspec = importlib.util.spec_from_file_location("run_poller", POLLER)
poller = importlib.util.module_from_spec(pspec)
pspec.loader.exec_module(poller)

OWNER = ["Russell", "Russ", "Rutledge"]
TOPIC = "2026 InnerSource Summit Planning"
UUID = "KehewilXSuekv8XzxrNRdQ=="

OWNER_STEPS = [f"Russell: {t}" for t in (
    "Send speaker acceptance emails tomorrow", "Start outreach to speakers and sponsors this week",
    "Draft the sponsor prospectus", "Confirm the keynote speaker", "Finalize the review rubric",
    "Book the venue walkthrough", "Send the save-the-date", "Publish the CFP results",
    "Line up the program committee", "Review the budget")]
OTHER_STEPS = ["Priya: publish the registration page", "Sam: line up the AV vendor"]

failures = []


def check(name, condition, detail=""):
    status = "PASS" if condition else "FAIL"
    print(f"  {status}: {name}" + (f" - {detail}" if detail and not condition else ""))
    if not condition:
        failures.append(name)


def make_provider():
    p = adapter_mod.Provider.__new__(adapter_mod.Provider)
    p.owner_names = list(OWNER)
    return p


def meeting_items(p):
    inst = {"uuid": UUID, "id": "81234567890", "topic": TOPIC, "start_time": "2026-09-17T13:29:49Z"}
    summary = {"summary_overview": "Planning sync for the 2026 Summit.",
               "next_steps": OWNER_STEPS + OTHER_STEPS}
    return p._meeting_items(inst, summary, OWNER)


def test_fan_out_shape():
    print("test: a meeting fans out to one item per owner action plus a recap")
    p = make_provider()
    items = meeting_items(p)
    check("the meeting fans out to 10 owner action items",
          sum(1 for it in items if it.get("kind") == "action-item") == 10)
    check("plus one recap", sum(1 for it in items if it.get("kind") == "recap") == 1)


def test_whole_meeting_dispatches_in_one_pass():
    print("test: a whole meeting's action items dispatch in one pass")
    p = make_provider()
    actions = [it for it in meeting_items(p) if it.get("kind") == "action-item"]
    check("every action item shares the meeting topic as its correspondent",
          len({p.correspondent(it) for it in actions}) == 1)

    # Replays the needs-loop's hold discipline (run-poller.dispatch_pass): an item is held when its hold
    # identity is already active; on dispatch its hold identity is registered. The worker buffer is left
    # out on purpose - this isolates the correspondent hold.
    active = set()
    dispatched = 0
    for it in actions:
        corr = poller.hold_identity(p, it)
        if poller.held_for_correspondent(corr, active):
            continue
        dispatched += 1
        if corr:
            active.add(corr)
    check("all 10 dispatch in the same pass (none held behind another)", dispatched == 10, dispatched)


def test_stable_ids_stay_distinct():
    print("test: the fanned-out items keep distinct stable ids (dispatch is per action item)")
    p = make_provider()
    actions = [it for it in meeting_items(p) if it.get("kind") == "action-item"]
    ids = {p.stable_id(it) for it in actions}
    check("10 action items -> 10 distinct ids", len(ids) == 10, len(ids))


if __name__ == "__main__":
    test_fan_out_shape()
    test_whole_meeting_dispatches_in_one_pass()
    test_stable_ids_stay_distinct()
    print()
    if failures:
        print(f"{len(failures)} FAILED: {failures}")
        sys.exit(1)
    print("all tests passed")
