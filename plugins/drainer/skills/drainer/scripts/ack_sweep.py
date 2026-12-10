"""Drainer 48-hour acknowledgement sweep - every deterministic step of it.

What the sweep is for is in engine/ack-review.md. This module holds everything about it that can be
written down in advance:

- the eligibility test (needs-you, a real person, 48 business hours since the conversation's newest
  message that isn't Russell's and isn't a chaser, no reply from Russell since, not already acked, not
  screen-flagged, not a self-email), with the deterministic vetoes that sit on top of triage's `sender`
  and `chaser` calls;
- the business-hours clock, which skips weekends and the days `us_holidays` returns;
- the once-a-day sweep the digest launcher runs before it starts the review, which writes the due list
  and nothing else. It covers a conversation whether its newest message is still held for a worker or a
  worker already took it, since a worker can close, or hand its work to another session, without Russell
  ever replying. A conversation a live or paused session still holds waits until that session ends;
- the ack ledger reads (writes go through seen-state.js, the one writer of seen.json);
- the review session's script steps: re-checking each due item, saving each ack as a draft on the
  source's server (or, for a copy another mailbox auto-forwarded, that mailbox's), sending an approved
  one, writing the ledger, clearing a reply that fully handles its item, and recording the
  send-confidence stage and outcome. A staged draft is noted on its due entry (`draft`).

Drafting the ack, the "deeply personal" call, the "does a short reply fully handle this" call, and
presenting the batch stay with the review session (engine/ack-review.md).

CLI (the review session and workers run these):
    python ack_sweep.py prepare   --repo <repo>                                  # re-check the due list, print the batch
    python ack_sweep.py stage     --repo <repo> --key <k> --body-file <f>        # save it as a server draft
    python ack_sweep.py send      --repo <repo> --key <k> --body-file <f> [--handles]
    python ack_sweep.py skip      --repo <repo> --key <k> [--body-file <f>]      # deletes any staged draft
    python ack_sweep.py hand-done --repo <repo> --key <k> [--sent-file <f>]      # Russell sent it himself
    python ack_sweep.py lookup    --repo <repo> --item <captured item json>     # the ledger entry a worker checks
"""
import argparse
import glob
import json
import os
import re
import subprocess
import sys
from datetime import date, datetime, time, timedelta, timezone

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(SCRIPT_DIR)
PROVIDERS_DIR = os.path.join(SKILL_DIR, "providers")
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
from provider_base import (load_ack_ledger, load_seen, received_dt, run_node, self_directed,  # noqa: E402
                           ProviderError, NO_WINDOW, _plugins_root)
import pending  # noqa: E402

SEEN_STATE = os.path.join(SCRIPT_DIR, "seen-state.js")
DUE_FILE = "ack-due.json"
# Conversations the sweep already found Russell answered, keyed to the wait he answered, so a dispatched
# conversation's thread is read once per wait rather than once a day for the whole lookback.
ANSWERED_FILE = "ack-answered.json"
ACK_THRESHOLD_HOURS = 48
# How far back the sweep looks for items a worker already took (by when the item was captured).
# Long enough for 48 business hours to pass across the two holiday weeks around New Year's.
DISPATCH_LOOKBACK = timedelta(days=30)
# The triage kinds whose handling is a reply. A dispatched `work` item can be finished with no reply at
# all, so only these are watched after dispatch.
REPLY_KINDS = {"reply", "work-then-reply"}
# A message from Russell this long after a ledger entry is a real reply, not the ack itself.
SUPERSEDE_GRACE = timedelta(minutes=5)
# A thread message this close before a chaser's arrival is the chaser itself: an email's sent time runs a
# little ahead of the time it reached the inbox.
CHASER_GRACE = timedelta(minutes=5)
ENUMERATE_PAGE_SIZE = 500

# The local part of a sender address that only machines send from.
_NO_REPLY_RX = re.compile(
    r"(^|[._+-])(no-?reply|do-?not-?reply|notifications?|notify|mailer-daemon|bounces?|postmaster|"
    r"automated|alerts?)([._+-]|$)", re.I)
_LINKEDIN_THREAD_RX = re.compile(r"https?://(?:www\.)?linkedin\.com/comm/messaging/thread/[^\s\"'<>)\]]+", re.I)


# ---------------------------------------------------------------------------- the clock

def us_holidays(year):
    """The days around `year`'s US holidays when nobody is expected to answer email: the holidays most US
    offices close for, plus the whole week of Christmas and the whole week after it, which holds New Year's
    Day of `year + 1`. Weeks start on Monday. A fixed-date holiday on a Saturday is observed the Friday
    before and one on a Sunday the Monday after."""
    def nth(month, weekday, n):
        first = date(year, month, 1)
        return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))

    def observed(month, day):
        actual = date(year, month, day)
        return actual + timedelta(days={5: -1, 6: 1}.get(actual.weekday(), 0))

    may_31 = date(year, 5, 31)
    thanksgiving = nth(11, 3, 4)
    christmas = date(year, 12, 25)
    christmas_monday = christmas - timedelta(days=christmas.weekday())
    return {
        observed(1, 1),                            # New Year's Day
        may_31 - timedelta(days=may_31.weekday()),  # Memorial Day
        observed(7, 4),                            # Independence Day
        nth(9, 0, 1),                              # Labor Day
        thanksgiving,
        thanksgiving + timedelta(days=1),
        *(christmas_monday + timedelta(days=n) for n in range(14)),  # the weeks of Christmas and New Year's
    }


