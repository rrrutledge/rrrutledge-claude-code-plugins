"""The send-confidence model's terms, its target, and stage-time scoring - plain Python, no PyMC.

The weekly refit (`refit.py`) fits a Bayesian logistic regression over these terms, one for messages and one for
pull requests, and writes a coefficient file for each; the scorer reads the file for the draft's type and scores
it with the arithmetic here, so the fit and the scorer build every term from one definition.

A message's terms come from its scored event's `attributes` block:

- **Value terms.** Each attribute in JUDGED and EXACT, transformed and standardized with the center
  and scale the fit stored. The three judged attributes (the unsupported claim count, content latitude,
  stakes) are errors-in-variables terms: the fit treats each draft's true value as a latent
  observed through its readings with the attribute's pooled noise, and the scorer draws it the
  same way.
- **Binary terms.** Each is a conjunction of literals: a flag (`short`), a negated flag
  (`!personal`), or a kind (`kind:scheduling`). The defaults are every flag, every pair of flags, and
  every message kind; the cluster screen adds named three-literal conjunctions.
  The attributes of the exchange around the draft (`exchange.py`) enter only as flags.

A pull request has a model of its own, fitted by the same code on PR_VALUES and the single literals in
`pr_binary_terms`: `pr_flags`, the PR kinds, and the areas it touches (`area:plugins/gmail`).

A flag reads the low median of a judged attribute's readings, so it sits on the integer scale the
judge rates on; a missing attribute leaves its flag at 0 and the "no value" markers carry it.
`exchange_missing` marks a draft whose session couldn't be read, so a 0 on `spoke_recently`,
`approved_unseen`, and `approved_seen` there means unmeasured rather than that Russell was silent.
The `personal` flag is set when the draft speaks in Russell's personal voice (`send_confidence.voice`).
Some inputs are read only for a model fitted with them (RETIRED_JUDGED, RETIRED_FLAGS).

Those terms are the pooled regression. An artifact whose attributes match a row of RECORDS is judged on that
record instead: the past artifacts that match the same row. One Russell kept counts when no attribute stood
better for it than for this one (`standing`), since a harder one he kept is evidence for an easier one. One he
didn't keep counts unless it was harder than this one. A new attribute joins by a row in NUMERIC_FLAGS or
RECORD_FAVORS. The regression never scores such an artifact, and only the pull requests' one trains on it.

A written draft with a judged attribute missing went unmeasured (a failed reading, or no ask to measure
claims against), so the fit and the scorer draw that attribute from the population.
"""

import collections
import itertools
import math
import operator
import random
import re
import statistics

# The target's fallback for a changed draft with no material-or-cosmetic judgment: near as-is is at
# most 5% of characters changed.
NEAR_AS_IS_MAX_DISTANCE = 0.05

# A discard where Russell answered some other way - another channel, a reaction, a call, in person -
# is a routing outcome: Russell chose a different route, so the discard says nothing about the wording.
ROUTE_DISCARD_RE = re.compile(
    r"\binstead\b|\bdirectly\b|\bphone\b|in person|\blive\b|reaction|portal|channel|switched|himself|"
    r"already (?:met|replied|handled|answered|sent)", re.IGNORECASE)

# A merged pull request's outcomes (`code_confidence.py`) and their targets.
PR_TARGETS = {"merged-as-is": 1, "changed": 0}
# A recommendation's outcomes (`rule_decision.py`) and their targets (`target`). `widened` is good because the
# forms he added would have started an investigation of their own the next time they prompted.
DECISION_TARGETS = {"accepted": 1, "widened": 1, "narrowed": 0, "redesigned": 0, "rejected": 0}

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
# A pull request's value terms.
PR_VALUES = ("content_latitude", "stakes", "turn_count", "familiarity", "lines_added", "files_changed", "prose_share")
TRANSFORMS = {"claims_total": "raw", "claims_unsupported": "raw", "content_latitude": "raw",
              "stakes": "raw", "turn_count": "log1p", "familiarity": "log1p",
              "rule_coverage": "raw", "word_count": "log1p",
              "lines_added": "log1p", "files_changed": "log1p", "prose_share": "raw"}

