"""What is open right now and what each open session holds, for the poller and the ack sweep.

The session scan, the conversations, correspondents and captured items each worker holds (from session-mgr's
work record, the seeds receipts and what other computers last reported), the worker counts dispatch reads,
how an item routes by its conversation, and the record of items seen.
"""
import json
import os
import time

import computers  # noqa: E402  (asking another computer to run this script, and what each last answered)
from provider_base import SEEN_STATE, claude_agents, holder_resolver, run_node, work_holders  # noqa: E402


def seen_state(*cli_args):
    return run_node([SEEN_STATE, *cli_args])


def all_agents(runtime_dir):
    """Every Claude session across every Claude account (bg_session.claude_agents: each
    entry carries `pid`, `id` (a background session's short id), `sessionId` (the full guid), `kind`
    (interactive/background), `status`, and, for a background session, a `state` of
    working/blocked/idle) - or None if no account's list could be read.

    This is the one session signal the cycle reads, and a finished worker stays listed
    (parked) until it self-terminates its own close-up. None flows through to the callers' fail-safe
    (skip the liveness fast-path / treat the cycle as at the concurrency cap). `runtime_dir` is the
    drainer's runtime folder.

    The sessions each other computer last reported are added, each with its `computer`, and with
    `outOfReach` once that computer has been silent for computers.OUT_OF_REACH."""
    agents = claude_agents()
    if agents is None:
        return None
    return agents + [{**a, "computer": name, "outOfReach": computers.out_of_reach(record)}
                     for name, record in computers.load_all(runtime_dir).items()
                     for a in (record.get("status") or {}).get("agents") or []]


def _reported(runtime_dir, key):
    """What each other computer's last status holds under `key`."""
    return [(record.get("status") or {}).get(key) or [] for record in computers.load_all(runtime_dir).values()]


def live_session_ids(agents):
    """The set of ids of the live worker sessions, so an item whose conversation or hold identity has a
    live worker is routed or held, and reconcile can tell 'worker gone, never going to finish' from
    'parked, waiting for Russell'. One scan per feed cycle and one per dispatch pass.

    A worker runs headless (`claude --bg`), so this holds, for every live BACKGROUND session, both its
    short `id` and its full `sessionId`: a receipt written by write_receipt holds the full guid when it
    could be resolved at launch, and the short id otherwise (or from before receipts carried the guid),
    and readers test a receipt with a plain `in`. A finished worker stays listed until it
    self-terminates, parked for Russell. Returns None if the scan can't be run/parsed - the caller then SKIPS the liveness fast-path
    that time (the time-based backstop still applies), so an inability to see sessions never reaps a
    live worker.

    `claude stop` (end-session.py's headless close) does not actually drop a background session out of
    `claude agents --json` - it just ends the process, so the entry survives with no `pid`, parked in
    "stopped" history right alongside a genuinely blocked-and-alive one, until something runs `claude rm`.
    So `pid` presence - not just `kind` - is what "live" actually means here; a dead entry with no pid is
    a stale record, not a worker still holding a correspondent's identity.

    `agents` is the caller's `all_agents` scan."""
    if agents is None:
        return None
    live = set()
    for a in agents:
        if a.get("kind") == "background" and a.get("pid"):
            live.update(x for x in (a.get("id"), a.get("sessionId")) if x)
    return live


def open_correspondents(runtime_dir, live):
    """The correspondent identities that currently have a LIVE worker session on a captured item.

    For a source that holds by correspondent (hold_identity), a second item sharing one of these is held
    out of dispatch (see the needs loop in dispatch_pass) while the earlier one is still being worked.
    Recomputed fresh every pass from
    the same live-session signal `reconcile_unhandled` trusts - never a persisted "waiting" flag - so a
    worker that dies without clearing releases the hold on the next pass, and reconcile re-queues its item
    within one feed cycle. Worst case is one feed cycle's delay, never indefinite starvation.

    Keyed off `live` (the live background sessions' short ids and full guids, so a receipt in either
    form matches): for each worker session file whose id is live, read its captured item's persisted
    `correspondent`. Bounded by the number of session files.
    A None/empty `live` (scan failed, or nothing open) yields the empty set, so a hold across passes fails open - the same-pass dedup in dispatch_pass still
    holds a burst."""
    return {rec["correspondent"] for _, rec in worker_items(runtime_dir, live) if rec.get("correspondent")}


