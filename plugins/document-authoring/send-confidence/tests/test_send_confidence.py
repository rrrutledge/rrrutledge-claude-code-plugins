"""Tests for send-confidence scoring (send_confidence.py).

Data (log, drafts, briefs) is pointed at a per-test temp dir through SEND_CONFIDENCE_DIR so
nothing touches ~/OneDrive/Claude/send-confidence. The judge and the edit labeller are
stubbed off via SEND_CONFIDENCE_JUDGE=off for every test except the ones that need a
controlled answer, which monkeypatch run_judge or label_edits directly.
"""
import hashlib
import json
import os
import subprocess
import sys
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
PACKAGE_DIR = os.path.dirname(HERE)
MODULE_PATH = os.path.join(PACKAGE_DIR, "send_confidence.py")

sys.path.insert(0, PACKAGE_DIR)
import send_confidence as sc  # noqa: E402

NEUTRAL = {"familiarity": 50, "stakes": 50, "content_latitude": 50, "fact_support": 50, "rule_coverage": 50}


@pytest.fixture(autouse=True)
def _isolated_env(tmp_path, monkeypatch):
    monkeypatch.setenv("SEND_CONFIDENCE_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("SEND_CONFIDENCE_JUDGE", "off")
    monkeypatch.setattr(sc, "_anthropic_api_key",
                        lambda: os.environ.get("ANTHROPIC_HOOK_API_KEY") or os.environ.get("ANTHROPIC_API_KEY"))
    monkeypatch.delenv("ANTHROPIC_HOOK_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    for name in [n for n in os.environ if n.startswith("GMAIL_SIGNATURE_HTML")]:
        monkeypatch.delenv(name)


def run_cli(args):
    return subprocess.run([sys.executable, MODULE_PATH, *args],
                           env=dict(os.environ), capture_output=True, text=True)


def _ctx(**overrides):
    ctx = {
        "channel": "gmail", "account": "isc", "recipient": "person@example.org",
        "thread_ref": "thread-1", "iid": None, "session_kind": "live",
        "ask": "Reply confirming the meeting.", "inputs": "Meeting is Tuesday at 2pm.",
        "turns_before_draft": 0, "sent_count": 5,
    }
    ctx.update(overrides)
    return ctx


def _score(tmp_path, body=None, **ctx_overrides):
    body = body or "This is a test draft confirming the meeting on Tuesday at 2pm."
    sha = hashlib.sha256(body.encode("utf-8")).hexdigest()
    draft_id = sc.score_and_log(body, sha, _ctx(**ctx_overrides))
    return draft_id, body


def _seed_scored(draft_id, body, factors, score=None, channel="gmail", turns_before_draft=0,
                 uncertain_spots=None):
    os.makedirs(sc.drafts_dir(), exist_ok=True)
    with open(os.path.join(sc.drafts_dir(), f"{draft_id}.txt"), "w", encoding="utf-8") as fh:
        fh.write(body)
    sc._append_event({
        "event": "scored", "v": 2, "draft_id": draft_id,
        "ts": "2026-09-28T10:00:00-05:00", "machine": "TEST", "sha256": "x" * 64,
        "channel": channel, "account": None, "recipient": "a@b.com", "thread_ref": "t1",
        "iid": None, "session_kind": "live", "turns_before_draft": turns_before_draft,
        "score": score, "weights_version": 2, "aspects_sha": "abc123456789",
        "factors": factors, "features": {}, "judge": None,
        "uncertain_spots": uncertain_spots, "errors": [],
    })
    return draft_id


def _seed_outcome(draft_id, disposition):
    sc._append_event({
        "event": "outcome", "v": 2, "draft_id": draft_id,
        "ts": "2026-09-28T11:00:00-05:00", "disposition": disposition,
        "edit_distance": 0.0 if disposition == "sent-as-is" else 0.3,
        "edit_nature": [] if disposition == "sent-as-is" else ["tone-voice"],
        "reason": None, "miscalibrated": False, "direction": None,
        "implicated": [], "under_factors": [], "learn_reasons": [],
    })


def _brief(draft_id):
    return os.path.join(sc.briefs_dir(), f"{draft_id}.md")


# --- familiarity curve ---

@pytest.mark.parametrize("n,expected", [(0, 0), (1, 23), (5, 59), (20, 100), (50, 100)])
def test_familiarity_curve(n, expected):
    ctx = {"channel": "gmail", "sent_count": n, "turns_before_draft": 0}
    result = sc.score_draft("word " * 30, ctx, weights=sc.DEFAULT_WEIGHTS, aspects="", api_key=None)
    assert result["factors"]["familiarity"] == expected


# --- rule coverage ---

@pytest.mark.parametrize("rating,expected", [(1, 0), (3, 50), (5, 100)])
def test_rule_coverage_maps_reviewer_rating(rating, expected):
    ctx = {"channel": "slack", "sent_count": None, "rule_coverage": rating}
    result = sc.score_draft("Short one.", ctx, weights=sc.DEFAULT_WEIGHTS, aspects="", api_key=None)
    assert result["factors"]["rule_coverage"] == expected
    assert result["features"]["rule_coverage_rating"] == rating


@pytest.mark.parametrize("rating", [None, 0, 6, "4"])
def test_rule_coverage_absent_or_invalid_is_null(rating):
    ctx = {"channel": "slack", "sent_count": None, "rule_coverage": rating}
    result = sc.score_draft("Short one.", ctx, weights=sc.DEFAULT_WEIGHTS, aspects="", api_key=None)
    assert result["factors"]["rule_coverage"] is None


# --- composite + latitude turn penalty ---

def test_composite_is_weighted_mean_over_available_factors():
    ctx = {"channel": "gmail", "sent_count": 5, "turns_before_draft": 0, "rule_coverage": 5}
    result = sc.score_draft("word " * 30, ctx, weights=sc.DEFAULT_WEIGHTS, aspects="", api_key=None)
    factors = result["factors"]
    assert factors["stakes"] is None
    assert factors["content_latitude"] is None
    assert factors["fact_support"] is None
    assert factors["familiarity"] == 59
    assert factors["rule_coverage"] == 100
    assert "stylometric" not in factors
    assert result["score"] == round((59 + 100) / 2)


def test_judge_ratings_and_latitude_turn_penalty(monkeypatch):
    def fake_judge(ctx, body, aspects, key):
        return {
            "stakes": {"rating": 3, "rationale": "x"},
            "content_latitude": {"rating": 4, "rationale": "y"},
            "claims": [{"text": "a", "supported": True}, {"text": "b", "supported": False}],
        }, None
    monkeypatch.setattr(sc, "run_judge", fake_judge)
    body = "word " * 30

    r0 = sc.score_draft(body, {"channel": "gmail", "ask": "Reply.", "sent_count": None,
                               "turns_before_draft": 0},
                         weights=sc.DEFAULT_WEIGHTS, aspects="", api_key=None)
    assert r0["factors"]["stakes"] == 50
    assert r0["factors"]["content_latitude"] == 25
    assert r0["factors"]["fact_support"] == 50

    r3 = sc.score_draft(body, {"channel": "gmail", "ask": "Reply.", "sent_count": None,
                               "turns_before_draft": 3},
                         weights=sc.DEFAULT_WEIGHTS, aspects="", api_key=None)
    assert r3["features"]["latitude_turn_penalty"] == 15
    assert r3["factors"]["content_latitude"] == 10

    blind = sc.score_draft(body, {"channel": "gmail", "ask": None, "inputs": None},
                            weights=sc.DEFAULT_WEIGHTS, aspects="", api_key=None)
    assert blind["factors"]["stakes"] == 50
    assert blind["factors"]["content_latitude"] is None
    assert blind["factors"]["fact_support"] is None
    assert blind["score"] == 50

    r10 = sc.score_draft(body, {"channel": "gmail", "ask": "Reply.", "sent_count": None,
                                "turns_before_draft": 10},
                          weights=sc.DEFAULT_WEIGHTS, aspects="", api_key=None)
    assert r10["features"]["latitude_turn_penalty"] == 20  # capped, not 5*10=50
    assert r10["factors"]["content_latitude"] == 5


def test_judge_prompt_carries_the_aspects_file(monkeypatch):
    seen = {}

    def fake_call(system, user, api_key, max_tokens, temperature=0):
        seen["system"] = system
        return None, "stubbed"
    monkeypatch.setattr(sc, "_call_model", fake_call)
    sc.run_judge({"channel": "gmail"}, "body", "## Stakes\nHow much rides on it.", "key")
    assert "## Stakes\nHow much rides on it." in seen["system"]


def test_aspects_file_exists_and_names_every_aspect():
    text, _ = sc._load_aspects()
    for heading in ("## Rule coverage", "## Content latitude", "## Fact support", "## Stakes", "## Familiarity",
                    "## Kind"):
        assert heading in text
    for kind in sc.MESSAGE_KINDS:
        assert f"- {kind} - " in text


# --- three judge readings + raw attributes ---

def _reading(stakes, latitude, claims, kind):
    return {"stakes": {"rating": stakes, "rationale": "s"},
            "content_latitude": {"rating": latitude, "rationale": "l"},
            "claims": claims, "kind": kind}


def _queue_judge(monkeypatch, answers):
    queue = list(answers)
    monkeypatch.setattr(sc, "run_judge", lambda ctx, body, aspects, key: queue.pop(0))


def test_three_readings_are_stored_and_the_score_uses_their_median(monkeypatch):
    sup, unsup = {"text": "a", "supported": True}, {"text": "b", "supported": False}
    _queue_judge(monkeypatch, [
        (_reading(2, 3, [sup], "scheduling"), None),
        (_reading(4, 3, [sup, unsup], "scheduling"), None),
        (_reading(3, 5, [sup, unsup, unsup, unsup], "nudge"), None),
    ])
    ctx = {"channel": "outlook-work", "ask": "Reply.", "sent_count": None, "turns_before_draft": 2,
           "rule_coverage": None}
    result = sc.score_draft("<p>Tuesday at <b>2pm</b> works.</p>", ctx, weights=sc.DEFAULT_WEIGHTS,
                            aspects="", api_key=None)
    attrs = result["attributes"]
    # The three runs are threads, so which run took which queued answer varies; compare sorted.
    assert sorted(attrs["stakes"]) == [2, 3, 4]
    assert sorted(attrs["content_latitude"]) == [3, 3, 5]
    assert sorted(zip(attrs["claims_total"], attrs["claims_unsupported"])) == [(1, 0), (2, 1), (4, 3)]
    assert attrs["kind"] == {"label": "scheduling", "agreement": 2}
    assert attrs["turn_count"] == 2
    assert attrs["word_count"] == 4
    assert attrs["channel"] == "email"
    assert (attrs["familiarity"], attrs["familiarity_missing"]) == (None, True)
    assert (attrs["rule_coverage"], attrs["rule_coverage_missing"]) == (None, True)
    # The composite reads the median reading: stakes 3, latitude 3 less the turn penalty, and
    # the median supported share of 1, 1/2, and 1/4, logged with that reading's claim counts.
    assert result["factors"]["stakes"] == 50
    assert result["factors"]["content_latitude"] == 50 - 10
    assert result["factors"]["fact_support"] == 50
    assert (result["features"]["claims_total"], result["features"]["claims_unsupported"]) == (2, 1)


def test_two_readings_take_the_low_median_so_values_stay_whole(monkeypatch):
    _queue_judge(monkeypatch, [
        (_reading(2, 2, [], "nudge"), None),
        (None, "model call failed: timeout"),
        (_reading(3, 4, [], "nudge"), None),
    ])
    result = sc.score_draft("Following up.", {"channel": "gmail", "ask": "Nudge them."},
                            weights=sc.DEFAULT_WEIGHTS, aspects="", api_key=None)
    assert result["features"]["stakes_rating"] == 2
    assert result["features"]["latitude_rating"] == 2


def test_a_claim_counts_as_supported_only_when_marked_true(monkeypatch):
    claims = [{"text": "a", "supported": True}, {"text": "b", "supported": "false"}, {"text": "c"}]
    _queue_judge(monkeypatch, [(_reading(2, 2, claims, "nudge"), None)] * 3)
    result = sc.score_draft("Body.", {"channel": "gmail", "ask": "Reply."},
                            weights=sc.DEFAULT_WEIGHTS, aspects="", api_key=None)
    assert result["attributes"]["claims_unsupported"] == [2, 2, 2]


@pytest.mark.parametrize("channel,expected", [
    ("gmail", "email"), ("outlook-personal", "email"), ("outlook-work", "email"),
    ("slack", "slack"), ("teams", "teams"), ("other", "other"), (None, None),
])
def test_channel_classes(channel, expected):
    assert sc.measure_attributes("x", {"channel": channel}, [])["channel"] == expected


@pytest.mark.parametrize("channel,account,expected", [
    ("gmail", None, "isc"), ("gmail", "isc", "isc"), ("gmail", "christina", "personal"),
    ("outlook-personal", None, "personal"), ("slack", None, "isc"),
    ("outlook-work", None, None), ("teams", None, None), ("other", None, None), (None, None, None),
])
def test_voice_follows_the_mailbox(channel, account, expected):
    assert sc.measure_attributes("x", {"channel": channel, "account": account}, [])["voice"] == expected


@pytest.mark.parametrize("body,expected", [
    ("Hi Sam,\n\n[PERSONAL NOTE]\n\nSee you Tuesday.", True),
    ("The venue is [CONFIRM: room number] on the second floor.", True),
    ("Budget: [TODO add the final figure]", True),
    ("We meet on [TBD].", True),
    ("[Russell to add a line about the trip]", True),
    ("[Alex fills this in after the call]", True),
    ("The meeting is on [insert date].", True),
    ("[NOTE: add the flight time]", True),
    ("Room [Confirm the number] is booked.", True),
    ("[DOCS]: https://example.org/docs", False),
    ("[DATE]: please confirm with the venue.", True),
    ("The notes are in the [MEETING NOTES](https://example.org/notes) doc.", False),
    ("See the [DOCS][1] page.", False),
    ("Tracked in [ABC-1234], done now.", False),
    ("See <https://example.org|the agenda> before Tuesday.", False),
    ("Tick the box: [x] done.", False),
    ("Thanks, see you Tuesday.", False),
])
def test_placeholder_finds_a_slot_left_to_fill(body, expected):
    assert sc.has_placeholder(body) is expected
    assert sc.measure_attributes(body, {"channel": "gmail"}, [])["placeholder"] is expected


def test_a_reaction_has_no_placeholder_reading():
    attrs = sc.measure_attributes(":tada: on C123/1.2", {"channel": "slack", "message_type": sc.REACTION}, [])
    assert attrs["placeholder"] is None


def test_a_failed_reading_is_dropped_and_its_error_kept(monkeypatch):
    _queue_judge(monkeypatch, [
        (_reading(2, 2, [], "thanks-ack"), None),
        (None, "model call failed: timeout"),
        (_reading(2, 2, [], "thanks-ack"), None),
    ])
    ctx = {"channel": "slack", "ask": "Thank them.", "sent_count": 3, "rule_coverage": 4}
    result = sc.score_draft("Thanks!", ctx, weights=sc.DEFAULT_WEIGHTS, aspects="", api_key=None)
    attrs = result["attributes"]
    assert attrs["stakes"] == [2, 2]
    assert attrs["kind"] == {"label": "thanks-ack", "agreement": 2}
    assert attrs["channel"] == "slack"
    assert (attrs["familiarity"], attrs["familiarity_missing"]) == (3, False)
    assert (attrs["rule_coverage"], attrs["rule_coverage_missing"]) == (4, False)
    assert result["errors"] == ["model call failed: timeout"]
    assert result["factors"]["fact_support"] == 100


def test_no_readings_leave_every_judged_attribute_null():
    ctx = {"channel": "gmail", "ask": "Reply.", "sent_count": 1, "turns_before_draft": 0}
    result = sc.score_draft("A reply.", ctx, weights=sc.DEFAULT_WEIGHTS, aspects="", api_key=None)
    attrs = result["attributes"]
    for key in ("stakes", "content_latitude", "claims_total", "claims_unsupported", "kind"):
        assert attrs[key] is None
    assert attrs["word_count"] == 2
    assert result["errors"] == ["judge disabled (SEND_CONFIDENCE_JUDGE=off)"]


def test_without_ask_or_inputs_only_stakes_and_kind_are_kept(monkeypatch):
    _queue_judge(monkeypatch, [(_reading(3, 4, [{"text": "a"}], "decline"), None)] * 3)
    result = sc.score_draft("No thanks.", {"channel": "gmail"}, weights=sc.DEFAULT_WEIGHTS,
                            aspects="", api_key=None)
    attrs = result["attributes"]
    assert attrs["stakes"] == [3, 3, 3]
    assert attrs["kind"] == {"label": "decline", "agreement": 3}
    assert attrs["content_latitude"] is None and attrs["claims_total"] is None


@pytest.mark.parametrize("labels,expected", [
    (["nudge", "decline", "scheduling"], {"label": "nudge", "agreement": 1}),
    (["decline", "nudge", "nudge"], {"label": "nudge", "agreement": 2}),
    ([None, None, "decline"], {"label": "decline", "agreement": 1}),
    ([None, None, None], {"label": None, "agreement": 0}),
])
def test_kind_majority(labels, expected):
    assert sc._kind_majority([{"kind": k} for k in labels]) == expected


def test_run_judge_asks_for_kind_at_temperature_1(monkeypatch):
    seen = {}

    def fake_call(system, user, api_key, max_tokens, temperature=None):
        seen.update(system=system, temperature=temperature)
        return {"stakes": {"rating": 2}, "content_latitude": {"rating": 3}, "claims": [],
                "kind": " Info-Request "}, None
    monkeypatch.setattr(sc, "_call_model", fake_call)
    reading, error = sc.run_judge({"channel": "gmail"}, "body", "", "key")
    assert error is None and reading["kind"] == "info-request"
    assert seen["temperature"] == 1
    assert "|".join(sc.MESSAGE_KINDS) in seen["system"]


@pytest.mark.parametrize("answer,ok", [
    ({"stakes": {"rating": 2}, "content_latitude": {"rating": 3}, "claims": [], "kind": "poem"}, True),
    ({"stakes": {"rating": 7}, "content_latitude": {"rating": 3}, "claims": []}, False),
    ({"stakes": {"rating": "2"}, "content_latitude": {"rating": 3}, "claims": []}, False),
    ({"stakes": {"rating": 2}, "content_latitude": {"rating": 3}, "claims": "none"}, False),
])
def test_run_judge_validates_the_reading(monkeypatch, answer, ok):
    monkeypatch.setattr(sc, "_call_model", lambda *a, **k: (answer, None))
    reading, error = sc.run_judge({}, "body", "", "key")
    assert (reading is not None) == ok
    if ok:
        assert reading["kind"] is None
    else:
        assert error == "judge response missing expected fields"


def test_run_judges_makes_three_calls(monkeypatch):
    calls = []
    original = sc.run_judge

    def counting(*a):
        calls.append(1)
        return original(*a)
    monkeypatch.setattr(sc, "run_judge", counting)
    readings, errors = sc.run_judges({}, "body", "", None)
    assert len(calls) == sc.JUDGE_RUNS == 3
    assert readings == [] and errors == ["judge disabled (SEND_CONFIDENCE_JUDGE=off)"]


# --- score_and_log ---

def test_score_and_log_writes_snapshot_and_scored_row(tmp_path):
    draft_id, body = _score(tmp_path, rule_coverage=4, uncertain_spots="the closing line")
    snapshot = os.path.join(sc.drafts_dir(), f"{draft_id}.txt")
    with open(snapshot, encoding="utf-8") as fh:
        assert fh.read() == body

    scored = [e for e in sc.load_events() if e["event"] == "scored" and e["draft_id"] == draft_id]
    assert len(scored) == 1
    assert scored[0]["channel"] == "gmail"
    assert scored[0]["factors"]["rule_coverage"] == 75
    assert scored[0]["uncertain_spots"] == "the closing line"
    assert scored[0]["v"] == 6
    assert scored[0]["judge_model"] == sc.JUDGE_MODEL
    assert scored[0]["attributes"]["rule_coverage"] == 4
    assert scored[0]["attributes"]["channel"] == "email"
    assert scored[0]["attributes"]["word_count"] == len(body.split())
    assert scored[0]["model"] is None


def test_score_and_log_scores_under_the_live_model(tmp_path):
    model = {"version": 3, "binary_terms": [["slack"]], "value_terms": [], "values": {}, "latent": {},
             "intercept": [0.0, 0.0], "beta": [[0.0], [0.0]], "clear_binary": [], "support_rows": [[0]] * 25}
    os.makedirs(os.path.dirname(sc.model_path()), exist_ok=True)
    with open(sc.model_path(), "w", encoding="utf-8") as fh:
        json.dump(model, fh)
    draft_id, _ = _score(tmp_path)
    scored = [e for e in sc.load_events() if e["event"] == "scored" and e["draft_id"] == draft_id][0]
    assert scored["model"] == {"version": 3, "record": None, "probability": 0.5, "floor": 0.5, "support": 0, "auto_send": False}


def test_score_and_log_survives_a_model_file_that_is_not_an_object(tmp_path):
    os.makedirs(os.path.dirname(sc.model_path()), exist_ok=True)
    with open(sc.model_path(), "w", encoding="utf-8") as fh:
        json.dump([], fh)
    draft_id, _ = _score(tmp_path)
    scored = [e for e in sc.load_events() if e["event"] == "scored" and e["draft_id"] == draft_id][0]
    assert "error" in scored["model"]


def test_score_and_log_survives_a_broken_model_file(tmp_path):
    os.makedirs(os.path.dirname(sc.model_path()), exist_ok=True)
    with open(sc.model_path(), "w", encoding="utf-8") as fh:
        json.dump({"version": 2}, fh)
    draft_id, _ = _score(tmp_path)
    scored = [e for e in sc.load_events() if e["event"] == "scored" and e["draft_id"] == draft_id][0]
    assert scored["model"]["version"] == 2
    assert "error" in scored["model"]


def test_score_and_log_supersedes_pending_same_thread_recipient(tmp_path):
    id1, _ = _score(tmp_path, thread_ref="thread-x", recipient="a@b.com",
                     body="First draft of this reply, before it got revised further today.")
    id2, _ = _score(tmp_path, thread_ref="thread-x", recipient="a@b.com",
                     body="Revised draft of this same reply, written a bit differently now.")
    drafts = sc.fold_drafts()
    assert drafts[id1]["outcome"]["disposition"] == "superseded"
    assert drafts[id2]["outcome"] is None


def _feedback_of(draft_id):
    return [e for e in sc.load_events()
            if e["event"] == "outcome" and e["draft_id"] == draft_id][0]["feedback"]


def test_restage_after_a_new_human_message_is_feedback(tmp_path):
    id1, _ = _score(tmp_path, session_id="s1", turns_before_draft=0,
                    body="First draft of this reply, before Russell weighed in on it.")
    _score(tmp_path, session_id="s1", turns_before_draft=1,
           body="Second draft of this reply, rewritten after Russell gave feedback.")
    assert _feedback_of(id1) is True


def test_restage_with_no_new_human_message_is_not_feedback(tmp_path):
    id1, _ = _score(tmp_path, session_id="s1", turns_before_draft=2,
                    body="First draft of this reply, before the worker's own review pass.")
    _score(tmp_path, session_id="s1", turns_before_draft=2,
           body="Second draft of this reply, after the worker's own review pass ran.")
    assert _feedback_of(id1) is False


def test_legacy_superseded_outcome_reads_feedback_from_its_replacement(tmp_path):
    id1, _ = _score(tmp_path, session_id="s1", turns_before_draft=0, thread_ref="t-old",
                    body="First draft logged before restages recorded their feedback flag.")
    _score(tmp_path, session_id="s1", turns_before_draft=2, thread_ref="t-old",
           body="Second draft logged before restages recorded their feedback flag too.")
    events = [e for e in sc.load_events()]
    for e in events:
        if e["event"] == "outcome":
            del e["feedback"]
    assert sc.fold_drafts(events)[id1]["outcome"]["feedback"] is True


def test_legacy_backfill_skips_a_reaction_between_a_draft_and_its_replacement(tmp_path):
    id1, _ = _score(tmp_path, session_id="s1", turns_before_draft=0, thread_ref="t-r",
                    body="First draft written before a reaction landed on the same thread.")
    _score(tmp_path, session_id="s9", turns_before_draft=7, thread_ref="t-r", message_type="reaction",
           body="eyes")
    _score(tmp_path, session_id="s1", turns_before_draft=2, thread_ref="t-r",
           body="Second draft written after the reaction landed on the same thread.")
    events = sc.load_events()
    for e in events:
        if e["event"] == "outcome":
            e.pop("feedback", None)
    assert sc.fold_drafts(events)[id1]["outcome"]["feedback"] is True


def test_restage_from_another_session_or_unknown_turns_is_unattributed(tmp_path):
    id1, _ = _score(tmp_path, session_id="s1", turns_before_draft=0, thread_ref="t-a",
                    body="First draft of a reply that a different session picks up later.")
    _score(tmp_path, session_id="s2", turns_before_draft=3, thread_ref="t-a",
           body="Second draft of that reply, staged from a different session entirely.")
    assert _feedback_of(id1) is None
    id3, _ = _score(tmp_path, session_id="s3", turns_before_draft=None, thread_ref="t-b",
                    body="First draft of a reply whose transcript could not be read at all.")
    _score(tmp_path, session_id="s3", turns_before_draft=None, thread_ref="t-b",
           body="Second draft of a reply whose transcript could not be read at all.")
    assert _feedback_of(id3) is None


def test_reply_with_unknown_recipient_supersedes_earlier_draft_in_same_thread(tmp_path):
    id1, _ = _score(tmp_path, thread_ref="thread-y", recipient="a@b.com",
                     body="First draft of the reply, staged with its addressee known.")
    id2, _ = _score(tmp_path, thread_ref="thread-y", recipient=None,
                     body="Revision of that reply, staged with only the thread on the command.")
    drafts = sc.fold_drafts()
    assert drafts[id1]["outcome"]["disposition"] == "superseded"
    assert drafts[id2]["outcome"] is None


def test_new_message_to_unknown_recipient_supersedes_nothing(tmp_path):
    id1, _ = _score(tmp_path, thread_ref=None, recipient=None,
                     body="A brand-new message with no recipient on the command line.")
    _score(tmp_path, thread_ref=None, recipient=None,
           body="Another brand-new message with no recipient on the command line.")
    assert sc.fold_drafts()[id1]["outcome"] is None


def test_direct_send_is_never_superseded(tmp_path):
    id1, _ = _score(tmp_path, thread_ref=None, recipient="C123", stage_kind="send",
                     body="Posted straight to the channel, first message of the day.")
    _score(tmp_path, thread_ref=None, recipient="C123",
           body="A later draft to the same channel, a different message entirely.")
    assert sc.fold_drafts()[id1]["outcome"] is None


def test_direct_send_supersedes_nothing(tmp_path):
    id1, _ = _score(tmp_path, thread_ref=None, recipient="C123",
                     body="A pending draft to the channel that hasn't gone out yet.")
    _score(tmp_path, thread_ref=None, recipient="C123", stage_kind="send",
           body="An unrelated message posted straight to the same channel.")
    assert sc.fold_drafts()[id1]["outcome"] is None


def test_fold_renames_legacy_factors_and_drops_stylometric():
    _seed_scored("d-legacy", "Old body.", {"familiarity": 10, "phrasing_complexity": 20,
                                            "task_ambiguity": 30, "input_completeness": 40,
                                            "stylometric": 50}, score=30)
    factors = sc.fold_drafts()["d-legacy"]["scored"]["factors"]
    assert factors == {"familiarity": 10, "stakes": 20, "content_latitude": 30, "fact_support": 40}


# --- outcome: labelling ---

def test_edited_outcome_labels_with_the_model(monkeypatch):
    monkeypatch.setattr(sc, "label_edits", lambda d, s, k: (
        ["tone-voice"], [{"label": "tone-voice", "material": False, "summary": "softened the close"}], False, None))
    draft_id = _seed_scored("d-label", "Original draft body text here today please now.", NEUTRAL, score=50)
    result = sc.record_outcome(draft_id, "A rather different body text here today.",
                                discarded=False, edit_nature=[], reason=None)
    assert result["edit_nature"] == ["tone-voice"]
    assert result["changes"][0]["summary"] == "softened the close"
    assert result["material"] is False
    assert result["label_error"] is None


def test_edit_nature_overrides_the_labels_but_not_the_judgment(monkeypatch):
    monkeypatch.setattr(sc, "label_edits", lambda *a: (["tone-voice"], [], True, None))
    draft_id = _seed_scored("d-override", "Original draft body text here today please now.", NEUTRAL, score=50)
    result = sc.record_outcome(draft_id, "A rather different body text here today.",
                                discarded=False, edit_nature=["factual-correction"], reason=None)
    assert result["edit_nature"] == ["factual-correction"]
    assert result["material"] is True


def test_a_small_change_is_judged_too(monkeypatch):
    monkeypatch.setattr(sc, "label_edits", lambda *a: (["factual-correction"], [], True, None))
    body = ("Thanks for the quick reply. The planning meeting is on Tuesday the 4th at 2pm in the usual room, "
            "and I'll bring the draft agenda plus the notes from last month so we can pick up where we left off.")
    draft_id = _seed_scored("d-small", body, NEUTRAL, score=50)
    result = sc.record_outcome(draft_id, body.replace("4th", "5th"), discarded=False, edit_nature=[], reason=None)
    assert result["disposition"] == "sent-as-is" and result["edit_distance"] > 0
    assert result["material"] is True


def test_labelling_failure_is_reported_not_raised():
    draft_id = _seed_scored("d-label-fail", "Original draft body text here today please now.", NEUTRAL, score=50)
    result = sc.record_outcome(draft_id, "A rather different body text here today.",
                                discarded=False, edit_nature=[], reason=None)
    assert result["edit_nature"] == []
    assert "material" not in result
    assert "disabled" in result["label_error"]


def test_label_edits_keeps_only_known_labels(monkeypatch):
    monkeypatch.setattr(sc, "_call_model", lambda *a, **k: ({"changes": [
        {"label": "tone-voice", "material": False, "summary": "a"},
        {"label": "made-up", "material": True, "summary": "b"},
        {"label": "tone-voice", "material": False, "summary": "c"},
        {"label": "structural-rewrite", "material": False, "summary": "d"},
    ]}, None))
    labels, changes, material, error = sc.label_edits("x", "y", "key")
    assert labels == ["tone-voice", "structural-rewrite"]
    assert len(changes) == 3
    assert material is True
    assert error is None


CLOSE = ("The planning meeting is on Tuesday at 2pm in the usual room.",
         "The planning meeting is on Tuesday at 2pm in the usual room.")
APART = ("The planning meeting is on Tuesday at 2pm.", "Can we move the planning meeting to Friday?")


@pytest.mark.parametrize("changes,texts,expected", [
    ([{"label": "tone-voice", "material": False}], APART, False),
    ([{"label": "tone-voice", "material": False}, {"label": "factual-correction", "material": True}], APART, True),
    ([], CLOSE, False),
    ([], APART, None),
    ([{"label": "tone-voice", "material": False}, {"label": "tone-voice"}], APART, None),
    ([{"label": "tone-voice", "material": "yes"}], APART, None),
    (["reworded the ask"], APART, None),
])
def test_label_edits_judges_the_whole_send(monkeypatch, changes, texts, expected):
    monkeypatch.setattr(sc, "_call_model", lambda *a, **k: ({"changes": changes}, None))
    _, _, material, error = sc.label_edits(*texts, "key")
    assert material is expected and (error is None) == (expected is not None)


@pytest.mark.parametrize("reply", [{}, {"changes": None}, {"edits": []}])
def test_label_edits_without_a_change_list_is_unjudged(monkeypatch, reply):
    monkeypatch.setattr(sc, "_call_model", lambda *a, **k: (reply, None))
    _, _, material, error = sc.label_edits(*CLOSE, "key")
    assert material is None and error


def test_judge_past_judges_each_unjudged_changed_draft_once(monkeypatch):
    import send_confidence_model as scm
    for draft_id in ("d-past", "d-same", "d-gone"):
        _seed_scored(draft_id, "Original draft body text here today please now.", NEUTRAL, score=50)
    sc.record_outcome("d-past", "A rather different body text here today.", discarded=False, edit_nature=[], reason=None)
    sc.record_outcome("d-same", "Original draft body text here today please now.",
                      discarded=False, edit_nature=[], reason=None)
    sc.record_outcome("d-gone", "A rather different body text here today.", discarded=False, edit_nature=[], reason=None)
    os.remove(os.path.join(sc.drafts_dir(), "d-gone.sent.txt"))
    before = sc.fold_drafts()["d-past"]["outcome"]
    assert scm.target(before) == 0

    assert sc.judge_past(dry_run=True) == {"judged": ["d-past"], "material": [], "cosmetic": [], "failed": [],
                                           "missing": ["d-gone"]}
    monkeypatch.setattr(sc, "label_edits", lambda d, s, k: (
        ["tone-voice"], [{"label": "tone-voice", "material": False}], False, None))
    assert sc.judge_past()["cosmetic"] == ["d-past"]
    after = sc.fold_drafts()["d-past"]["outcome"]
    assert after["material"] is False and after["judged_later"] is True
    assert after["edit_nature"] == before["edit_nature"] and after["edit_distance"] == before["edit_distance"]
    assert before["ts"] < after["ts"] and after["ts"][:19] == before["ts"][:19]
    assert scm.target(after) == 1

    monkeypatch.setattr(sc, "label_edits", lambda *a: pytest.fail("a judged draft is never judged again"))
    assert sc.judge_past()["judged"] == []


def test_judge_past_leaves_a_failed_call_for_the_next_run(monkeypatch):
    _seed_scored("d-fail", "Original draft body text here today please now.", NEUTRAL, score=50)
    sc.record_outcome("d-fail", "A rather different body text here today.", discarded=False, edit_nature=[], reason=None)
    assert sc.judge_past()["failed"] == ["d-fail"]
    assert "material" not in sc.fold_drafts()["d-fail"]["outcome"]


# --- outcome: when a learning session spawns ---

def test_sent_as_is_with_middling_score_spawns_nothing(tmp_path):
    draft_id, body = _score(tmp_path, rule_coverage=3)
    result = sc.record_outcome(draft_id, body, discarded=False, edit_nature=[], reason=None)
    assert result["disposition"] == "sent-as-is"
    assert result["edit_distance"] <= 0.01
    assert result["learn_reasons"] == []
    assert result["dispatch"] is None


def test_html_staged_draft_sent_as_plain_text_is_sent_as_is(tmp_path):
    draft_id, body = _score(tmp_path, rule_coverage=3)
    path = os.path.join(sc.drafts_dir(), f"{draft_id}.txt")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(f"<p>{body}</p>")
    result = sc.record_outcome(draft_id, body, discarded=False, edit_nature=[], reason=None)
    assert result["disposition"] == "sent-as-is"
    assert result["learn_reasons"] == []


def test_staged_slack_mention_token_reads_as_the_sent_mention(tmp_path, monkeypatch):
    monkeypatch.setattr(sc, "_slack_display_name", lambda slack_id: "Dana Avery")
    draft_id, body = _score(tmp_path, rule_coverage=3)
    path = os.path.join(sc.drafts_dir(), f"{draft_id}.txt")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(f"<@U0123ABCD> {body}")
    result = sc.record_outcome(draft_id, f"@Dana Avery {body}", discarded=False, edit_nature=[], reason=None)
    assert result["disposition"] == "sent-as-is"
    assert result["learn_reasons"] == []


def test_slack_sent_file_holding_the_raw_mention_token_is_sent_as_is(tmp_path, monkeypatch):
    monkeypatch.setattr(sc, "_slack_display_name", lambda slack_id: "Dana Avery")
    draft_id = _seed_scored("d-slack-mention", "Thanks for thinking of me, <@U0123ABCD>!  I'll take a look",
                            NEUTRAL, score=50, channel="slack")
    result = sc.record_outcome(draft_id, "Thanks for thinking of me, <@U0123ABCD>!  I'll take a look",
                               discarded=False, edit_nature=[], reason=None)
    assert result["edit_distance"] == 0
    assert result["disposition"] == "sent-as-is"


def test_staged_slack_channel_and_usergroup_tokens_read_as_the_sent_names(monkeypatch):
    names = {"C08DBR454UB": "#board-and-ed-only", "S0BOARD": "@board"}
    monkeypatch.setattr(sc, "_slack_display_name", lambda slack_id: names.get(slack_id, slack_id))
    assert sc._plain_text("see <#C08DBR454UB> and <#C999|general>, <!subteam^S0BOARD> "
                          "<!subteam^S0NONE|@ops> by <!date^1392734382^{date_short}|Feb 18>") == \
        "see #board-and-ed-only and #general, @board @ops by Feb 18"


@pytest.mark.parametrize("draft,sent", [
    ("Thanks for the help 🙏", "Thanks for the help :pray:"),
    ("Looks good 👍", "Looks good :thumbsup:"),
    ("Looks good :thumbsup:", "Looks good :+1:"),
    ("Love it ❤️", "Love it ❤"),
    ("Nice 👍🏻", "Nice :+1::skin-tone-2:"),
    ("Shipped 🧑🏻‍💻", "Shipped :technologist::skin-tone-2:"),
    ("Go team :isc:", "Go team :isc:"),
])
def test_an_emoji_reads_the_same_as_the_shortcode_slack_sends_back(draft, sent):
    draft_id = _seed_scored("d-slack-emoji", draft, NEUTRAL, score=50, channel="slack")
    result = sc.record_outcome(draft_id, sent, discarded=False, edit_nature=[], reason=None)
    assert result["edit_distance"] == 0
    assert result["disposition"] == "sent-as-is"


def test_the_sweep_reads_an_emoji_and_its_shortcode_the_same():
    assert sc.comparable_text("Thanks 🙏 - talk soon ✅") == sc.comparable_text("Thanks :pray: - talk soon :white_check_mark:")


def test_emoji_characters_leave_custom_emoji_clock_times_and_email_symbols_alone():
    text = "at 10:30:45 :isc: :not_an_emoji: © 2026 Acme™"
    assert sc._emoji_characters(text) == text


def test_emoji_character_takes_a_name_or_alias():
    assert [sc.emoji_character(n) for n in ("pray", ":thumbsup:", "+1", "isc")] == ["🙏", "👍", "👍", None]


@pytest.mark.parametrize("sent", [
    "Here is the <https://example.com/doc|draft plan> for you",
    "Here is the draft plan for you",
])
def test_slack_labelled_link_keeps_its_words(sent):
    draft_id = _seed_scored("d-slack-link", "Here is the <https://example.com/doc|draft plan> for you",
                            NEUTRAL, score=50, channel="slack")
    result = sc.record_outcome(draft_id, sent, discarded=False, edit_nature=[], reason=None)
    assert result["edit_distance"] == 0
    with open(os.path.join(sc.drafts_dir(), f"{draft_id}.sent.txt"), encoding="utf-8") as fh:
        assert fh.read() == "Here is the draft plan for you"


def test_factual_correction_implicates_fact_support(tmp_path):
    factors = {**NEUTRAL, "fact_support": 80}
    draft_id = _seed_scored("d-factual", "Original draft body text here today please now.", factors, score=56)
    result = sc.record_outcome(draft_id, "Corrected draft body text here right now please.",
                                discarded=False, edit_nature=["factual-correction"], reason=None)
    assert result["disposition"] == "edited"
    assert result["implicated"] == ["fact_support"]
    assert result["direction"] == "over"
    assert result["miscalibrated"] is True
    assert result["learn_reasons"] == []
    assert result["dispatch"] is None
    assert not os.path.isfile(_brief(draft_id))


def test_factual_correction_implicates_content_latitude(tmp_path):
    factors = {**NEUTRAL, "content_latitude": 85}
    draft_id = _seed_scored("d-latitude", "Original draft body text here today please now.", factors, score=57)
    result = sc.record_outcome(draft_id, "Corrected draft body text here right now please.",
                                discarded=False, edit_nature=["factual-correction"], reason=None)
    assert result["implicated"] == ["content_latitude"]


def test_tone_voice_implicates_rule_coverage_and_familiarity(tmp_path):
    factors = {**NEUTRAL, "rule_coverage": 80, "familiarity": 90}
    draft_id = _seed_scored("d-tone", "Original draft body with enough words to not matter here.", factors, score=64)
    result = sc.record_outcome(draft_id, "Rewritten in a rather different voice entirely.",
                                discarded=False, edit_nature=["tone-voice"], reason=None)
    assert set(result["implicated"]) == {"rule_coverage", "familiarity"}
    assert result["direction"] == "over"
    assert result["learn_reasons"] == ["voice"]


def test_structural_rewrite_implicates_rule_coverage(tmp_path):
    factors = {**NEUTRAL, "rule_coverage": 90}
    draft_id = _seed_scored("d-structural", "Original draft body text right here today.", factors, score=58)
    result = sc.record_outcome(draft_id, "Completely restructured reply body text today.",
                                discarded=False, edit_nature=["structural-rewrite"], reason=None)
    assert result["implicated"] == ["rule_coverage"]


def test_voice_edit_spawns_even_when_the_estimate_was_right(tmp_path):
    factors = {**NEUTRAL, "rule_coverage": 25}
    draft_id = _seed_scored("d-voice-right", "Original draft body text right here today.", factors, score=45)
    result = sc.record_outcome(draft_id, "Reworded draft body text right here today.",
                                discarded=False, edit_nature=["tone-voice"], reason=None)
    assert result["direction"] is None
    assert result["miscalibrated"] is False
    assert result["learn_reasons"] == ["voice"]
    assert result["dispatch"] is not None


def test_factual_correction_the_estimate_saw_coming_spawns_nothing(tmp_path):
    factors = {**NEUTRAL, "fact_support": 30}
    draft_id = _seed_scored("d-fact-right", "Original draft body text right here today.", factors, score=46)
    result = sc.record_outcome(draft_id, "Corrected draft body text right here today.",
                                discarded=False, edit_nature=["factual-correction"], reason=None)
    assert result["learn_reasons"] == []
    assert result["dispatch"] is None


def test_composite_high_fallback(tmp_path):
    draft_id = _seed_scored("d-composite", "Original draft body text for the fallback test today.",
                             NEUTRAL, score=80)
    result = sc.record_outcome(draft_id, "Edited body text with one small tweak added in.",
                                discarded=False, edit_nature=["factual-correction"], reason=None)
    assert result["implicated"] == ["composite"]
    assert result["direction"] == "over"


def test_under_confident_sent_as_is_is_logged_without_spawning(tmp_path):
    factors = {"familiarity": 20, "stakes": 30, "content_latitude": 30, "fact_support": 90, "rule_coverage": 20}
    body = "Body text used for the under-confidence test today."
    draft_id = _seed_scored("d-under", body, factors, score=38)
    result = sc.record_outcome(draft_id, body, discarded=False, edit_nature=[], reason=None)
    assert result["disposition"] == "sent-as-is"
    assert result["direction"] == "under"
    assert result["miscalibrated"] is True
    assert result["learn_reasons"] == []
    assert set(result["under_factors"]) == {"familiarity", "stakes", "content_latitude", "rule_coverage"}
    assert result["dispatch"] is None
    assert not os.path.isfile(_brief(draft_id))


def test_sent_as_is_above_composite_low_logs_under_factors_without_spawning(tmp_path):
    factors = {"familiarity": 20, "stakes": 90, "content_latitude": 90, "fact_support": 90, "rule_coverage": 90}
    body = "Body text used for the under-factor test today."
    draft_id = _seed_scored("d-under-factor", body, factors, score=76)
    result = sc.record_outcome(draft_id, body, discarded=False, edit_nature=[], reason=None)
    assert result["under_factors"] == ["familiarity"]
    assert result["direction"] is None
    assert result["dispatch"] is None
    assert not os.path.isfile(_brief(draft_id))


def test_discarded_low_score_spawns_nothing(tmp_path):
    factors = {f: 30 for f in NEUTRAL}
    draft_id = _seed_scored("d-discard", "Original draft to be discarded entirely today please.", factors, score=30)
    result = sc.record_outcome(draft_id, None, discarded=True, edit_nature=[], reason="stale info")
    assert result["disposition"] == "discarded"
    assert result["edit_distance"] is None
    assert result["reason"] == "stale info"
    assert result["direction"] is None
    assert result["dispatch"] is None


def test_moot_discard_skips_flagging(tmp_path):
    factors = {f: 95 for f in NEUTRAL}
    draft_id = _seed_scored("d-moot", "Original draft that never got sent through this channel.", factors, score=94)
    result = sc.record_outcome(draft_id, None, discarded=True, edit_nature=[],
                                reason="replied directly in the portal instead", moot=True)
    assert result["disposition"] == "discarded"
    assert result["direction"] is None
    assert result["implicated"] == []
    assert result["miscalibrated"] is False
    assert result["moot"] is True
    assert result["dispatch"] is None
    assert not os.path.isfile(_brief(draft_id))


def test_cli_outcome_moot_flag_suppresses_dispatch(tmp_path):
    factors = {f: 95 for f in NEUTRAL}
    draft_id = _seed_scored("d-moot-cli", "Original draft that never got sent through this channel.", factors, score=94)
    r = run_cli(["outcome", "--draft-id", draft_id, "--discarded", "--moot",
                 "--reason", "handled in the portal directly"])
    assert r.returncode == 0
    assert "discarded" in r.stdout
    assert "miscalibrated" not in r.stdout


# --- the brief ---

def test_redline_strikes_removed_words_and_bolds_added_ones():
    merged = sc.redline("Hi Pooi - great news.\n\nEnjoy!", "Hi Pooi - great news.\n\nWe are on it now.\n\nEnjoy!")
    assert "***We are on it now.***" in merged
    assert "~~" not in merged
    swapped = sc.redline("sounds good", "sounds great")
    assert swapped == "sounds ~~good~~***great***"


def test_brief_names_the_procedure_and_carries_both_texts(tmp_path):
    factors = {**NEUTRAL, "rule_coverage": 90}
    draft_id = _seed_scored("d-brief", "Hi there.\nThe draft line.", factors, score=60,
                             channel="slack", uncertain_spots="- the second line")
    result = sc.record_outcome(draft_id, "Hi there.\nThe sent line.",
                                discarded=False, edit_nature=["tone-voice"], reason=None)
    with open(_brief(draft_id), encoding="utf-8") as fh:
        brief = fh.read()
    assert brief.startswith("# Learn from send: slack to a@b.com")
    assert "This repo is public." in brief
    assert f"Follow `{sc.PROCEDURE_PATH}`" in brief
    assert "The draft line." in brief and "The sent line." in brief
    assert "Voice edit" in brief
    assert "Over-confident" not in brief and "Under-confident" not in brief
    assert "- the second line" in brief
    assert "authoring-rules/SKILL.md" in brief
    assert "weights.json" not in brief and "weights-suggest" not in brief
    assert "uncertainty-aspects.md" not in brief.split("## Files you may change")[1]
    assert '--title "Learn from send: slack to a@b.com"' in result["dispatch"]


def test_title_uses_recipient_passed_at_outcome_when_stage_had_none():
    draft_id = _seed_scored("d-norecip", "Hi.\nDraft.", {**NEUTRAL, "rule_coverage": 90}, score=60)
    sc._append_event({"event": "scored", "v": 2, "draft_id": "d-norecip2", "ts": "2026-09-28T10:00:00-05:00",
                      "sha256": "y" * 64, "channel": "gmail", "recipient": None, "thread_ref": "t2",
                      "factors": {**NEUTRAL, "rule_coverage": 90}, "score": 60, "errors": []})
    with open(os.path.join(sc.drafts_dir(), "d-norecip2.txt"), "w", encoding="utf-8") as fh:
        fh.write("Hi.\nDraft.")
    unnamed = sc.record_outcome("d-norecip2", "Hi.\nSent.", discarded=False, edit_nature=["tone-voice"], reason=None)
    assert '--title "Learn from send: gmail to unknown"' in unnamed["dispatch"]
    sc._append_event({"event": "scored", "v": 2, "draft_id": "d-norecip3", "ts": "2026-09-28T10:00:00-05:00",
                      "sha256": "z" * 64, "channel": "gmail", "recipient": None, "thread_ref": "t3",
                      "factors": {**NEUTRAL, "rule_coverage": 90}, "score": 60, "errors": []})
    with open(os.path.join(sc.drafts_dir(), "d-norecip3.txt"), "w", encoding="utf-8") as fh:
        fh.write("Hi.\nDraft.")
    named = sc.record_outcome("d-norecip3", "Hi.\nSent.", discarded=False, edit_nature=["tone-voice"],
                              reason=None, recipient="pat@example.org")
    assert '--title "Learn from send: gmail to pat@example.org"' in named["dispatch"]


def _slack_scored(recipient):
    return {"channel": "slack", "recipient": recipient}


def test_title_names_the_person_behind_a_slack_id(monkeypatch):
    sc._slack_display_name.cache_clear()
    monkeypatch.setattr(sc, "_client_script", lambda plugin, script: "/fake/slack.js")
    seen = []

    class Done:
        returncode, stdout, stderr = 0, "Pat Example\n", ""

    def fake_run(args, **kw):
        seen.append(args)
        return Done()

    monkeypatch.setattr(sc.subprocess, "run", fake_run)
    assert sc._spawn_title(_slack_scored("D0ABC1234")) == "Learn from send: slack to Pat Example"
    assert seen[0][-1] == "--resolve-name=D0ABC1234"


def test_title_keeps_the_slack_id_when_the_lookup_fails(monkeypatch):
    sc._slack_display_name.cache_clear()
    monkeypatch.setattr(sc, "_client_script", lambda plugin, script: "/fake/slack.js")

    class Failed:
        returncode, stdout, stderr = 1, "", "Error: boom"

    monkeypatch.setattr(sc.subprocess, "run", lambda *a, **k: Failed())
    assert sc._spawn_title(_slack_scored("D0ABC1234")) == "Learn from send: slack to D0ABC1234"
    sc._slack_display_name.cache_clear()
    monkeypatch.setattr(sc, "_client_script", lambda plugin, script: None)
    assert sc._spawn_title(_slack_scored("D0ABC1234")) == "Learn from send: slack to D0ABC1234"


def test_title_leaves_a_readable_recipient_alone(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("no lookup expected")

    monkeypatch.setattr(sc.subprocess, "run", boom)
    assert sc._spawn_title({"channel": "gmail", "recipient": "pat@example.org"}) == "Learn from send: gmail to pat@example.org"
    assert sc._spawn_title(_slack_scored("Pat Example")) == "Learn from send: slack to Pat Example"


def test_procedure_file_exists():
    repo_root = os.path.dirname(os.path.dirname(os.path.dirname(PACKAGE_DIR)))
    assert os.path.isfile(os.path.join(repo_root, sc.PROCEDURE_PATH))


# --- CLI ---

def test_body_file_lookup_finds_draft_id(tmp_path):
    draft_id, body = _score(tmp_path)
    body_file = tmp_path / "staged.md"
    body_file.write_text(body, encoding="utf-8")
    assert sc._find_draft_id_by_body_file(str(body_file)) == draft_id


def test_cli_outcome_and_show_roundtrip(tmp_path):
    draft_id, body = _score(tmp_path)
    sent_file = tmp_path / "sent.md"
    sent_file.write_text(body, encoding="utf-8")

    r = run_cli(["outcome", "--draft-id", draft_id, "--sent-file", str(sent_file)])
    assert r.returncode == 0
    assert "sent-as-is" in r.stdout

    r2 = run_cli(["show", draft_id])
    assert r2.returncode == 0
    parsed = json.loads(r2.stdout)
    assert parsed["scored"]["draft_id"] == draft_id
    assert parsed["outcome"]["disposition"] == "sent-as-is"


def test_cli_outcome_reports_labelling_failure(tmp_path):
    draft_id = _seed_scored("d-cli-label", "Original draft body text here today please now.", NEUTRAL, score=50)
    sent_file = tmp_path / "sent.md"
    sent_file.write_text("A rather different body text here today.", encoding="utf-8")
    r = run_cli(["outcome", "--draft-id", draft_id, "--sent-file", str(sent_file)])
    assert r.returncode == 0
    assert "labelling failed" in r.stdout
    assert "--edit-nature" in r.stdout


def test_cli_outcome_rejects_unknown_label(tmp_path):
    draft_id = _seed_scored("d-cli-bad", "Original draft body.", NEUTRAL, score=50)
    sent_file = tmp_path / "sent.md"
    sent_file.write_text("Changed body.", encoding="utf-8")
    r = run_cli(["outcome", "--draft-id", draft_id, "--sent-file", str(sent_file),
                 "--edit-nature", "scope-recipient"])
    assert r.returncode == 2
    assert "unknown" in r.stderr


def test_cli_outcome_body_file_lookup(tmp_path):
    draft_id, body = _score(tmp_path)
    staged = tmp_path / "staged.md"
    staged.write_text(body, encoding="utf-8")

    r = run_cli(["outcome", "--body-file", str(staged), "--discarded", "--reason", "no longer needed"])
    assert r.returncode == 0
    assert draft_id in r.stdout


# --- transcript context + familiarity ---

def _write_transcript(tmp_path, entries):
    path = tmp_path / "transcript.jsonl"
    path.write_text("\n".join(json.dumps(e) for e in entries) + "\n", encoding="utf-8")
    return str(path)


def _human(text, **extra):
    return {"type": "user", "message": {"role": "user", "content": text}, **extra}


def _tool_result(text):
    return {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": text}]}}


def test_transcript_context_reads_ask_inputs_and_turns(tmp_path):
    path = _write_transcript(tmp_path, [
        {"type": "system", "sessionKind": "bg"},
        _human("Reply to Dana confirming Tuesday."),
        _tool_result("From: Dana\nCan we meet Tuesday at 2pm?"),
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "Drafting."}]}},
        _human([{"type": "text", "text": "Base directory for this skill: ..."}], isMeta=True),
        _human("<system-reminder>hook context</system-reminder>Make it shorter."),
        _human("<task-notification>agent done</task-notification>"),
    ])
    found = sc.transcript_context(path)
    assert found["ask"] == "Reply to Dana confirming Tuesday.\n\nMake it shorter."
    assert found["inputs"] == "From: Dana\nCan we meet Tuesday at 2pm?"
    assert found["turns_before_draft"] == 1
    assert found["session_kind"] == "background"


