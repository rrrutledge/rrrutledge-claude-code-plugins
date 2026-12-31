"""Regression test for spawn_worker: it writes the whole seed prompt (the repo-tracked-config line, then the
before-you-start section) and the summary file, and hands the worker to the shared launch as a headless
`claude --bg` session, recording the
session's id (the full guid when resolvable, else the short id) in the per-item receipt, without raising. A stray leading `+` on the last `f.write(`
argument once made every worker spawn crash with a TypeError.

Run directly:
    python plugins/drainer/tests/test_spawn_worker.py
"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT = os.path.abspath(os.path.join(HERE, ".."))
SCRIPTS = os.path.join(PLUGIN_ROOT, "skills", "drainer", "scripts")

sys.path.insert(0, SCRIPTS)  # run-poller imports its siblings by bare name
from load_script import load_poller  # noqa: E402
poller = load_poller()

failures = []


def check(name, got, want):
    if got == want:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}\n         got:  {got!r}\n         want: {want!r}")
        failures.append(name)


bg_session = sys.modules["bg_session"]  # session-mgr's launcher, loaded by provider_base
GUID = "abc123ef-1111-2222-3333-444455556666"


def spawn(triage, config_repo, sent_back=None, bg_id="abc123ef", agents=(), kind=None):
    """Run spawn_worker against a temp runtime dir with spawn_bg captured and `claude agents` stubbed
    to `agents` (so the receipt is deterministic and no real claude runs); return
    (error, prompt, summary_exists, calls, receipt)."""
    calls = []

    def fake_spawn_bg(seed, model, cwd, name, resume=None, scratch_only=False, **_):
        calls.append({"seed": seed, "model": model, "cwd": cwd, "name": name, "scratch_only": scratch_only})
        return bg_id

    bg_session.spawn_bg = fake_spawn_bg  # what the shared launch calls
    bg_session.claude_agents = lambda: list(agents)
    with tempfile.TemporaryDirectory() as tmp:
        runtime = os.path.join(tmp, "runtime")
        local_dir = os.path.join(tmp, "config")
        os.makedirs(local_dir)
        json_file = os.path.join(tmp, "item.json")
        with open(json_file, "w", encoding="utf-8") as f:
            json.dump({"id": "x1", "source": "trello", "subject": "Jordan Avery", "triage": triage, "kind": kind}, f)
        error = None
        try:
            poller.launching.spawn_worker("item-x1", json_file, tmp, runtime, "sonnet", local_dir, config_repo,
                                {"_source": "trello", "subject": "Jordan Avery", "_sentBack": sent_back})
        except Exception as e:  # the regression under test: any exception here aborts the whole dispatch pass
            error = e
        prompt_file = os.path.join(runtime, "seeds", "item-x1.prompt.txt")
        prompt = open(prompt_file, encoding="utf-8").read() if os.path.exists(prompt_file) else ""
        summary_exists = os.path.exists(os.path.join(runtime, "seeds", "item-x1.summary.txt"))
        receipt_path = prompt_file + ".session"
        receipt = open(receipt_path, encoding="utf-8").read() if os.path.exists(receipt_path) else None
    return error, prompt, summary_exists, calls, receipt


for triage in ("needs-you", "auto-handle"):
    print(f"\nspawn_worker ({triage}) writes the full seed, the summary, and spawns a headless worker")
    error, prompt, summary_exists, calls, receipt = spawn(triage, "C:/cfg/repo")
    check("does not raise", error, None)
    check("the repo-tracked config line comes right before the before-you-start section",
          "from the merged-main config repo `C:/cfg/repo`.\n\n\n---\n\n" + bg_session.DUPLICATE_CHECK_HEADING in prompt,
          True)
    check("prompt ends with the before-you-start section", prompt.rstrip().endswith(bg_session.STATUS_CHECK), True)
    check("prompt names the repo-tracked config", "Read repo-tracked drainer config" in prompt, True)
    check("summary file exists", summary_exists, True)
    check("spawn_bg called once", len(calls), 1)
    if calls:
        # The seed is the one-line launcher form: a descriptive lead, then the pointer at the on-disk
        # instructions file - never the whole prompt inline.
        check("seed points the worker at its prompt file",
              "open it and begin immediately without waiting for further input." in calls[0]["seed"], True)
        check("seed passes the worker model", calls[0]["model"], "sonnet")
        # A worker's writes are .tmp/ scratch, so it launches without the background worktree guard.
        check("worker launches scratch_only", calls[0]["scratch_only"], True)
    check("receipt falls back to the short id when `claude agents` can't resolve it", receipt, "abc123ef")

print("\nspawn_worker records the full guid when `claude agents` lists the new session")
error, prompt, summary_exists, calls, receipt = spawn(
    "needs-you", "C:/cfg/repo", agents=[{"kind": "background", "id": "abc123ef", "sessionId": GUID}])
check("does not raise", error, None)
check("receipt holds the full guid", receipt, GUID)

print("\nspawn_worker points a worker at the notes only on an item sent back from another computer")
check("sent back", "`sentBack`" in spawn("needs-you", "C:/cfg/repo", sent_back="notes")[1], True)
check("any other", "`sentBack`" in prompt, False)

print("\nspawn_worker tells a work-then-reply worker to do the ask before drafting")
error, prompt, summary_exists, calls, receipt = spawn("needs-you", "C:/cfg/repo", kind="work-then-reply")
check("does not raise", error, None)
check("seed names the do-the-ask-first step", "carry the ask out yourself first" in prompt, True)
error, prompt, summary_exists, calls, receipt = spawn("needs-you", "C:/cfg/repo", kind="reply")
check("a reply item's seed omits it", "carry the ask out yourself first" in prompt, False)

print("\nspawn_worker leaves no receipt when the headless launch returns no id")
error, prompt, summary_exists, calls, receipt = spawn("needs-you", "C:/cfg/repo", bg_id=None)
check("does not raise on a failed launch", error, None)
check("no receipt written when spawn_bg returns None", receipt, None)

print(f"\n{'FAILED: ' + ', '.join(failures) if failures else 'all checks passed'}")
sys.exit(1 if failures else 0)
