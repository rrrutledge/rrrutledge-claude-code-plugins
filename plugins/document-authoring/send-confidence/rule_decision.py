#!/usr/bin/env python3
"""Whether a safe-compounds investigation may carry out its recommendation before Russell answers it, and how
each recommendation turned out.

An investigation (`plugins/safe-compounds/investigate-prompt.md`) writes its message to Russell in a file and runs
`explain.py recommend` on it, which runs `recommend` here. The file is the source because a transcript can keep only
a summary of what a session writes before a tool call. A recommendation whose kind he has nearly always taken, by
the test every record in `send_confidence_model.RECORDS` takes, goes ahead: the session builds the rule and
brings him the finished PR. That PR always waits for him, since a skipped question is not an answer
(`code_confidence.PullRequest` holds it).

**The traits.** A cold judge reads that message three times: what it recommends, how many options
it offers, what the newly allowed commands can do, and whether the command is already approved in another form.
A trait counts when all three readings agree, and is None otherwise, so one stray reading never lets a
recommendation go ahead.

**The log.** `decision-log-<host>.jsonl`, in the send-confidence folder and format: a `scored` row for each
recommendation, with its text, its traits and `went_ahead`, and `outcome` events. A session's newest
recommendation is the one that counts.

**The outcome** (`settle`, run before each test of the record), from what he changed:
- once he answers: what his answer changed, as `rule_choice.py` read it;
- once the PR merges, by the PR's own outcome (`code_confidence.py`). Merged as it was, his answer stands, and
  when he gave none the merge counts as `accepted` if the PR still makes the rule recommended, since the reviews
  can change it before he sees it. Changed because he asked, the judge reads what he changed, and
  a change to the code alone leaves his answer as it was;
- a PR he dropped or took back: `rejected`;
- a rule he took that the reviews then gave up, or a PR he had changed in a way that can't be read yet: `undecided`,
  which counts for nothing.
An outcome is `settled` once nothing but his taking the PR back can change it. A PR that changed is settled on the
computer that holds its session's transcript.

CLI:
    python rule_decision.py recommend --branch <branch> --file <message>   (explain.py runs it)
        prints `GO AHEAD`, or `ASK RUSSELL: <why>` on any failure too
"""

import datetime
import json
import os
import socket
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import code_confidence as cc  # noqa: E402
import rule_choice  # noqa: E402
import send_confidence as sc  # noqa: E402
import send_confidence_model as scm  # noqa: E402

TRAITS_SYSTEM = """A background session investigated why a permission hook prompted on a command, and is \
bringing its owner, Russell, its finding. You see only what it told him, before he answered.
Describe the recommendation. Respond with ONLY this JSON:
{"recommended": "allow-rule|block-rule|transcript-rule|stays-prompt|timing|covered|none",
"options_offered": <how many distinct alternatives it asks him to pick between; 1 when it makes one recommendation>,
"effect": "read-only|local-reversible|local-irreversible|external|not-applicable",
"novelty": "known-command|new-command|misread|not-applicable"}
""" + rule_choice.RECOMMENDED_MEANS + """"effect" is what the newly allowed commands can do: "read-only" changes nothing; "external" reaches or \
changes something off this computer or other people see; "not-applicable" when nothing is newly allowed.
"novelty": "known-command" adds an option or form to a program the hook already approves in other forms; \
"new-command" covers a program or subcommand it approved in no form; "misread" fixes the hook misparsing a \
call its rules already meant to cover."""
TRAITS = ("recommended", "options_offered", "effect", "novelty")
# Both are a command the hook already meant to approve, and the judge often can't tell them apart.
SAME_NOVELTY = {"known-command": "known", "misread": "known"}

SPOKE = "he has spoken in this session, so his words decide"
UNDECIDED = "undecided"
# `explain.py` gives a whole run 180 seconds, and the judges that follow `settle` take up to 60.
SETTLE_SECONDS = 60
# {what he changed: the decision's outcome}
OUTCOMES = {"none": "accepted", **{c: c for c in rule_choice.CHANGES if c != "none"}}


def _log(event):
    sc._append_event({"v": 1, "ts": datetime.datetime.now().astimezone().isoformat(), "machine": socket.gethostname(),
                      "message_type": sc.DECISION, **event}, sc.log_path(sc.DECISION))


def agreed(readings):
    """{trait: its value where every reading gives the same one, else None}."""
    out = {}
    for trait in TRAITS:
        values = [SAME_NOVELTY.get(r.get(trait), r.get(trait)) for r in readings]
        out[trait] = values[0] if all(v == values[0] for v in values) else None
    return out


def _dropped(pr_outcome):
    """Whether Russell dropped the PR or took it back. One closed because another carries its work is neither."""
    return pr_outcome.get("disposition") == "discarded" and scm.target(pr_outcome) == 0


def _change_since(scored, url):
    """What Russell changed in a recommendation since it was made, in its session or on its PR, as the judge reads
    it. None when that can't be read, as on a computer without the session's transcript."""
    followed = rule_choice.since(scored)
    if not followed:
        return None
    followed += [(at, "RUSSELL", words) for at, words in cc.asked_on_pr(url)]
    followed.sort(key=lambda s: s[0])
    return rule_choice.read_answer(rule_choice.exchange(scored["recommendation"], followed))["change"]


def _merged_unanswered(scored, url):
    """The outcome of a PR that merged as it was with no answer logged: what he changed before it opened when he did,
    else `accepted` when it still makes the rule recommended and `undecided` when it doesn't. None when unread."""
    if rule_choice.russell_spoke(rule_choice.since(scored)):
        changed = OUTCOMES.get(_change_since(scored, url))
        if changed not in ("accepted", UNDECIDED):
            return changed
    pr = json.loads(cc._gh(["pr", "view", url, "--json", "title,body"]))
    same, _ = rule_choice.same_rule(rule_choice.exchange(scored["recommendation"], []), pr["title"], pr["body"])
    return None if same is None else "accepted" if same else UNDECIDED


