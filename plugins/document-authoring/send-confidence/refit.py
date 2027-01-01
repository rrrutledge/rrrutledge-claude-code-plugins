#!/usr/bin/env python3
"""The weekly send-confidence refit - plain code, no AI judgment: the messages' model, then the pull
requests' (below).

For the messages, it fits a Bayesian logistic regression (PyMC, regularized horseshoe prior, non-centered) on the
resolved drafts step 1 gathers, gates the new fit on held-out drafts and a back-test, and when it
passes both writes their coefficient file, which the scorer reads (`send_confidence_model.py` holds the
terms and the scoring arithmetic both sides share).

One run:

1. **Gather.** Each resolved draft's attributes and target (`send_confidence_model.settled_target`), one
   row per draft body, so two stages of one draft count once.
   A scored event from before the `attributes` block (event v2 and v3) contributes what its
   `features` held - one judge reading per attribute, word count from the draft snapshot, no kind.
   A message's event v1 rated phrasing complexity and task ambiguity rather than stakes and latitude, so it
   stays out.
   Any draft whose scored event has no voice takes it from its channel and account.
   A draft that held a slot for Russell to fill stays out, and so does a message or reaction judged by
   its own record (`send_confidence_model.RECORDS`), which needs no fit.
   Only drafts the current judge (`send_confidence.JUDGE_MODEL`) scored count, since another
   judge's readings sit on a scale of their own.
   While a live model exists and the current judge has scored fewer than GENERATION_MIN_DRAFTS
   resolved drafts, the run skips, so the first fit on a new judge's readings is graded against
   the live model rather than a base rate.
2. **Noise.** Each judged attribute's noise figure is the pooled within-draft spread of every
   scored event's three readings from the current judge, resolved or not; until
   NOISE_MIN_DRAFTS drafts carry readings for it, the attribute enters as measured.
3. **Gate.** Fit on every resolved draft except the last HOLDOUT_DAYS, while the log is young
   capped at the newest half of the drafts so the fit always trains on at least half. The new
   fit passes when its log loss is no worse than the live model's by more than GATE_TOLERANCE,
   each graded only on drafts neither was fitted on: the held-out drafts scored after the live
   model was fitted, once there are GATE_MIN_FRESH of them. Before that, and while no model is
   live, the comparison is the training split's base rate over every held-out draft.
4. **Clusters.** Proposed clusters enter a second held-out fit as named terms; each passes only
   when its effect is clearly nonzero and that fit does at least as well on the held-out drafts as
   the fit without them. A passing cluster joins the model when the fit ships, and stays proposed
   until then; a failing one is never proposed again.
5. **Back-test.** A fit that passed the gate is refit on all resolved drafts, and both it and the
   live model re-score those drafts. A draft is kept when it went out with no material change. The
   new fit ships only when, for each kind of message, it passes at least as many kept drafts as the
   live model does; drafts with no kind label count together as one kind. The two models may
   pass different drafts within a kind.
6. **Ship.** The fit on all resolved drafts is written as the model one version above the highest
   on disk.
7. **Screen.** Residual cells (every three flags shared by at least SCREEN_MIN_DRAFTS training
   drafts, compared with what the live model predicts for them) and a three-level decision tree
   over the flags propose new clusters from the training split, so next week's held-out drafts
   test them on drafts they weren't chosen from.

Every run builds the messages' record for the weekly report, and every run but a dry run appends it to
`refit-runs.jsonl`. The record holds the split, both log losses, the verdict and why a fit was
held back, the back-test (fields in `backtest`'s docstring), passing and kept counts per kind
and cluster under the model live after the run (in a dry run, the one that would be), every artifact
judged by its own record, a pull request included, counted under that record, each cluster's verdict, the noise figures, and
the new fit's clearly nonzero effects.

**Pull requests.** `run_pull_requests` then fits the same kind of model on the pull requests in the code log
(`code_confidence.py`), with their own terms (`send_confidence_model.PR_VALUES`, `pr_binary_terms`). It gathers,
splits, and gates as steps 1 to 3 do, skips until GATE_MIN_FRESH held-out PRs have no record, and a fit that passes is refitted on every PR and written as `pr-model.json`.
PRs on a record train too, so a drifted rule PR has ones that kept to the rule to be compared with; the held-out
PRs and the base rate are the ones with no record, which are all this model scores. It has no clusters and
no back-test, since a PR merges without Russell only on its record.
It runs once the messages' model and record are on disk, so a PR fit that fails or hangs leaves both in place, and
its own record goes to `pr-refit-runs.jsonl`. That record (fields in `run_pull_requests`' docstring) lets
the estimates be compared with what happened.

CLI:
    python refit.py [--dry-run] [--json]   (--json prints the messages' record, with the PRs' under `pull_requests`)
"""