def test_transcript_context_caps_inputs_keeping_the_latest(tmp_path):
    path = _write_transcript(tmp_path, [_human("Go."), _tool_result("old " * 5000), _tool_result("newest result")])
    found = sc.transcript_context(path)
    assert len(found["inputs"]) == sc.INPUTS_CHAR_CAP
    assert found["inputs"].endswith("newest result")


def test_transcript_context_missing_file_is_all_none():
    assert sc.transcript_context("nope.jsonl") == {
        "ask": None, "inputs": None, "turns_before_draft": None, "session_kind": None}
    assert sc.transcript_context(None)["ask"] is None


def test_prior_session_count_counts_other_sessions_once_each():
    events = [
        {"event": "staged", "recipient": "a@b.com", "session_id": "s1"},
        {"event": "staged", "recipient": "a@b.com", "session_id": "s1"},
        {"event": "staged", "recipient": "a@b.com", "session_id": "s2"},
        {"event": "staged", "recipient": "a@b.com", "session_id": "now"},
        {"event": "staged", "recipient": "c@d.com", "session_id": "s3"},
    ]
    assert sc.prior_session_count("a@b.com", "now", events) == 2
    assert sc.prior_session_count("new@x.com", "now", events) == 0
    assert sc.prior_session_count(None, "now", events) is None
    assert sc.prior_session_count("self", "now", events) is None