def _outcome(scored, choice, url):
    """(a decision's outcome, whether it is settled), or None while it has none. `choice` is how he answered, empty
    when that was never recorded, and `url` is its PR or None."""
    answered = OUTCOMES.get(choice.get("change"))
    ended = (cc.record_outcome(url)[1] if url else None) or {}
    if _dropped(ended):
        return "rejected", True
    if ended.get("disposition") == cc.CHANGED:
        changed = OUTCOMES.get(_change_since(scored, url))
        if changed in ("accepted", UNDECIDED) and answered not in (None, UNDECIDED):
            changed = answered
        return (changed, True) if changed else (UNDECIDED, False)
    if ended and ended["disposition"] != "discarded" and answered:
        merged = _merged_unanswered(scored, url) if answered == UNDECIDED else answered
        return (merged, True) if merged else None
    if choice.get("verdict") == "stays-prompt" and answered in ("accepted", "widened"):
        given_up = scored["attributes"].get("recommended") != "stays-prompt"
        return (UNDECIDED if given_up else answered), False
    return None if answered in (None, UNDECIDED) else (answered, False)


def settle():
    """Log the outcome of each decision whose outcome is new or has changed (module docstring), those on a record
    first and the newest first among them. One that can't be read now, or that SETTLE_SECONDS leaves no time for, is
    left for the next run, until `code_confidence.SETTLE_WINDOW` has passed. A PR whose release logged no end is left
    to the digest, which tells Russell about it."""
    started = time.monotonic()
    events = cc.load_events()
    prs = {}
    for url, pr in sorted(cc.scored_prs(events).items(), key=lambda item: sc._parse_ts(item[1]["scored"]["ts"])):
        prs[pr["scored"].get("branch")] = (url, pr)
    decisions = sorted(reversed(rule_choice.newest_decisions().items()),
                       key=lambda item: not scm.record_name(item[1]["scored"]["attributes"]))
    for session_id, decision in decisions:
        if time.monotonic() - started > SETTLE_SECONDS:
            return
        scored, logged = decision["scored"], decision["outcome"] or {}
        url, pr = prs.get(scored["branch"], (None, {}))
        over = logged.get("settled") or cc._now() - sc._parse_ts(scored["ts"]) > cc.SETTLE_WINDOW
        if pr.get("unsettled") or over and not _dropped(pr.get("outcome") or {}):
            continue
        choices = [e for e in events if e.get("event") == "choice" and e.get("session_id") == session_id
                   and sc._parse_ts(e["ts"]) > sc._parse_ts(scored["ts"])]
        choice = max(choices, key=lambda e: sc._parse_ts(e["ts"]), default={})
        try:
            found = _outcome(scored, choice, url)
        except Exception:
            continue
        if found and found != (logged.get("disposition"), logged.get("settled")):
            _log({"event": "outcome", "draft_id": scored["draft_id"], "disposition": found[0], "settled": found[1]})


def _read_traits(_ctx, recommendation, system, api_key):
    """One judge reading of a recommendation's traits. Returns (reading, error)."""
    return sc._call_model(system, f"RECOMMENDATION:\n{recommendation}", api_key, rule_choice.MAX_TOKENS, timeout=60)


def recommend(branch, session_id, path):
    """Log the recommendation the session wrote in the file at `path`, and return None when it may go ahead, else why
    Russell is asked."""
    made = datetime.datetime.now().astimezone()
    if not session_id:
        return "this session's id is unknown"
    if rule_choice.russell_spoke(sc.conversation(session_id)):
        return SPOKE
    row = {"event": "scored", "ts": made.isoformat(), "draft_id": f"r-{session_id[:12]}-{made:%Y%m%d%H%M%S}",
           "branch": branch, "session_id": session_id, "recommendation": "",
           "attributes": {}, "went_ahead": False}
    # Logged before anything can fail, so a run that dies never leaves an older recommendation as the newest.
    _log(row)
    if not sc.session_transcripts(session_id):
        return "this session's transcript can't be read, so whether he has spoken is unknown"
    with open(path, encoding="utf-8") as fh:
        row["recommendation"] = fh.read()
    settle()
    readings, errors = sc.run_judges(None, row["recommendation"], TRAITS_SYSTEM, sc._anthropic_api_key(),
                                     judge=_read_traits)
    attributes = agreed(readings) if len(readings) == sc.JUDGE_RUNS else {}
    waits = sc.why_not({"attributes": attributes}) if attributes else f"its reading failed: {'; '.join(errors)}"
    if rule_choice.russell_spoke(sc.conversation(session_id)):
        waits = SPOKE
    _log({**row, "attributes": attributes, "readings": readings, "judge_model": sc.JUDGE_MODEL,
          "went_ahead": waits is None})
    return waits


def main():
    argv = sys.argv[1:]
    branch, path = sc._flag_value(argv, "--branch"), sc._flag_value(argv, "--file")
    if argv[:1] != ["recommend"] or not branch or not path:
        print(__doc__.split("CLI:")[1].rstrip(), file=sys.stderr)
        return 2
    try:
        waits = recommend(branch, os.environ.get("CLAUDE_CODE_SESSION_ID"), path)
    except Exception as e:
        waits = f"{type(e).__name__}: {e}"
    print(f"ASK RUSSELL: {waits}" if waits else "GO AHEAD")
    return 0


if __name__ == "__main__":
    sys.exit(main())