import datetime
import importlib.util
import itertools
import json
import math
import os
import re
import sys
import traceback

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
import code_confidence as cc  # noqa: E402
import send_confidence as sc  # noqa: E402
import send_confidence_model as scm  # noqa: E402

HOLDOUT_DAYS = 28
GATE_TOLERANCE = 0.01
GATE_MIN_FRESH = 10
# Enough drafts that the newest half holds GATE_MIN_FRESH for the gate to grade the live model on.
GENERATION_MIN_DRAFTS = 2 * GATE_MIN_FRESH
NOISE_MIN_DRAFTS = 10
SCREEN_MIN_DRAFTS = 15
SCREEN_MIN_Z = 2.0
TREE_DEPTH = 3
TREE_MIN_LEAF = 5
MAX_PROPOSALS = 5
MAX_SETS = 2000
# The probability bands a run record counts held-out pull requests in.
BANDS = ((0, 0.5), (0.5, 0.75), (0.75, 0.9), (0.9, 1))
# Horseshoe settings after Piironen and Vehtari (2017): the prior guess at how many terms carry
# real signal sets the global scale, and a slab caps how large any one effect can grow.
EXPECTED_NONZERO = 3
SLAB_SCALE = 2.0
SLAB_DF = 4
SAMPLER = {"draws": 500, "tune": 1000, "chains": 4, "target_accept": 0.95}
# nutpie runs NUTS in compiled code, where PyMC's own sampler steps through every leapfrog in
# Python, so sampling runs several times faster. Its chains run on threads, so
# a killed refit leaves no worker process behind. PyMC's sampler is the fallback when it's absent.
NUTS_SAMPLER = "nutpie" if importlib.util.find_spec("nutpie") else "pymc"


def model_dir():
    return os.path.dirname(sc.model_path())


def proposals_path():
    return os.path.join(model_dir(), "clusters.json")


def runs_path(message_type=None):
    return os.path.join(sc.data_dir(), "pr-refit-runs.jsonl" if message_type == cc.CODE else "refit-runs.jsonl")


def _read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def _append_run(record, message_type=None):
    os.makedirs(sc.data_dir(), exist_ok=True)
    with open(runs_path(message_type), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")


def _live_model(message_type=None):
    """The live model, or None while there is none. A file that exists but can't be read fails the run, so no fit
    replaces a model it wasn't compared with."""
    try:
        with open(sc.model_path(message_type), "r", encoding="utf-8") as fh:
            live = json.load(fh)
    except FileNotFoundError:
        return None
    return live if isinstance(live, dict) and live.get("binary_terms") is not None else None


def _write_json(path, doc):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh)
    os.replace(tmp, path)


# --- 1. gather ---

def legacy_attributes(scored, draft_text):
    """A v4-shaped attributes block from an event v2/v3 `features` block: one reading per judged
    attribute, word count from the draft snapshot, and no kind."""
    f = scored.get("features") or {}

    def one(key):
        value = f.get(key)
        return None if value is None else [value]

    familiarity, coverage = f.get("sent_count"), f.get("rule_coverage_rating")
    channel = scored.get("channel")
    return {
        "claims_total": one("claims_total"), "claims_unsupported": one("claims_unsupported"),
        "content_latitude": one("latitude_rating"), "stakes": one("stakes_rating"), "kind": None,
        "turn_count": scored.get("turns_before_draft"),
        "familiarity": familiarity, "familiarity_missing": familiarity is None,
        "rule_coverage": coverage, "rule_coverage_missing": coverage is None,
        "word_count": None if draft_text is None else len(sc._plain_text(draft_text).split()),
        "channel": sc.CHANNEL_CLASSES.get(channel, "other") if channel else None,
    }


