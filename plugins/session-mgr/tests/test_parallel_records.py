"""Tests that session-mgr's shared records survive launches made at once from threads of one process, as
the drainer's dispatch pass makes them: every thread's work entry and unguarded mark is kept, and none
fails on another's temp file.

Runs in-process against temp records, so nothing is scanned or launched.
Run directly: python plugins/session-mgr/tests/test_parallel_records.py
"""
import os
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.abspath(os.path.join(HERE, "..", "skills", "resume-sessions", "scripts"))
sys.path.insert(0, SCRIPTS)
import bg_session  # noqa: E402

TMP = tempfile.mkdtemp()
bg_session.PAUSED_PATH = os.path.join(TMP, "paused.json")
bg_session.WAKES_PATH = os.path.join(TMP, "wakes.json")
failures = []


def check(name, condition, detail=""):
    print(f"  {'PASS' if condition else 'FAIL'}: {name}" + (f" - {detail}" if detail and not condition else ""))
    if not condition:
        failures.append(name)


def at_once(n, fn):
    """Run fn(i) for i in range(n) on n threads released together, so their writes overlap."""
    gate = threading.Barrier(n)
    errors = []

    def run(i):
        gate.wait()
        try:
            fn(i)
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=run, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return errors


N = 24
print("test: launches recorded at once from many threads each keep their work entry")
errors = at_once(N, lambda i: (bg_session.record_work(f"drainer:k{i}", f"guid-{i}"),
                               bg_session.record_unguarded(f"guid-{i}")))
data = bg_session._load_paused()
check("no thread raised", not errors, repr(errors))
check("every work key is kept", sorted(data["work"]) == sorted(f"drainer:k{i}" for i in range(N)),
      f"{len(data['work'])} of {N}")
check("every unguarded mark is kept", len(data["unguarded"]) == N, f"{len(data['unguarded'])} of {N}")
check("no temp file is left behind", [f for f in os.listdir(TMP) if ".tmp." in f] == [], os.listdir(TMP))

print(f"\n{len(failures)} FAILED: {failures}" if failures else "\nall passed")
sys.exit(1 if failures else 0)