def business_hours_between(start, end):
    """Hours between two moments counting business days only (weekdays outside `us_holidays`), in the
    machine's local time zone."""
    if not start or not end or end <= start:
        return 0.0
    cur = start.astimezone().replace(tzinfo=None)
    stop = end.astimezone().replace(tzinfo=None)
    total = 0.0
    while cur < stop:
        seg_end = min(stop, datetime.combine(cur.date() + timedelta(days=1), time()))
        if cur.weekday() < 5 and cur.date() not in us_holidays(cur.year - 1) | us_holidays(cur.year):
            total += (seg_end - cur).total_seconds() / 3600
        cur = seg_end
    return total


def _parse(ts):
    return received_dt({"received": ts}) if isinstance(ts, str) else None


def _iso(dt):
    return dt.astimezone(timezone.utc).isoformat() if dt else None


def _local(dt):
    return dt.astimezone().strftime("%a %b %d %I:%M %p %Z").replace(" 0", " ") if dt else ""


# ---------------------------------------------------------------------------- eligibility

# The sources the sweep covers.
SOURCES = {"outlook-graph", "gmail", "slack"}


def conversation_key(provider, item):
    """The provider's own conversation key (`<source>|<conversation>`, the form the ledger stores), or
    None for a source or item the sweep doesn't cover."""
    return provider.conversation_key(item) if provider and provider.name in SOURCES else None


def wait_started(item):
    """The newest message in the item (the newest in a Slack unread span, else the item's arrival): the
    wait's start unless triage judged that message a chaser, which `wait_clock` handles.

    The test: the clock runs from the conversation's newest message that isn't Russell's and moves the
    conversation forward. An earlier
    message in the span has, by the time a newer one lands, been answered by another participant, turned
    out to be a status update that asked Russell for nothing, or been restated by the newer one, and in a
    group DM or a shared thread most of the span may not be addressed to Russell at all. So every new
    message from anyone else that moves the conversation forward restarts the wait, a reply from another
    participant included. A message that only chases an earlier one doesn't, which `wait_clock` applies
    from triage's chaser verdict.

    Email follows the same rule without a special case: every message in a multi-recipient thread that
    reaches Russell's inbox is its own waiting item, and the sweep clocks a conversation from its newest
    waiting item."""
    span = [_parse(m.get("received")) for m in item.get("unread") or []]
    return max(filter(None, span + [received_dt(item)]), default=None)


def wait_clock(item, info):
    """The wait's start for a conversation whose newest waiting message is `item`, given its live thread.

    A newest message triage judged a chaser (`chaser`, per engine/triage.md's chaser test: it only presses
    Russell to answer and moves nothing forward) leaves the wait where it was, so the clock steps back to
    the newest message before it that isn't Russell's. When Russell wrote after that message, the live
    thread verdict rules the conversation out as already answered. A chaser with nothing before it in the
    thread keeps its own time. The step back is one message, since triage judges only the newest: after
    two chasers in a row the clock lands on the earlier chaser, so that ack comes later than it could,
    never earlier."""
    start = wait_started(item)
    if not start or not item.get("_chaser"):
        return start
    before = [t for t in (_parse(m.get("sent")) for m in info.get("messages") or []
                          if not m.get("fromMe") and not m.get("isDraft")) if t and t < start - CHASER_GRACE]
    return max(before, default=start)


def is_relay(provider, item):
    """True when the item is a real person's message delivered through a notification relay: the
    correspondent resolves to a person behind the shared sender address."""
    return str(provider.correspondent(item) or "").startswith("relay|")


def veto(provider, item):
    """The first reason this item can't get an ack, from what is known without reading the thread, or
    None. Triage's `sender` call is one input; the deterministic vetoes sit on top of it, so a confident
    wrong verdict still can't ack a bot."""
    if item.get("_bucket") != "needs-you":
        return "not needs-you"
    if item.get("_screen"):
        return "flagged by the security screen"
    if self_directed(item):
        return "self-email"
    if item.get("_sender") != "person":
        return "sender not judged a person"
    if item.get("fromBot"):
        return "bot or app sender"
    local = (item.get("fromAddress") or "").split("@")[0]
    if local and _NO_REPLY_RX.search(local) and not is_relay(provider, item):
        return "no-reply sender"
    return None