# What a worker launch names as its work in session-mgr's work record: this prefix and the conversation key.
WORK_PREFIX = "drainer:"


def open_conversations(runtime_dir, agents):
    """`{conversation key: (holder id, state)}` for every conversation something holds right now, read
    from session-mgr's work record (work_holders, which documents the states: "starting", "live",
    "handoff", "paused"). Each worker launch names its conversation as its work (spawn_worker), so the
    holder is that worker, a session it resumed or handed its work off as, or, for a named batch, its
    own worker alone (launched `own_only`: a session it handed one item to carries that item, and the
    batch's later items launch a new batch once the worker ends).

    A new item whose conversation a live worker holds goes to that worker instead of getting its own, so
    one conversation has one worker; under any other holder it waits (conversation_route). A worker that
    has finished, or died, holds nothing, and the next item in its conversation launches normally.
    The conversations held on another computer are the ones it last reported.
    `agents` is the pass's `all_agents` scan; a failed scan (None) yields `{}`."""
    if agents is None:
        return {}
    there = {key: tuple(holder) for held in _reported(runtime_dir, "conversations") for key, holder in dict(held).items()}
    return {**there, **{k[len(WORK_PREFIX):]: v for k, v in work_holders(WORK_PREFIX, agents).items()}}


def worker_items(runtime_dir, ids):
    """(holders, captured item record) for every seeds/<id>.prompt.txt.session whose receipt's
    session, or a session it handed its work to, is in `ids`; `holders` is holder_resolver's
    `[(id, handoffs away)]` cut to those in `ids`. A receipt names the session as launched; a session
    resumed since continues under a newer guid, and one that handed off is carried by the session it
    launched. The record's `id` comes from the receipt's name, so an item still counts as held while its
    worker rewrites the record, when nothing else in it can be read. Bounded by the number of session files.
    An item another computer reports a worker on comes from that report, since the worker there keeps its record."""
    if not ids:
        return
    there = set()
    for hits, rec in (item for items in _reported(runtime_dir, "items") for item in items):
        hits = [(i, depth) for i, depth in hits if i in ids]
        if hits:
            there.add(rec["id"])
            yield hits, rec
    holders = holder_resolver()
    seeds_dir = os.path.join(runtime_dir, "seeds")
    items_dir = os.path.join(runtime_dir, "items")
    suffix = ".prompt.txt.session"
    try:
        names = os.listdir(seeds_dir)
    except OSError:
        return
    for fn in names:
        if not fn.endswith(suffix):
            continue
        try:
            with open(os.path.join(seeds_dir, fn), encoding="utf-8") as f:
                receipt = f.read().strip()
        except OSError:
            continue
        hits = [(i, depth) for i, depth in holders(receipt) if i in ids]
        iid = fn[:-len(suffix)]
        if not hits or iid in there:
            continue
        try:
            with open(os.path.join(items_dir, f"{iid}.json"), encoding="utf-8") as f:
                rec = json.load(f)
        except (OSError, ValueError):
            rec = None
        yield hits, {**(rec if isinstance(rec, dict) else {}), "id": iid}


def hold_identity(provider, item):
    """The identity the dispatch hold keys this item on: its correspondent when its source holds by
    correspondent (`ProviderBase.holds_by_correspondent`), else None, so it never waits on one."""
    return provider.correspondent(item) if provider.holds_by_correspondent else None


def held_for_correspondent(corr, active):
    """Whether an item should wait: it has a non-empty correspondent identity that is already active -
    an open worker on an item sharing it, or one launched earlier this pass or within LAUNCH_HOLD."""
    return bool(corr) and corr in active


def conversation_route(key, open_convs, claimed, flagged=False):
    """How dispatch treats an item by its conversation: "hold" when a worker launched this pass (`claimed`)
    or still starting holds the conversation but may not take a message yet, "forward" when a live worker
    holds it, "handoff" when a session its worker handed off to holds it, "paused" when its holder closed
    paused and waits to be resumed, None to dispatch as usual. A screen-flagged item is never forwarded
    or held: it gets its own worker, which leads with the warning for Russell."""
    if not key or flagged:
        return None
    holder = open_convs.get(key)
    if key in claimed or (holder and holder[1] == "starting"):
        return "hold"
    if not holder:
        return None
    return "forward" if holder[1] == "live" else holder[1]


