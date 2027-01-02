#!/usr/bin/env python3
"""How Russell answered a safe-compounds investigation's recommendation, and whether its pull request kept to
it: the readings behind the rule attributes of a scored PR (`code_confidence.py`).

An investigation (`plugins/safe-compounds/investigate-prompt.md`) brings Russell a recommendation, and
a PR follows when he picks a rule, or before he answers when `rule_decision.py` lets the recommendation go ahead.

**The choice.** `explain.py record` runs `choice` with the verdict it records, before the PR opens. Once he has
spoken, a cold judge reads the session's transcript, since the session has a stake in the answer, and says what
was recommended, how he treated it, and what he changed. The response to a recommendation that went ahead is
always `NOT_ASKED`, whatever he says while it is built. The choice is logged as a `choice` event
in the pull requests' log; a reading that fails logs nulls. The newest event for a branch is the one that counts.

**The attributes** (`measure`), all None for a PR whose branch has no choice:
- `recommended` and `response`: the values the choice logged;
- `as_recommended`: whether the verdict the session recorded is the type it recommended;
- `matches_answer`: whether the PR's description still makes the rule he accepted, as the reviews can change
  it. None when the judge gave no clear reading. It reads the description rather than the diff, whose edge
  cases a judge takes for changes to the rule.

CLI:
    python rule_choice.py choice --verdict <verdict> [--branch <branch>]   (explain.py runs it)
"""

import datetime
import os
import socket
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import send_confidence as sc  # noqa: E402

RECOMMENDED = ("allow-rule", "block-rule", "transcript-rule", "stays-prompt", "timing", "covered", "none")
RESPONSES = ("accepted", "accepted-after-question", "changed-scope", "chose-other", "no-decision")
NOT_ASKED = "not-asked"
CHANGES = ("none", "widened", "narrowed", "redesigned", "rejected", "undecided")
# Haiku sometimes returns cut-off JSON with less room than this.
MAX_TOKENS = 4000

# What a judge's `recommended` means, in this module's prompt and `rule_decision.py`'s.
RECOMMENDED_MEANS = """"recommended": "allow-rule" means the command runs unprompted from now on; "block-rule" means the hook \
refuses it and names another form; "transcript-rule" means it runs only when Russell's own words asked \
for it; "stays-prompt" means no rule. A recommendation that makes both an allow and a block is "allow-rule".
"""

CHOICE_SYSTEM = """A background session investigated why a permission hook prompted on a command and \
brought its owner, Russell, a recommendation. Then he replied, often by voice dictation, so words can be \
garbled ("Is a prompt" = "as a prompt"). Report what the session recommended before he replied, and how \
his replies treated it. Respond with ONLY this JSON:
{"recommended": "allow-rule|block-rule|transcript-rule|stays-prompt|timing|covered|none",
"response": "accepted|accepted-after-question|changed-scope|chose-other|no-decision",
"change": "none|widened|narrowed|redesigned|rejected|undecided", "what": "<what he changed in one line, empty for none>"}
""" + RECOMMENDED_MEANS + """"response": "accepted" means he said yes to the recommendation as made. "accepted-after-question": he \
asked something, then took it unchanged. "changed-scope": he took the same kind of outcome but widened, \
narrowed or redesigned it. "chose-other": he picked a different kind of outcome from the one recommended. \
"no-decision": his words never decide it.
"change": "none" means he took it as recommended, with or without questions. "widened": he kept everything \
recommended and added more forms, commands or places. "narrowed": he took away part of what was recommended \
or added a condition. "redesigned": he kept the kind of outcome but replaced how it works, so the \
recommended version would not stand. "rejected": he chose a different kind of outcome. "undecided": his \
words never decide it."""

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


def exchange(recommended, followed):
    """A recommendation and what was said after it, as the judges read them."""
    return f"RECOMMENDATION:\n{recommended}\n\nWHAT FOLLOWED:\n{sc.conversation_text(followed)}"


def russell_spoke(said):
    return any(who == "RUSSELL" for _, who, _ in said)


def recommendation_and_reply(session_id, before=None):
    """The session's recommendation and what followed it, up to `before` when given, as the judges read them, or
    None when Russell never answered or the transcript is gone. The recommendation is all the session said
    before his first words."""
    said = [s for s in sc.conversation(session_id) if not before or s[0] < before]
    first = next((i for i, s in enumerate(said) if s[1] == "RUSSELL"), 0)
    if not first:
        return None
    return exchange("\n\n".join(text for _, _, text in said[:first])[-7000:], said[first:])


