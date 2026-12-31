"""The dispatch pass: which judged items on the pending list get a worker now, and on which computer.

Holds the lock a pass runs under, and the pass (DispatchPass).
capacity.py works out the room a computer has, launch_holds.py runs a pass's launches and records what they hold, and
remote_workers.py keeps the other computers' status and launches workers there. The rules are in
engine/poller-core.md. run-poller.py runs a pass.
"""
import contextlib
import json
import os
import time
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
import remote_workers  # noqa: E402  (the other computers' status, and launching there)
import sessions  # noqa: E402  (what is open, what each session holds, and the seen records)
from provider_base import HANDED, band_rank, named_account, received_dt  # noqa: E402


def _ack_item(it):
    """The item as the ack sweep reads it, stamped onto a worker's item's captured record at dispatch
    (`ackItem`): the item exactly as enumerated, with triage's `_bucket`, `_kind`, `_sender`, `_chaser`
    and the `_screen` flag. Dispatch deletes the pending entry that held those verdicts, so this copy is
    what lets the sweep still watch a conversation whose worker took the item but never replied
    (ack_sweep.dispatched_items), and an item sent back from another computer return to the list
    (remote_workers.save_status)."""
    return {"ackItem": json.loads(json.dumps(
        {k: v for k, v in it.items() if k not in ("_correspondent", "_conversationHolder", "_handTo", "_sentBack")},
        default=str))}


def launched_peer(hold, earlier=False):
    """A `claude agents`-shaped entry for a worker this pass launches, or one an `earlier` pass started
    that is still launching, which the pass's one scan may not list, so the workers decided after it list
    it in their duplicate checks too, with the title, account and computer its `hold` names. Its launch may
    yet fail, so the entry says so."""
    when = "from an earlier pass" if earlier else "this pass"
    return {"name": hold.title, "pid": when, "kind": "background", "state": f"launching {when}, may not have started",
            "configDir": hold.configDir, "computer": hold.computer}


def held_word(state):
    """The on-demand line's word for a conversation holder's state (the outcome lines in run-poller.py's header). A
    handed-off session is live and can take the resume instruction, so it reads as an open worker."""
    return "paused" if state == "paused" else "open"


# An orphan that ended within this window dispatches ahead of every other source; an older one waits
# behind every other needs-you item, so a backlog of stale sessions comes back only once the current
# mail, Slack and Trello work is dispatched.
ORPHAN_RECENT = timedelta(days=7)


def order_needs(needs_you_items, now=None):
    """The needs-you dispatch order. Recent orphans (ended within ORPHAN_RECENT) come first, then items sent
    back from another computer, both ahead of any priority band. Then every other source by band_rank
    (priority, level, referral - the queue policy defined once in provider_base) and `received`,
    descending. Older orphans come last. Each orphan group runs most recently ended first. An orphan with no
    readable time counts as recent."""
    now = now or datetime.now(timezone.utc)
    orphans = sorted((it for it in needs_you_items if it["_source"] == "orphan-sessions"),
                     key=lambda it: it.get("received") or "", reverse=True)
    other = sorted((it for it in needs_you_items if it["_source"] != "orphan-sessions"),
                   key=lambda it: ("_sentBack" in it, *band_rank(it), it.get("received") or ""), reverse=True)

    def recent(it):
        ended = received_dt(it)
        return ended is None or now - ended < ORPHAN_RECENT
    return ([it for it in orphans if recent(it)] + other + [it for it in orphans if not recent(it)])


# ---------------------------------------------------------------------------- pending list and dispatch