def worker_counts(agents):
    """The two numbers the dynamic-concurrency dispatch rule reads, as `(waiting, total)`:

      - `waiting` - every live session NOT actively busy (`claude agents --json` status != "busy"): a
        background worker parked for review (blocked, or idle-but-alive), and equally an interactive
        session Russell left sitting idle. Both show the same way in the Claude app and both are something
        already awaiting his attention, so they count the same here - the buffer is topped up to
        target_reviewable so that whenever he turns his attention there is always something waiting, and
        he is never idle on the AI, without piling more on when he already has idle sessions open.
      - `total` - every live session on this computer: background drainer workers AND any
        interactive session he started himself, all of which show together in the Claude app. The
        max_concurrent cap bounds that whole attention load, so the drainer backs off dispatch when he
        already has a lot open, regardless of how each session was started.

    A session's kind (background vs interactive) never changes either count - the two are indistinguishable
    to Russell in the app, so they are indistinguishable here.

    A session on another computer counts in `waiting`, unless that computer is out of reach.

    Both counts are restricted to entries carrying a `pid` - genuinely running processes. `claude agents
    --json` also lists background sessions that already exited (stopped or self-closed): they keep their
    registry record with no `pid` and no `status` key, only a stale `state` from before they ended. Left
    in, every one of those permanently inflates `waiting` (a missing `status` trivially satisfies `!=
    "busy"`) with a session that is not competing for Russell's attention at all - which starves dispatch
    for good once enough of them pile up, not just for one pass.

    Returns None if the scan can't be run/parsed - the caller then treats this pass as AT the cap
    (fail CLOSED: open no new needs-you workers rather than dispatch unbounded), since a scan failure is
    exactly the condition - a bogged-down machine - most likely to coincide with a large eligible
    backlog. A single blip retries silently next pass; SCAN_FAILURE_ALERT_THRESHOLD consecutive
    failures launches one diagnostic session.

    `agents` is the caller's `all_agents` scan."""
    if agents is None:
        return None
    live = [a for a in agents if a.get("pid")]
    total = sum(1 for a in live if not a.get("computer"))
    waiting = sum(1 for a in live if a.get("status") != "busy" and not a.get("outOfReach"))
    return waiting, total


def worker_room(waiting, total, cfg):
    """`(waiting budget, free slots)`, the two numbers the dynamic-concurrency rule opens needs-you workers
    by: how many more may join the waiting pile before it reaches target_reviewable, and how many more
    sessions fit under max_concurrent. A needs-you launch waits unless both are above 0
    (dispatch_pass holds the exceptions), and takes one of each: it starts out working, will mature into a
    waiting reviewable, and counts against the cap now. An auto-handle worker opens whatever they say, and takes
    only a free slot, leaving the waiting budget as it is. `waiting`/`total` are None when the session scan failed - then both are 0, fail-closed: open no needs-you worker this pass."""
    if waiting is None or total is None:
        return 0, 0
    return cfg["target_reviewable"] - waiting, cfg["max_concurrent"] - total


def session_guid(runtime_dir, iid):
    """(session id, mtime) from the worker's seeds/<id>.prompt.txt.session, or (None, None). The id is
    the full guid, or the short id when the launch couldn't resolve it (and in older receipts);
    live_session_ids holds both forms. mtime ~ launch time, used to give a freshly-launched worker a grace period before liveness can reap it."""
    p = os.path.join(runtime_dir, "seeds", f"{iid}.prompt.txt.session")
    try:
        with open(p, encoding="utf-8") as f:
            return f.read().strip(), os.path.getmtime(p)
    except OSError:
        return None, None


def seen_record(runtime_dir, source, iid, label):
    """Record an item seen, retrying a failed write: a worker is already open on it, and a lost record
    would let the next feed cycle find it again and open a second one. True once the record is written."""
    for attempt in range(3):
        res = seen_state("record", runtime_dir, source, iid, label)
        if getattr(res, "returncode", 0) == 0:
            return True
        if attempt < 2:
            time.sleep(2 * (attempt + 1))
    print(f"{iid}: could not record it seen after 3 tries, so a later cycle may open a second worker for it "
          f"({(getattr(res, 'stderr', '') or '').strip()[:200]}).")
    return False
