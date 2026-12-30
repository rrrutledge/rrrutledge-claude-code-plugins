"""Drainer continuous-keeper poller - the feed cycle and the dispatch pass, orchestrated in code.

Its scheduled form runs the keeper (keeper.py): a long-running process whose feed thread runs this script's
--feed cycle (enumerate -> drop seen -> judge -> file fyi/junk -> write needs-you and auto-handle items to the
pending list, pending.py) and whose dispatch loop runs dispatch_pass over that list about once a minute
(room -> dispatch -> record). Both are deterministic algorithms, so they live here in Python - cheaper and
more reliable than asking an AI to follow it each cycle. Where AI is used (triage into the four buckets,
the security screen, the worker, the routed-item delivery call, plus the Teams mark-read batch worker and
the diagnostic sessions), and when this script clears a source item, are in engine/poller-core.md, the
contract this script implements.

The orchestration below is **provider-agnostic**: it reads which providers are enabled from
`drainer-local/config.md` and drives each through a small adapter (provider_base.ProviderBase).
All source-specific mechanics - mail.js, the Outlook id scheme, the Graph message body - live inside an
adapter class, never in the loop. A new source plugs in by adding an adapter.

Fail-safe: a message-id is recorded as seen only AFTER its dispatch succeeds; losing seen-state
re-processes items (safe), never drops one. Every clear this script runs comes after the item is captured
and recorded (and, for fyi/junk, queued for the daily digest), so a failed clear leaves the item in its
source, never lost.

Usage:
    python run-poller.py --repo C:/Users/russe/Dev/personal-ai-pod            # the keeper (the scheduled form)
    python run-poller.py --repo C:/Users/russe/Dev/personal-ai-pod --feed     # one feed cycle, no workers
    python run-poller.py --repo C:/Users/russe/Dev/personal-ai-pod --once     # one feed cycle, one dispatch pass
    python run-poller.py --repo C:/Users/russe/Dev/personal-ai-pod --dry-run  # triage report only
    python run-poller.py --repo C:/Users/russe/Dev/personal-ai-pod --channel=<C> [--now] [--resume-me]
    python run-poller.py --repo C:/Users/russe/Dev/personal-ai-pod --once --source <name> [--max-launches N]

The forms another computer's poller asks for over SSH (engine/poller-core.md, "Workers on another computer"),
each reading a JSON request on stdin and printing one answer (computers.py): --status, --open and --stop.

On demand, --channel=<C> runs a cycle's enumerate, triage, screen, and dispatch on one Slack DM or
group DM's top-level items: only the Slack provider enumerates, and the conversation's top-level item goes on
through the same conversation routing the keeper uses. A thread is its own conversation: the keeper's
next cycle drains its replies, and a worker on a thread holds that thread alone. Only the keeper's feed cycle runs reconcile and saves
provider health and the heartbeat, and only its dispatch passes save scan health. Two flags change how that
conversation dispatches:
    --now        dispatch its item even when enough sessions wait for Russell or no computer has room (a
                 failed session scan still holds).
    --resume-me  the launching Claude session's next step waits on this drain: a launched worker's seed
                 gets session-mgr's resume-the-launcher instruction and the launcher's Stop hook gets the
                 launch marker, as ensure-session.py --resume-me gives them.
The run ends with `on-demand:` lines, one per outcome:
    nothing to drain in <C>.
    launched worker for <id> [with <n> more in its batch] / launched auto-handle worker for <id>
    filed <id> as fyi|junk (nothing waits on Russell)
    held behind open worker <session id> on <C>.        (a live worker, or a session it handed off to, holds the conversation)
    held behind paused worker <session id> on <C>.      (a worker closed paused holds it)
    held - the session scan failed, ...                 (a holder can't be ruled out)
    held - another drainer dispatch pass is running, ... (the keeper's pass holds the dispatch lock)
    held <id> - <reason>                                (triage, screen, session scan, no room, same correspondent,
                                                         a worker launched in the last few minutes, a
                                                         worker still launching, a worker already
                                                         holding BATCH_MAX items)
    drain failed - <reason>
    warning - no launch marker for session <id>, ...    (with --resume-me: close paused by hand)
"""
import argparse
import base64
import contextlib
import glob
import importlib.util
import json
import os
import re
import sys
import threading
import time
import uuid
from collections import Counter, namedtuple
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait as futures_wait
from datetime import datetime, timedelta, timezone

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(SCRIPT_DIR)
PLUGIN_ROOT = os.path.dirname(os.path.dirname(SKILL_DIR))
sys.path.insert(0, SCRIPT_DIR)
from provider_base import (ProviderError, ListingSkipped, ProviderBase, HANDED, named_account, band_rank,  # noqa: E402
                           received_dt, write_json_atomic, remove_older_than,
                           load_providers as base_load_providers, load_ack_ledger, _load_session_mgr,
                           bg_session, modes as session_modes)  # typed provider failure + self-addressed predicate + shared adapter loader + session-mgr's launcher and session modes
import drainer_config  # noqa: E402  (the shipped providers folder)
from drainer_config import read_config, provider_search_dirs, ensure_main_worktree  # noqa: E402  (shared reader + provider resolution + main-pinned config worktree)
import computers  # noqa: E402  (asking another computer to run this script, and what each last answered)
import headless  # noqa: E402  (the per-item headless AI calls and the background account's usage breaker)
import judging  # noqa: E402  (triage, the security screen, and the verdict cache)
import opening  # noqa: E402  (the gate a session's work passes while a session mode is on)
import pending  # noqa: E402  (the on-disk list of judged items waiting for a worker)
import keeper  # noqa: E402  (the long-running dispatch loop and feed thread the scheduled task starts)
import launching  # noqa: E402  (opening a worker, resuming a session, and the wake note)
import provider_base  # noqa: E402  (load_seen and live_agent, which several modules call)
import provider_health  # noqa: E402  (provider health records and the diagnostic sessions they open)
import reconcile  # noqa: E402  (re-queueing unfinished items and closing finished workers)
import sessions  # noqa: E402  (what is open, what each session holds, and the seen records)
# A page-size ceiling for each provider's own API list call - not a per-cycle work throttle. There is
# no such throttle: every cycle enumerates everything currently eligible from every source, and the
# room for another worker (target_reviewable, and openings) is the only thing that gates how much of it
# actually gets dispatched (held items wait on the pending list). This constant only bounds how many rows
# one API call asks for, generous enough that a real inbox/board/channel backlog fits in a single page; if
# a source's backlog ever exceeds it, that source's overflow carries to the next cycle.
ENUMERATE_PAGE_SIZE = 500


# read_config / parse_provider_names live in drainer_config.py - shared with the digest launcher so
# the two entry points never drift on knob names or defaults (imported at the top of the file).


# ---------------------------------------------------------------------------- provider adapters

def load_providers(cfg, health):
    """Dynamically load each enabled provider's adapter from providers/<name>-adapter.py.

    The poller holds no provider mechanics; an adapter lives beside its prose provider doc and
    implements provider_base.ProviderBase. A provider enabled in config without an adapter is skipped.

    Adapter construction (`__init__` locates its helper .js/util) can raise ProviderError(kind=config)
    when a deploy is broken. That failure is isolated (recorded to health and skipped) so one mislocated
    helper never aborts the cycle for the other providers. The load/construct/configure mechanics are the
    shared `provider_base.load_providers`; this wrapper adds the poller's health accounting: a
    ProviderError or import failure records a health failure so the digest can surface a stuck provider,
    while a plain missing adapter (never enabled a matching adapter file) is only logged, not recorded.
    """
    def on_error(name, message, kind):
        if kind == "missing":
            print(f"(skipping provider '{name}': no poller adapter at providers/{name}-adapter.py "
                  f"or {cfg['local_dir']}/providers/{name}-adapter.py)")
        else:
            provider_health.record_health_failure(health, name, message, kind)
            print(f"(provider '{name}' failed to load [{kind}]: {message})")

    return base_load_providers(
        cfg["providers"], provider_search_dirs(drainer_config.PROVIDERS_DIR, cfg["local_dir"]), cfg=cfg, on_error=on_error)


# A `claude` command that exits partway through a token refresh leaves a temporary lock-owner file in its
# account's config dir. Every live session on the account slows down as these files pile up into the
# thousands. The age limit protects a refresh still running, whose own file is recent. The pattern matches only the leftovers: the lock itself,
# `.oauth_refresh.lock`, and its `.owner` file coordinate live refreshes.
LOCK_LEFTOVERS = ".oauth_refresh.lock.owner.tmp.*"
LOCK_LEFTOVER_MAX_AGE = 600


def sweep_lock_leftovers(home=None):
    """Clear old lock leftovers from every account's config dir (`~/.claude*`), printing the count."""
    home = glob.escape(home or os.path.expanduser("~"))
    removed = remove_older_than(os.path.join(home, ".claude*", LOCK_LEFTOVERS), LOCK_LEFTOVER_MAX_AGE)
    if removed:
        print(f"lock leftovers: removed {removed}.")


def _ack_item(it):
    """The item as the ack sweep reads it, stamped onto a needs-you item's captured record at dispatch
    (`ackItem`): the item exactly as enumerated, with triage's `_bucket`, `_kind`, `_sender`, `_chaser`
    and the `_screen` flag. Dispatch deletes the pending entry that held those verdicts, so this copy is
    what lets the sweep still watch a conversation whose worker took the item but never replied
    (ack_sweep.dispatched_items)."""
    return {"ackItem": json.loads(json.dumps(
        {k: v for k, v in it.items() if k not in ("_correspondent", "_conversationHolder", "_handTo")}, default=str))}


def launched_peer(title, hold, earlier=False):
    """A `claude agents`-shaped entry for a worker this pass launches, or one an `earlier` pass started
    that is still launching, which the pass's one scan may not list, so the workers decided after it list
    it in their duplicate checks too, with the account and computer its `hold` names. Its launch may yet fail, so
    the entry says so."""
    when = "from an earlier pass" if earlier else "this pass"
    return {"name": title, "pid": when, "kind": "background", "state": f"launching {when}, may not have started",
            "configDir": hold.get("configDir"), "computer": hold.get("computer")}


def _held_word(state):
    """The on-demand line's word for a conversation holder's state (the header's outcome lines). A
    handed-off session is live and can take the resume instruction, so it reads as an open worker."""
    return "paused" if state == "paused" else "open"


# An orphan that ended within this window dispatches ahead of every other source; an older one waits
# behind every other needs-you item, so a backlog of stale sessions comes back only once the current
# mail, Slack and Trello work is dispatched.
ORPHAN_RECENT = timedelta(days=7)


def order_needs(needs_you_items, now=None):
    """The needs-you dispatch order. Recent orphans (ended within ORPHAN_RECENT) come first, ahead of
    any priority band. Then every other source by band_rank (priority, level, referral - the queue
    policy defined once in provider_base) and `received`, descending. Older orphans come last. Each orphan
    group runs most recently ended first. An orphan with no readable time counts as recent."""
    now = now or datetime.now(timezone.utc)
    orphans = sorted((it for it in needs_you_items if it["_source"] == "orphan-sessions"),
                     key=lambda it: it.get("received") or "", reverse=True)
    other = sorted((it for it in needs_you_items if it["_source"] != "orphan-sessions"),
                   key=lambda it: (*band_rank(it), it.get("received") or ""), reverse=True)

    def recent(it):
        ended = received_dt(it)
        return ended is None or now - ended < ORPHAN_RECENT
    return ([it for it in orphans if recent(it)] + other + [it for it in orphans if not recent(it)])


# ---------------------------------------------------------------------------- workers on another computer
#
# The rules are in engine/poller-core.md, "Workers on another computer". This computer asks (dispatch_pass,
# refresh_computers), and the other one answers with the functions a local pass uses (answer_request).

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
STATUS_FRESH = timedelta(minutes=2)   # how old a status the crashed-session pass still goes by
RESEND_AFTER = timedelta(minutes=5)   # how long an unanswered launch waits before the same request goes again
REFUSED_FOR = timedelta(minutes=15)   # how long a computer whose launch failed gets nothing more
# Seconds a pass, which holds the dispatch lock, waits for an answer. The run goes on there after that: a later
# pass reads the next status, and asks again about a launch.
STATUS_TIMEOUT = 30
OPEN_TIMEOUT = 120
OPENS_DIR = "opens"   # each launch's request, on both computers, and on the one it opened on its result


