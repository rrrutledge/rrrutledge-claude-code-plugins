"""Settles finished and unfinished work against the sources: re-queues an item still unhandled with no
live worker on it, and stops a parked worker whose items someone else already finished.
"""
import json
import os
import time
from datetime import datetime, timedelta, timezone

import computers  # noqa: E402  (asking another computer to run this script, and what each last answered)
import provider_base  # noqa: E402  (load_seen and live_agent, which several modules call)
import sessions  # noqa: E402  (what is open and what each session holds)
from provider_base import bg_session, write_json_atomic  # noqa: E402


HANDLED_FILE = "reconciled.json"


def _item_source_ref(runtime_dir, iid):
    """(messageId, capture-time) from a captured items/<id>.json, or (None, None).

    The messageId is the handle on the source object the reconcile checks against the live inbox.
    (None, None) covers the items that were recorded seen without a capture - correctly-filed junk -
    and any json that can't be read; both mean there is nothing to observe."""
    try:
        with open(os.path.join(runtime_dir, "items", f"{iid}.json"), encoding="utf-8") as f:
            rec = json.load(f)
    except (OSError, ValueError):
        return None, None
    try:
        ts = datetime.fromisoformat(rec["ts"]).timestamp()
    except (KeyError, TypeError, ValueError):
        ts = None
    return rec.get("messageId"), ts


