"""The other computers' status, and launching a worker on one of them.

computers.py carries each request and its answer. run-poller.py answers when another computer asks this one
(answer_request). The rules are in engine/poller-core.md, "Workers on another computer".
"""
import base64
import contextlib
import glob
import json
import os
import re
import uuid
from datetime import datetime, timedelta, timezone

import capacity  # noqa: E402  (how many workers a computer has room for)
import computers  # noqa: E402  (asking another computer to run run-poller.py, and what each last answered)
import launch_holds  # noqa: E402  (what each launch still running holds)
import pending  # noqa: E402  (where an item sent back waits again)
import sessions  # noqa: E402  (the seen records)
from provider_base import HANDED, load_ack_ledger, named_account, write_json_atomic  # noqa: E402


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
    """Keep a computer's status, put the digest entries its workers queued there on this computer's queue, and take
    back the items they sent back, with what the computer lacked. The next status request names those entries, and
    they are removed there. An item sent back waits for a later status while its session is still open, or while
    its launch is unsettled here, which would record it seen. False when there is no status."""
    if not status:
        return False
    record = computers.load_all(runtime_dir).get(name, {})
    if status["at"] <= (record.get("status") or {}).get("at", ""):
        return True  # a slow launch's answer, older than the status a later pass read
    now = datetime.now(timezone.utc)
    busy = {rec["id"] for _, rec in status["items"]} | launch_holds.Holds(runtime_dir, now).items
    known, taken, lacks = set(record.get("taken") or []), [], dict(record.get("lacks") or {})
    for entry in status["queue"]:
        sent_back = entry["item"].get("sentBack")
        if entry["id"] not in known:
            if sent_back and (entry["id"] in busy or not _take_back(runtime_dir, name, entry)):
                continue
            if not sent_back and not _queue_here(runtime_dir, entry, status["runtime_dir"]):
                continue
            lacks.update(dict.fromkeys(sent_back["lacks"] if sent_back else (), now.isoformat()))
        taken.append(entry["id"])
    computers.save(runtime_dir, name, asked=now.isoformat(), status=status, taken=taken, lacks=lacks)
    return True


def _take_back(runtime_dir, name, entry):
    """Put an item a worker on the computer `name` sent back (send-back.py) on the pending list again, with
    `_sentBack`: what was lacking, the worker's notes and `name`. True once it is there."""
    pending.put(runtime_dir, {**entry["item"]["ackItem"], "_sentBack": {**entry["item"]["sentBack"], "computer": name}})
    return not getattr(sessions.seen_state("requeue", runtime_dir, entry["source"], entry["id"]), "returncode", 0)


def _queue_here(runtime_dir, entry, their_dir):
    """Put another computer's digest entry on this computer's queue, over the item's record here, whose files
    are here too. True once it is there."""
    path = os.path.join(runtime_dir, "items", f"{entry['id']}.json")
    write_json_atomic(path, json.loads(moved(json.dumps(entry["item"]).encode("utf-8"), their_dir, runtime_dir)))
    return not getattr(sessions.seen_state("queue-add", runtime_dir, entry["source"], entry["id"], path), "returncode", 0)


def account_there(it, record):
    """Whether the account an item runs on can take work on another computer, by its saved record."""
    account = named_account(it)
    return not account or account in (record.get("status") or {}).get("accounts", ())


def open_to(it, computer, record):
    """Whether an item may go to another computer at all, by its `computers:` entry and its saved record."""
    return account_there(it, record) and not (
        it.get("needsThisComputer") or it.get("_sentBack") or it["_source"] in computer["skip_sources"])


def lacking_there(cfg):
    """`{name: what it lacks}` for each of the config's computers: what workers found missing, and what each of
    its `skip_sources` reads."""
    records = computers.load_all(cfg["runtime_dir"])
    return {name: sorted({*computers.lacks(records.get(name, {})),
                          *(f"what the drainer's {source} source reads" for source in computer["skip_sources"])})
            for name, computer in (cfg.get("computers") or {}).items()}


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


def list_crashed(cfg):
    """Have each other computer bring its list of crashed sessions up to date, for its next status. The run also
    keeps idle sessions there alive and sends the wake notes owed there: all of them, since this is the only run that
    sends them there, and it comes minutes apart."""
    for computer in cfg["computers"].values():
        computers.ask(computer, ["--once", "--source", "orphan-sessions", "--max-launches", 0, "--all-wake-notes"])


def crashed(cfg, reached):
    """The crashed sessions on the computers in `reached`, by their saved status, each marked with its `_home`, the
    computer it crashed on and the only one that can resume it."""
    others = cfg.get("computers")
    if not others or "orphan-sessions" not in cfg["providers"]:
        return []
    records = computers.load_all(cfg["runtime_dir"])
    return [{**it, "_home": name} for name, computer in others.items()
            if name in reached and "orphan-sessions" not in computer["skip_sources"]
            for it in records[name]["status"].get("crashed") or []]