def _open_file(runtime_dir, launch_id, kind="request"):
    return os.path.join(runtime_dir, OPENS_DIR, f"{launch_id}.{kind}.json")


def _moved(data, old_dir, new_dir):
    """`data` (a file's bytes) with every path into `old_dir` turned into one into `new_dir`, whichever way its
    slashes run and whether or not JSON has doubled them."""
    parts = [re.escape(part) for part in re.split(r"[\\/]+", old_dir) if part]
    new = new_dir.replace("\\", "/").encode("utf-8")
    old = r"[\\/]+".join(parts) + r"(?![\w.-])"
    return re.sub(old.encode("utf-8"), lambda _: new, data, flags=re.IGNORECASE)


def _item_files(runtime_dir, iid):
    """`{path under items/: base64}` for every file captured for an item, its attachments included."""
    items_dir = os.path.join(runtime_dir, "items")
    files = {}
    for path in glob.glob(os.path.join(glob.escape(items_dir), f"{glob.escape(iid)}.*")):
        inside = [os.path.join(d, n) for d, _, names in os.walk(path) for n in names] if os.path.isdir(path) else [path]
        for one in inside:
            with open(one, "rb") as f:
                files[os.path.relpath(one, items_dir).replace("\\", "/")] = base64.b64encode(f.read()).decode("ascii")
    return files


def own_status(runtime_dir):
    """What another computer's poller needs to know about this one, or None when the session scan failed."""
    agents = sessions.all_agents(runtime_dir)
    load = own_load(runtime_dir, agents)
    computers.add_reading(runtime_dir)
    if agents is None:
        return None
    serving, stopped = headless.account_states(runtime_dir)
    return {"at": datetime.now(timezone.utc).isoformat(), "runtime_dir": runtime_dir, "agents": agents,
            "accounts": serving, "stopped_accounts": stopped,
            "conversations": sessions.open_conversations(runtime_dir, agents),
            "items": list(sessions.worker_items(runtime_dir, sessions.live_session_ids(agents))),
            "queue": json.loads(sessions.seen_state("queue-list", runtime_dir).stdout), **load}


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
    write_json_atomic(path, json.loads(_moved(json.dumps(entry["item"]).encode("utf-8"), their_dir, runtime_dir)))
    return not getattr(sessions.seen_state("queue-add", runtime_dir, entry["source"], entry["id"], path), "returncode", 0)


def refresh_computers(cfg, merged=True):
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
    return {name for name, computer in wanted.items() if save_status(runtime_dir, name, (computers.ask(
        computer, ["--status"], {"taken": records.get(name, {}).get("taken") or []},
        timeout=STATUS_TIMEOUT) or {}).get("status"))}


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
    _write_holds(runtime_dir, drop)
    computers.forget(runtime_dir, name)
    print(f"{name} is no longer in the config: forgotten, and the items it held are on the digest queue.")


def _refused(record):
    """Whether a launch failed on the computer within REFUSED_FOR."""
    return bool(record.get("failed")) and datetime.now(timezone.utc) - datetime.fromisoformat(record["failed"]) < REFUSED_FOR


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


def openings(load, cpu_limit):
    """How many sessions may open at once on a computer with this load (own_load): as many as fit under the CPU
    limit and leave ROOM_MEMORY_GB free, by the guess at what each takes."""
    if load["cpu"] is None or load.get("stuck") != 0:
        return 0
    free = min(load["free_physical_gb"], load["free_commit_gb"]) - ROOM_MEMORY_GB
    return max(0, int(min((cpu_limit - load["cpu"]) / SESSION_CPU, free / SESSION_MEMORY_GB)))


def openings_there(record):
    """How many sessions may open at once on another computer, by its saved record."""
    return 0 if _refused(record) else openings(record["status"], CPU_LIMIT_THERE)


def launching_on(entries):
    """The other computers that in-flight records say are opening a worker."""
    return {entry["computer"] for entry in entries if entry.get("slot") and entry.get("computer")}


def load_text(load):
    """A computer's load, for a summary line."""
    cpu = "CPU still being measured" if load["cpu"] is None else f"CPU {load['cpu']:.0f}%"
    stuck = f", {load['stuck']} stuck starting" if load.get("stuck") else ""
    return f"{cpu}, {min(load['free_physical_gb'], load['free_commit_gb']):.1f} GB free{stuck}"


def resume_crashed_there(cfg, agents):
    """Have each other computer list the sessions that crashed on it, and resume at most one when it has room and
    Russell has room for another session waiting. The listing also keeps idle sessions there alive and
    delivers the wake notes owed there, so it runs either way."""
    runtime_dir = cfg["runtime_dir"]
    records = computers.load_all(runtime_dir)
    busy_computers = launching_on(load_launch_holds(runtime_dir, datetime.now(timezone.utc))["inflight"].values())
    wanted = sessions.waiting_room(sessions.waiting_count(agents), cfg) > 0 and not opening.modes_on()
    for name, computer in cfg["computers"].items():
        record = records.get(name) or {}
        room = (wanted and name not in busy_computers and computers.age(record) < STATUS_FRESH
                and "orphan-sessions" not in computer["skip_sources"] and openings_there(record) > 0)
        # A run longer than the wait goes on there, and the next status shows what it opened.
        computers.ask(computer, ["--once", "--source", "orphan-sessions", "--max-launches", int(room)])