def load_handled(runtime_dir):
    """The per-source id sets whose source object has been observed gone from the inbox.

    A message that left the inbox stays gone, so an item only ever needs proving handled once. The
    memo is what keeps the reconcile's per-cycle cost flat: without it every cycle would re-read every
    captured item's json - thousands of small reads, growing forever with seen-state - to re-derive an
    answer that cannot change. Missing or corrupt reads as empty, and the next cycle re-derives the
    whole set, so losing this file costs one slow cycle and nothing else."""
    try:
        with open(os.path.join(runtime_dir, HANDLED_FILE), encoding="utf-8") as f:
            data = json.load(f)
        return {k: set(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def save_handled(runtime_dir, handled):
    write_json_atomic(os.path.join(runtime_dir, HANDLED_FILE),
                      {k: sorted(v) for k, v in handled.items()})


def reconcile_unhandled(runtime_dir, cfg, providers, live, dry_run=False):
    """Re-queue every item whose source object is still unhandled with no live worker session on it.

    Completion is read off the source itself. A worker that finished archived the message, so the
    message is gone from the inbox and its item drops out of consideration on its own. What remains -
    still sitting in the inbox, with no live worker session working it - was never finished, and the
    reason doesn't matter: the worker self-terminated, it died, or its archive call silently failed.
    Dropping the seen key re-enumerates it as a fresh item, and the ordinary machinery takes it
    from there (worker-core's situational-check recognizes an already-answered thread and closes
    quietly; a genuinely open one surfaces as a normal needs-you item).

    Email and Trello. Email reads completion off the inbox; Trello reads it off the boards -
    `still_in_inbox_ids()` returns the ids of every startable card, and a seen id still in that set is a
    card whose worker crashed before running CLEAR (CLEAR bumps the card's Start, minting a new id, so a
    cleared card's old id drops out of the set on its own). `still_in_inbox_ids()` is None on the
    remaining providers, so Slack, Teams and orphan-sessions are skipped and keep resurfacing on their
    own source's terms.

    Three guards, each load-bearing:
      - an item awaiting the daily digest sits in the inbox BY DESIGN, so the digest queue is excluded;
        without that every queued fyi/junk item would requeue on every cycle
      - a live worker id means a session is open on it: being worked, or parked for Russell; so does
        a live session the worker handed its work to (worker_items)
      - the launch grace (orphan_grace_minutes) covers the window where a just-dispatched worker hasn't
        written its .session file yet and so briefly looks session-less

    Both fail-safes point the same way, at reconciling nothing rather than requeuing live work: a
    session scan that can't run skips the cycle, and a provider whose inbox listing fails skips that
    provider, since an empty id set would otherwise read as "every item is archived".

    Under `dry_run` it counts and prints what it would requeue, touching no state.

    `live` is the cycle's live_session_ids, None when its session scan failed."""
    if live is None:
        print("reconcile: could not scan for live worker sessions; skipped this cycle.")
        return 0
    try:
        queued = {r.get("id") for r in json.loads(sessions.seen_state("queue-list", runtime_dir).stdout or "[]")}
    except ValueError:
        queued = set()
    handled = load_handled(runtime_dir)
    grace_s = cfg["orphan_grace_minutes"] * 60
    now = time.time()
    requeued = 0
    held = {rec["id"] for _, rec in sessions.worker_items(runtime_dir, live)}
    for provider in providers:
        try:
            inbox_ids = provider.still_in_inbox_ids()
        except Exception as e:  # an adapter fault here is one skipped provider, never a failed cycle
            print(f"{provider.name}: inbox check FAILED - {e}. Skipping reconcile for it this cycle.")
            inbox_ids = None
        if inbox_ids is None:
            continue
        prior, still_handled = handled.get(provider.name, set()), set()
        for iid in provider_base.load_seen(runtime_dir, provider.name):
            if iid in prior:
                still_handled.add(iid)  # already proven gone from the inbox; carry it forward
                continue
            if iid in queued:
                continue
            message_id, ts = _item_source_ref(runtime_dir, iid)
            if not message_id or message_id not in inbox_ids:
                still_handled.add(iid)
                continue
            if iid in held:
                continue
            _, smtime = sessions.session_guid(runtime_dir, iid)
            # Grace runs from the .session file's mtime (launch time) when there is one, else from the
            # capture timestamp. No usable time at all means it can't be proven fresh, so it requeues.
            launched_ago = (now - smtime) if smtime is not None else (now - ts if ts else None)
            if launched_ago is not None and launched_ago < grace_s:
                continue
            verb = "would re-queue" if dry_run else "re-queued"
            if not dry_run:
                sessions.seen_state("requeue", runtime_dir, provider.name, iid)
            print(f"unhandled {iid} ({provider.name}): still in the inbox, no live worker -> {verb}.")
            requeued += 1
        handled[provider.name] = still_handled
    if not dry_run:
        save_handled(runtime_dir, handled)
        if requeued:
            print(f"reconcile: {requeued} unhandled item(s) re-queued.")
    return requeued


# Margin between the source's clock and this machine's, so a worker whose last write landed just after its
# own finish never reads as finished by someone else.
CLOCK_SKEW = timedelta(minutes=5)


def stop_finished_worker(agent, finished_at, dry_run=False):
    """Stop the parked worker `agent` (its `claude agents` entry), whose work was finished at its source at
    `finished_at`. False, leaving it running, when it is mid-turn, its transcript can't be found, or
    `finished_at` is no more than CLOCK_SKEW after the transcript's last write. Under `dry_run` nothing is
    stopped, and the answer is the same."""
    if agent.get("status") == "busy" or agent.get("state") == "working":
        return False
    try:
        written = datetime.fromtimestamp(os.path.getmtime(bg_session.transcript_file(agent["sessionId"])), timezone.utc)
    except (OSError, TypeError):  # no transcript found
        return False
    if finished_at <= written + CLOCK_SKEW:
        return False
    if not dry_run:
        bg_session.stop_session(agent["id"], agent.get("configDir"))
    return True


def close_finished_workers(runtime_dir, providers, agents, dry_run=False, others=None):
    """Stop every parked worker whose items were all finished at their source by someone else, by the
    rule in engine/poller-core.md, "Close a parked worker whose item already finished". A worker on another
    computer (`others`, the config's `computers`) is checked and stopped there. Returns how
    many workers it stopped (or would stop, under `dry_run`)."""

    def stop(agent, finished_at):
        there = agent.get("computer")
        if not there:
            return stop_finished_worker(agent, finished_at, dry_run)
        if agent.get("status") == "busy" or agent.get("outOfReach") or there not in (others or {}):
            return False
        return dry_run or bool((computers.ask(others[there], ["--stop"], {
            "session": agent["sessionId"], "finished_at": finished_at.isoformat()}) or {}).get("stopped"))

    held = {}
    for hits, rec in sessions.worker_items(runtime_dir, sessions.live_session_ids(agents)):
        agent = next(filter(None, (provider_base.live_agent(i, agents) for i, depth in reversed(hits) if not depth)), None)
        if agent and agent.get("sessionId") and rec.get("id"):
            held.setdefault(agent["sessionId"], (agent, {}))[1][rec["id"]] = rec
    finished = {}
    for provider in providers:
        recs = {iid: rec for _, items in held.values() for iid, rec in items.items()
                if rec.get("source") == provider.name}
        if not recs:
            continue
        try:
            finished.update(provider.finished_since(recs))
        except Exception as e:  # one provider's fault never fails the cycle
            print(f"{provider.name}: finished-item check FAILED - {e}. Skipping it this cycle.")
    stopped = 0
    for agent, items in held.values():
        if not all(iid in finished for iid in items):
            continue
        if not stop(agent, min(finished[iid] for iid in items)):
            continue
        verb = "would stop" if dry_run else "stopped"
        print(f"finished: {', '.join(sorted(items))} already done at the source; "
              f"{verb} its parked worker {agent['id']} ({agent.get('name') or 'untitled'}).")
        stopped += 1
    return stopped