# --- weights-suggest ---

def test_weights_suggest_below_min_n_proposes_nothing():
    for i in range(19):
        draft_id = _seed_scored(f"d-below-{i}", "Body text here for the below-min-n test today please.",
                                 NEUTRAL, score=50)
        _seed_outcome(draft_id, "sent-as-is" if i % 2 == 0 else "edited")
    result = sc.suggest_weights()
    assert result["n"] == 19
    assert result["proposed"] is None


def test_weights_suggest_fits_and_renormalizes(monkeypatch):
    fixed = {"version": 3, "weights": dict(sc.DEFAULT_WEIGHTS["weights"]),
             "thresholds": sc.DEFAULT_WEIGHTS["thresholds"]}
    monkeypatch.setattr(sc, "_load_weights", lambda: fixed)

    for i in range(20):
        untouched = i % 2 == 0
        factors = {**NEUTRAL, "stakes": 100 if untouched else 0}
        draft_id = _seed_scored(f"d-fit-{i}", "Body text here for the weights fitting test today.",
                                 factors, score=50)
        _seed_outcome(draft_id, "sent-as-is" if untouched else "edited")

    result = sc.suggest_weights()
    assert result["n"] == 20
    assert result["correlations"]["stakes"] == 1.0
    for f in ("familiarity", "content_latitude", "fact_support", "rule_coverage"):
        assert result["correlations"][f] == 0.0
    proposed = result["proposed"]["weights"]
    assert result["proposed"]["version"] == 4
    assert proposed["stakes"] == pytest.approx(0.2941, abs=1e-3)
    for f in ("familiarity", "content_latitude", "fact_support", "rule_coverage"):
        assert proposed[f] == pytest.approx(0.1765, abs=1e-3)


