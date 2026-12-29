"""Everything the pod sent without Russell that no seen digest has listed, as the digest's fixed section.

send-confidence is the one gate an unreviewed send passes through: whatever goes out on the model's
say-so goes through its `release`, which logs it with `disposition: "auto-sent"` the moment it went, a
merged PR in a log of its own. So this reads every log, and each auto-sent action reaches the digest whether
or not its worker closed out an item, and whatever kind of send it was. One whose run died partway, so
nobody knows whether it went, is listed as that.

The digest launcher (`run-digest.py`) renders the section into the digest seed. The session presents the
entries, turns each `[raw context ...]` line into one sentence or drops it, and keeps the undo commands
(listed under a line marking them for the session alone) from Russell. A send undone since (`reaction.py undo`, or `code_confidence.py undo` for a PR) is listed as undone. The section lists
every auto-sent draft Russell hasn't seen from the sessions on the digest's account, and the digest session records the ids it listed as seen by
running `reported` once he has answered the digest, so a digest that never reaches him leaves its sends
for the next one.
A queued auto-handle item with an `autoSent` list and an empty `dispositionReason` did nothing but send,
so the seed names it and the digest leaves it out of Auto-handled.

CLI:
    python auto_sent.py reported <draft_id>...     # record these sends as seen
"""
import datetime
import json
import os
import sys

from provider_base import GENERAL, session_account

NOTHING = "Sent without you since the last digest: nothing."


def collect(sc, account=GENERAL):
    """Each send logged auto-sent that Russell hasn't seen, oldest first, with whether it was undone since, and
    each whose release no outcome followed (`unsettled`). Only the sends of sessions on `account`."""
    events = sc.load_events(sc.EVERY_LOG)
    drafts = sc.fold_drafts(events)
    out = []
    sent = [e for e in events if e.get("event") == "outcome" and e.get("disposition") == "auto-sent"]
    for e in sent + [d["unsettled"] for d in drafts.values() if d["unsettled"]]:
        did = e.get("draft_id")
        if not did or drafts[did]["seen"]:
            continue
        try:
            ts = datetime.datetime.fromisoformat(e.get("ts")).astimezone()
        except (TypeError, ValueError):
            continue
        d = drafts[did]
        if session_account((d["scored"] or {}).get("session_id")) != account:
            continue
        out.append({"draft_id": did, "ts": ts, "scored": d["scored"] or {}, "unsettled": bool(d["unsettled"]),
                    "undone": (d["outcome"] or {}).get("disposition") == "discarded"})
    return sorted(out, key=lambda s: s["ts"])


QUOTE_LIMIT = 300


def emoji_display(sc, name):
    """The Unicode emoji for a Slack shortcode, from send-confidence's table of Slack's emoji names, or a
    plain-words note for a custom workspace emoji, which has no Unicode form. A Gmail reaction's is the
    emoji already."""
    base = (name or "?").split("::")[0]
    if not base.isascii():
        return base
    return sc.emoji_character(base) or f"custom :{base}: emoji"


def _clip(text):
    text = " ".join((text or "").split())
    return text if len(text) <= QUOTE_LIMIT else text[:QUOTE_LIMIT].rstrip() + "..."


def _day(ts):
    """A Slack ts as "Nov 12", in the machine's local time."""
    try:
        d = datetime.datetime.fromtimestamp(float(ts)).astimezone()
    except (TypeError, ValueError, OSError):
        return None
    return d.strftime("%b %d").replace(" 0", " ")


def slack_json(*args):
    """One slack.js call with --json, parsed; raises when the call fails or prints no JSON."""
    from provider_base import run_skill_script
    return json.loads(run_skill_script("slack", *args, "--json"))


def gmail_show(message_id):
    """gmail.js --show for one message, as text."""
    from provider_base import run_skill_script
    return run_skill_script("gmail", f"--show={message_id}")


def gmail_facts(reaction, show=gmail_show):
    """The same facts for a Gmail reaction: the subject, who wrote the message, and its own words, the
    quoted chain left off. A failed lookup leaves the sender's address alone."""
    from provider_base import new_message_excerpt
    sender = reaction.get("from")
    facts = {"where": f"Email from {sender or '?'}", "unsendable": True}
    try:
        head, _, body = new_message_excerpt(show(reaction.get("message_id")).replace("\r\n", "\n")).partition("\n\n")
        headers = dict(line.split(": ", 1) for line in head.split("\n") if ": " in line)
        # --show prints "Message not found." and succeeds, which carries no headers.
        if headers.get("From"):
            facts.update(where=f"Email: {headers.get('Subject') or '(no subject)'}",
                         author=headers["From"].split(" <")[0].strip('"'), text=body.strip())
    except Exception:
        pass
    return facts