COMPARISONS = {"<=": operator.le, ">=": operator.ge, "==": operator.eq}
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
    ("like_kept", "kept_similarity", ">=", 0.5),
    ("spoke_recently", "minutes_since_spoke", "<=", 5),
    ("approved_unseen", "approval", "==", 1),
    ("approved_seen", "approval", "==", 2),
)
FLAG_NAMES = [f for f, _, _, _ in NUMERIC_FLAGS if f not in RETIRED_FLAGS] + [
    "personal", "familiarity_missing", "rule_coverage_missing", "exchange_missing"]
# The kinds the judge labels a written draft with.
MESSAGE_KINDS = ("scheduling", "thanks-ack", "info-request", "decline", "nudge", "substantive-reply")
# An area enters the pull requests' model once this many of them touch it.
AREA_MIN_PRS = 15

# How Russell took a safe-compounds recommendation (`rule_choice.py`) when he accepted it as made.
ACCEPTED = ("accepted", "accepted-after-question")

# What send-confidence may do without Russell, which is to send an artifact or to act on a recommendation without
# asking him first: each record's name, and the attribute values the work needs to be judged on it. The first row
# that matches is the one, and a tuple lists the values that match. A new row turns this on for the work it
# describes, once that work's past outcomes pass the test, whatever type it is; a type that is sent needs a
# releaser (`send_confidence.release`). A regular process has no row here: `processes.py` keeps its record and says
# what turning it on takes.
# - Each reaction channel keeps its own record: a Gmail reaction is an email, which can't be taken back, and
#   Russell turns it down more often than a Slack one.
# - An accepted rule is a safe-compounds PR that still makes the rule he accepted as recommended
#   (`rule_choice.py`). A rule that runs an irreversible call on his word (`transcript-rule`) always waits.
# - A known allow rule is a safe-compounds recommendation (`rule_decision.py`) with one option, to approve a
#   command already approved in another form or a misreading of one. Passing skips his answer to the
#   recommendation, and the PR that follows still waits for him.
# - A one-message safe-compounds PR touches only that plugin and opened after he sent its session one message
#   past the opening brief, whatever it recommended short of a `transcript-rule`. `his_messages` counts every
#   message and dialog answer of his; a scored row without `his_messages` is matched on `turn_count` alone.
RECORDS = (
    ("reaction on slack", {"kind": "reaction", "channel": "slack"}),
    ("reaction on email", {"kind": "reaction", "channel": "email"}),
    ("accepted rule", {"areas": ["plugins/safe-compounds"], "recommended": ("allow-rule", "block-rule"),
                       "response": ACCEPTED, "as_recommended": True,
                       "matches_answer": True}),
    ("known allow rule", {"recommended": "allow-rule", "novelty": "known", "options_offered": 1}),
    ("one-message safe-compounds PR", {"areas": ["plugins/safe-compounds"], "turn_count": 1, "his_messages": (1, None),
                                       "recommended": ("allow-rule", "block-rule", "stays-prompt", "timing",
                                                       "covered", "none", None)}),
)
# (attribute, the value that favors going out as written), for `standing` alone. A block rule refuses a call and
# names another form, so an allow rule he kept is evidence for a block, and never the reverse.
RECORD_FAVORS = (("recommended", "block-rule"),)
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
    A draft discarded for its wording, or restaged after Russell's feedback, is a miss.
    A pull request is good when `merged-as-is`, and a miss when `changed`, or `discarded` and not `moot`.
    A recommendation is good when he took it whole, adding to it or not, and a miss when he took away any of it.
    Routing discards, a draft the worker restaged on its own or whose restage the log can't
    attribute, an outcome with no measured distance, and a draft the model sent on its own,
    which Russell never ruled on, leave the target; `settled_target` counts that last one once he has seen it."""
    disposition = (outcome or {}).get("disposition")
    for targets in (PR_TARGETS, DECISION_TARGETS):
        if disposition in targets:
            return targets[disposition]
    if disposition in ("sent-as-is", "edited"):
        distance = outcome.get("edit_distance")
        if distance is None:
            return None
        if distance > 0 and isinstance(outcome.get("material"), bool):
            return int(not outcome["material"])
        return int(distance <= NEAR_AS_IS_MAX_DISTANCE)
    if disposition == "discarded":
        return None if is_routing_discard(outcome) else 0
    if disposition == "superseded":
        return 0 if outcome.get("feedback") is True else None
    return None


def settled_target(draft):
    """`target` of a folded draft, where one the model sent on its own counts as kept once Russell has seen it in
    a digest and left it standing."""
    outcome = draft["outcome"] or {}
    return 1 if outcome.get("disposition") == "auto-sent" and draft["seen"] else target(outcome)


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
    material change, restaged after his feedback, or a pull request changed at his ask), near (sent with cosmetic changes only, or, unjudged,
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
    return "as-is" if disposition in ("sent-as-is", "merged-as-is") else "near"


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
        out[flag] = 0 if value is None else int(COMPARISONS[op](value, cut))
    out["slack"] = int(attrs.get("channel") == "slack")
    out["personal"] = int(attrs.get("voice") == "personal")
    out["familiarity_missing"] = int(bool(attrs.get("familiarity_missing")))
    out["rule_coverage_missing"] = int(bool(attrs.get("rule_coverage_missing")))
    out["exchange_missing"] = int(attrs.get("approval") is None)
    out["placeholder"] = int(attrs.get("placeholder") is True)
    return out


def pr_flags(attrs):
    """A pull request's own flags. `accepted`: it came from a safe-compounds recommendation Russell accepted.
    `drifted`: it came from one and no longer makes the rule he accepted, which can mean an uncertain design."""
    accepted = attrs.get("response") in ACCEPTED
    return {"tests_changed": int(attrs.get("tests_changed") is True), "accepted": int(accepted),
            "drifted": int(accepted and attrs.get("matches_answer") is False)}


def _kind_label(attrs):
    kind = attrs.get("kind")
    return kind.get("label") if isinstance(kind, dict) else kind


def literal_value(literal, flag_values, attrs):
    if literal.startswith("kind:"):
        return int(_kind_label(attrs) == literal[5:])
    if literal.startswith("area:"):
        return int(literal[5:] in (attrs.get("areas") or []))
    if literal.startswith("!"):
        return 1 - flag_values[literal[1:]]
    return flag_values[literal]


def binary_row(attrs, terms):
    """Each binary term's 0/1 value for one draft, in `terms` order."""
    flag_values = {**flags(attrs), **pr_flags(attrs)}
    return [int(all(literal_value(lit, flag_values, attrs) for lit in term)) for term in terms]


