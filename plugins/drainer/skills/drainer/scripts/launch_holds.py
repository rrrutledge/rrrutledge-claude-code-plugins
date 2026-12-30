"""A dispatch pass's launches: running them together, and the record of what each one holds (launch-holds.json).

The record is how a pass in any process knows what the launches still running, or just made, have claimed: their items,
correspondents, conversation and computer. Which launches a pass makes is dispatch.py's.
"""
import contextlib
import json
import os
import time
from collections import namedtuple
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait as futures_wait
from datetime import datetime, timedelta, timezone

import computers  # noqa: E402  (starting the CPU average over around a launch)
from provider_base import HANDED, write_json_atomic  # noqa: E402


# How long a launched worker keeps holding its correspondent by the dispatcher's own record
# rather than the session scan: a worker a minute old may not be listed or reachable yet, so without this
# the next pass would launch a second worker for the same person. The record lives in LAUNCH_HOLDS_FILE so
# the keeper's passes and an on-demand run share it. Its conversation is held the same way by session-mgr's
# work record, which reports a holder that new as "starting" (open_conversations).
LAUNCH_HOLD = timedelta(minutes=5)
# How long an item whose launch failed goes behind the others. Openings come minutes apart, so this is long
# enough that a few items that always fail can't take every one.
FAILED_BEHIND = timedelta(hours=1)
LAUNCH_HOLDS_FILE = "launch-holds.json"
# How long a keeper pass waits for its launches, from when it starts them, before it lets the ones still
# running run on and returns, so the next pass can run. The keeper's next pass takes them over (run_launches).
LAUNCH_WAIT = 60
# How long an in-flight record holds its launch's items, correspondents, conversation and computer after it was
# last stamped. Each keeper pass restamps its own launches and the leftovers it takes over, so this bounds
# the records of a keeper that exited, died, or ran no pass for this long. A record of a launch on another
# computer never lapses: that computer still has the answer (dispatch_pass asks again), so the record goes when
# the answer comes, or when the computer leaves the config.
INFLIGHT_MAX = timedelta(minutes=30)
# (job, future) for each launch a keeper pass stopped waiting for, until the next pass takes it over: the
# leftover list.
IN_FLIGHT = []


# One launch a dispatch pass decided on. `launch(job)` starts it on a pool thread and returns what
# spawn_worker or spawn_resume returned; `finish(result, tally)` records the outcome, and counts it in the
# `tally` of the pass that finishes it, on that pass's thread.
# `title` is the name the other workers launching this pass list it under in their duplicate checks, or
# None to leave it out. `hold` is what the launch holds while it runs, written to its in-flight record:
# `items` (the lead and its batch), `corrs` (their hold identities), `conv` (the conversation it claims), `configDir`
# (the named account's folder it runs on, if any),
# and `slot` ("needs" for a needs-you worker, "auto" for an auto-handle one, None for a hand-over). A launch on
# another computer also has `computer`, its name, and `launch`, the id its request goes by; its `launch(job)`
# returns that computer's answer, or None when none came.
Launch = namedtuple("Launch", "iid title launch finish hold")


def write_holds(runtime_dir, change):
    """Apply `change(holds, now)` to the launch-holds record on disk. Read fresh each time, since a pass
    and a launch another pass decided both write it; every write happens under the dispatch lock."""
    now = datetime.now(timezone.utc)
    holds = load_launch_holds(runtime_dir, now)
    change(holds, now)
    write_json_atomic(os.path.join(runtime_dir, LAUNCH_HOLDS_FILE), holds)


def _finish_launch(job, fut, runtime_dir, tally):
    """Record one launch that has returned, then drop its in-flight record. A launch that raised is printed
    and left unrecorded and pending, so the next pass tries it again; a finish that raises is printed. A launch
    on another computer that wasn't answered, or whose finish raised, keeps its record, so it is asked again."""
    settled = not job.hold.get("computer")
    failed = False
    try:
        try:
            result = fut.result()
        except Exception as e:
            print(f"{job.iid}: launch failed - {type(e).__name__}: {e}; left pending for the next pass.")
            failed = True
            return
        if result is None and not settled:
            return
        if not job.hold.get("computer") and result and result != HANDED:
            with contextlib.suppress(OSError):  # the launch is still recorded
                computers.measure_afresh(runtime_dir)
        failed = result["result"] == "failed" if job.hold.get("computer") else not result
        try:
            job.finish(result, tally)
            settled = True
        except Exception as e:
            print(f"{job.iid}: recording its launch failed - {type(e).__name__}: {e}")
    finally:
        def settle(holds, now):
            holds["inflight"].pop(job.iid, None)
            if failed:
                holds["failed"][job.iid] = now.isoformat()
        try:
            if settled:
                write_holds(runtime_dir, settle)
        except OSError as e:  # its record lapses after INFLIGHT_MAX instead
            print(f"{job.iid}: could not clear its in-flight record - {e}")