def test_weights_suggest_step_cap_and_clamp(monkeypatch):
    fixed = {"version": 1, "weights": {"familiarity": 0.38, "stakes": 0.02,
             "content_latitude": 0.2, "fact_support": 0.2, "rule_coverage": 0.2},
             "thresholds": sc.DEFAULT_WEIGHTS["thresholds"]}
    monkeypatch.setattr(sc, "_load_weights", lambda: fixed)

    for i in range(20):
        untouched = i % 2 == 0
        factors = {**NEUTRAL, "familiarity": 100 if untouched else 0}
        draft_id = _seed_scored(f"d-clamp-{i}", "Body text here for the weights clamp test today.",
                                 factors, score=50)
        _seed_outcome(draft_id, "sent-as-is" if untouched else "edited")

    result = sc.suggest_weights()
    proposed = result["proposed"]["weights"]
    # familiarity's step is capped at +0.05 (0.38 -> 0.43, clamped to 0.40) before renormalizing;
    # stakes' post-step value (~0.0185) is floored at 0.05 by the clamp.
    assert proposed["familiarity"] == pytest.approx(0.4444, abs=1e-3)
    assert proposed["stakes"] == pytest.approx(0.0556, abs=1e-3)
    for f in ("content_latitude", "fact_support", "rule_coverage"):
        assert proposed[f] == pytest.approx(0.1667, abs=1e-3)