def _ask(system, user):
    """One judge reading, or {}."""
    return sc._call_model(system, user, sc._anthropic_api_key(), MAX_TOKENS, timeout=60)[0] or {}


def read_answer(text):
    """{"recommended", "response", "change", "what"}: how Russell took the recommendation in `text`, an `exchange`.
    Every value is None when a reading is missing, or when it says he both took the recommendation and changed it."""
    read = _ask(CHOICE_SYSTEM, text) if text else {}
    response, change = read.get("response"), read.get("change")
    clear = (read.get("recommended") in RECOMMENDED and response in RESPONSES and change in CHANGES
             and response.startswith("accepted") == (change == "none"))
    return {k: read.get(k) if clear else None for k in ("recommended", "response", "change", "what")}


def newest_decisions():
    """{session id: its newest decision, folded with its outcome}, from `rule_decision.py`'s log."""
    decisions = [d for d in sc.fold_drafts(sc.load_events("decision-log-*.jsonl")).values() if d["scored"]]
    return {d["scored"]["session_id"]: d for d in sorted(decisions, key=lambda d: sc._parse_ts(d["scored"]["ts"]))}


def since(decision):
    """The conversation of a decision's session from the decision on."""
    return [s for s in sc.conversation(decision["session_id"]) if s[0] > sc._parse_ts(decision["ts"])]


def decision_of(session_id):
    """The session's newest recommendation as `rule_decision.py` logged it, or {}."""
    return (newest_decisions().get(session_id) or {}).get("scored") or {}


def record_choice(verdict, branch, session_id):
    """Read and log how Russell answered, null when that can't be read, so an answer read earlier never stands
    in for this one. Returns the event."""
    ts = datetime.datetime.now().astimezone().isoformat()
    decision = decision_of(session_id)
    if decision.get("went_ahead"):
        followed = since(decision)
        if russell_spoke(followed):
            read = read_answer(exchange(decision["recommendation"], followed))
        else:
            read = {"change": "undecided", "what": None}
        read.update(recommended=decision["attributes"]["recommended"], response=NOT_ASKED)
    else:
        read = read_answer(recommendation_and_reply(session_id) if session_id else None)
    event = {"event": "choice", "v": 1, "ts": ts,
             "machine": socket.gethostname(), "branch": branch, "session_id": session_id, "verdict": verdict,
             **read}
    sc._append_event(event, sc.log_path(sc.CODE))
    return event


def newest_choice(branch, opened, events):
    """The newest choice in `events` for the PR that opened from `branch` at `opened`, or {}."""
    choices = [e for e in events if e.get("event") == "choice" and e.get("branch") == branch
               and sc._parse_ts(e["ts"]) < opened]
    return max(choices, key=lambda e: sc._parse_ts(e["ts"]), default={})


def same_rule(text, title, body):
    """Whether the PR with `title` and `body` still makes the rule in `text`, an `exchange`; None when the judge gave
    no clear reading."""
    same = _ask(SAME_RULE_SYSTEM, f"{text}\n\nPULL REQUEST:\n{title}\n\n{body}").get("same_rule")
    return same if isinstance(same, bool) else None


def measure(branch, title, body, opened, events):
    """The rule attributes (module docstring) of the PR that opened from `branch` at `opened`, from the choices
    in `events` and the transcript as they stood then."""
    choice = newest_choice(branch, opened, events)
    if not choice.get("recommended"):
        return dict.fromkeys(("recommended", "response", "as_recommended", "matches_answer"))
    text = recommendation_and_reply(choice["session_id"], opened)
    return {"recommended": choice["recommended"], "response": choice["response"],
            "as_recommended": choice["verdict"] == choice["recommended"],
            "matches_answer": same_rule(text, title, body) if text else None}


def main():
    argv = sys.argv[1:]
    verdict = sc._flag_value(argv, "--verdict")
    if argv[:1] != ["choice"] or not verdict:
        print(__doc__.split("CLI:")[1].rstrip(), file=sys.stderr)
        return 2
    event = record_choice(verdict, sc._flag_value(argv, "--branch") or "", os.environ.get("CLAUDE_CODE_SESSION_ID"))
    print(f"choice: {event['recommended']} {event['response']}" if event["response"] else "choice: not read, so its PR can't count as an accepted rule")
    return 0


if __name__ == "__main__":
    sys.exit(main())
