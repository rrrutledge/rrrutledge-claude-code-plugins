"""The send-confidence model's terms, its target, and stage-time scoring - plain Python, no PyMC.

The weekly refit (`refit.py`) fits a Bayesian logistic regression over these terms and writes the
coefficient file; the scorer reads that file and scores a draft with the arithmetic here, so the
fit and the scorer build every term from one definition.

A draft's terms come from its scored event's `attributes` block:

- **Value terms.** Each numeric attribute, transformed and standardized with the center and scale
  the fit stored. The three judged attributes (the unsupported claim count, content latitude,
  stakes) are errors-in-variables terms: the fit treats each draft's true value as a latent
  observed through its readings with the attribute's pooled noise, and the scorer draws it the
  same way.
- **Binary terms.** Each is a conjunction of literals: a flag (`short`), a negated flag
  (`!personal`), or a kind (`kind:scheduling`). The defaults are every flag, every pair of flags, and
  every kind the regression judges; the cluster screen adds named three-literal conjunctions.

A flag reads the low median of a judged attribute's readings, so it sits on the integer scale the
judge rates on; a missing attribute leaves its flag at 0 and the "no value" markers carry it.
The `personal` flag is set when the draft speaks in Russell's personal voice (`send_confidence.voice`).
Some inputs are read only for a model fitted with them (RETIRED_JUDGED, RETIRED_FLAGS).

Those terms are the pooled regression. A kind in OWN_RECORD is judged
on its own record instead: how many of its past drafts Russell kept and how many he didn't. The
regression neither trains on such a kind nor scores it. A reaction (an emoji added to a message, on any
channel) is one, since it has no text for the judged attributes to read.

A written draft with a judged attribute missing went unmeasured (a failed reading, or no ask to measure
claims against), so the fit and the scorer draw that attribute from the population.
"""

import itertools
import math
import random
import re
import statistics

# The target's fallback for a changed draft with no material-or-cosmetic judgment: near as-is is at
# most 5% of characters changed.
NEAR_AS_IS_MAX_DISTANCE = 0.05

# A discard where Russell answered some other way - another channel, a reaction, a call, in person -
# is a routing outcome: Russell chose a different route, so the discard says nothing about the wording.
# It is still a miss for a written draft when Russell made the choice (`target`).
ROUTE_DISCARD_RE = re.compile(
    r"\binstead\b|\bdirectly\b|\bphone\b|in person|\blive\b|reaction|portal|channel|switched|himself|"
    r"already (?:met|replied|handled|answered|sent)", re.IGNORECASE)

# The auto-send test: the floor (5th percentile of `set_probabilities`) clears AUTO_SEND_FLOOR and
# `support` is at least AUTO_SEND_MIN_SUPPORT.
FLOOR_QUANTILE = 0.05
AUTO_SEND_FLOOR = 0.90
AUTO_SEND_MIN_SUPPORT = 20

# A term's effect is clearly nonzero when its 90% interval excludes zero.
EFFECT_INTERVAL = (0.05, 0.95)

JUDGED = ("claims_unsupported", "content_latitude", "stakes")
# Retired inputs: a new fit leaves them out, and the scorer reads them only for a model fitted with
# them, so that model scores the way it was fitted. The scored event logs them for that model.
RETIRED_JUDGED = ("claims_total",)
RETIRED_FLAGS = ("few_claims", "slack", "placeholder")
EXACT = ("turn_count", "familiarity", "rule_coverage", "word_count")
TRANSFORMS = {"claims_total": "raw", "claims_unsupported": "raw", "content_latitude": "raw",
              "stakes": "raw", "turn_count": "log1p", "familiarity": "log1p",
              "rule_coverage": "raw", "word_count": "log1p"}

# (flag, attribute, comparison, cut)
NUMERIC_FLAGS = (
    ("few_claims", "claims_total", "<=", 2),
    ("no_unsupported", "claims_unsupported", "<=", 0),
    ("low_latitude", "content_latitude", "<=", 2),
    ("low_stakes", "stakes", "<=", 2),
    ("no_turns", "turn_count", "<=", 0),
    ("familiar", "familiarity", ">=", 5),
    ("high_coverage", "rule_coverage", ">=", 4),
    ("short", "word_count", "<=", 60),
)
FLAG_NAMES = [f for f, _, _, _ in NUMERIC_FLAGS if f not in RETIRED_FLAGS] + [
    "personal", "familiarity_missing", "rule_coverage_missing"]
# The judge labels a written draft's kind from its text; the stager sets a reaction's, since an
# emoji has no text to read.
MESSAGE_KINDS = ("scheduling", "thanks-ack", "info-request", "decline", "nudge", "substantive-reply")
STAGER_KINDS = ("reaction",)

