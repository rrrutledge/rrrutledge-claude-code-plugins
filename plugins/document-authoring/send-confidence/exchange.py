"""What the exchange around a written draft says about whether it will go out: plain code, no AI call.

`measure` reads three attributes as of the moment the draft was staged:

- `kept_similarity`: how close the draft's words, greeting dropped, come to a message Russell already kept
  (`send_confidence_model.target` is 1), from 0 to 1. Only an outcome recorded before the stage counts.
- `minutes_since_spoke`: minutes from the last thing Russell typed or picked in the session to the stage,
  None when he hadn't spoken.
- `approval`: 0 when his last words approve nothing, or he hadn't spoken; 1 when they approve something
  ("looks good", "go ahead"); 2 when they do and he had already seen the draft, because its opening words
  were in the chat or an earlier version was staged before he spoke. Approving words he has read is
  stronger evidence than approving a plan or another draft. A plain "yes" or "yeah" counts too: past
  drafts staged after one were kept as often as those after the longer phrases.

The last two are left out when the session's transcript can't be found, so a draft nobody could read the
exchange of never counts as one he was silent on.

`measure_past` fills in whichever of them a past draft's log entry lacks. Claude Code deletes old
transcripts, so a draft it reaches too late keeps only its `kept_similarity`.
"""

import datetime
import difflib
import json
import os
import re

import send_confidence as sc
import send_confidence_model as scm

APPROVAL_RE = re.compile(
    r"(?<!n't )(?<!not )(?<!never )\b(?:looks? good|sounds? good|go ahead|send (?:it|that|them|all)|yes|yeah|perfect|approved?|do it|that works)\b",
    re.IGNORECASE)
GREETING_RE = re.compile(
    r"\A\s*(?:(?i:hi|hey|hello|dear)\b[^\n.!?]{0,60}?(?:[,!]\s|\s-\s|\n)|@?[A-Z][\w'-]*(?: [A-Z][\w'-]*)?(?:,|\s-)\s)")
# The share of two messages' combined distinct words that must appear in both before the slow comparison
# runs; at or below it, a match rarely reaches the `like_kept` cut.
MIN_SHARED_WORDS = 0.35
# A draft counts as shown when its first OPENING_WORDS words, or all of them when it has fewer, appear in
# the chat as one unbroken run. A draft under MIN_OPENING_WORDS words is too short to tell.
OPENING_WORDS = 12
MIN_OPENING_WORDS = 6
EPOCH = datetime.datetime.fromtimestamp(0, datetime.timezone.utc)


def _words(text):
    """The words a reader sees, so a draft pasted into the chat reads as `rendered_text` reads it: a link as
    its label, and a list item without its number."""
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)|<https?:[^|>]*\|([^>]+)>", lambda m: m[1] or m[2], text or "")
    text = re.sub(r"(?m)^[ \t>]*\d+[.)][ \t]+", " ", text)
    text = re.sub(r"https?://\S+", " ", text.translate(sc._STRAIGHT_QUOTES).lower()).replace("'", "")
    return re.findall(r"[a-z0-9]+", text)


def body_words(text):
    """A message's words without its greeting, the same for a staged draft and a sent copy."""
    return _words(GREETING_RE.sub("", sc.rendered_text(text), count=1))


def kept_messages(drafts):
    """[(when its outcome was recorded, words)] for each written draft Russell kept, as it was sent."""
    out = []
    for draft_id, d in drafts.items():
        if not d["scored"] or d["scored"].get("message_type") == sc.REACTION or scm.target(d["outcome"]) != 1:
            continue
        for name in (f"{draft_id}.sent.txt", f"{draft_id}.txt"):
            try:
                with open(os.path.join(sc.drafts_dir(), name), "r", encoding="utf-8") as fh:
                    out.append((sc._parse_ts(d["outcome"]["ts"]), body_words(fh.read())))
                break
            except OSError:
                continue
    return out


def kept_similarity(words, kept, before):
    """The closest match between `words` and a message kept before `before`, or None for no words."""
    if not words:
        return None
    best, distinct = 0.0, set(words)
    for at, other in kept:
        theirs = set(other)
        if at < before and len(distinct & theirs) > MIN_SHARED_WORDS * len(distinct | theirs):
            best = max(best, difflib.SequenceMatcher(None, words, other, autojunk=False).ratio())
    return round(best, 3)


