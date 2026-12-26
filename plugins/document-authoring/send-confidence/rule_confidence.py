#!/usr/bin/env python3
"""Whether a safe-compounds rule PR may merge without Russell.

An investigation (`plugins/safe-compounds/investigate-prompt.md`) brings Russell a recommendation, he
answers, and a PR follows when he picks a rule. Both steps are logged in the code log
(`code_confidence.py`): his answer here as a `choice` event, the PR there as its scored and outcome rows.

**The choice.** `explain.py record` runs `choice` with the verdict it records. A cold judge reads the
session's transcript, since the session has a stake in the answer, and says what was recommended and how
he treated it. A reading that fails logs nothing. The newest event for a branch is the one that counts.
Russell makes every choice himself; the log feeds the PR test and the record below.

**The PR.** `can-auto-merge` says yes when all of these hold, and any doubt or failure is a no:
- he took the recommendation as made, and the recorded verdict is the type that was recommended;
- the type is in RECORDS (a rule that runs an irreversible call on his word, `transcript-rule`, isn't);
- every changed file is in AREA;
- the PR has its scored row, which its outcome and its line in the digest hang on;
- he has said nothing in the session or on the PR since it opened, and no commit since quotes him;
- the type's record passes the auto-send test (`send_confidence_model.record_score`);
- a cold judge finds the PR's description still makes the rule he accepted, as the reviews can change it.
  It reads the description rather than the diff, whose edge cases a judge takes for changes to the rule.

**The record.** Past PRs that followed a recommendation taken as made and touched only AREA. One merged
unchanged was kept; one he changed, dropped, or undid is a miss. One that merged without him counts as kept once he
has seen it in a digest.

CLI:
    python rule_confidence.py choice --verdict <verdict> [--branch <branch>]   (explain.py runs it)
    python rule_confidence.py can-auto-merge --url <PR url>   (ship.py --unattended runs it; exit 0 is yes)
"""

import json
import os
import socket
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import code_confidence as cc  # noqa: E402
import send_confidence as sc  # noqa: E402
import send_confidence_model as scm  # noqa: E402

AREA = "plugins/safe-compounds"
# The types that can merge without him, each with the recommended types its record counts. Block rules
# lean on allow rules too: a kept allow rule is the harder case, so it is evidence for a block.
RECORDS = {"allow-rule": ("allow-rule",), "block-rule": ("allow-rule", "block-rule")}
RECOMMENDED = ("allow-rule", "block-rule", "transcript-rule", "stays-prompt", "timing", "covered", "none")
ACCEPTED = ("accepted", "accepted-after-question")
RESPONSES = ACCEPTED + ("changed-scope", "chose-other", "no-decision")
SCORED_WAIT, SCORED_POLL = 120, 5
# Haiku sometimes returns cut-off JSON with less room than this.
MAX_TOKENS = 4000

CHOICE_SYSTEM = """A background session investigated why a permission hook prompted on a command and \
brought its owner, Russell, a recommendation. Then he replied, often by voice dictation, so words can be \
garbled ("Is a prompt" = "as a prompt"). Report what the session recommended before he replied, and how \
his replies treated it. Respond with ONLY this JSON:
{"recommended": "allow-rule|block-rule|transcript-rule|stays-prompt|timing|covered|none",
"response": "accepted|accepted-after-question|changed-scope|chose-other|no-decision"}
"recommended": "allow-rule" means the command runs unprompted from now on; "block-rule" means the hook \
refuses it and names another form; "transcript-rule" means it runs only when Russell's own words asked \
for it; "stays-prompt" means no rule. A recommendation that makes both an allow and a block is "allow-rule".
"response": "accepted" means he said yes to the recommendation as made. "accepted-after-question": he \
asked something, then took it unchanged. "changed-scope": he took the same kind of outcome but widened, \
narrowed or redesigned it. "chose-other": he picked a different kind of outcome from the one recommended. \
"no-decision": his words never decide it."""