def test_weights_suggest_leaves_an_unfitted_factor_at_its_current_share(monkeypatch):
    fixed = {"version": 2, "weights": dict(sc.DEFAULT_WEIGHTS["weights"]),
             "thresholds": sc.DEFAULT_WEIGHTS["thresholds"]}
    monkeypatch.setattr(sc, "_load_weights", lambda: fixed)

    for i in range(20):
        untouched = i % 2 == 0
        factors = {**NEUTRAL, "rule_coverage": None, "stakes": 100 if untouched else 0}
        draft_id = _seed_scored(f"d-unfit-{i}", "Body text here for the unfitted-factor test.",
                                 factors, score=50)
        _seed_outcome(draft_id, "sent-as-is" if untouched else "edited")

    result = sc.suggest_weights()
    assert "rule_coverage" not in result["correlations"]
    proposed = result["proposed"]["weights"]
    assert proposed["stakes"] > proposed["familiarity"]
    assert proposed["rule_coverage"] > proposed["familiarity"]


# --- record_stage + the detached scorer ---

STAGE_META = {"channel": "gmail", "account": None, "recipient": None, "thread_ref": "M1",
              "stage_kind": "draft", "script": "gmail.js", "verb": "--reply",
              "session_id": "s1", "session_kind": "live", "body_format": "text"}


def _capture_spawns(monkeypatch):
    spawns = []
    monkeypatch.setattr(sc, "_spawn_detached", lambda args: spawns.append(args))
    return spawns


def test_record_stage_logs_and_queues_one_scorer(monkeypatch):
    spawns = _capture_spawns(monkeypatch)
    body = "Thanks - Tuesday works."
    sha = hashlib.sha256(body.encode("utf-8")).hexdigest()
    job = sc.record_stage(body, sha, STAGE_META)
    assert job and os.path.isfile(job)
    assert spawns == [[sys.executable, os.path.abspath(sc.__file__), "auto-score", job]]
    staged = [e for e in sc.load_events() if e["event"] == "staged"]
    assert len(staged) == 1 and staged[0]["sha256"] == sha and staged[0]["session_id"] == "s1"

    assert sc.record_stage(body, sha, STAGE_META) is None
    assert len(spawns) == 1
    assert len([e for e in sc.load_events() if e["event"] == "staged"]) == 2


