"""Tests for the send-confidence model terms (send_confidence_model.py) and the weekly refit
(refit.py).

The log is pointed at a per-test temp dir through SEND_CONFIDENCE_DIR. Every refit test but the
last swaps the PyMC fit for a stub, so the gate, the screen, and the files it writes run without
PyMC; the last one runs a small real fit and skips when PyMC isn't installed.
"""
import datetime
import importlib.util
import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import refit  # noqa: E402
import send_confidence as sc  # noqa: E402
import send_confidence_model as scm  # noqa: E402

NOW = datetime.datetime(2026, 12, 1, 12, 0, tzinfo=datetime.timezone.utc)


@pytest.fixture(autouse=True)
def _isolated_env(tmp_path, monkeypatch):
    monkeypatch.setenv("SEND_CONFIDENCE_DIR", str(tmp_path / "data"))


def _attrs(**overrides):
    attrs = {"claims_total": [1, 1, 2], "claims_unsupported": [0, 0, 0], "content_latitude": [2, 2, 3],
             "stakes": [2, 1, 2], "kind": {"label": "thanks-ack", "agreement": 3}, "turn_count": 0,
             "familiarity": 6, "familiarity_missing": False, "rule_coverage": 4,
             "rule_coverage_missing": False, "word_count": 40, "channel": "slack", "voice": "personal"}
    attrs.update(overrides)
    return attrs


def _model(binary_terms, beta, intercept=0.0, *, value_terms=(), values=None, latent=None,
           clear=(), support_rows=None):
    sets = len(beta)
    return {"version": 1, "binary_terms": binary_terms, "value_terms": list(value_terms),
            "values": values or {}, "latent": latent or {}, "intercept": [intercept] * sets,
            "beta": beta, "clear_binary": list(clear), "support_rows": support_rows or []}


def _seed(draft_id, ts, attrs, outcome, judge=sc.JUDGE_MODEL, sha256=None):
    sc._append_event({"event": "scored", "v": 6, "draft_id": draft_id, "ts": ts.isoformat(),
                      "sha256": sha256 or draft_id, "channel": "slack", "attributes": attrs, "judge_model": judge})
    sc._append_event({"event": "outcome", "v": 2, "draft_id": draft_id,
                      "ts": (ts + datetime.timedelta(hours=1)).isoformat(), **outcome})


SENT = {"disposition": "sent-as-is", "edit_distance": 0.0}
EDITED = {"disposition": "edited", "edit_distance": 0.3}


# --- the target ---

@pytest.mark.parametrize("outcome,expected", [
    ({"disposition": "sent-as-is", "edit_distance": 0.0}, 1),
    ({"disposition": "edited", "edit_distance": 0.04}, 1),
    ({"disposition": "edited", "edit_distance": 0.2}, 0),
    ({"disposition": "edited", "edit_distance": None}, None),
    ({"disposition": "edited", "edit_distance": 0.4, "material": False}, 1),
    ({"disposition": "edited", "edit_distance": 0.02, "material": True}, 0),
    ({"disposition": "sent-as-is", "edit_distance": 0.005, "material": True}, 0),
    ({"disposition": "sent-as-is", "edit_distance": 0.0, "material": True}, 1),
    ({"disposition": "edited", "edit_distance": None, "material": False}, None),
    ({"disposition": "discarded", "reason": "the tone was off"}, 0),
    ({"disposition": "discarded", "reason": "Russell replied by phone instead"}, None),
    ({"disposition": "discarded", "reason": None, "moot": True}, None),
    ({"disposition": "discarded", "reason": "rewrote it himself, too formal", "moot": False}, 0),
    ({"disposition": "discarded", "reason": None, "source": "sweep"}, None),
    ({"disposition": "superseded"}, None),
    ({"disposition": "superseded", "feedback": None}, None),
    ({"disposition": "superseded", "feedback": False}, None),
    ({"disposition": "superseded", "feedback": True}, 0),
    ({"disposition": "auto-sent"}, None),
    ({"disposition": "merged-as-is"}, 1),
    ({"disposition": "changed"}, 0),
    (None, None),
])
def test_target(outcome, expected):
    assert scm.target(outcome) == expected


@pytest.mark.parametrize("outcome,expected", [
    (None, "pending"),
    ({"disposition": "auto-sent"}, "auto-sent"),
    ({"disposition": "sent-as-is", "edit_distance": 0.0}, "as-is"),
    ({"disposition": "edited", "edit_distance": 0.04}, "near"),
    ({"disposition": "edited", "edit_distance": 0.3}, "edited"),
    ({"disposition": "edited", "edit_distance": 0.3, "material": False}, "near"),
    ({"disposition": "edited", "edit_distance": 0.03, "material": True}, "edited"),
    ({"disposition": "edited", "edit_distance": None}, "unmeasured"),
    ({"disposition": "discarded", "reason": "the tone was off"}, "discard-wording"),
    ({"disposition": "discarded", "reason": None, "source": "sweep"}, "discard-route"),
    ({"disposition": "superseded"}, "superseded"),
    ({"disposition": "superseded", "feedback": False}, "superseded"),
    ({"disposition": "superseded", "feedback": True}, "edited"),
    ({"disposition": "merged-as-is"}, "as-is"),
    ({"disposition": "changed"}, "edited"),
])
def test_outcome_class(outcome, expected):
    assert scm.outcome_class(outcome) == expected


# --- terms ---

def test_flags_read_the_low_median_and_the_cuts():
    f = scm.flags(_attrs(claims_total=[3, 2, 2], content_latitude=[3, 2, 3]))
    assert f["few_claims"] == 1
    assert f["low_latitude"] == 0
    assert f["familiar"] == 1 and f["high_coverage"] == 1 and f["short"] == 1
    assert f["slack"] == 1 and f["familiarity_missing"] == 0


def test_missing_attribute_leaves_flag_off_and_marker_on():
    f = scm.flags(_attrs(familiarity=None, familiarity_missing=True, content_latitude=None))
    assert f["familiar"] == 0 and f["familiarity_missing"] == 1
    assert f["low_latitude"] == 0


def test_binary_row_evaluates_conjunctions_negations_and_kind():
    terms = [["slack", "short"], ["!slack"], ["kind:thanks-ack"], ["kind:decline"], ["few_claims", "!familiar"]]
    assert scm.binary_row(_attrs(), terms) == [1, 0, 1, 0, 0]


def test_default_terms_are_flags_pairs_and_kinds():
    terms = scm.default_binary_terms()
    assert len(terms) == 15 + 105 + 6
    assert ["kind:reaction"] not in terms
    assert not any("few_claims" in t or "slack" in t for t in terms)
    assert ["personal"] in terms