def thread_verdict(info, clock_start, ledger_entry, relay=False):
    """The reason the live thread rules the item out, or None when it is still eligible.

    Any message from Russell after the clock started means he already answered, and an ack already sent
    is such a message, so a lost ledger still can't produce a second ack. A ledger entry suppresses the
    conversation until Russell has since sent a real reply on it."""
    if info.get("listUnsubscribe") and not relay:
        return "bulk mail (List-Unsubscribe)"
    mine = [t for t in (_parse(m.get("sent")) for m in info.get("messages") or []
                        if m.get("fromMe") and not m.get("isDraft")) if t]
    if any(t > clock_start for t in mine):
        return "Russell already replied"
    if ledger_entry:
        at = _parse(ledger_entry.get("at"))
        if not at or not any(t > at + SUPERSEDE_GRACE for t in mine):
            return f"already in the ack ledger ({ledger_entry.get('status')})"
    return None


def read_thread(providers_by_name, provider, item):
    """The item's live thread, or None when it can't be read.

    A copy another mailbox auto-forwarded here (ISC Gmail forwards everything to Russell's personal
    Outlook) is answered from the mailbox it was forwarded from, never from this one: a message sent to
    his ISC address gets its reply from that address. So for a forwarded copy the thread is the original
    mailbox's thread joined to this one, carrying `replyVia` (that mailbox's source and its copy of the
    message), and a reply Russell sent from either mailbox counts as an answer. A copy forwarded from a
    mailbox no loaded source holds (someone else's forward) is answered here, as any other message is;
    one whose lookup failed in some mailbox reads as None, the same as an unreadable thread, since that
    mailbox may be the one it came from."""
    info = provider.thread_state(item)
    if not info or not info.get("forwarded"):
        return info
    message_id = info.get("rfc822MessageId")
    if not message_id:
        return None
    failed = False
    for other in providers_by_name.values():
        if other is provider:
            continue
        try:
            copy = other.find_message(message_id)
        except ProviderError:
            failed = True
            continue
        if not copy:
            continue
        original = other.thread_state(copy)
        if original is None:
            return None
        return {**original, "messages": (info.get("messages") or []) + (original.get("messages") or []),
                "hasDraft": bool(info.get("hasDraft") or original.get("hasDraft")),
                "listUnsubscribe": bool(info.get("listUnsubscribe") or original.get("listUnsubscribe")),
                "replyVia": {"source": other.name, "item": copy}}
    return None if failed else info


# ---------------------------------------------------------------------------- state files

def _read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, type(default)) else default
    except (OSError, ValueError):
        return default


def _write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def load_due(runtime_dir):
    return _read_json(os.path.join(runtime_dir, DUE_FILE), {}).get("due") or []


# ---------------------------------------------------------------------------- the daily sweep

def _public_item(item):
    """The enumerated item as the due list stores it, for the review to re-check and send from."""
    return {k: v for k, v in item.items() if k not in ("_correspondent",)}


def apply_held_verdict(runtime_dir, item):
    """Stamp the verdicts the poller stored on an enumerated item's pending entry onto it, the fields
    `veto` and `wait_clock` read. Returns False when the item has no pending entry, so an unjudged item
    is never acked.

    Every item the sweep can ack is on the pending list: the poller puts each judged needs-you item there
    and removes it once a worker takes it. The entry keeps its verdicts for as long as the item waits, so
    an item held for days still carries the triage that judged it."""
    entry = pending.get(runtime_dir, item["_source"], item["_id"])
    if not entry:
        return False
    for k in ("_bucket", "_sender", "_chaser", "_screen"):
        if k in entry:
            item[k] = entry[k]
    return True


def dispatched_items(runtime_dir, sources, now=None):
    """The needs-you items a worker already took within DISPATCH_LOOKBACK, for the in-scope `sources`, as
    the sweep reads them: each captured record's `ackItem` (the poller's `_ack_item`, stamped at dispatch
    with the item as enumerated and its triage verdicts), marked `_dispatched`.

    Once a worker takes an item it is recorded seen, archived, and off the pending list, so neither the
    source's listing nor the pending list holds it any more; the captured record is the one place it
    lasts. Only a reply-shaped item (REPLY_KINDS) whose record still says needs-you is returned, since a
    `work` item can be finished with no reply, and a worker that re-triaged it re-files its record. A
    worker that closed for any other reason with no reply leaves the record as it was; the review's
    "Already resolved" search (engine/ack-review.md) is what catches that one.
    A record captured before the poller stamped `ackItem` has no verdicts to judge it by and is skipped.
    The scan opens only files modified within the lookback, never the whole history, then holds each to
    its capture time (`ts`)."""
    cutoff = ((now or _now()) - DISPATCH_LOOKBACK).timestamp()
    out = []
    try:
        entries = os.scandir(os.path.join(runtime_dir, "items"))
    except OSError:
        return out
    with entries:
        for e in entries:
            if not e.name.endswith(".json"):
                continue
            try:
                if e.stat().st_mtime < cutoff:
                    continue
            except OSError:
                continue
            rec = _read_json(e.path, {})
            it = rec.get("ackItem")
            if (isinstance(it, dict) and it.get("_id") and it.get("_source") in sources
                    and it.get("_kind") in REPLY_KINDS and rec.get("triage") == "needs-you"
                    and (_parse(rec.get("ts_captured") or rec.get("ts"))  # Slack's `ts` is the message's own
                         or datetime.min.replace(tzinfo=timezone.utc)).timestamp() >= cutoff):
                out.append(dict(it, _dispatched=True))
    return out


