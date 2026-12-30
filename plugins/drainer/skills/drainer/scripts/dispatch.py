"""The dispatch pass: which judged items on the pending list get a worker now, and on which computer.

Holds the lock a pass runs under, dispatch_pass, and the pass that resumes sessions that crashed on another computer.
capacity.py works out the room a computer has, launch_holds.py runs a pass's launches and records what they hold, and
remote_workers.py keeps the other computers' status and prepares what a launch there needs. The rules are in
engine/poller-core.md. run-poller.py runs a pass.
"""
import contextlib
import json
import os
import time
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone

import capacity  # noqa: E402  (how many workers a computer has room for)
import computers  # noqa: E402  (asking another computer to run run-poller.py, and what each last answered)
import headless  # noqa: E402  (whether a named account can serve)
import keeper  # noqa: E402  (the lock a pass is held under)
import launch_holds  # noqa: E402  (running a pass's launches, and what each one holds)
import launching  # noqa: E402  (opening a worker, resuming a session, and the wake note)
import opening  # noqa: E402  (the gate a session's work passes while a session mode is on)
import pending  # noqa: E402  (the on-disk list of judged items waiting for a worker)
import provider_base  # noqa: E402  (load_seen and live_agent, which several modules call)
import provider_health  # noqa: E402  (the session scan's health record and its diagnostic session)
import remote_workers  # noqa: E402  (the other computers' status, and what a launch there needs)
import sessions  # noqa: E402  (what is open, what each session holds, and the seen records)
from provider_base import (HANDED, band_rank, load_ack_ledger, named_account, received_dt,  # noqa: E402
                           write_json_atomic)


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