def test_personal_flag_reads_the_voice_and_an_older_models_slack_term_still_scores():
    assert scm.flags(_attrs(voice="personal"))["personal"] == 1
    assert scm.flags(_attrs(voice="isc"))["personal"] == 0
    assert scm.flags(_attrs(voice=None))["personal"] == 0
    model = _model([["slack"]], [[2.0]])
    assert scm.set_probabilities(_attrs(channel="slack"), model)[0] == pytest.approx(scm._sigmoid(2.0))
    assert scm.set_probabilities(_attrs(channel="email"), model)[0] == 0.5


def test_a_new_fit_leaves_the_total_claim_count_out():
    specs = refit.value_specs([{"attrs": _attrs(claims_total=[n]), "y": 1} for n in (1, 4, 9)], scm.JUDGED + scm.EXACT)
    assert "claims_total" not in specs
    assert "claims_total" not in refit.pooled_noise([])


def test_a_model_fitted_before_the_retirement_still_reads_the_total_claim_count():
    values = {"claims_total": {"transform": "raw", "center": 2.0, "scale": 1.0}}
    model = _model([["few_claims"]], [[1.0, 1.0]], value_terms=["claims_total"], values=values)
    # few_claims adds 1 to the log-odds, and the claim count adds its distance from the center.
    assert scm.set_probabilities(_attrs(claims_total=[2, 2, 2]), model)[0] == pytest.approx(scm._sigmoid(1.0))
    assert scm.set_probabilities(_attrs(claims_total=[6]), model)[0] == pytest.approx(scm._sigmoid(4.0))


def test_placeholder_flag_reads_only_a_true_placeholder():
    assert scm.flags(_attrs(placeholder=True))["placeholder"] == 1
    assert scm.flags(_attrs(placeholder=False))["placeholder"] == 0
    assert scm.flags(_attrs())["placeholder"] == 0


# --- scoring ---

def test_score_is_the_mean_and_floor_across_sets():
    model = _model([["slack"]], [[0.0], [2.0], [-2.0], [0.0]])
    result = scm.score(_attrs(), model)
    assert result["probability"] == 0.5
    assert result["floor"] < 0.2
    assert result["auto_send"] is False


def test_support_counts_drafts_sharing_the_clear_terms():
    model = _model([["slack"], ["short"]], [[5.0, 0.0]] * 3, clear=[0],
                   support_rows=[[0]] * 21 + [[1]] * 30)
    result = scm.score(_attrs(), model)
    assert result["support"] == 21
    assert result["auto_send"] is True


def test_support_without_clear_terms_counts_drafts_with_identical_flags():
    model = _model([["slack"]], [[0.0]], support_rows=[[0]] * 40)
    model["support_flags"] = [scm.flags(_attrs())] * 3 + [scm.flags(_attrs(word_count=300))] * 30
    assert scm.score(_attrs(), model)["support"] == 3


def test_support_compares_only_the_flags_the_model_was_fitted_with():
    model = _model([["slack"]], [[0.0]], support_rows=[[0]] * 40)
    older = {k: v for k, v in scm.flags(_attrs()).items() if k != "personal"}
    model["support_flags"] = [older] * 3
    assert scm.score(_attrs(placeholder=False), model)["support"] == 3


def test_exact_value_term_is_standardized_and_missing_sits_at_center():
    values = {"word_count": {"transform": "log1p", "center": 0.0, "scale": 1.0}}
    model = _model([], [[1.0]], value_terms=["word_count"], values=values)
    import math
    assert scm.set_probabilities(_attrs(word_count=0), model) == [0.5]
    assert scm.set_probabilities(_attrs(word_count=None), model) == [0.5]
    assert scm.set_probabilities(_attrs(word_count=2), model)[0] == pytest.approx(1 / (1 + math.exp(-math.log(3))))


def test_latent_value_shrinks_toward_the_population_with_noise():
    values = {"stakes": {"transform": "raw", "center": 3.0, "scale": 1.0}}
    latent = {"stakes": {"noise": 1.0, "mu": [3.0] * 400, "sd": [1.0] * 400}}
    model = _model([], [[1.0]] * 400, value_terms=["stakes"], values=values, latent=latent)
    one = scm.set_probabilities(_attrs(stakes=[5]), model, seed=1)
    three = scm.set_probabilities(_attrs(stakes=[5, 5, 5]), model, seed=1)
    # Three readings pull the latent value further from the population mean than one does.
    assert sum(three) / 400 > sum(one) / 400 > 0.5


# --- the refit ---

def test_legacy_attributes_take_single_readings_and_word_count_from_the_snapshot():
    scored = {"v": 2, "channel": "gmail", "turns_before_draft": 1,
              "features": {"stakes_rating": 2, "latitude_rating": 3, "claims_total": 4,
                           "claims_unsupported": 1, "sent_count": None, "rule_coverage_rating": 4}}
    attrs = refit.legacy_attributes(scored, "<p>three short words</p>")
    assert attrs["stakes"] == [2] and attrs["content_latitude"] == [3] and attrs["claims_total"] == [4]
    assert attrs["familiarity_missing"] is True and attrs["rule_coverage"] == 4
    assert attrs["word_count"] == 3 and attrs["channel"] == "email" and attrs["kind"] is None


def test_gather_skips_v1_routing_discards_and_unattributed_supersessions():
    ts = NOW - datetime.timedelta(days=40)
    _seed("d-ok", ts, _attrs(), SENT)
    _seed("d-route", ts, _attrs(), {"disposition": "discarded", "reason": "answered directly in person"})
    _seed("d-super", ts, _attrs(), {"disposition": "superseded"})
    _seed("d-super-own", ts, _attrs(), {"disposition": "superseded", "feedback": False})
    _seed("d-super-fb", ts, _attrs(), {"disposition": "superseded", "feedback": True})
    sc._append_event({"event": "scored", "v": 1, "draft_id": "d-v1", "ts": ts.isoformat(), "features": {}})
    sc._append_event({"event": "outcome", "draft_id": "d-v1", "ts": ts.isoformat(), **SENT})
    assert [r["draft_id"] for r in refit.gather(sc.fold_drafts())] == ["d-ok", "d-super-fb"]


def test_gather_keeps_only_the_current_judges_drafts():
    ts = NOW - datetime.timedelta(days=40)
    _seed("d-now", ts, _attrs(), SENT)
    _seed("d-old", ts, _attrs(), SENT, judge="claude-older-judge")
    sc._append_event({"event": "scored", "v": 5, "draft_id": "d-unnamed", "ts": ts.isoformat(), "attributes": _attrs()})
    sc._append_event({"event": "outcome", "draft_id": "d-unnamed", "ts": ts.isoformat(), **SENT})
    expected = ["d-now", "d-unnamed"] if sc.JUDGE_MODEL == sc.LEGACY_JUDGE_MODEL else ["d-now"]
    assert [r["draft_id"] for r in refit.gather(sc.fold_drafts())] == expected


