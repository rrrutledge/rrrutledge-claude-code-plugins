"""Tests for the exchange attributes (exchange.py), their flags, and their backfill.

Data is pointed at a per-test temp dir through SEND_CONFIDENCE_DIR, and transcripts at a temp home
folder, so nothing touches the real log or the real sessions."""
import datetime
import hashlib
import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import exchange  # noqa: E402
import send_confidence as sc  # noqa: E402
import send_confidence_model as scm  # noqa: E402

DRAFT = "Hi Dana,\n\nThe garden plan is ready, and the seeds arrive on Friday with the new pots."
START = datetime.datetime(2026, 12, 1, 9, 0, tzinfo=datetime.timezone.utc)
STAGED = START + datetime.timedelta(minutes=60)
META = {"session_id": "s1", "thread_ref": "t1", "recipient": "dana@example.org"}


@pytest.fixture(autouse=True)
def _isolated_env(tmp_path, monkeypatch):
    monkeypatch.setenv("SEND_CONFIDENCE_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("SEND_CONFIDENCE_JUDGE", "off")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))


def _at(minute):
    return (START + datetime.timedelta(minutes=minute)).isoformat()


def _said(minute, text):
    return {"type": "user", "timestamp": _at(minute), "origin": {"kind": "human"}, "message": {"content": text}}


def _replied(minute, text):
    return {"type": "assistant", "timestamp": _at(minute), "message": {"content": [{"type": "text", "text": text}]}}


def _asked(minute, preview):
    return {"type": "assistant", "timestamp": _at(minute), "message": {"content": [
        {"type": "tool_use", "name": "AskUserQuestion", "input": {"questions": [{"question": preview}]}}]}}


def _transcript(tmp_path, *entries, session="s1"):
    folder = tmp_path / "home" / ".claude" / "projects" / "p"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{session}.jsonl"
    path.write_text("\n".join(json.dumps(e) for e in entries) + "\n", encoding="utf-8")
    return str(path)


def _draft(draft_id, body, *, minute, outcome=None, outcome_minute=None, sent=None, attributes=None, **scored):
    os.makedirs(sc.drafts_dir(), exist_ok=True)
    for name, text in ((f"{draft_id}.txt", body), (f"{draft_id}.sent.txt", sent)):
        if text is not None:
            with open(os.path.join(sc.drafts_dir(), name), "w", encoding="utf-8") as fh:
                fh.write(text)
    sha = hashlib.sha256(draft_id.encode()).hexdigest()
    event = {"v": 6, "sha256": sha, "message_type": "words", "channel": "gmail", **META, **scored}
    sc._append_event({**event, "event": "staged", "ts": _at(minute)})
    sc._append_event({**event, "event": "scored", "draft_id": draft_id, "ts": _at(minute + 0.5),
                      "attributes": attributes or {"word_count": 9}})
    if outcome:
        sc._append_event({"event": "outcome", "draft_id": draft_id, "ts": _at(outcome_minute), **outcome})


KEPT = {"disposition": "sent-as-is", "edit_distance": 0}
CHANGED = {"disposition": "edited", "edit_distance": 0.4, "material": True}


def _measure(path=None, body=DRAFT, before=STAGED):
    return exchange.measure_staged(body, META, path, before)


# --- kept_similarity ---

def test_similarity_ignores_the_greeting_and_the_markup():
    _draft("d1", "x", minute=0, outcome=KEPT, outcome_minute=5, thread_ref="other",
           sent="Hey Sam -\nThe garden plan is ready, and the seeds arrive on Friday with the new pots.")
    linked = DRAFT.replace("garden plan", "[garden plan](https://example.org/plan)")
    assert _measure(body=linked)["kept_similarity"] == 1.0


def test_only_a_greeting_at_the_start_is_dropped():
    assert exchange.body_words("I spoke with Dana, and the review moves to Friday.")[:5] == ["i", "spoke", "with", "dana", "and"]


@pytest.mark.parametrize("outcome, outcome_minute", [(CHANGED, 5), (KEPT, 61), (None, None)])
def test_only_a_message_kept_before_the_stage_counts(outcome, outcome_minute):
    _draft("d1", DRAFT, minute=0, outcome=outcome, outcome_minute=outcome_minute, thread_ref="other")
    assert _measure()["kept_similarity"] == 0.0


def test_a_different_kept_message_is_not_similar():
    _draft("d1", "The invoice went out this morning; payment is due in thirty days.", minute=0,
           outcome=KEPT, outcome_minute=5)
    assert _measure()["kept_similarity"] < 0.5


def test_a_draft_with_no_words_has_no_similarity():
    assert _measure(body="")["kept_similarity"] is None


# --- when he spoke, and what he approved ---

def test_no_transcript_leaves_the_exchange_out():
    assert set(_measure("nope.jsonl")) == {"kept_similarity"}


def test_silence_is_measured_as_silence(tmp_path):
    path = _transcript(tmp_path, _said(0, "Your task instructions are in 'seed.md' - open it and begin."),
                       _replied(1, "Working on it."))
    assert _measure(path) == {"kept_similarity": 0.0, "minutes_since_spoke": None, "approval": 0}


@pytest.mark.parametrize("words", ["I saw Dana yesterday, what did they ask for?", "Don't send it yet, the date is wrong.",
                                   "That doesn\u2019t look good."])
def test_words_that_approve_nothing(tmp_path, words):
    path = _transcript(tmp_path, _said(57, words))
    assert _measure(path) == {"kept_similarity": 0.0, "minutes_since_spoke": 3.0, "approval": 0}


def test_approving_something_other_than_the_draft(tmp_path):
    path = _transcript(tmp_path, _replied(50, "I'd write Dana about the garden. OK?"), _said(55, "Go ahead."),
                       _replied(58, DRAFT))
    assert _measure(path)["approval"] == 1


@pytest.mark.parametrize("showing", [_replied, _asked])
def test_approving_words_he_had_read_in_the_chat(tmp_path, showing):
    path = _transcript(tmp_path, showing(50, f"Here is the draft:\n\n{DRAFT}"), _said(55, "Looks good."))
    assert _measure(path)["approval"] == 2


@pytest.mark.parametrize("showing", [_replied, _asked])
def test_a_list_and_a_link_read_alike_in_the_draft_and_the_chat(tmp_path, showing):
    body = "Hi Dana,\n\nTwo things:\n\n1. The [plan](https://example.org/p) is ready\n2. The seeds arrive on Friday"
    path = _transcript(tmp_path, showing(50, f"Here it is:\n\n{body}"), _said(55, "Looks good."))
    assert _measure(path, body=body)["approval"] == 2


@pytest.mark.parametrize("earlier, approval", [
    ({}, 2), ({"script": "reaction.py", "message_type": "reaction"}, 1), ({"stage_kind": "send"}, 1),
    ({"thread_ref": "other"}, 1), ({"session_id": "s2"}, 1)])
def test_only_an_earlier_version_staged_before_he_spoke_counts_as_seen(tmp_path, earlier, approval):
    _draft("d1", "An earlier version.", minute=54.8, **earlier)
    path = _transcript(tmp_path, _said(55, "Sounds good, but add the pots."))
    assert _measure(path)["approval"] == approval


def test_what_he_says_after_the_stage_does_not_count(tmp_path):
    path = _transcript(tmp_path, _said(10, "Write Dana about the garden."), _said(61, "Looks good, send it."))
    assert _measure(path) == {"kept_similarity": 0.0, "minutes_since_spoke": 50.0, "approval": 0}


# --- at stage time ---

def test_scoring_measures_the_exchange_as_of_the_stage(tmp_path):
    now = datetime.datetime.now(datetime.timezone.utc)
    said = [{**_said(0, text), "timestamp": (now + datetime.timedelta(minutes=m)).isoformat()}
            for m, text in ((-2, "What did Dana ask?"), (5, "Looks good, send it."))]
    path = _transcript(tmp_path, *said)
    sha = hashlib.sha256(DRAFT.encode()).hexdigest()
    sc.record_stage(DRAFT, sha, {**META, "channel": "gmail", "stage_kind": "draft", "transcript_path": path}, wait=True)
    attrs = next(iter(sc.fold_drafts().values()))["scored"]["attributes"]
    assert (attrs["kept_similarity"], attrs["approval"]) == (0.0, 0)
    assert 1.9 <= attrs["minutes_since_spoke"] <= 3


def test_a_failed_measure_still_scores_the_draft(monkeypatch):
    def fail(*_args):
        raise RuntimeError("no measure")
    monkeypatch.setattr(exchange, "measure_staged", fail)
    sha = hashlib.sha256(DRAFT.encode()).hexdigest()
    sc.record_stage(DRAFT, sha, {**META, "channel": "gmail", "stage_kind": "draft"}, wait=True)
    attrs = next(iter(sc.fold_drafts().values()))["scored"]["attributes"]
    assert attrs["approval"] is None and attrs["word_count"] > 0


# --- the flags ---

@pytest.mark.parametrize("attrs, on", [
    ({}, {"exchange_missing"}),
    ({"kept_similarity": 0.5, "minutes_since_spoke": None, "approval": 0}, {"like_kept"}),
    ({"kept_similarity": 0.49, "minutes_since_spoke": 5, "approval": 1}, {"spoke_recently", "approved_unseen"}),
    ({"kept_similarity": 0.0, "minutes_since_spoke": 5.1, "approval": 2}, {"approved_seen"}),
])
def test_flags(attrs, on):
    names = {"like_kept", "spoke_recently", "approved_unseen", "approved_seen", "exchange_missing"}
    assert {f for f, v in scm.flags(attrs).items() if v and f in names} == on


def test_a_model_fitted_without_them_scores_a_draft_the_same():
    model = {"version": 5, "binary_terms": [["short"], ["no_turns", "short"]], "value_terms": [], "values": {},
             "intercept": [0.2, 0.4], "beta": [[0.5, 0.1], [0.3, 0.2]], "clear_binary": [], "support_rows": [[0]],
             "support_flags": [{"short": 1, "no_turns": 0}]}
    old = {"word_count": 9, "turn_count": 2}
    assert scm.score({**old, "kept_similarity": 0.9, "minutes_since_spoke": 1, "approval": 2}, model) == scm.score(old, model)


# --- the backfill ---

def test_measure_past_fills_what_it_can_once(tmp_path):
    _draft("d1", DRAFT, minute=0, outcome=KEPT, outcome_minute=5, session_id="gone", thread_ref="other")
    _draft("d2", DRAFT, minute=60)
    _transcript(tmp_path, _said(57, "Go ahead."))
    assert exchange.measure_past(dry_run=True)["no_transcript"] == ["d1"]
    assert "approval" not in sc.fold_drafts()["d2"]["scored"]["attributes"]

    exchange.measure_past()
    drafts = sc.fold_drafts()
    assert drafts["d2"]["scored"]["attributes"] == {
        "word_count": 9, "kept_similarity": 1.0, "minutes_since_spoke": 3.0, "approval": 1}
    assert drafts["d1"]["scored"]["attributes"] == {"word_count": 9, "kept_similarity": 0.0}
    assert scm.flags(drafts["d1"]["scored"]["attributes"])["exchange_missing"] == 1
    assert exchange.measure_past()["measured"] == {}


def test_measure_past_finds_a_transcript_a_first_run_could_not(tmp_path):
    _draft("d1", DRAFT, minute=60)
    exchange.measure_past()
    _transcript(tmp_path, _said(57, "Go ahead."))
    assert exchange.measure_past()["measured"] == {"d1": {"minutes_since_spoke": 3.0, "approval": 1}}


def test_measure_past_uses_the_stage_time_and_not_the_scoring_time(tmp_path):
    _draft("d1", DRAFT, minute=60)
    _transcript(tmp_path, _said(60.2, "Looks good, send it."))
    assert exchange.measure_past()["measured"]["d1"]["approval"] == 0