SAME_RULE_SYSTEM = """A background session investigated why a permission hook prompted on a command and \
recommended a rule to its owner, Russell, who accepted it. The session then wrote the rule, had it \
reviewed, and opened the pull request whose title and description you see. The reviews can leave the rule \
as he accepted it or change it.
Judge whether the pull request still makes the rule Russell accepted. Respond with ONLY this JSON:
{"same_rule": true|false, "difference": "<one line, empty when same_rule is true>"}
"same_rule" is false when the description shows a decision he did not accept: a program, option, or kind \
of command newly allowed or newly refused that the exchange never raised, or one he accepted that is now \
left out. It is true when the description only spells the accepted rule out: its edge cases, forms that \
still prompt, how it is coded, its tests, its docs, or a fix that makes the accepted rule work as he was \
told it would."""


# --- the exchange ---

def recommendation_and_reply(session_id):
    """The session's recommendation and what followed it, as the judges read them, or None when Russell
    never answered or the transcript is gone. The recommendation is all the session said before his first
    words."""
    said = []
    for path in sc.session_transcripts(session_id):
        said += [(at, "SESSION", text) for at, text in sc.shown_in_transcript(path)]
        said += [(at, "RUSSELL", text) for at, text in sc.said_in_transcript(path, sc.EPOCH)]
    said.sort(key=lambda s: s[0])
    first = next((i for i, s in enumerate(said) if s[1] == "RUSSELL"), 0)
    if not first:
        return None
    before = "\n\n".join(text for _, _, text in said[:first])[-7000:]
    after = "\n\n".join(f"{who}: {text[-1500:] if who == 'SESSION' else text}" for _, who, text in said[first:])
    return f"RECOMMENDATION:\n{before}\n\nWHAT FOLLOWED:\n{after}"


def _ask(system, user):
    """One judge reading, or None."""
    return sc._call_model(system, user, sc._anthropic_api_key(), MAX_TOKENS, timeout=60)[0]


# --- the choice ---

def record_choice(verdict, branch, session_id):
    """Read and log how Russell answered. Returns the event, or None when nothing could be read."""
    text = recommendation_and_reply(session_id) if session_id else None
    read = _ask(CHOICE_SYSTEM, text) if text else None
    if not read or read.get("recommended") not in RECOMMENDED or read.get("response") not in RESPONSES:
        return None
    event = {"event": "choice", "v": 1, "ts": cc._now().isoformat(), "machine": socket.gethostname(),
             "branch": branch, "session_id": session_id, "verdict": verdict,
             "recommended": read["recommended"], "response": read["response"]}
    sc._append_event(event, cc.log_path())
    return event


def choices(events):
    """Every choice event that names a branch, oldest first."""
    return sorted((e for e in events if e.get("event") == "choice" and e.get("branch")), key=lambda e: e["ts"])


# --- the record ---

def rule_events():
    """The code log, with the marks of what Russell has seen in a digest, which the message log holds."""
    return [e for e in sc.load_events(sc.EVERY_LOG)
            if e.get("message_type") == cc.CODE or e.get("event") in ("choice", "seen")]


def record(kind, events):
    """(kept, missed) for a rule type. A PR he accepted the rule of counts even when he answered again since,
    as he does when he drops it."""
    accepted, kept, missed = {e["branch"]: e for e in choices(events) if e["response"] in ACCEPTED}, 0, 0
    for pr in cc.scored_prs(events).values():
        choice, outcome = accepted.get(pr["scored"].get("branch")), pr["outcome"]
        if (not choice or not outcome or choice["recommended"] not in RECORDS[kind]
                or (pr["scored"].get("attributes") or {}).get("areas") != [AREA]):
            continue
        if outcome["disposition"] == cc.AUTO_SENT and not pr["seen"]:
            continue
        good = outcome["disposition"] in (cc.MERGED_AS_IS, cc.AUTO_SENT)
        kept, missed = kept + good, missed + (not good)
    return kept, missed


# --- the test ---