def mark_in_flight(runtime_dir, jobs):
    """Write each job's in-flight record, stamped now."""
    write_holds(runtime_dir, lambda holds, now: holds["inflight"].update(
        {j.iid: {**j.hold, "title": j.title, "since": now.isoformat()} for j in jobs}))


def run_launches(jobs, runtime_dir, tally, leave_running=False):
    """Start every job's launch at once, and finish each on the calling thread as
    its launch returns, so a slow launch never holds up the others' records. Only launches run on the pool,
    so every shared record (seen, the pending list, launch holds, source clears) is written by the thread
    holding the dispatch lock.

    The pass first takes over every launch on the leftover list (IN_FLIGHT), and from then on finishes and
    counts them in `tally` exactly as it does its own. With `leave_running` (a keeper pass), each new
    launch's in-flight record is stamped in launch-holds.json (what it holds: dispatch_pass, which restamps
    the leftovers at its start), and the pass waits
    until LAUNCH_WAIT after it started its own launches; the launches still running then go back on the
    leftover list for the next pass. A leftover's wait ended with the pass that started it, so a pass
    finishes it once it has returned and never waits for it. Any other pass holds the dispatch lock until all its
    launches finish, so it stamps a record only for a launch on another computer, whose answer can be lost.
    Returns how many it left running."""
    waiting = {fut: job for job, fut in IN_FLIGHT}
    IN_FLIGHT.clear()
    if not jobs and not waiting:
        return 0
    pool = ThreadPoolExecutor(max_workers=len(jobs) or 1)
    try:
        if any(job.hold.get("slot") and not job.hold.get("computer") for job in jobs):
            computers.measure_afresh(runtime_dir)
        if recorded := jobs if leave_running else [job for job in jobs if job.hold.get("computer")]:
            mark_in_flight(runtime_dir, recorded)
        deadline = time.monotonic() + LAUNCH_WAIT
        own = {pool.submit(job.launch, job): job for job in jobs}
        waiting.update(own)
        while waiting:
            for fut in [f for f in waiting if f.done()]:
                _finish_launch(waiting.pop(fut), fut, runtime_dir, tally)
            timeout = deadline - time.monotonic() if leave_running else None
            if leave_running and (timeout <= 0 or not own.keys() & waiting.keys()):
                break
            futures_wait(waiting, timeout=timeout, return_when=FIRST_COMPLETED)
    finally:  # even when something above raised, so no launch still running drops off the leftover list
        pool.shutdown(wait=False)
        IN_FLIGHT.extend((job, fut) for fut, job in waiting.items())
    return len(IN_FLIGHT)


def load_launch_holds(runtime_dir, now):
    """`{"corrs": {identity: when}, "failed": {item id: when}, "inflight": {item id: hold}}`: the claims
    made within LAUNCH_HOLD of `now`, the launches that failed within FAILED_BEHIND, and the launches still
    running that started within INFLIGHT_MAX or went to another computer (each a Launch `hold` plus its `since`)."""
    try:
        with open(os.path.join(runtime_dir, LAUNCH_HOLDS_FILE), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    holds = {"corrs": {}, "failed": {}, "inflight": {}}
    for kind in holds:
        for k, entry in (data.get(kind) or {}).items():
            try:
                if kind == "inflight":
                    if now - datetime.fromisoformat(entry["since"]) < INFLIGHT_MAX or entry.get("computer"):
                        holds[kind][k] = entry
                elif now - datetime.fromisoformat(entry) < (FAILED_BEHIND if kind == "failed" else LAUNCH_HOLD):
                    holds[kind][k] = entry
            except (TypeError, ValueError, KeyError):
                continue
    return holds


def launching_on(entries):
    """The other computers that in-flight records say are opening a worker."""
    return {entry["computer"] for entry in entries if entry.get("slot") and entry.get("computer")}