def test_record_stage_takes_over_a_stale_job(monkeypatch):
    spawns = _capture_spawns(monkeypatch)
    body = "A draft whose earlier scorer crashed."
    sha = hashlib.sha256(body.encode("utf-8")).hexdigest()
    job = sc.record_stage(body, sha, STAGE_META)
    old = os.path.getmtime(job) - sc.STALE_JOB_SECONDS - 10
    os.utime(job, (old, old))
    assert sc.record_stage(body, sha, STAGE_META) == job
    assert len(spawns) == 2


def test_record_stage_skips_an_already_scored_hash(tmp_path, monkeypatch):
    spawns = _capture_spawns(monkeypatch)
    draft_id, body = _score(tmp_path)
    sha = hashlib.sha256(body.encode("utf-8")).hexdigest()
    assert sc.record_stage(body, sha, STAGE_META) is None
    assert spawns == []


def test_auto_score_job_scores_and_cleans_up(monkeypatch):
    _capture_spawns(monkeypatch)
    body = "Confirmed for Tuesday."
    sha = hashlib.sha256(body.encode("utf-8")).hexdigest()
    job = sc.record_stage(body, sha, STAGE_META)
    assert run_cli(["auto-score", job]).returncode == 0
    assert not os.path.exists(job)
    scored = [e for e in sc.load_events() if e["event"] == "scored"]
    assert len(scored) == 1
    assert (scored[0]["source"], scored[0]["session_id"], scored[0]["thread_ref"]) == ("gate", "s1", "M1")


def test_auto_score_builds_context_from_transcript_receipt_and_log(tmp_path, monkeypatch):
    _capture_spawns(monkeypatch)
    seen = {}

    def fake_judge(ctx, body, aspects, key):
        seen.update(ctx)
        return {"stakes": {"rating": 2, "rationale": "x"},
                "content_latitude": {"rating": 2, "rationale": "y"},
                "claims": [{"text": "Tuesday", "supported": True}]}, None
    monkeypatch.setattr(sc, "run_judge", fake_judge)
    transcript = _write_transcript(tmp_path, [
        _human("Reply to Dana confirming Tuesday."),
        _tool_result("Dana: does Tuesday at 2pm work?"),
        _human("Shorter, please."),
    ])
    sc._append_event({"event": "staged", "recipient": "dana@x.com", "session_id": "earlier"})
    meta = {**STAGE_META, "recipient": "dana@x.com", "transcript_path": transcript,
            "rule_coverage": 4, "uncertain_spots": "- the sign-off"}
    body = "Tuesday at 2pm works - see you then."
    sha = hashlib.sha256(body.encode("utf-8")).hexdigest()
    job = sc.record_stage(body, sha, meta)
    assert sc.cmd_auto_score(job) == 0
    assert seen["ask"] == "Reply to Dana confirming Tuesday.\n\nShorter, please."
    assert seen["inputs"] == "Dana: does Tuesday at 2pm work?"
    scored = [e for e in sc.load_events() if e["event"] == "scored"][0]
    assert scored["turns_before_draft"] == 1
    assert scored["features"]["sent_count"] == 1
    assert scored["factors"]["rule_coverage"] == 75
    assert scored["factors"]["fact_support"] == 100
    assert scored["factors"]["content_latitude"] == 75 - 5
    assert scored["uncertain_spots"] == "- the sign-off"


def test_auto_score_skips_when_a_row_landed_meanwhile(tmp_path, monkeypatch):
    _capture_spawns(monkeypatch)
    body = "This is a test draft confirming the meeting on Tuesday at 2pm."
    sha = hashlib.sha256(body.encode("utf-8")).hexdigest()
    job = sc.record_stage(body, sha, STAGE_META)
    _score(tmp_path, body=body)
    assert sc.cmd_auto_score(job) == 0
    assert len([e for e in sc.load_events() if e["event"] == "scored"]) == 1
    assert not os.path.exists(job)


def test_auto_score_with_a_missing_job_exits_0():
    assert sc.cmd_auto_score("does-not-exist.json") == 0


def test_scoring_body_extracts_outlook_json():
    assert sc.scoring_body(json.dumps({"body": "<p>Hi &amp; bye</p>"}), "outlook-json") == "Hi & bye"
    assert sc.scoring_body(json.dumps({"comment": "Plain reply"}), "outlook-json") == "Plain reply"
    assert sc.scoring_body("not json", "outlook-json") == "not json"
    assert sc.scoring_body("Plain body", "text") == "Plain body"


def test_spawn_detached_outlives_its_parent(tmp_path):
    marker = tmp_path / "marker.txt"
    child = tmp_path / "child.py"
    child.write_text(
        "import sys, time\ntime.sleep(1)\nopen(sys.argv[1], 'w').write('done')\n", encoding="utf-8")
    parent = tmp_path / "parent.py"
    parent.write_text(
        "import sys\nsys.path.insert(0, sys.argv[1])\nimport send_confidence as sc\n"
        "sc._spawn_detached([sys.executable, sys.argv[2], sys.argv[3]])\n", encoding="utf-8")
    r = subprocess.run([sys.executable, str(parent), PACKAGE_DIR, str(child), str(marker)],
                       capture_output=True, text=True, timeout=10)
    assert r.returncode == 0
    assert not marker.exists()
    deadline = time.time() + 15
    while not (marker.exists() and marker.read_text()) and time.time() < deadline:
        time.sleep(0.2)
    assert marker.read_text() == "done"


# --- the outcome sweep ---

import datetime as _dt  # noqa: E402

NOW = _dt.datetime(2026, 10, 26, 12, 0, tzinfo=_dt.timezone.utc)
SIG_HTML = 'Russ Rutledge<br>Executive Director<br><a href="https://example.org/">https://example.org/</a>'


def _seed_pending(draft_id, body, *, channel="gmail", ts="2026-10-20T10:00:00+00:00", recipient=None,
                  thread_ref=None, sha=None, account=None):
    os.makedirs(sc.drafts_dir(), exist_ok=True)
    with open(os.path.join(sc.drafts_dir(), f"{draft_id}.txt"), "w", encoding="utf-8") as fh:
        fh.write(body)
    sc._append_event({
        "event": "scored", "v": 3, "draft_id": draft_id, "ts": ts, "sha256": sha or draft_id,
        "channel": channel, "account": account, "recipient": recipient, "thread_ref": thread_ref,
        "score": 80, "factors": NEUTRAL, "features": {},
    })
    return draft_id, sc.fold_drafts()[draft_id]["scored"], body


def _mail(text, sent="2026-10-20T12:00:00Z", to=("a@example.org",), refs=(), mid="<sent-1@x>", thread_id=""):
    return {"id": mid, "threadId": thread_id, "inReplyTo": refs[-1] if refs else "", "references": list(refs),
            "to": list(to), "cc": [], "sent": sent, "text": text}


def _slack(text, channel="C0123ABCD", ts="1792000000.000100", thread_ts="", sent="2026-10-20T12:00:00Z"):
    return {"channel": channel, "ts": ts, "threadTs": thread_ts, "sent": sent, "text": text}


def test_comparable_text_cuts_the_quote_and_signature_and_reduces_links():
    sig = sc.comparable_text(SIG_HTML)
    sent = ("Hi Ana - the [ignored] listing is live:\nVacancies <https://example.org/v>.\n\n"
            "Russ Rutledge\nExecutive Director\nhttps://example.org/\n\n"
            "On Tue, Oct 13, 2026 at 8:26 AM Ana <\nana@example.org> wrote:\n> earlier text\n")
    draft = "Hi Ana - the [ignored] listing is live: [Vacancies](https://example.org/v)."
    assert sc.comparable_text(sent, sig) == "Hi Ana - the [ignored] listing is live: Vacancies."
    assert sc.comparable_text(draft, sig) == sc.comparable_text(sent, sig)


@pytest.mark.parametrize("account,env", [(None, "GMAIL_SIGNATURE_HTML"), ("work-2", "GMAIL_SIGNATURE_HTML_WORK_2")])
def test_outcome_counts_no_edit_for_the_signature_appended_at_send(monkeypatch, account, env):
    monkeypatch.setenv(env, SIG_HTML)
    draft_id, _, body = _seed_pending("d-signed", "Hi Ana,\n\nThe listing is live.", account=account)
    sent = body + "\n\nRuss Rutledge\nExecutive Director\nhttps://example.org/\n\nOn Tue, Oct 13, 2026 Ana wrote:\n> hi\n"
    result = sc.record_outcome(draft_id, sent, discarded=False, edit_nature=[], reason=None)
    assert (result["disposition"], result["edit_distance"]) == ("sent-as-is", 0.0)
    with open(os.path.join(sc.drafts_dir(), f"{draft_id}.sent.txt"), "r", encoding="utf-8") as fh:
        assert fh.read() == body


@pytest.mark.parametrize("body,appended", [
    ("Thanks, Russ", "\n\nRuss"), ("Thanks, Russ", ""), ("Russell will look.", ""),
])
def test_outcome_counts_no_edit_when_the_body_holds_the_signature_words(monkeypatch, body, appended):
    monkeypatch.setenv("GMAIL_SIGNATURE_HTML", "Russ")
    draft_id, _, _ = _seed_pending("d-signed-name", body)
    result = sc.record_outcome(draft_id, body + appended, discarded=False, edit_nature=[], reason=None)
    assert result["edit_distance"] == 0.0


def test_comparable_text_reduces_slack_mrkdwn_links_to_their_label():
    assert sc.comparable_text("See <https://x.org/a|the *agenda*> today") == "See the agenda today"


# --- email is rich text: a formatting round trip is not an edit ---

MD_DRAFT = (
    "Hi Sam - good to see you last week.\n\n"
    "Thanks for sharing [the Spring Meetup](https://example.org/meetup/) with your team.\n"
    "It is remote, so anyone can join.\n\n"
    "Use the code `TEAM-26` when you register.\n\n"
    "Here's a blurb:\n\n"
    "> The **Spring Meetup** is May 4 - join free at [ex.org/m](https://ex.org/m)\n\n"
    "* agenda posted\n"
    "* slides after\n"
)
# The plain-text alternative a mail client derives from the rendered HTML of MD_DRAFT.
PLAIN_ALTERNATIVE = (
    "Hi Sam - good to see you last week.\n\n"
    "Thanks for sharing the Spring Meetup <https://example.org/meetup/> with your team. It is "
    "remote, so anyone can join.\n\n"
    "Use the code TEAM-26 when you register.\n\n"
    "Here's a blurb:\n\n"
    "The *Spring Meetup* is May 4 - join free at ex.org/m\n\n"
    "   - agenda posted\n"
    "   - slides after\n\n"
    "On Mon, May 1, 2026 at 9:00 AM Sam <sam@example.org> wrote:\n> earlier text\n"
)
SENT_HTML = (
    "<p>Hi Sam - good to see you last week.</p>"
    '<p>Thanks for sharing <a href="https://example.org/meetup/">the Spring Meetup</a> with your team.\n'
    "It is remote, so anyone can join.</p>"
    "<p>Use the code <code>TEAM-26</code> when you register.</p>"
    "<p>Here's a blurb:</p>"
    '<blockquote><p>The <strong>Spring Meetup</strong> is May 4 - join free at '
    '<a href="https://ex.org/m">ex.org/m</a></p></blockquote>'
    "<ul><li>agenda posted</li><li>slides after</li></ul>"
)


def test_rendered_text_reads_markdown_html_and_plain_alternative_the_same():
    expected = (
        "Hi Sam - good to see you last week.\n\n"
        "Thanks for sharing the Spring Meetup with your team. It is remote, so anyone can join.\n\n"
        "Use the code TEAM-26 when you register.\n\n"
        "Here's a blurb:\n\n"
        "The Spring Meetup is May 4 - join free at ex.org/m\n\n"
        "- agenda posted\n- slides after"
    )
    assert sc.rendered_text(MD_DRAFT) == expected
    assert sc.rendered_text(PLAIN_ALTERNATIVE) == expected
    assert sc.rendered_text(SENT_HTML) == expected