def default_binary_terms():
    singles = [[f] for f in FLAG_NAMES]
    pairs = [list(p) for p in itertools.combinations(FLAG_NAMES, 2)]
    kinds = [[f"kind:{k}"] for k in MESSAGE_KINDS]
    return singles + pairs + kinds


def pr_binary_terms(rows, kinds):
    """The pull requests' binary terms: their flags, each of `kinds`, and each area AREA_MIN_PRS of `rows` touch."""
    touched = collections.Counter(a for r in rows for a in set(r["attrs"].get("areas") or []))
    return ([[f] for f in pr_flags({})] + [[f"kind:{k}"] for k in kinds]
            + [[f"area:{a}"] for a, n in sorted(touched.items()) if n >= AREA_MIN_PRS])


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


# --- the records ---

def record_name(attrs):
    """The name of the first row of RECORDS that `attrs` matches, or None for an artifact that has no record."""
    def matches(name, want):
        value = _kind_label(attrs) if name == "kind" else attrs.get(name)
        return value in want if isinstance(want, tuple) else value == want

    return next((name for name, row in RECORDS if all(matches(*item) for item in row.items())), None)


def standing(attrs):
    """How well a draft stands on each attribute: 2 with the flag that favors going out as written, 1
    unmeasured, 0 without it."""
    on = flags(attrs)
    return [2 if on[flag] else int(flag_value(attrs, name) is None)
            for flag, name, _, _ in NUMERIC_FLAGS if flag not in RETIRED_FLAGS] + [
        2 * (attrs.get(name) == value) for name, value in RECORD_FAVORS]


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
    """[{"ts", "attrs", "y", "sha256"}] for every artifact in `drafts` (a send_confidence.fold_drafts result) that
    has a record and counts toward it (one with a `settled_target`). A body counts once, by its newest outcome, so a
    reaction undone and later approved is kept."""
    rows = []
    for d in drafts.values():
        scored, outcome = d["scored"], d["outcome"]
        attrs = (scored or {}).get("attributes") or {}
        if not outcome or not record_name(attrs):
            continue
        y = settled_target(d)
        if y is not None:
            rows.append({"ts": outcome.get("ts") or "", "attrs": attrs, "y": y, "sha256": scored.get("sha256")})
    return one_per_body(sorted(rows, key=lambda r: r["ts"], reverse=True))