def test_gather_leaves_out_a_draft_that_held_a_slot():
    ts = NOW - datetime.timedelta(days=40)
    _seed("d-older", ts, _attrs(), SENT)
    _seed("d-unsnapped", ts, _attrs(), SENT)
    _seed("d-measured", ts, _attrs(placeholder=False), SENT)
    _seed("d-slot", ts, _attrs(placeholder=True), SENT)
    os.makedirs(sc.drafts_dir(), exist_ok=True)
    for draft_id in ("d-older", "d-measured"):
        with open(os.path.join(sc.drafts_dir(), f"{draft_id}.txt"), "w", encoding="utf-8") as fh:
            fh.write("Thanks for the update. [PERSONAL NOTE]")
    assert sorted(r["draft_id"] for r in refit.gather(sc.fold_drafts())) == ["d-measured", "d-unsnapped"]


def test_gather_reads_an_older_drafts_voice_from_its_mailbox():
    ts = NOW - datetime.timedelta(days=40)
    _seed("d-older", ts, {k: v for k, v in _attrs().items() if k != "voice"}, SENT)
    _seed("d-measured", ts, _attrs(voice="personal"), SENT)
    rows = {r["draft_id"]: r["attrs"] for r in refit.gather(sc.fold_drafts())}
    assert rows["d-older"]["voice"] == "isc"
    assert rows["d-measured"]["voice"] == "personal"


def test_pooled_noise_needs_enough_drafts():
    events = [{"event": "scored", "attributes": _attrs(stakes=[2, 3, 4]), "judge_model": sc.JUDGE_MODEL}
              for _ in range(refit.NOISE_MIN_DRAFTS)]
    noise = refit.pooled_noise(events)
    assert noise["stakes"] == 1.0
    assert noise["claims_unsupported"] == 0.05
    assert refit.pooled_noise(events[:-1])["stakes"] is None
    other = [{**e, "judge_model": "claude-older-judge"} for e in events]
    assert refit.pooled_noise(other)["stakes"] is None


def test_split_holds_out_the_last_four_weeks_capped_at_half():
    rows = [{"ts": NOW - datetime.timedelta(days=d)} for d in (100, 90, 80, 70, 60, 20, 10, 5)]
    train, hold = refit.split(rows, NOW)
    assert len(train) == 5 and len(hold) == 3
    young = [{"ts": NOW - datetime.timedelta(days=d)} for d in (30, 20, 10, 5)]
    train, hold = refit.split(young, NOW)
    assert len(train) == 2 and len(hold) == 2