# The kinds judged on their own record, each with the group whose record a draft is judged by. To judge
# another kind this way, add it here, grouped by whatever separates the drafts Russell keeps from the
# ones he doesn't.
# Reactions go by channel because a Gmail reaction is an email: it can't be taken back, and Russell turns
# it down more often than a Slack one.
OWN_RECORD = {"reaction": lambda attrs: attrs["channel"]}
# Enough draws that the sampled floor lands within 0.001 of the exact one.
RECORD_DRAWS = 40000


# --- the target ---

def is_routing_discard(outcome):
    """A discard that says nothing about the wording: Russell resolved the matter some other way,
    or the outcome sweep found no send at all in the draft's own source, which can't tell a
    rewrite from another route. An outcome that records `moot` says which it was; one logged
    before outcomes carried `moot` is read from its reason."""
    if outcome.get("disposition") != "discarded":
        return False
    if outcome.get("source") == "sweep":
        return True
    if "moot" in outcome:
        return bool(outcome["moot"])
    return bool(ROUTE_DISCARD_RE.search(outcome.get("reason") or ""))


def target(outcome):
    """1 for a good outcome, 0 for a miss, None when the outcome leaves the target.

    A sent draft is good when it went out unchanged or with cosmetic changes only, and a miss when
    any change was material: it altered what the message says or asks. An outcome carries that
    judgment as `material`; one without it (logged before the judgment, or whose judging call
    failed) is good when at most NEAR_AS_IS_MAX_DISTANCE of its characters changed.
    A draft Russell discarded is a miss whatever the reason, since sending it on its own would have
    sent something he chose not to send; so is one restaged after his feedback.
    A draft the outcome sweep found no send for, which he may have forgotten or lost with its session,
    a draft the worker restaged on its own or whose restage the log can't attribute, an outcome
    with no measured distance, and a draft the model sent on its own, which Russell never ruled on,
    leave the target. `record_rows` counts that last one once he has seen it, and leaves out a
    reaction's routing discard."""
    disposition = (outcome or {}).get("disposition")
    if disposition in ("sent-as-is", "edited"):
        distance = outcome.get("edit_distance")
        if distance is None:
            return None
        if distance > 0 and isinstance(outcome.get("material"), bool):
            return int(not outcome["material"])
        return int(distance <= NEAR_AS_IS_MAX_DISTANCE)
    if disposition == "discarded":
        return None if outcome.get("source") == "sweep" else 0
    if disposition == "superseded":
        return 0 if outcome.get("feedback") is True else None
    return None


def restage_feedback(earlier, session_id, turns_before_draft):
    """Whether Russell spoke between an earlier staged draft (its scored row) and its restage:
    True when both come from one session and the restage has seen more human messages than the
    earlier draft had, so the rewrite answers his feedback; False when the same session restaged
    with no new message, a rewrite of its own; None when the two sessions differ or a turn count
    is missing, which the log can't tell apart."""
    before = earlier.get("turns_before_draft")
    if not session_id or earlier.get("session_id") != session_id:
        return None
    if before is None or turns_before_draft is None:
        return None
    return turns_before_draft > before


def same_conversation(row, thread_ref, recipient):
    """True when a scored row is an earlier version of the draft at (thread_ref, recipient).
    Within one thread a recipient the row or the new draft doesn't know (a reply's stage
    command carries the thread but not the addressee) still matches; outside a thread the
    recipient must match exactly."""
    if thread_ref:
        if row.get("thread_ref") != thread_ref:
            return False
        other = row.get("recipient")
        return other == recipient or other is None or recipient is None
    return not row.get("thread_ref") and recipient is not None and row.get("recipient") == recipient


def backfill_feedback(rows):
    """{draft_id: outcome with `feedback` filled} for each row whose superseded outcome predates
    the field. `rows` are scored rows (draft_id, ts, session_id, turns_before_draft, thread_ref,
    recipient, stage_kind) each carrying its newest `outcome`. The reading comes from the first
    draft scored in the same conversation after it, the one that replaced it; a supersession the
    outcome sweep logged knows no restage and stays unread."""
    ordered = sorted(rows, key=lambda r: r.get("ts") or "")
    out = {}
    for row in ordered:
        outcome = row.get("outcome")
        if (not outcome or outcome.get("disposition") != "superseded"
                or "feedback" in outcome or outcome.get("source") == "sweep"):
            continue
        feedback = None
        for later in ordered:
            if later is row or (later.get("ts") or "") <= (row.get("ts") or ""):
                continue
            if later.get("stage_kind") != "send" and later.get("message_type") != "reaction" and same_conversation(
                    row, later.get("thread_ref"), later.get("recipient")):
                feedback = restage_feedback(row, later.get("session_id"), later.get("turns_before_draft"))
                break
        out[row["draft_id"]] = {**outcome, "feedback": feedback}
    return out