def records(rows):
    """{record name: (kept, missed, drafts)} over `record_rows`, with `drafts` a (standing, y) for each."""
    out = {}
    for r in rows:
        name = record_name(r["attrs"])
        kept, missed, members = out.get(name, (0, 0, []))
        out[name] = (kept + r["y"], missed + 1 - r["y"], members + [(standing(r["attrs"]), r["y"])])
    return out


def _record(attrs, model):
    """(kept, missed) on this draft's record: the kept drafts that stand no better than it on anything, and
    the missed ones except those that also stand worse on something. A draft never passes where one that
    stands better would fail."""
    _, _, members = model["records"].get(record_name(attrs), (0, 0, []))
    own = standing(attrs)
    kept = missed = 0
    for other, y in members:
        no_better = all(theirs <= mine for theirs, mine in zip(other, own))
        kept += y and no_better
        missed += not y and not (no_better and other != own)
    return kept, missed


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


def rate_draws(kept, missed):
    """Draws of a record's true kept rate, from a flat prior, with one fixed seed so the same counts always get
    the same verdict."""
    rng = random.Random(0)
    return [rng.betavariate(kept + 1, missed + 1) for _ in range(RECORD_DRAWS)]


def set_probabilities(attrs, model, seed=0):
    """The draft's probability of a good outcome under each coefficient set.

    A draft judged by its own record takes `rate_draws` over the past drafts `_record` counts instead.

    Exact values and judged values with no noise figure enter as measured, a missing one at the
    center. A judged value with a noise figure is drawn per set from its posterior given that set's
    population mean and spread, the readings' mean, and the noise shrunk by the number of readings;
    with no readings it is drawn from the population alone."""
    if record_name(attrs):
        return rate_draws(*_record(attrs, model))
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
    this draft has; with none behind its prediction, how many match it on every literal the model's
    drafts carry (a message's flags; a pull request's flags, kinds, and areas), so a literal added after
    the model was fitted leaves its support alone. A draft judged by its own record has the number of past drafts
    `_record` counts."""
    if record_name(attrs):
        return sum(_record(attrs, model))
    xb = binary_row(attrs, model["binary_terms"])
    clear = set(model.get("clear_binary", []))
    behind = {j for j, v in enumerate(xb) if v and j in clear}
    if behind:
        return sum(1 for row in model["support_rows"] if behind <= set(row))
    past = model.get("support_flags", [])
    names = sorted({k for row in past for k in row})
    own = dict(zip(names, binary_row(attrs, [[k] for k in names])))
    return sum(1 for row in past if all(own[k] == v for k, v in row.items()))


def verdict(probabilities, n_support):
    """{"probability", "floor", "support", "auto_send"}: the mean of `probabilities`, their 5th percentile, the
    support behind them, and whether they pass the auto-send test."""
    floor = quantile(probabilities, FLOOR_QUANTILE)
    return {"probability": round(sum(probabilities) / len(probabilities), 4), "floor": round(floor, 4),
            "support": n_support, "auto_send": floor >= AUTO_SEND_FLOOR and n_support >= AUTO_SEND_MIN_SUPPORT}


def score(attrs, model, seed=0):
    """{"version", "record", "probability", "floor", "support", "auto_send"} for one draft under `model`, which
    must carry `records` when the draft is judged by its own record: that record's name or None, and the
    `verdict` on `set_probabilities`."""
    return {"version": model.get("version"), "record": record_name(attrs),
            **verdict(set_probabilities(attrs, model, seed), support(attrs, model))}
