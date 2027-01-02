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
A verdict that leads to no rule of its own, `timing` or `covered`, is read the same way and logs nothing.

**The lesson.** An answer that changed the recommendation (TEACHES) starts a learning session on the exchange, in a
`lesson` job (`retried_jobs.py`), which follows `plugins/safe-compounds/learn-from-decision.md`. Once the session has a
scored PR, a change he asks for is that PR's miss, and `code_confidence.py` starts its learning session instead.

**The attributes** (`measure`), all None for a PR whose branch has no choice:
- `recommended` and `response`: the values the choice logged;
- `as_recommended`: whether the verdict the session recorded is the type it recommended;
- `matches_answer`: whether the PR's description still makes the rule he accepted, or for one built before he
  answered, the rule recommended, as the reviews can change it. None when the judge gave no clear reading. It reads
  the description rather than the diff, whose edge cases a judge takes for changes to the rule;
- `difference`: the judge's line on what differs, when `matches_answer` is false.

CLI:
    python rule_choice.py choice --verdict <verdict> [--branch <branch>] [--unlogged]   (explain.py runs it)
    python rule_choice.py lesson <job.json>   (launched by `retried_jobs.py`, not by hand)
"""

import datetime
import glob
import os
import re
import socket
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import retried_jobs  # noqa: E402
import send_confidence as sc  # noqa: E402

RECOMMENDED = ("allow-rule", "block-rule", "transcript-rule", "stays-prompt", "timing", "covered", "none")
RESPONSES = ("accepted", "accepted-after-question", "changed-scope", "chose-other", "no-decision")
NOT_ASKED = "not-asked"
CHANGES = ("none", "widened", "narrowed", "redesigned", "rejected", "undecided")
# A widened answer is no miss, and it teaches what to recommend next time.
TEACHES = ("widened", "narrowed", "redesigned", "rejected")
CLONE = os.path.join(os.path.expanduser("~"), "Dev", "rrrutledge", "rrrutledge-claude-code-plugins")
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


def record_choice(verdict, branch, session_id, logged=True):
    """Read how Russell answered, log it when `logged`, and start the lesson it teaches. It is null when it can't be
    read, so an answer read earlier never stands in for this one. Returns the event."""
    ts = datetime.datetime.now().astimezone().isoformat()
    decision = decision_of(session_id)
    if decision.get("went_ahead"):
        followed = since(decision)
        text = exchange(decision["recommendation"], followed) if russell_spoke(followed) else None
        read = read_answer(text) if text else {"change": "undecided", "what": None}
        read.update(recommended=decision["attributes"]["recommended"], response=NOT_ASKED)
    else:
        text = recommendation_and_reply(session_id) if session_id else None
        read = read_answer(text)
    event = {"event": "choice", "v": 1, "ts": ts,
             "machine": socket.gethostname(), "branch": branch, "session_id": session_id, "verdict": verdict,
             **read}
    if logged:
        sc._append_event(event, sc.log_path(sc.CODE))
    if read["change"] in TEACHES and not any(e.get("event") == "scored" and e.get("session_id") == session_id
                                             for e in sc.load_events("code-log-*.jsonl")):
        retried_jobs.start("lesson", session_id, {
            **{k: event[k] for k in ("session_id", "verdict", "recommended", "change", "what")}, "exchange": text})
    return event


def start_lesson(job_path):
    """Start the learning session for the answer in the job, or give it to the one still running on an earlier answer
    of the same investigation. One started since his last words has this answer already."""
    job = retried_jobs.read(job_path)
    session_id = job["session_id"]
    stem = os.path.join(CLONE, ".tmp", f"handoff-learn-from-decision-{session_id[:12]}-")
    spoke = max((at for at, who, _ in sc.conversation(session_id) if who == "RUSSELL"), default=sc.EPOCH)
    if not any(os.path.getmtime(receipt) > spoke.timestamp() for receipt in glob.glob(glob.escape(stem) + "*.session")):
        _launch_lesson(job, f"{stem}{datetime.datetime.now():%Y%m%d-%H%M%S}.md")
    os.remove(job_path)


def _launch_lesson(job, brief):
    fence = "~" * max(5, 1 + max(map(len, re.findall("~+", job["exchange"])), default=0))
    os.makedirs(os.path.dirname(brief), exist_ok=True)
    with open(brief, "w", encoding="utf-8") as fh:
        fh.write(f"# Learn from Russell's answer to a safe-compounds recommendation\n\n"
                 f"Follow `plugins/safe-compounds/learn-from-decision.md` in this repo, using this brief.\n\n"
                 f"- Investigation's session: `{job['session_id']}`\n"
                 f"- It recommended: {job['recommended']}\n"
                 f"- His answer, as a judge read it: {job['change']} - {job['what']}\n"
                 f"- The verdict it then recorded: {job['verdict']}\n\n"
                 f"## The recommendation and what followed\n\n{fence}\n{job['exchange']}\n{fence}\n")
    with open(f"{brief}.note", "w", encoding="utf-8") as fh:
        fh.write("Russell said more in the investigation you are learning from. Read the new brief, "
                 f"{brief.replace(os.sep, '/')}, and take it in place of the one you have.")
    try:
        # The launcher would mark the new session as the handoff of the session this names.
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_SESSION_ID"}
        ran = subprocess.run(
            [sys.executable, os.path.join(CLONE, "plugins", "session-mgr", "skills", "resume-sessions", "scripts", "ensure-session.py"),
             "--title", f"Learn from answer: {job['what'] or job['change']}"[:80], "--cwd", CLONE, "--brief", brief,
             "--model", "sonnet", "--keep-open", "--work", f"learn-from-decision:{job['session_id']}", "--note", f"{brief}.note"],
            env=env, capture_output=True, text=True, encoding="utf-8", timeout=600)
    finally:
        os.remove(f"{brief}.note")
    if ran.returncode not in (0, 3):  # 3: a running session took the note
        os.remove(brief)
        raise RuntimeError(f"the learning session did not start: {(ran.stderr or ran.stdout)[-300:]}")


def newest_choice(branch, opened, events):
    """The newest choice in `events` for the PR that opened from `branch` at `opened`, or {}."""
    choices = [e for e in events if e.get("event") == "choice" and e.get("branch") == branch
               and sc._parse_ts(e["ts"]) < opened]
    return max(choices, key=lambda e: sc._parse_ts(e["ts"]), default={})


def same_rule(text, title, body):
    """(Whether the PR with `title` and `body` still makes the rule in `text`, an `exchange`, the judge's line on what
    differs when it doesn't). Both are None when the judge gave no clear reading."""
    read = _ask(SAME_RULE_SYSTEM, f"{text}\n\nPULL REQUEST:\n{title}\n\n{body}")
    same = read.get("same_rule")
    return (same, None if same else read.get("difference") or None) if isinstance(same, bool) else (None, None)


def measure(branch, title, body, opened, events):
    """The rule attributes (module docstring) of the PR that opened from `branch` at `opened`, from the choices
    in `events` and the transcript as they stood then."""
    choice = newest_choice(branch, opened, events)
    if not choice.get("recommended"):
        return dict.fromkeys(("recommended", "response", "as_recommended", "matches_answer", "difference"))
    if choice["response"] == NOT_ASKED:
        decision = decision_of(choice["session_id"])
        text = exchange(decision["recommendation"], [s for s in since(decision) if s[0] < opened]) if decision else None
    else:
        text = recommendation_and_reply(choice["session_id"], opened)
    same, difference = same_rule(text, title, body) if text else (None, None)
    return {"recommended": choice["recommended"], "response": choice["response"],
            "as_recommended": choice["verdict"] == choice["recommended"],
            "matches_answer": same, "difference": difference}


def main():
    argv = sys.argv[1:]
    if len(argv) == 2 and argv[0] == "lesson":
        start_lesson(argv[1])
        return 0
    verdict = sc._flag_value(argv, "--verdict")
    if argv[:1] != ["choice"] or not verdict:
        print(__doc__.split("CLI:")[1].rstrip(), file=sys.stderr)
        return 2
    logged = "--unlogged" not in argv
    event = record_choice(verdict, sc._flag_value(argv, "--branch") or "", os.environ.get("CLAUDE_CODE_SESSION_ID"), logged)
    if not logged:
        return 0
    print(f"choice: {event['recommended']} {event['response']}" if event["response"] else "choice: not read, so its PR can't count as an accepted rule")
    return 0


if __name__ == "__main__":
    sys.exit(main())