def _holder(holders, key, corr):
    """The title of the session holding this conversation or person, or None."""
    return (holders or {}).get(key) or (holders or {}).get(corr) or None


def sweep(waiting, providers_by_name, runtime_dir, holders, now=None, dry_run=False):
    """Compute and write the due list from needs-you items: those still held for a worker and those a
    worker already took (`dispatched_items`). Sends nothing, drafts nothing. Returns the due list.

    Only cheap work runs for an item under the threshold: comparing its wait start to now. The live-thread
    read runs only for a conversation already past 48 business hours that passes every other test, or one
    whose newest message is a chaser, since that clock needs the thread (see `wait_clock`). The thread read
    is what proves Russell hasn't answered, so a worker that finished with a reply drops out on its own;
    a conversation found answered is remembered against that wait (ANSWERED_FILE), so its thread isn't
    read again until a newer message restarts the wait.

    `holders` maps a conversation key or correspondent to the title of a worker, or a session it handed
    off to, that holds it. A held conversation is left out: Russell works through his open sessions, so
    the one holding it is already in front of him. Once that session ends with no reply, the conversation
    comes due like any other."""
    now = now or datetime.now(timezone.utc)
    ledger = load_ack_ledger(runtime_dir)
    answered_path = os.path.join(runtime_dir, ANSWERED_FILE)
    answered = _read_json(answered_path, {})
    convs = {}
    for it in waiting:
        p = providers_by_name.get(it.get("_source"))
        key = conversation_key(p, it)
        if not key or veto(p, it):
            continue
        start = wait_started(it)
        if start:
            convs.setdefault(key, []).append((it, start, p.correspondent(it)))

    candidates = []
    for key, members in convs.items():
        target, clock, corr = max(members, key=lambda m: m[1])  # the newest waiting message, per wait_started
        if _holder(holders, key, corr):
            continue  # a session Russell works through holds it
        waited_from = _iso(clock)  # the memo's key: the newest waiting message, before any thread read
        if answered.get(key) == waited_from:
            continue  # Russell answered this wait; a newer waiting message would move the clock
        p = providers_by_name[target["_source"]]
        info = None
        if target.get("_chaser"):
            # Only a chaser's clock depends on the thread, so only it reads the thread before the threshold.
            info = read_thread(providers_by_name, p, target)
            if info is None:
                continue  # couldn't read the thread: no ack on a guess
            clock = wait_clock(target, info)
        hours = business_hours_between(clock, now)
        if hours < ACK_THRESHOLD_HOURS:
            continue
        entry_at = _parse((ledger.get(key) or {}).get("at"))
        if entry_at and entry_at >= clock:
            continue  # acked or skipped during this wait, so thread_verdict can only rule it out
        info = info or read_thread(providers_by_name, p, target)
        if info is None:
            continue  # couldn't read the thread: no ack on a guess
        relay = is_relay(p, target)
        reason = thread_verdict(info, clock, ledger.get(key), relay=relay)
        if reason == "Russell already replied":
            answered[key] = waited_from
        if reason:
            continue
        candidates.append({
            "key": key, "source": target["_source"], "itemId": target["_id"],
            "from": target.get("from"), "subject": target.get("subject"),
            "correspondent": corr, "clockStart": _iso(clock), "businessHours": round(hours, 1),
            "link": info.get("link") or "", "hasDraft": bool(info.get("hasDraft")),
            "sendPath": "by-hand" if relay else "api",
            "received": target.get("received"), "item": _public_item(target), "covers": [],
        })

    # One ack per person per batch, on their most recent waiting thread; the rest ride along as covered.
    by_person = {}
    for c in candidates:
        by_person.setdefault(c["correspondent"] or c["key"], []).append(c)
    due = []
    for group in by_person.values():
        group.sort(key=lambda c: c.get("received") or "", reverse=True)
        lead = group[0]
        lead["covers"] = [{"key": c["key"], "itemId": c["itemId"], "subject": c["subject"]} for c in group[1:]]
        due.append(lead)
    due.sort(key=lambda c: c["clockStart"] or "")

    if dry_run:
        for c in due:
            print(f"  ack due: [{c['source']}] {c['from']} | {c['subject']} - waited {c['businessHours']} "
                  f"business hours ({c['sendPath']})")
    else:
        _write_json(os.path.join(runtime_dir, DUE_FILE), {"updated": _iso(now), "due": due})
        # A conversation this sweep still covers keeps its entry, and so does every conversation of a source
        # this run saw nothing from (its listing failed, or the session scan did), so the file stays as small
        # as the window without losing a dark source's memo.
        covered = {it["_source"] for it in waiting}
        _write_json(answered_path, {k: v for k, v in answered.items()
                                    if k in convs or k.split("|", 1)[0] not in covered})
    return due