def _saved_result(runtime_dir, launch_id):
    """What open_here saved for a launch: when it `began`, and its `result` once it ended. {} when it never began."""
    try:
        with open(_open_file(runtime_dir, launch_id, "result"), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def open_here(request, cfg, repo, config_repo):
    """Open the worker another computer's poller asked for, once per launch id, and return the answer:
    `result` ("launched", "handed" or "failed"), the `session`'s id, and a fresh `status`. A request sent again
    waits for the first to finish and gets its answer. A launch that failed because its account can't take work
    here has `account_stopped`."""
    runtime_dir = cfg["runtime_dir"]
    result_file = _open_file(runtime_dir, request["launch"], "result")
    remove_older_than(os.path.join(glob.escape(os.path.dirname(result_file)), "*.json"), 60 * 24 * 3600)
    lead = request["items"][0]["_id"]
    lock = keeper.InstanceLock(_open_file(runtime_dir, request["launch"], "lock"))
    if not lock.acquire(timeout=OPEN_TIMEOUT):
        raise RuntimeError("an earlier try at this launch is still running")

    def receipt(since):
        """The session a launch since then left a receipt for."""
        ident, written = sessions.session_guid(runtime_dir, lead)
        return ident if ident and written >= since else None

    def left_by(since):
        """What the launch behind that receipt did, as spawn_worker returns it."""
        ident = receipt(since)
        return HANDED if ident and ident == request["items"][0].get("_handTo") else bool(ident)

    try:
        done = _saved_result(runtime_dir, request["launch"])
        if not done:
            done = {"began": time.time()}
            write_json_atomic(result_file, done)
        if "result" not in done:
            # A receipt already there is from a try that ended before it saved its result.
            spawned, error = left_by(done["began"]), None
            if not spawned and (account := request.get("account")) and not _serves_here(account, runtime_dir):
                error = f"the {account} account isn't registered here, is out of usage, or is signed out"
                done["account_stopped"] = True
            elif not spawned:
                try:
                    spawned = _spawn_requested(request, cfg, repo, config_repo)
                except Exception as e:
                    spawned, error = left_by(done["began"]), f"{type(e).__name__}: {e}"
            done.update(result="handed" if spawned == HANDED else "launched" if spawned else "failed",
                        session=receipt(done["began"]), error=error)
            write_json_atomic(result_file, done)
            if done["result"] != "handed":
                computers.measure_afresh(runtime_dir)
    finally:
        lock.release()
    return {**done, "status": own_status(runtime_dir)}


def _serves_here(account, runtime_dir):
    """Whether another computer's item on `account` can run here. A name nobody registered here can't: session-mgr
    would run it on the general account."""
    try:
        return named_account({"account": account}) is not None and headless.can_serve(account, runtime_dir)
    except ValueError:  # a mistake in the names file, which the status reports
        return False


def _spawn_requested(request, cfg, repo, config_repo):
    """Write a request's item files and acknowledgement entries here, and run spawn_worker on them."""
    runtime_dir = cfg["runtime_dir"]
    for name, data in request["files"].items():
        path = os.path.join(runtime_dir, "items", name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(_moved(base64.b64decode(data), request["runtime_dir"], runtime_dir))
    for key, entry in request["acks"].items():
        entry_file = _open_file(runtime_dir, request["launch"], "ack")
        write_json_atomic(entry_file, entry)
        sessions.seen_state("ack-set", runtime_dir, key, entry_file)
    (iid, json_file, item), *batch = [(it["_id"], os.path.join(runtime_dir, "items", f"{it['_id']}.json"), it)
                                      for it in request["items"]]
    spawned = launching.spawn_worker(iid, json_file, repo, runtime_dir, request["model"], cfg["local_dir"], config_repo, item,
                           batch=batch, **request["spawn"])
    if spawned == HANDED:  # as dispatch_pass's `handed` stamps the asking computer's copy
        launching.stamp_item_fields(json_file, conversationKey=request["spawn"]["work"])
    return spawned


def _desktop():
    """session-mgr's desktop_launch when this process is outside the signed-in desktop, as an SSH login is,
    else None. A session started out there couldn't open its browser."""
    module = _load_session_mgr("desktop_launch")
    return module if module._outside_desktop(os.getpid()) else None


def answer_request(args, repo):
    """Answer --status, --stop or --open. They read the config as the checkout holds it, all but --open's
    worker, since only `runtime_dir` matters to the others and --status runs every minute."""
    runtime_dir = read_config(repo)["runtime_dir"]
    request = computers.read_request(args.open or "-")
    if args.open not in (None, "-"):
        os.remove(args.open)
    if args.status:
        for iid in request.get("taken") or []:
            sessions.seen_state("queue-clear", runtime_dir, iid)
        computers.answer({"status": own_status(runtime_dir)})
    elif args.stop:
        agent = provider_base.live_agent(request["session"], sessions.all_agents(runtime_dir))
        computers.answer({"stopped": bool(agent) and reconcile.stop_finished_worker(
            agent, datetime.fromisoformat(request["finished_at"]))})
    elif "result" not in _saved_result(runtime_dir, request["launch"]) and (desktop := _desktop()):
        path = _open_file(runtime_dir, request["launch"])
        write_json_atomic(path, request)
        code, output = desktop.submit(["--repo", repo, "--open", path], os.path.abspath(__file__))
        print(output)
        # Nothing ran, now or at an earlier try, so this launch has failed; anything else unanswered may have
        # opened a session.
        if (code == desktop.NOTHING_LAUNCHED and output.startswith("desktop_launch:")
                and not _saved_result(runtime_dir, request["launch"])):
            computers.answer({"result": "failed", "error": output})
    else:
        lock = keeper.InstanceLock(os.path.join(runtime_dir, "config.lock"))
        lock.acquire(timeout=OPEN_TIMEOUT)  # launches come several at once, and each updates the one main worktree
        try:
            config_repo = ensure_main_worktree(repo)
            cfg = read_config(config_repo, runtime_root=repo)
        finally:
            lock.release()
        computers.answer(open_here(request, cfg, repo, config_repo))


def collect_new(provider, cfg):
    """Enumerate a provider, stamp ids/source, drop already-seen (under its id or a legacy id); return
    (new_items, total, seen)."""
    raw = provider.enumerate(ENUMERATE_PAGE_SIZE)
    seen = provider_base.load_seen(cfg["runtime_dir"], provider.name)
    new = []
    for it in raw:
        it["_id"] = provider.stable_id(it)
        it["_source"] = provider.name
        if account := provider.account_for(it):
            it["account"] = account
        if not provider.recorded(it, seen):
            new.append(it)
    return new, len(raw), seen


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--channel", help="drain only this Slack DM or group DM id, on demand")
    ap.add_argument("--now", action="store_true", help="with --channel: open its worker whether or not there is room")
    ap.add_argument("--resume-me", action="store_true",
                    help="with --channel: a launched worker resumes the calling Claude session when done")
    ap.add_argument("--feed", action="store_true",
                    help="one discovery cycle that fills the pending list and opens no workers (the keeper's feed)")
    ap.add_argument("--once", action="store_true", help="one discovery cycle, then one dispatch pass")
    ap.add_argument("--source", help="with --once: run this source alone, on this computer alone")
    ap.add_argument("--max-launches", type=int, metavar="N",
                    help="with --once: open at most N workers, here, whether or not there is room")
    ap.add_argument("--status", action="store_true", help="answer with this computer's sessions, held items and load")
    ap.add_argument("--open", nargs="?", const="-", metavar="REQUEST", help="open the worker the request describes")
    ap.add_argument("--stop", action="store_true", help="stop the worker the request names, if its work is done")
    args = ap.parse_args()
    if (args.now or args.resume_me) and not args.channel:
        ap.error("--now and --resume-me apply to an on-demand --channel run")
    if (args.source or args.max_launches is not None) and not args.once:
        ap.error("--source and --max-launches apply to a --once run")
    asked = args.status or args.open or args.stop
    if asked or args.source:  # an SSH login's output is in the Windows code page, which can't hold every title
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if sum(map(bool, (args.dry_run, args.channel, args.feed, args.once, args.status, args.open, args.stop))) > 1:
        ap.error("--dry-run, --channel, --feed, --once, --status, --open and --stop are separate modes; pass at most one")
    if asked:
        answer_request(args, os.path.abspath(args.repo))
        return
    if args.source and (desktop := _desktop()):  # it may start sessions
        code, output = desktop.submit(sys.argv[1:], os.path.abspath(__file__))
        print(output)
        computers.answer({"code": code})
        return
    if not (args.dry_run or args.channel or args.feed or args.once):
        serve(os.path.abspath(args.repo))
        return
    launcher_id = os.environ.get("CLAUDE_CODE_SESSION_ID") if args.resume_me else None
    if args.resume_me and not launcher_id:
        ap.error("--resume-me runs from inside the launching session via the Bash tool, so "
                 "$CLAUDE_CODE_SESSION_ID names the session to resume; it is not set here.")
    # source_repo is the real repo: runtime state, worker/triage cwd, and the git origin main is
    # fetched from live there. config_repo is the drainer-owned worktree pinned to origin/main that all
    # CONFIG is read from, so a feature branch left checked out at the real repo root can't make the
    # poller act on stale config. On any git failure ensure_main_worktree returns source_repo (fail-safe).
    source_repo = os.path.abspath(args.repo)
    if not (args.dry_run or args.channel):
        sweep_lock_leftovers()  # first, so a cycle that fails later has still swept
    config_repo = ensure_main_worktree(source_repo)
    repo = source_repo  # worker/triage/resume cwd stays the real repo (keeps machine-local settings)
    cfg = read_config(config_repo, runtime_root=source_repo)
    enabled = set(cfg["providers"])
    if args.source:
        cfg["providers"] = [name for name in cfg["providers"] if name == args.source]
        cfg.pop("computers")  # the poller that asked for this run is the one that asks the others
    if args.max_launches is not None:
        cfg["max_launches"] = args.max_launches

    health = provider_health.load_health(cfg["runtime_dir"])

    providers = load_providers(cfg, health)
    if args.channel:
        providers = [p for p in providers if p.name == "slack"]
        if not providers:
            print(f"on-demand: drain failed - the slack provider is not enabled, so {args.channel} was not checked.")
            return
    if not providers:
        print("No providers with a poller adapter are enabled; nothing to do.")
        if not args.dry_run:
            provider_health.record_heartbeat(health)  # ran a full live cycle (just nothing to drain)
            provider_health.save_feed_health(cfg["runtime_dir"], health)  # persist any config-load failures recorded above
        return

    # One live-session scan for the whole cycle: reconcile reads it to spot workers that never finished,
    # and the dry-run report and an on-demand run's nothing-new check read it too (every dispatch pass
    # takes its own scan). Runs BEFORE the enumerate,
    # so anything reconcile re-queues is picked up in this same cycle.
    agents = sessions.all_agents(cfg["runtime_dir"])
    live = sessions.live_session_ids(agents)
    if not args.channel:
        unhandled = reconcile.reconcile_unhandled(cfg["runtime_dir"], cfg, providers, dry_run=args.dry_run, live=live)
        try:
            finished = reconcile.close_finished_workers(cfg["runtime_dir"], providers, agents, dry_run=args.dry_run,
                                              others=cfg.get("computers"))
        except Exception as e:  # closing stale workers is housekeeping; it never costs the cycle its drain
            print(f"finished-worker check FAILED - {e}. Skipped this cycle.")
            finished = 0
        if args.dry_run:
            print(f"DRY-RUN - reconcile would re-queue {unhandled} unhandled item(s) "
                  f"and stop {finished} finished worker(s).")
        elif cfg.get("computers"):
            # Beside the cycle, since it can take minutes; the process stays until it ends.
            threading.Thread(target=resume_crashed_there, args=(cfg, agents), name="drainer-crashed").start()

    # --- enumerate ALL providers first, accumulate into one global list ---
    # Each provider's enumerate is isolated: a failure (expired creds, network/API blip) is caught,
    # recorded to provider-health.json, and the loop continues so the OTHER providers still drain this
    # cycle. A transient auth failure waits for the daily digest to surface it; a config-kind failure (a
    # broken deploy that won't self-heal, e.g. a missing dependency), or an auth failure a provider's OWN
    # transport already tried and failed to self-heal (kind="auth-unrecoverable" - see slack-adapter.py),
    # gets an immediate diagnostic session instead.
    # offered: per source that listed cleanly, the ids it offered as new, which is what keeps that source's
    # items on the pending list (see feed_pending).
    all_new, seen_by_source, totals, offered = [], {}, {}, {}
    for provider in providers:
        try:
            new, total, seen = collect_new(provider, cfg)
        except ListingSkipped as e:
            # A self-throttled source didn't list: it stays out of `offered`, so its pending entries are kept
            # as they are (see feed_pending), and nothing failed, so its health is left alone.
            print(f"{e}.")
            continue
        except ProviderError as e:
            if args.channel:  # the scheduled cycle owns health records and diagnostics
                print(f"on-demand: drain failed - {provider.name} enumerate: {e}")
                return
            provider_health.record_health_failure(health, provider.name, str(e), e.kind)
            print(f"{provider.name}: enumerate FAILED [{e.kind}] - {e}. Skipping; other providers continue.")
            # A config-kind failure (broken deploy, e.g. a missing npm dependency) will fail every cycle
            # until a human fixes it, so surface it with an immediate diagnostic session rather than leaving a
            # dark source for the once-a-day digest to notice. Gated by a small consecutive-failure
            # threshold (a single blip mid-update self-clears) and an hourly per-provider cooldown.
            if (e.kind == "config" and not args.dry_run
                    and health[provider.name]["consecutive_failures"] >= provider_health.CONFIG_FAILURE_ALERT_THRESHOLD
                    and provider_health.config_alert_due(health, provider.name)):
                provider_health.spawn_provider_config_diagnostic(provider.name, str(e), repo,
                                                  cfg["runtime_dir"], cfg["worker_model"])
                health[provider.name]["last_config_alert_ts"] = datetime.now(timezone.utc).isoformat()
            # kind="auth-unrecoverable" means the PROVIDER'S OWN transport already attempted its own
            # self-heal (e.g. slack.js re-deriving its token from an authenticated browser session) and it
            # still didn't clear the failure - a stronger signal than an ordinary auth blip, since an
            # active fix was already tried. Most providers never raise this kind at all (their auth
            # failures behave exactly as before this existed); same threshold/cooldown shape as config.
            elif (e.kind == "auth-unrecoverable" and not args.dry_run
                    and health[provider.name]["consecutive_failures"] >= provider_health.AUTH_FAILURE_ALERT_THRESHOLD
                    and provider_health.auth_alert_due(health, provider.name)):
                provider_health.spawn_provider_auth_diagnostic(provider.name, str(e), repo,
                                                cfg["runtime_dir"], cfg["worker_model"])
                health[provider.name]["last_auth_alert_ts"] = datetime.now(timezone.utc).isoformat()
            continue
        except Exception as e:  # unexpected adapter fault - still isolate it, never abort the cycle
            if args.channel:
                print(f"on-demand: drain failed - {provider.name} enumerate: {e}")
                return
            provider_health.record_health_failure(health, provider.name, str(e), "unknown")
            print(f"{provider.name}: enumerate FAILED [unknown] - {e}. Skipping; other providers continue.")
            continue
        provider_health.record_health_ok(health, provider.name)
        if not args.dry_run:
            for it in provider.skipped():  # never judged or queued; a failed clear lists again next cycle
                provider.clear(it)
        if args.channel:
            # A thread item's channelType is "thread", so this keeps the DM's top level alone (the header
            # says where thread replies go).
            new = [it for it in new
                   if it.get("channel") == args.channel and it.get("channelType") in ("im", "mpim")]
        seen_by_source[provider.name] = seen
        totals[provider.name] = total
        offered[provider.name] = {it["_id"] for it in new}
        all_new.extend(new)
        if not new:
            print(f"{provider.name}: {total} enumerated, 0 new.")
    # Only a scheduled live cycle saves provider health and the heartbeat; a dry-run, often run from a
    # shell without the User-scope creds, would log false failures.
    if not args.dry_run and not args.channel:
        provider_health.record_heartbeat(health)  # a full live cycle ran
        provider_health.save_feed_health(cfg["runtime_dir"], health)  # persist this cycle's per-provider outcomes

    if args.channel and not all_new:
        # Nothing new to pick up, but a worker an earlier cycle launched may still hold the conversation's
        # waiting messages: the drain finishes only when that worker's reply goes out.
        if live is None:
            print(f"on-demand: held - the session scan failed, so a worker on {args.channel} can't be ruled out; "
                  "retry shortly.")
            return
        # The DM's top level is this conversation (the header says what a thread worker holds).
        key = providers[0].conversation_key({"channel": args.channel})
        holder = sessions.open_conversations(cfg["runtime_dir"], agents).get(key)
        if holder:
            print(f"on-demand: held behind {_held_word(holder[1])} worker {holder[0]} "
                  f"on {args.channel}.")
        else:
            print(f"on-demand: nothing to drain in {args.channel}.")
        return

    prov = {p.name: p for p in providers}  # name -> adapter

    def finish_feed(keep, drop):
        """The end of a live feed cycle: update the pending list, have the modes that are on judge what it
        now holds, and with --once dispatch it."""
        feed_pending(cfg["runtime_dir"], offered, enabled, keep, drop)
        opening.judge_pending(order_needs(pending.load_all(cfg["runtime_dir"])), prov, cfg, repo)
        if args.once:
            run_dispatch(cfg, prov, repo, config_repo)

    if not all_new:
        print("0 new items across all sources. Nothing to dispatch.")
        if not args.dry_run and not args.channel:
            finish_feed([], [])
        return

    # --- deterministic pre-triage rules ---
    # (1) every active Trello card is always needs-you - see comments below for why
    # (2) junk-bucket items from outlook-graph-junk silently record as seen (already correctly filed)
    pre_triaged = []
    correctly_junked = []
    ai_triage = []
    for it in all_new:
        if it["_source"] == "trello":
            # The adapter only enumerates cards in play - Start now-or-earlier, or no Start at all.
            # A started card's moment has arrived ("the Start date IS the queue"); a Start-less card is on
            # the board precisely because it needs a look - at minimum to give it a Start - so it must not
            # be sidelined to the digest. Either way the answer is needs-you, so skip the AI call: it's a
            # tautology the model sometimes gets wrong (it mis-filed Start-less cards to fyi).
            it["_bucket"], it["_kind"] = "needs-you", "work"
            it["_complexity"] = "simple"
            pre_triaged.append(it)
        elif it["_source"] == "orphan-sessions":
            # An orphaned session unconditionally needs resuming - no judgment to make, so
            # this skips the AI call the same way trello's started cards do.
            it["_bucket"], it["_kind"] = "needs-you", "resume"
            it["_complexity"] = "simple"
            pre_triaged.append(it)
        elif it["_source"] == "physical-task":
            # enumerate() only returns a task that's both due and has a real free gap in front of it
            # right now - by construction that's always "go do this," so there's nothing for the AI
            # triage call to judge (same tautology as trello/orphan-sessions above).
            it["_bucket"], it["_kind"] = "needs-you", "work"
            it["_complexity"] = "simple"
            pre_triaged.append(it)
        elif judging.reuse_pending_verdicts(cfg["runtime_dir"], it, drop_changed=not args.dry_run):
            pre_triaged.append(it)  # judged in an earlier cycle and still waiting for a worker
        else:
            ai_triage.append(it)

    # --- one combined triage call over all sources (remaining items) ---
    if ai_triage:
        # Dry-run reads the verdict cache and the backoff but never writes either, like every other state file.
        cache = judging.VerdictCache(cfg["runtime_dir"], persist=not args.dry_run)
        breaker = headless.UsageBreaker(cfg["runtime_dir"], persist=not args.dry_run)
        now = datetime.now(timezone.utc)
        cache.prune(seen_by_source, now)
        breaker.check(now)
        verdicts, triage_unavailable_ids, screen_verdicts, screen_unavailable_ids = judging.judge_items(
            ai_triage, repo, cfg, prov, cache, breaker)
        cache.save()
    else:
        verdicts, triage_unavailable_ids = {}, set()
        screen_verdicts, screen_unavailable_ids = {}, set()
    # Held this cycle: no triage verdict, OR unscreened. Unscreened is fail-closed - an item the screen
    # couldn't judge waits rather than being dispatched, so nothing acts on content that wasn't screened.
    unjudged = triage_unavailable_ids | screen_unavailable_ids
    for it in ai_triage:
        if it["_id"] in unjudged:
            continue  # excluded from all_new below, retried next cycle
        judging.apply_triage(it, verdicts.get(it["_id"], {"bucket": "needs-you", "kind": "reply"}))  # unjudged triage -> act (fail-safe)
        judging.apply_screen(it, screen_verdicts.get(it["_id"]))  # a flag forces needs-you (strips autonomy)
        judging.apply_slack_overrides(it)  # known-contact junk -> needs-you; phishing kind cleared (Slack-only)
    if unjudged:
        all_new = [it for it in all_new if it["_id"] not in unjudged]
        n_screen_only = len(screen_unavailable_ids - triage_unavailable_ids)
        print(f"  {len(unjudged)} item(s) held this cycle (triage unavailable: {len(triage_unavailable_ids)}, "
              f"unscreened: {n_screen_only}); will retry next cycle.")
    if pre_triaged:
        print(f"  {len(pre_triaged)} item(s) judged without an AI call (Trello, orphan sessions, physical tasks "
              "by rule; anything already on the pending list by its stored verdicts)")

    # Split off the Junk-folder items AFTER triage and screening: they never dispatch. Genuine junk (and
    # anything the screen flagged) stays put, recorded seen with zero noise (no capture, no queue-add);
    # misfiled mail is un-junked below and the inbox provider works it from there.
    correctly_junked, to_rescue, needs_and_others = judging.split_junk_items(all_new)

    # --- split: needs-you (globally ordered), auto-handle (own worker), others (digest) ---
    # needs-you and auto-handle items go to the pending list for the dispatch loop (dispatch_pass), which
    # orders them; others are queued for the digest right here, since they open no worker.
    needs = order_needs([it for it in needs_and_others if it["_bucket"] == "needs-you"])
    auto = [it for it in needs_and_others if it["_bucket"] == "auto-handle"]
    others = [it for it in needs_and_others if it["_bucket"] not in ("needs-you", "auto-handle")]

    if args.dry_run:
        waiting = sessions.waiting_count(agents)
        load = own_load(cfg["runtime_dir"], agents)
        room = openings(load, CPU_LIMIT_HERE)
        active_correspondents = sessions.open_correspondents(cfg["runtime_dir"], live)
        open_convs = sessions.open_conversations(cfg["runtime_dir"], agents)
        claimed_convs = set()

        def print_route(it, key):
            """Print the conversation-routing action for an item, True when it takes one."""
            route = sessions.conversation_route(key, open_convs, claimed_convs, bool(it.get("_screen")))
            if route:
                holder = open_convs.get(key, ("",))[0]
                action = {"hold": "HOLD (same conversation)",
                          "paused": f"HOLD (paused worker {holder} holds the conversation)",
                          "handoff": f"HOLD (handed-off session {holder} holds the conversation)",
                          "forward": f"FORWARD to the live worker {holder}"}[route]
                print(f"    [{it['_source']:20}] {it['_id']}  ->  {action}\n"
                      f"        {it.get('received')} | {it.get('from')} | {it.get('subject')}")
            return bool(route)

        counts = {b: sum(1 for it in all_new if it["_bucket"] == b)
                  for b in ("needs-you", "auto-handle", "fyi", "junk")}
        total_all = sum(totals.values())
        buf = "session scan failed" if waiting is None else f"{waiting}/{cfg['target_reviewable']} waiting"
        print(f"DRY-RUN - {len(all_new)} new of {total_all} across {len(providers)} source(s) | "
              f"{counts['needs-you']} needs-you, {counts['auto-handle']} auto-handle, "
              f"{counts['fyi']} fyi, {counts['junk']} junk ({len(correctly_junked)} correctly-filed junk) | "
              f"{buf}; this computer: {load_text(load)}")
        work_modes, held_by_mode = opening.modes_on(), {}
        for it in auto + needs:
            it["_modeVerdicts"] = pending.mode_verdicts(cfg["runtime_dir"], it)
            if why := opening.held_by(it, work_modes):
                held_by_mode[it["_source"], it["_id"]] = (it, why)
        if held_by_mode:
            print("  held by a session mode until it ends:")
            for it, why in held_by_mode.values():
                print(f"    [{it['_source']:20}] {it['_id']}  ->  HOLD "
                      f"({'; '.join(f'{name} mode: {reason}' for name, reason in why.items())})\n"
                      f"        {it.get('received')} | {it.get('from')} | {it.get('subject')}")
        auto, needs = ([it for it in group if (it["_source"], it["_id"]) not in held_by_mode]
                       for group in (auto, needs))
        if auto:
            print("  auto-handle (autonomous worker):")
            kept = min(len(needs), sessions.waiting_room(waiting, cfg)) if waiting == 0 else 0  # for needs-you, first then
            for it in auto:
                c = sessions.hold_identity(prov[it["_source"]], it)
                if c:
                    active_correspondents.add(c)  # a same-cycle needs-you item sharing it waits behind it
                model = cfg["worker_model_complex"] if it["_complexity"] == "complex" else cfg["worker_model"]
                opens = room > kept
                room -= opens
                action = f"spawn auto-worker [{it['_complexity']} -> {model}]" if opens else "HOLD (no room)"
                print(f"    [{it['_source']:20}] {it['_id']}  ->  {action}\n"
                      f"        {it.get('received')} | {it.get('from')} | {it.get('subject')}")
        if to_rescue:
            print("  misfiled in Junk -> un-junk to the Inbox (no worker; the inbox provider takes it from there):")
            for it in to_rescue:
                print(f"    [{it['_bucket']:9}] {it['_id']}\n"
                      f"        {it.get('from')} | {it.get('subject')}")
        print("  needs-you (recent orphan-sessions first, then priority band, then level band, then referral band, "
              "then newest-first, then older orphan-sessions):")
        slots = min(sessions.waiting_room(waiting, cfg), room)
        for it in needs:
            key = prov[it["_source"]].conversation_key(it)
            if print_route(it, key):
                continue
            corr = sessions.hold_identity(prov[it["_source"]], it)
            corr_held = sessions.held_for_correspondent(corr, active_correspondents)
            held = corr_held or slots <= 0
            if not held:
                slots -= 1
                if corr:
                    active_correspondents.add(corr)
                if key and not it.get("_screen"):  # as in a real cycle, a flagged item's worker claims nothing
                    claimed_convs.add(key)
            hold_label = ("HOLD (same correspondent)" if corr_held else
                          "HOLD (session scan failed)" if waiting is None else
                          "HOLD (no room)" if sessions.waiting_room(waiting, cfg) > 0 else
                          "HOLD (enough waiting for Russell)")
            if it["_source"] == "orphan-sessions":
                action = hold_label if held else "resume in background, then send any wake note it is owed"
                print(f"    [{it['_source']:20}] {it['_id']}  ->  {action}\n"
                      f"        {it.get('received')} | cwd={it.get('cwd')} | session={it.get('session_id')}")
                continue
            model = cfg["worker_model_complex"] if it["_complexity"] == "complex" else cfg["worker_model"]
            action = hold_label if held else f"spawn worker [{it['_complexity']} -> {model}]"
            flag = f"  ⚠ SCREEN-FLAGGED: {it['_screen'].get('reason')}" if it.get("_screen") else ""
            print(f"    [{it['_source']:20}] {it['_id']}  ->  {action}{flag}\n"
                  f"        {it.get('received')} | {it.get('from')} | {it.get('subject')}")
        if others:
            print("  others -> digest (fyi/junk archived at triage where the provider supports it):")
            for it in others:
                # A provider that overrides clear() archives its fyi/junk at triage; the default returns
                # None. Introspect the override (never CALL clear here, since dry-run touches nothing) so
                # the report shows which items would leave the inbox.
                archive = " +archive" if type(prov[it["_source"]]).clear is not ProviderBase.clear else ""
                print(f"    [{it['_bucket']:9}] [{it['_source']:20}] {it['_id']}{archive}\n"
                      f"        {it.get('from')} | {it.get('subject')}")
        teams_others = [it for it in others if it["_source"] == "teams"]
        if teams_others:
            print(f"  teams mark-read batch (dry-run): {len(teams_others)} conv(s): "
                  + ", ".join(it.get("convId") or it["_id"] for it in teams_others))
        return

    queued, poll_cleared = 0, 0
    # An on-demand --channel run's outcome lines, printed at the end (see the header).
    on_demand = [f"filed {it['_id']} as {it['_bucket']} (nothing waits on Russell)" for it in others]
    on_demand += [f"held {iid} - triage or screen unavailable, retry shortly" for iid in unjudged]
    for it in others:
        provider = prov[it["_source"]]
        iid = it["_id"]
        json_file = launching.capture_item(provider, it, cfg["runtime_dir"])
        sessions.seen_state("queue-add", cfg["runtime_dir"], it["_source"], iid, json_file)
        sessions.seen_state("record", cfg["runtime_dir"], it["_source"], iid, it["_bucket"])
        queued += 1
        # Archive the source NOW, once it's an fyi/junk item safely in the digest queue and recorded seen,
        # so mail Russell has effectively already dispositioned leaves his inbox at triage instead of
        # sitting there as noise until the digest. Done last, so a failed/absent clear never loses the
        # item (it's already queued). A provider without a safe poll-time archive returns None and leaves
        # the item in the inbox for the digest to clear on approval. The digest re-runs the provider CLEAR
        # on approval regardless: an already-archived message re-archives to a harmless no-op, and a
        # provider that couldn't archive here gets its real clear then. The archived message is gone from
        # the inbox, so reconcile reads it as handled too: the queue-guard and the archive both keep it
        # from re-queuing.
        if provider.clear(it):
            poll_cleared += 1

    # Correctly-junked items from outlook-graph-junk (already in the right place) are recorded as
    # seen with NO capture and NO queue-add - they generate zero noise and never surface to the user.
    correctly_junked_count = 0
    for it in correctly_junked:
        iid = it["_id"]
        sessions.seen_state("record", cfg["runtime_dir"], it["_source"], iid, "junk")
        correctly_junked_count += 1

    # Misfiled Junk items: un-junk into the Inbox, where the outlook-graph provider enumerates them as
    # ordinary new messages. Recorded seen only once the un-junk succeeded, so a failure leaves the item
    # in Junk and unrecorded, and the next cycle retries it (its verdicts read back from the cache).
    rescued_count = 0
    for it in to_rescue:
        if prov[it["_source"]].rescue(it):
            sessions.seen_state("record", cfg["runtime_dir"], it["_source"], it["_id"], "rescued")
            rescued_count += 1
        else:
            print(f"{it['_id']}: un-junk FAILED; left in Junk, retrying next cycle.")

    teams_others = [it for it in others if it["_source"] == "teams"]
    if teams_others and prov.get("teams"):
        launching.spawn_teams_mark_read(teams_others, prov["teams"], repo, cfg["runtime_dir"], cfg["worker_model"])

    print(f"queued {queued} for digest ({poll_cleared} archived at triage), "
          f"{correctly_junked_count} correctly-filed junk (no action), {rescued_count} un-junked to the Inbox.")

    if args.channel:
        # On demand, this run dispatches its own conversation's items, under the dispatch lock so it never
        # opens workers at the same time as the keeper's dispatch loop.
        with dispatch_lock(cfg["runtime_dir"]) as locked:
            if locked:
                dispatch_pass(cfg, prov, repo, config_repo, auto + needs, channel=args.channel, now=args.now,
                              launcher_id=launcher_id, on_demand=on_demand)
            else:
                on_demand.append("held - another drainer dispatch pass is running, retry shortly")
        for line in on_demand or [f"nothing to drain in {args.channel}."]:
            print(f"on-demand: {line}")
        return

    # An item whose triage or screen was unavailable this cycle leaves the list too: one already on it
    # came back to judging only because its listing changed, so its stored verdicts no longer cover what
    # it says, and it waits off the list (fail-closed) until a cycle can judge it.
    held_unjudged = [it for it in ai_triage if it["_id"] in unjudged]
    finish_feed(auto + needs, others + correctly_junked + to_rescue + held_unjudged)


# ---------------------------------------------------------------------------- pending list and dispatch

DISPATCH_LOCK_FILE = "dispatch.lock"
DISPATCH_LOCK_WAIT = 120  # seconds an on-demand run or a pass waits for another pass to finish


@contextlib.contextmanager
def dispatch_lock(runtime_dir, timeout=DISPATCH_LOCK_WAIT):
    """Held around every dispatch pass, so the keeper's loop and an on-demand run never open workers at
    the same moment from two views of the same sessions. Yields whether the lock was taken."""
    lock = keeper.InstanceLock(os.path.join(runtime_dir, DISPATCH_LOCK_FILE))
    got = lock.acquire(timeout=timeout)
    try:
        yield got
    finally:
        lock.release()


def feed_pending(runtime_dir, offered, enabled, keep, drop):
    """Bring the pending list in line with this cycle: store every needs-you and auto-handle item, and drop
    the ones this cycle judged as needing no worker.

    A source that listed cleanly (a key of `offered`) keeps an entry only while it still offers the item
    as new, so an entry goes once its item is dispatched, archived, or handled by hand. A source missing
    from `enabled` loses all its entries. A source still enabled that failed or skipped (ListingSkipped,
    a self-throttle) its listing this cycle keeps its
    entries as they were, verdicts and `_pendingSince` included, and they keep dispatching in rank order:
    a failed listing stops only the discovery of new items."""
    added = sum(pending.put(runtime_dir, it) for it in keep)
    removed = sum(pending.remove(runtime_dir, it["_source"], it["_id"]) for it in drop)
    entries = pending.load_all(runtime_dir)
    for source in {e["_source"] for e in entries}:
        if source in offered or source not in enabled:
            removed += pending.prune(runtime_dir, source, offered.get(source, set()), entries)
    print(f"pending list: {len(keep)} item(s) waiting for a worker ({added} new or changed), "
          f"{removed} entr(ies) removed.")


def run_dispatch(cfg, prov, repo, config_repo, items=None, log=None, leave_running=False):
    """One dispatch pass over `items` (the whole pending list when omitted), under the dispatch lock.
    `log` (the keeper's log) gets the pass's summary line, or the line saying it was skipped.
    `leave_running` (the keeper's passes) lets a slow launch run on past the pass (dispatch_pass)."""
    with dispatch_lock(cfg["runtime_dir"]) as locked:
        if not locked:
            skipped = "dispatch: another pass holds the dispatch lock; skipped."
            print(skipped)
            if log:
                log(skipped)
            return
        dispatch_pass(cfg, prov, repo, config_repo,
                      pending.load_all(cfg["runtime_dir"]) if items is None else items, log=log,
                      leave_running=leave_running)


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
# The most items one batch worker holds. A launch sweeps at most this many items sharing its conversation
# key into one batch. Forwarding into a live worker on a batch its provider named (batch_title) holds two
# kinds of item on the pending list: any item once that worker holds this many, until it ends, so one
# session's context stays bounded; and, for a source that holds by correspondent, an item whose hold
# identity has an open worker outside the batch, until that other worker ends.
BATCH_MAX = 25
# How many launches one dispatch pass runs at once. A launch spends nearly all its time waiting on
# `claude --bg` and the session scans around it, so launches overlap well; the cap keeps a pass with many
# launches from starting that many `claude` processes in one burst.
LAUNCH_PARALLEL = 5
# How long a keeper pass waits for its launches, from when it starts them, before it lets the ones still
# running run on and returns, so the next pass can run. The keeper's next pass takes them over (run_launches).
LAUNCH_WAIT = 60
# How long an in-flight record holds its launch's items, correspondents, conversation and computer after it was
# last stamped. Each keeper pass restamps its own launches and the leftovers it takes over, so this bounds
# the records of a keeper that exited, died, or ran no pass for this long. A record of a launch on another
# computer never lapses: that computer still has the answer (dispatch_pass asks again), so the record goes when
# the answer comes, or when the computer leaves the config.
INFLIGHT_MAX = timedelta(minutes=30)
_LAST_LOGGED_PASS = [None]  # the keeper's last logged pass summary, so an unchanged pass isn't logged again
# (job, future) for each launch a keeper pass stopped waiting for, until the next pass takes it over: the
# leftover list.
_IN_FLIGHT = []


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


def _write_holds(runtime_dir, change):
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
                _write_holds(runtime_dir, settle)
        except OSError as e:  # its record lapses after INFLIGHT_MAX instead
            print(f"{job.iid}: could not clear its in-flight record - {e}")


def _mark_in_flight(runtime_dir, jobs):
    """Write each job's in-flight record, stamped now."""
    _write_holds(runtime_dir, lambda holds, now: holds["inflight"].update(
        {j.iid: {**j.hold, "title": j.title, "since": now.isoformat()} for j in jobs}))


def run_launches(jobs, runtime_dir, tally, leave_running=False):
    """Start every job's launch, at most LAUNCH_PARALLEL at once, and finish each on the calling thread as
    its launch returns, so a slow launch never holds up the others' records. Only launches run on the pool,
    so every shared record (seen, the pending list, launch holds, source clears) is written by the thread
    holding the dispatch lock.

    The pass first takes over every launch on the leftover list (_IN_FLIGHT), and from then on finishes and
    counts them in `tally` exactly as it does its own. With `leave_running` (a keeper pass), each new
    launch's in-flight record is stamped in launch-holds.json (what it holds: dispatch_pass, which restamps
    the leftovers at its start), and the pass waits
    until LAUNCH_WAIT after it started its own launches; the launches still running then go back on the
    leftover list for the next pass. A leftover's wait ended with the pass that started it, so a pass
    finishes it once it has returned and never waits for it. Any other pass holds the dispatch lock until all its
    launches finish, so it stamps a record only for a launch on another computer, whose answer can be lost.
    Returns how many it left running."""
    waiting = {fut: job for job, fut in _IN_FLIGHT}
    _IN_FLIGHT.clear()
    if not jobs and not waiting:
        return 0
    # An installed session-mgr without its cross-process record lock (records_lock) can't take launches at
    # once without losing records, so its launches run one at a time, and none outlives its pass.
    parallel = LAUNCH_PARALLEL if hasattr(bg_session, "records_lock") else 1
    leave_running = leave_running and parallel > 1
    pool = ThreadPoolExecutor(max_workers=min(parallel, len(jobs) or 1))
    try:
        if any(job.hold.get("slot") and not job.hold.get("computer") for job in jobs):
            computers.measure_afresh(runtime_dir)
        if recorded := jobs if leave_running else [job for job in jobs if job.hold.get("computer")]:
            _mark_in_flight(runtime_dir, recorded)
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
        _IN_FLIGHT.extend((job, fut) for fut, job in waiting.items())
    return len(_IN_FLIGHT)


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


def dispatch_pass(cfg, prov, repo, config_repo, items, channel=None, now=False, launcher_id=None, on_demand=None,
                  log=None, leave_running=False):
    """Open workers for the top judged items, as many as the computers have room for. The only code that opens
    item workers.

    Drops any item already recorded seen from the pending list, sets aside the ones a session mode holds
    (opening.py; an on-demand --channel run is work someone asked for, so no mode holds its items), then
    reads every computer's sessions once and decides, item by item, auto-handle items and then needs-you items
    in order_needs order (needs-you first while nothing waits for Russell), while a computer has room, with
    the correspondent hold and the conversation routing applied to each item. Each launch takes its room, correspondent, conversation and
    batch as it is decided, so deciding stays in one thread and needs no launch to have finished. Then every
    decided launch runs together (run_launches).
    An item that opens a worker, or is handed to a live one, is recorded seen and leaves the pending list;
    a held item stays on it for the next pass. An item whose source isn't loaded this pass waits for a pass
    that has it. `channel`, `now`, `launcher_id` and `on_demand` carry an on-demand --channel run's flags
    and outcome lines. The pass ends with one summary line, printed, and written to `log` (the keeper's log)
    when given and the line differs from the last pass's.

    A keeper pass (`leave_running`) leaves slow launches running, and takes over the ones the pass before it
    left, finishing and counting them as its own (run_launches). Every pass, in any process, treats a launch
    still running by its in-flight record as one it decided itself: its items wait, and it holds its computer,
    correspondents and conversation.

    A pass asks each other computer for its status first, and `place` picks where each new worker opens. A
    launch on another computer sends it a saved request; one left without an answer is asked again, by the
    same request, so it opens one worker however often it is sent."""
    runtime_dir = cfg["runtime_dir"]
    on_demand = [] if on_demand is None else on_demand

    def note(line):
        print(line)
        if log:
            log(line)

    if _IN_FLIGHT:  # restamped first, so a leftover's record is fresh when this pass reads the holds
        _mark_in_flight(runtime_dir, [job for job, _ in _IN_FLIGHT])
    reached = refresh_computers(cfg, merged=config_repo != repo)  # the same when git failed (ensure_main_worktree)
    records = computers.load_all(runtime_dir)
    computers.add_reading(runtime_dir)
    started = datetime.now(timezone.utc)
    if not channel and launching.load_wake_notes_owed(runtime_dir):
        try:
            launching.deliver_wake_notes(runtime_dir, repo, sessions.all_agents(runtime_dir), started)
        except Exception as e:  # a bad owed entry never stops dispatch
            print(f"wake note: delivery failed - {e}. Dispatch continues.")

    # The dispatch lock makes this pass the only writer of needs-you and auto-handle seen records while it
    # runs, so one read of the seen record up front is the still-pending check for the whole pass.
    seen_by = {}
    fresh = []
    holds = load_launch_holds(runtime_dir, started)
    inflight = holds["inflight"].values()
    still_launching = {iid for entry in inflight for iid in entry.get("items") or []}
    # An on-demand run leaves these to the keeper, so its lines cover its own channel alone.
    unanswered = [entry for entry in inflight if not channel and entry.get("computer") in reached
                  and started - datetime.fromisoformat(entry["since"]) >= RESEND_AFTER]
    # The pass's outcome counts, for its summary line, including leftovers it finishes (run_launches).
    tally = Counter()
    stopped_here = {}  # each named account that can't take work on this computer, and why

    def account_serves(it, at):
        """Whether the account an item runs on can take work on the computer `at`, "" for this one."""
        account = named_account(it)
        return not account or (account in (records[at].get("status") or {}).get("accounts", ()) if at
                               else account not in stopped_here)

    def may_open(it, at):
        """Whether a new worker on `it` may open on the computer `at`, "" for this one, room aside."""
        return account_serves(it, at) and not (at and (
            it.get("needsThisComputer") or launcher_id or it["_source"] in cfg["computers"][at]["skip_sources"]))

    work_modes = [] if channel else opening.modes_on()
    mode_note = ("Russell asked for this work, so it goes ahead under any session mode that judges the work.\n" if channel
                 else "".join(f"{mode.title} mode's check already let this work through.\n" for mode in work_modes))
    for it in items:
        if it["_source"] not in prov:
            continue
        if it["_source"] not in seen_by:
            seen_by[it["_source"]] = provider_base.load_seen(runtime_dir, it["_source"])
        if prov[it["_source"]].recorded(it, seen_by[it["_source"]]):
            pending.remove(runtime_dir, it["_source"], it["_id"])
            continue
        if it["_id"] in still_launching:  # its launch is still running; it stays pending until that finishes
            tally["held_launching"] += 1
            on_demand.append(f"held {it['_id']} - its worker is still launching, retry shortly")
            continue
        if opening.held_by(it, work_modes):  # it stays pending until the mode ends
            tally["held_mode"] += 1
            continue
        try:
            if (account := named_account(it)) and not headless.can_serve(account, runtime_dir):
                stopped_here[account] = f"the {account} account is out of usage or signed out"
            stopped = not any(may_open(it, at) for at in ("", *reached)) and stopped_here[account]
        except ValueError as e:  # a mistake in the account names file, which the digest reports too
            stopped = str(e)
        if stopped:  # it stays pending until the account can serve again
            tally["held_account"] += 1
            on_demand.append(f"held {it['_id']} - {stopped}")
            continue
        fresh.append(it)
    # A pass with only launches left to take over or ask about again still runs, to finish them, and one whose
    # every item a mode or an account's limit holds still runs, to say so in its summary line.
    if not fresh and not _IN_FLIGHT and not unanswered and not (tally["held_mode"] or tally["held_account"]):
        print("dispatch: nothing pending.")  # printed only, so a quiet day's empty passes don't roll keeper.log over
        return 0

    def claim(kind, key):
        """Add one launch's claim to the shared record at once, so a pass that fails part way keeps it.
        Stamped when the launch finishes, so its LAUNCH_HOLD runs from when the worker exists."""
        _write_holds(runtime_dir, lambda holds, now: holds[kind].__setitem__(key, now.isoformat()))

    agents = sessions.all_agents(runtime_dir)
    live = sessions.live_session_ids(agents)
    # Launches still running whose session the scan doesn't list by name yet, so each is counted once.
    named = {(a.get("name") or "").strip() for a in agents or [] if a.get("pid")}
    unlisted = [entry for entry in inflight if not entry.get("title") or entry["title"] not in named]

    # None when the scan failed: fail closed, opening no new needs-you workers this pass.
    waiting = sessions.waiting_count(agents)
    alert = False
    if not channel:  # scan health and its diagnostic are the scheduled keeper's
        with provider_health.health_lock(runtime_dir):
            health = provider_health.load_health(runtime_dir)
            if waiting is None:
                fails = provider_health.record_scan_failure(health)
                if fails >= provider_health.SCAN_FAILURE_ALERT_THRESHOLD and provider_health.scan_failure_alert_due(health):
                    alert = True
                    health[provider_health.POLLER_KEY]["last_scan_failure_alert_ts"] = datetime.now(timezone.utc).isoformat()
                provider_health.save_health(runtime_dir, health)
            elif health.get(provider_health.POLLER_KEY, {}).get("tab_scan_consecutive_failures"):
                provider_health.record_scan_ok(health)
                provider_health.save_health(runtime_dir, health)
    # Launched after the health lock is released, since a launch can take a while. While a session mode that
    # judges the work is on, the repair waits, unasked, since the question is an AI call and this pass holds
    # the dispatch lock. The alert comes up again after its cooldown.
    if alert and not work_modes:
        provider_health.spawn_scan_diagnostic(repo, runtime_dir, cfg["worker_model"])

    # Ordered by order_needs: recent and older orphan-sessions bracket every other source, which runs by
    # band_rank (priority, level, referral - the queue policy defined once in provider_base) then
    # `received` date, descending. Only job-search cards carry a non-neutral value
    # in any band; email/Slack, ordinary Trello cards, and cold Director/VP-level job cards all sit at the
    # shared neutral ranks, so within a priority band those interleave purely by `received` date (an inbox
    # message's arrival time, or a card's rank date - trello-adapter's _rank_dt). Because level
    # leads referral, an IC-level job card drops below that neutral level and waits (a leadership role
    # without a referral is worked before an IC role even with one); within a level a 🤝 Referral card
    # lifts above and leads.
    needs = order_needs([it for it in fresh if it.get("_bucket") == "needs-you"])
    # auto-handle items get a worker too (they need a browser to act), but the worker acts and CLEARs the
    # source without ever waiting on Russell - so they resolve fast, and the count waiting for him, which
    # gates needs-you below, never holds them back. They wait for a computer with room like any other.
    auto = [it for it in fresh if it.get("_bucket") == "auto-handle"]
    for group in (needs, auto):  # an item whose launch failed lately goes behind the others (FAILED_BEHIND)
        group.sort(key=lambda it: it["_id"] in holds["failed"])

    # Correspondents that already have an open worker - seed of the dispatch hold below, which applies only
    # to a source that holds by correspondent (hold_identity). A second needs-you item sharing one waits.
    # Grown as items dispatch (auto-handle and needs-you both register their hold identity), so even two
    # in the SAME pass don't both spawn - the first claims the identity and the rest wait.
    # Recomputed each pass from live sessions, never a stored flag, so a dead worker frees it within one
    # pass (see open_correspondents).
    active_correspondents = (sessions.open_correspondents(runtime_dir, live) | set(holds["corrs"])
                             | {c for entry in inflight for c in entry.get("corrs") or []})
    # One conversation, one worker: a new item whose conversation a live worker already holds is handed
    # to that worker instead of getting its own, one whose worker closed paused waits for it to be
    # resumed, and a conversation whose worker is still starting, or launched this pass, holds its later
    # items until that worker can receive them.
    open_convs = sessions.open_conversations(runtime_dir, agents)
    # A conversation whose launch an earlier pass left running is held as one claimed this pass is.
    claimed_convs = {entry["conv"] for entry in inflight if entry.get("conv")}
    # The duplicate check's session list: the scan and the launches still running from an earlier pass,
    # plus the workers this pass decided before this one (peers_for); None when the scan failed, so a seed
    # never claims a partial list is all the live sessions.
    peers = None if agents is None else list(agents) + [
        launched_peer(entry["title"], entry, earlier=True)
        for entry in inflight if entry.get("title")]
    # The launches this pass decided on, run together once every item is decided (run_launches).
    launches = []

    def peers_for(job, at=None):
        """Only the earlier launches, so of two workers on the same work the later one defers, as when
        launches ran one at a time; `job` None (a wake note, written after every launch, or a request, written
        before its launch joins the list) lists them all. A session on another computer than `at`, the reader's
        (None for this one), says where it is."""
        if peers is None:
            return None
        earlier = launches[:launches.index(job)] if job in launches else launches
        listed = peers + [launched_peer(other.title, other.hold) for other in earlier if other.title]
        return [p if p.get("computer") == at else
                {**p, "state": f"{p.get('state') or p.get('status')}, on {p.get('computer') or os.environ['COMPUTERNAME']}"}
                for p in listed]

    # In the tally, `dispatched` and `auto_dispatched` count the items a launch recorded seen, which in a
    # keeper pass includes a launch that failed (reconcile re-queues it); `launched` and `auto_launched`
    # count the launches that started a session.
    # How many items each conversation's live workers hold, whom they are from, and which conversations a
    # batch worker holds, read once on the pass's first forward. Every item of a conversation's worker
    # carries its key, so this is that worker's load for the BATCH_MAX cap and the correspondents it has.
    conv_loads = conv_corrs = conv_batches = None

    def recorded(it, triage_label):
        sessions.seen_record(runtime_dir, it["_source"], it["_id"], triage_label)
        pending.remove(runtime_dir, it["_source"], it["_id"])  # its worker is open either way

    def home_of(holder):
        """The other computer a live session runs on, or None for this one."""
        return (provider_base.live_agent(holder, agents) or {}).get("computer")

    def routed(it, provider, key):
        """Apply conversation_route to one item: True when the item is held (the caller moves on), False
        when it dispatches, with `_handTo` naming its conversation's live worker when it has one."""
        nonlocal conv_loads, conv_corrs, conv_batches
        route = sessions.conversation_route(key, open_convs, claimed_convs, bool(it.get("_screen")))
        if route == "hold":
            tally["held_conv"] += 1  # stays pending: the next pass forwards it to the worker that claimed its conversation
            on_demand.append(f"held {it['_id']} - a worker launched in the last few minutes holds its conversation, retry shortly")
            return True
        if route in ("paused", "handoff"):
            tally["held_paused"] += 1  # stays pending, retried each pass until its holder is resumed, ends, or its pause expires
            on_demand.append(f"held behind {_held_word(route)} worker {open_convs[key][0]} on {channel}.")
            return True
        if route == "forward":
            home = home_of(open_convs[key][0])
            if (home and (home not in reached or _refused(records[home]) or launcher_id)
                    or not account_serves(it, home or "")):
                # Its holder is on another computer that can't take it now, or its account can't take work where
                # the holder is, or the launching session waits on a worker, which only this computer can start for it.
                tally["held_away"] += 1
                on_demand.append(f"held behind open worker {open_convs[key][0]} on {channel}.")
                return True
            if conv_loads is None:
                conv_loads, conv_corrs, conv_batches = Counter(), {}, set()
                for _, rec in sessions.worker_items(runtime_dir, live):
                    conv_loads[rec.get("conversationKey")] += 1
                    conv_corrs.setdefault(rec.get("conversationKey"), set()).add(rec.get("correspondent"))
                    if rec.get("batch"):
                        conv_batches.add(rec.get("conversationKey"))
            # The cap and the correspondent hold below apply to a batch its provider named; an ordinary
            # conversation's worker takes every follow-up in it.
            if key in conv_batches and conv_loads[key] >= BATCH_MAX:
                tally["held_cap"] += 1  # stays pending until the full worker ends; then the next pass launches a new batch
                on_demand.append(f"held {it['_id']} - the open worker on its conversation already holds "
                                 f"{BATCH_MAX} items, retry once it ends")
                return True
            if key in conv_batches and (corr := sessions.hold_identity(provider, it)) not in conv_corrs[key] \
                    and sessions.held_for_correspondent(corr, active_correspondents):
                # An item whose hold identity already has an open worker outside this batch waits for that
                # worker to finish.
                tally["held_corr"] += 1
                on_demand.append(f"held {it['_id']} - an open worker on the same correspondent holds it, retry shortly")
                return True
            # The item dispatches with the holder named: its launch hands it to the holder as a note
            # (spawn_worker), and starts its own worker only when the note can't be delivered. That
            # worker's seed names the live session already on the conversation, so the two settle which
            # one keeps it (worker-core §2).
            holder = open_convs[key][0]
            it["_handTo"] = holder
            it["_conversationHolder"] = ((provider_base.live_agent(holder, agents) or {}).get("name") or "").strip() or holder
            # Counted against the holder now, while the pass decides, so the cap and the correspondent hold
            # see it for the items after it this pass; a hand-over that falls back to a launch still counts.
            conv_loads[key] += 1
            if key in conv_batches and (corr := sessions.hold_identity(provider, it)):
                # So a later item this pass sharing its hold identity, on another conversation, waits.
                conv_corrs[key].add(corr)
                active_correspondents.add(corr)
        return False

    def handed(it, key, json_file, corr, tally):
        """Record an item its launch handed to its conversation's live worker. The source is left for the
        holder to clear when it finishes the item: a holder that closes without handling the note leaves
        an email in the inbox, and reconcile re-queues it once the holder ends."""
        # So the conversation's later items count against this worker (worker_items).
        launching.stamp_item_fields(json_file, conversationKey=key)
        recorded(it, "needs-you")
        tally["forwarded"] += 1
        if key in (conv_batches or ()) and corr:
            claim("corrs", corr)
        on_demand.append(f"held behind open worker {it['_handTo']} on {channel}.")

    # How many more needs-you workers may open this pass, one fewer for each launch decided below.
    # A needs-you launch an earlier pass left running takes from it too, as one decided this
    # pass does, unless it is on a computer out of reach.
    starting = sum(1 for entry in unlisted if entry.get("slot") == "needs"
                   and not (entry.get("computer") and computers.out_of_reach(records.get(entry["computer"], {}))))
    waiting_budget = sessions.waiting_room(None if waiting is None else waiting + starting, cfg)
    # The computers an earlier pass's launches are still going to, "" for this one: each gets nothing more until
    # they end. This computer counts only the launches this process still runs, so a record a dead keeper left
    # can't close it. A hand-over (no `slot`) isn't one.
    unfinished = launching_on(inflight) | {"" for job, _ in _IN_FLIGHT if job.hold.get("slot") and not job.hold.get("computer")}
    # How many more workers each computer can take this pass, this one first, one fewer for each decided below.
    load = own_load(runtime_dir, agents)
    room = {"": openings(load, CPU_LIMIT_HERE),
            **{name: openings_there(records[name]) for name in cfg.get("computers") or {} if name in reached}}
    room = {at: 0 if at in unfinished else n for at, n in room.items()}
    can_open = ", ".join(f"{n} on {at or os.environ['COMPUTERNAME']}" for at, n in room.items())

    def place(it, must_open):
        """Where a new worker on `it` opens: "" for this computer, another computer's name, or None to wait. An
        item that `must_open` opens here rather than wait, when its account can take work here."""
        if "max_launches" in cfg:
            fits = sum(bool(job.hold["slot"]) for job in launches) < cfg["max_launches"]
            return "" if fits and may_open(it, "") else None
        at = next((at for at, n in room.items() if n > 0 and may_open(it, at)), None)
        return "" if at is None and must_open and may_open(it, "") else at

    def send(at, request, title, hold, finish):
        """The Launch that has the computer `at` open the worker `request` describes. `finish` gets what
        spawn_worker returned there."""
        lead = request["items"][0]["_id"]

        def launch(job):
            got = computers.ask(cfg["computers"][at], ["--open"], request, timeout=OPEN_TIMEOUT)
            if got and got.get("result"):
                return got
            note(f"dispatch: {lead} - no answer from {at} about its launch; held until it answers.")
            on_demand.append(f"held {lead} - its worker is still launching, retry shortly")
            return None

        def settle(got, tally):
            save_status(runtime_dir, at, got.get("status"))
            if got.get("account_stopped"):  # its next status leaves the account out, so only that account's items stay away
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
                tally["away"] += got["result"] == "launched"
            finish({"launched": True, "handed": HANDED, "failed": False}[got["result"]], tally)
            with contextlib.suppress(OSError):
                os.remove(_open_file(runtime_dir, request["launch"]))

        return Launch(lead, title, launch, settle, {**hold, "computer": at, "launch": request["launch"]})

    away_note = (f"This session does not run on {os.environ['COMPUTERNAME']}, where most of Russell's sessions do, and "
                 "a search of recent sessions here can't see those: report them as not searched.\n")

    def request_open(at, items, model, peer_title, hold, finish, **spawn):
        """Save the request for a worker on `items` (the lead first), so it can be sent again, and return its
        Launch, listed to the workers after it as `peer_title`. `spawn` goes to spawn_worker there."""
        ledger = load_ack_ledger(runtime_dir)
        keys = {prov[it["_source"]].conversation_key(it) for it in items}
        # `account` only when it is registered here: an item can name one nobody registered, and that runs as general.
        request = {"launch": uuid.uuid4().hex, "runtime_dir": runtime_dir, "items": items, "model": model,
                   "account": named_account(items[0]),
                   "files": {name: data for it in items for name, data in _item_files(runtime_dir, it["_id"]).items()},
                   "acks": {key: ledger[key] for key in keys if key in ledger},
                   "spawn": {"peers": peers_for(None, at), "mode_note": away_note + mode_note, **spawn}}
        request = json.loads(json.dumps(request, default=str))
        write_json_atomic(_open_file(runtime_dir, request["launch"]), request)
        return send(at, request, peer_title, hold, finish)

    def send_again(entry):
        """The Launch that sends an unanswered launch's saved request again, or None when it can't be finished."""
        try:
            with open(_open_file(runtime_dir, entry["launch"]), encoding="utf-8") as f:
                request = json.load(f)
        except (OSError, ValueError) as e:
            note(f"dispatch: {entry['items'][0]}'s saved request can't be read ({e}); its launch is given up on.")
            _write_holds(runtime_dir, lambda holds, now: holds["inflight"].pop(entry["items"][0], None))
            return None
        it, *batch = request["items"]
        provider = prov.get(it["_source"])
        if not provider:  # its adapter didn't load, so the answer couldn't be recorded: held until it does
            if it["_source"] not in cfg["providers"]:
                _write_holds(runtime_dir, lambda holds, now: holds["inflight"].pop(it["_id"], None))
            return None
        corr = sessions.hold_identity(provider, it)
        finish = (finish_auto(it, corr, True) if entry["slot"] == "auto" else
                  finish_worker(it, batch, provider, provider.conversation_key(it), corr,
                                os.path.join(runtime_dir, "items", f"{it['_id']}.json"), True))
        return send(entry["computer"], request, entry.get("title"), {
            k: v for k, v in entry.items() if k not in ("title", "since")}, finish)

    # auto-handle: a worker that executes a standing rule and clears the source immediately, recorded with its
    # own triage so capture stamps the json and the seed
    # names engine/auto-handle.md, whose branch the worker runs (act -> CLEAR -> queue digest -> close up). Its correspondent
    # is stamped, and registered when its source holds by correspondent, so a same-pass needs-you item
    # sharing it waits behind it.
    def finish_auto(it, corr, away=False):
        """The Launch `finish` of an auto-handle worker, on another computer when `away`."""
        iid = it["_id"]

        def finish(spawned, tally):
            if spawned:
                tally["auto_launched"] += 1
                on_demand.append(f"launched auto-handle worker for {iid}")
            else:
                tally["failed"] += 1
                if channel or away:
                    on_demand.append(f"drain failed - the worker for {iid} did not launch")
                    return  # left unrecorded and pending, so the next pass picks it up again
            recorded(it, "auto-handle")
            if corr:
                claim("corrs", corr)
            tally["auto_dispatched"] += 1
        return finish

    def plan_auto(it, at):
        provider = prov[it["_source"]]
        iid = it["_id"]
        model = cfg["worker_model_complex"] if it["_complexity"] == "complex" else cfg["worker_model"]
        it["_correspondent"] = provider.correspondent(it)
        json_file = launching.capture_item(provider, it, runtime_dir)
        corr = sessions.hold_identity(provider, it)
        if corr:
            active_correspondents.add(corr)

        # Auto-handle sits outside conversation routing both ways: its worker runs a standing rule and
        # closes without surfacing anything, so it can't hold a needs-you follow-up, and a needs-you
        # holder lacks the standing rule to run an auto-handle item.
        def launch(job):
            return launching.spawn_worker(iid, json_file, repo, runtime_dir, model, cfg["local_dir"], config_repo, it,
                                peers=peers_for(job), resume_launcher=launcher_id, mode_note=mode_note)

        title, finish = launching.worker_title(iid, json_file), finish_auto(it, corr, bool(at))
        hold = {"items": [iid], "corrs": [corr] if corr else [], "slot": "auto",
                "configDir": launching.account_dir(it)}
        launches.append(request_open(at, [it], model, title, hold, finish, title=title) if at
                        else Launch(iid, title, launch, finish, hold))

    def open_auto():
        for it in auto:
            try:
                if needs_first and sessions.held_for_correspondent(
                        sessions.hold_identity(prov[it["_source"]], it), active_correspondents):
                    tally["held_corr"] += 1  # behind the needs-you item sharing it, decided before it
                    on_demand.append(f"held {it['_id']} - an open worker on the same correspondent holds it, retry shortly")
                    continue
                at = place(it, must_open=now)
                if at is None:
                    tally["held_room"] += 1
                    on_demand.append(f"held {it['_id']} - no computer has room (--now skips this wait)")
                    continue
                plan_auto(it, at)
                room[at] -= 1
            except Exception as e:  # one item that can't be captured never stops the rest of the pass
                note(f"dispatch: {it['_id']} skipped this pass - deciding it failed: {type(e).__name__}: {e}")
                on_demand.append(f"drain failed - could not prepare {it['_id']}: {e}")

    # Russell always has something to work on: with nothing waiting for him, needs-you items take the openings first.
    needs_first = bool(needs) and waiting is not None and waiting + starting == 0
    if not needs_first:
        open_auto()
    # Every session with a process, of any kind, so the orphan check below also sees an interactive resume.
    running = {a.get("sessionId") for a in agents or [] if a.get("pid") and a.get("sessionId")}
    swept = set()  # items an earlier launch this pass took into its batch

    def plan_resume(it, corr, baseline):
        """Decide the resume of an orphaned session. A failed resume stays unrecorded and pending, so the
        same orphan, whose id changes only when it ends again, is tried again next pass."""
        iid = it["_id"]

        def finish(short_id, tally):
            if not short_id:
                tally["failed"] += 1
                return
            tally["launched"] += 1
            try:  # the note goes out from a later pass, once the session is reachable
                launching.owe_wake_note(runtime_dir, short_id, it, peers_for(None), baseline, mode_note)
            except Exception as e:  # the session is awake either way, so it is still recorded seen below
                print(f"wake note: {iid} - could not write it ({e}); the session was woken without one.")
            recorded(it, "needs-you")
            if corr:
                claim("corrs", corr)
            tally["dispatched"] += 1

        launches.append(Launch(iid, None, lambda job: launching.spawn_resume(it["session_id"], it["cwd"], repo), finish,
                               {"items": [iid], "corrs": [corr] if corr else [], "slot": "needs"}))

    def choose_batch(it, pos, provider, key):
        """The later items sharing `it`'s conversation that its worker takes too (poller-core, "One
        conversation, one worker")."""
        batch = []
        for other in needs[pos + 1:]:
            if len(batch) + 1 >= BATCH_MAX:
                break
            if (other["_source"] != it["_source"] or other.get("_screen")
                    or provider.conversation_key(other) != key):
                continue
            if sessions.held_for_correspondent(sessions.hold_identity(provider, other), active_correspondents):
                continue
            batch.append(other)
        return batch

    def finish_worker(it, batch, provider, key, corr, json_file, away=False):
        """The Launch `finish` of a needs-you worker on `it` and its `batch`, on another computer when `away`."""
        iid = it["_id"]

        def finish(spawned, tally):
            if spawned == HANDED:
                handed(it, key, json_file, corr, tally)
                return
            if not spawned:
                tally["failed"] += 1
                if channel or away:
                    on_demand.append(f"drain failed - the worker for {iid} did not launch")
                    return  # left unrecorded and pending, with its batch, so the next pass picks them up again
            else:
                tally["launched"] += 1
                on_demand.append(f"launched worker for {iid}" + (f" with {len(batch)} more in its batch"
                                                                  if batch else ""))
                # Each swept item is recorded and archived as its own launch is, under the one worker.
                for other in batch:
                    recorded(other, "needs-you")
                    if provider.clear(other):
                        tally["spawn_archived"] += 1
                    if other_corr := sessions.hold_identity(provider, other):
                        claim("corrs", other_corr)
                tally["batched"] += len(batch)
            recorded(it, "needs-you")
            # Archive the one-message source NOW that a worker is open on it and the item is recorded seen,
            # so the open session is the tracker and the inbox holds only untriaged mail. Done last, and only
            # on a launch that returned a session id: a failed archive leaves the mail in the inbox
            # (reconcile re-queues it if the worker dies), and a failed launch never archives mail nobody is
            # working. A worker that dies after the archive is resumed by orphan-sessions, same as for a §2d
            # early clear.
            if spawned and provider.clear(it):
                tally["spawn_archived"] += 1
            if corr:
                claim("corrs", corr)
            tally["dispatched"] += 1
        return finish

    def plan_worker(it, batch, provider, key, corr, json_file, stamp, at):
        """Decide one worker launch at `at` on `it` and its `batch`: capture and stamp the batch, and take its
        correspondents, so the items after it this pass see the batch."""
        iid = it["_id"]
        # A batch the provider names (batch_title) is a batch of like items, stamped `batch` so
        # forwarding into its conversation applies the cap and the correspondent hold.
        subject = provider.batch_title([it, *batch]) if batch else None
        named = {"batch": True} if subject else {}
        batch_files = []
        for other in batch:
            other["_correspondent"] = provider.correspondent(other)
            other_json = launching.capture_item(provider, other, runtime_dir)
            launching.stamp_item_fields(other_json, conversationKey=key, **named, **_ack_item(other),
                               **({"selfAuthenticated": True} if other.get("_selfAuthenticated") else {}))
            batch_files.append((other["_id"], other_json, other))
            # Taken now, so no later item this pass launches on its own or beside it; a batch whose launch
            # fails leaves them pending for the next pass.
            swept.add((other["_source"], other["_id"]))
            if other_corr := sessions.hold_identity(provider, other):
                active_correspondents.add(other_corr)
        if named:
            launching.stamp_item_fields(json_file, **named)
        if "conversationKey" in stamp:
            claimed_convs.add(key)
        complex_ = any(b["_complexity"] == "complex" for b in [it, *batch])
        model = cfg["worker_model_complex"] if complex_ else cfg["worker_model"]
        title = launching.batch_title(subject, len(batch), iid, json_file) if batch else launching.worker_title(iid, json_file)
        # The worker's launch names its conversation as its work, so the next item in it finds this
        # worker (open_conversations); a screen-flagged item's worker, which exists to put the warning
        # in front of Russell, names none.
        work = key if key and not it.get("_screen") else None

        def launch(job):
            return launching.spawn_worker(iid, json_file, repo, runtime_dir, model, cfg["local_dir"], config_repo, it,
                                peers=peers_for(job), resume_launcher=launcher_id, batch=batch_files,
                                title=title, work=work, own_only=bool(named), mode_note=mode_note)

        # A flagged item's subject-built title stays out of other seeds, and so does a hand-over's, which
        # usually opens no session.
        corrs = [c for c in [corr, *(sessions.hold_identity(provider, other) for other in batch)] if c]
        peer_title = None if it.get("_screen") or "_handTo" in it else title
        hold = {"items": [iid, *(other["_id"] for other in batch)], "corrs": corrs,
                "conv": key if "conversationKey" in stamp else None, "slot": None if "_handTo" in it else "needs",
                "configDir": launching.account_dir(it)}
        finish = finish_worker(it, batch, provider, key, corr, json_file, bool(at))
        launches.append(request_open(at, [it, *batch], model, peer_title, hold, finish, title=title, work=work,
                                     own_only=bool(named)) if at else Launch(iid, peer_title, launch, finish, hold))

    for pos, it in enumerate(needs):
        if (it["_source"], it["_id"]) in swept:
            continue
        provider = prov[it["_source"]]
        iid = it["_id"]
        key = provider.conversation_key(it)
        # Ahead of the correspondent hold and the wait for room: a worker already open on this conversation takes
        # the item, which costs no new session.
        if routed(it, provider, key):
            continue
        corr = sessions.hold_identity(provider, it)
        # A failed hand-over means the holder can't take the item, so it launches rather than waiting
        # behind that same holder's correspondent; its seed names the holder instead.
        if "_conversationHolder" not in it and sessions.held_for_correspondent(corr, active_correspondents):
            # An earlier item sharing its source's hold identity is still open (a live worker, or one
            # dispatched earlier this pass). It stays pending with its verdicts until that worker clears.
            tally["held_corr"] += 1
            on_demand.append(f"held {iid} - an open worker on the same correspondent holds it, retry shortly")
            continue
        # --now skips the wait for room, but a failed session scan (waiting None) still holds. An item
        # routed to its conversation's live worker never waits: handing it over costs no session, and the
        # launch after a failed delivery opens whether or not there is room, one per such item.
        must_open = now and waiting is not None
        at = (home_of(it["_handTo"]) if "_handTo" in it else
              place(it, must_open) if waiting_budget > 0 or must_open else None)
        if at is None and "_handTo" not in it:
            # Stays pending for the next pass.
            tally["held_waiting" if waiting is not None and waiting_budget <= 0 else "held_room"] += 1
            on_demand.append(f"held {iid} - " + (
                "session scan failed, retry shortly" if waiting is None else
                f"{'enough sessions already wait for Russell' if waiting_budget <= 0 else 'no computer has room'} "
                "(--now skips this wait)"))
            continue
        try:
            it["_correspondent"] = provider.correspondent(it)
            json_file = launching.capture_item(provider, it, runtime_dir)
            stamp = _ack_item(it)
            if it.get("_screen"):
                stamp["screen"] = it["_screen"]  # so the worker leads with the injection warning
            if it.get("_selfAuthenticated"):
                stamp["selfAuthenticated"] = True  # so the worker's own re-screen acts on Russell's own directive
            if key and "_conversationHolder" not in it and not it.get("_screen"):
                # So the conversation's later items count against this worker's load and sweep into its batch.
                # A fallback launch beside a live holder takes neither: session-mgr records it on the work too,
                # but the holder started earlier and keeps receiving the conversation's items while it runs.
                # Nor does a screen-flagged item's worker, which exists to put the warning in front of Russell.
                stamp["conversationKey"] = key
            if stamp:
                launching.stamp_item_fields(json_file, **stamp)
            if it["_source"] == "orphan-sessions":
                baseline = launching.wake_baseline(it["session_id"])
                if {it["session_id"], baseline[0]} & running:
                    # Its session is running again, under its own id or a successor's (resumed by hand while
                    # the orphan listing was down, say), so it is no longer an orphan: resuming it would open
                    # a second process on the same transcript.
                    pending.remove(runtime_dir, it["_source"], iid)
                    print(f"{iid}: its session is running again; dropped from the pending list without a resume.")
                    continue
                plan_resume(it, corr, baseline)
            else:
                batch = choose_batch(it, pos, provider, key) if "conversationKey" in stamp else []
                plan_worker(it, batch, provider, key, corr, json_file, stamp, at)
        except Exception as e:  # one item that can't be captured or decided never stops the rest of the pass
            note(f"dispatch: {iid} skipped this pass - deciding it failed: {type(e).__name__}: {e}")
            on_demand.append(f"drain failed - could not prepare {iid}: {e}")
            continue
        # The launch takes its room and its correspondent now, while it is decided, so the items after it
        # this pass count it whether or not it has started yet. A hand-over takes no room, but it holds its
        # correspondent too: its note may not be delivered, and then it launches its own worker.
        if "_handTo" not in it:
            waiting_budget -= 1
            room[at] -= 1
        if corr:
            active_correspondents.add(corr)

    if needs_first:
        open_auto()

    if launcher_id and launches:
        launching.ensure_session_cli()  # loaded once here, since loading it changes sys.path, before the threads start
    launch_started = time.monotonic()
    left = run_launches([*filter(None, map(send_again, unanswered)), *launches], runtime_dir, tally, leave_running)
    launch_secs = time.monotonic() - launch_started

    t = tally
    held = sum(t[k] for k in ("held_corr", "held_conv", "held_paused", "held_cap", "held_waiting", "held_room",
                              "held_launching", "held_mode", "held_account", "held_away"))
    buf = "session scan failed" if waiting is None else f"{waiting}/{cfg['target_reviewable']} waiting for Russell"
    outcome = (f"launched {t['launched']} worker(s) (+{t['batched']} batched item(s), {t['spawn_archived']} "
               f"source item(s) cleared at spawn) and {t['auto_launched']} auto-handle, {t['failed']} failed, "
               f"{left} still launching")
    rest = (f"{t['forwarded']} handed to the live worker on their conversation; held {held}: "
            f"{t['held_corr']} same correspondent, {t['held_conv']} conversation's worker still starting, "
            f"{t['held_paused']} paused or handed-off worker, {t['held_cap']} batch at {BATCH_MAX}, "
            f"{t['held_waiting']} enough waiting for Russell, {t['held_room']} no room, "
            f"{t['held_launching']} launch still running, {t['held_mode']} by a session mode, {t['held_account']} on a named account that can't serve; {buf}")
    loads = [f"{os.environ['COMPUTERNAME']} {load_text(load)}"]
    if others := cfg.get("computers"):
        rest += f"; {t['away']} launched and {t['held_away']} held for another computer"
        if silent := [name for name in others if name not in reached]:
            rest += f"; {', '.join(silent)} out of reach"
        loads += [f"{name} {load_text(records[name]['status'])}" for name in others if name in reached]
    line = (f"dispatch: room for {can_open}; {outcome}, in {launch_secs:.1f}s; {rest}; "
            f"{', '.join(loads)}")
    print(line)
    # The keeper dispatches every minute, so a pass whose line matches the last one logged (its timing
    # and the computers' room and loads aside) is left out of the log, keeping a long stretch of identical held passes
    # from rolling it over.
    same = (outcome, rest)
    if log and _LAST_LOGGED_PASS[0] != same:
        _LAST_LOGGED_PASS[0] = same
        log(line)
    return t["dispatched"] + t["auto_dispatched"]


# ---------------------------------------------------------------------------- the keeper

_LOGGED_MODE_PROBLEMS = []  # the mode problems last logged, so an unchanged one isn't logged every pass


def announce_modes(log):
    """Tell the open sessions about a scheduled mode that has just started, and log any mode definition that
    can't be used. A failure is logged."""
    if not session_modes:
        return
    try:
        problems = session_modes.load()[1]
        if problems != _LOGGED_MODE_PROBLEMS:
            _LOGGED_MODE_PROBLEMS[:] = problems
            for problem in problems:
                log(f"modes: {problem}")
        session_modes.announce(log)
    except Exception as e:
        log(f"modes: telling the open sessions failed: {type(e).__name__}: {e}")


VERSION_CHECK_INTERVAL = 15 * 60


def _newer_version_check():
    """A should_recycle() for the keeper: every VERSION_CHECK_INTERVAL, pull the latest published drainer
    the way the task's launcher does at start, and report True once the installed version is no longer the
    one this process runs from, so the keeper exits and the task starts the new version. A keeper run from
    a checkout outside the plugin cache never recycles for this."""
    spec = importlib.util.spec_from_file_location("launch_drainer", os.path.join(SCRIPT_DIR, "launch-drainer.py"))
    launcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(launcher)
    here = os.path.normcase(os.path.abspath(PLUGIN_ROOT))
    if not here.startswith(os.path.normcase(os.path.abspath(launcher.CACHE_DIR))):
        return lambda: False
    last = [time.monotonic()]

    def check():
        if time.monotonic() - last[0] < VERSION_CHECK_INTERVAL:
            return False
        last[0] = time.monotonic()
        launcher._auto_update()
        installed = launcher.resolve_install_path()
        return bool(installed) and os.path.normcase(os.path.abspath(installed)) != here
    return check


def serve(source_repo):
    """The scheduled form: run the keeper (keeper.py) until it recycles. Config is re-read each pass, so a
    change to it applies within a minute. The providers load once per keeper, and load once more
    when the pending list first holds an item from a source that isn't loaded (one whose adapter failed
    to load when the keeper started)."""
    config_repo = ensure_main_worktree(source_repo)
    cfg = read_config(config_repo, runtime_root=source_repo)
    runtime_dir = cfg["runtime_dir"]
    prov = {p.name: p for p in load_providers(cfg, {})}
    retried = set()
    log = keeper.Log(os.path.join(runtime_dir, keeper.LOG_FILE))

    telling = []

    def dispatch():
        # On its own thread, since telling a machine full of sessions can take minutes.
        if not any(t.is_alive() for t in telling):
            telling[:] = [threading.Thread(target=announce_modes, args=(log,), name="drainer-modes", daemon=True)]
            telling[0].start()
        cfg = read_config(config_repo, runtime_root=source_repo)
        items = pending.load_all(runtime_dir)
        missing = {e["_source"] for e in items} - set(prov) - retried
        if missing:
            retried.update(missing)
            prov.update({p.name: p for p in load_providers(cfg, {})})
        run_dispatch(cfg, prov, source_repo, config_repo, items, log=log, leave_running=True)

    feed_cmd = [sys.executable, os.path.abspath(__file__), "--repo", source_repo, "--feed"]

    def cut_off(code):
        """A launch a pass left running would keep this process alive until it returned, since Python waits
        for the launch threads at exit, and the scheduled task starts no new keeper while it lives. So the
        process ends now, cutting the launch off: its `claude --bg`, if started, runs on, and its in-flight
        record holds its items, correspondents, conversation and slot until the record lapses (INFLIGHT_MAX).
        A launch on another computer is held until that computer answers the next keeper. Any other launch's
        items dispatch again once its record lapses; a new worker's duplicate check finds the first one's session under
        its title in the scan, but a launch with no title (a resume, a flagged item) can get a second one."""
        if _IN_FLIGHT:
            log(f"keeper: exiting with {len(_IN_FLIGHT)} launch(es) still running, left to their in-flight "
                f"records: {', '.join(job.iid for job, _ in _IN_FLIGHT)}")
            sys.stdout.flush()
            os._exit(code)

    try:
        reason = keeper.run(runtime_dir, dispatch, feed_cmd, should_recycle=_newer_version_check(), log=log)
        print(f"keeper: {reason}")
        if _IN_FLIGHT:  # one more pass over no new items finishes the leftovers that have returned since
            run_dispatch(cfg, prov, source_repo, config_repo, [], log=log, leave_running=True)
    except BaseException as e:
        log(f"keeper: stopped by {type(e).__name__}: {e}")
        cut_off(1)
        raise
    cut_off(0)


if __name__ == "__main__":
    main()
