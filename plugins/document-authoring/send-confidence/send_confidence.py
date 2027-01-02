#!/usr/bin/env python3
"""Send-confidence scoring - estimates how likely a drafted message is to need a change
before Russell sends it, and decides when a sent draft has something to teach.

No score is shown per draft, and staging is never gated on it. An artifact of any type with a record in
`send_confidence_model.RECORDS` can go out without Russell, through `release` below. The stage gate handles every written draft: it calls
`record_stage` for every stage it lets through, which logs a `staged` event and, when the hash
has no `scored` row yet, launches a detached `auto-score` process (a draft with a slot left to fill gets its row with no score). That process builds the
context itself - channel, recipient, thread, and account from the stage command; the reviewer's
rule coverage and uncertain spots from the review receipt; the ask, the inputs, and the turn
count from the session transcript; familiarity from earlier stages in this log; the exchange around
the draft from the transcript and this log (`exchange.py`) - and calls `score_and_log`. Scoring is fail-open (a scorer exception never blocks the stage), so this
module must never raise past its own CLI entry points.

The scored event stores each attribute's raw value (`attributes`), the raw inputs a model fit
reads: unsupported claim count, content latitude, stakes, and kind from a
cold Haiku judge that reads `uncertainty-aspects.md` whole and runs three times at temperature
1, so each judged attribute keeps three readings (kind keeps its majority label and how many
readings agreed), plus the total claim count, which only a model fitted with it reads; rule
coverage is the writing reviewer's one rating, carried on the receipt;
turn count, familiarity, word count, an unfilled placeholder, voice, channel, and the three attributes of
the exchange around the draft (`exchange.py`) come from plain code and are exact.

The scored event's `model` block is the draft's score under the messages' live coefficient file, which the
weekly refit writes (`refit.py`), with the fields `send_confidence_model.score` defines. It is null
for a draft with a slot left to fill, and until a first model ships. An artifact judged by its own
record (`send_confidence_model.RECORDS`) is scored from every artifact's log instead, as they stand at
that moment.

The logged `score` is the weighted composite of five 0-100 factors under the frozen `weights.json`,
each judged factor taken from the low median of its readings: rule coverage, content latitude, stakes, fact support,
and familiarity. The weekly report reads the `score`.

The log is an append-only JSONL file per machine under `SEND_CONFIDENCE_DIR`
(`~/OneDrive/Claude/send-confidence` by default - see the module-level path helpers). Nothing
is ever rewritten in place, which is what keeps concurrent per-machine appends over a synced
folder safe; a reader folds each draft's `scored` event with its newest `outcome` event and any `seen`,
`measured`, or `release` event.

CLI:
    python send_confidence.py outcome (--draft-id <id> | --body-file <staged body>) \
        --sent-file <file> [--edit-nature a,b]
    python send_confidence.py outcome (--draft-id <id> | --body-file <staged body>) \
        --discarded [--reason "<text>"] [--moot]
    python send_confidence.py sweep [--dry-run] [--json]   (also labels drafts with their process, `processes.py`)
    python send_confidence.py judge-past [--dry-run]   (a one-time backfill; rerun it to retry failed calls)
    python send_confidence.py measure-past [--dry-run]   (fills in the exchange attributes past drafts lack)
    python send_confidence.py weights-suggest
    python send_confidence.py show <draft_id>
    python send_confidence.py auto-score <job.json>   (launched by the stage gate, not by hand)

`outcome` is the whole of the drafting session's part in learning from a send: it labels the
edits and judges them material or cosmetic (one Haiku call; `--edit-nature` overrides the labels),
records the outcome, and prints a
spawn command for a learning session whenever the send has something to teach - see
`learn-from-send.md` for what that session does.
"""

import os
import re
import sys
import glob
import html
import json
import math
import socket
import difflib
import functools
import hashlib
import datetime
import importlib.util
import subprocess
import time
import statistics
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
WEIGHTS_PATH = os.path.join(SCRIPT_DIR, "weights.json")
ASPECTS_PATH = os.path.join(SCRIPT_DIR, "uncertainty-aspects.md")
EMOJI_PATH = os.path.join(SCRIPT_DIR, "slack_emoji.json")
# Repo-relative, because the learning session runs rooted in the plugins repo clone.
PROCEDURE_PATH = "plugins/document-authoring/skills/document-authoring/learn-from-send.md"

INPUTS_CHAR_CAP = 12000
DIFF_CHAR_CAP = 20000

JUDGE_MODEL = "claude-haiku-5-5"
# A scored event names its judge, since the judged attributes are only comparable within one
# judge; an event that names no judge came from LEGACY_JUDGE_MODEL.
LEGACY_JUDGE_MODEL = "claude-haiku-4-5"
# The judge runs three times at temperature 1, so every draft carries a measure of the judge's
# self-disagreement on each judged attribute.
JUDGE_RUNS = 3
JUDGE_TEMPERATURE = 1

# The reply types the judge labels; personal-ai-pod's scripts/pod-review.py labels its kind
# table with the same six.
MESSAGE_KINDS = ("scheduling", "thanks-ack", "info-request", "decline", "nudge", "substantive-reply")

# A draft's message type: words (every staged body) or a reaction (an emoji on a message). The
# stager sets it; a reaction's kind is "reaction" rather than a judge's label, since it has no
# text to judge.
REACTION = "reaction"
# A pull request, scored by code_confidence.py into a log of its own.
CODE = "code"
# The edit label a reaction outcome carries when Russell chose a different emoji than proposed.
REACTION_EMOJI_CHANGE = "different-emoji"

# Gmail and both Outlooks are one "email" value in the scored attributes' `channel`; any channel
# outside this table is "other". A model fitted with the `slack` flag reads `channel`, and so does a
# reaction's record (`send_confidence_model.RECORDS`).
CHANNEL_CLASSES = {"gmail": "email", "outlook-personal": "email", "outlook-work": "email",
                   "slack": "slack", "teams": "teams"}

# A bracketed slot left for Russell to fill: an all-caps label (`[PERSONAL NOTE]`, `[NOTE: the
# date]`), a slot opening with confirm, todo, tbd, or insert in any case, or one naming who fills
# it (`[Russell to add ...]`, `[Name fills this in]`). A Markdown link's text (`[TEXT](url)`,
# `[TEXT][1]`, `[TEXT]: url`) is not a slot, nor is a ticket key (`[ABC-1234]`), and Slack's
# `<url|text>` uses no square brackets.
PLACEHOLDER_RE = re.compile(
    r"\[(?:[A-Z][A-Z _/-]{3,}(?::[^\]\n]*)?|(?i:confirm|todo|tbd|insert)\b[^\]\n]*|Russell\b[^\]\n]*|"
    r"[^\]\n]*\bfills? (?:this|it) in\b[^\]\n]*)\](?![(\[]|:\s*\S+://)")

RESOLVED_DISPOSITIONS = {"sent-as-is", "edited", "discarded"}
FACTOR_NAMES = ["familiarity", "stakes", "content_latitude", "fact_support", "rule_coverage"]

# Log entries written before the factor set was reshaped still fold under the new names.
LEGACY_FACTOR_NAMES = {
    "phrasing_complexity": "stakes",
    "task_ambiguity": "content_latitude",
    "input_completeness": "fact_support",
}
DROPPED_FACTORS = {"stylometric"}

EDIT_LABELS = ["factual-correction", "tone-voice", "structural-rewrite"]
VOICE_LABELS = {"tone-voice", "structural-rewrite"}

NATURE_TO_FACTORS = {
    "factual-correction": ["fact_support", "content_latitude"],
    "tone-voice": ["rule_coverage", "familiarity"],
    "structural-rewrite": ["rule_coverage"],
}

DEFAULT_WEIGHTS = {
    "version": 2,
    "weights": {f: 0.2 for f in FACTOR_NAMES},
    "thresholds": {"factor_high": 70, "factor_low": 40, "composite_high": 75,
                   "composite_low": 40, "sent_as_is_max_distance": 0.01},
}


# --- data directory layout ---

def data_dir():
    return os.environ.get("SEND_CONFIDENCE_DIR") or os.path.expanduser("~/OneDrive/Claude/send-confidence")


def log_path(message_type=None):
    """This machine's log: the pull requests' for message type CODE, else the messages'."""
    prefix = "code-" if message_type == CODE else ""
    return os.path.join(data_dir(), f"{prefix}log-{socket.gethostname()}.jsonl")


def drafts_dir():
    return os.path.join(data_dir(), "drafts")


def briefs_dir():
    return os.path.join(data_dir(), "briefs")


