"""How many more workers a computer has room for, from its measured load.

computers.py measures the load; what it leaves room for is worked out here, the same way for every computer. The rules
are in engine/poller-core.md, "When a computer has room".
"""
import time
from datetime import timedelta

import computers  # noqa: E402  (this computer's measured load)
from provider_base import bg_session  # noqa: E402


# What decides how many workers may open on a computer at once (openings). Its CPU limit is lower elsewhere than here,
# since another computer is mostly someone else's to use.
CPU_LIMIT_HERE = 85   # percent, averaged (computers.load)
CPU_LIMIT_THERE = 60
ROOM_MEMORY_GB = 4    # of physical and of commit memory, left free
# A guess at what one working session takes. A waiting one takes almost no CPU.
SESSION_CPU = 5
SESSION_MEMORY_GB = 0.5
# A session that hasn't begun this long after it opened is stuck: they begin in seconds, and something CPU and
# memory don't show, such as a hung file sync, can hold them. Past STUCK_FOR it is taken for dead, and holds nothing.
STUCK_AFTER = timedelta(minutes=2)
STUCK_FOR = timedelta(hours=1)


def _has_begun(session_id):
    """Whether a session has finished starting: its transcript holds its Remote Control connection, which comes at
    the end of its startup, or a message."""
    try:
        with open(bg_session.transcript_file(session_id) or "", encoding="utf-8", errors="replace") as f:
            return any('"subtype":"bridge_status"' in line or '"type":"user"' in line for line in f)
    except OSError:
        return False


def own_load(runtime_dir, agents):
    """This computer's load (computers.load), and how many of its background sessions are `stuck` starting: None
    when the session scan failed (`agents` None)."""
    now = time.time()
    return {**computers.load(runtime_dir), "stuck": None if agents is None else sum(
        1 for a in agents if a.get("kind") == "background" and a.get("pid") and not a.get("computer")
        and STUCK_AFTER.total_seconds() < now - (a.get("startedAt") or 0) / 1000 < STUCK_FOR.total_seconds()
        and not _has_begun(a["sessionId"]))}


def openings(load, elsewhere=False):
    """How many sessions may open at once on a computer with this load (own_load): as many as fit under its CPU
    limit, the lower one for a computer `elsewhere`, and leave ROOM_MEMORY_GB free, by the guess at what each takes."""
    if load["cpu"] is None or load.get("stuck") != 0:
        return 0
    cpu_limit = CPU_LIMIT_THERE if elsewhere else CPU_LIMIT_HERE
    free = min(load["free_physical_gb"], load["free_commit_gb"]) - ROOM_MEMORY_GB
    return max(0, int(min((cpu_limit - load["cpu"]) / SESSION_CPU, free / SESSION_MEMORY_GB)))


def load_text(load):
    """A computer's load, for a summary line."""
    cpu = "CPU still being measured" if load["cpu"] is None else f"CPU {load['cpu']:.0f}%"
    stuck = f", {load['stuck']} stuck starting" if load.get("stuck") else ""
    return f"{cpu}, {min(load['free_physical_gb'], load['free_commit_gb']):.1f} GB free{stuck}"