def outcome_class(outcome):
    """The bucket a draft's newest outcome falls in, by the target and routing rules above, so a
    report names outcomes without re-deriving them: pending (no outcome yet), auto-sent,
    discard-route, discard-wording, superseded (replaced with no reading of Russell's feedback),
    unmeasured (any other outcome with no target, such as a send with no measured distance), edited (sent with a
    material change, or restaged after his feedback), near (sent with cosmetic changes only, or, unjudged,
    within the distance fallback), as-is."""
    if not outcome:
        return "pending"
    disposition = outcome.get("disposition")
    if disposition == "auto-sent":
        return "auto-sent"
    if disposition == "discarded":
        return "discard-route" if is_routing_discard(outcome) else "discard-wording"
    y = target(outcome)
    if y is None:
        return "superseded" if disposition == "superseded" else "unmeasured"
    if y == 0:
        return "edited"
    return "as-is" if disposition == "sent-as-is" else "near"


# --- attributes to terms ---

def readings(attrs, name):
    """A judged attribute's numeric readings."""
    values = attrs.get(name)
    if values is None:
        return []
    values = values if isinstance(values, list) else [values]
    return [v for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)]


def flag_value(attrs, name):
    """The value a flag reads: a judged attribute's low median reading, or the exact value."""
    if name in JUDGED + RETIRED_JUDGED:
        values = readings(attrs, name)
        return statistics.median_low(values) if values else None
    value = attrs.get(name)
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def flags(attrs):
    out = {}
    for flag, name, op, cut in NUMERIC_FLAGS:
        value = flag_value(attrs, name)
        out[flag] = 0 if value is None else int(value <= cut if op == "<=" else value >= cut)
    out["slack"] = int(attrs.get("channel") == "slack")
    out["personal"] = int(attrs.get("voice") == "personal")
    out["familiarity_missing"] = int(bool(attrs.get("familiarity_missing")))
    out["rule_coverage_missing"] = int(bool(attrs.get("rule_coverage_missing")))
    out["placeholder"] = int(attrs.get("placeholder") is True)
    return out


def _kind_label(attrs):
    kind = attrs.get("kind")
    return kind.get("label") if isinstance(kind, dict) else kind


def literal_value(literal, flag_values, kind):
    if literal.startswith("kind:"):
        return int(kind == literal[5:])
    if literal.startswith("!"):
        return 1 - flag_values[literal[1:]]
    return flag_values[literal]


def binary_row(attrs, terms):
    """Each binary term's 0/1 value for one draft, in `terms` order."""
    flag_values, kind = flags(attrs), _kind_label(attrs)
    return [int(all(literal_value(lit, flag_values, kind) for lit in term)) for term in terms]


def default_binary_terms():
    singles = [[f] for f in FLAG_NAMES]
    pairs = [list(p) for p in itertools.combinations(FLAG_NAMES, 2)]
    kinds = [[f"kind:{k}"] for k in MESSAGE_KINDS if k not in OWN_RECORD]
    return singles + pairs + kinds


def term_name(term):
    return " & ".join(term)


def transform(name, value):
    return math.log1p(value) if TRANSFORMS[name] == "log1p" else float(value)


def observed_value(attrs, name):
    """(mean of the transformed readings, how many) for a judged attribute, or (value, 1) for an
    exact one; (None, 0) when it has no value."""
    if name in JUDGED + RETIRED_JUDGED:
        values = readings(attrs, name)
        if not values:
            return None, 0
        return sum(transform(name, v) for v in values) / len(values), len(values)
    value = flag_value(attrs, name)
    return (None, 0) if value is None else (transform(name, value), 1)


# --- a kind's own record ---

def record_name(attrs):
    """The record a draft is judged by, such as "reaction on slack", or None for one the regression judges."""
    kind = _kind_label(attrs)
    return f"{kind} on {OWN_RECORD[kind](attrs)}" if kind in OWN_RECORD else None


def one_per_body(rows):
    """The first of `rows` for each draft body."""
    seen, out = set(), []
    for r in rows:
        if r["sha256"] and r["sha256"] in seen:
            continue
        seen.add(r["sha256"])
        out.append(r)
    return out


def record_rows(drafts):
    """[{"ts", "attrs", "y", "sha256"}] for every draft in `drafts` (a send_confidence.fold_drafts result) judged
    by its own record that counts toward it: one with a target, or one the model sent on its own that
    Russell has seen in a digest and left standing. A reaction he passed over to answer some other way
    is left out. A body counts once, by its newest outcome, so a
    reaction undone and later approved is kept."""
    rows = []
    for d in drafts.values():
        scored, outcome = d["scored"], d["outcome"]
        attrs = (scored or {}).get("attributes") or {}
        if not outcome or not record_name(attrs):
            continue
        if _kind_label(attrs) in STAGER_KINDS and is_routing_discard(outcome):
            continue
        y = 1 if outcome.get("disposition") == "auto-sent" and d["seen"] else target(outcome)
        if y is not None:
            rows.append({"ts": outcome.get("ts") or "", "attrs": attrs, "y": y, "sha256": scored.get("sha256")})
    return one_per_body(sorted(rows, key=lambda r: r["ts"], reverse=True))


