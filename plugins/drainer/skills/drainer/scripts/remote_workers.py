"""What this computer asks of the other ones: their status, and what they need to open a worker there.

computers.py carries a request and its answer; what they hold is here. run-poller.py answers the same requests when
another computer asks this one (answer_request). The rules are in engine/poller-core.md, "Workers on another computer".
"""
import base64
import glob
import json
import os
import re
from datetime import datetime, timedelta, timezone

import capacity  # noqa: E402  (how many workers a computer has room for)
import computers  # noqa: E402  (asking another computer to run run-poller.py, and what each last answered)
import launch_holds  # noqa: E402  (what each launch still running holds)
import sessions  # noqa: E402  (the seen records)
from provider_base import write_json_atomic  # noqa: E402


RESEND_AFTER = timedelta(minutes=5)   # how long an unanswered launch waits before the same request goes again
REFUSED_FOR = timedelta(minutes=15)   # how long a computer whose launch failed gets nothing more
# Seconds a pass, which holds the dispatch lock, waits for an answer. The run goes on there after that: a later
# pass reads the next status, and asks again about a launch.
STATUS_TIMEOUT = 30
OPEN_TIMEOUT = 120
OPENS_DIR = "opens"   # each launch's request, on both computers, and on the one it opened on its result


def open_file(runtime_dir, launch_id, kind="request"):
    return os.path.join(runtime_dir, OPENS_DIR, f"{launch_id}.{kind}.json")


def moved(data, old_dir, new_dir):
    """`data` (a file's bytes) with every path into `old_dir` turned into one into `new_dir`, whichever way its
    slashes run and whether or not JSON has doubled them."""
    parts = [re.escape(part) for part in re.split(r"[\\/]+", old_dir) if part]
    new = new_dir.replace("\\", "/").encode("utf-8")
    old = r"[\\/]+".join(parts) + r"(?![\w.-])"
    return re.sub(old.encode("utf-8"), lambda _: new, data, flags=re.IGNORECASE)


def item_files(runtime_dir, iid):
    """`{path under items/: base64}` for every file captured for an item, its attachments included."""
    items_dir = os.path.join(runtime_dir, "items")
    files = {}
    for path in glob.glob(os.path.join(glob.escape(items_dir), f"{glob.escape(iid)}.*")):
        inside = [os.path.join(d, n) for d, _, names in os.walk(path) for n in names] if os.path.isdir(path) else [path]
        for one in inside:
            with open(one, "rb") as f:
                files[os.path.relpath(one, items_dir).replace("\\", "/")] = base64.b64encode(f.read()).decode("ascii")
    return files


def save_status(runtime_dir, name, status):
    """Keep a computer's status, and put the digest entries its workers queued there on this computer's queue.
    The next status request names those, and they are removed there. False when there is no status."""
    if not status:
        return False
    record = computers.load_all(runtime_dir).get(name, {})
    if status["at"] <= (record.get("status") or {}).get("at", ""):
        return True  # a slow launch's answer, older than the status a later pass read
    known = set(record.get("taken") or [])
    taken = [entry["id"] for entry in status["queue"]
             if entry["id"] in known or _queue_here(runtime_dir, entry, status["runtime_dir"])]
    computers.save(runtime_dir, name, asked=datetime.now(timezone.utc).isoformat(), status=status, taken=taken)
    return True


def _queue_here(runtime_dir, entry, their_dir):
    """Put another computer's digest entry on this computer's queue, over the item's record here, whose files
    are here too. True once it is there."""
    path = os.path.join(runtime_dir, "items", f"{entry['id']}.json")
    write_json_atomic(path, json.loads(moved(json.dumps(entry["item"]).encode("utf-8"), their_dir, runtime_dir)))
    return not getattr(sessions.seen_state("queue-add", runtime_dir, entry["source"], entry["id"], path), "returncode", 0)


def refresh_computers(cfg, merged=True, log=print):
    """Ask each of the config's computers for its status and keep the answers. Returns the names that answered.
    Called under the dispatch lock. A computer no longer in the config is forgotten, when the config is the
    `merged` one: a checkout on some branch may lack a block that main has."""
    if "computers" not in cfg:
        return set()
    runtime_dir, wanted = cfg["runtime_dir"], cfg["computers"]
    records = computers.load_all(runtime_dir)
    if merged and cfg.get("providers"):  # none at all means the config couldn't be read, so nothing was removed from it
        for name in records.keys() - wanted.keys():
            _forget_computer(runtime_dir, name, records[name].get("status") or {})
    reached = set()
    for name, computer in wanted.items():
        got = computers.ask(computer, ["--status"], {"taken": records.get(name, {}).get("taken") or []},
                            timeout=STATUS_TIMEOUT) or {}
        if got.get("update_errors"):
            log(f"plugin update on {name}: {got['update_errors']}")
        if save_status(runtime_dir, name, got.get("status")):
            reached.add(name)
    return reached


def _forget_computer(runtime_dir, name, status):
    """Drop a computer's in-flight records, whose items are still pending, and queue every item its last status
    held for the digest, since a mail item left the inbox when its worker opened."""
    for _, rec in status.get("items") or []:
        if not _queue_here(runtime_dir, {"id": rec["id"], "source": rec.get("source") or "unknown",
                                         "item": {**rec, "leftOn": name}}, status["runtime_dir"]):
            return  # tried again next pass

    def drop(holds, now):
        for iid in [i for i, entry in holds["inflight"].items() if entry.get("computer") == name]:
            del holds["inflight"][iid]
    launch_holds.write_holds(runtime_dir, drop)
    computers.forget(runtime_dir, name)
    print(f"{name} is no longer in the config: forgotten, and the items it held are on the digest queue.")


def refused(record):
    """Whether a launch failed on the computer within REFUSED_FOR."""
    return bool(record.get("failed")) and datetime.now(timezone.utc) - datetime.fromisoformat(record["failed"]) < REFUSED_FOR


def openings_there(record):
    """How many sessions may open at once on another computer, by its saved record."""
    return 0 if refused(record) else capacity.openings(record["status"], capacity.CPU_LIMIT_THERE)
