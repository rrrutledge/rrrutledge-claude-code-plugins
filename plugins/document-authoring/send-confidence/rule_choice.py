#!/usr/bin/env python3
"""How Russell answered a safe-compounds investigation's recommendation, and whether its pull request kept to
it: the readings behind the rule attributes of a scored PR (`code_confidence.py`).

An investigation (`plugins/safe-compounds/investigate-prompt.md`) brings Russell a recommendation, he answers,
and a PR follows when he picks a rule.

**The choice.** `explain.py record` runs `choice` with the verdict it records, before the PR opens. A cold
judge reads the session's transcript, since the session has a stake in the answer, and says what was
recommended and how he treated it. That is logged as a `choice` event in the pull requests' log; a reading
that fails logs nulls. The newest event for a branch is the one that counts.

**The attributes** (`measure`), all None for a PR whose branch has no choice:
- `recommended` and `response`: the choice's own readings;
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


def recommendation_and_reply(session_id, before=None):
    """The session's recommendation and what followed it, up to `before` when given, as the judges read them, or
    None when Russell never answered or the transcript is gone. The recommendation is all the session said
    before his first words."""
    said = []
    for path in sc.session_transcripts(session_id):
        said += [(at, "SESSION", text) for at, text in sc.shown_in_transcript(path)]
        said += [(at, "RUSSELL", text) for at, text in sc.said_in_transcript(path, sc.EPOCH)]
    said = sorted((s for s in said if not before or s[0] < before), key=lambda s: s[0])
    first = next((i for i, s in enumerate(said) if s[1] == "RUSSELL"), 0)
    if not first:
        return None
    recommendation = "\n\n".join(text for _, _, text in said[:first])[-7000:]
    after = "\n\n".join(f"{who}: {text[-1500:] if who == 'SESSION' else text}" for _, who, text in said[first:])
    return f"RECOMMENDATION:\n{recommendation}\n\nWHAT FOLLOWED:\n{after}"


def _ask(system, user):
    """One judge reading, or {}."""
    return sc._call_model(system, user, sc._anthropic_api_key(), MAX_TOKENS, timeout=60)[0] or {}


def record_choice(verdict, branch, session_id):
    """Read and log how Russell answered, null when that can't be read, so an answer read earlier never stands
    in for this one. Returns the event."""
    ts = datetime.datetime.now().astimezone().isoformat()
    text = recommendation_and_reply(session_id) if session_id else None
    read = _ask(CHOICE_SYSTEM, text) if text else {}
    if read.get("recommended") not in RECOMMENDED or read.get("response") not in RESPONSES:
        read = dict.fromkeys(("recommended", "response"))
    event = {"event": "choice", "v": 1, "ts": ts,
             "machine": socket.gethostname(), "branch": branch, "session_id": session_id, "verdict": verdict,
             "recommended": read["recommended"], "response": read["response"]}
    sc._append_event(event, sc.log_path(sc.CODE))
    return event


def newest_choice(branch, opened, events):
    """The newest choice in `events` for the PR that opened from `branch` at `opened`, or {}."""
    choices = [e for e in events if e.get("event") == "choice" and e.get("branch") == branch
               and sc._parse_ts(e["ts"]) < opened]
    return max(choices, key=lambda e: sc._parse_ts(e["ts"]), default={})


def measure(branch, title, body, opened, events):
    """The rule attributes (module docstring) of the PR that opened from `branch` at `opened`, from the choices
    in `events` and the transcript as they stood then."""
    choice = newest_choice(branch, opened, events)
    if not choice.get("recommended"):
        return dict.fromkeys(("recommended", "response", "as_recommended", "matches_answer"))
    text = recommendation_and_reply(choice["session_id"], opened)
    same = _ask(SAME_RULE_SYSTEM, f"{text}\n\nPULL REQUEST:\n{title}\n\n{body}").get("same_rule") if text else None
    return {"recommended": choice["recommended"], "response": choice["response"],
            "as_recommended": choice["verdict"] == choice["recommended"],
            "matches_answer": same if isinstance(same, bool) else None}


def main():
    argv = sys.argv[1:]
    verdict = sc._flag_value(argv, "--verdict")
    if argv[:1] != ["choice"] or not verdict:
        print(__doc__.split("CLI:")[1].rstrip(), file=sys.stderr)
        return 2
    event = record_choice(verdict, sc._flag_value(argv, "--branch") or "", os.environ.get("CLAUDE_CODE_SESSION_ID"))
    print(f"choice: {event['recommended']} {event['response']}" if event["response"] else "choice: not read, so its PR waits for Russell")
    return 0


if __name__ == "__main__":
    sys.exit(main())