def records(rows):
    """{record name: (kept, missed)} over `record_rows`."""
    out = {}
    for r in rows:
        name = record_name(r["attrs"])
        kept, missed = out.get(name, (0, 0))
        out[name] = (kept + r["y"], missed + 1 - r["y"])
    return out


def _record(attrs, model):
    return model["records"].get(record_name(attrs), (0, 0))


# --- stage-time scoring from the coefficient file ---

def _sigmoid(x):
    if x >= 0:
        return 1 / (1 + math.exp(-x))
    e = math.exp(x)
    return e / (1 + e)


def quantile(values, q):
    ordered = sorted(values)
    if not ordered:
        return None
    pos = q * (len(ordered) - 1)
    lo = math.floor(pos)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def set_probabilities(attrs, model, seed=0):
    """The draft's probability of a good outcome under each coefficient set.

    A draft judged by its own record takes draws of that record's kept rate instead, from a flat prior,
    with one fixed seed so every draft on a record gets the same verdict.

    Exact values and judged values with no noise figure enter as measured, a missing one at the
    center. A judged value with a noise figure is drawn per set from its posterior given that set's
    population mean and spread, the readings' mean, and the noise shrunk by the number of readings;
    with no readings it is drawn from the population alone."""
    if record_name(attrs):
        kept, missed = _record(attrs, model)
        rng = random.Random(0)
        return [rng.betavariate(kept + 1, missed + 1) for _ in range(RECORD_DRAWS)]
    rng = random.Random(seed)
    xb = binary_row(attrs, model["binary_terms"])
    active = [j for j, v in enumerate(xb) if v]
    n_binary = len(model["binary_terms"])
    values = model["values"]
    fixed, latent = [], []
    for j, name in enumerate(model["value_terms"]):
        spec = values[name]
        obs, k = observed_value(attrs, name)
        if name in model.get("latent", {}):
            latent.append((n_binary + j, spec, obs, k, model["latent"][name]))
        else:
            fixed.append((n_binary + j, 0.0 if obs is None else (obs - spec["center"]) / spec["scale"]))

    out = []
    for s, (intercept, beta) in enumerate(zip(model["intercept"], model["beta"])):
        lin = intercept + sum(beta[j] for j in active) + sum(beta[j] * x for j, x in fixed)
        for j, spec, obs, k, lat in latent:
            mu, sd, noise = lat["mu"][s], lat["sd"][s], lat["noise"]
            if obs is None:
                x = rng.gauss(mu, sd)
            else:
                shrink = sd * sd / (sd * sd + noise * noise / k)
                x = rng.gauss(mu + shrink * (obs - mu), math.sqrt(shrink * noise * noise / k))
            lin += beta[j] * (x - spec["center"]) / spec["scale"]
        out.append(_sigmoid(lin))
    return out


def support(attrs, model):
    """How many resolved drafts the model was fitted on share every clearly nonzero binary term
    this draft has; with none behind its prediction, how many share every one of its flags.
    The flags compared are the ones the model's drafts carry, so a flag added after the model
    was fitted leaves its support alone. A draft judged by its own record has that record's count."""
    if record_name(attrs):
        return sum(_record(attrs, model))
    xb = binary_row(attrs, model["binary_terms"])
    clear = set(model.get("clear_binary", []))
    behind = {j for j, v in enumerate(xb) if v and j in clear}
    if behind:
        return sum(1 for row in model["support_rows"] if behind <= set(row))
    own = flags(attrs)
    return sum(1 for row in model.get("support_flags", []) if all(own.get(k) == v for k, v in row.items()))


def score(attrs, model, seed=0):
    """{"version", "probability", "floor", "support", "auto_send"} for one draft under `model`, which
    must carry `records` when the draft is judged by its own record: the mean
    of `set_probabilities`, its 5th percentile, the support behind it, and whether it passes the
    auto-send test."""
    probs = set_probabilities(attrs, model, seed)
    mean = sum(probs) / len(probs)
    floor = quantile(probs, FLOOR_QUANTILE)
    n_support = support(attrs, model)
    return {"version": model.get("version"), "probability": round(mean, 4), "floor": round(floor, 4),
            "support": n_support,
            "auto_send": floor >= AUTO_SEND_FLOOR and n_support >= AUTO_SEND_MIN_SUPPORT}