def _draft_text(draft_id):
    try:
        with open(os.path.join(sc.drafts_dir(), f"{draft_id}.txt"), "r", encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return None


def judge_model(scored):
    return scored.get("judge_model") or sc.LEGACY_JUDGE_MODEL


def gather(drafts, *, on_a_record=False):
    """[{"draft_id", "ts", "attrs", "y", "sha256"}], oldest first: the rows the model fits on and the
    back-test scores. Every resolved draft the current judge scored that has a target, keeping the
    earliest scored row of each draft body. Drafts judged by their own record stay out unless `on_a_record`."""
    rows = []
    for draft_id, d in drafts.items():
        scored = d["scored"]
        if (not scored or not (scored.get("attributes") or (scored.get("v") or 1) >= 2)
                or judge_model(scored) != sc.JUDGE_MODEL):
            continue
        y = scm.settled_target(d)
        ts = sc._parse_ts(scored.get("ts"))
        if ts is None or y is None:
            continue
        attrs = scored.get("attributes") or legacy_attributes(scored, _draft_text(draft_id))
        if sc.left_a_slot(scored) or (scm.record_name(attrs) and not on_a_record):
            continue
        if "voice" not in attrs:
            attrs = {**attrs, "voice": sc.voice(scored.get("channel"), scored.get("account"))}
        rows.append({"draft_id": draft_id, "ts": ts, "attrs": attrs, "y": y, "sha256": scored.get("sha256")})
    return scm.one_per_body(sorted(rows, key=lambda r: r["ts"]))


# --- 2. noise ---

def pooled_noise(events=None):
    """{attribute: noise sd or None}: the pooled within-draft standard deviation of the current
    judge's repeated readings, None until NOISE_MIN_DRAFTS drafts carry two or more."""
    events = events if events is not None else sc.load_events()
    sums = {name: [0.0, 0, 0] for name in scm.JUDGED}
    for e in events:
        if e.get("event") != "scored" or not e.get("attributes") or judge_model(e) != sc.JUDGE_MODEL:
            continue
        for name in scm.JUDGED:
            values = [scm.transform(name, v) for v in scm.readings(e["attributes"], name)]
            if len(values) < 2:
                continue
            mean = sum(values) / len(values)
            acc = sums[name]
            acc[0] += sum((v - mean) ** 2 for v in values)
            acc[1] += len(values) - 1
            acc[2] += 1
    out = {}
    for name, (ss, dof, n) in sums.items():
        out[name] = round(max(math.sqrt(ss / dof), 0.05), 4) if n >= NOISE_MIN_DRAFTS and dof else None
    return out


# --- 3. the fit ---

def value_specs(rows, names):
    """Each value term's transform, center, and scale from the drafts the fit trains on."""
    specs = {}
    for name in names:
        xs = [x for x, _ in (scm.observed_value(r["attrs"], name) for r in rows) if x is not None]
        center = sum(xs) / len(xs) if xs else 0.0
        sd = math.sqrt(sum((x - center) ** 2 for x in xs) / (len(xs) - 1)) if len(xs) > 1 else 0.0
        specs[name] = {"transform": scm.TRANSFORMS[name], "center": round(center, 6),
                       "scale": round(sd, 6) if sd > 1e-9 else 1.0, "n": len(xs), "varies": sd > 1e-9}
    return specs


def design(rows, binary_terms):
    """The binary terms that vary across `rows` (a constant one is the intercept or nothing),
    and their 0/1 rows."""
    matrix = [scm.binary_row(r["attrs"], binary_terms) for r in rows]
    keep = [j for j in range(len(binary_terms)) if 0 < sum(row[j] for row in matrix) < len(rows)]
    return [binary_terms[j] for j in keep], [[row[j] for j in keep] for row in matrix]


def fit(rows, binary_terms, noise, *, values=scm.JUDGED + scm.EXACT, support_flags=scm.FLAG_NAMES, sampler=None, seed=1):
    """Fit the model on `rows` and return the coefficient-file body (everything but the version). `values` names
    its value terms, and `support_flags` the literals `send_confidence_model.support` compares drafts by."""
    import numpy as np
    import pymc as pm

    sampler = {**SAMPLER, **(sampler or {})}
    specs = value_specs(rows, values)
    terms, xb = design(rows, binary_terms)
    value_terms = [name for name in values if specs[name]["varies"]]
    latent_terms = [name for name in value_terms if name in scm.JUDGED and noise.get(name)]
    y = np.array([r["y"] for r in rows])
    n = len(rows)
    base = min(max(y.mean(), 0.02), 0.98)

    columns = []
    with pm.Model():
        for name in value_terms:
            spec = specs[name]
            obs = [scm.observed_value(r["attrs"], name) for r in rows]
            if name in latent_terms:
                idx = np.array([i for i, (x, _) in enumerate(obs) if x is not None])
                mu = pm.Normal(f"mu_{name}", spec["center"], spec["scale"])
                sd = pm.HalfNormal(f"sd_{name}", spec["scale"])
                x = mu + sd * pm.Normal(f"u_{name}", 0, 1, shape=n)
                if len(idx):
                    k = np.array([obs[i][1] for i in idx], dtype=float)
                    pm.Normal(f"obs_{name}", mu=x[idx], sigma=noise[name] / np.sqrt(k),
                              observed=np.array([obs[i][0] for i in idx]))
                columns.append((x - spec["center"]) / spec["scale"])
            else:
                columns.append(np.array([0.0 if x is None else (x - spec["center"]) / spec["scale"]
                                         for x, _ in obs]))

        d = len(terms) + len(value_terms)
        tau0 = EXPECTED_NONZERO / max(d - EXPECTED_NONZERO, 1) * 2 / math.sqrt(n)
        intercept = pm.Normal("intercept", math.log(base / (1 - base)), 1.5)
        z = pm.Normal("z", 0, 1, shape=d)
        lam = pm.HalfCauchy("lam", 1, shape=d)
        tau = pm.HalfCauchy("tau", tau0)
        c2 = pm.InverseGamma("c2", SLAB_DF / 2, SLAB_DF * SLAB_SCALE ** 2 / 2)
        lam_tilde = pm.math.sqrt(c2 * lam ** 2 / (c2 + tau ** 2 * lam ** 2))
        beta = pm.Deterministic("beta", z * tau * lam_tilde)
        stack = [np.array(xb, dtype=float).reshape(n, len(terms))] if terms else []
        stack += [pm.math.stack(columns, axis=1)] if columns else []
        x_all = pm.math.concatenate(stack, axis=1)
        pm.Bernoulli("y", logit_p=intercept + pm.math.dot(x_all, beta), observed=y)
        idata = pm.sample(draws=sampler["draws"], tune=sampler["tune"], chains=sampler["chains"], cores=1,
                          target_accept=sampler["target_accept"], random_seed=seed, progressbar=False,
                          compute_convergence_checks=False, nuts_sampler=NUTS_SAMPLER)

    # PyMC 6 returns DataTree groups; earlier versions return xarray Datasets.
    post, stats = (g.to_dataset() if hasattr(g, "to_dataset") else g
                   for g in (idata.posterior, idata.sample_stats))
    post = post.stack(sample=("chain", "draw"))
    total = post.sizes["sample"]
    pick = np.linspace(0, total - 1, min(MAX_SETS, total)).round().astype(int)
    beta_draws = post["beta"].values.T[pick]
    model = {
        "fitted_at": datetime.datetime.now().astimezone().isoformat(),
        "n": n, "positives": int(y.sum()), "base_rate": round(float(y.mean()), 4),
        "binary_terms": terms, "value_terms": value_terms,
        "values": {name: specs[name] for name in value_terms},
        "latent": {name: {"noise": noise[name],
                          "mu": [round(float(v), 5) for v in post[f"mu_{name}"].values[pick]],
                          "sd": [round(float(v), 5) for v in post[f"sd_{name}"].values[pick]]}
                   for name in latent_terms},
        "intercept": [round(float(v), 5) for v in post["intercept"].values[pick]],
        "beta": [[round(float(v), 5) for v in row] for row in beta_draws],
        "divergences": int(stats["diverging"].sum()),
        "support_rows": [[j for j, v in enumerate(row) if v] for row in xb],
        "support_flags": [dict(zip(support_flags, scm.binary_row(r["attrs"], [[f] for f in support_flags]))) for r in rows],
    }
    model["effects"] = effects(model)
    model["clear_binary"] = [j for j, e in enumerate(model["effects"][:len(terms)]) if e["clear"]]
    return model


def effects(model):
    """Each term's posterior mean and 90% interval on the log-odds scale, binary terms first."""
    names = [scm.term_name(t) for t in model["binary_terms"]] + [f"value:{v}" for v in model["value_terms"]]
    out = []
    for j, name in enumerate(names):
        draws = [row[j] for row in model["beta"]]
        lo, hi = (scm.quantile(draws, q) for q in scm.EFFECT_INTERVAL)
        out.append({"term": name, "mean": round(sum(draws) / len(draws), 4), "lo": round(lo, 4),
                    "hi": round(hi, 4), "clear": lo > 0 or hi < 0})
    return out


# --- gate and screen ---

def split(rows, now):
    """(train, holdout): the holdout is every draft scored in the last HOLDOUT_DAYS, capped at the
    newest half of the drafts."""
    cut = now - datetime.timedelta(days=HOLDOUT_DAYS)
    first_held = next((i for i, r in enumerate(rows) if r["ts"] >= cut), len(rows))
    first_held = max(first_held, len(rows) // 2)
    return rows[:first_held], rows[first_held:]


def predict(model, rows):
    """Each row's mean probability under `model`."""
    out = []
    for r in rows:
        probs = scm.set_probabilities(r["attrs"], model, seed=r["draft_id"])
        out.append(sum(probs) / len(probs))
    return out


def log_loss(ps, ys):
    eps = 1e-6
    return sum(-math.log(min(max(p if y else 1 - p, eps), 1)) for p, y in zip(ps, ys)) / len(ys)


def why_no_fit(rows, train, hold, live):
    """Why these rows can't be fitted and graded yet, or None when they can."""
    if live and len(rows) < GENERATION_MIN_DRAFTS:
        return (f"{sc.JUDGE_MODEL} has judged {len(rows)} resolved drafts; the first fit on its "
                f"readings waits for {GENERATION_MIN_DRAFTS}")
    if not hold or {r["y"] for r in train} != {0, 1}:
        return "the training split needs both a good outcome and a miss, and the holdout a draft"
    return None


def comparison(live, train, hold):
    """What a new fit is graded against (module docstring, step 3): the indexes of the `hold` rows to grade on,
    and the run record's `gate`, `n_gate`, and `live_loss`."""
    fitted_at = sc._parse_ts((live or {}).get("fitted_at"))
    idx = [i for i, r in enumerate(hold) if fitted_at and r["ts"] > fitted_at]
    if live and len(idx) >= GATE_MIN_FRESH:
        ps = predict(live, [hold[i] for i in idx])
        name = f"live model v{live.get('version')} on held-out drafts scored after it was fitted"
    else:
        idx = list(range(len(hold)))
        ps = [sum(r["y"] for r in train) / len(train)] * len(hold)
        name = "training base rate on every held-out draft"
    return idx, {"gate": name, "n_gate": len(idx), "live_loss": round(log_loss(ps, [hold[i]["y"] for i in idx]), 4)}


def gate_result(loss, live_loss):
    """The run record's `candidate_loss` and `shipped`, and `held_back` for a fit that misses the gate."""
    loss = round(loss, 4)
    if loss <= live_loss + GATE_TOLERANCE:
        return {"candidate_loss": loss, "shipped": True}
    return {"candidate_loss": loss, "shipped": False,
            "held_back": f"held-out log loss {loss} is more than {GATE_TOLERANCE} worse than {live_loss}"}


def residual_cells(rows, ps, taken):
    """Three-flag groups the predictions miss: (|z|, literals) for every group of at least
    SCREEN_MIN_DRAFTS drafts whose good-outcome count sits SCREEN_MIN_Z standard errors from the
    predicted count."""
    fv = [scm.flags(r["attrs"]) for r in rows]
    out = []
    for combo in itertools.combinations(scm.FLAG_NAMES, 3):
        members = [i for i, f in enumerate(fv) if all(f[c] for c in combo)]
        if len(members) < SCREEN_MIN_DRAFTS or tuple(sorted(combo)) in taken:
            continue
        observed = sum(rows[i]["y"] for i in members)
        expected = sum(ps[i] for i in members)
        var = sum(ps[i] * (1 - ps[i]) for i in members)
        z = (observed - expected) / math.sqrt(var) if var > 0 else 0.0
        if abs(z) >= SCREEN_MIN_Z:
            out.append((abs(z), list(combo)))
    return sorted(out, reverse=True)


def _gini(ys):
    if not ys:
        return 0.0
    p = sum(ys) / len(ys)
    return 2 * p * (1 - p)


def tree_paths(rows, depth=TREE_DEPTH):
    """Root-to-leaf paths of a greedy Gini tree over the flags, as (|leaf rate - overall rate|,
    literals) for every full-depth leaf holding at least SCREEN_MIN_DRAFTS drafts."""
    fv = [scm.flags(r["attrs"]) for r in rows]
    ys = [r["y"] for r in rows]
    overall = sum(ys) / len(ys) if ys else 0.0
    out = []

    def grow(members, path):
        if len(path) == depth:
            if len(members) >= SCREEN_MIN_DRAFTS:
                rate = sum(ys[i] for i in members) / len(members)
                out.append((abs(rate - overall), path))
            return
        best = None
        used = {lit.lstrip("!") for lit in path}
        for flag in scm.FLAG_NAMES:
            if flag in used:
                continue
            yes = [i for i in members if fv[i][flag]]
            no = [i for i in members if not fv[i][flag]]
            if len(yes) < TREE_MIN_LEAF or len(no) < TREE_MIN_LEAF:
                continue
            impurity = (len(yes) * _gini([ys[i] for i in yes]) + len(no) * _gini([ys[i] for i in no])) / len(members)
            if best is None or impurity < best[0]:
                best = (impurity, flag, yes, no)
        if best is None:
            return
        _, flag, yes, no = best
        grow(yes, path + [flag])
        grow(no, path + [f"!{flag}"])

    grow(list(range(len(rows))), [])
    return sorted(out, reverse=True)


def screen(rows, ps, terms):
    """Up to MAX_PROPOSALS new three-literal clusters, residual cells first, then tree leaves."""
    taken = {tuple(sorted(t)) for t in terms}
    proposals = []
    for _, literals in residual_cells(rows, ps, taken) + tree_paths(rows):
        key = tuple(sorted(literals))
        if key in taken or len(proposals) >= MAX_PROPOSALS:
            continue
        taken.add(key)
        proposals.append(literals)
    return proposals


def _is_cluster(term):
    return len(term) >= 3


def _retired(term):
    """True when a term reads a retired flag, which a new fit leaves out."""
    return any(lit.lstrip("!") in scm.RETIRED_FLAGS for lit in term)


# --- back-test and versions ---

def verdicts(model, rows):
    """Each row's stage-time score under `model`, seeded with the body hash as stage-time scoring
    is, so a verdict is what the model would say of that draft today."""
    return [scm.score(r["attrs"], model, seed=r["sha256"]) for r in rows]


def backtest(live, candidate, rows):
    """{"n", "kinds", "protected", "lost"}: the drafts scored; for each kind either model passes
    a kept draft of (module docstring, step 5), how many each passes; how many kept drafts the
    live model passes in all; and each of those the candidate fails. All but `n` are empty with
    no live model."""
    kinds, lost = {}, []
    if live:
        for r, old, new in zip(rows, verdicts(live, rows), verdicts(candidate, rows)):
            if r["y"] == 0 or not (old["auto_send"] or new["auto_send"]):
                continue
            kind = scm._kind_label(r["attrs"]) or "unlabeled"
            counts = kinds.setdefault(kind, {"live": 0, "new": 0})
            counts["live"] += old["auto_send"]
            counts["new"] += new["auto_send"]
            if old["auto_send"] and not new["auto_send"]:
                lost.append({"draft_id": r["draft_id"], "kind": kind,
                             "old": {"floor": old["floor"], "support": old["support"]},
                             "new": {"floor": new["floor"], "support": new["support"]}})
    return {"n": len(rows), "kinds": kinds, "protected": sum(c["live"] for c in kinds.values()), "lost": lost}


def pass_counts(model, rows):
    """{"kinds", "clusters"}: for each kind and each cluster in `model`, how many of `rows` the
    model passes and how many of those Russell kept. A draft judged by its own record counts under
    its record name (`send_confidence_model.record_name`) in place of its kind, and for no cluster,
    since its verdict comes from its record. A record with drafts in `rows` is listed even when none pass."""
    passed = [r for r, v in zip(rows, verdicts(model, rows)) if v["auto_send"]]
    fitted = [r for r in passed if not scm.record_name(r["attrs"])]

    def tally(members):
        return {"passed": len(members), "kept": sum(r["y"] for r in members)}

    def count(term):
        return tally([r for r in fitted if scm.binary_row(r["attrs"], [term])[0]])

    kinds = {k: count([f"kind:{k}"]) for k in scm.MESSAGE_KINDS}
    for name in sorted({scm.record_name(r["attrs"]) for r in rows} - {None}):
        kinds[name] = tally([r for r in passed if scm.record_name(r["attrs"]) == name])
    return {"kinds": kinds,
            "clusters": {scm.term_name(t): count(t) for t in model["binary_terms"] if _is_cluster(t)}}


def next_version(live):
    """One above the highest model version on disk, so every version file stays."""
    names = os.listdir(model_dir()) if os.path.isdir(model_dir()) else []
    found = [int(m.group(1)) for m in (re.fullmatch(r"model-v(\d+)\.json", n) for n in names) if m]
    return max(found + [(live or {}).get("version") or 0]) + 1


# --- one run ---

def run(*, now=None, dry_run=False, fit_fn=None, sampler=None):
    """One weekly refit. Returns the run record, which it also appends to refit-runs.jsonl unless
    `dry_run`; writes the next model version when the new fit passes the gate and the back-test."""
    fit_fn = fit_fn or fit
    now = now or datetime.datetime.now().astimezone()
    rows, own = gather(sc.fold_drafts()), scm.record_rows(sc.fold_drafts(sc.load_events(sc.EVERY_LOG)))
    noise = pooled_noise()
    live = _live_model()
    clusters = _read_json(proposals_path(), {}) or {}
    proposed, rejected = [t for t in clusters.get("proposed", []) if not _retired(t)], clusters.get("rejected", [])
    record = {"ts": now.isoformat(), "dry_run": dry_run, "n": len(rows),
              "positives": sum(r["y"] for r in rows), "noise": noise, "judge_model": sc.JUDGE_MODEL,
              "live_version": (live or {}).get("version"), "shipped": False, "cluster_verdicts": []}

    train, hold = split(rows, now)
    record.update(n_train=len(train), n_holdout=len(hold),
                  holdout_from=hold[0]["ts"].isoformat() if hold else None)
    skipped = why_no_fit(rows, train, hold, live)
    if skipped:
        record["skipped"] = skipped
    else:
        ys = [r["y"] for r in hold]
        gate, against = comparison(live, train, hold)
        record.update(against)

        confirmed = [t for t in (live or {}).get("binary_terms", []) if _is_cluster(t) and not _retired(t)]
        terms_a = scm.default_binary_terms() + confirmed
        fits = {}

        def held_out(terms):
            key = json.dumps(terms)
            if key not in fits:
                m = fit_fn(train, terms, noise, sampler=sampler)
                fits[key] = (m, predict(m, hold))
            return fits[key]

        def loss(ps, idx=None):
            idx = range(len(hold)) if idx is None else idx
            return log_loss([ps[i] for i in idx], [ys[i] for i in idx])

        _, ps_a = held_out(terms_a)
        passed = []
        if proposed:
            model_b, ps_b = held_out(terms_a + proposed)
            loss_a, loss_b = loss(ps_a), loss(ps_b)
            by_name = {e["term"]: e for e in model_b["effects"]}
            for cluster in proposed:
                effect = by_name.get(scm.term_name(cluster))
                kept = bool(effect and effect["clear"] and loss_b <= loss_a)
                record["cluster_verdicts"].append({"cluster": scm.term_name(cluster), "kept": kept, "effect": effect,
                                                   "loss_with": round(loss_b, 4), "loss_without": round(loss_a, 4)})
                (passed if kept else rejected).append(cluster)
        candidate_terms = terms_a + passed
        candidate, ps_c = held_out(candidate_terms)
        record.update(gate_result(loss(ps_c, gate), record["live_loss"]))
        record["candidate_divergences"] = candidate.get("divergences")
        record["effects"] = [e for e in candidate["effects"] if e["clear"]]
        if record["shipped"]:
            model = fit_fn(rows, candidate_terms, noise, sampler=sampler)
            record["backtest"] = backtest(live, model, rows)
            short = [f"{kind} {c['new']} against {c['live']}"
                     for kind, c in sorted(record["backtest"]["kinds"].items()) if c["new"] < c["live"]]
            if short:
                record["shipped"] = False
                record["held_back"] = ("in the back-test the new fit passes fewer kept drafts than the live model "
                                       "for " + ", ".join(short))
        # A cluster that passed stays proposed until a fit carrying it ships.
        proposed = [] if record["shipped"] else passed

        if record["shipped"]:
            model["version"] = next_version(live)
            model["judge_model"] = sc.JUDGE_MODEL
            model["holdout"] = {"loss": record["candidate_loss"], "live_loss": record["live_loss"],
                                "n": len(gate), "gate": record["gate"], "from": record["holdout_from"]}
            record["version"] = model["version"]
            record["divergences"] = model["divergences"]
            record["effects"] = [e for e in model["effects"] if e["clear"]]
            if not dry_run:
                _write_json(os.path.join(model_dir(), f"model-v{model['version']}.json"), model)
                _write_json(sc.model_path(), model)
            live = model

    if live:
        record["passes"] = pass_counts({**live, "records": scm.records(own)}, rows + own)
    screen_rows = train or rows
    if screen_rows:
        ps = (predict(live, screen_rows) if live
              else [sum(r["y"] for r in screen_rows) / len(screen_rows)] * len(screen_rows))
        taken = (live or {}).get("binary_terms", []) + proposed + rejected
        proposed = proposed + screen(screen_rows, ps, taken)
    record["proposed"] = [scm.term_name(c) for c in proposed]
    if not dry_run:
        _write_json(proposals_path(), {"proposed": proposed, "rejected": rejected})
        _append_run(record)
    return record


# --- pull requests ---

def bands(ps, ys):
    """[{"from", "to", "n", "predicted", "merged"}]: for each of BANDS, how many pull requests the model put in it,
    the mean of what it predicted for them, and how many merged as they were."""
    out = []
    for lo, hi in BANDS:
        inside = [(p, y) for p, y in zip(ps, ys) if lo <= p < hi or p == hi == 1]
        out.append({"from": lo, "to": hi, "n": len(inside), "merged": sum(y for _, y in inside),
                    "predicted": round(sum(p for p, _ in inside) / len(inside), 4) if inside else None})
    return out


def _fit_pull_requests(now, dry_run, fit_fn, sampler):
    # The digest marks a pull request seen in the messages' log.
    events = cc.load_events() + [e for e in sc.load_events() if e.get("event") == "seen"]
    rows = gather({d["scored"]["draft_id"]: d for d in cc.scored_prs(events).values()}, on_a_record=True)
    live = _live_model(cc.CODE)
    train, newer = split(rows, now)

    def unrecorded(members):
        return [r for r in members if not scm.record_name(r["attrs"])]

    base, hold = unrecorded(train), unrecorded(newer)
    record = {"n": len(rows), "merged_as_is": sum(r["y"] for r in rows), "judge_model": sc.JUDGE_MODEL,
              "live_version": (live or {}).get("version"), "n_train": len(train), "n_holdout": len(hold),
              "holdout_from": hold[0]["ts"].isoformat() if hold else None, "shipped": False}
    skipped = why_no_fit(rows, base, hold, live)
    if not skipped and len(hold) < GATE_MIN_FRESH:
        skipped = f"{len(hold)} held-out pull requests have no record, and the gate needs {GATE_MIN_FRESH}"
    if skipped:
        return {**record, "skipped": skipped}

    terms, noise = scm.pr_binary_terms(rows, cc.CODE_KINDS), pooled_noise(events)
    shape = {"values": scm.PR_VALUES, "support_flags": [t[0] for t in terms], "sampler": sampler}
    gate, against = comparison(live, base, hold)
    model = fit_fn(train, terms, noise, **shape)
    scores, ys = verdicts(model, hold), [r["y"] for r in hold]
    ps, passed = [v["probability"] for v in scores], [y for v, y in zip(scores, ys) if v["auto_send"]]
    record.update(against, candidate_divergences=model["divergences"], bands=bands(ps, ys),
                  passes={"passed": len(passed), "kept": sum(passed)})
    record.update(gate_result(log_loss([ps[i] for i in gate], [ys[i] for i in gate]), record["live_loss"]))
    if record["shipped"]:
        model = fit_fn(rows, terms, noise, **shape)
        model.update(version=(record["live_version"] or 0) + 1, judge_model=sc.JUDGE_MODEL)
        record["version"] = model["version"]
        if not dry_run:
            _write_json(sc.model_path(cc.CODE), model)
    record["drift"] = next((e for e in model["effects"] if e["term"] == "drifted"), None)
    record["effects"] = [e for e in model["effects"] if e["clear"]]
    return record


def run_pull_requests(*, now=None, dry_run=False, fit_fn=None, sampler=None):
    """The pull requests' half of a weekly refit (module docstring). Returns its run record, which it also appends
    to pr-refit-runs.jsonl unless `dry_run`. The record follows the messages' field names, with `merged_as_is` for
    `positives`, and adds, over the held-out PRs: `bands`, and `passes`, how many the auto-send test would pass and how many of those merged as they
    were. `drift` is the effect of no longer making the accepted rule, clear or not, null while no PR it was
    fitted on drifted. `effects` and `drift` come from the fit on every PR when that fit shipped, else from the training
    split's. A failure is the record's `error`."""
    now = now or datetime.datetime.now().astimezone()
    record = {"ts": now.isoformat(), "dry_run": dry_run}
    try:
        record.update(_fit_pull_requests(now, dry_run, fit_fn or fit, sampler))
    except Exception as e:
        traceback.print_exc()
        record.update(shipped=False, error=f"{type(e).__name__}: {e}")
    if not dry_run:
        _append_run(record, cc.CODE)
    return record


def main():
    argv = sys.argv[1:]
    dry_run = "--dry-run" in argv
    try:
        record = run(dry_run=dry_run)
    except Exception as e:
        # The weekly report shows the last line a failed refit printed, and PyMC's warnings can
        # land after a traceback, so the cause is printed last.
        traceback.print_exc()
        print(f"send-confidence refit failed: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    if "--json" in argv:
        print(json.dumps({**record, "pull_requests": run_pull_requests(dry_run=dry_run)}, indent=2))
        return 0
    print(f"send-confidence refit{' (dry run - nothing written)' if record['dry_run'] else ''}: "
          f"{record['n']} resolved drafts, {record['positives']} good outcomes; "
          f"trained on {record['n_train']}, held out {record['n_holdout']}")
    if record.get("skipped"):
        print(f"no fit: {record['skipped']}")
    else:
        print(f"held-out log loss: new {record['candidate_loss']}, live {record['live_loss']} -> "
              f"{'shipped as v' + str(record['version']) if record['shipped'] else 'kept the live model'}")
        if record.get("backtest", {}).get("kinds"):
            bt = record["backtest"]
            print(f"back-test: {bt['n']} drafts; the live model passes {bt['protected']} kept drafts, and the new "
                  f"fit fails {len(bt['lost'])} of those")
            for kind, c in sorted(bt["kinds"].items()):
                print(f"  kept {kind} drafts passed: live {c['live']}, new {c['new']}")
        if "held_back" in record:
            print(f"held back: {record['held_back']}")
        for d in record.get("backtest", {}).get("lost", []):
            print(f"  lost {d['draft_id']} ({d['kind']}): floor {d['old']['floor']} -> {d['new']['floor']}, "
                  f"support {d['old']['support']} -> {d['new']['support']}")
        for v in record["cluster_verdicts"]:
            print(f"  cluster {v['cluster']}: {'kept' if v['kept'] else 'rejected'}")
        for e in record.get("effects", []):
            print(f"  clear effect {e['term']}: {e['mean']:+.2f} [{e['lo']:+.2f}, {e['hi']:+.2f}]")
    for name in record["proposed"]:
        print(f"  proposed for next week: {name}")
    sys.stdout.flush()
    print(f"pull requests: {json.dumps(run_pull_requests(dry_run=dry_run))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