DISPATCH_LOCK_FILE = "dispatch.lock"
WAKE_NOTE_SENDS_PER_PASS = 1  # a run with --all-wake-notes sends every wake note it can
# Seconds an on-demand run or a pass waits for the dispatch lock, enough for a keeper pass: one computer's status, the
# wake notes at up to 90 each (session-mgr's bg_session.send_note), then the launches it waits for.
DISPATCH_LOCK_WAIT = remote_workers.STATUS_TIMEOUT + 90 * WAKE_NOTE_SENDS_PER_PASS + launch_holds.LAUNCH_WAIT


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
    `leave_running` (the keeper's passes) lets a slow launch run on past the pass (DispatchPass)."""
    with dispatch_lock(cfg["runtime_dir"]) as locked:
        if not locked:
            skipped = "dispatch: another pass holds the dispatch lock; skipped."
            print(skipped)
            if log:
                log(skipped)
            return
        dispatch_pass(cfg, prov, repo, config_repo, items, log=log, leave_running=leave_running)


# The most items one batch worker holds. A launch sweeps at most this many items sharing its conversation
# key into one batch. Forwarding into a live worker on a batch its provider named (batch_title) holds two
# kinds of item on the pending list: any item once that worker holds this many, until it ends, so one
# session's context stays bounded; and, for a source that holds by correspondent, an item whose hold
# identity has an open worker outside the batch, until that other worker ends.
BATCH_MAX = 25
_LAST_LOGGED_PASS = [None]  # the keeper's last logged pass summary, so an unchanged pass isn't logged again


# Why an item waits on the pending list, by what the pass counts it under, as the summary line says it. An item held
# for another computer (`held_away`) is counted beside these and named only when the config has other computers.
HELD = {"held_corr": "same correspondent", "held_conv": "conversation's worker still starting",
        "held_returned": "behind work sent back", "held_paused": "paused or handed-off worker", "held_cap": f"batch at {BATCH_MAX}",
        "held_waiting": "enough waiting for Russell", "held_room": "no room", "held_launching": "launch still running",
        "held_mode": "by a session mode", "held_account": "on a named account that can't serve"}


def dispatch_pass(*args, **kwargs):
    """Run one DispatchPass. Returns its `dispatched` plus `auto_dispatched` counts: one for each launch whose lead
    item was recorded seen, hand-overs aside."""
    return DispatchPass(*args, **kwargs).run()


class DispatchPass:
    """Open workers for the top judged items, as many as the computers have room for. The only code that opens
    item workers.

    `run` is the steps in order. Deciding stays in one thread and needs no launch to have finished: each launch takes
    its room, correspondent, conversation and batch as it is decided, so the items after it count it, and then every
    decided launch runs together (launch_holds.run_launches).
    An item that opens a worker, or is handed to a live one, is recorded seen and leaves the pending list;
    a held item stays on it for the next pass (`hold`). An item whose source isn't loaded this pass waits for a pass
    that has it. `channel`, `now`, `launcher_id` and `on_demand` carry an on-demand --channel run's flags
    and outcome lines. The pass ends with one summary line, printed, and written to `log` (the keeper's log)
    when given and the line differs from the last pass's.

    A keeper pass (`leave_running`) leaves slow launches running, and takes over the ones the pass before it
    left, finishing and counting them as its own (run_launches). Every pass, in any process, treats a launch
    still running by its in-flight record as one it decided itself: its items wait, and it holds its computer,
    correspondents and conversation.

    A pass asks each other computer for its status first, and `place` picks where each new worker opens. A
    launch on another computer sends it a saved request; one left without an answer is asked again, by the
    same request, so it opens one worker however often it is sent. The sessions that crashed on another computer
    join the pass's items, and that computer resumes the ones picked."""

    def __init__(self, cfg, prov, repo, config_repo, items, channel=None, now=False, launcher_id=None,
                 on_demand=None, log=None, leave_running=False):
        self.cfg, self.prov, self.repo, self.config_repo, self.items = cfg, prov, repo, config_repo, items
        self.channel, self.now, self.launcher_id = channel, now, launcher_id
        self.on_demand = [] if on_demand is None else on_demand
        self.log, self.leave_running = log, leave_running
        self.runtime_dir = cfg["runtime_dir"]
        # The pass's outcome counts, for its summary line, including leftovers it finishes (run_launches).
        # `dispatched` and `auto_dispatched` count the items a launch recorded seen, which in a keeper pass
        # includes a launch that failed (reconcile re-queues it); `launched` and `auto_launched` count the
        # launches that started a session.
        self.tally = Counter()
        self.launches = []   # the launches this pass decided on, run together once every item is decided
        self.swept = set()   # items an earlier launch this pass took into its batch
        self.stopped_here = {}  # each named account that can't take work on this computer, and why
        self.returned = set()  # the conversations and correspondents of the items sent back that still wait
        # How many items each conversation's live workers hold, whom they are from, and which conversations a
        # batch worker holds, read on the pass's first forward (count_conversations).
        self.conv_loads, self.conv_corrs, self.conv_batches = None, {}, set()

    def run(self):
        self.read_computers()
        self.read_holds()
        fresh = self.set_aside()
        # A pass with only launches left to take over or ask about again still runs, to finish them, and one whose
        # every item a mode or an account's limit holds still runs, to say so in its summary line.
        if not (fresh or launch_holds.leftovers() or self.unanswered
                or self.tally["held_mode"] or self.tally["held_account"]):
            print("dispatch: nothing pending.")  # printed only, so a quiet day's empty passes don't roll keeper.log over
            return 0
        self.read_sessions()
        self.record_scan_health()
        self.read_claims()
        self.read_room()
        self.decide(fresh)
        self.launch()
        self.report()
        return self.tally["dispatched"] + self.tally["auto_dispatched"]

    # ------------------------------------------------------------------------ what every step uses

    def note(self, line):
        print(line)
        if self.log:
            self.log(line)

    def hold(self, reason, line=None):
        """Count an item that stays pending for a later pass under `reason` (a HELD key, or `held_away`), with its
        on-demand line when it has one."""
        self.tally[reason] += 1
        if line:
            self.on_demand.append(line)

    def hold_for_correspondent(self, it):
        self.hold("held_corr", f"held {it['_id']} - an open worker on the same correspondent holds it, retry shortly")

    def skip(self, it, e):
        """Leave an item that can't be captured or decided, so it never stops the rest of the pass."""
        self.note(f"dispatch: {it['_id']} skipped this pass - deciding it failed: {type(e).__name__}: {e}")
        self.on_demand.append(f"drain failed - could not prepare {it['_id']}: {e}")

    def claim(self, corr):
        """Add one launch's correspondent, if it has one, to the shared record at once, so a pass that fails part way keeps it.
        Stamped when the launch finishes, so its LAUNCH_HOLD runs from when the worker exists."""
        if corr:
            launch_holds.claim(self.runtime_dir, corr)

    def recorded(self, it, triage_label):
        sessions.seen_record(self.runtime_dir, it["_source"], it["_id"], triage_label)
        pending.remove(self.runtime_dir, it["_source"], it["_id"])  # its worker is open either way

    def account_serves(self, it, at):
        """Whether the account an item runs on can take work on the computer `at`, "" for this one."""
        account = named_account(it)
        return not account or (account in (self.records[at].get("status") or {}).get("accounts", ()) if at
                               else account not in self.stopped_here)

    def may_open(self, it, at):
        """Whether a new worker on `it` may open on the computer `at`, "" for this one, room aside. A session that
        crashed on another computer opens only there, and that computer lists it only while its account can take work."""
        if "_home" in it:
            return at == it["_home"]
        return self.account_serves(it, at) and not (at and (
            it.get("needsThisComputer") or it.get("_sentBack") or self.launcher_id
            or it["_source"] in self.cfg["computers"][at]["skip_sources"]))

    def model_for(self, items):
        return self.cfg["worker_model_complex" if any(it["_complexity"] == "complex" for it in items) else "worker_model"]

    # ------------------------------------------------------------------------ reading the state

    def read_computers(self):
        """Ask the other computers for their status, and deliver the wake notes owed here."""
        launch_holds.restamp_leftovers(self.runtime_dir)  # first, so their records are fresh when this pass reads the holds
        self.reached = remote_workers.refresh_computers(
            self.cfg, merged=self.config_repo != self.repo,  # the same when git failed (ensure_main_worktree)
            log=self.log or print)
        if self.items is None:  # read after the refresh, which puts the items sent back on the list
            self.items = pending.load_all(self.runtime_dir)
        self.records = computers.load_all(self.runtime_dir)
        computers.add_reading(self.runtime_dir)
        self.started = datetime.now(timezone.utc)
        if not self.channel and launching.load_wake_notes_owed(self.runtime_dir):
            try:
                launching.deliver_wake_notes(self.runtime_dir, self.repo, sessions.all_agents(self.runtime_dir), self.started,
                                             most=self.cfg.get("wake_note_sends", WAKE_NOTE_SENDS_PER_PASS))
            except Exception as e:  # a bad owed entry never stops dispatch
                print(f"wake note: delivery failed - {e}. Dispatch continues.")

    def read_holds(self):
        """What earlier launches hold, and the modes that are on."""
        self.holds = launch_holds.Holds(self.runtime_dir, self.started)
        # An on-demand run leaves these to the keeper, so its lines cover its own channel alone.
        self.unanswered = [] if self.channel else self.holds.unanswered(self.reached, remote_workers.RESEND_AFTER)
        self.work_modes = [] if self.channel else opening.modes_on()
        self.mode_note = (
            "Russell asked for this work, so it goes ahead under any session mode that judges the work.\n" if self.channel
            else "".join(f"{mode.title} mode's check already let this work through.\n" for mode in self.work_modes))

    def set_aside(self):
        """The items this pass may open a worker on, with the sessions that crashed on another computer. Drops any
        already recorded seen from the pending list, and holds the ones whose launch is still running, a session mode
        holds (opening.py; an on-demand --channel run is work someone asked for, so no mode holds its items), or whose
        account can't serve. A crashed session's own computer keeps its seen record and checks its account."""
        # The dispatch lock makes this pass the only writer of needs-you and auto-handle seen records while it
        # runs, so one read of the seen record up front is the still-pending check for the whole pass.
        seen_by, unseen, fresh = {}, [], []
        for it in self.items:
            source = it["_source"]
            if source not in self.prov:
                continue
            if source not in seen_by:
                seen_by[source] = provider_base.load_seen(self.runtime_dir, source)
            if self.prov[source].recorded(it, seen_by[source]):
                pending.remove(self.runtime_dir, source, it["_id"])
                continue
            if it.get("_sentBack"):
                provider = self.prov[source]
                self.returned |= {provider.conversation_key(it), sessions.hold_identity(provider, it)} - {None}
            unseen.append(it)
        crashed = [] if self.channel or "max_launches" in self.cfg else remote_workers.crashed(self.cfg, self.reached)
        for it in [*unseen, *crashed]:
            if it["_id"] in self.holds.items:  # its launch is still running; it stays pending until that finishes
                self.hold("held_launching", f"held {it['_id']} - its worker is still launching, retry shortly")
                continue
            if opening.held_by(it, self.work_modes):  # it stays pending until the mode ends
                self.hold("held_mode")
                continue
            try:
                account = None if "_home" in it else named_account(it)
                if account and not headless.can_serve(account, self.runtime_dir):
                    self.stopped_here[account] = f"the {account} account is out of usage or signed out"
                stopped = not any(self.may_open(it, at) for at in ("", *self.reached)) and self.stopped_here[account]
            except ValueError as e:  # a mistake in the account names file, which the digest reports too
                stopped = str(e)
            if stopped:  # it stays pending until the account can serve again
                self.hold("held_account", f"held {it['_id']} - {stopped}")
                continue
            fresh.append(it)
        return fresh

    def read_sessions(self):
        """Every computer's sessions, read once."""
        self.agents = sessions.all_agents(self.runtime_dir)
        self.live = sessions.live_session_ids(self.agents)
        # None when the scan failed: fail closed, opening no new needs-you workers this pass.
        self.waiting = sessions.waiting_count(self.agents)

    def record_scan_health(self):
        """Record whether the session scan worked, and open its diagnostic session when it keeps failing."""
        if self.channel:  # scan health and its diagnostic are the scheduled keeper's
            return
        alert = False
        with provider_health.health_lock(self.runtime_dir):
            health = provider_health.load_health(self.runtime_dir)
            if self.waiting is None:
                fails = provider_health.record_scan_failure(health)
                if fails >= provider_health.SCAN_FAILURE_ALERT_THRESHOLD and provider_health.scan_failure_alert_due(health):
                    alert = True
                    health[provider_health.POLLER_KEY]["last_scan_failure_alert_ts"] = datetime.now(timezone.utc).isoformat()
                provider_health.save_health(self.runtime_dir, health)
            elif health.get(provider_health.POLLER_KEY, {}).get("tab_scan_consecutive_failures"):
                provider_health.record_scan_ok(health)
                provider_health.save_health(self.runtime_dir, health)
        # Launched after the health lock is released, since a launch can take a while. While a session mode that
        # judges the work is on, the repair waits, unasked, since the question is an AI call and this pass holds
        # the dispatch lock. The alert comes up again after its cooldown.
        if alert and not self.work_modes:
            provider_health.spawn_scan_diagnostic(self.repo, self.runtime_dir, self.cfg["worker_model"])

    def read_claims(self):
        """The correspondents and conversations that open workers, running launches and recent launches hold, and
        the sessions a new worker checks for the same work."""
        # Correspondents that already have an open worker - seed of the dispatch hold, which applies only
        # to a source that holds by correspondent (hold_identity). A second needs-you item sharing one waits.
        # Grown as items dispatch (auto-handle and needs-you both register their hold identity), so even two
        # in the SAME pass don't both spawn - the first claims the identity and the rest wait.
        # Recomputed each pass from live sessions, never a stored flag, so a dead worker frees it within one
        # pass (see open_correspondents).
        self.active_correspondents = sessions.open_correspondents(self.runtime_dir, self.live) | self.holds.corrs
        # One conversation, one worker: a new item whose conversation a live worker already holds is handed
        # to that worker instead of getting its own, one whose worker closed paused waits for it to be
        # resumed, and a conversation whose worker is still starting, or launched this pass, holds its later
        # items until that worker can receive them.
        self.open_convs = sessions.open_conversations(self.runtime_dir, self.agents)
        # A conversation whose launch an earlier pass left running is held as one claimed this pass is.
        self.claimed_convs = set(self.holds.convs)
        # The duplicate check's session list: the scan and the launches still running from an earlier pass,
        # plus the workers this pass decided before this one (peers_for); None when the scan failed, so a seed
        # never claims a partial list is all the live sessions.
        self.peers = None if self.agents is None else list(self.agents) + [
            launched_peer(hold, earlier=True) for hold in self.holds.running if hold.title]

    def read_room(self):
        """How many more needs-you workers may open this pass (`waiting_budget`), and how many workers each computer
        can take (`room`, this one first). A needs-you launch takes one from each, an auto-handle launch one from
        `room`, and a hand-over neither."""
        # Launches still running whose session the scan doesn't list by name yet, so each is counted once.
        named = {(a.get("name") or "").strip() for a in self.agents or [] if a.get("pid")}
        unlisted = [hold for hold in self.holds.running if not hold.title or hold.title not in named]
        # A needs-you launch an earlier pass left running takes from the budget too, as one decided this
        # pass does, unless it is on a computer out of reach.
        self.starting = sum(1 for hold in unlisted if hold.slot == "needs" and not (
            hold.computer and computers.out_of_reach(self.records.get(hold.computer, {}))))
        self.waiting_budget = sessions.waiting_room(
            None if self.waiting is None else self.waiting + self.starting, self.cfg)
        self.load = capacity.own_load(self.runtime_dir, self.agents)
        room = {"": capacity.openings(self.load),
                **{name: remote_workers.openings_there(self.records[name])
                   for name in self.cfg.get("computers") or {} if name in self.reached}}
        # A computer an earlier pass's launches are still going to gets nothing more until they end.
        self.room = {at: 0 if at in self.holds.opening_on else n for at, n in room.items()}
        self.can_open = ", ".join(f"{n} on {at or os.environ['COMPUTERNAME']}" for at, n in self.room.items())

    # ------------------------------------------------------------------------ deciding each item

    def decide(self, fresh):
        """Decide the auto-handle items, then the needs-you items in order_needs order, or needs-you first while
        nothing waits for Russell."""
        self.needs = order_needs([it for it in fresh if it.get("_bucket") == "needs-you"])
        # auto-handle items get a worker too (they need a browser to act), but the worker acts and CLEARs the
        # source without ever waiting on Russell - so they resolve fast, and the count waiting for him, which
        # gates needs-you, never holds them back. They wait for a computer with room like any other.
        auto = [it for it in fresh if it.get("_bucket") == "auto-handle"]
        for group in (self.needs, auto):  # an item whose launch failed lately goes behind the others (FAILED_BEHIND)
            group.sort(key=lambda it: it["_id"] in self.holds.failed)
        # Russell always has something to work on: with nothing waiting for him, needs-you items take the openings first.
        needs_first = bool(self.needs) and self.waiting is not None and self.waiting + self.starting == 0
        if not needs_first:
            self.decide_auto(auto)
        for pos, it in enumerate(self.needs):
            if (it["_source"], it["_id"]) not in self.swept:
                self.decide_needs(it, pos)
        if needs_first:
            self.decide_auto(auto, behind_needs=True)

    def behind_returned(self, it, provider):
        """Hold an item behind one that was sent back in its conversation or from its correspondent, whatever that one
        waits for, so it can't open elsewhere first. True when held. One the security screen flagged never waits."""
        if it.get("_sentBack") or it.get("_screen") or not self.returned & {
                provider.conversation_key(it), sessions.hold_identity(provider, it)}:
            return False
        self.hold("held_returned", f"held {it['_id']} - an earlier item sent back from another computer goes first")
        return True

    def decide_auto(self, auto, behind_needs=False):
        for it in auto:
            try:
                if self.behind_returned(it, self.prov[it["_source"]]):
                    continue
                if behind_needs and sessions.held_for_correspondent(
                        sessions.hold_identity(self.prov[it["_source"]], it), self.active_correspondents):
                    self.hold_for_correspondent(it)  # behind the needs-you item sharing it, decided before it
                    continue
                at = self.place(it, must_open=self.now)
                if at is None:
                    self.hold("held_room", f"held {it['_id']} - no computer has room (--now skips this wait)")
                    continue
                self.plan_auto(it, at)
                self.room[at] -= 1
            except Exception as e:
                self.skip(it, e)

    def decide_needs(self, it, pos):
        """Decide one needs-you item, at `pos` in `self.needs`."""
        # A session that crashed on another computer comes along even while its source's adapter isn't loaded here.
        provider = self.prov.get(it["_source"]) or provider_base.ProviderBase()
        iid = it["_id"]
        key = provider.conversation_key(it)
        corr = sessions.hold_identity(provider, it)
        if self.behind_returned(it, provider):
            return
        # Ahead of the correspondent hold and the wait for room: a worker already open on this conversation takes
        # the item, which costs no new session.
        if self.routed(it, provider, key):
            return
        # A failed hand-over means the holder can't take the item, so it launches rather than waiting
        # behind that same holder's correspondent; its seed names the holder instead.
        if "_conversationHolder" not in it and sessions.held_for_correspondent(corr, self.active_correspondents):
            # An earlier item sharing its source's hold identity is still open (a live worker, or one
            # dispatched earlier this pass). It stays pending with its verdicts until that worker clears.
            self.hold_for_correspondent(it)
            return
        # --now skips the wait for room, but a failed session scan (waiting None) still holds. An item
        # routed to its conversation's live worker never waits: handing it over costs no session, and the
        # launch after a failed delivery opens whether or not there is room, one per such item.
        must_open = self.now and self.waiting is not None
        at = (self.home_of(it["_handTo"]) if "_handTo" in it else
              self.place(it, must_open) if self.waiting_budget > 0 or must_open else None)
        if at is None and "_handTo" not in it:
            enough = self.waiting_budget <= 0
            self.hold("held_waiting" if self.waiting is not None and enough else "held_room", f"held {iid} - " + (
                "session scan failed, retry shortly" if self.waiting is None else
                f"{'enough sessions already wait for Russell' if enough else 'no computer has room'} "
                "(--now skips this wait)"))
            return
        try:
            if not self.plan_needs(it, pos, provider, key, corr, at):
                return
        except Exception as e:
            self.skip(it, e)
            return
        # The launch takes its room and its correspondent now, while it is decided, so the items after it
        # this pass count it whether or not it has started yet. A hand-over takes no room, but it holds its
        # correspondent too: its note may not be delivered, and then it launches its own worker.
        if "_handTo" not in it:
            self.waiting_budget -= 1
            self.room[at] -= 1
        if corr:
            self.active_correspondents.add(corr)

    def routed(self, it, provider, key):
        """Apply conversation_route to one item: True when the item is held (the caller moves on), False
        when it dispatches, with `_handTo` naming its conversation's live worker when it has one."""
        route = sessions.conversation_route(key, self.open_convs, self.claimed_convs, bool(it.get("_screen")))
        if route == "hold":  # the next pass forwards it to the worker that claimed its conversation
            self.hold("held_conv", f"held {it['_id']} - a worker launched in the last few minutes holds its conversation, "
                                   "retry shortly")
            return True
        if route in ("paused", "handoff"):  # retried each pass until its holder is resumed, ends, or its pause expires
            self.hold("held_paused", f"held behind {held_word(route)} worker {self.open_convs[key][0]} on {self.channel}.")
            return True
        if route != "forward":
            return False
        holder = self.open_convs[key][0]
        home = self.home_of(holder)
        if (home and (home not in self.reached or remote_workers.refused(self.records[home]) or self.launcher_id
                      or it.get("_sentBack"))
                or not self.account_serves(it, home or "")):
            # Its holder is on another computer that can't take it now or that sent it back, or its account
            # can't take work where the holder is, or the launching session waits on a worker, which only this
            # computer can start for it.
            self.hold("held_away", f"held behind open worker {holder} on {self.channel}.")
            return True
        self.count_conversations()
        # The cap and the correspondent hold below apply to a batch its provider named; an ordinary
        # conversation's worker takes every follow-up in it.
        batched = key in self.conv_batches
        corr = sessions.hold_identity(provider, it)
        if batched and self.conv_loads[key] >= BATCH_MAX:  # until the full worker ends; then the next pass launches a new batch
            self.hold("held_cap", f"held {it['_id']} - the open worker on its conversation already holds "
                                  f"{BATCH_MAX} items, retry once it ends")
            return True
        if batched and corr not in self.conv_corrs[key] and sessions.held_for_correspondent(corr, self.active_correspondents):
            # An item whose hold identity already has an open worker outside this batch waits for that
            # worker to finish.
            self.hold_for_correspondent(it)
            return True
        # The item dispatches with the holder named: its launch hands it to the holder as a note
        # (spawn_worker), and starts its own worker only when the note can't be delivered. That
        # worker's seed names the live session already on the conversation, so the two settle which
        # one keeps it (worker-core §2).
        it["_handTo"] = holder
        it["_conversationHolder"] = ((provider_base.live_agent(holder, self.agents) or {}).get("name") or "").strip() or holder
        # Counted against the holder now, while the pass decides, so the cap and the correspondent hold
        # see it for the items after it this pass; a hand-over that falls back to a launch still counts.
        self.conv_loads[key] += 1
        if batched and corr:
            # So a later item this pass sharing its hold identity, on another conversation, waits.
            self.conv_corrs[key].add(corr)
            self.active_correspondents.add(corr)
        return False

    def count_conversations(self):
        """Read what each conversation's live workers hold, once a pass. Every item of a conversation's worker
        carries its key, so this is that worker's load for the BATCH_MAX cap and the correspondents it has."""
        if self.conv_loads is not None:
            return
        self.conv_loads = Counter()
        for _, rec in sessions.worker_items(self.runtime_dir, self.live):
            key = rec.get("conversationKey")
            self.conv_loads[key] += 1
            self.conv_corrs.setdefault(key, set()).add(rec.get("correspondent"))
            if rec.get("batch"):
                self.conv_batches.add(key)

    def home_of(self, holder):
        """The other computer a live session runs on, or None for this one."""
        return (provider_base.live_agent(holder, self.agents) or {}).get("computer")

    def place(self, it, must_open):
        """Where a new worker on `it` opens: "" for this computer, another computer's name, or None to wait. An
        item that `must_open` opens here rather than wait, when its account can take work here."""
        if "max_launches" in self.cfg:
            fits = sum(bool(job.hold.slot) for job in self.launches) < self.cfg["max_launches"]
            return "" if fits and self.may_open(it, "") else None
        at = next((at for at, n in self.room.items() if n > 0 and self.may_open(it, at)), None)
        return "" if at is None and must_open and self.may_open(it, "") else at

    def choose_batch(self, it, pos, provider, key):
        """The later items sharing `it`'s conversation that its worker takes too (poller-core, "One
        conversation, one worker")."""
        batch = []
        for other in self.needs[pos + 1:]:
            if len(batch) + 1 >= BATCH_MAX:
                break
            if (other["_source"] != it["_source"] or other.get("_screen")
                    or provider.conversation_key(other) != key):
                continue
            if sessions.held_for_correspondent(sessions.hold_identity(provider, other), self.active_correspondents):
                continue
            batch.append(other)
        return batch

    # ------------------------------------------------------------------------ the launches decided on
    #
    # The `plan_` methods capture items and add Launches; each Launch's `finish` records how it ended.

    def peers_for(self, job, at=None):
        """Only the earlier launches, so of two workers on the same work the later one defers; `job` None (a wake
        note, written after every launch, or a request, written before its launch joins the list) lists them all. A
        session on another computer than `at`, the reader's (None for this one), says where it is."""
        if self.peers is None:
            return None
        earlier = self.launches[:self.launches.index(job)] if job in self.launches else self.launches
        listed = self.peers + [launched_peer(other.hold) for other in earlier if other.hold.title]
        return [p if p.get("computer") == at else
                {**p, "state": f"{p.get('state') or p.get('status')}, on {p.get('computer') or os.environ['COMPUTERNAME']}"}
                for p in listed]

    def plan_auto(self, it, at):
        """Decide the launch at `at` of an auto-handle worker, which executes a standing rule and clears the source
        immediately. It is recorded with its own triage, so capture stamps the json and the seed
        names engine/auto-handle.md, whose branch the worker runs (act -> CLEAR -> queue digest -> close up). Its
        correspondent is stamped, and registered when its source holds by correspondent, so a needs-you item
        sharing it that is decided later in the pass waits behind it.

        Auto-handle sits outside conversation routing both ways: its worker runs a standing rule and
        closes without surfacing anything, so it can't hold a needs-you follow-up, and a needs-you
        holder lacks the standing rule to run an auto-handle item."""
        provider = self.prov[it["_source"]]
        it["_correspondent"] = provider.correspondent(it)
        json_file = launching.capture_item(provider, it, self.runtime_dir)
        launching.stamp_item_fields(json_file, **_ack_item(it))
        corr = sessions.hold_identity(provider, it)
        if corr:
            self.active_correspondents.add(corr)
        title = launching.worker_title(it["_id"], json_file)
        hold = launch_holds.Hold([it["_id"]], [corr] if corr else [], slot="auto", title=title,
                                 configDir=launching.account_dir(it))
        self.add_worker([it], at, json_file, hold, self.finish_auto(it, corr, bool(at)), title=title)

    def plan_needs(self, it, pos, provider, key, corr, at):
        """Capture a needs-you item and decide its launch at `at`. False when it needs none after all."""
        if "_home" in it:  # there is nothing to capture here: its history and its record are there
            self.plan_resume_there(it, at)
            return True
        it["_correspondent"] = provider.correspondent(it)
        json_file = launching.capture_item(provider, it, self.runtime_dir)
        stamp = _ack_item(it)
        if it.get("_screen"):
            stamp["screen"] = it["_screen"]  # so the worker leads with the injection warning
        if it.get("_selfAuthenticated"):
            stamp["selfAuthenticated"] = True  # so the worker's own re-screen acts on Russell's own directive
        # So the conversation's later items count against this worker's load and sweep into its batch.
        # A fallback launch beside a live holder takes neither: session-mgr records it on the work too,
        # but the holder started earlier and keeps receiving the conversation's items while it runs.
        # Nor does a screen-flagged item's worker, which exists to put the warning in front of Russell.
        claims_conv = bool(key and "_conversationHolder" not in it and not it.get("_screen"))
        if claims_conv:
            stamp["conversationKey"] = key
        launching.stamp_item_fields(json_file, **stamp)
        if it["_source"] == "orphan-sessions":
            return self.plan_resume(it, corr)
        batch = self.choose_batch(it, pos, provider, key) if claims_conv else []
        self.plan_worker(it, batch, provider, key, corr, json_file, claims_conv, at)
        return True

    def plan_resume(self, it, corr):
        """Decide the resume of an orphaned session, or drop the item and return False when its session is running
        again. A failed resume stays unrecorded and pending, so the same orphan, whose id changes only when it ends
        again, is tried again on a later pass."""
        iid = it["_id"]
        baseline = launching.wake_baseline(it["session_id"])
        if launching.resumed_since(it, baseline, self.agents):  # by hand while the orphan listing was down, say
            pending.remove(self.runtime_dir, it["_source"], iid)
            print(f"{iid}: its session was resumed since it was listed; dropped from the pending list without a resume.")
            return False

        def resume(job):
            # A note is written as its session launches, once every launch of the pass is decided, so it lists them all.
            return launching.resume_orphan(self.runtime_dir, it, self.peers_for(None), self.mode_note, self.repo)

        def finish(short_id, tally):
            if not short_id:
                tally["failed"] += 1
                return
            tally["launched"] += 1
            # The note goes out from a later pass, once the session is reachable.
            launching.record_resumed(self.runtime_dir, short_id, it, self.peers_for(None), baseline, self.mode_note)
            self.claim(corr)
            tally["dispatched"] += 1

        self.launches.append(launch_holds.Launch(
            launch_holds.Hold([iid], [corr] if corr else [], slot="needs"),
            resume, finish))
        return True

    def plan_resume_there(self, it, at):
        """Decide the resume, on the computer `at`, of a session that crashed there."""
        request = remote_workers.save_request(self.runtime_dir, [it], None, (), self.mode_note,
                                              peers=self.peers_for(None, at))
        self.launches.append(self.launch_there(at, request, launch_holds.Hold([it["_id"]], slot="needs"),
                                               self.finish_resume_there))

    @staticmethod
    def finish_resume_there(resumed, tally):
        """The Launch `finish` of a resume on another computer, which keeps the item's record itself."""
        tally["launched" if resumed else "failed"] += 1
        tally["away"] += bool(resumed)

    def plan_worker(self, it, batch, provider, key, corr, json_file, claims_conv, at):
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
            other_json = launching.capture_item(provider, other, self.runtime_dir)
            launching.stamp_item_fields(other_json, conversationKey=key, **named, **_ack_item(other),
                                        **({"selfAuthenticated": True} if other.get("_selfAuthenticated") else {}))
            batch_files.append((other["_id"], other_json, other))
            # Taken now, so no later item this pass launches on its own or beside it; a batch whose launch
            # fails leaves them pending for the next pass.
            self.swept.add((other["_source"], other["_id"]))
            if other_corr := sessions.hold_identity(provider, other):
                self.active_correspondents.add(other_corr)
        if named:
            launching.stamp_item_fields(json_file, **named)
        if claims_conv:
            self.claimed_convs.add(key)
        title = launching.batch_title(subject, len(batch), iid, json_file) if batch else launching.worker_title(iid, json_file)
        # The worker's launch names its conversation as its work, so the next item in it finds this
        # worker (open_conversations); a screen-flagged item's worker, which exists to put the warning
        # in front of Russell, names none.
        work = key if key and not it.get("_screen") else None
        # A flagged item's subject-built title stays out of other seeds, and so does a hand-over's, which
        # usually opens no session.
        peer_title = None if it.get("_screen") or "_handTo" in it else title
        corrs = [c for c in [corr, *(sessions.hold_identity(provider, other) for other in batch)] if c]
        hold = launch_holds.Hold([iid, *(other["_id"] for other in batch)], corrs, key if claims_conv else None,
                                 None if "_handTo" in it else "needs", peer_title, launching.account_dir(it))
        self.add_worker([it, *batch], at, json_file, hold,
                        self.finish_worker(it, batch, provider, key, corr, json_file, bool(at)),
                        batch_files, title=title, work=work, own_only=bool(named))

    def add_worker(self, items, at, json_file, hold, finish, batch_files=(), **spawn):
        """Add the Launch at `at` of a worker on `items` (the lead first), which holds `hold`. `spawn` goes
        to spawn_worker."""
        lead, model = items[0], self.model_for(items)
        if at:
            keys = {self.prov[it["_source"]].conversation_key(it) for it in items}
            request = remote_workers.save_request(self.runtime_dir, items, model, keys, self.mode_note,
                                                  peers=self.peers_for(None, at), **spawn)
            self.launches.append(self.launch_there(at, request, hold, finish))
            return

        def launch(job):
            return launching.spawn_worker(
                lead["_id"], json_file, self.repo, self.runtime_dir, model, self.cfg["local_dir"], self.config_repo, lead,
                peers=self.peers_for(job), resume_launcher=self.launcher_id, mode_note=self.mode_note,
                batch=batch_files, **spawn)
        self.launches.append(launch_holds.Launch(hold, launch, finish))

    def launch_there(self, at, request, hold, finish):
        lead = request["items"][0]["_id"]

        def unanswered():
            self.note(f"dispatch: {lead} - no answer from {at} about its launch; held until it answers.")
            self.on_demand.append(f"held {lead} - its worker is still launching, retry shortly")
        return remote_workers.launch(self.cfg, at, request, hold, finish, self.note, unanswered)

    def ask_again(self, hold):
        """The Launch that sends an unanswered launch's saved request again, or None when it can't be finished."""
        try:
            request = remote_workers.saved_request(self.runtime_dir, hold.launch)
        except (OSError, ValueError) as e:
            self.note(f"dispatch: {hold.items[0]}'s saved request can't be read ({e}); its launch is given up on.")
            launch_holds.drop(self.runtime_dir, hold.items[0])
            return None
        it, *batch = request["items"]
        if "_home" in it:
            return self.launch_there(hold.computer, request, hold, self.finish_resume_there)
        provider = self.prov.get(it["_source"])
        if not provider:  # its adapter didn't load, so the answer couldn't be recorded: held until it does
            if it["_source"] not in self.cfg["providers"]:
                launch_holds.drop(self.runtime_dir, it["_id"])
            return None
        corr = sessions.hold_identity(provider, it)
        finish = (self.finish_auto(it, corr, True) if hold.slot == "auto" else
                  self.finish_worker(it, batch, provider, provider.conversation_key(it), corr,
                                     os.path.join(self.runtime_dir, "items", f"{it['_id']}.json"), True))
        return self.launch_there(hold.computer, request, hold, finish)

    def left_pending(self, it, away, tally):
        """Count a launch that opened nothing. True when its items all stay unrecorded and pending, so the
        next pass picks them up again; False when its lead item is recorded all the same, for reconcile to re-queue,
        while its batch stays pending."""
        tally["failed"] += 1
        if not (self.channel or away or it.get("_sentBack")):  # reconcile can't re-queue one its first worker archived
            return False
        self.on_demand.append(f"drain failed - the worker for {it['_id']} did not launch")
        return True

    def finish_auto(self, it, corr, away):
        """The Launch `finish` of an auto-handle worker, on another computer when `away`."""
        iid = it["_id"]

        def finish(spawned, tally):
            if spawned:
                tally["auto_launched"] += 1
                tally["away"] += away
                self.on_demand.append(f"launched auto-handle worker for {iid}")
            elif self.left_pending(it, away, tally):
                return
            self.recorded(it, "auto-handle")
            self.claim(corr)
            tally["auto_dispatched"] += 1
        return finish

    def finish_worker(self, it, batch, provider, key, corr, json_file, away):
        """The Launch `finish` of a needs-you worker on `it` and its `batch`, on another computer when `away`."""
        iid = it["_id"]

        def finish(spawned, tally):
            if spawned == HANDED:
                self.handed(it, key, json_file, corr, tally)
                return
            if spawned:
                tally["launched"] += 1
                tally["away"] += away
                self.on_demand.append(f"launched worker for {iid}" + (f" with {len(batch)} more in its batch"
                                                                       if batch else ""))
                # Each swept item is recorded and archived as its own launch is, under the one worker.
                for other in batch:
                    self.recorded(other, "needs-you")
                    if provider.clear(other):
                        tally["spawn_archived"] += 1
                    self.claim(sessions.hold_identity(provider, other))
                tally["batched"] += len(batch)
            elif self.left_pending(it, away, tally):
                return
            self.recorded(it, "needs-you")
            # Archive the one-message source NOW that a worker is open on it and the item is recorded seen,
            # so the open session is the tracker and the inbox holds only untriaged mail. Done last, and only
            # on a launch that returned a session id: a failed archive leaves the mail in the inbox
            # (reconcile re-queues it if the worker dies), and a failed launch never archives mail nobody is
            # working. A worker that dies after the archive is resumed by orphan-sessions, same as for a §2d
            # early clear.
            if spawned and provider.clear(it):
                tally["spawn_archived"] += 1
            self.claim(corr)
            tally["dispatched"] += 1
        return finish

    def handed(self, it, key, json_file, corr, tally):
        """Record an item its launch handed to its conversation's live worker. The source is left for the
        holder to clear when it finishes the item: a holder that closes without handling the note leaves
        an email in the inbox, and reconcile re-queues it once the holder ends."""
        # So the conversation's later items count against this worker (worker_items).
        launching.stamp_item_fields(json_file, conversationKey=key)
        self.recorded(it, "needs-you")
        tally["forwarded"] += 1
        if key in self.conv_batches:
            self.claim(corr)
        self.on_demand.append(f"held behind open worker {it['_handTo']} on {self.channel}.")

    # ------------------------------------------------------------------------ launching and reporting

    def launch(self):
        if self.launcher_id and self.launches:
            launching.ensure_session_cli()  # loaded once here, since loading it changes sys.path, before the threads start
        began = time.monotonic()
        jobs = [*filter(None, map(self.ask_again, self.unanswered)), *self.launches]
        self.left = launch_holds.run_launches(jobs, self.runtime_dir, self.tally, self.leave_running)
        self.launch_secs = time.monotonic() - began

    def report(self):
        """Print the pass's summary line, and log it."""
        t = self.tally
        buf = ("session scan failed" if self.waiting is None else
               f"{self.waiting}/{self.cfg['target_reviewable']} waiting for Russell")
        outcome = (f"launched {t['launched']} worker(s) (+{t['batched']} batched item(s), {t['spawn_archived']} "
                   f"source item(s) cleared at spawn) and {t['auto_launched']} auto-handle, {t['failed']} failed, "
                   f"{self.left} still launching")
        rest = (f"{t['forwarded']} handed to the live worker on their conversation; "
                f"held {sum(t[reason] for reason in (*HELD, 'held_away'))}: "
                f"{', '.join(f'{t[reason]} {words}' for reason, words in HELD.items())}; {buf}")
        loads = [f"{os.environ['COMPUTERNAME']} {capacity.load_text(self.load)}"]
        if others := self.cfg.get("computers"):
            rest += f"; {t['away']} launched and {t['held_away']} held for another computer"
            if silent := [name for name in others if name not in self.reached]:
                rest += f"; {', '.join(silent)} out of reach"
            loads += [f"{name} {capacity.load_text(self.records[name]['status'])}" for name in others if name in self.reached]
        line = (f"dispatch: room for {self.can_open}; {outcome}, in {self.launch_secs:.1f}s; {rest}; "
                f"{', '.join(loads)}")
        print(line)
        # The keeper dispatches every minute, so a pass whose line matches the last one logged (its timing
        # and the computers' room and loads aside) is left out of the log, keeping a long stretch of identical held passes
        # from rolling it over.
        same = (outcome, rest)
        if self.log and _LAST_LOGGED_PASS[0] != same:
            _LAST_LOGGED_PASS[0] = same
            self.log(line)