@pytest.mark.parametrize("staged", [
    "![The lake at dawn](lake.jpg)", "![](<my lake.jpg>)", '<img src="lake.jpg" alt="The lake at dawn">',
])
@pytest.mark.parametrize("sent", [
    "Here's the view.\n\n[image: The lake at dawn]\n\nSam",
    '<p>Here\'s the view.</p><p><img src="cid:abc" alt="The lake at dawn"></p><p>Sam</p>',
])
def test_email_inline_image_records_sent_as_is(monkeypatch, staged, sent):
    monkeypatch.setattr(sc, "label_edits", lambda *a: pytest.fail("a round trip has no edits to label"))
    draft_id = _seed_scored("d-image", f"Here's the view.\n\n{staged}\n\nSam", NEUTRAL, score=50)
    result = sc.record_outcome(draft_id, sent, discarded=False, edit_nature=[], reason=None)
    assert (result["disposition"], result["edit_distance"]) == ("sent-as-is", 0.0)


def test_email_formatting_round_trip_records_sent_as_is(monkeypatch):
    monkeypatch.setattr(sc, "label_edits", lambda *a: pytest.fail("a round trip has no edits to label"))
    draft_id = _seed_scored("d-rich", MD_DRAFT, NEUTRAL, score=50)
    result = sc.record_outcome(draft_id, PLAIN_ALTERNATIVE, discarded=False, edit_nature=[], reason=None)
    assert result["disposition"] == "sent-as-is"
    assert result["edit_distance"] == 0.0


def test_email_word_edit_is_labelled_and_briefed_in_rendered_form(monkeypatch):
    seen = {}

    def label(draft, sent, key):
        seen.update(draft=draft, sent=sent)
        return ["tone-voice"], [{"label": "tone-voice", "summary": "added a detail"}], True, None
    monkeypatch.setattr(sc, "label_edits", label)
    draft_id = _seed_scored("d-rich-edit", MD_DRAFT, NEUTRAL, score=50)
    sent = PLAIN_ALTERNATIVE.replace("May 4 -", "May 4, with a guest keynote -")
    result = sc.record_outcome(draft_id, sent, discarded=False, edit_nature=[], reason=None)
    assert result["disposition"] == "edited"
    assert "](" not in seen["draft"] and "`" not in seen["draft"] and "<https" not in seen["sent"]
    with open(_brief(draft_id), encoding="utf-8") as fh:
        redline = fh.read().split("## Redline")[1].split("## Diff")[0]
    assert "May ~~4~~***4, with a guest keynote*** - join" in redline
    assert "https://" not in redline and "`" not in redline


def test_slack_outcome_keeps_its_markup(monkeypatch):
    monkeypatch.setattr(sc, "label_edits", lambda *a: (["tone-voice"], [], False, None))
    draft_id = _seed_scored("d-slack-raw", "Ship it `today` please, the whole team agrees.", NEUTRAL,
                            score=50, channel="slack")
    result = sc.record_outcome(draft_id, "Ship it today please, the whole team agrees.",
                               discarded=False, edit_nature=[], reason=None)
    assert result["edit_distance"] > 0


def test_conversation_confirms_by_references_and_vetoes_disjoint_recipients():
    _, scored, _ = _seed_pending("d1", "x", recipient="a@example.org", thread_ref="<orig@x>")
    keys = sc._draft_keys(scored)
    item = sc._sent_items("gmail", [_mail("x", to=("other@example.org",), refs=("<orig@x>",))])[0]
    assert sc._conversation(keys, item) is True
    item = sc._sent_items("gmail", [_mail("x", to=("other@example.org",), refs=("<else@x>",))])[0]
    assert sc._conversation(keys, item) is False


def test_conversation_confirms_by_recipient_name_and_gmail_thread_id():
    _, scored, _ = _seed_pending("d1", "x", recipient="Rob Tuley")
    item = sc._sent_items("gmail", [_mail("x", to=("rob.tuley@example.com",))])[0]
    assert sc._conversation(sc._draft_keys(scored), item) is True
    _, scored, _ = _seed_pending("d2", "x", recipient="Change Managers (5)")
    item = sc._sent_items("gmail", [_mail("x", to=("members@example.com",))])[0]
    assert sc._conversation(sc._draft_keys(scored), item) is None
    _, scored, _ = _seed_pending("d3", "x", thread_ref="1a1457605f7a45b8")
    item = sc._sent_items("gmail", [_mail("x", thread_id="1a1457605f7a45b8")])[0]
    assert sc._conversation(sc._draft_keys(scored), item) is True


def test_conversation_slack_thread_miss_does_not_veto_but_channel_miss_does():
    _, scored, _ = _seed_pending("d1", "x", channel="slack", thread_ref="slack-C0123ABCD-1791905305-615739")
    keys = sc._draft_keys(scored)
    assert keys["recipients"] == {"C0123ABCD"} and keys["threads"] == {"1791905305.615739"}
    same_channel = sc._sent_items("slack", [_slack("x", thread_ts="1791000000.000001")])[0]
    assert sc._conversation(keys, same_channel) is True
    other_channel = sc._sent_items("slack", [_slack("x", channel="C0999ZZZZ")])[0]
    assert sc._conversation(keys, other_channel) is False


def test_match_pending_pairs_closest_first_and_supersedes_the_earlier_version():
    body = "Thanks for the patterns work, and no worries on missing the session."
    pending = [
        _seed_pending("early", body + " We can talk Monday.", channel="slack", recipient="C0123ABCD"),
        _seed_pending("final", body, channel="slack", recipient="C0123ABCD", ts="2026-10-20T11:00:00+00:00"),
    ]
    items = {"slack": sc._sent_items("slack", [_slack(body)])}
    out = sc.match_pending(pending, items, NOW)
    assert [(m["draft_id"], m["edit_distance"], m["confirmed"]) for m in out["matched"]] == [("final", 0.0, True)]
    assert out["superseded"] == ["early"]


def test_match_pending_unconfirmed_needs_a_closer_text_than_confirmed():
    draft = ("Hi Thad - thanks for sending those over. Could you send over the written quote? "
             "And what's your read on what's causing the leak? Russ")
    sent = "Hi Thad - thanks for sending those over. Great investigation! Let me know when you have the written quote. Russ"
    confirmed = [_seed_pending("d1", draft, channel="outlook-personal", recipient="thad@example.com")]
    items = {"outlook-personal": sc._sent_items("outlook-personal", [_mail(sent, to=("thad@example.com",))])}
    assert [m["draft_id"] for m in sc.match_pending(confirmed, items, NOW)["matched"]] == ["d1"]
    unconfirmed = [_seed_pending("d2", draft, channel="outlook-personal", recipient=None)]
    out = sc.match_pending(unconfirmed, items, NOW)
    assert out["matched"] == [] and out["waiting"] == ["d2"]


def test_match_pending_window_waiting_unchecked_and_twins():
    old = _seed_pending("old", "An old draft nobody sent.", ts="2026-10-01T10:00:00+00:00")
    fresh = _seed_pending("fresh", "A fresh draft not sent yet.", ts="2026-10-25T10:00:00+00:00")
    slack = _seed_pending("chat", "A Slack draft.", channel="slack", recipient="C0123ABCD")
    twin_a = _seed_pending("twin-a", "Same body twice.", sha="s1", recipient="a@example.org")
    twin_b = _seed_pending("twin-b", "Same body twice.", sha="s1", recipient="a@example.org",
                           ts="2026-10-20T10:00:05+00:00")
    late = _mail("An old draft nobody sent.", sent="2026-10-15T10:00:00Z")
    items = {"gmail": sc._sent_items("gmail", [late, _mail("Same body twice.")]), "slack": None}
    out = sc.match_pending([old, fresh, slack, twin_a, twin_b], items, NOW)
    assert sorted(m["draft_id"] for m in out["matched"]) == ["twin-a", "twin-b"]
    assert out["unsent"] == ["old"]
    assert out["waiting"] == ["fresh"]
    assert out["unchecked"] == ["chat"]


def test_sweep_outcomes_writes_sweep_outcomes_and_a_dry_run_writes_nothing(monkeypatch):
    judged = []

    def label(draft, sent, key):
        judged.append((draft, sent))
        return ["structural-rewrite"], [{"label": "structural-rewrite", "material": True}], True, None
    monkeypatch.setattr(sc, "label_edits", label)
    _seed_pending("sent", "Hi Ana - the listing is live. Does it look good to you?", recipient="ana@example.org")
    _seed_pending("edited", "Hi Bo - here is the agenda for Tuesday and the notes.", recipient="bo@example.org")
    _seed_pending("gone", "Hi Cy - a draft that never went out.", recipient="cy@example.org",
                  ts="2026-10-01T10:00:00+00:00")
    calls = []

    def fetch(channel, since):
        calls.append((channel, since))
        return [_mail("Hi Ana - the listing is live. Does it look good to you?", to=("ana@example.org",)),
                _mail("Hi Bo - here is the agenda for Tuesday.", to=("bo@example.org",), mid="<sent-2@x>")]

    dry = sc.sweep_outcomes(fetch=fetch, now=NOW, dry_run=True)
    assert calls == [("gmail", "2026-09-30")]
    assert len(dry["matched"]) == 2 and dry["unsent"] == ["gone"] and dry["match_rate"] == round(2 / 3, 4)
    assert all(d["outcome"] is None for d in sc.fold_drafts().values())

    sc.sweep_outcomes(fetch=fetch, now=NOW)
    drafts = sc.fold_drafts()
    sent, edited, gone = (drafts[k]["outcome"] for k in ("sent", "edited", "gone"))
    assert (sent["disposition"], sent["edit_distance"], sent["source"], sent["sent_ref"]) == \
        ("sent-as-is", 0.0, "sweep", "<sent-1@x>")
    assert edited["disposition"] == "edited" and 0.05 < edited["edit_distance"] < 0.6
    assert judged == [("Hi Bo - here is the agenda for Tuesday and the notes.", "Hi Bo - here is the agenda for Tuesday.")]
    assert edited["material"] is True and "material" not in sent
    assert edited["edit_nature"] == ["structural-rewrite"] and edited["learn_reasons"] == []
    assert (gone["disposition"], gone["reason"], gone["source"]) == ("discarded", None, "sweep")
    assert sc.sweep_outcomes(fetch=fetch, now=NOW)["matched"] == []


def test_sweep_outcomes_leaves_drafts_pending_when_a_source_fails():
    _seed_pending("d1", "Hi - a draft.", recipient="a@example.org", ts="2026-10-01T10:00:00+00:00")

    def fetch(channel, since):
        raise RuntimeError("quota exceeded")

    out = sc.sweep_outcomes(fetch=fetch, now=NOW)
    assert out["unchecked"] == ["d1"] and out["errors"] == {"gmail": "quota exceeded"}
    assert sc.fold_drafts()["d1"]["outcome"] is None


def test_sweep_skips_a_second_gmail_mailbox():
    _, scored, _ = _seed_pending("d1", "x", account="christina")
    assert sc._source_key(scored) is None
    _, scored, _ = _seed_pending("d2", "x", account="isc")
    assert sc._source_key(scored) == "gmail"


# --- reactions ---

def _propose(emoji="thumbsup", channel="C0123ABCD", ts="1761700000.000100", **kw):
    target = {"channel": channel, "ts": ts, "permalink": "https://example.slack.com/archives/x"}
    return sc.stage_reaction(emoji, "slack", target, on=f"{channel}/{ts}", recipient=channel, **kw)


def test_a_reaction_is_staged_and_scored_without_the_judge(monkeypatch):
    def no_judge(*args):
        raise AssertionError("a reaction runs no judge")

    monkeypatch.setattr(sc, "run_judges", no_judge)
    scored = _propose(":thumbsup:")
    assert scored["message_type"] == "reaction" and scored["channel"] == "slack"
    assert scored["attributes"]["kind"] == {"label": "reaction", "agreement": None, "source": "stager"}
    assert scored["attributes"]["word_count"] is None and scored["attributes"]["stakes"] is None
    assert scored["reaction"]["emoji"] == "thumbsup" and scored["reaction"]["ts"] == "1761700000.000100"
    assert sc._read_draft_text(scored["draft_id"]) == "👍 on C0123ABCD/1761700000.000100"
    assert [e["event"] for e in sc.load_events()] == ["staged", "scored"]


def test_a_written_draft_is_message_type_words(tmp_path):
    draft_id, _ = _score(tmp_path)
    assert sc.fold_drafts()[draft_id]["scored"]["message_type"] == "words"


def test_proposing_the_same_reaction_twice_stages_it_once():
    first = _propose()
    assert _propose()["draft_id"] == first["draft_id"]
    assert _propose(emoji="tada")["draft_id"] != first["draft_id"]