def test_tree_paths_find_a_three_flag_cluster():
    rows = []
    for i in range(84):
        hit = i < 20
        attrs = _attrs(voice="personal" if hit or i % 2 else "isc", word_count=40 if hit or (i // 2) % 2 else 200,
                       stakes=[1] if hit or (i // 4) % 2 else [5])
        rows.append({"attrs": attrs, "y": int(hit)})
    paths = refit.tree_paths(rows)
    assert paths and set(paths[0][1]) == {"personal", "short", "low_stakes"}


class StubFit:
    """Stands in for the PyMC fit: every fit predicts `p` for every draft, and a cluster term gets
    `cluster_effect`."""

    def __init__(self, p, cluster_effect=None):
        self.p, self.cluster_effect, self.calls = p, cluster_effect, []

    def __call__(self, rows, terms, noise, sampler=None, **shape):
        import math
        self.calls.append((len(rows), len(terms)))
        effects = [{"term": scm.term_name(t), "mean": 0.0, "lo": -1.0, "hi": 1.0, "clear": False} for t in terms]
        for e, t in zip(effects, terms):
            if len(t) >= 3 and self.cluster_effect:
                e.update(self.cluster_effect)
        return {"n": len(rows), "binary_terms": terms, "value_terms": [], "values": {}, "latent": {},
                "intercept": [math.log(self.p / (1 - self.p))], "beta": [[0.0] * len(terms)],
                "clear_binary": [], "support_rows": [], "effects": effects, "divergences": 0}


def _seed_history():
    for i in range(30):
        ts = NOW - datetime.timedelta(days=60 - i * 2)
        _seed(f"d-{i:02d}", ts, _attrs(word_count=40 + i), SENT if i % 4 == 0 else EDITED)


def _write(path, doc):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh)


def _clusters():
    with open(refit.proposals_path(), encoding="utf-8") as fh:
        return json.load(fh)


def test_gather_keeps_one_row_per_draft_body():
    ts = NOW - datetime.timedelta(days=40)
    for draft_id, offset in (("d-first", 0), ("d-second", 1)):
        sc._append_event({"event": "scored", "v": 6, "draft_id": draft_id, "sha256": "same",
                          "ts": (ts + datetime.timedelta(hours=offset)).isoformat(), "attributes": _attrs(),
                          "judge_model": sc.JUDGE_MODEL})
        sc._append_event({"event": "outcome", "draft_id": draft_id, "ts": ts.isoformat(), **SENT})
    assert [r["draft_id"] for r in refit.gather(sc.fold_drafts())] == ["d-first"]


def test_run_ships_a_fit_within_tolerance_and_writes_the_model():
    _seed_history()
    stub = StubFit(0.25)
    record = refit.run(now=NOW, fit_fn=stub)
    assert record["shipped"] is True and record["version"] == 1
    assert record["gate"] == "training base rate on every held-out draft"
    assert stub.calls[-1][0] == 30
    with open(sc.model_path(), encoding="utf-8") as fh:
        model = json.load(fh)
    assert model["version"] == 1 and model["holdout"]["n"] == record["n_holdout"]
    assert os.path.isfile(os.path.join(refit.model_dir(), "model-v1.json"))
    with open(refit.runs_path(), encoding="utf-8") as fh:
        assert json.loads(fh.readline())["version"] == 1


def test_run_keeps_the_live_model_when_the_fit_loses():
    _seed_history()
    record = refit.run(now=NOW, fit_fn=StubFit(0.9))
    assert record["shipped"] is False
    assert "effects" in record
    assert not os.path.isfile(sc.model_path())


def test_gate_grades_the_live_model_only_on_drafts_scored_after_it(monkeypatch):
    _seed_history()
    monkeypatch.setattr(refit, "GATE_MIN_FRESH", 2)
    live = StubFit(0.25)([], [], {})
    live.update(version=4, fitted_at=(NOW - datetime.timedelta(days=9)).isoformat())
    _write(sc.model_path(), live)
    record = refit.run(now=NOW, fit_fn=StubFit(0.25), dry_run=True)
    assert record["gate"].startswith("live model v4")
    assert record["n_gate"] == 4
    assert record["shipped"] is True and record["version"] == 5


def test_a_new_judge_waits_for_enough_drafts_before_replacing_the_live_model():
    for i in range(refit.GENERATION_MIN_DRAFTS - 1):
        _seed(f"d-{i:02d}", NOW - datetime.timedelta(days=30 - i), _attrs(), SENT if i % 3 == 0 else EDITED)
    _write(sc.model_path(), {**StubFit(0.25)([], [], {}), "version": 1})
    stub = StubFit(0.25)
    record = refit.run(now=NOW, fit_fn=stub, dry_run=True)
    assert record["skipped"].startswith(sc.JUDGE_MODEL) and record["shipped"] is False
    assert stub.calls == []
    assert record["judge_model"] == sc.JUDGE_MODEL


def test_dry_run_writes_nothing():
    _seed_history()
    record = refit.run(now=NOW, fit_fn=StubFit(0.25), dry_run=True)
    assert record["shipped"] is True
    assert not os.path.exists(os.path.join(sc.data_dir(), "model"))
    assert not os.path.isfile(refit.runs_path())


def test_a_clear_cluster_ships_with_the_fit_and_leaves_the_proposals():
    _seed_history()
    cluster = ["personal", "short", "low_stakes"]
    _write(refit.proposals_path(), {"proposed": [cluster], "rejected": []})
    record = refit.run(now=NOW, fit_fn=StubFit(0.25, {"lo": 0.2, "hi": 1.5, "clear": True}))
    assert record["cluster_verdicts"][0]["kept"] is True and record["shipped"] is True
    with open(sc.model_path(), encoding="utf-8") as fh:
        assert cluster in json.load(fh)["binary_terms"]
    assert cluster not in _clusters()["proposed"]


def test_a_new_fit_drops_clusters_that_read_a_retired_flag():
    _seed_history()
    retired = ["few_claims", "short", "familiar"]
    _write(sc.model_path(), {**_model([["short"], retired], [[0.0, 0.0]]), "version": 3})
    _write(refit.proposals_path(), {"proposed": [["!few_claims", "short", "low_stakes"]], "rejected": []})
    seen = []
    stub = StubFit(0.25)

    def fit_fn(rows, terms, noise, sampler=None):
        seen.extend(terms)
        return stub(rows, terms, noise, sampler)

    refit.run(now=NOW, fit_fn=fit_fn)
    assert seen and not any(refit._retired(t) for t in seen)
    assert not any(refit._retired(t) for t in _clusters()["proposed"])


def test_a_new_fits_support_flags_leave_the_retired_flags_out():
    pytest.importorskip("pymc")
    rows = [{"attrs": _attrs(word_count=40 if i % 2 else 200), "y": i % 2, "draft_id": f"d-{i}"} for i in range(20)]
    model = refit.fit(rows, [["short"]], {}, sampler={"draws": 20, "tune": 20, "chains": 1})
    assert all(set(f) == set(scm.FLAG_NAMES) for f in model["support_flags"])


def test_a_clear_cluster_stays_proposed_when_the_fit_misses_the_gate():
    _seed_history()
    cluster = ["personal", "short", "low_stakes"]
    _write(refit.proposals_path(), {"proposed": [cluster], "rejected": []})
    record = refit.run(now=NOW, fit_fn=StubFit(0.9, {"lo": 0.2, "hi": 1.5, "clear": True}))
    assert record["shipped"] is False
    assert _clusters()["proposed"][0] == cluster


def test_a_rejected_cluster_is_never_proposed_again():
    _seed_history()
    cluster = ["personal", "short", "low_stakes"]
    _write(refit.proposals_path(), {"proposed": [cluster], "rejected": []})
    record = refit.run(now=NOW, fit_fn=StubFit(0.25))
    assert record["cluster_verdicts"][0]["kept"] is False
    assert cluster in _clusters()["rejected"]
    assert cluster not in _clusters()["proposed"]


def _reaction_attrs():
    return {"claims_total": None, "claims_unsupported": None, "content_latitude": None, "stakes": None,
            "kind": {"label": "reaction", "agreement": None, "source": "stager"}, "turn_count": None,
            "familiarity": 2, "familiarity_missing": False, "rule_coverage": None,
            "rule_coverage_missing": True, "word_count": None, "channel": "slack"}


def test_a_reaction_never_reads_as_a_short_draft():
    f = scm.flags(_reaction_attrs())
    assert f["short"] == 0 and f["few_claims"] == 0 and f["rule_coverage_missing"] == 1


# --- a kind judged by its own record ---

AUTO_SENT = {"disposition": "auto-sent"}
UNDONE = {"disposition": "discarded", "reason": "Russell undid the auto-sent reaction", "moot": False}


def _records():
    return {name: (kept, missed) for name, (kept, missed, *_)
            in scm.records(scm.record_rows(sc.fold_drafts(sc.load_events(sc.EVERY_LOG)))).items()}


def _past(kept, missed, **attrs):
    """Past reactions with `attrs`, as `scm.records` reads them."""
    return [{"attrs": {**_reaction_attrs(), **attrs}, "y": y} for y in [1] * kept + [0] * missed]


def _record_score(past, **attrs):
    return scm.score({**_reaction_attrs(), **attrs}, {"records": scm.records(past)})


def test_a_reaction_is_scored_from_its_record():
    # The 5th percentile of Beta(85, 4) is 0.9142, and of Beta(55, 4) 0.8717.
    passing = _record_score(_past(84, 3))
    assert passing["floor"] == pytest.approx(0.9142, abs=0.001) and passing["support"] == 87
    assert passing["auto_send"] is True
    failing = _record_score(_past(54, 3))
    assert failing["floor"] == pytest.approx(0.8717, abs=0.001) and failing["auto_send"] is False


def test_a_reaction_with_no_record_on_its_channel_goes_to_russell():
    result = _record_score(_past(84, 0), channel="email")
    assert result["support"] == 0 and result["floor"] < 0.1 and result["auto_send"] is False


def test_a_reaction_to_someone_new_waits_though_every_past_one_was_kept():
    past = _past(40, 0, familiarity=9) + _past(10, 0, familiarity=1)
    familiar, new = _record_score(past, familiarity=12), _record_score(past, familiarity=0)
    assert (familiar["auto_send"], familiar["support"]) == (True, 50)
    assert (new["auto_send"], new["support"]) == (False, 10)


def test_a_no_about_someone_new_leaves_familiar_people_alone():
    past = _past(40, 0, familiarity=9) + _past(10, 5, familiarity=1)
    assert _record_score(past, familiarity=9)["auto_send"] is True
    assert _record_score(past, familiarity=1)["support"] == 15


def test_an_unmeasured_past_draft_vouches_only_for_one_that_has_the_advantage():
    past = _past(30, 0, familiarity=None) + _past(5, 0, familiarity=1)
    assert _record_score(past, familiarity=1)["support"] == 5
    assert _record_score(past, familiarity=9)["support"] == 35


def test_a_seen_mark_logged_with_a_carriage_return_still_counts():
    _seed("r-auto", NOW, _reaction_attrs(), AUTO_SENT)
    sc.record_seen(["r-auto\r"])
    assert _records() == {"reaction on slack": (1, 0)}


def test_every_reaction_judged_by_the_same_drafts_gets_the_same_verdict():
    model = {"records": scm.records(_past(60, 2))}
    assert scm.score(_reaction_attrs(), model, seed="a") == scm.score(_reaction_attrs(), model, seed="b")


def test_an_auto_sent_reaction_counts_as_kept_once_seen_and_a_later_undo_as_a_miss():
    ts = NOW - datetime.timedelta(days=40)
    _seed("r-auto", ts, _reaction_attrs(), AUTO_SENT)
    assert _records() == {}
    sc.record_seen(["r-auto"])
    assert _records() == {"reaction on slack": (1, 0)}
    sc._append_event({"event": "outcome", "draft_id": "r-auto",
                      "ts": (ts + datetime.timedelta(days=30)).isoformat(), **UNDONE})
    assert _records() == {"reaction on slack": (0, 1)}


def test_an_undo_of_an_older_draft_outranks_a_newer_draft_of_the_same_reaction():
    ts = NOW - datetime.timedelta(days=40)
    _seed("r-first", ts, _reaction_attrs(), AUTO_SENT, sha256="same")
    _seed("r-second", ts + datetime.timedelta(days=1), _reaction_attrs(), AUTO_SENT, sha256="same")
    sc.record_seen(["r-first", "r-second"])
    sc._append_event({"event": "outcome", "draft_id": "r-first",
                      "ts": (ts + datetime.timedelta(days=2)).isoformat(), **UNDONE})
    assert _records() == {"reaction on slack": (0, 1)}


def test_records_split_by_channel_take_any_judge_and_leave_written_drafts_out():
    ts = NOW - datetime.timedelta(days=40)
    _seed("r-slack", ts, _reaction_attrs(), SENT, judge="claude-older-judge")
    _seed("r-changed", ts, _reaction_attrs(), {"disposition": "edited", "edit_distance": 1.0})
    _seed("r-mail", ts, {**_reaction_attrs(), "channel": "email"}, SENT)
    _seed("r-moot", ts, _reaction_attrs(), {"disposition": "discarded", "reason": None, "moot": True})
    _seed("w-1", ts, _attrs(), SENT)
    assert _records() == {"reaction on slack": (1, 1), "reaction on email": (1, 0)}


def test_a_reaction_undone_then_approved_counts_once_by_its_newest_answer():
    ts = NOW - datetime.timedelta(days=40)
    _seed("r-first", ts, _reaction_attrs(), UNDONE, sha256="same")
    _seed("r-second", ts + datetime.timedelta(days=1), _reaction_attrs(), SENT, sha256="same")
    assert _records() == {"reaction on slack": (1, 0)}


def _rule_attrs(**overrides):
    return {"areas": ["plugins/safe-compounds"], "recommended": "allow-rule", "response": "accepted",
            "as_recommended": True, "matches_answer": True, "kind": {"label": "fix"}, **overrides}


@pytest.mark.parametrize("change", [
    {"areas": ["plugins/other", "plugins/safe-compounds"]}, {"recommended": "transcript-rule"},
    {"recommended": "stays-prompt"}, {"response": "changed-scope"}, {"response": None}, {"as_recommended": False},
    {"matches_answer": False}, {"matches_answer": None}])
def test_a_rule_pr_that_misses_any_part_of_its_row_has_no_record(change):
    assert scm.record_name(_rule_attrs()) == scm.record_name(_rule_attrs(response="accepted-after-question")) == "accepted rule"
    assert scm.record_name(_rule_attrs(**change)) is None


@pytest.mark.parametrize("recommended", ["allow-rule", "block-rule", "stays-prompt", "timing", "covered", "none", None])
def test_a_one_message_safe_compounds_pr_has_its_own_record_after_the_accepted_rule(recommended):
    attrs = _rule_attrs(recommended=recommended, response="changed-scope", turn_count=1)
    assert scm.record_name(attrs) == scm.record_name({**attrs, "his_messages": 1}) == "one-message safe-compounds PR"
    assert scm.record_name(_rule_attrs(turn_count=1)) == "accepted rule"


@pytest.mark.parametrize("change", [
    {"recommended": "transcript-rule"}, {"turn_count": 0}, {"turn_count": 2}, {"turn_count": None}, {"his_messages": 2},
    {"areas": ["plugins/other", "plugins/safe-compounds"]}])
def test_a_safe_compounds_pr_that_misses_any_part_of_the_one_message_row_has_no_record(change):
    assert scm.record_name(_rule_attrs(**{"response": "changed-scope", "turn_count": 1, **change})) is None


def test_a_kept_allow_rule_vouches_for_a_block_and_not_the_reverse():
    def judged(recommended, past):
        rows = [{"attrs": _rule_attrs(recommended=kind), "y": y} for kind, y in past]
        attrs = _rule_attrs(recommended=recommended)
        model = {"records": scm.records(rows)}
        return scm._record(attrs, model)

    past = [("allow-rule", 1), ("allow-rule", 0), ("block-rule", 1), ("block-rule", 0)]
    assert judged("block-rule", past) == (2, 1)  # an allow rule he changed was the harder case
    assert judged("allow-rule", past) == (1, 2)


def test_the_weekly_run_counts_a_pull_requests_record_beside_the_messages():
    _seed_history()
    _write(sc.model_path(), _passing_model(version=3))
    for i in range(45):
        sc._append_event({"event": "scored", "draft_id": f"c-{i}", "ts": NOW.isoformat(), "message_type": "code",
                          "attributes": _rule_attrs()}, sc.log_path("code"))
        sc._append_event({"event": "outcome", "draft_id": f"c-{i}", "ts": NOW.isoformat(),
                          "disposition": "merged-as-is"}, sc.log_path("code"))
    record = refit.run(now=NOW, dry_run=True, fit_fn=StubFit(0.25))
    assert record["n"] == 30
    assert record["passes"]["kinds"]["accepted rule"] == {"passed": 45, "kept": 45}


def test_a_written_kind_joins_by_one_table_entry(monkeypatch):
    monkeypatch.setattr(scm, "RECORDS", (*scm.RECORDS, ("thanks-ack on slack", {"kind": "thanks-ack", "channel": "slack"})))
    _seed("t-short", NOW - datetime.timedelta(days=40), _attrs(word_count=6), SENT)
    _seed("t-long", NOW - datetime.timedelta(days=40), _attrs(word_count=200), EDITED)
    assert _records() == {"thanks-ack on slack": (1, 1)}
    model = {"records": scm.records(scm.record_rows(sc.fold_drafts()))}
    assert scm.support(_attrs(word_count=300), model) == 1
    assert refit.gather(sc.fold_drafts()) == []


def test_a_held_back_refit_counts_reactions_apart_and_leaves_the_live_model_alone():
    _seed_history()
    for i in range(45):
        _seed(f"r-{i:02d}", NOW - datetime.timedelta(days=59 - i), _reaction_attrs(), AUTO_SENT if i % 2 else SENT)
    sc.record_seen([f"r-{i:02d}" for i in range(45)])
    live = _passing_model(version=3)
    _write(sc.model_path(), live)
    record = refit.run(now=NOW, fit_fn=StubFit(0.25))
    assert record["n"] == 30 and record["backtest"]["n"] == 30
    assert record["shipped"] is False and "reaction" not in record["backtest"]["kinds"]
    assert record["passes"]["kinds"]["reaction on slack"] == {"passed": 45, "kept": 45}
    assert "reaction" not in record["passes"]["kinds"]
    with open(sc.model_path(), encoding="utf-8") as fh:
        assert json.load(fh) == live


# --- the back-test ---

HELD_BACK = ("in the back-test the new fit passes fewer kept drafts than the live model for "
             "thanks-ack 0 against 8")


def _passing_model(**overrides):
    """A model that passes every Slack draft: a sure intercept, and 25 drafts behind its one clear term."""
    return {**_model([["slack"]], [[0.0]], intercept=6.0, clear=[0], support_rows=[[0]] * 25),
            "effects": [], "divergences": 0, **overrides}


def _tested(*rows):
    return [{"draft_id": draft_id, "attrs": attrs, "y": y, "sha256": draft_id} for draft_id, attrs, y in rows]


def test_backtest_counts_the_kept_drafts_each_model_passes_per_kind():
    rows = _tested(("sent", _attrs(), 1), ("nudge", _attrs(kind={"label": "nudge"}), 1), ("miss", _attrs(), 0),
                   ("unpassed", _attrs(channel="email", word_count=300), 1))
    candidate = _passing_model(intercept=[0.0])
    result = refit.backtest(_passing_model(), candidate, rows)
    assert result["n"] == 4 and result["protected"] == 2
    assert result["kinds"] == {"thanks-ack": {"live": 1, "new": 0}, "nudge": {"live": 1, "new": 0}}
    assert [d["draft_id"] for d in result["lost"]] == ["sent", "nudge"]
    assert result["lost"][1]["kind"] == "nudge"
    assert result["lost"][0]["old"]["floor"] > 0.9 and result["lost"][0]["new"] == {"floor": 0.5, "support": 25}
    assert refit.backtest(None, candidate, rows) == {"n": 4, "kinds": {}, "protected": 0, "lost": []}


def _channel_model(passes):
    """A model that passes exactly the drafts on `passes`, "slack" or "email"."""
    sign = 1 if passes == "slack" else -1
    return _passing_model(intercept=[6.0 if sign < 0 else -6.0], beta=[[12.0 * sign]],
                          support_rows=[[0]] * 25, support_flags=[scm.flags(_attrs(channel="email"))] * 25)


def test_drafts_with_no_kind_label_count_together():
    rows = _tested(("bare", _attrs(kind=None), 1), ("empty", _attrs(kind={"label": None}), 1))
    result = refit.backtest(_passing_model(), _passing_model(intercept=[0.0]), rows)
    assert result["kinds"] == {"unlabeled": {"live": 2, "new": 0}}
    assert [d["kind"] for d in result["lost"]] == ["unlabeled", "unlabeled"]


def test_pass_counts_split_by_kind_and_cluster():
    cluster = ["personal", "short", "low_stakes"]
    model = _passing_model(binary_terms=[["slack"], cluster], beta=[[0.0, 0.0]],
                           records=scm.records(_past(60, 1)))
    rows = [{"attrs": _attrs(), "y": 1, "sha256": "a"}, {"attrs": _attrs(word_count=300), "y": 0, "sha256": "b"},
            # A reaction carrying every flag the cluster reads still isn't the cluster's.
            {"attrs": _attrs(kind={"label": "reaction"}), "y": 1, "sha256": "c"},
            # No record behind reactions on email, so none pass.
            {"attrs": _attrs(channel="email", kind={"label": "reaction"}), "y": 1, "sha256": "d"}]
    counts = refit.pass_counts(model, rows)
    assert counts["kinds"]["thanks-ack"] == {"passed": 2, "kept": 1}
    assert counts["kinds"]["reaction on slack"] == {"passed": 1, "kept": 1}
    assert counts["kinds"]["reaction on email"] == {"passed": 0, "kept": 0}
    assert "reaction" not in counts["kinds"]
    assert counts["kinds"]["decline"] == {"passed": 0, "kept": 0}
    assert counts["clusters"] == {"personal & short & low_stakes": {"passed": 1, "kept": 1}}


def test_run_holds_back_a_fit_that_passes_fewer_kept_drafts_of_a_kind():
    _seed_history()
    cluster = ["personal", "short", "low_stakes"]
    _write(refit.proposals_path(), {"proposed": [cluster], "rejected": []})
    live = _passing_model(version=3)
    _write(sc.model_path(), live)
    record = refit.run(now=NOW, fit_fn=StubFit(0.25, {"lo": 0.2, "hi": 1.5, "clear": True}))
    assert record["shipped"] is False and "version" not in record
    assert record["held_back"] == HELD_BACK
    assert len(record["backtest"]["lost"]) == 8
    assert record["passes"]["kinds"]["thanks-ack"] == {"passed": 30, "kept": 8}
    with open(sc.model_path(), encoding="utf-8") as fh:
        assert json.load(fh) == live
    assert _clusters()["proposed"][0] == cluster


def test_run_ships_a_fit_that_trades_one_kept_draft_for_another():
    for i in range(30):
        # The live model passes the Slack drafts, the new fit the email ones, as many of them kept.
        _seed(f"d-{i:02d}", NOW - datetime.timedelta(days=60 - i * 2),
              _attrs(channel="slack" if i % 8 < 4 else "email"), SENT if i % 4 == 0 else EDITED)
    _write(sc.model_path(), {**_channel_model("slack"), "version": 3})

    def fit_fn(rows, terms, noise, sampler=None):
        return _channel_model("email") if len(rows) == 30 else StubFit(0.25)(rows, terms, noise)

    record = refit.run(now=NOW, fit_fn=fit_fn)
    assert record["shipped"] is True and record["version"] == 4 and "held_back" not in record
    assert record["backtest"]["kinds"] == {"thanks-ack": {"live": 4, "new": 4}}
    assert [d["draft_id"] for d in record["backtest"]["lost"]] == ["d-00", "d-08", "d-16", "d-24"]


def test_run_never_covers_one_kinds_loss_with_anothers_gain():
    for i in range(30):
        # The live model passes the Slack drafts, all thanks-acks; the new fit passes the email nudges.
        attrs = _attrs() if i % 8 < 4 else _attrs(channel="email", kind={"label": "nudge"})
        _seed(f"d-{i:02d}", NOW - datetime.timedelta(days=60 - i * 2), attrs, SENT if i % 4 == 0 else EDITED)
    _write(sc.model_path(), {**_channel_model("slack"), "version": 3})

    def fit_fn(rows, terms, noise, sampler=None):
        return _channel_model("email") if len(rows) == 30 else StubFit(0.25)(rows, terms, noise)

    record = refit.run(now=NOW, fit_fn=fit_fn)
    assert record["shipped"] is False
    assert record["backtest"]["kinds"] == {"thanks-ack": {"live": 4, "new": 0}, "nudge": {"live": 0, "new": 4}}
    assert record["held_back"] == HELD_BACK.replace("0 against 8", "0 against 4")


def test_run_ships_a_fit_that_passes_every_kept_draft():
    _seed_history()
    _write(sc.model_path(), _passing_model(version=3))
    _write(os.path.join(refit.model_dir(), "model-v4.json"), {})

    def fit_fn(rows, terms, noise, sampler=None):
        # The held-out fit predicts near the base rate; the fit on all 30 drafts passes every one.
        return _passing_model() if len(rows) == 30 else StubFit(0.25)(rows, terms, noise)

    record = refit.run(now=NOW, fit_fn=fit_fn)
    assert record["shipped"] is True and record["version"] == 5 and "held_back" not in record
    assert record["backtest"] == {"n": 30, "kinds": {"thanks-ack": {"live": 8, "new": 8}}, "protected": 8,
                                  "lost": []}
    assert record["passes"]["kinds"]["thanks-ack"] == {"passed": 30, "kept": 8}
    assert os.path.isfile(os.path.join(refit.model_dir(), "model-v5.json"))


def test_run_fails_on_an_unreadable_live_model_without_replacing_it():
    _seed_history()
    os.makedirs(refit.model_dir(), exist_ok=True)
    with open(sc.model_path(), "w", encoding="utf-8") as fh:
        fh.write("{half a model")
    with pytest.raises(ValueError):
        refit.run(now=NOW, fit_fn=StubFit(0.25))
    with open(sc.model_path(), encoding="utf-8") as fh:
        assert fh.read() == "{half a model"


def test_next_version_is_one_above_the_highest_on_disk():
    assert refit.next_version(None) == 1
    for name in ("model-v2.json", "model-v4.json", "model-v4-shipped-2026-11-25.json"):
        _write(os.path.join(refit.model_dir(), name), {})
    assert refit.next_version({"version": 3}) == 5


def test_the_cli_prints_why_a_fit_was_held_back(monkeypatch, capsys):
    _seed_history()
    _write(sc.model_path(), _passing_model(version=3))
    monkeypatch.setattr(refit, "fit", StubFit(0.25))
    monkeypatch.setattr(refit, "HOLDOUT_DAYS", 10000)  # the CLI runs at today's date, long after these drafts
    monkeypatch.setattr(sys, "argv", ["refit.py", "--dry-run"])
    assert refit.main() == 0
    out = capsys.readouterr().out
    assert "the live model passes 8 kept drafts, and the new fit fails 8 of those" in out
    assert "kept thanks-ack drafts passed: live 8, new 0" in out
    assert f"held back: {HELD_BACK}" in out
    assert "lost d-00 (thanks-ack): floor" in out


def test_run_skips_the_gate_without_both_outcomes_in_training():
    for i in range(6):
        _seed(f"d-{i}", NOW - datetime.timedelta(days=60 - i), _attrs(), EDITED)
    cluster = ["personal", "short", "low_stakes"]
    _write(refit.proposals_path(), {"proposed": [cluster], "rejected": []})
    record = refit.run(now=NOW, fit_fn=StubFit(0.25))
    assert "skipped" in record and record["shipped"] is False
    assert _clusters()["proposed"][0] == cluster


# --- pull requests ---

def _pr_attrs(**overrides):
    return {"areas": ["plugins/x"], "recommended": None, "response": None, "as_recommended": None, "matches_answer": None,
            "kind": {"label": "fix"}, "content_latitude": [2, 2, 3], "stakes": [2, 2, 2], "turn_count": 1, "familiarity": 3,
            "lines_added": 40, "files_changed": 2, "prose_share": 0.1, "tests_changed": True, **overrides}


def _seed_pr(n, attrs, disposition, days_ago=0):
    ts = (NOW - datetime.timedelta(days=days_ago)).isoformat()
    sc._append_event({"event": "scored", "v": 1, "draft_id": f"c-{n}", "ts": ts, "message_type": "code", "sha256": f"sha-{n}",
                      "url": f"https://github.com/o/r/pull/{n}", "attributes": attrs, "judge_model": sc.JUDGE_MODEL},
                     sc.log_path("code"))
    sc._append_event({"event": "outcome", "draft_id": f"c-{n}", "ts": ts, "disposition": disposition}, sc.log_path("code"))


def _seed_pull_requests():
    for n in range(40):
        on_record = n % 4 == 0
        _seed_pr(n, _rule_attrs() if on_record else _pr_attrs(), "changed" if n % 4 == 1 else "merged-as-is", days_ago=40 - n)


def _pr_runs():
    with open(refit.runs_path("code"), encoding="utf-8") as fh:
        return [json.loads(line) for line in fh]


def test_a_drifted_rule_pr_is_one_whose_accepted_rule_changed():
    def drifted(**attrs):
        return scm.binary_row(_rule_attrs(**attrs), [["drifted"]]) == [1]

    assert drifted(matches_answer=False) and drifted(matches_answer=False, response="accepted-after-question")
    assert not drifted() and not drifted(matches_answer=None) and not drifted(matches_answer=False, response="chose-other")


def test_pull_request_terms_name_the_areas_enough_of_them_touch():
    rows = [{"attrs": _pr_attrs(areas=["plugins/x", "docs"] if n < 15 else ["plugins/x"])} for n in range(20)] + [
        {"attrs": _pr_attrs(areas=["rare"])}] * 14
    terms = scm.pr_binary_terms(rows, ("fix",))
    assert terms == [["tests_changed"], ["accepted"], ["drifted"], ["kind:fix"], ["area:docs"], ["area:plugins/x"]]
    assert scm.binary_row(_pr_attrs(areas=["docs"]), terms) == [1, 0, 0, 1, 1, 0]
    assert scm.binary_row({}, terms) == [0] * 6


def test_every_pull_request_trains_and_the_ones_with_no_record_are_held_out():
    _seed_pull_requests()
    stub = StubFit(0.67)
    record = refit.run_pull_requests(now=NOW, fit_fn=stub)
    assert [n for n, _ in stub.calls] == [20, 40]
    assert (record["n"], record["merged_as_is"], record["n_train"], record["n_holdout"]) == (40, 30, 20, 15)
    assert record["bands"][1] == {"from": 0.5, "to": 0.75, "n": 15, "predicted": 0.67, "merged": 10}
    assert sum(b["n"] for b in record["bands"]) == 15 and record["bands"][0]["predicted"] is None
    # 5 of the 15 training PRs with no record changed, so that is the base rate.
    assert record["live_loss"] == round(refit.log_loss([2 / 3] * 15, [0, 1, 1] * 5), 4)
    assert record["shipped"] is True and record["drift"]["clear"] is False
    assert _pr_runs() == [record]


def test_the_held_out_pull_requests_are_held_to_the_auto_send_test():
    _seed_pull_requests()

    def sure(rows, terms, noise, **shape):
        return {**_passing_model(), "binary_terms": [["tests_changed"]]}

    record = refit.run_pull_requests(now=NOW, dry_run=True, fit_fn=sure)
    assert record["passes"] == {"passed": 15, "kept": 10}
    assert record["shipped"] is False and "held_back" in record
    assert not os.path.exists(sc.model_path("code")) and not os.path.exists(refit.runs_path("code"))


def test_a_shipped_pull_request_model_takes_the_next_version_and_leaves_the_messages_alone():
    _seed_pull_requests()
    refit.run_pull_requests(now=NOW, fit_fn=StubFit(0.67))
    record = refit.run_pull_requests(now=NOW, fit_fn=StubFit(0.67))
    with open(sc.model_path("code"), encoding="utf-8") as fh:
        assert json.load(fh)["version"] == record["version"] == 2
    assert not os.path.exists(sc.model_path()) and not os.path.exists(refit.runs_path())


@pytest.mark.parametrize("attrs,disposition", [
    (lambda n: _pr_attrs() if n < 31 else _rule_attrs(), lambda n: "changed" if n % 2 else "merged-as-is"),
    (lambda n: _rule_attrs() if n % 4 == 0 else _pr_attrs(), lambda n: "changed" if n % 4 == 0 else "merged-as-is"),
], ids=["nine held out with no record", "only PRs on a record changed"])
def test_a_fit_the_gate_cannot_grade_is_skipped(attrs, disposition):
    for n in range(44):
        _seed_pr(n, attrs(n), disposition(n), days_ago=44 - n)
    record = refit.run_pull_requests(now=NOW, fit_fn=StubFit(0.5))
    assert "skipped" in record and _pr_runs() == [record]
    assert not os.path.exists(sc.model_path("code"))


def test_a_rule_pr_merged_without_russell_trains_by_what_he_did_once_he_saw_it():
    _seed_pull_requests()
    for n in (50, 51, 52):
        _seed_pr(n, _rule_attrs(), "auto-sent")
    sc.record_seen(["c-50", "c-51"])
    sc._append_event({"event": "outcome", "draft_id": "c-51", "ts": NOW.isoformat(), "disposition": "discarded"},
                     sc.log_path("code"))
    record = refit.run_pull_requests(now=NOW, dry_run=True, fit_fn=StubFit(0.67))
    assert (record["n"], record["merged_as_is"]) == (42, 31)  # 50 kept, 51 taken back, 52 not seen yet


def test_a_failing_pull_request_fit_leaves_the_messages_run_done(monkeypatch, capsys):
    _seed_history()
    _seed_pull_requests()
    monkeypatch.setattr(refit, "HOLDOUT_DAYS", 10000)
    messages = StubFit(0.25)

    def fit_fn(rows, terms, noise, **shape):
        if "values" in shape:
            # The messages' own files are on disk by now, so a hang here would leave them too.
            assert os.path.exists(sc.model_path()) and os.path.exists(refit.runs_path())
            raise RuntimeError("no samples")
        return messages(rows, terms, noise)

    monkeypatch.setattr(refit, "fit", fit_fn)
    monkeypatch.setattr(sys, "argv", ["refit.py"])
    assert refit.main() == 0
    assert '"error": "RuntimeError: no samples"' in capsys.readouterr().out
    assert _pr_runs()[0]["error"] == "RuntimeError: no samples"


@pytest.mark.parametrize("flag", [[], ["--json"]])
def test_the_cli_reports_the_pull_requests(monkeypatch, capsys, flag):
    _seed_pull_requests()
    monkeypatch.setattr(refit, "HOLDOUT_DAYS", 10000)
    monkeypatch.setattr(refit, "fit", StubFit(0.8))
    monkeypatch.setattr(sys, "argv", ["refit.py", "--dry-run", *flag])
    assert refit.main() == 0
    out = capsys.readouterr().out
    record = json.loads(out)["pull_requests"] if flag else json.loads(out.split("pull requests: ")[1])
    assert record["n_holdout"] == 15 and record["drift"]["term"] == "drifted"


@pytest.mark.skipif(importlib.util.find_spec("pymc") is None, reason="PyMC not installed")
def test_real_pull_request_fit_learns_drift_and_scores_one_with_no_record():
    import random
    rng = random.Random(5)
    rows = []
    for i in range(80):
        drifted = i % 2 == 0
        rows.append({"attrs": _rule_attrs(**{**_pr_attrs(areas=["plugins/safe-compounds"], lines_added=rng.randint(1, 300),
                                                         turn_count=2),  # one message would put it on a record
                                             "recommended": "allow-rule", "response": "accepted", "as_recommended": True,
                                             "matches_answer": not drifted}),
                     "y": int(rng.random() < (0.2 if drifted else 0.95))})
    terms = scm.pr_binary_terms(rows, ("fix",))
    model = refit.fit(rows, terms, {}, values=scm.PR_VALUES, support_flags=[t[0] for t in terms],
                      sampler={"draws": 100, "tune": 200, "chains": 2})
    assert next(e for e in model["effects"] if e["term"] == "drifted")["mean"] < 0
    drifted = scm.score(rows[0]["attrs"], model)
    assert drifted["record"] is None and drifted["support"] == 40 and drifted["probability"] < 0.5


@pytest.mark.skipif(importlib.util.find_spec("pymc") is None, reason="PyMC not installed")
def test_real_fit_produces_a_scoreable_model():
    import random
    rng = random.Random(3)
    rows = []
    for i in range(40):
        short = rng.random() < 0.5
        attrs = _attrs(word_count=30 if short else 200, stakes=[rng.randint(1, 5)] * 3,
                       channel="slack" if rng.random() < 0.5 else "email")
        rows.append({"draft_id": f"d-{i}", "attrs": attrs, "y": int(short and rng.random() < 0.8)})
    noise = {"claims_total": None, "claims_unsupported": None, "content_latitude": None, "stakes": 0.5}
    model = refit.fit(rows, [["short"], ["slack"], ["short", "slack"]], noise,
                      sampler={"draws": 100, "tune": 200, "chains": 2})
    assert "stakes" in model["latent"]
    assert len(model["beta"]) == 200 and len(model["beta"][0]) == len(model["binary_terms"]) + len(model["value_terms"])
    short_p = scm.score(_attrs(word_count=30), model)["probability"]
    long_p = scm.score(_attrs(word_count=200), model)["probability"]
    assert short_p > long_p