def _load_weights():
    try:
        with open(WEIGHTS_PATH, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return json.loads(json.dumps(DEFAULT_WEIGHTS))


def _load_aspects(path=ASPECTS_PATH):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            text = fh.read()
    except Exception:
        text = ""
    return text, hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def _anthropic_api_key():
    from credential_env import credential
    return credential("ANTHROPIC_HOOK_API_KEY") or credential("ANTHROPIC_API_KEY")


# --- the Haiku calls ---

def _call_model(system, user, api_key, max_tokens, temperature=None, timeout=30):
    """One JSON-answering Haiku call. Returns (parsed_dict, error). With no `temperature` the
    request leaves it to the model's default, since Haiku 5.5 rejects any other value."""
    if os.environ.get("SEND_CONFIDENCE_JUDGE") == "off":
        return None, "judge disabled (SEND_CONFIDENCE_JUDGE=off)"
    if not api_key:
        return None, "no API key"
    request = {"model": JUDGE_MODEL, "max_tokens": max_tokens,
               "system": system, "messages": [{"role": "user", "content": user}]}
    if temperature is not None:
        request["temperature"] = temperature
    payload = json.dumps(request).encode("utf-8")
    req = Request(
        "https://api.anthropic.com/v1/messages", data=payload, method="POST",
        headers={"anthropic-version": "2023-06-01", "content-type": "application/json",
                 "x-api-key": api_key},
    )
    try:
        with urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except (HTTPError, URLError, TimeoutError, OSError) as e:
        return None, f"model call failed: {e}"
    text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
    m = re.search(r"\{[\s\S]*\}", text)
    if not m:
        return None, "model returned unparseable output"
    try:
        return json.loads(m.group(0)), None
    except Exception:
        return None, "model returned invalid JSON"


JUDGE_SYSTEM = """You are estimating, for Russell's send-confidence system, how likely it is \
that he will change a drafted message before sending it. You never judge whether the draft \
follows a writing rule - a separate reviewer does that. You rate the situation the draft is in.

The aspects of uncertainty, with their rating scales:

{aspects}

Rate Content latitude and Stakes on their 1-5 scales, list every factual claim in the \
draft for Fact support, and label the draft's Kind. The other aspects are measured elsewhere; \
ignore them.

Respond with ONLY this JSON, no other text:
{{"content_latitude": {{"rating": 1-5, "rationale": "..."}}, "stakes": {{"rating": 1-5, \
"rationale": "..."}}, "claims": [{{"text": "...", "supported": true, "source": "ask|inputs|none"}}], \
"kind": "{kinds}"}}"""


def _rating(reading, key):
    """A reading's 1-5 rating for `key`, or None when it's missing or off the scale."""
    block = reading.get(key)
    value = block.get("rating") if isinstance(block, dict) else None
    return value if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 5 else None


def run_judge(ctx, body, aspects, api_key):
    """One Haiku call rating content latitude and stakes, auditing claim support, and labelling
    the kind. Returns (result_dict, error) - result is None and error is set on any failure.
    A kind outside MESSAGE_KINDS comes back as None rather than failing the reading."""
    user = json.dumps({
        "channel": ctx.get("channel"), "ask": ctx.get("ask", ""),
        "inputs": (ctx.get("inputs") or "")[:INPUTS_CHAR_CAP], "draft": body,
    })
    system = JUDGE_SYSTEM.format(aspects=aspects or "", kinds="|".join(MESSAGE_KINDS))
    parsed, error = _call_model(system, user, api_key, 2048, temperature=JUDGE_TEMPERATURE)
    if error:
        return None, error
    if not (all(_rating(parsed, k) for k in ("content_latitude", "stakes"))
            and isinstance(parsed.get("claims"), list)):
        return None, "judge response missing expected fields"
    parsed["claims"] = [c for c in parsed["claims"] if isinstance(c, dict)]
    kind = str(parsed.get("kind") or "").strip().lower()
    parsed["kind"] = kind if kind in MESSAGE_KINDS else None
    return parsed, None


def run_judges(ctx, body, aspects, api_key, judge=None):
    """JUDGE_RUNS independent judge readings, made in parallel. Returns (readings, errors):
    the readings that succeeded in run order, and each distinct error the failed runs hit.
    `judge` is the one-reading call, `run_judge` unless a caller scores another artifact."""
    judge = judge or run_judge
    with ThreadPoolExecutor(max_workers=JUDGE_RUNS) as pool:
        results = list(pool.map(lambda _: judge(ctx, body, aspects, api_key), range(JUDGE_RUNS)))
    readings = [r for r, _ in results if r]
    errors = list(dict.fromkeys(e for _, e in results if e))
    return readings, errors


LABEL_SYSTEM = """You compare a draft message with the version Russell actually sent, and \
label every change he made. Use only these labels:
- factual-correction: a corrected fact, name, link, date, number, or detail, or a decision \
the draft made on his behalf that he changed.
- tone-voice: phrasing, filler, warmth, or altitude changed while the sentence structure \
stayed intact.
- structural-rewrite: sentences reordered, reshaped, merged, split, or cut.
Ignore pure whitespace and formatting.
A bracketed slot in the draft is Russell's to fill: what he put there, and the punctuation \
just before it, is no change.

Mark each change material or cosmetic. A change is material when it alters what the message \
says or asks: a fact, a commitment, a request, a decision, who or what it names, or a point \
added or removed. It is cosmetic when the message still says and asks the same thing, only \
worded differently.

Respond with ONLY this JSON, no other text:
{"changes": [{"label": "...", "material": true, "summary": "one short phrase naming what changed"}]}"""


def label_edits(draft_text, sent_text, api_key):
    """One Haiku call labelling each draft-to-sent change. Returns (labels, changes, material,
    error): labels are the distinct labels in first-seen order, and material is True when any
    change alters what the message says or asks, False when every change is cosmetic, and None,
    with the error set, when the call failed, a change came back malformed or unmarked, or the
    reply lists no changes for copies further apart than the sent-as-is distance.
    A reply listing no changes for copies within it is cosmetic: an outcome's recorded distance
    can come from text the two copies only render differently.
    A reply lists every change, so its token cap and timeout leave room for a long rewrite."""
    sent_as_is_max = {**DEFAULT_WEIGHTS["thresholds"], **_load_weights().get("thresholds", {})}["sent_as_is_max_distance"]
    user = json.dumps({"draft": draft_text, "sent": sent_text})
    parsed, error = _call_model(LABEL_SYSTEM, user, api_key, 4096, timeout=90)
    if error:
        return [], [], None, error
    raw = parsed.get("changes")
    if not isinstance(raw, list) or not all(isinstance(c, dict) for c in raw):
        return [], [], None, "labeller returned no well-formed change list"
    if not raw and _edit_distance(draft_text, sent_text) > sent_as_is_max:
        return [], [], None, "labeller listed no changes for copies that differ"
    changes = [c for c in raw if c.get("label") in EDIT_LABELS]
    labels = []
    for c in changes:
        if c["label"] not in labels:
            labels.append(c["label"])
    if any(not isinstance(c.get("material"), bool) for c in raw):
        return labels, changes, None, "labeller left a change unmarked material or cosmetic"
    return labels, changes, any(c["material"] for c in raw), None


def _judge_log_shape(judge):
    """The first judge reading's rationales and claim list, for the learning brief to show."""
    if not judge:
        return None
    return {
        "model": JUDGE_MODEL,
        "rationales": {
            "content_latitude": (judge.get("content_latitude") or {}).get("rationale"),
            "stakes": (judge.get("stakes") or {}).get("rationale"),
        },
        "claims": judge.get("claims") or [],
    }


# --- scoring ---

def _claim_counts(reading):
    claims = reading.get("claims") or []
    return len(claims), sum(1 for c in claims if c.get("supported") is not True)


def _kind_majority(readings):
    """The kind most readings agree on, and how many agree. The earliest reading's label wins
    a tie, so three different labels keep the first with an agreement of 1."""
    labels = [r.get("kind") for r in readings if r.get("kind")]
    if not labels:
        return {"label": None, "agreement": 0}
    counts = Counter(labels)
    top = max(counts.values())
    label = next(lbl for lbl in labels if counts[lbl] == top)
    return {"label": label, "agreement": top}


def voice(channel, account):
    """The voice a draft speaks in, read from the mailbox or workspace it's staged in: "personal"
    for Russell's own life (family, friends, his job search), "isc" for Russell as InnerSource
    Commons Executive Director, None for neither.
    The ISC Gmail mailbox (gmail.js's default account) and the Slack workspace speak for ISC.
    His personal Outlook and a named Gmail mailbox (GMAIL_NAMED_ACCOUNTS) speak personally.
    Work Outlook and Teams speak in neither voice."""
    if channel == "outlook-personal":
        return "personal"
    if channel == "gmail":
        return "personal" if account in GMAIL_NAMED_ACCOUNTS else "isc"
    if channel == "slack":
        return "isc"
    return None


def has_placeholder(body):
    """True when the draft still holds a slot left for Russell to fill (PLACEHOLDER_RE)."""
    return bool(PLACEHOLDER_RE.search(body or ""))


_STRAIGHT_QUOTES = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"'})


def only_slots_filled(draft_text, sent_text):
    """True when the sent text differs from the draft only where the draft left a slot: whatever
    stands there, however long or nothing at all, is the fill, the punctuation leading into it
    included. Spacing, line breaks, and curly quotes are ignored."""
    def flat(text):
        return " ".join((text or "").translate(_STRAIGHT_QUOTES).split())

    parts = [part.strip() for part in PLACEHOLDER_RE.split(flat(draft_text))]
    parts[:-1] = [part.rstrip(" .,;:!?-\u2013\u2014\u2026") for part in parts[:-1]]
    return re.fullmatch(".*?".join(map(re.escape, parts)), flat(sent_text)) is not None


def left_a_slot(scored):
    """True when the scored draft held a slot for Russell to fill, which keeps it out of send
    confidence. A row logged without the reading takes it from its draft snapshot."""
    attributes = scored.get("attributes") or {}
    if "placeholder" in attributes:
        return attributes["placeholder"] is True
    if scored.get("message_type") == REACTION:
        return False
    try:
        with open(os.path.join(drafts_dir(), f"{scored['draft_id']}.txt"), "r", encoding="utf-8") as fh:
            return has_placeholder(fh.read())
    except OSError:
        return False


def measure_attributes(body, ctx, readings):
    """Every attribute's raw value at scoring time, the raw inputs a model fit reads.
    Judged attributes keep one value per judge reading so their noise can be measured; they
    are None when no reading succeeded. Latitude and both claim counts are also None when the
    judge had no ask or inputs to measure against. Plain-code attributes are exact.
    A reaction has no readings and no words: its kind is the stager's "reaction" and its word
    count and placeholder are None, so it never reads as a very short written draft."""
    reaction = ctx.get("message_type") == REACTION
    exchange = ctx.get("exchange") or {}
    grounded = bool(ctx.get("ask") or ctx.get("inputs"))
    sent_count = ctx.get("sent_count")
    coverage = ctx.get("rule_coverage")
    coverage = coverage if isinstance(coverage, int) and 1 <= coverage <= 5 else None
    counts = [_claim_counts(r) for r in readings] if readings and grounded else None
    if reaction:
        kind = {"label": REACTION, "agreement": None, "source": "stager"}
    else:
        kind = _kind_majority(readings) if readings else None
    return {
        "claims_total": [t for t, _ in counts] if counts else None,
        "claims_unsupported": [u for _, u in counts] if counts else None,
        "content_latitude": [_rating(r, "content_latitude") for r in readings] if readings and grounded else None,
        "stakes": [_rating(r, "stakes") for r in readings] if readings else None,
        "kind": kind,
        "turn_count": ctx.get("turns_before_draft"),
        "familiarity": sent_count,
        "familiarity_missing": sent_count is None,
        "rule_coverage": coverage,
        "rule_coverage_missing": coverage is None,
        "word_count": None if reaction else len(_plain_text(body).split()),
        "placeholder": None if reaction else has_placeholder(body),
        "voice": voice(ctx.get("channel"), ctx.get("account")),
        "channel": CHANNEL_CLASSES.get(ctx.get("channel"), "other") if ctx.get("channel") else None,
        "kept_similarity": exchange.get("kept_similarity"),
        "minutes_since_spoke": exchange.get("minutes_since_spoke"),
        "approval": exchange.get("approval"),
    }


def score_draft(body, ctx, *, weights, aspects, api_key):
    """Pure scoring: returns {"score", "factors", "features", "attributes", "judge", "errors"}.
    No I/O besides the judge calls.

    `attributes` holds the raw values (see measure_attributes). `score`, `factors`, and
    `features` are the weighted composite under weights.json, each judged value the low median
    of its readings, so it is always one of the readings the judge gave.

    A draft holding a slot for Russell to fill can't go out as written, so no judge runs on it:
    `score` is None and `factors` is empty."""
    if ctx.get("message_type") != REACTION and has_placeholder(body):
        coverage = ctx.get("rule_coverage")
        return {"score": None, "factors": {},
                "features": {"rule_coverage_rating": coverage} if coverage is not None else {},
                "attributes": measure_attributes(body, ctx, []), "judge": None, "errors": []}

    errors = []
    features = {}
    factors = {}

    sent_count = ctx.get("sent_count")
    features["sent_count"] = sent_count
    if sent_count is None:
        factors["familiarity"] = None
    else:
        n = min(sent_count, 20)
        factors["familiarity"] = round(100 * math.log2(1 + n) / math.log2(21))

    coverage = ctx.get("rule_coverage")
    if isinstance(coverage, int) and 1 <= coverage <= 5:
        factors["rule_coverage"] = round(100 * (coverage - 1) / 4)
        features["rule_coverage_rating"] = coverage
    else:
        factors["rule_coverage"] = None

    if ctx.get("message_type") == REACTION:
        readings, judge_errors = [], []
    else:
        readings, judge_errors = run_judges(ctx, body, aspects, api_key)
    errors.extend(judge_errors)
    attributes = measure_attributes(body, ctx, readings)

    if readings:
        rating_s = statistics.median_low(attributes["stakes"])
        factors["stakes"] = round(100 * (5 - rating_s) / 4)
        features["stakes_rating"] = rating_s

    # With no ask and no inputs (the transcript was unreadable), the judge has nothing to
    # measure latitude against and every claim would read as unsupported; those two factors
    # stay null and the composite re-weights over the rest.
    if attributes["content_latitude"]:
        rating_c = statistics.median_low(attributes["content_latitude"])
        turns = ctx.get("turns_before_draft") or 0
        penalty = min(20, 5 * turns)
        factors["content_latitude"] = max(0, round(100 * (5 - rating_c) / 4) - penalty)
        features["latitude_rating"] = rating_c
        features["latitude_turn_penalty"] = penalty

        # The claim counts logged with the factor come from the reading whose supported share
        # the factor uses, so the three always agree.
        shares = [(1 if t == 0 else (t - u) / t, t, u)
                  for t, u in zip(attributes["claims_total"], attributes["claims_unsupported"])]
        share, total, unsupported = statistics.median_low(shares)
        factors["fact_support"] = round(100 * share)
        features["claims_total"] = total
        features["claims_unsupported"] = unsupported
    else:
        factors.setdefault("stakes", None)
        factors["content_latitude"] = None
        factors["fact_support"] = None

    w = (weights or {}).get("weights", {})
    available = {f: s for f, s in factors.items() if s is not None}
    if available:
        total_w = sum(w.get(f, 0) for f in available)
        score = round(sum(w.get(f, 0) * s for f, s in available.items()) / total_w) if total_w else None
    else:
        score = None

    return {"score": score, "factors": factors, "features": features, "attributes": attributes,
            "judge": readings[0] if readings else None, "errors": errors}


# --- the log ---

def _append_event(event, path=None):
    """Append one event to this machine's log, or to `path` for another artifact's log."""
    os.makedirs(data_dir(), exist_ok=True)
    with open(path or log_path(), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(event) + "\n")


def _iter_log_files(pattern="log-*.jsonl"):
    d = data_dir()
    if not os.path.isdir(d):
        return []
    return sorted(glob.glob(os.path.join(d, pattern)))


# The message logs and every other artifact's.
EVERY_LOG = "*log-*.jsonl"


def load_events(pattern="log-*.jsonl"):
    """Every event in the logs matching `pattern`, the message logs unless a caller reads
    another artifact's."""
    events = []
    for path in _iter_log_files(pattern):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        events.append(json.loads(line))
                    except Exception:
                        continue
        except Exception:
            continue
    return events


def _normalize_factors(factors):
    out = {}
    for name, value in (factors or {}).items():
        if name in DROPPED_FACTORS:
            continue
        out[LEGACY_FACTOR_NAMES.get(name, name)] = value
    return out


def fold_drafts(events=None):
    """{draft_id: {"scored": event, "outcome": event_or_None, "seen": bool, "unsettled": event_or_None}}, each
    draft's scored event folded with its newest outcome event, its factors under their current names, the
    attributes a `measured` event added later, whether
    Russell has seen it listed as sent without him (`record_seen`), and the start of a `release`
    that no outcome followed, so the draft may have gone out. An id is read without the
    whitespace around it, since a seen mark's id can carry a trailing carriage return."""
    events = events if events is not None else load_events()
    drafts, measured = {}, []
    for e in events:
        did = (e.get("draft_id") or "").strip()
        kind = e.get("event")
        if kind == "measured":
            measured.append((did, e))
        if not did or kind not in ("scored", "outcome", "seen", "release"):
            continue
        d = drafts.setdefault(did, {"scored": None, "outcome": None, "seen": False, "unsettled": None})
        if kind == "seen":
            d["seen"] = True
        elif kind == "release":
            d["unsettled"] = e
        elif kind == "scored":
            d["scored"] = {**e, "factors": _normalize_factors(e.get("factors"))}
        elif d["outcome"] is None or e.get("ts", "") >= d["outcome"].get("ts", ""):
            d["outcome"] = e
    # By time, since each machine's log is read whole and a later measure replaces an earlier one.
    for did, e in sorted(measured, key=lambda m: _parse_ts(m[1].get("ts")) or EPOCH):
        if did in drafts and drafts[did]["scored"]:
            scored = drafts[did]["scored"]
            scored["attributes"] = {**(scored.get("attributes") or {}), **e["attributes"]}
    for d in drafts.values():
        if d["outcome"]:
            d["unsettled"] = None
    _backfill_feedback(drafts)
    return drafts


def _backfill_feedback(drafts):
    """Give a superseded outcome logged before restages recorded `feedback` the reading the model
    module derives from the draft that replaced it."""
    import send_confidence_model as scm
    rows = [{**d["scored"], "outcome": d["outcome"]} for d in drafts.values() if d["scored"]]
    for draft_id, outcome in scm.backfill_feedback(rows).items():
        drafts[draft_id]["outcome"] = outcome


def _plain_text(text):
    """Strip HTML markup from a staged body, so a Gmail draft staged as `<p>...</p>` compares
    equal to the plain text the sent item reads back as. Slack's `<url|label>` link, `<@U123>`
    mention, `<#C123>` channel, `<!subteam^S123>` usergroup, and `<!date^...|text>` tokens become
    the `label`, `@Name`, `#name`, `@handle`, and `text` a Slack read-back (`slack.js --show`)
    shows, so the markup strip keeps their words, and a Slack emoji shortcode becomes the emoji a
    person sees (`_emoji_characters`). A token Slack can't resolve reads differently
    here than in `--show`; both sides of a comparison pass through this function, so they still match.
    Curly quotes come out straight, since an app curls them as Russell's draft goes out, which is no
    edit of his."""
    text = re.sub(r"<(?:https?|mailto):[^|>]*\|([^>]+)>", r"\1", text or "")
    text = re.sub(r"<@([UW][A-Z0-9]+)(?:\|[^>]*)?>", lambda m: "@" + _slack_display_name(m.group(1)), text)
    text = re.sub(r"<#([CG][A-Z0-9]+)(?:\|([^>]*))?>",
                  lambda m: _slack_chip_name(m.group(1), m.group(2), "#"), text)
    text = re.sub(r"<!subteam\^(S[A-Z0-9]+)(?:\|([^>]*))?>",
                  lambda m: _slack_chip_name(m.group(1), m.group(2), "@"), text)
    text = re.sub(r"<!(here|channel|everyone)(?:\|[^>]*)?>", r"@\1", text)
    text = re.sub(r"<!date\^[^|>]*\|([^>]*)>", r"\1", text)
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    return _emoji_characters(html.unescape(text)).translate(_STRAIGHT_QUOTES).strip()


@functools.lru_cache(maxsize=None)
def _emoji_table():
    """Slack's emoji names, from `slack_emoji.json`: a copy of iamcal/emoji-data (the file's
    `source` names the commit), the dataset Slack's own names come from. Refresh it by rebuilding
    the file from a newer commit's `emoji.json`: under `emoji`, each entry's `short_name` to its
    `unified` code points; under `aliases`, every other name in its `short_names` to that
    `short_name`; and under `toned`, `short_name::skin-tone-N` to the code points of each
    single-tone `skin_variations` entry that isn't the base followed by the tone modifier, such
    as a ZWJ sequence with the tone inside it. Returns (name -> character, alias -> name)."""
    with open(EMOJI_PATH, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    chars = {name: "".join(chr(int(cp, 16)) for cp in code.split("-"))
             for name, code in {**data["emoji"], **data["toned"]}.items()}
    return chars, data["aliases"]


def emoji_character(name):
    """The emoji character for a Slack emoji name (alias or not, colons optional, a
    `::skin-tone-N` suffix allowed when the toned emoji has its own sequence), or None for a
    custom workspace emoji, which has no character."""
    chars, aliases = _emoji_table()
    base, _, tone = (name or "").strip().strip(":").partition("::")
    return chars.get(aliases.get(base, base) + (f"::{tone}" if tone else ""))


def _emoji_characters(text):
    """Every Slack emoji shortcode as the emoji a person sees, since Slack reads a sent message
    back with shortcodes where the staged draft held the character: `:pray:` reads 🙏, both
    `:thumbsup:` and its alias `:+1:` read 👍, `:+1::skin-tone-2:` reads 👍🏻 (the tone is an
    emoji of its own), and `:technologist::skin-tone-2:` reads 🧑🏻‍💻. U+FE0F is dropped, so ❤️ and
    ❤ read alike. A custom emoji (`:isc:`) and any other `:word:` stay as written."""
    text = re.sub(r":([a-z0-9_+'-]+::skin-tone-[2-6]):", lambda m: emoji_character(m[1]) or m[0], text)
    text = re.sub(r":([a-z0-9_+'-]+):", lambda m: emoji_character(m[1]) or m[0], text)
    return text.replace("️", "")


# Channels whose drafts are rich text: staged as Markdown, sent as HTML.
EMAIL_CHANNELS = {"gmail", "outlook-personal", "outlook-work"}


def _read_draft_text(draft_id):
    with open(os.path.join(drafts_dir(), f"{draft_id}.txt"), "r", encoding="utf-8") as fh:
        return _plain_text(fh.read())


def _supersede_pending(thread_ref, recipient, session_id, turns_before_draft):
    """Mark every pending draft for the same conversation superseded, recording whether Russell's
    feedback drove the restage. A direct send (a Slack `--send`) went out as written, so it is
    never an earlier version of a later draft, and a reaction answers alongside a written reply
    rather than being an earlier version of one."""
    if not thread_ref and not recipient:
        return
    import send_confidence_model as scm
    ts = datetime.datetime.now().astimezone().isoformat()
    for draft_id, d in fold_drafts().items():
        scored = d["scored"]
        if (not scored or d["outcome"] is not None or scored.get("stage_kind") == "send"
                or scored.get("message_type") == REACTION):
            continue
        if scm.same_conversation(scored, thread_ref, recipient):
            event = _superseded_event(draft_id, ts)
            event["feedback"] = scm.restage_feedback(scored, session_id, turns_before_draft)
            _append_event(event)


def _superseded_event(draft_id, ts):
    return {
        "event": "outcome", "v": 1, "draft_id": draft_id, "ts": ts,
        "disposition": "superseded", "edit_distance": None, "edit_nature": [],
        "reason": None, "miscalibrated": False, "direction": None,
        "implicated": [], "under_factors": [], "learn_reasons": [],
    }


def model_path(message_type=None):
    """The live coefficient file the weekly refit (refit.py) writes: the pull requests' for message type CODE,
    else the messages'."""
    return os.path.join(data_dir(), "model", "pr-model.json" if message_type == CODE else "model.json")


def model_score(attributes, seed, message_type=None):
    """The draft's score under its message type's live coefficient file, or for one judged by its own record, under
    that record as every artifact's log has it now - see send_confidence_model.score - or
    None when no model has shipped yet. A record's verdict needs no pull request model, so it reads the messages'
    file whatever the type. A failure comes back as {"error": ...}, never raised."""
    import send_confidence_model as scm
    path = model_path(None if scm.record_name(attributes) else message_type)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            model = json.load(fh)
    except FileNotFoundError:
        return None
    except Exception as e:
        return {"error": f"model file unreadable: {e}"}
    if not isinstance(model, dict):
        return {"error": "model file is not a JSON object"}
    try:
        if scm.record_name(attributes):
            model["records"] = scm.records(scm.record_rows(fold_drafts(load_events(EVERY_LOG))))
        return scm.score(attributes, model, seed=seed)
    except Exception as e:
        return {"version": model.get("version"), "error": f"model scoring failed: {e}"}


def score_and_log(body, sha256, ctx):
    """Load weights.json and uncertainty-aspects.md; call score_draft; score the attributes
    with `model_score`; snapshot the body to drafts/<draft_id>.txt; append a
    superseded outcome for any earlier pending draft in the same conversation; append the
    scored event; return the draft_id. A draft with a slot left to fill gets no model score."""
    weights = _load_weights()
    aspects, aspects_sha = _load_aspects()
    api_key = _anthropic_api_key()

    result = score_draft(body, ctx, weights=weights, aspects=aspects, api_key=api_key)
    model = None if result["attributes"]["placeholder"] else model_score(result["attributes"], seed=sha256)

    ts = datetime.datetime.now().astimezone()
    draft_id = f"d-{sha256[:12]}-{ts.strftime('%Y%m%d%H%M%S')}"

    os.makedirs(drafts_dir(), exist_ok=True)
    with open(os.path.join(drafts_dir(), f"{draft_id}.txt"), "w", encoding="utf-8") as fh:
        fh.write(body)

    if ctx.get("stage_kind") != "send" and ctx.get("message_type") != REACTION:
        _supersede_pending(ctx.get("thread_ref"), ctx.get("recipient"),
                           ctx.get("session_id"), ctx.get("turns_before_draft"))

    event = {
        "event": "scored", "v": 6, "draft_id": draft_id,
        "ts": ts.isoformat(), "machine": socket.gethostname(), "sha256": sha256,
        "source": "gate", "stage_kind": ctx.get("stage_kind"),
        "session_id": ctx.get("session_id"),
        "channel": ctx.get("channel"), "account": ctx.get("account"),
        "recipient": ctx.get("recipient"), "thread_ref": ctx.get("thread_ref"),
        "iid": ctx.get("iid"), "session_kind": ctx.get("session_kind"),
        "turns_before_draft": ctx.get("turns_before_draft"),
        "score": result["score"], "weights_version": weights.get("version"),
        "aspects_sha": aspects_sha, "judge_model": JUDGE_MODEL,
        "factors": result["factors"], "features": result["features"],
        "attributes": result["attributes"], "model": model,
        "judge": _judge_log_shape(result["judge"]),
        "uncertain_spots": ctx.get("uncertain_spots"),
        "message_type": ctx.get("message_type") or "words",
        "errors": result["errors"],
    }
    if ctx.get("reaction"):
        event["reaction"] = ctx["reaction"]
    _append_event(event)
    return draft_id


# --- scoring at stage time ---

STALE_JOB_SECONDS = 3600
ASK_CHAR_CAP = 6000

_TAG_BLOCK = re.compile(
    r"<(system-reminder|task-notification|command-[a-z-]+|local-command-[a-z-]+)>[\s\S]*?</\1>")
SLASH_RE = re.compile(r"<command-(?:name|args)>([\s\S]*?)</command-(?:name|args)>")
# Slash commands that tend the session and ask it for nothing.
HOUSEKEEPING_RE = re.compile(
    r"^/(clear|compact|config|effort|fast|login|logout|mcp|model|plugin|reload-plugins|status|usage)\b")
# The launcher's own words in a prompt it types into a live session, which Claude Code records as typed
# by a person (session-mgr's bg_session.py, `prompt_seed` and `brief_seed`).
LAUNCHER_RE = re.compile(r"Your task instructions are in '|^Resume from the handoff at ")


def _block_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content
                         if isinstance(b, dict) and b.get("type") == "text")
    return ""


def _transcript_lines(path, upto):
    """The transcript's lines as bytes, split on newlines only (a JSONL record can hold a raw
    U+2028), streamed, and stopping at the first line that runs past `upto` bytes."""
    read = 0
    with open(path, "rb") as fh:
        for raw in fh:
            read += len(raw)
            if upto is not None and read > upto:
                return
            yield raw


def transcript_context(path, upto=None, before=None):
    """The ask, the inputs, and the turn count, read from the session transcript the hook
    payload points at. The ask is what Russell (or a background session's seed) typed: every
    human message, harness-injected tags stripped, its most recent part kept. The inputs are
    the tool results the session saw, most recent kept. turns_before_draft counts the human
    messages after the first. `upto` reads only the transcript's first `upto` bytes, its size
    when the draft was staged, and `before` only what came before that moment. Returns all-None fields when the transcript can't be read."""
    out = {"ask": None, "inputs": None, "turns_before_draft": None, "session_kind": None}
    if not path or not os.path.isfile(path):
        return out
    asks, inputs = [], []
    for line in _transcript_lines(path, upto):
        try:
            e = json.loads(line.decode("utf-8", errors="replace"))
        except Exception:
            continue
        if before and (_parse_ts(e.get("timestamp")) or EPOCH) > before:
            break
        if e.get("sessionKind") and not out["session_kind"]:
            out["session_kind"] = "background" if e["sessionKind"] == "bg" else e["sessionKind"]
        if e.get("type") != "user" or e.get("isMeta") or e.get("isSidechain") or e.get("isCompactSummary"):
            continue
        content = (e.get("message") or {}).get("content")
        if isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
            for b in content:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    text = _block_text(b.get("content"))
                    if text.strip():
                        inputs.append(text.strip())
            continue
        text = _TAG_BLOCK.sub("", _block_text(content)).strip()
        if text:
            asks.append(text)
    if asks:
        out["ask"] = "\n\n".join(asks)[-ASK_CHAR_CAP:]
        out["turns_before_draft"] = len(asks) - 1
    if inputs:
        out["inputs"] = "\n\n".join(inputs)[-INPUTS_CHAR_CAP:]
    return out


def session_transcripts(session_id="*"):
    """The transcript files of one session, or of every session, in every account's projects folder, under this
    computer's home and under each home in SEND_CONFIDENCE_HOMES (`os.pathsep` between them), where the caller
    keeps copies of other computers' transcripts."""
    copied = os.environ.get("SEND_CONFIDENCE_HOMES", "").split(os.pathsep)
    return [path for home in [os.path.expanduser("~"), *filter(None, copied)]
            for path in glob.glob(os.path.join(glob.escape(home), ".claude*", "projects", "*", f"{session_id}.jsonl"))]


EPOCH = datetime.datetime.fromtimestamp(0, datetime.timezone.utc)


def shown_in_transcript(path):
    """(time, words) for each reply and each question dialog the session showed Russell in the transcript at
    `path`."""
    for line in _transcript_lines(path, None):
        if b'"assistant"' not in line:
            continue
        try:
            e = json.loads(line.decode("utf-8", errors="replace"))
        except ValueError:
            continue
        at = _parse_ts(e.get("timestamp"))
        if e.get("type") != "assistant" or e.get("isSidechain") or not at:
            continue
        for block in (e.get("message") or {}).get("content") or []:
            if not isinstance(block, dict):
                continue
            if block.get("name") == "AskUserQuestion":
                yield at, re.sub(r"\\[nrt]", "\n", json.dumps(block.get("input"), ensure_ascii=False))
            elif block.get("type") == "text" and (block.get("text") or "").strip():
                yield at, block["text"].strip()


def said_in_transcript(path, after):
    """(time, words) for each message Russell typed into the transcript at `path` after `after`,
    and each answer he gave to a question dialog. A message typed while the session works is an
    attachment record, the rest are user records; an answer is the dialog's tool result."""
    for line in _transcript_lines(path, None):
        if b'"human"' not in line and b'"answers"' not in line:
            continue
        try:
            e = json.loads(line.decode("utf-8", errors="replace"))
        except ValueError:
            continue
        if e.get("isSidechain"):
            continue
        queued, result = e.get("attachment") or {}, e.get("toolUseResult")
        if (e.get("type") == "user" and isinstance(result, dict)
                and isinstance(result.get("answers"), dict)):
            notes = [n.get("notes") or "" for n in (result.get("annotations") or {}).values()]
            text = "\n".join([str(a) for a in result["answers"].values()] + notes).strip()
        else:
            if queued.get("type") == "queued_command":
                origin, content = queued.get("origin"), queued.get("prompt")
            elif e.get("type") == "user" and not e.get("isMeta"):
                origin, content = e.get("origin"), (e.get("message") or {}).get("content")
            else:
                continue
            if (origin or {}).get("kind") != "human":
                continue
            raw = _block_text(content)
            # A typed slash command is all tags, so its name and arguments are its words.
            text = _TAG_BLOCK.sub("", raw).strip() or " ".join(SLASH_RE.findall(raw)).strip()
            if LAUNCHER_RE.search(text) or HOUSEKEEPING_RE.search(text):
                continue
        at = _parse_ts(e.get("timestamp"))
        if text and at and at > after:
            yield at, text


def conversation(session_id):
    """[(time, who, words)], oldest first: what the session showed Russell and what he said to it, `who` being
    SESSION or RUSSELL. Empty when the session's transcript is gone."""
    said = []
    for path in session_transcripts(session_id):
        said += [(at, "SESSION", text) for at, text in shown_in_transcript(path)]
        said += [(at, "RUSSELL", text) for at, text in said_in_transcript(path, EPOCH)]
    return sorted(said, key=lambda s: s[0])


def conversation_text(said):
    """A conversation as a judge reads it. A session's replies are what runs long, so each keeps only its end,
    where the question or the result is; every other entry is whole."""
    return "\n\n".join(f"{who}: {text[-1500:] if who == 'SESSION' else text}" for _, who, text in said)


def prior_session_count(recipient, session_id, events=None):
    """Familiarity: how many other sessions have staged a draft to this exact recipient. A
    session counts once however many revisions it staged. None when the stage named no
    recipient (a reply carries its thread, not its addressee) or the recipient is Russell."""
    if not recipient or recipient == "self":
        return None
    events = events if events is not None else load_events()
    sessions = {e.get("session_id") for e in events
                if e.get("event") == "staged" and e.get("recipient") == recipient
                and e.get("session_id") and e.get("session_id") != session_id}
    return len(sessions)


def pending_dir():
    return os.path.join(data_dir(), "pending")


def has_scored(sha256):
    return any(e.get("event") == "scored" and e.get("sha256") == sha256 for e in load_events())


def scoring_body(text, body_format):
    """The message text to score. A work-Outlook stage hashes its whole JSON payload, so the
    body (or a reply's comment) is pulled out of it and stripped of markup."""
    if body_format == "outlook-json":
        try:
            spec = json.loads(text)
            return _plain_text(spec.get("body") or spec.get("comment") or "")
        except Exception:
            return text
    return text


def _spawn_detached(args):
    """Start `args` through session-mgr's `spawn_background`, so it outlives the hook that
    launched it, opens no window, and holds no session's worktree open as its working directory."""
    path = _client_script("session-mgr", "background_process.py", skill="resume-sessions")
    if not path:
        raise RuntimeError("session-mgr's background_process.py not found")
    spec = importlib.util.spec_from_file_location("background_process", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.spawn_background(args, cwd=os.path.expanduser("~"))


def _claim_job(path, job):
    """Write the job file only if no live job holds that hash, so two quick stages of the
    same draft launch one scorer. A job left behind by a crashed scorer goes stale after an
    hour and is taken over."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        fh = open(path, "x", encoding="utf-8")
    except FileExistsError:
        try:
            if time.time() - os.path.getmtime(path) < STALE_JOB_SECONDS:
                return False
        except OSError:
            return False
        fh = open(path, "w", encoding="utf-8")
    with fh:
        json.dump(job, fh)
    return True


def _append_staged(sha256, meta):
    _append_event({
        "event": "staged", "v": 1, "ts": datetime.datetime.now().astimezone().isoformat(),
        "machine": socket.gethostname(),
        "sha256": sha256, "channel": meta.get("channel"), "account": meta.get("account"),
        "recipient": meta.get("recipient"), "thread_ref": meta.get("thread_ref"),
        "stage_kind": meta.get("stage_kind"), "script": meta.get("script"),
        "verb": meta.get("verb"), "session_id": meta.get("session_id"),
        "session_kind": meta.get("session_kind"),
    })


def record_stage(text, sha256, meta, wait=False):
    """The stage gate's call for every stage it lets through: append a `staged` event, and
    when that hash has no `scored` row yet, queue a detached scorer. Returns the job path
    when a scorer launched, else None. `wait` scores in this process instead, for a caller
    that records the outcome right after (a script that sends from inside itself)."""
    _append_staged(sha256, meta)
    if has_scored(sha256):
        return None
    ctx = {
        "channel": meta.get("channel"), "account": meta.get("account"),
        "recipient": meta.get("recipient"), "thread_ref": meta.get("thread_ref"),
        "iid": None, "session_kind": meta.get("session_kind"),
        "session_id": meta.get("session_id"), "stage_kind": meta.get("stage_kind"),
        "rule_coverage": meta.get("rule_coverage"), "uncertain_spots": meta.get("uncertain_spots"),
        "ask": meta.get("ask"), "inputs": (meta.get("inputs") or "")[-INPUTS_CHAR_CAP:] or None,
    }
    job = {"sha256": sha256, "body": scoring_body(text, meta.get("body_format")), "ctx": ctx,
           "staged_at": datetime.datetime.now().astimezone().isoformat(),
           "transcript_path": meta.get("transcript_path")}
    path = os.path.join(pending_dir(), f"{sha256}.json")
    if not _claim_job(path, job):
        return None
    if wait:
        cmd_auto_score(path)
    else:
        _spawn_detached([sys.executable, os.path.abspath(__file__), "auto-score", path])
    return path


def cmd_auto_score(job_path):
    """The detached scorer: fill in the context the stage command couldn't carry (module
    docstring), with the exchange read as of the stage, score the queued draft unless a row for its hash landed in the meantime, then remove the job.
    Always exits 0 - nobody is waiting on it."""
    try:
        with open(job_path, "r", encoding="utf-8") as fh:
            job = json.load(fh)
        delay = os.environ.get("SEND_CONFIDENCE_AUTO_DELAY")
        if delay:
            time.sleep(float(delay))
        if not has_scored(job["sha256"]):
            ctx = dict(job["ctx"])
            if not (ctx.get("ask") or ctx.get("inputs")):
                try:
                    found = transcript_context(job.get("transcript_path"))
                except Exception:
                    found = {}
                ctx["ask"] = found.get("ask")
                ctx["inputs"] = found.get("inputs")
                ctx["turns_before_draft"] = found.get("turns_before_draft")
                ctx["session_kind"] = found.get("session_kind") or ctx.get("session_kind")
            ctx["sent_count"] = prior_session_count(ctx.get("recipient"), ctx.get("session_id"))
            try:
                import exchange
                ctx["exchange"] = exchange.measure_staged(job["body"], ctx, job.get("transcript_path"),
                                                          _parse_ts(job["staged_at"]))
            except Exception:
                pass
            score_and_log(job["body"], job["sha256"], ctx)
    except Exception:
        pass
    finally:
        try:
            os.remove(job_path)
        except OSError:
            pass
    return 0


# --- reactions ---
#
# A proposed reaction is a draft like any written one: it is staged and scored, and Russell's
# approve or discard is its outcome. The stager is the script that proposes it (the drainer's
# reaction.py), since a reaction has no body file for the stage gate to see and no prose for
# a writing review. Scoring runs no judge, so it finishes in-process and the proposer gets the
# auto-send verdict back at once.

def reaction_text(emoji, on):
    """A reaction draft's snapshot and hashed text: the emoji and the message it goes on, so a
    different emoji or a different message is a different draft."""
    return f":{emoji.strip().strip(':')}: on {on}"


def stage_reaction(emoji, channel, target, *, on, recipient, familiar_by=None, thread_ref=None,
                   session_id=None, session_kind=None):
    """Stage and score a proposed reaction; returns its scored event, whose `model` block
    carries the auto-send verdict. `target` is what the proposer needs to add the reaction later,
    logged with the emoji as the event's `reaction`; `on` names the message in the snapshot.
    Familiarity is the highest count among the `familiar_by` recipients, `recipient` alone by default.
    A still-pending row for the same emoji on the same message is returned with a fresh verdict, so
    proposing it twice stages it once."""
    emoji = emoji.strip().strip(":")
    text = reaction_text(emoji, on)
    sha256 = hashlib.sha256(text.encode("utf-8")).hexdigest()
    for d in fold_drafts().values():
        if d["scored"] and d["scored"].get("sha256") == sha256 and d["outcome"] is None:
            return {**d["scored"], "model": model_score(d["scored"]["attributes"], seed=sha256)}
    meta = {"channel": channel, "recipient": recipient, "thread_ref": thread_ref, "stage_kind": "draft",
            "script": "reaction.py", "verb": "propose", "session_id": session_id,
            "session_kind": session_kind}
    _append_staged(sha256, meta)
    counts = [prior_session_count(r, session_id) for r in ([recipient] if familiar_by is None else familiar_by)]
    ctx = {**meta, "account": None, "iid": None, "message_type": REACTION,
           "reaction": {"emoji": emoji, **target},
           "sent_count": max((c for c in counts if c is not None), default=None)}
    draft_id = score_and_log(text, sha256, ctx)
    return fold_drafts()[draft_id]["scored"]


# --- going out without Russell ---
#
# One path for every type of artifact. A type supplies a releaser, an object with:
#   why_changed(scored)   why the artifact must wait (it is no longer what was scored, or its type holds it), else None
#   send(scored)          sends it, raising when it can't tell that it went
#   take_back(scored)     takes back one that went, and says how that turned out
# The digest's auto_sent.py describes each type, and names the command that runs its undo.

def why_not(scored):
    """Why Russell decides on this scored artifact, or None when it may go out without him: it has a record, and
    its attributes, as they were scored, pass the auto-send test against the log as it stands."""
    import send_confidence_model as scm
    if not scm.record_name(scored["attributes"]):
        return "it matches no record in send_confidence_model.RECORDS"
    model = model_score(scored["attributes"], seed=scored.get("sha256")) or {"error": "no model has shipped"}
    if "error" in model:
        return f"its score failed: {model['error']}"
    if not model["auto_send"]:
        return f"the record '{model['record']}' is under the bar for it (floor {model['floor']:.2f} on {model['support']} past)"
    return None


def release(draft_id, releaser):
    """Send a scored artifact without Russell when `why_not` and the releaser both clear it, and log it as
    `auto-sent`. Returns None once it went, else why it waits for him. The start is logged before the send, so
    one that raised or whose run died may have gone out: it is never sent again, and it still reaches his
    digest."""
    d = fold_drafts(load_events(EVERY_LOG)).get(draft_id)
    if not d or not d["scored"]:
        return "it was never scored"
    if d["outcome"] or d["unsettled"]:
        return "it already has an outcome" if d["outcome"] else "an earlier run stopped partway, so it may have gone out"
    scored = d["scored"]
    reason = why_not(scored)
    if not reason:
        try:
            reason = releaser.why_changed(scored)
        except Exception as e:
            reason = f"whether it changed since it was scored could not be read ({type(e).__name__}: {e})"
    if reason:
        return reason
    _append_event({"event": "release", "draft_id": draft_id,
                   "ts": datetime.datetime.now().astimezone().isoformat()}, log_path(scored.get("message_type")))
    releaser.send(scored)
    if not fold_drafts(load_events(EVERY_LOG))[draft_id]["outcome"]:  # a send can log its own
        record_auto_sent(scored)
    return None


def record_auto_sent(scored):
    """Log that an artifact went out on the auto-send verdict; `send_confidence_model.record_rows` says when
    it counts. An undo records a discard, which the fold reads as the newer outcome."""
    event = {**_superseded_event(scored["draft_id"], datetime.datetime.now().astimezone().isoformat()),
             "v": 2, "disposition": "auto-sent"}
    _append_event(event, log_path(scored.get("message_type")))
    return event


def undo(draft_id, releaser):
    """Record Russell's no to an artifact as a discard, a miss on its record, then take it back. Returns what the
    releaser says about taking it back. His no comes first, so it counts even when that fails."""
    record_outcome(draft_id, None, discarded=True, edit_nature=[], reason="Russell took it back")
    return releaser.take_back(fold_drafts(load_events(EVERY_LOG))[draft_id]["scored"])


def record_seen(draft_ids):
    """Log that Russell has seen these sends, which went out without him, in a digest."""
    for draft_id in draft_ids:
        _append_event({"event": "seen", "draft_id": draft_id, "ts": datetime.datetime.now().astimezone().isoformat()})


def _edit_distance(draft_text, sent_text):
    a = " ".join((draft_text or "").split())
    b = " ".join((sent_text or "").split())
    ratio = difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()
    return round(1 - ratio, 4)


# --- the learning-session brief ---

_SLACK_ID = re.compile(r"^[UCDG][A-Z0-9]{6,}$")


@functools.lru_cache(maxsize=None)
def _slack_display_name(slack_id):
    """The person's or channel's name for a Slack id, from the slack client's read-only
    `--resolve-name`; the id itself when the client or the lookup is unavailable, so a title
    never waits on or fails because of Slack."""
    path = _client_script("slack", "slack.js")
    if not path:
        return slack_id
    try:
        r = subprocess.run(["node", path, f"--resolve-name={slack_id}"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=30)
    except (OSError, subprocess.SubprocessError):
        return slack_id
    name = (r.stdout or "").strip()
    return name if r.returncode == 0 and name else slack_id


def _slack_chip_name(slack_id, label, sigil):
    """A channel or usergroup token as `slack.js --show` prints it: the resolved name, which
    `--resolve-name` already prefixes with `sigil`, else the token's label under that sigil."""
    name = _slack_display_name(slack_id)
    if name.startswith(sigil):
        return name
    return sigil + label.lstrip(sigil) if label else ""


def _display_recipient(scored):
    """The recipient as a person reads it: a Slack id becomes a name, anything else (an email
    address, a name) is already readable and passes through."""
    recipient = scored.get("recipient")
    if recipient and scored.get("channel") == "slack" and _SLACK_ID.match(recipient):
        return _slack_display_name(recipient)
    return recipient


def _spawn_title(scored):
    who = f"{scored.get('channel') or 'message'} to {_display_recipient(scored) or 'unknown'}"
    return "Learn from send: " + who.replace('"', "'")


def _reason_lines(outcome_event, scored):
    lines = []
    reasons = outcome_event["learn_reasons"]
    if "voice" in reasons:
        lines.append("- **Voice edit:** Russell changed the wording, tone, or structure, so a rule may "
                     "have left that choice unsettled.")
    return lines


def redline(draft_text, sent_text):
    """One merged text: words Russell removed struck through, words he added in bold italics."""
    a, b = re.findall(r"\S+|\s+", draft_text), re.findall(r"\S+|\s+", sent_text)
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            out.append("".join(a[i1:i2]))
            continue
        for tokens, mark in ((a[i1:i2], "~~"), (b[j1:j2], "***")):
            text = "".join(tokens)
            if text.strip():
                lead = text[:len(text) - len(text.lstrip())]
                tail = text[len(text.rstrip()):]
                out.append(f"{lead}{mark}{text.strip()}{mark}{tail}")
    return "".join(out)


def _write_brief(draft_id, scored, outcome_event, draft_text, sent_text):
    os.makedirs(briefs_dir(), exist_ok=True)
    if sent_text is not None:
        diff = "\n".join(difflib.unified_diff(
            draft_text.splitlines(), sent_text.splitlines(), fromfile="draft", tofile="sent", lineterm="",
        ))[:DIFF_CHAR_CAP]
    else:
        diff = "(discarded - no sent text)"

    judge = scored.get("judge") or {}
    features = scored.get("features") or {}
    lines = [
        f"# {_spawn_title(scored)}",
        "",
        f"Follow `{PROCEDURE_PATH}` in this repo - it is the whole procedure for this session.",
        "",
        "This repo is public. Nothing below - the recipient, the draft, the sent text, the diff, or any",
        "name, amount, or detail from them - goes into a file, branch name, commit message, or PR body.",
        "",
        "## Why this session spawned",
        *_reason_lines(outcome_event, scored),
        "",
        "## The send",
        f"- draft_id: {draft_id}",
        f"- channel: {scored.get('channel')}",
        f"- turns_before_draft: {scored.get('turns_before_draft')}",
        f"- disposition: {outcome_event['disposition']}",
        f"- edit_distance: {outcome_event['edit_distance']}",
        f"- edit labels: {', '.join(outcome_event['edit_nature']) or '(none)'}",
    ]
    if outcome_event.get("reason"):
        lines.append(f"- discard reason: {outcome_event['reason']}")
    if outcome_event.get("changes"):
        lines += ["", "## Changes Russell made"]
        lines += [f"- [{c['label']}] {c.get('summary', '')}" for c in outcome_event["changes"]]

    lines += [
        "",
        "## What the estimate thought",
        f"- composite score: {scored.get('score')}",
        f"- factors (0-100, higher = more likely untouched): {json.dumps(scored.get('factors', {}))}",
    ]
    if features.get("rule_coverage_rating") is not None:
        lines.append(f"- reviewer's rule coverage: {features['rule_coverage_rating']} of 5")
    if scored.get("uncertain_spots"):
        lines += ["", "### Spots the reviewer found the rules didn't settle", scored["uncertain_spots"].strip()]
    if judge.get("rationales"):
        lines += ["", "### Judge rationales"]
        lines += [f"- {k}: {v}" for k, v in judge["rationales"].items()]
    if judge.get("claims"):
        lines += ["", "### Claims"]
        lines += [
            f"- [{'supported' if c.get('supported') else 'UNSUPPORTED'}] ({c.get('source')}) {c.get('text')}"
            for c in judge["claims"]
        ]

    lines += ["", "## Draft (as staged)", "```text", draft_text.rstrip(), "```"]
    if sent_text is not None:
        lines += ["", "## Sent", "```text", sent_text.rstrip(), "```"]
    if sent_text is not None:
        lines += ["", "## Redline (removed ~~struck~~, added ***bold italic***)", redline(draft_text, sent_text).rstrip()]
    lines += [
        "",
        "## Diff (draft -> sent)",
        "```diff",
        diff,
        "```",
        "",
        "## Files you may change",
        "- plugins/document-authoring/skills/message-rules/SKILL.md and plugins/document-authoring/skills/message-rules/situations/*.md",
        "- plugins/document-authoring/skills/authoring-rules/SKILL.md",
        "- plugins/document-authoring/skills/document-authoring/SKILL.md",
        "",
        "## Commands",
        f"- log directory: `{data_dir()}`",
    ]
    brief_path = os.path.join(briefs_dir(), f"{draft_id}.md")
    with open(brief_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return brief_path


def record_outcome(draft_id, sent_text, *, discarded, edit_nature, reason, moot=False,
                   sweep=None, recipient=None):
    """Compute disposition + edit_distance, label the edits and judge them material or cosmetic,
    decide whether the send has something to teach, append the outcome event, and when it
    does, write the learning-session brief. Returns the outcome event plus "dispatch" (the
    spawn command string, or None) and "label_error".

    A sent, scored written draft with any change gets one labelling call; its labels give `edit_nature`
    unless the caller's `edit_nature` overrides them, and its judgment gives `material`, which
    the model's target reads. A reaction, and an outcome whose call failed, carries no
    `material`, and the target falls back to the edit distance.

    A draft that held a slot for Russell to fill gets disposition "unscored", sent or discarded,
    with no estimate check. Its send is labelled only when he changed something
    outside the slots.

    A learning session spawns on a voice edit only. Whether the estimate was wrong in either
    direction is still logged (`direction`, `miscalibrated`), and nothing here changes the
    score's numbers.
    `moot` (discards only - what it does and when to pass it live in learn-from-send.md).
    `recipient` names who the sent message went to when the staged draft didn't carry it (a
    reply's stage command names its thread, not its addressee); it labels the learning session.
    An email is rich text: its draft is staged as Markdown and rendered to HTML, and its sent
    item reads back as that HTML or a plain-text alternative derived from it, so both sides go
    through `rendered_text` before they are compared, and a formatting round trip never reads
    as an edit.
    `sweep` is the outcome sweep's own record of the match ({"edit_distance", "sent_ref"} for a
    send, {} for a draft that never went out): the distance it measured stands in for the
    plain one, no learning session spawns, and the event carries
    `source: "sweep"` so the report can tell swept outcomes from recorded ones."""
    d = fold_drafts(load_events(EVERY_LOG)).get(draft_id)
    if not d or not d["scored"]:
        raise ValueError(f"no scored draft found for {draft_id}")
    scored = d["scored"]
    if recipient and not scored.get("recipient"):
        scored = {**scored, "recipient": recipient}

    thresholds ={**DEFAULT_WEIGHTS["thresholds"], **_load_weights().get("thresholds", {})}
    factor_high = thresholds["factor_high"]
    factor_low = thresholds["factor_low"]
    composite_high = thresholds["composite_high"]
    composite_low = thresholds["composite_low"]
    sent_as_is_max = thresholds["sent_as_is_max_distance"]

    edit_nature = list(edit_nature or [])
    reaction_emoji = None
    changes = []
    material = None
    label_error = None
    draft_text = None
    unscored = left_a_slot(scored)
    lesson_possible = False
    if discarded:
        disposition = "unscored" if unscored else "discarded"
        edit_distance = None
    else:
        draft_text = _read_draft_text(draft_id)
        # A reaction's emoji name, read before the reading below turns it into the emoji itself.
        sent_emoji = re.match(r":([^:\s]+):", (sent_text or "").strip())
        # A reaction on an email is not rich text, and rendering would rewrite the Message-ID it names.
        if scored.get("channel") in EMAIL_CHANNELS and scored.get("message_type") != REACTION:
            draft_text, sent_text = rendered_text(draft_text), rendered_text(sent_text)
        else:
            # The sent text gets the reading the draft got, so a sent file holding the same raw
            # body (a `<@U123>` mention included) compares equal to its own draft.
            sent_text = _plain_text(sent_text)
        if scored.get("message_type") == REACTION:
            # A reaction has no wording to edit: another emoji, or another message, is a whole change.
            edit_distance = 0.0 if sent_text.strip() == draft_text.strip() else 1.0
            reaction_emoji = {"proposed": (scored.get("reaction") or {}).get("emoji"),
                              "sent": sent_emoji.group(1) if sent_emoji else None}
            # Two names of one emoji (`thumbsup`, `+1`) are the same emoji; a custom one has only its name.
            if len({emoji_character(n) or (n or "").replace("\ufe0f", "") for n in reaction_emoji.values()}) > 1:
                edit_nature = [REACTION_EMOJI_CHANGE]
        elif sweep is not None:
            # The sweep's sent text is its comparable reading, so the draft gets the same one.
            draft_text = comparable_text(draft_text, _signature_text())
            edit_distance = sweep["edit_distance"]
        else:
            draft_text, sent_text = _unsigned(scored, draft_text), _unsigned(scored, sent_text)
            edit_distance = _edit_distance(draft_text, sent_text)
        if unscored:
            disposition = "unscored"
        else:
            disposition = "sent-as-is" if edit_distance <= sent_as_is_max else "edited"
        os.makedirs(drafts_dir(), exist_ok=True)
        with open(os.path.join(drafts_dir(), f"{draft_id}.sent.txt"), "w", encoding="utf-8") as fh:
            fh.write(sent_text or "")
        # An unscored draft is labelled only to find a voice lesson, which a sweep never spawns
        # and a slot fill never holds.
        lesson_possible = unscored and sweep is None and not only_slots_filled(draft_text, sent_text)
        wanted = not unscored or lesson_possible
        if edit_distance > 0 and scored.get("message_type") != REACTION and wanted:
            labels, changes, material, label_error = label_edits(draft_text, sent_text, _anthropic_api_key())
            edit_nature = edit_nature or labels
            if unscored and edit_nature:
                label_error = None

    factors = scored.get("factors", {})
    score = scored.get("score")
    implicated = []
    direction = None
    under_factors = []
    learn_reasons = []

    if unscored:
        if lesson_possible and VOICE_LABELS & set(edit_nature):
            learn_reasons.append("voice")
    elif discarded and moot:
        pass
    elif disposition in ("edited", "discarded"):
        for nature in edit_nature:
            for f in NATURE_TO_FACTORS.get(nature, []):
                sub = factors.get(f)
                if sub is not None and sub >= factor_high and f not in implicated:
                    implicated.append(f)
        if implicated:
            direction = "over"
        elif score is not None and score >= composite_high:
            implicated = ["composite"]
            direction = "over"
        if disposition == "edited" and VOICE_LABELS & set(edit_nature) and sweep is None:
            learn_reasons.append("voice")
    elif disposition == "sent-as-is":
        under_factors = [f for f, s in factors.items() if s is not None and s < factor_low]
        if score is not None and score < composite_low:
            direction = "under"

    event = {
        "event": "outcome", "v": 2, "draft_id": draft_id,
        "ts": datetime.datetime.now().astimezone().isoformat(),
        "disposition": disposition, "edit_distance": edit_distance,
        "edit_nature": edit_nature, "changes": changes, "reason": reason, "moot": bool(discarded and moot),
        "miscalibrated": direction is not None, "direction": direction,
        "implicated": implicated, "under_factors": under_factors,
        "learn_reasons": learn_reasons,
    }
    if sweep is not None:
        event["source"] = "sweep"
        event["sent_ref"] = sweep.get("sent_ref")
    if reaction_emoji:
        event["reaction_emoji"] = reaction_emoji
    if material is not None:
        event["material"] = material
    _append_event(event, log_path(scored.get("message_type")))

    dispatch = None
    if learn_reasons:
        brief_path = _write_brief(draft_id, scored, event, draft_text, sent_text)
        dispatch = (
            'python <drainer>/skills/drainer/scripts/spawn-handoff.py '
            f'--title "{_spawn_title(scored)}" '
            '--cwd "<plugins repo clone>" '
            f'--brief "{brief_path}" --model sonnet'
        )

    return {**event, "dispatch": dispatch, "label_error": label_error}


def _find_draft_id_by_body_file(path):
    with open(path, "rb") as fh:
        raw = fh.read()
    text = raw.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n").strip()
    sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
    matches = [e for e in load_events() if e.get("event") == "scored" and e.get("sha256") == sha]
    if not matches:
        return None
    matches.sort(key=lambda e: e.get("ts", ""))
    return matches[-1]["draft_id"]


# --- the outcome sweep ---
#
# Plain code plus one labelling call per changed send. Every scored draft with no outcome is matched against what Russell
# actually sent - Gmail and personal Outlook Sent folders and his Slack posts, read through those
# plugins' own read-only `--sent-since` listings - and the match is written as an ordinary outcome
# event. A draft whose window closes with no match is logged as discarded with no reason, the
# same as a voluntary discard with no cause given.

SWEEP_WINDOW_DAYS = 7
# A sent message can carry a timestamp a little before the draft's scored row: a direct Slack
# send posts while its scorer is still running.
SWEEP_EARLY_SLACK = datetime.timedelta(hours=1)
# Farthest a match may sit from the draft: looser when the thread or recipient confirms it is the
# same conversation, stricter when the draft carries nothing to check that against.
SWEEP_MAX_DISTANCE_CONFIRMED = 0.6
SWEEP_MAX_DISTANCE_UNCONFIRMED = 0.35

# Channel -> (plugin, script) whose `--sent-since <day> --json` lists the sent messages.
SWEEP_CLIENTS = {
    "gmail": ("gmail", "gmail.js"),
    "outlook-personal": ("ms-graph", "mail.js"),
    "slack": ("slack", "slack.js"),
}
GMAIL_NAMED_ACCOUNTS = {"christina"}

_QUOTE_MARKERS = [
    re.compile(r"^\s*On [^\n]{0,300}?(\n[^\n]{0,300}?)?wrote:\s*$", re.M),
    re.compile(r"^\s*-{2,}\s*Original Message\s*-{2,}", re.M | re.I),
    re.compile(r"^\s*_{10,}\s*$", re.M),
    re.compile(r"^\s*From: [^\n]+\n\s*(Sent|Date): ", re.M),
    re.compile(r"^-- $", re.M),
]
_SLACK_CHANNEL = re.compile(r"^[CDG][A-Z0-9]{6,}$")
_SLACK_ITEM_REF = re.compile(r"^slack-([CDG][A-Z0-9]{6,})-")


def _client_script(plugin, script, skill=None):
    """The newest copy of a sibling plugin's script: the repo layout (plugins/<plugin>/skills/...)
    or the installed cache layout (<marketplace>/<plugin>/<version>/skills/...). `skill`
    defaults to `plugin`."""
    skill = skill or plugin
    patterns = [
        os.path.join(SCRIPT_DIR, "..", "..", plugin, "skills", skill, "scripts", script),
        os.path.join(SCRIPT_DIR, "..", "..", "..", plugin, "*", "skills", skill, "scripts", script),
    ]
    found = [p for pat in patterns for p in glob.glob(pat)]
    return max(found, key=os.path.getmtime) if found else None


def fetch_sent(channel, since_day):
    """Run one client's read-only `--sent-since` listing and return its JSON. Raises on any
    failure, so a source that can't be read leaves its drafts pending rather than unsent."""
    plugin, script = SWEEP_CLIENTS[channel]
    path = _client_script(plugin, script)
    if not path:
        raise RuntimeError(f"{plugin} client {script} not found")
    args = ["node", path, f"--sent-since={since_day}", "--json"]
    r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
    if r.returncode != 0:
        raise RuntimeError(f"{plugin} {script} exited {r.returncode}: {(r.stderr or '').strip()[-300:]}")
    return json.loads(r.stdout or "[]")


def _source_key(scored):
    """The channel a draft would have gone out on, or None when the sweep can't read it: a
    channel with no client, a second Gmail mailbox, since the Gmail listing reads the
    default mailbox over IMAP, or a reaction, which no sent listing shows and whose proposer
    records its outcome."""
    channel = scored.get("channel")
    if channel not in SWEEP_CLIENTS or scored.get("message_type") == REACTION:
        return None
    if channel == "gmail" and scored.get("account") in GMAIL_NAMED_ACCOUNTS:
        return None
    return channel


def _sent_items(channel, raw):
    """A client's listing in one shape: ref, sent (aware datetime), text, and the thread and
    recipient keys a draft can be checked against."""
    items = []
    for m in raw or []:
        sent = _parse_ts(m.get("sent"))
        if sent is None:
            continue
        if channel == "slack":
            items.append({"ref": f"{m.get('channel')}/{m.get('ts')}", "sent": sent, "text": m.get("text") or "",
                          "threads": {m.get("ts"), m.get("threadTs")} - {None, ""},
                          "recipients": {m.get("channel")} - {None, ""}})
        else:
            threads = set(m.get("references") or [])
            threads |= {m.get("inReplyTo"), m.get("threadId")} - {None, ""}
            items.append({"ref": m.get("id"), "sent": sent, "text": m.get("text") or "",
                          "threads": threads,
                          "recipients": {a.lower() for a in (m.get("to") or []) + (m.get("cc") or []) if a}})
    return items


def _draft_keys(scored):
    """What a sent message is checked against: its thread ids, its recipient addresses or
    channel, and the words of a recipient given by name rather than address.

    A Gmail thread_ref is either the RFC822 Message-ID the reply threads off, which the sent
    reply's References chain carries, or the hex Gmail thread id. An Outlook thread_ref is a
    Graph message id the sent item doesn't expose, so Outlook checks recipients only. A Slack
    draft's conversation is its channel id, from the recipient or from a drainer item ref
    (`slack-<channel>-<sec>-<frac>`), and its thread is the ts that ref or a bare thread ts
    names. That ts can be a reply inside the thread rather than its root, so for Slack a
    thread match confirms and a thread miss proves nothing (`thread_vetoes`)."""
    channel = scored.get("channel")
    thread_ref = scored.get("thread_ref") or ""
    recipient = scored.get("recipient") or ""
    keys = {"threads": set(), "recipients": set(), "names": set(), "thread_vetoes": channel != "slack"}
    if channel == "slack":
        m = _SLACK_ITEM_REF.match(thread_ref)
        chan = recipient if _SLACK_CHANNEL.match(recipient) else (m.group(1) if m else None)
        keys["recipients"] = {chan} if chan else set()
        ts = re.search(r"(\d{9,})[-.](\d+)$", thread_ref)
        keys["threads"] = {f"{ts.group(1)}.{ts.group(2)}"} if ts else set()
        return keys
    if channel == "gmail" and re.match(r"^(<[^>]+@[^>]+>|[0-9a-f]{16})$", thread_ref):
        keys["threads"] = {thread_ref}
    keys["recipients"] = {a.strip().lower() for a in recipient.split(",") if "@" in a}
    if not keys["recipients"]:
        keys["names"] = {w for w in re.findall(r"[a-z]{3,}", recipient.lower())}
    return keys


def _conversation(keys, item):
    """True when the thread, recipients, or recipient name confirm the item belongs to the
    draft's conversation, False when everything both sides know disagrees, None when there is
    nothing to compare. A name confirms when two of its words are words of one recipient
    address's local part ("Rob Tuley" and rob.tuley@...), and never disagrees, since a name can
    be partial."""
    checks = []
    if keys["threads"] and item["threads"]:
        if keys["threads"] & item["threads"]:
            return True
        if keys["thread_vetoes"]:
            checks.append(False)
    if keys["recipients"] and item["recipients"]:
        checks.append(bool(keys["recipients"] & item["recipients"]))
    if keys["names"] and any(len(keys["names"] & set(re.split(r"[^a-z]+", a.split("@")[0]))) >= 2
                             for a in item["recipients"]):
        return True
    if not checks:
        return None
    return any(checks)


def _signature_text(account=None):
    """The signature gmail.js appends at send for `account` (the default mailbox when None),
    reduced the way comparable_text reduces a body, so it can be cut from a sent message the
    staged draft never carried it in."""
    suffix = f"_{account.upper().replace('-', '_')}" if account else ""
    sig = os.environ.get(f"GMAIL_SIGNATURE_HTML{suffix}")
    return comparable_text(sig) if sig else ""


def _unsigned(scored, text):
    """`text` without the signature gmail.js appends under a Gmail body, which is no edit of
    Russell's. Every copy ending the text is cut, so a draft and its send compare on the words
    above it whichever of them carries it, and a second cut changes nothing. The match is word
    for word across any whitespace, so the message's paragraph breaks survive."""
    words = _signature_text(scored.get("account")).split() if scored.get("channel") == "gmail" else []
    if not words:
        return text
    signature = r"\s+".join(map(re.escape, words))
    return re.sub(rf"(?:(?<!\w){signature}\s*)+\Z", "", text).rstrip()


def rendered_text(text):
    """The words a reader of the rendered message sees, in one form whichever way the message
    reached us: the Markdown a draft is staged in, the HTML a sent item holds, the plain-text
    alternative a mail client derives from that HTML, or Slack mrkdwn. A link reads as its
    anchor text (`[anchor](url)`, `anchor <url>`, `anchor (url)`, and `<a href>` all read
    `anchor`), an image (`![alt](src)`, `[image: alt]`, or `<img>`), code, emphasis, heading,
    and blockquote markers drop away, every list item is one `- ` line, and a paragraph's source
    line breaks join into spaces, since rendering reflows them. The quoted original is cut off. A
    formatting round trip therefore reads the same on both sides, and only a change to the words
    shows."""
    # Slack's `<url|label>` and a mail client's `<url>` go before the markup strip, which would
    # read them as tags and drop the label with them.
    text = re.sub(r"<(?:https?|mailto):[^|>]*\|([^>]+)>", r"\1", text or "")
    text = re.sub(r"<(?:https?|mailto):[^>]*>", " ", text)
    text = re.sub(r"(?i)<li\b[^>]*>", "\n- ", text)
    text = re.sub(r"(?i)</li>", "", text)
    text = re.sub(r"(?i)</(?:p|blockquote|ul|ol|h[1-6])>", "\n\n", text)
    text = _plain_text(text).replace("\r\n", "\n")
    cut = min((m.start() for m in (p.search(text) for p in _QUOTE_MARKERS) if m), default=len(text))
    text = text[:cut]
    text = re.sub(r"\[image:[^\]]*\]|!\[[^\]]*\]\([^)]*\)", " ", text)
    text = re.sub(r"\[([^\]]+)\]\((?:[^)]+)\)", r"\1", text)
    text = re.sub(r"\((?:https?|mailto):[^)]*\)|(?:https?|mailto):\S+", " ", text)
    text = re.sub(r"(?m)^[ \t]*(?:>[ \t]?)+", "", text)
    text = re.sub(r"(?m)^[ \t]*#{1,6}[ \t]+", "", text)
    text = re.sub(r"(?m)^[ \t]*(?:[-*+•]|\d+[.)])[ \t]+", "\0", text)
    text = re.sub(r"[*_~`]+", "", text)
    paragraphs = []
    for block in re.split(r"\n[ \t]*\n", text):
        lines = []
        for line in block.split("\n"):
            item = line.startswith("\0")
            line = re.sub(r"\s+([.,;:!?)])", r"\1", " ".join(line.strip("\0").split()))
            if not line:
                continue
            if item:
                lines.append("- " + line)
            elif lines:
                lines[-1] += " " + line
            else:
                lines.append(line)
        if lines:
            paragraphs.append("\n".join(lines))
    return "\n\n".join(paragraphs)


def comparable_text(text, signature=""):
    """The part of a message a draft can be compared with: `rendered_text` on one line with its
    list markers dropped, and the signature (itself already reduced by this function) cut off,
    so a staged `[anchor](url)` and a sent `anchor <url>` read the same."""
    text = " ".join(re.sub(r"(?m)^- ", "", rendered_text(text)).split())
    if signature:
        at = text.rfind(signature)
        if at >= 0:
            text = (text[:at] + text[at + len(signature):]).strip()
    return text


def _parse_ts(value):
    if not value:
        return None
    try:
        ts = datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return ts if ts.tzinfo else ts.astimezone()


def match_pending(pending, items_by_source, now, signature=""):
    """Pair pending drafts with sent messages. `pending` is [(draft_id, scored, draft_text)];
    `items_by_source` maps a source key to its sent items, or to None when that source could not
    be read. Returns {"matched", "superseded", "unsent", "waiting", "unchecked"}, each a list.

    Each draft's candidates are the messages from its own source sent between just before it
    was scored and SWEEP_WINDOW_DAYS after, whose conversation doesn't contradict it, within the
    distance limit for how well the conversation is confirmed. Pairs are taken closest first and
    each sent message settles one draft, plus any other row scored on the same body. A draft
    whose only candidates went to closer drafts is an earlier version of one of them
    (superseded). A draft with no candidate is unsent once its window has closed, and waiting
    until then."""
    window = datetime.timedelta(days=SWEEP_WINDOW_DAYS)
    pairs, checked = [], []
    out = {"matched": [], "superseded": [], "unsent": [], "waiting": [], "unchecked": []}
    for draft_id, scored, draft_text in pending:
        key = _source_key(scored)
        items = items_by_source.get(key) if key else None
        if items is None:
            out["unchecked"].append(draft_id)
            continue
        checked.append((draft_id, scored))
        staged = _parse_ts(scored.get("ts"))
        keys = _draft_keys(scored)
        draft_cmp = comparable_text(draft_text, signature)
        for i, item in enumerate(items):
            if not (staged - SWEEP_EARLY_SLACK <= item["sent"] <= staged + window):
                continue
            same = _conversation(keys, item)
            if same is False:
                continue
            limit = SWEEP_MAX_DISTANCE_CONFIRMED if same else SWEEP_MAX_DISTANCE_UNCONFIRMED
            sent_cmp = comparable_text(item["text"], signature)
            distance = _edit_distance(draft_cmp, sent_cmp)
            if distance <= limit:
                pairs.append((distance, draft_id, (key, i), item, sent_cmp, same))

    taken_drafts, taken_items = set(), set()
    for distance, draft_id, item_key, item, sent_cmp, same in sorted(pairs, key=lambda p: p[0]):
        if draft_id in taken_drafts or item_key in taken_items:
            continue
        taken_drafts.add(draft_id)
        taken_items.add(item_key)
        out["matched"].append({"draft_id": draft_id, "edit_distance": distance, "sent_ref": item["ref"],
                               "sent_ts": item["sent"].isoformat(), "sent_text": sent_cmp,
                               "confirmed": bool(same)})
    # The same body scored twice (two stages of one draft) is one draft: a send settles both rows.
    by_sha = {}
    for draft_id, scored in checked:
        by_sha.setdefault(scored.get("sha256"), []).append(draft_id)
    for m in list(out["matched"]):
        sha = next(s.get("sha256") for d, s in checked if d == m["draft_id"])
        for twin in by_sha.get(sha, []) if sha else []:
            if twin not in taken_drafts:
                taken_drafts.add(twin)
                out["matched"].append({**m, "draft_id": twin})
    # A draft whose send was claimed by a closer draft is an earlier version of that one.
    had_pair = {p[1] for p in pairs}
    for draft_id, scored in checked:
        if draft_id in taken_drafts:
            continue
        if draft_id in had_pair:
            out["superseded"].append(draft_id)
            continue
        staged = _parse_ts(scored.get("ts"))
        out["unsent" if now - staged > window else "waiting"].append(draft_id)
    return out


def sweep_outcomes(*, fetch=fetch_sent, now=None, dry_run=False):
    """Run the sweep over the whole log. Reads every source the pending drafts need once, from
    the day before the oldest pending draft, then writes an outcome for each match and each
    closed-window miss unless `dry_run`. Returns the match_pending result plus "errors",
    "match_rate" (matched over matched plus unsent), and "unjudged" (matched changed sends whose
    labelling call failed)."""
    now = now or datetime.datetime.now().astimezone()
    pending = []
    for draft_id, d in fold_drafts().items():
        scored = d["scored"]
        if not scored or d["outcome"] is not None or not _parse_ts(scored.get("ts")):
            continue
        try:
            text = _read_draft_text(draft_id)
        except OSError:
            continue
        pending.append((draft_id, scored, text))

    items_by_source, errors = {}, {}
    keys = {k for k in (_source_key(s) for _, s, _ in pending) if k}
    if pending:
        since = (min(_parse_ts(s["ts"]) for _, s, _ in pending) - datetime.timedelta(days=1)).date().isoformat()
        for key in sorted(keys):
            try:
                items_by_source[key] = _sent_items(key, fetch(key, since))
            except Exception as e:
                items_by_source[key] = None
                errors[key] = str(e)

    result = match_pending(pending, items_by_source, now, _signature_text())
    result["unjudged"] = []
    if not dry_run:
        for m in result["matched"]:
            recorded = record_outcome(m["draft_id"], m["sent_text"], discarded=False, edit_nature=[], reason=None,
                                      sweep={"edit_distance": m["edit_distance"], "sent_ref": m["sent_ref"]})
            if recorded["label_error"]:
                result["unjudged"].append(m["draft_id"])
        for draft_id in result["superseded"]:
            _append_event({**_superseded_event(draft_id, now.isoformat()), "source": "sweep"})
        for draft_id in result["unsent"]:
            record_outcome(draft_id, None, discarded=True, edit_nature=[], reason=None, sweep={})
    settled = len(result["matched"]) + len(result["unsent"])
    result["match_rate"] = round(len(result["matched"]) / settled, 4) if settled else None
    result["errors"] = errors
    return result


# --- weight fitting ---

def _point_biserial(xs, ys):
    n = len(xs)
    if n < 2:
        return 0.0
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    num = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    den_x = math.sqrt(sum((x - mean_x) ** 2 for x in xs))
    den_y = math.sqrt(sum((y - mean_y) ** 2 for y in ys))
    if den_x == 0 or den_y == 0:
        return 0.0
    return num / (den_x * den_y)


def suggest_weights(min_n=20):
    """Fit proposed weights from every resolved draft in the log (deterministic plain code;
    see learn-from-send.md for how a learning session applies the result).

    Each factor is fitted over the drafts where it came back non-null, and only once it has
    `min_n` of them; a factor short of that keeps its current share, so a newly added factor
    never resets the fit for the others."""
    resolved = []
    for d in fold_drafts().values():
        scored, outcome = d["scored"], d["outcome"]
        if not scored or not outcome or outcome["disposition"] not in RESOLVED_DISPOSITIONS:
            continue
        if left_a_slot(scored):
            continue
        resolved.append((scored.get("factors", {}), outcome["disposition"] == "sent-as-is"))

    current_doc = _load_weights()
    current = {f: current_doc.get("weights", {}).get(f, 0.2) for f in FACTOR_NAMES}

    correlations = {}
    for f in FACTOR_NAMES:
        pairs = [(factors[f], untouched) for factors, untouched in resolved if factors.get(f) is not None]
        if len(pairs) >= min_n:
            correlations[f] = round(_point_biserial([x for x, _ in pairs],
                                                    [1 if u else 0 for _, u in pairs]), 4)

    n = len(resolved)
    if not correlations:
        return {"n": n, "correlations": {}, "current": current, "proposed": None}

    fitted_share = sum(current[f] for f in correlations)
    targets_raw = {f: max(c, 0.02) for f, c in correlations.items()}
    total_target = sum(targets_raw.values())
    targets = {f: current[f] for f in FACTOR_NAMES}
    targets.update({f: fitted_share * v / total_target for f, v in targets_raw.items()})

    proposed = {}
    for f in FACTOR_NAMES:
        step = max(-0.05, min(0.05, targets[f] - current[f]))
        proposed[f] = max(0.05, min(0.40, current[f] + step))
    total_proposed = sum(proposed.values())
    proposed = {f: round(v / total_proposed, 4) for f, v in proposed.items()}

    moved = any(abs(proposed[f] - current[f]) >= 0.02 for f in FACTOR_NAMES)
    result_proposed = {"version": current_doc.get("version", 1) + 1, "weights": proposed} if moved else None

    return {"n": n, "correlations": correlations, "current": current, "proposed": result_proposed}


# --- CLI ---

def _flag_value(argv, name):
    if name in argv:
        i = argv.index(name)
        return argv[i + 1] if i + 1 < len(argv) else None
    prefix = name + "="
    for a in argv:
        if a.startswith(prefix):
            return a[len(prefix):]
    return None


def cmd_outcome(argv):
    draft_id = _flag_value(argv, "--draft-id")
    body_file = _flag_value(argv, "--body-file")
    if not draft_id and body_file:
        draft_id = _find_draft_id_by_body_file(body_file)
    if not draft_id:
        print("outcome: could not resolve a draft id (--draft-id or --body-file)", file=sys.stderr)
        return 2

    discarded = "--discarded" in argv
    moot = "--moot" in argv
    reason = _flag_value(argv, "--reason")
    sent_file = _flag_value(argv, "--sent-file")
    edit_nature_raw = _flag_value(argv, "--edit-nature")
    edit_nature = [s.strip() for s in edit_nature_raw.split(",") if s.strip()] if edit_nature_raw else []
    unknown = [s for s in edit_nature if s not in EDIT_LABELS]
    if unknown:
        print(f"outcome: unknown --edit-nature label(s) {unknown}; use {EDIT_LABELS}", file=sys.stderr)
        return 2

    sent_text = None
    if not discarded:
        if not sent_file:
            print("outcome: --sent-file is required unless --discarded", file=sys.stderr)
            return 2
        with open(sent_file, "r", encoding="utf-8") as fh:
            sent_text = fh.read()

    try:
        result = record_outcome(draft_id, sent_text, discarded=discarded,
                                 edit_nature=edit_nature, reason=reason, moot=moot,
                                 recipient=_flag_value(argv, "--recipient"))
    except Exception as e:
        print(f"outcome: {e}", file=sys.stderr)
        return 2

    suffix = f" (edit_distance {result['edit_distance']})" if result["edit_distance"] is not None else ""
    print(f"outcome recorded: {draft_id} -> {result['disposition']}{suffix}")
    if result["edit_nature"]:
        print(f"edit labels: {', '.join(result['edit_nature'])}")
    if result["label_error"] and not result["edit_nature"]:
        print(f"labelling failed ({result['label_error']}); rerun with --edit-nature "
              f"<{'|'.join(EDIT_LABELS)}> to label the edits yourself")
    elif result["label_error"]:
        print(f"material judgment failed ({result['label_error']}); `judge-past` retries it")
    if result["miscalibrated"]:
        print(f"miscalibrated: {result['direction']}-confident")
    if result["dispatch"]:
        print(result["dispatch"])
    return 0


def cmd_sweep(argv):
    dry_run = "--dry-run" in argv
    result = sweep_outcomes(dry_run=dry_run)
    if not dry_run:
        try:
            import processes
            result["labeled"], result["unlabeled"] = processes.label_missing()
        except Exception as e:  # the outcomes above are already logged, so their report still prints
            result["labeled"], result["unlabeled"] = 0, [f"{type(e).__name__}: {e}"]
    if "--json" in argv:
        print(json.dumps(result, indent=2, default=str))
        return 0
    rate = result["match_rate"]
    print(f"outcome sweep{' (dry run - nothing written)' if dry_run else ''}: "
          f"{len(result['matched'])} sent, {len(result['superseded'])} superseded by a later version, "
          f"{len(result['unsent'])} not sent, "
          f"{len(result['waiting'])} inside the {SWEEP_WINDOW_DAYS}-day window, "
          f"{len(result['unchecked'])} unchecked")
    print(f"match rate: {'n/a' if rate is None else f'{rate:.0%}'} of settled drafts matched a send")
    for source, error in result["errors"].items():
        print(f"could not read {source}: {error}")
    if result["unjudged"]:
        print(f"{len(result['unjudged'])} changed sends left unjudged by a failed labelling call; `judge-past` retries them")
    for m in result["matched"]:
        print(f"  {m['draft_id']} -> {m['sent_ref']} (edit_distance {m['edit_distance']}"
              f"{'' if m['confirmed'] else ', unconfirmed conversation'})")
    if not dry_run:
        print(f"processes: {result['labeled']} drafts labeled")
        if result["unlabeled"]:
            print(f"could not read the process of every draft ({len(result['unlabeled'])} failed), retried next sweep: "
                  f"{result['unlabeled'][0]}")
    return 0


def judge_past(*, dry_run=False):
    """Judge, once, each past changed written draft whose newest outcome has no `material`, from
    its saved draft and sent copies, and append the judged outcome. Returns {"judged", "material",
    "cosmetic", "failed", "missing"}: the judged draft ids and how each came out, those whose call
    failed, and those whose saved copies are gone.

    The appended event is the old outcome plus the judgment, at the old outcome's time plus one
    microsecond: every reader takes a draft's newest outcome by time, so it supersedes the old one,
    and a report counting outcomes by week still counts the draft in the week it was settled."""
    todo, missing = [], []
    for draft_id, d in fold_drafts().items():
        scored, outcome = d["scored"], d["outcome"]
        if (not scored or not outcome or outcome.get("disposition") not in ("sent-as-is", "edited")
                or not outcome.get("edit_distance") or "material" in outcome
                or scored.get("message_type") == REACTION or not _parse_ts(outcome.get("ts"))):
            continue
        try:
            draft_text = _read_draft_text(draft_id)
            with open(os.path.join(drafts_dir(), f"{draft_id}.sent.txt"), "r", encoding="utf-8") as fh:
                sent_text = fh.read().translate(_STRAIGHT_QUOTES)
        except OSError:
            missing.append(draft_id)
            continue
        if scored.get("channel") in EMAIL_CHANNELS:
            draft_text = rendered_text(draft_text)
        if outcome.get("source") == "sweep":
            draft_text = comparable_text(draft_text, _signature_text())
        else:
            draft_text, sent_text = _unsigned(scored, draft_text), _unsigned(scored, sent_text)
        todo.append((draft_id, outcome, draft_text, sent_text))

    out = {"judged": [], "material": [], "cosmetic": [], "failed": [], "missing": missing}
    if dry_run:
        out["judged"] = [t[0] for t in todo]
        return out
    api_key = _anthropic_api_key()
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda t: label_edits(t[2], t[3], api_key), todo))
    for (draft_id, outcome, _, _), (_, changes, material, error) in zip(todo, results):
        if error:
            out["failed"].append(draft_id)
            continue
        ts = (_parse_ts(outcome["ts"]) + datetime.timedelta(microseconds=1)).isoformat()
        _append_event({**outcome, "ts": ts, "material": material, "changes": changes, "judged_later": True})
        out["judged"].append(draft_id)
        out["material" if material else "cosmetic"].append(draft_id)
    return out