def daily_sweep(review, now=None, dry_run=False):
    """The once-a-day sweep the digest launcher runs before it starts the review: every in-scope source's
    live listing, minus what the poller already recorded seen, judged by the verdicts on each held item's
    pending entry, plus the items a worker already took (`dispatched_items`). Returns the due list, or []
    (written as empty) when the open-session scan fails, since that scan is what tells the review a
    conversation is already in a session's hands."""
    holders = review.open_holders()
    if holders is None:
        return sweep([], review.providers, review.runtime_dir, {}, now=now, dry_run=dry_run)
    waiting, listed = [], set()
    for name, p in review.providers.items():
        if name not in SOURCES:
            continue  # out of the sweep's scope; skip its listing entirely
        seen = load_seen(review.runtime_dir, name)
        try:
            listing = review.listing(name)
        except Exception as e:  # one dark source never stops the others' acks
            print(f"ack sweep: could not list {name} - {e}")
            continue
        listed.add(name)
        for it in listing:
            if not p.recorded(it, seen) and apply_held_verdict(review.runtime_dir, it):
                waiting.append(it)
    held = {(it["_source"], it["_id"]) for it in waiting}
    # A source whose listing failed contributes nothing: its newer held messages would be missing, and an
    # older dispatched one alone would start the clock too early.
    waiting += [it for it in review.dispatched(now) if it["_source"] in listed
                and (it["_source"], it["_id"]) not in held]
    return sweep(waiting, review.providers, review.runtime_dir, holders, now=now, dry_run=dry_run)


# ---------------------------------------------------------------------------- the review (script steps)

def _doc_authoring_script(rel):
    """A document-authoring plugin script outside its skills/ tree (hooks/verify_gate.py,
    send-confidence/send_confidence.py): the dev-repo sibling, else the highest installed version."""
    root = _plugins_root(__file__)
    if not root:
        return None
    sibling = os.path.join(root, "document-authoring", rel)
    if os.path.exists(sibling):
        return sibling
    matches = glob.glob(os.path.join(root, "cache", "*", "document-authoring", "*", rel))

    def version(path):
        ver = path[:-(len(rel) + 1)].rsplit(os.sep, 1)[-1]
        return tuple(int(n) for n in re.findall(r"\d+", ver))

    return max(matches, key=version) if matches else None


