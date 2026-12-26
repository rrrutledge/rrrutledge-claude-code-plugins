"""Reaction proposals - every deterministic step of one, from staging to its outcome.

A worker that judges an emoji reaction fits a message proposes it here rather than adding it.
`propose` stages the reaction with send-confidence as a draft of message type `reaction` and scores it.
send-confidence's `release` then adds the reaction at once when the auto-send test passes, and logs it as
auto-sent, which is the record the digest lists it from (`auto_sent.py`); `propose` prints the undo command.
Otherwise it prints the draft id, and the worker puts the reaction in front of Russell like any written
draft.
Russell's answer is the reaction's outcome, recorded by `approve` (which adds it, with a different emoji
if he chose one) or `discard`.
`undo` records an auto-sent reaction as discarded, a miss on the reaction's record, then takes it off.
A Gmail reaction is an email, so `undo` can only record the discard.

What differs by channel (where the reaction goes, whose past drafts make it
familiar, how it is added and taken off) is that channel's class below;
everything else is shared.
Whether a reaction fits the message, and which emoji, stays with the worker
(engine/reaction-proposal.md).
Every send-confidence step is fail-open: with document-authoring missing, `propose` reports nothing
staged and never auto-sends.

CLI (each prints one JSON object):
    python reaction.py propose --channel <C> --ts <ts> --emoji <name> --permalink <url> [--thread-ts <tts>]
    python reaction.py propose --message-id <id> --emoji <emoji> --permalink <url> [--exclude <addr[,addr]>]
    python reaction.py approve --draft-id <id> [--emoji <name>]
    python reaction.py approve --channel <C> --ts <ts> --emoji <name>      # a proposal that wasn't staged
    python reaction.py approve --message-id <id> --emoji <emoji> [--exclude <addr[,addr]>]    # likewise, Gmail
    python reaction.py discard --draft-id <id> [--reason "<text>"] [--moot]
    python reaction.py undo    --draft-id <id>
"""
import argparse
import json
import os
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
from provider_base import run_skill_script  # noqa: E402
from ack_sweep import send_confidence  # noqa: E402
from auto_sent import slack_json  # noqa: E402


def slack(verb, channel, ts, emoji):
    """Add (`--react`) or take off (`--unreact`) one reaction."""
    run_skill_script("slack", verb, f"--channel={channel}", f"--ts={ts}", f"--emoji={emoji}")


def gmail(*argv):
    """One gmail.js call, returning its output."""
    return run_skill_script("gmail", *argv)


def already_reacted(message_id, or_may_have=False):
    """Whether a reaction email on this message ever went out, whatever was recorded about it since. With
    `or_may_have`, a send that raised or whose run died counts too."""
    sc = send_confidence()
    if not sc:
        return False
    events = sc.load_events()
    drafts = sc.fold_drafts(events)

    def target(draft_id):
        return ((drafts.get(draft_id) or {}).get("scored") or {}).get("reaction") or {}

    went = [e.get("draft_id") for e in events
            if e.get("event") == "outcome" and e.get("disposition") in ("auto-sent", "sent-as-is", "edited")]
    if or_may_have:
        went += [e["draft_id"] for e in events if e.get("event") == "release"]
    return any(target(i).get("message_id") == message_id for i in went)