def _forget_computer(runtime_dir, name, status):
    """Drop a computer's in-flight records, whose items are still pending, and queue every item its last status
    held for the digest, since a mail item left the inbox when its worker opened."""
    for _, rec in status.get("items") or []:
        if not _queue_here(runtime_dir, {"id": rec["id"], "source": rec.get("source") or "unknown",
                                         "item": {**rec, "leftOn": name}}, status["runtime_dir"]):
            return  # tried again next pass
    launch_holds.drop_computer(runtime_dir, name)
    computers.forget(runtime_dir, name)
    print(f"{name} is no longer in the config: forgotten, and the items it held are on the digest queue.")


def refused(record):
    """Whether a launch failed on the computer within REFUSED_FOR."""
    return bool(record.get("failed")) and datetime.now(timezone.utc) - datetime.fromisoformat(record["failed"]) < REFUSED_FOR


def openings_there(record):
    """How many sessions may open at once on another computer, by its saved record."""
    return 0 if refused(record) else capacity.openings(record["status"], elsewhere=True)


def save_request(runtime_dir, items, model, keys, mode_note, lacking=None, **spawn):
    """Save the request for a worker on `items` (the lead first), or for the resume of one crashed session, so it can
    be sent again, and return it. `keys` are their conversations, whose acknowledgements go along. A worker is told
    what its computer is `lacking`. `mode_note` and `spawn` go to spawn_worker there; a resume's wake note takes the
    first and the `peers` of the second."""
    ledger = load_ack_ledger(runtime_dir)
    away_note = (f"This session does not run on {os.environ['COMPUTERNAME']}, where most of Russell's sessions do, and "
                 "a search of recent sessions here can't see those: report them as not searched.\n")
    if lacking is not None:
        away_note += ("When something else this computer lacks gets in the way, or Russell would have to come to it, "
                      "follow worker-core's \"On the wrong computer\"."
                      + (f" Known to be missing here: {'; '.join(lacking)}." if lacking else "") + "\n")
    # `account` only when it is registered here: an item can name one nobody registered, and that runs as general.
    request = {"launch": uuid.uuid4().hex, "runtime_dir": runtime_dir, "items": items, "model": model,
               "account": named_account(items[0]),
               "files": {name: data for it in items for name, data in item_files(runtime_dir, it["_id"]).items()},
               "acks": {key: ledger[key] for key in keys if key in ledger},
               "spawn": {**spawn, "mode_note": away_note + mode_note}}
    request = json.loads(json.dumps(request, default=str))
    write_json_atomic(open_file(runtime_dir, request["launch"]), request)
    return request


def saved_request(runtime_dir, launch_id):
    with open(open_file(runtime_dir, launch_id), encoding="utf-8") as f:
        return json.load(f)


def launch(cfg, at, request, hold, finish, note, unanswered):
    """The Launch that has the computer `at` open the worker, or resume the crashed session, that `request`
    describes. `finish` gets what spawn_worker returned there, or whether the session resumed. `note` takes a line for
    the log, and `unanswered` is called when no answer comes."""
    lead, runtime_dir = request["items"][0]["_id"], cfg["runtime_dir"]

    def ask(job):
        got = computers.ask(cfg["computers"][at], ["--open"], request, timeout=OPEN_TIMEOUT)
        if got and got.get("result"):
            return got
        unanswered()
        return None

    def settle(got, tally):
        save_status(runtime_dir, at, got.get("status"))
        # A stopped account is out of its next status, and a session whose own resume failed goes behind other work.
        if got.get("account_stopped") or got.get("itemOnly"):
            note(f"dispatch: {lead} did not launch on {at}: {got['error']}")
        elif got["result"] == "failed":
            note(f"dispatch: {lead} did not launch on {at}, which gets nothing more for a while: "
                 f"{got.get('error') or 'no session started there'}")
            computers.save(runtime_dir, at, failed=datetime.now(timezone.utc).isoformat())
        else:
            os.makedirs(os.path.join(runtime_dir, "seeds"), exist_ok=True)
            for it in request["items"]:
                with open(os.path.join(runtime_dir, "seeds", f"{it['_id']}.prompt.txt.session"), "w",
                          encoding="utf-8") as f:
                    f.write(got.get("session") or "")
        finish({"launched": True, "handed": HANDED, "failed": False}[got["result"]], tally)
        with contextlib.suppress(OSError):
            os.remove(open_file(runtime_dir, request["launch"]))

    return launch_holds.Launch(hold._replace(computer=at, launch=request["launch"]), ask, settle)