def cmd_judge_past(argv):
    dry_run = "--dry-run" in argv
    result = judge_past(dry_run=dry_run)
    if dry_run:
        print(f"judge-past (dry run - nothing written): {len(result['judged'])} changed drafts to judge, "
              f"{len(result['missing'])} missing their saved copies")
        return 0
    print(f"judge-past: {len(result['material'])} material, {len(result['cosmetic'])} cosmetic, "
          f"{len(result['failed'])} failed, {len(result['missing'])} missing their saved copies")
    return 1 if result["failed"] else 0


def cmd_measure_past(argv):
    import exchange
    dry_run = "--dry-run" in argv
    result = exchange.measure_past(dry_run=dry_run)
    print(f"measure-past{' (dry run - nothing written)' if dry_run else ''}: {len(result['measured'])} drafts "
          f"measured, {len(result['no_transcript'])} with no transcript left")
    return 0


def cmd_show(draft_id):
    d = fold_drafts().get(draft_id)
    if not d or not d["scored"]:
        print(f"show: no scored draft found for {draft_id}", file=sys.stderr)
        return 2
    print(json.dumps(d, indent=2))
    return 0


def main():
    argv = sys.argv[1:]
    if not argv:
        print("usage: send_confidence.py outcome|sweep|judge-past|measure-past|weights-suggest|show|auto-score ...",
              file=sys.stderr)
        return 2
    verb, rest = argv[0], argv[1:]
    if verb == "outcome":
        return cmd_outcome(rest)
    if verb == "judge-past":
        return cmd_judge_past(rest)
    if verb == "measure-past":
        return cmd_measure_past(rest)
    if verb == "auto-score":
        return cmd_auto_score(rest[0]) if rest else 0
    if verb == "sweep":
        return cmd_sweep(rest)
    if verb == "weights-suggest":
        print(json.dumps(suggest_weights(), indent=2))
        return 0
    if verb == "show":
        if not rest:
            print("show: requires a draft_id", file=sys.stderr)
            return 2
        return cmd_show(rest[0])
    print(f"unknown verb: {verb}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