class Slack:
    """A Slack reaction: an emoji name on one message, added and taken off in place."""
    name = "slack"
    needs = ("channel", "ts")
    can_remove = True

    def target(self, args):
        return {"channel": args.channel, "ts": args.ts, "thread_ts": args.thread_ts, "permalink": args.permalink}

    def refusal(self, r, or_may_have=False):
        return None

    def prepare(self, target, emoji):
        return target

    def familiar_by(self, r):
        """The ids whose past drafts make this reaction familiar: the channel, and the DM with whoever wrote the
        message, so a person Russell messages often is familiar anywhere. A group DM counts the person alone,
        and so does a conversation Slack can't identify."""
        if r["channel"].startswith("D"):
            return [r["channel"]]
        thread = [f"--thread-ts={r['thread_ts']}"] if r["thread_ts"] else []
        author = slack_json("--show", f"--channel={r['channel']}", f"--ts={r['ts']}", *thread).get("fromId")
        person = slack_json(f"--open-dm={author}", "--existing")["channel"] or author if author else None
        kind = slack_json(f"--resolve-name={r['channel']}")["kind"]
        return [i for i in (r["channel"] if kind == "channel" else None, person) if i]

    def drop(self, r):
        pass

    def on(self, r):
        return f"{r['channel']}/{r['ts']}"

    def staging(self, r):
        """Who and which thread send-confidence files the reaction under, and what makes it familiar."""
        return {"recipient": r["channel"], "familiar_by": self.familiar_by(r), "thread_ref": r["thread_ts"]}

    def add(self, r, emoji):
        slack("--react", r["channel"], r["ts"], emoji)

    def remove(self, r, emoji):
        slack("--unreact", r["channel"], r["ts"], emoji)


class Gmail:
    """A Gmail reaction: an email answering one message. Proposing it stages that email as a Gmail draft,
    which refuses a message Gmail takes no reaction on before anyone is asked."""
    name = "gmail"
    needs = ("message_id",)
    can_remove = False

    def target(self, args):
        return {"message_id": args.message_id.strip("<>"), "exclude": args.exclude, "permalink": args.permalink}

    def refusal(self, r, or_may_have=False):
        # A second send is a second email, so a message gets one reaction.
        if already_reacted(r["message_id"], or_may_have):
            return f"a reaction {'may already have gone' if or_may_have else 'already went'} on this message; nothing was sent"
        return None

    def prepare(self, target, emoji):
        argv = [f"--react={target['message_id']}", f"--emoji={emoji}", "--json"]
        if target.get("exclude"):
            argv.append(f"--exclude={target['exclude']}")
        staged = json.loads(gmail(*argv))
        return {**target, "from": staged["from"], "gmail_draft": staged["draftId"]}

    def drop(self, r):
        if r.get("gmail_draft"):
            gmail(f"--delete-draft={r['gmail_draft']}")

    def on(self, r):
        # Who is left off is part of the draft: another list is another email.
        without = f" without {r['exclude']}" if r.get("exclude") else ""
        return f"gmail/{r['message_id']}{without}"

    def staging(self, r):
        return {"recipient": r["from"], "thread_ref": None}

    def add(self, r, emoji):
        # Staged afresh at the moment of sending: a reply drafted since may have replaced the proposal's draft.
        draft = self.prepare(r, emoji)["gmail_draft"]
        self.drop(r)
        gmail("--send-draft", f"--draft-id={draft}")


CHANNELS = {c.name: c for c in (Slack(), Gmail())}


def channel_of(args):
    return CHANNELS["gmail" if args.message_id else "slack"]


class Reaction:
    """A reaction's releaser (`send_confidence.release`), over its channel."""

    def why_changed(self, scored):
        return CHANNELS[scored["channel"]].refusal(scored["reaction"], or_may_have=True)

    def send(self, scored):
        CHANNELS[scored["channel"]].add(scored["reaction"], scored["reaction"]["emoji"])

    def take_back(self, scored):
        r, channel = scored["reaction"], CHANNELS[scored["channel"]]
        if not channel.can_remove:
            return {"removed": None, "note": "the reaction email already went and can't be unsent; recorded his no"}
        try:
            channel.remove(r, r["emoji"])
        except RuntimeError as e:
            raise RuntimeError(f"his no is recorded, but the reaction may still be on the message; run the same undo "
                               f"again to take it off ({e})")
        return {"removed": r["emoji"]}


def refuse_twice(channel, r):
    refusal = channel.refusal(r)
    if refusal:
        raise RuntimeError(refusal)


def clean(emoji):
    return emoji.strip().strip(":")


def _scored(sc, draft_id):
    if not sc:
        raise SystemExit("send-confidence is not installed, so no reaction was proposed through it")
    d = sc.fold_drafts().get(draft_id)
    if not d or not d["scored"] or d["scored"].get("message_type") != sc.REACTION:
        raise SystemExit(f"no proposed reaction {draft_id}")
    return d["scored"]