def held_word(state):
    """The on-demand line's word for a conversation holder's state (the outcome lines in run-poller.py's header). A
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


STATUS_FRESH = timedelta(minutes=2)   # how old a status the crashed-session pass still goes by


def resume_crashed_there(cfg, agents):
    """Have each other computer list the sessions that crashed on it, and resume at most one when it has room and
    Russell has room for another session waiting. The listing also keeps idle sessions there alive and
    delivers the wake notes owed there, so it runs either way."""
    runtime_dir = cfg["runtime_dir"]
    records = computers.load_all(runtime_dir)
    busy_computers = launch_holds.launching_on(
        launch_holds.load_launch_holds(runtime_dir, datetime.now(timezone.utc))["inflight"].values())
    wanted = sessions.waiting_room(sessions.waiting_count(agents), cfg) > 0 and not opening.modes_on()
    for name, computer in cfg["computers"].items():
        record = records.get(name) or {}
        room = (wanted and name not in busy_computers and computers.age(record) < STATUS_FRESH
                and "orphan-sessions" not in computer["skip_sources"] and remote_workers.openings_there(record) > 0)
        # A run longer than the wait goes on there, and the next status shows what it opened.
        computers.ask(computer, ["--once", "--source", "orphan-sessions", "--max-launches", int(room)])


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


# The most items one batch worker holds. A launch sweeps at most this many items sharing its conversation
# key into one batch. Forwarding into a live worker on a batch its provider named (batch_title) holds two
# kinds of item on the pending list: any item once that worker holds this many, until it ends, so one
# session's context stays bounded; and, for a source that holds by correspondent, an item whose hold
# identity has an open worker outside the batch, until that other worker ends.
BATCH_MAX = 25
_LAST_LOGGED_PASS = [None]  # the keeper's last logged pass summary, so an unchanged pass isn't logged again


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

    if launch_holds.IN_FLIGHT:  # restamped first, so a leftover's record is fresh when this pass reads the holds
        launch_holds.mark_in_flight(runtime_dir, [job for job, _ in launch_holds.IN_FLIGHT])
    reached = remote_workers.refresh_computers(cfg, merged=config_repo != repo, log=log or print)  # the same when git failed (ensure_main_worktree)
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
    holds = launch_holds.load_launch_holds(runtime_dir, started)
    inflight = holds["inflight"].values()
    still_launching = {iid for entry in inflight for iid in entry.get("items") or []}
    # An on-demand run leaves these to the keeper, so its lines cover its own channel alone.
    unanswered = [entry for entry in inflight if not channel and entry.get("computer") in reached
                  and started - datetime.fromisoformat(entry["since"]) >= remote_workers.RESEND_AFTER]
    # The pass's outcome counts, for its summary line, including leftovers it finishes (run_launches).
    tally = Counter()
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
            stopped = (account := named_account(it)) and not headless.can_serve(account, runtime_dir) and (
                f"the {account} account is out of usage or signed out")
        except ValueError as e:  # a mistake in the account names file, which the digest reports too
            stopped = str(e)
        if stopped:  # it stays pending until the account can serve again
            tally["held_account"] += 1
            on_demand.append(f"held {it['_id']} - {stopped}")
            continue
        if account:
            it["needsThisComputer"] = True  # its account is registered, and its usage checked, on this one
        fresh.append(it)
    # A pass with only launches left to take over or ask about again still runs, to finish them, and one whose
    # every item a mode or an account's limit holds still runs, to say so in its summary line.
    if not fresh and not launch_holds.IN_FLIGHT and not unanswered and not (tally["held_mode"] or tally["held_account"]):
        print("dispatch: nothing pending.")  # printed only, so a quiet day's empty passes don't roll keeper.log over
        return 0

    def claim(kind, key):
        """Add one launch's claim to the shared record at once, so a pass that fails part way keeps it.
        Stamped when the launch finishes, so its LAUNCH_HOLD runs from when the worker exists."""
        launch_holds.write_holds(runtime_dir, lambda holds, now: holds[kind].__setitem__(key, now.isoformat()))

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
        """Only the earlier launches, so of two workers on the same work the later one defers; `job` None (a wake note, written after every launch, or a request, written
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
            on_demand.append(f"held behind {held_word(route)} worker {open_convs[key][0]} on {channel}.")
            return True
        if route == "forward":
            home = home_of(open_convs[key][0])
            if home and (home not in reached or remote_workers.refused(records[home]) or launcher_id):
                # Its holder is on another computer that can't take it now, or the launching session waits on
                # a worker, which only this computer can start for it.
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
    unfinished = launch_holds.launching_on(inflight) | {
        "" for job, _ in launch_holds.IN_FLIGHT if job.hold.get("slot") and not job.hold.get("computer")}
    # How many more workers each computer can take this pass, this one first, one fewer for each decided below.
    load = capacity.own_load(runtime_dir, agents)
    room = {"": capacity.openings(load, capacity.CPU_LIMIT_HERE),
            **{name: remote_workers.openings_there(records[name]) for name in cfg.get("computers") or {} if name in reached}}
    room = {at: 0 if at in unfinished else n for at, n in room.items()}
    can_open = ", ".join(f"{n} on {at or os.environ['COMPUTERNAME']}" for at, n in room.items())

    def place(it, must_open):
        """Where a new worker on `it` opens: "" for this computer, another computer's name, or None to wait. An
        item that `must_open` opens here rather than wait."""
        if "max_launches" in cfg:
            return "" if sum(bool(job.hold["slot"]) for job in launches) < cfg["max_launches"] else None
        only_here = it.get("needsThisComputer") or launcher_id
        at = next((at for at, n in room.items() if n > 0 and not (
            at and (only_here or it["_source"] in cfg["computers"][at]["skip_sources"]))), None)
        return "" if at is None and must_open else at

    def send(at, request, title, hold, finish):
        """The Launch that has the computer `at` open the worker `request` describes. `finish` gets what
        spawn_worker returned there."""
        lead = request["items"][0]["_id"]

        def launch(job):
            got = computers.ask(cfg["computers"][at], ["--open"], request, timeout=remote_workers.OPEN_TIMEOUT)
            if got and got.get("result"):
                return got
            note(f"dispatch: {lead} - no answer from {at} about its launch; held until it answers.")
            on_demand.append(f"held {lead} - its worker is still launching, retry shortly")
            return None

        def settle(got, tally):
            remote_workers.save_status(runtime_dir, at, got.get("status"))
            if got["result"] == "failed":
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
                os.remove(remote_workers.open_file(runtime_dir, request["launch"]))

        return launch_holds.Launch(lead, title, launch, settle, {**hold, "computer": at, "launch": request["launch"]})

    away_note = (f"This session does not run on {os.environ['COMPUTERNAME']}, where most of Russell's sessions do, and "
                 "a search of recent sessions here can't see those: report them as not searched.\n")

    def request_open(at, items, model, peer_title, hold, finish, **spawn):
        """Save the request for a worker on `items` (the lead first), so it can be sent again, and return its
        Launch, listed to the workers after it as `peer_title`. `spawn` goes to spawn_worker there."""
        ledger = load_ack_ledger(runtime_dir)
        keys = {prov[it["_source"]].conversation_key(it) for it in items}
        request = {"launch": uuid.uuid4().hex, "runtime_dir": runtime_dir, "items": items, "model": model,
                   "files": {name: data for it in items for name, data in remote_workers.item_files(runtime_dir, it["_id"]).items()},
                   "acks": {key: ledger[key] for key in keys if key in ledger},
                   "spawn": {"peers": peers_for(None, at), "mode_note": away_note + mode_note, **spawn}}
        request = json.loads(json.dumps(request, default=str))
        write_json_atomic(remote_workers.open_file(runtime_dir, request["launch"]), request)
        return send(at, request, peer_title, hold, finish)

    def send_again(entry):
        """The Launch that sends an unanswered launch's saved request again, or None when it can't be finished."""
        try:
            with open(remote_workers.open_file(runtime_dir, entry["launch"]), encoding="utf-8") as f:
                request = json.load(f)
        except (OSError, ValueError) as e:
            note(f"dispatch: {entry['items'][0]}'s saved request can't be read ({e}); its launch is given up on.")
            launch_holds.write_holds(runtime_dir, lambda holds, now: holds["inflight"].pop(entry["items"][0], None))
            return None
        it, *batch = request["items"]
        provider = prov.get(it["_source"])
        if not provider:  # its adapter didn't load, so the answer couldn't be recorded: held until it does
            if it["_source"] not in cfg["providers"]:
                launch_holds.write_holds(runtime_dir, lambda holds, now: holds["inflight"].pop(it["_id"], None))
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
                        else launch_holds.Launch(iid, title, launch, finish, hold))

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

        launches.append(launch_holds.Launch(iid, None, lambda job: launching.spawn_resume(it["session_id"], it["cwd"], repo), finish,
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
                                     own_only=bool(named)) if at else launch_holds.Launch(iid, peer_title, launch, finish, hold))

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
    left = launch_holds.run_launches([*filter(None, map(send_again, unanswered)), *launches], runtime_dir, tally, leave_running)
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
    loads = [f"{os.environ['COMPUTERNAME']} {capacity.load_text(load)}"]
    if others := cfg.get("computers"):
        rest += f"; {t['away']} launched and {t['held_away']} held for another computer"
        if silent := [name for name in others if name not in reached]:
            rest += f"; {', '.join(silent)} out of reach"
        loads += [f"{name} {capacity.load_text(records[name]['status'])}" for name in others if name in reached]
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
