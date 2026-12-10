"""Tests that session-mgr's shared records survive writes made at once: from threads of one process, as
the drainer's dispatch pass makes them, and from separate processes, as sessions starting together run
their start hooks beside a launcher. Every writer's entry is kept, and none fails on another's temp file.

Runs against temp records, so nothing is scanned or launched.
Run directly: python plugins/session-mgr/tests/test_parallel_records.py
"""
import json
import os
import subprocess
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.abspath(os.path.join(HERE, "..", "skills", "resume-sessions", "scripts"))
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..", "hooks")))
import bg_session  # noqa: E402
import session_registry  # noqa: E402


def use_records_in(folder):
    bg_session.PAUSED_PATH = os.path.join(folder, "paused.json")
    bg_session.WAKES_PATH = os.path.join(folder, "wakes.json")
    bg_session.RECORDS_LOCK_PATH = os.path.join(folder, "records.lock")
    session_registry.REGISTRY_PATH = os.path.join(folder, "live-sessions.json")


if sys.argv[1:2] == ["--child"]:
    # One separate writer process: say it is ready, wait for the parent to close stdin, then register a
    # session and record its work.
    i, folder = sys.argv[2], sys.argv[3]
    use_records_in(folder)
    print("ready", flush=True)
    sys.stdin.read()
    session_registry.update_registry(lambda r: r.update({f"guid-{i}": {"cwd": folder}}))
    bg_session.record_work(f"drainer:p{i}", f"guid-{i}")
    sys.exit(0)

TMP = tempfile.mkdtemp()
use_records_in(TMP)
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

P = 16
print("test: sessions registering at once from separate processes each keep their entry")
folder = tempfile.mkdtemp()
procs = [subprocess.Popen([sys.executable, os.path.abspath(__file__), "--child", str(i), folder],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
         for i in range(P)]
for p in procs:
    p.stdout.readline()  # every child has started and waits on its stdin
for p in procs:
    p.stdin.close()
codes = [p.wait(timeout=60) for p in procs]
with open(os.path.join(folder, "live-sessions.json"), encoding="utf-8") as f:
    registry = json.load(f)
use_records_in(folder)
work = bg_session._load_paused()["work"]
check("every process exited cleanly", codes == [0] * P, codes)
check("every registry entry is kept", sorted(registry) == sorted(f"guid-{i}" for i in range(P)),
      f"{len(registry)} of {P}")
check("every work key is kept", len(work) == P, f"{len(work)} of {P}")
check("no temp file is left behind", [f for f in os.listdir(folder) if ".tmp." in f] == [], os.listdir(folder))

print(f"\n{len(failures)} FAILED: {failures}" if failures else "\nall passed")
sys.exit(1 if failures else 0)