def undo_command(draft_id):
    return f'python "{os.path.abspath(__file__)}" undo --draft-id {draft_id}'


def cmd_propose(args):
    sc = send_confidence()
    emoji = clean(args.emoji)
    if not sc:
        return {"auto_sent": False, "draft_id": None, "staged": "send-confidence not installed"}
    channel = channel_of(args)
    target = channel.target(args)
    refuse_twice(channel, target)
    target = channel.prepare(target, emoji)
    try:
        scored = sc.stage_reaction(emoji, channel.name, target, on=channel.on(target), **channel.staging(target),
                                   session_kind="background" if os.environ.get("CLAUDE_JOB_DIR") else "live")
    except Exception as e:  # fail-open: an unscored reaction is proposed like any other
        channel.drop(target)
        return {"auto_sent": False, "draft_id": None, "staged": f"not staged ({e})"}
    # An earlier row for this reaction came back: drop what this call prepared.
    if scored["reaction"].get("gmail_draft") != target.get("gmail_draft"):
        channel.drop(target)
    out = {"auto_sent": False, "draft_id": scored["draft_id"], "model": scored.get("model")}
    try:
        waits = sc.release(scored["draft_id"], Reaction())
    except RuntimeError as e:  # it may have gone, so it is Russell's to check
        return {**out, "error": str(e)}
    return {**out, "waits": waits} if waits else {**out, "auto_sent": True, "undo": undo_command(scored["draft_id"])}


def cmd_approve(args):
    if not args.draft_id:
        # An unstaged proposal has no outcome to record: add the reaction and stop.
        emoji = clean(args.emoji)
        channel = channel_of(args)
        refuse_twice(channel, channel.target(args))
        channel.add(channel.target(args), emoji)
        return {"reacted": emoji, "disposition": None}
    sc = send_confidence()
    scored = _scored(sc, args.draft_id)
    channel, r = CHANNELS[scored["channel"]], scored["reaction"]
    emoji = clean(args.emoji or r["emoji"])
    refuse_twice(channel, r)
    channel.add(r, emoji)
    out = sc.record_outcome(args.draft_id, sc.reaction_text(emoji, channel.on(r)),
                            discarded=False, edit_nature=[], reason=None)
    return {"reacted": emoji, "disposition": out["disposition"], "emoji": out.get("reaction_emoji")}


def cmd_discard(args):
    sc = send_confidence()
    scored = _scored(sc, args.draft_id)
    CHANNELS[scored["channel"]].drop(scored["reaction"])
    out = sc.record_outcome(args.draft_id, None, discarded=True, edit_nature=[], reason=args.reason,
                            moot=args.moot)
    return {"disposition": out["disposition"], "moot": out["moot"]}


def cmd_undo(args):
    sc = send_confidence()
    _scored(sc, args.draft_id)
    return {**sc.undo(args.draft_id, Reaction()), "disposition": "discarded"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["propose", "approve", "discard", "undo"])
    ap.add_argument("--channel")
    ap.add_argument("--ts")
    ap.add_argument("--thread-ts")
    ap.add_argument("--message-id")
    ap.add_argument("--exclude")
    ap.add_argument("--emoji")
    ap.add_argument("--permalink")
    ap.add_argument("--draft-id")
    ap.add_argument("--reason")
    ap.add_argument("--moot", action="store_true")
    args = ap.parse_args()
    unstaged_approve = args.command == "approve" and not args.draft_id
    if args.command == "propose" or unstaged_approve:
        needed = channel_of(args).needs + ("emoji",) + (() if unstaged_approve else ("permalink",))
        missing = [f.replace("_", "-") for f in needed if not getattr(args, f)]
        if missing:
            raise SystemExit(f"{args.command} needs --{', --'.join(missing)}")
    elif not args.draft_id:
        raise SystemExit(f"{args.command} needs --draft-id")
    handler = {"propose": cmd_propose, "approve": cmd_approve, "discard": cmd_discard, "undo": cmd_undo}
    try:
        out = handler[args.command](args)
    except RuntimeError as e:
        raise SystemExit(str(e))
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