def test_a_reaction_outcome_is_all_or_nothing_and_never_labelled(monkeypatch):
    monkeypatch.setattr(sc, "label_edits", lambda *a: (_ for _ in ()).throw(AssertionError("no labelling")))
    same = _propose()
    # `+1` is another name for the proposed `thumbsup`, so the same emoji went out.
    out = sc.record_outcome(same["draft_id"], sc.reaction_text("+1", "C0123ABCD/1761700000.000100"),
                            discarded=False, edit_nature=[], reason=None)
    assert (out["disposition"], out["edit_distance"], out["dispatch"]) == ("sent-as-is", 0.0, None)
    assert out["edit_nature"] == []
    other = _propose(ts="1761700001.000100")
    out = sc.record_outcome(other["draft_id"], sc.reaction_text("tada", "C0123ABCD/1761700001.000100"),
                            discarded=False, edit_nature=[], reason=None)
    assert (out["disposition"], out["edit_distance"]) == ("edited", 1.0)
    assert out["edit_nature"] == ["different-emoji"] and "material" not in out
    assert out["reaction_emoji"] == {"proposed": "thumbsup", "sent": "tada"}


def test_an_auto_sent_reaction_leaves_the_target_until_undone():
    import send_confidence_model as scm
    scored = _propose()
    sc.record_auto_sent(scored)
    assert scm.target(sc.fold_drafts()[scored["draft_id"]]["outcome"]) is None
    sc.record_outcome(scored["draft_id"], None, discarded=True, edit_nature=[], reason="undid an auto-sent reaction")
    assert scm.target(sc.fold_drafts()[scored["draft_id"]]["outcome"]) == 0


def test_a_reaction_is_judged_by_the_log_as_it_stands_when_staged():
    model = {"version": 3, "binary_terms": [], "value_terms": [], "values": {}, "intercept": [0.0], "beta": [[]]}
    os.makedirs(os.path.dirname(sc.model_path()), exist_ok=True)
    with open(sc.model_path(), "w", encoding="utf-8") as fh:
        json.dump(model, fh)
    for i in range(30):
        ts = f"17617000{i:02d}.000100"
        scored = _propose(ts=ts)
        sc.record_outcome(scored["draft_id"], sc.reaction_text("thumbsup", f"C0123ABCD/{ts}"),
                          discarded=False, edit_nature=[], reason=None)
    passing = _propose(ts="1761700100.000100")
    assert (passing["model"]["version"], passing["model"]["support"], passing["model"]["auto_send"]) == (3, 30, True)
    waiting = _propose(ts="1761700101.000100")
    sc.record_outcome(passing["draft_id"], None, discarded=True, edit_nature=[], reason="not the right tone")
    again = _propose(ts="1761700101.000100")
    assert again["draft_id"] == waiting["draft_id"]
    assert (again["model"]["support"], again["model"]["auto_send"]) == (31, False)


def test_a_reaction_and_a_written_draft_never_supersede_each_other(tmp_path):
    draft_id, _ = _score(tmp_path, channel="slack", recipient="C0123ABCD", thread_ref=None)
    reaction = _propose()
    _score(tmp_path, body="A second written draft to the same channel.", channel="slack",
           recipient="C0123ABCD", thread_ref=None)
    drafts = sc.fold_drafts()
    assert drafts[draft_id]["outcome"]["disposition"] == "superseded"
    assert drafts[reaction["draft_id"]]["outcome"] is None


def test_the_sweep_leaves_a_reaction_to_its_proposer():
    scored = _propose()
    assert sc._source_key(scored) is None


# --- drafts that leave a slot for Russell ---

SLOT_DRAFT = "Hi Sam - [Russell fills this in himself]\n\nDo you know anyone on that team?\n\nRuss"


@pytest.mark.parametrize("sent,expected", [
    ("Hi Sam - hope you're well.  Still looking.\n\nDo you know anyone on that team?\n\nRuss", True),
    ("Hi Sam - hope you\u2019re well.\nDo you know anyone on that team?\nRuss", True),
    ("Hi Sam - hope you're well.\n\nDo you happen to know anyone there?\n\nRuss", False),
    ("Hi Sam - hope you're well.\n\nStill looking.\n\nDo you know anyone on that team?\n\nRuss", True),
    ("Hi Sam -\n\nDo you know anyone on that team?\n\nRuss", True),
    ("Hi Sam - hope you're well.\n\nDo you know anyone on that team?\n\nThanks!\n\nRuss", False),
])
def test_only_slots_filled(sent, expected):
    assert sc.only_slots_filled(SLOT_DRAFT, sent) is expected


@pytest.mark.parametrize("lead_in", ["Hi Sam -", "Hi Sam.", "Hi Sam,"])
def test_repunctuating_the_lead_in_to_a_slot_is_part_of_the_fill(lead_in):
    draft = f"{lead_in} [Russell fills this in himself]\n\nRuss"
    assert sc.only_slots_filled(draft, "Hi Sam! Wondering if you can help.\n\nRuss") is True


def test_a_draft_with_a_slot_is_logged_without_a_score(monkeypatch):
    monkeypatch.setattr(sc, "run_judges", lambda *a: pytest.fail("no judge runs on a draft with a slot"))
    sha = hashlib.sha256(SLOT_DRAFT.encode("utf-8")).hexdigest()
    draft_id = sc.score_and_log(SLOT_DRAFT, sha, _ctx(rule_coverage=4))
    scored = sc.fold_drafts()[draft_id]["scored"]
    assert (scored["score"], scored["factors"], scored["model"]) == (None, {}, None)
    assert scored["attributes"]["placeholder"] is True
    assert scored["features"] == {"rule_coverage_rating": 4}


def test_filling_only_the_slot_records_unscored_and_spawns_nothing(monkeypatch):
    monkeypatch.setattr(sc, "label_edits", lambda *a: pytest.fail("a slot fill is never labelled"))
    draft_id = _seed_scored("d-slot-fill", SLOT_DRAFT, NEUTRAL, score=90)
    result = sc.record_outcome(draft_id, SLOT_DRAFT.replace("[Russell fills this in himself]", "hope you're well."),
                               discarded=False, edit_nature=[], reason=None)
    assert (result["disposition"], result["dispatch"], result["miscalibrated"]) == ("unscored", None, False)
    assert "material" not in result


def test_a_voice_edit_outside_the_slot_still_spawns(monkeypatch):
    changes = [{"label": "tone-voice", "material": False, "summary": "reworded the ask"}]
    monkeypatch.setattr(sc, "label_edits", lambda *a: (["tone-voice"], changes, False, None))
    draft_id = _seed_scored("d-slot-edit", SLOT_DRAFT, NEUTRAL, score=90)
    sent = SLOT_DRAFT.replace("[Russell fills this in himself]", "hope you're well.") \
        .replace("Do you know anyone", "Might you know someone")
    result = sc.record_outcome(draft_id, sent, discarded=False, edit_nature=[], reason=None)
    assert (result["disposition"], result["learn_reasons"], result["miscalibrated"]) == ("unscored", ["voice"], False)
    assert result["dispatch"] is not None


def test_discarding_a_draft_with_a_slot_records_unscored():
    draft_id = _seed_scored("d-slot-discard", SLOT_DRAFT, NEUTRAL, score=90)
    result = sc.record_outcome(draft_id, None, discarded=True, edit_nature=[], reason="too stiff")
    assert (result["disposition"], result["miscalibrated"], result["dispatch"]) == ("unscored", False, None)


def test_quotes_an_app_curled_on_the_way_out_are_no_edit(tmp_path):
    body = "You're not missing it, it isn't \"there\"."
    draft_id = _seed_scored("d-curly", body, NEUTRAL, score=50, channel="slack")
    result = sc.record_outcome(draft_id, "You\u2019re not missing it, it isn\u2019t \u201cthere\u201d.",
                               discarded=False, edit_nature=[], reason=None)
    assert result["edit_distance"] == 0
    assert result["disposition"] == "sent-as-is"


# --- going out without Russell ---

class Releaser:
    """Any type's releaser, recording what `release` and `undo` ask of it."""

    def __init__(self, changed=None, fails=False):
        self.changed, self.fails, self.did = changed, fails, []

    def why_changed(self, scored):
        if isinstance(self.changed, Exception):
            raise self.changed
        return self.changed

    def send(self, scored):
        self.did.append("send")
        if self.fails:
            raise RuntimeError("refused")

    def take_back(self, scored):
        self.did.append("take back")
        return "taken back"


RULE_ATTRS = {"areas": ["plugins/safe-compounds"], "recommended": "allow-rule", "response": "accepted",
              "as_recommended": True, "matches_answer": True}
KINDS_OF_WORK = {
    "reaction": {"kind": {"label": "reaction"}, "channel": "slack"},
    "code": RULE_ATTRS,
}


def _stored(draft_id, message_type, outcome=None):
    path = sc.log_path(message_type)
    sc._append_event({"event": "scored", "draft_id": draft_id, "ts": "2026-12-01T10:00:00+00:00", "sha256": draft_id,
                      "message_type": message_type, "attributes": KINDS_OF_WORK[message_type]}, path)
    if outcome:
        sc._append_event({"event": "outcome", "draft_id": draft_id, "ts": "2026-12-01T11:00:00+00:00", **outcome}, path)


@pytest.fixture(params=list(KINDS_OF_WORK))
def waiting(request):
    """An artifact of each type in the list, scored and waiting, with a record of 60 kept."""
    os.makedirs(os.path.dirname(sc.model_path()), exist_ok=True)
    with open(sc.model_path(), "w", encoding="utf-8") as fh:
        json.dump({"version": 3}, fh)
    kept = {"reaction": {"disposition": "sent-as-is", "edit_distance": 0.0}, "code": {"disposition": "merged-as-is"}}
    for i in range(60):
        _stored(f"past-{i}", request.param, kept[request.param])
    _stored("mine", request.param)
    return request.param


def _mine():
    return sc.fold_drafts(sc.load_events(sc.EVERY_LOG))["mine"]


def test_every_type_goes_out_and_comes_back_the_same_way(waiting):
    releaser = Releaser()
    assert sc.release("mine", releaser) is None
    assert _mine()["outcome"]["disposition"] == "auto-sent" and _mine()["unsettled"] is None
    assert "already has an outcome" in sc.release("mine", releaser)
    assert sc.undo("mine", releaser) == "taken back"
    assert releaser.did == ["send", "take back"]
    assert _mine()["outcome"]["disposition"] == "discarded"
    assert all(e["event"] != "release" for e in sc.load_events(sc.EVERY_LOG) if e not in sc.load_events(
        "code-log-*.jsonl" if waiting == "code" else "log-*.jsonl"))


@pytest.mark.parametrize("changed, reason", [("he spoke", "he spoke"), (OSError("down"), "could not be read (OSError: down)")])
def test_an_artifact_that_changed_or_cannot_be_checked_waits(waiting, changed, reason):
    releaser = Releaser(changed)
    assert reason in sc.release("mine", releaser)
    assert releaser.did == [] and _mine()["outcome"] is None and _mine()["unsettled"] is None


def test_the_verdict_is_the_log_s_at_the_moment_of_sending(waiting):
    miss = {"reaction": {"disposition": "edited", "edit_distance": 1.0}, "code": {"disposition": "changed"}}[waiting]
    for i in range(5):
        _stored(f"miss-{i}", waiting, miss)
    assert "is under the bar" in sc.release("mine", Releaser())


def test_a_send_that_raised_is_unsettled_and_never_sent_twice(waiting):
    with pytest.raises(RuntimeError):
        sc.release("mine", Releaser(fails=True))
    assert _mine()["outcome"] is None
    releaser = Releaser()
    assert _mine()["unsettled"] and "may have gone out" in sc.release("mine", releaser)
    assert releaser.did == []


def test_work_that_matches_no_record_waits():
    sc._append_event({"event": "scored", "draft_id": "mine", "ts": "2026-12-01T10:00:00+00:00", "message_type": "code",
                      "attributes": {**RULE_ATTRS, "matches_answer": None}}, sc.log_path("code"))
    assert "matches no record" in sc.release("mine", Releaser())
    assert "never scored" in sc.release("gone", Releaser())


def test_a_record_with_no_model_file_waits(waiting):
    os.remove(sc.model_path())
    assert "no model has shipped" in sc.release("mine", Releaser())