def _scored(url):
    """Whether the PR has its scored row, waiting for a scorer that is still running."""
    deadline = time.time() + SCORED_WAIT
    while not cc.has_scored(url):
        if time.time() >= deadline:
            return False
        time.sleep(SCORED_POLL)
    return True


def _paths(url):
    """Every path the PR changes, a renamed file's old one included."""
    repo, number = cc.repo_of(url).removeprefix("https://github.com/"), url.rsplit("/", 1)[1]
    return cc._gh(["api", "--paginate", f"repos/{repo}/pulls/{number}/files",
                   "--jq", ".[] | .filename, (.previous_filename // empty)"]).splitlines()


def _spoke(url, session_id):
    """Whether Russell has said anything since the PR opened, in its session, on the PR, or in another session
    that a commit quotes. True when the session's transcript is gone."""
    pr = json.loads(cc._gh(["pr", "view", url, "--json", "createdAt,author,comments,reviews,commits"]))
    opened = sc._parse_ts(pr["createdAt"])
    said = cc.spoke_in_session(session_id, opened)
    return (said is None or bool(said) or bool(cc.spoke_on_pr(pr))
            or any(cc.ASKED_RE.search(c.get("messageBody") or "") and sc._parse_ts(c["committedDate"]) > opened
                   for c in pr["commits"]))


def why_not(url):
    """Why the PR waits for Russell, or None when it may merge without him, which is logged as a `cleared`
    event naming the commit."""
    if not _scored(url):
        return "the PR was never scored"
    pr = json.loads(cc._gh(["pr", "view", url, "--json", "title,body,headRefName,headRefOid"]))
    events = rule_events()
    choice = {e["branch"]: e for e in choices(events)}.get(pr["headRefName"])
    if not choice or choice["response"] not in ACCEPTED:
        return "no record that he took the recommendation as made"
    kind = choice["recommended"]
    if kind != choice["verdict"]:
        return f"the recommendation reads as {kind}, and the verdict recorded is {choice['verdict']}"
    if kind not in RECORDS:
        return f"a {kind} always waits for him"
    if {cc.area(path) for path in _paths(url)} != {AREA}:
        return f"it touches more than {AREA}"
    score = scm.record_score(*record(kind, events))
    if not score["auto_send"]:
        return f"{kind} PRs are under the bar (floor {score['floor']:.2f} on {score['support']} past PRs)"
    text = recommendation_and_reply(choice["session_id"])
    read = _ask(SAME_RULE_SYSTEM, f"{text}\n\nPULL REQUEST:\n{pr['title']}\n\n{pr['body']}") if text else None
    if not read or read.get("same_rule") is not True:
        return f"the rule may have changed since he accepted it: {(read or {}).get('difference') or 'no clear reading'}"
    if _spoke(url, choice["session_id"]):  # last, so words he adds while the judge reads still count
        return "he has spoken since the PR opened, or the session's transcript is gone"
    sc._append_event({"event": "cleared", "v": 1, "ts": cc._now().isoformat(), "machine": socket.gethostname(),
                      "url": url, "head": pr["headRefOid"]}, cc.log_path())
    return None


def main():
    argv = sys.argv[1:]
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    verdict, url = sc._flag_value(argv, "--verdict"), sc._flag_value(argv, "--url")
    if argv[:1] == ["choice"] and verdict:
        event = record_choice(verdict, sc._flag_value(argv, "--branch") or "", os.environ.get("CLAUDE_CODE_SESSION_ID"))
        print(f"choice: {event['recommended']} {event['response']}" if event else "choice: not read, so its PR waits for Russell")
        return 0
    if argv[:1] == ["can-auto-merge"] and url:
        try:
            reason = why_not(url)
        except Exception as e:
            reason = f"the test failed: {type(e).__name__}: {e}"
        print(f"can-auto-merge: {'no - ' + reason if reason else 'yes'}")
        return 1 if reason else 0
    print(__doc__.split("CLI:")[1].rstrip(), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