def reaction_facts(reaction, call=slack_json):
    """The raw facts the digest shows for a reaction: where it went, whose message and what it said, and
    the message it answered (the thread parent, or the previous message in a DM). Each lookup that fails
    just leaves its fact out, so a Slack outage degrades the line instead of losing the send."""
    channel, ts, thread_ts = reaction.get("channel"), reaction.get("ts"), reaction.get("thread_ts")
    facts = {"where": channel or "?", "dm": str(channel or "").startswith("D")}
    try:
        name = call(f"--resolve-name={channel}")["name"]
        facts["where"] = f"DM with {name}" if facts["dm"] else name
    except Exception:
        pass
    try:
        msg = call("--show", f"--channel={channel}", f"--ts={ts}", *([f"--thread-ts={thread_ts}"] if thread_ts else []))
        facts.update(author=msg.get("from"), text=msg.get("text"), day=_day(ts))
    except Exception:
        pass
    try:
        if thread_ts and thread_ts != ts:
            facts["parent"] = call("--show", f"--channel={channel}", f"--ts={thread_ts}")
        elif facts["dm"]:
            history = call("--history", f"--channel={channel}", "--limit=100")
            before = [m for m in history if float(m["ts"]) < float(ts)]
            if before:
                facts["parent"] = before[-1]
    except Exception:
        pass
    return facts


def describe(sc, sent, facts=None):
    """One send as the digest shows it: where, what was sent, and (for a reaction) the message it went on
    with the message it answered as raw context for the digest session to turn into one line or drop."""
    scored = sent["scored"]
    r = scored.get("reaction")
    undone = " (undone since)" if sent["undone"] else ""
    if facts and facts.get("unsendable"):
        undone = " (he said no since; the email had already gone)" if sent["undone"] else " (an email, can't be unsent)"
    if sent.get("unsettled"):
        undone = " (its run stopped partway, so it may not have gone out)"
    if not r:
        when = sent["ts"].strftime("%b %d").replace(" 0", " ")
        if scored.get("message_type") == sc.CODE:
            return f"- **Merged PR** - [{scored['title']}]({scored['url']}/changes) ({when}){undone}"
        return (f"- **{scored.get('channel') or '?'}** - sent a {scored.get('message_type') or 'message'} "
                f"to {scored.get('recipient') or '?'} ({when}){undone}")
    f = facts
    emoji = emoji_display(sc, r.get("emoji"))
    on = f" on {f['author']}" if f.get("author") else ""
    day = f" ({f['day']})" if f.get("day") else ""
    lines = [f"- **{f['where']}** - {emoji}{on}{day}{undone}:"]
    if f.get("text"):
        lines.append(f'  > "{_clip(f["text"])}"')
    else:
        lines.append("  > (message text unavailable)")
    parent = f.get("parent")
    if parent:
        who = parent.get("from") or "someone"
        lines.append(f'  [raw context, {who}: "{_clip(parent.get("text"))}"]')
    return "\n".join(lines)


def breaker(call):
    """`call` that gives up for the rest of the run after its first failure, so a Slack outage costs one
    failed call instead of several per send."""
    down = []

    def guarded(*args):
        if down:
            raise RuntimeError("slack unavailable")
        try:
            return call(*args)
        except Exception:
            down.append(True)
            raise
    return guarded


def covered_queue_ids(queue):
    """The queued auto-handle items whose only action was a send, which this section or an earlier one
    lists."""
    return [entry.get("id") for entry in queue
            if (entry.get("item") or {}).get("triage") == "auto-handle" and entry["item"].get("autoSent")
            and not (entry["item"].get("dispositionReason") or "").strip()]


def section(sc, queue, undo_command, call=slack_json, account=GENERAL):
    """The seed's block for the digest's "Sent without you" section, and the draft ids it lists for
    `reported` to record: the sends of sessions on `account`. With send-confidence missing nothing could have gone out on its own.
    The entries are what Russell sees; the undo commands follow under a line marking them for the digest
    session alone."""
    sends = collect(sc, account) if sc else []
    lines = [f"Sent without you since the last digest ({len(sends)}):"] if sends else [NOTHING]
    undos = []
    call = breaker(call)
    for n, s in enumerate(sends, 1):
        r = s["scored"].get("reaction")
        facts = None
        if r:
            facts = gmail_facts(r) if s["scored"].get("channel") == "gmail" else reaction_facts(r, call)
        lines += ["    " + e for e in describe(sc, s, facts).split("\n")]
        if s["undone"]:
            continue
        if r:
            undos.append(f"    entry {n} above: {undo_command(s['draft_id'])}")
        elif s["scored"].get("message_type") == sc.CODE:
            script = os.path.join(os.path.dirname(os.path.abspath(sc.__file__)), "code_confidence.py")
            undos.append(f'    entry {n} above: python "{script}" undo --url {s["scored"]["url"]}')
    if undos:
        lines.append("    Undo commands, for you alone, not for Russell (run one when he asks to take a send back):")
        lines += undos
    covered = covered_queue_ids(queue)
    if covered:
        lines.append("    Queue items that only repeat a send listed here or in an earlier digest: "
                     + ", ".join(covered))
    return "\n".join(lines), [s["draft_id"] for s in sends]


def main():
    if len(sys.argv) < 3 or sys.argv[1] != "reported":
        raise SystemExit("usage: auto_sent.py reported <draft_id>...")
    from ack_sweep import send_confidence
    send_confidence().record_seen(sys.argv[2:])
    print(f"Sent without you reported: {len(sys.argv) - 2} send(s).")


if __name__ == "__main__":
    main()