def _python(script, *args):
    return subprocess.run([sys.executable, script, *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", creationflags=NO_WINDOW)


def has_receipt(body_file):
    """True when the body file carries a fresh writing-review receipt. The stage and the send run inside
    this script, out of sight of the PreToolUse gate on a direct stage or send command, so the script asks
    the gate itself and refuses when it can't."""
    gate = _doc_authoring_script(os.path.join("hooks", "verify_gate.py"))
    return bool(gate) and _python(gate, "check", body_file).returncode == 0


# The send-confidence channel each source's ack is scored under.
_SCORE_CHANNELS = {"outlook-graph": "outlook-personal", "gmail": "gmail", "slack": "slack"}

ACK_ASK = ("Acknowledge this message in Russell's voice: one short positive line that responds to the "
           "substance of what the person said, then one light line saying Russell will take a look. "
           "No date, no commitment, and no answer to their asks.")


def stage_for_scoring(runtime_dir, source, current, body_file, inputs, verb):
    """Record and score the ack draft Russell reviews, the way the stage gate does for a staged
    draft, under the channel of the source it goes out through. The stage runs inside this script,
    out of the gate's sight, so the script hands the gate its stage itself - with the ack's ask and
    the message it answers as the scoring context. Fail-open."""
    gate = _doc_authoring_script(os.path.join("hooks", "verify_gate.py"))
    if not gate:
        return "send-confidence: not installed; stage not recorded."
    meta = {"channel": _SCORE_CHANNELS.get(source, "other"),
            "recipient": current.get("fromAddress") or current.get("channel"),
            "thread_ref": current.get("_id"), "stage_kind": "draft",
            "script": "ack_sweep.py", "verb": verb,
            "session_kind": "background" if os.environ.get("CLAUDE_JOB_DIR") else "live",
            "ask": ACK_ASK, "inputs": inputs}
    meta_path = os.path.join(runtime_dir, "ack-stage-meta.tmp.json")
    _write_json(meta_path, meta)
    res = _python(gate, "stage", body_file, "--meta", meta_path)
    return (res.stdout + res.stderr).strip()


def record_outcome(*args):
    """Record a send-confidence outcome; returns the command's output (it may print a learning-session
    spawn command for the session to run). Fail-open, like every send-confidence step."""
    sc = _doc_authoring_script(os.path.join("send-confidence", "send_confidence.py"))
    if not sc:
        return "send-confidence: not installed; outcome not recorded."
    res = _python(sc, "outcome", *args)
    return (res.stdout + res.stderr).strip()


def ledger_set(runtime_dir, key, entry):
    tmp = os.path.join(runtime_dir, "ack-ledger-entry.tmp.json")
    _write_json(tmp, entry)
    res = run_node([SEEN_STATE, "ack-set", runtime_dir, key, tmp])
    if res.returncode != 0:
        raise ProviderError(f"ledger write failed for {key}: {res.stderr.strip()[:300]}", kind="config")


_SCAN_FAILED = object()  # Review._open after a failed session scan, so one run scans once


class Review:
    """The review session's deterministic side: one live listing per source, re-checks against it, and
    the per-source sends."""

    def __init__(self, repo):
        from drainer_config import read_config, provider_search_dirs, ensure_main_worktree
        from provider_base import load_providers
        source_repo = os.path.abspath(repo)
        self.cfg = read_config(ensure_main_worktree(source_repo), runtime_root=source_repo)
        self.runtime_dir = self.cfg["runtime_dir"]
        self.providers = {p.name: p for p in load_providers(
            self.cfg["providers"], provider_search_dirs(PROVIDERS_DIR, self.cfg["local_dir"]), cfg=self.cfg)}
        self._listings = {}
        self._open = None
        self._dispatched = None

    def listing(self, source):
        if source not in self._listings:
            p = self.providers[source]
            items = p.enumerate(ENUMERATE_PAGE_SIZE)
            for it in items:
                it["_id"], it["_source"] = p.stable_id(it), source
            self._listings[source] = items
        return self._listings[source]

    def dispatched(self, now=None):
        """`dispatched_items` for the loaded in-scope sources, read once per run."""
        if self._dispatched is None:
            self._dispatched = dispatched_items(self.runtime_dir, SOURCES & set(self.providers), now=now)
        return self._dispatched

    def open_holders(self):
        """`{conversation key or correspondent: session title}` for every conversation something holds
        (`open_conversations` in run-poller.py, from session-mgr's work record), and every correspondent
        whose item a live worker, or a live session it handed its work off to, carries; None when the
        session scan fails. A named batch's correspondents are held by its own worker alone."""
        if self._open is _SCAN_FAILED:
            return None
        if self._open is None:
            import importlib.util
            spec = importlib.util.spec_from_file_location("drainer_run_poller", os.path.join(SCRIPT_DIR, "run-poller.py"))
            poller = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(poller)
            agents = poller._claude_agents()
            live = poller.live_session_ids(agents)
            if live is None:
                self._open = _SCAN_FAILED
                return None
            paused = poller.paused_sessions(agents)
            paused_names = {i: (e or {}).get("name") for g, e in paused.items() for i in (g, g.split("-", 1)[0])}

            def title(sid):
                return ((poller.live_agent(sid, agents) or {}).get("name") or paused_names.get(sid) or sid).strip()

            holders = {key: title(holder) for key, (holder, _) in poller.open_conversations(agents).items()}
            # A paused session holds its own conversation; only a live one holds the person's others too.
            for hits, rec in poller._worker_items(self.runtime_dir, live):
                if rec.get("batch"):
                    hits = [h for h in hits if not h[1]]
                if hits and rec.get("correspondent"):
                    holders.setdefault(rec["correspondent"], title(hits[-1][0]))
            self._open = holders
        return self._open

    def recheck(self, entry):
        """Re-run eligibility for one due entry against the live source. Returns (current_item, reason,
        info): the conversation's newest waiting item (still held for a worker, or one a worker took) and
        its fresh thread read, or None and why it stopped qualifying."""
        p = self.providers.get(entry["source"])
        if not p:
            return None, f"provider {entry['source']} not loaded", None
        seen = load_seen(self.runtime_dir, p.name)
        try:
            waiting = [it for it in self.listing(p.name)
                       if conversation_key(p, it) == entry["key"] and not p.recorded(it, seen)]
        except ProviderError as e:
            return None, f"could not list {p.name}: {e}", None
        held = {it["_id"] for it in waiting}
        waiting += [it for it in self.dispatched() if it["_source"] == p.name and it["_id"] not in held
                    and conversation_key(p, it) == entry["key"]]
        if not waiting:
            return None, "no longer waiting (handled, or read)", None
        current = max(waiting, key=lambda it: it.get("received") or "")
        prior = entry.get("item") or {}
        if current["_id"] == p.stable_id(prior):  # recomputed, so an entry stored under an old id still matches
            for k in ("_bucket", "_kind", "_sender", "_chaser", "_screen", "_complexity"):
                if k in prior:
                    current[k] = prior[k]
        elif not current.get("_dispatched") and not apply_held_verdict(self.runtime_dir, current):
            return None, "a newer message isn't on the pending list (not judged yet, or held out this cycle)", None
        reason = veto(p, current)
        if reason:
            return None, reason, None
        holders = self.open_holders()
        if holders is None:
            return None, "couldn't scan for open sessions", None
        holder = _holder(holders, entry["key"], p.correspondent(current))
        if holder:
            return None, f"a session holds it now ('{holder}')", None
        info = read_thread(self.providers, p, current)
        if info is None:
            return None, "could not read the thread, or find a forwarded copy's original", None
        # A message that arrived after the sweep and moves the conversation forward restarts the wait (see
        # wait_clock), so the clock is the later of the stored clockStart and the live item's wait_clock,
        # and the threshold is checked again.
        clock = max(filter(None, [_parse(entry.get("clockStart")), wait_clock(current, info)]), default=None)
        if not clock:
            return None, "no arrival time on the waiting message", None
        if business_hours_between(clock, _now()) < ACK_THRESHOLD_HOURS:
            return None, f"a newer message restarted the wait ({_local(clock)})", None
        reason = thread_verdict(info, clock, load_ack_ledger(self.runtime_dir).get(entry["key"]),
                                relay=is_relay(p, current))
        if reason:
            return None, reason, None
        return current, None, info

    def entry(self, key):
        for e in load_due(self.runtime_dir):
            if e["key"] == key:
                return e
        raise SystemExit(f"no due entry {key} (re-run prepare)")


def _waited(hours):
    return f"{hours / 24:.1f} business days"


def cmd_prepare(review):
    out = []
    for n, entry in enumerate(load_due(review.runtime_dir), 1):
        current, reason, info = review.recheck(entry)
        row = {"n": n, "key": entry["key"], "source": entry["source"], "from": entry.get("from"),
               "subject": entry.get("subject"), "waited": _waited(entry.get("businessHours") or 0),
               "waitingSince": _local(_parse(entry.get("clockStart"))), "sendPath": entry["sendPath"],
               "covers": entry.get("covers") or []}
        if not current:
            row.update(status="dropped", reason=reason)
        else:
            p = review.providers[entry["source"]]
            text = p.triage_text(current)
            link = info.get("link") or entry.get("link") or ""
            if entry["sendPath"] == "by-hand":
                m = _LINKEDIN_THREAD_RX.search(text or "")
                link = m.group(0) if m else link
            linkedin = "linkedin.com" in (current.get("fromAddress") or "").lower()
            # A draft this review staged itself is no reason to leave the row undrafted on a re-run.
            has_draft = bool(info.get("hasDraft")) and not entry.get("draft")
            row.update(status="ready", link=link, hasDraft=has_draft, message=text,
                       linkedin=linkedin, repliesFrom=(info.get("replyVia") or {}).get("source", entry["source"]))
        out.append(row)
    print(json.dumps(out, indent=2))


def _now():
    return datetime.now(timezone.utc)


def _cover_entries(review, entry, at):
    for c in entry.get("covers") or []:
        ledger_set(review.runtime_dir, c["key"], {"status": "covered", "itemId": c["itemId"], "at": at,
                                                  "coveredBy": entry["key"]})


def _refuse(key, reason):
    print(json.dumps({"key": key, "done": False, "reason": reason}))
    sys.exit(3)


def _sendable(review, key, body_file):
    """The checks `stage` and `send` share: a programmatic reply path, a reviewed body, and an entry that
    still qualifies (exit 3 when it doesn't). Returns (entry, current item, thread info, the provider the
    reply goes out through, the item it replies to)."""
    entry = review.entry(key)
    if entry["sendPath"] != "api":
        raise SystemExit(f"{key} has no programmatic send path; Russell sends it by hand (hand-done)")
    if not has_receipt(body_file):
        raise SystemExit(f"{body_file} has no fresh writing-review receipt; review and mint it first")
    current, reason, info = review.recheck(entry)
    if not current:
        _refuse(key, reason)
    via = info.get("replyVia")
    sender = review.providers[via["source"] if via else entry["source"]]
    return entry, current, info, sender, via["item"] if via else current


def _read_body(body_file):
    with open(body_file, encoding="utf-8") as f:
        return f.read().strip()


def _put_draft(review, entry, sender, item, body_file):
    """Save the body as the entry's one server draft, replacing any this review staged before, and note it
    on the due entry."""
    old = entry.get("draft")
    if old:
        sender.delete_draft(old["id"])
    draft = {"id": sender.stage_reply(item, body_file), "source": sender.name,
             "bodyFile": os.path.abspath(body_file), "text": _read_body(body_file)}
    path = os.path.join(review.runtime_dir, DUE_FILE)
    data = _read_json(path, {})
    for e in data.get("due") or []:
        if e["key"] == entry["key"]:
            e["draft"] = draft
    _write_json(path, data)
    return draft


def cmd_stage(review, key, body_file):
    entry, current, info, sender, item = _sendable(review, key, body_file)
    if info.get("hasDraft") and not entry.get("draft"):
        _refuse(key, "a draft is already on the thread")
    _put_draft(review, entry, sender, item, body_file)
    p = review.providers[entry["source"]]
    scored = stage_for_scoring(review.runtime_dir, sender.name, current, body_file, p.triage_text(current), "stage")
    print(json.dumps({"key": key, "staged": True, "link": info.get("link") or entry.get("link") or "",
                      "sendConfidence": scored}, indent=2))


def cmd_send(review, key, body_file, handles=False):
    entry, current, info, sender, item = _sendable(review, key, body_file)
    staged = entry.get("draft")
    if not staged:
        raise SystemExit(f"{key} has no staged draft; run stage first")
    # An edited body replaces the draft, so what goes out is always the reviewed file.
    draft = staged if _read_body(body_file) == staged["text"] else _put_draft(review, entry, sender, item, body_file)
    ref = sender.send_draft(item, draft["id"], body_file)
    p = review.providers[entry["source"]]
    via = info.get("replyVia")
    at = _iso(_now())
    text = _read_body(body_file)
    result = {"key": key, "sent": True, "ref": ref}
    # A forwarded copy and the original it was answered on are one message: each gets the same handling.
    copies = [(p, current)] + ([(sender, via["item"])] if via else [])
    if handles and current.get("_dispatched"):
        result["cleared"] = result["recordedSeen"] = "left to the worker that took it"
    elif handles:
        # The short reply IS the item's handling: clear it the way a worker completes one, and record it
        # seen so it never dispatches. It never reaches the ledger.
        result["cleared"] = all([bool(src.clear(it)) for src, it in copies])
        result["recordedSeen"] = all([run_node([SEEN_STATE, "record", review.runtime_dir, src.name,
                                                it.get("_id") or src.stable_id(it), "ack-handled"]).returncode == 0
                                      for src, it in copies])
    else:
        _cover_entries(review, entry, at)  # first, so a cover never overwrites a copy's sent entry
        for src, it in copies:
            ckey = key if src is p else conversation_key(src, it)
            if ckey:
                ledger_set(review.runtime_dir, ckey, {"status": "sent", "itemId": it.get("_id") or src.stable_id(it),
                                                      "at": at, "ref": ref, "text": text})
    result["sendConfidence"] = record_outcome("--body-file", staged["bodyFile"], "--sent-file", body_file)
    print(json.dumps(result, indent=2))


def cmd_skip(review, key, body_file=None):
    entry = review.entry(key)
    draft = entry.get("draft")
    if draft:
        review.providers[draft["source"]].delete_draft(draft["id"])
    ledger_set(review.runtime_dir, key, {"status": "skipped", "itemId": entry["itemId"], "at": _iso(_now())})
    result = {"key": key, "skipped": True}
    if body_file:
        # A body that was never staged (a by-hand row's) is scored here, so its outcome has a row.
        scored = None if draft else stage_for_scoring(review.runtime_dir, entry["source"], {"_id": entry["itemId"]},
                                                      body_file, None, "skip")
        result["sendConfidence"] = "\n".join(filter(None, [scored, record_outcome(
            "--body-file", body_file, "--discarded", "--moot",
            "--reason", "ack skipped in review (about the recipient, not the text)")]))
    print(json.dumps(result, indent=2))


def cmd_hand_done(review, key, sent_file=None):
    entry = review.entry(key)
    at = _iso(_now())
    record = {"status": "sent", "itemId": entry["itemId"], "at": at, "ref": {"byHand": True}}
    if sent_file:
        record["text"] = _read_body(sent_file)  # how a worker later tells this ack from a real reply
    ledger_set(review.runtime_dir, key, record)
    _cover_entries(review, entry, at)
    print(json.dumps({"key": key, "recorded": "sent by hand"}))


def lookup(runtime_dir, providers_by_name, record):
    """The ledger entry for a captured item's conversation, or None."""
    key = conversation_key(providers_by_name.get(record.get("source")), record)
    entry = load_ack_ledger(runtime_dir).get(key) if key else None
    return {"key": key, **entry} if entry else None


def cmd_lookup(repo, item_file):
    from drainer_config import read_config, provider_search_dirs, ensure_main_worktree
    from provider_base import load_providers
    with open(item_file, encoding="utf-8") as f:
        record = json.load(f)
    source_repo = os.path.abspath(repo)
    cfg = read_config(ensure_main_worktree(source_repo), runtime_root=source_repo)
    providers = {p.name: p for p in load_providers(
        [record.get("source")], provider_search_dirs(PROVIDERS_DIR, cfg["local_dir"]), cfg=cfg)}
    print(json.dumps(lookup(cfg["runtime_dir"], providers, record) or {}, indent=2))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["prepare", "stage", "send", "skip", "hand-done", "lookup"])
    ap.add_argument("--repo", required=True)
    ap.add_argument("--key")
    ap.add_argument("--body-file")
    ap.add_argument("--sent-file")
    ap.add_argument("--handles", action="store_true")
    ap.add_argument("--item")
    args = ap.parse_args()
    if args.command == "lookup":
        return cmd_lookup(args.repo, args.item)
    review = Review(args.repo)
    if args.command == "prepare":
        return cmd_prepare(review)
    if not args.key:
        raise SystemExit(f"{args.command} needs --key")
    if args.command in ("stage", "send"):
        if not args.body_file:
            raise SystemExit(f"{args.command} needs --body-file")
        if args.command == "stage":
            return cmd_stage(review, args.key, args.body_file)
        return cmd_send(review, args.key, args.body_file, args.handles)
    if args.command == "skip":
        return cmd_skip(review, args.key, args.body_file)
    return cmd_hand_done(review, args.key, args.sent_file)


if __name__ == "__main__":
    main()