def _shown(words, path, before):
    """Whether the draft's opening words were in the session's replies or question dialogs before `before`."""
    if len(words) < MIN_OPENING_WORDS:
        return False
    opening = f" {' '.join(words[:OPENING_WORDS])} "
    for line in sc._transcript_lines(path, None):
        if b'"assistant"' not in line:
            continue
        try:
            e = json.loads(line.decode("utf-8", errors="replace"))
        except ValueError:
            continue
        at = sc._parse_ts(e.get("timestamp"))
        if e.get("type") != "assistant" or e.get("isSidechain") or not at or at >= before:
            continue
        for block in (e.get("message") or {}).get("content") or []:
            if not isinstance(block, dict):
                continue
            if block.get("name") == "AskUserQuestion":
                text = re.sub(r"\\[nrt]", "\n", json.dumps(block.get("input"), ensure_ascii=False))
            else:
                text = block.get("text") if block.get("type") == "text" else ""
            if opening in f" {' '.join(_words(text))} ":
                return True
    return False


def _spoke(words, meta, events, paths, before):
    said = sorted(s for path in paths for s in sc.said_in_transcript(path, EPOCH) if s[0] < before)
    if not said:
        return {"minutes_since_spoke": None, "approval": 0}
    last_at, last = said[-1]
    approval = int(bool(APPROVAL_RE.search(last.translate(sc._STRAIGHT_QUOTES))))
    if approval:
        # A reaction, or a message sent as it was staged, is no earlier version of this draft.
        staged_before = any(
            e.get("event") == "staged" and e.get("session_id") == meta.get("session_id")
            and e.get("script") != "reaction.py" and e.get("stage_kind") != "send"
            and scm.same_conversation(e, meta.get("thread_ref"), meta.get("recipient"))
            and sc._parse_ts(e["ts"]) < last_at for e in events)
        approval += staged_before or any(_shown(words, path, last_at) for path in paths)
    return {"minutes_since_spoke": round((before - last_at).total_seconds() / 60, 1), "approval": approval}


def measure(body, meta, paths, before, events, kept):
    """The attributes of a draft with this `body`, staged at `before` in the session whose transcript files are
    `paths`. `meta` names its session_id, thread_ref, and recipient; `events` is the whole log, and `kept` its
    `kept_messages`."""
    words = body_words(body)
    out = {"kept_similarity": kept_similarity(words, kept, before)}
    paths = [p for p in paths if p and os.path.isfile(p)]
    if paths:
        out.update(_spoke(words, meta, events, paths, before))
    return out


def measure_staged(body, meta, path, before):
    """`measure` for a draft being scored now, against the log as it stands."""
    events = sc.load_events()
    return measure(body, meta, [path], before, events, kept_messages(sc.fold_drafts(events)))


def measure_past(*, dry_run=False):
    """Append a `measured` event for each past written draft that lacks an attribute this can read now.
    Returns {"measured": {draft_id: attributes}, "no_transcript": [draft_id]}. Rerunning it, on another machine too,
    adds only what is still missing, a newly added attribute included."""
    events = sc.load_events()
    drafts = sc.fold_drafts(events)
    kept = kept_messages(drafts)
    staged = {}
    for e in events:
        if e.get("event") == "staged":
            key = (e.get("sha256"), e.get("session_id"))
            staged[key] = min(staged.get(key, e["ts"]), e["ts"])
    out = {"measured": {}, "no_transcript": []}
    for draft_id, d in drafts.items():
        scored = d["scored"]
        attrs = (scored or {}).get("attributes")
        before = sc._parse_ts(staged.get((scored.get("sha256"), scored.get("session_id")))) if attrs else None
        if not before or scored.get("message_type") == sc.REACTION:
            continue
        try:
            body = sc._read_draft_text(draft_id)
        except OSError:
            continue
        paths = sc.session_transcripts(scored["session_id"]) if scored.get("session_id") else []
        if not paths:
            out["no_transcript"].append(draft_id)
        found = {k: v for k, v in measure(body, scored, paths, before, events, kept).items()
                 if v is not None and attrs.get(k) is None}
        if found:
            out["measured"][draft_id] = found
            if not dry_run:
                sc._append_event({"event": "measured", "draft_id": draft_id, "attributes": found,
                                  "ts": datetime.datetime.now().astimezone().isoformat()})
    return out
