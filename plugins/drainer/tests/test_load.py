"""Tests for a computer's measured load (computers.py): the CPU average taken from saved readings, when there is
none, and measuring afresh.

Run directly:
    python plugins/drainer/tests/test_load.py
"""
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "skills", "drainer", "scripts"))
import computers  # noqa: E402

failures = []


def check(name, got, want):
    if got == want:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}\n         got:  {got!r}\n         want: {want!r}")
        failures.append(name)


real_times = computers._cpu_times
idle, total = real_times()
check("the real counters read, idle within the total", 0 < idle <= total, True)

counters = [0, 0]
computers._cpu_times = lambda: tuple(counters)


def average(now, *readings):
    """The average with `readings`, each (minutes ago, idle, total), saved and the counters at `now`."""
    rt = tempfile.mkdtemp(prefix="load-")
    saved = [((datetime.now(timezone.utc) - timedelta(minutes=ago)).isoformat(), idle, total)
             for ago, idle, total in readings]
    with open(os.path.join(rt, computers.READINGS_FILE), "w", encoding="utf-8") as f:
        json.dump(saved, f)
    counters[:] = now
    cpu = computers.load(rt)["cpu"]
    return cpu if cpu is None else round(cpu)


print("\nthe average")
check("busy for a quarter of the time since the reading", average((175, 200), (4, 100, 100)), 25)
check("counted from the newest reading old enough", average((175, 200), (9, 0, 0), (4, 100, 100), (1, 170, 190)), 25)
check("none with every reading too new", average((175, 200), (2.9, 100, 100)), None)
check("none with every reading too old", average((175, 200), (10.1, 100, 100)), None)
check("none after a restart, which starts the counters over", average((50, 60), (4, 100, 100)), None)
check("none from a reading in the future, after a clock change", average((175, 200), (-4, 100, 100)), None)
check("none with nothing saved", average((175, 200)), None)

print("\nsaving readings")
rt = tempfile.mkdtemp(prefix="load-")
old = datetime.now(timezone.utc) - timedelta(minutes=4)
computers._save_readings(rt, [(old - timedelta(minutes=9), 1, 1), (old, 100, 100)])
counters[:] = (175, 200)
computers.add_reading(rt)
with open(os.path.join(rt, computers.READINGS_FILE), encoding="utf-8") as f:
    check("a new one joins the recent ones, and an old one goes", [r[1:] for r in json.load(f)], [[100, 100], [175, 200]])
check("the average still counts from the older", round(computers.load(rt)["cpu"]), 25)
computers.measure_afresh(rt)
check("measured afresh, there is no average yet", computers.load(rt)["cpu"], None)
with open(os.path.join(rt, computers.READINGS_FILE), "w", encoding="utf-8") as f:
    f.write("{broken")
check("a file that can't be read is no average", computers.load(rt)["cpu"], None)
check("and free memory reads as numbers above 0",
      [computers.load(rt)[k] > 0 for k in ("free_physical_gb", "free_commit_gb")], [True, True])

if failures:
    print(f"\n{len(failures)} failure(s)")
    sys.exit(1)
print("\nall checks passed")
