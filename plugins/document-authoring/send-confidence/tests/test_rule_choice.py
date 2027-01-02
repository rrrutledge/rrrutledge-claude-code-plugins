"""Tests for the readings of how Russell answered a safe-compounds recommendation (rule_choice.py).

Data goes to a per-test temp dir through SEND_CONFIDENCE_DIR; the model call is stubbed.
"""
import datetime
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import rule_choice as rc  # noqa: E402
import send_confidence as sc  # noqa: E402

OPENED = datetime.datetime(2026, 12, 1, 16, 0, tzinfo=datetime.timezone.utc)


@pytest.fixture(autouse=True)
def judge(tmp_path, monkeypatch):
    """What the model answers, and what it was asked."""
    monkeypatch.setenv("SEND_CONFIDENCE_DIR", str(tmp_path / "data"))
    state = {"read": {"same_rule": True}, "asked": []}

    def model(system, user, *a, **k):
        state["asked"].append(user)
        return state["read"], None

    monkeypatch.setattr(sc, "_call_model", model)
    monkeypatch.setattr(sc, "_anthropic_api_key", lambda: "k")
    return state


@pytest.fixture
def transcript(tmp_path, monkeypatch):
    folder = tmp_path / "home" / ".claude" / "projects" / "p"
    folder.mkdir(parents=True)
    monkeypatch.setattr(sc.os.path, "expanduser", lambda p: p.replace("~", str(tmp_path / "home")))

    def write(*said):
        rows = [{"type": kind, "timestamp": f"2026-12-01T{at}:00Z", "message": {"content": [{"type": "text", "text": text}]},
                 **({"origin": {"kind": "human"}} if kind == "user" else {})} for kind, at, text in said]
        (folder / "s-1.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return write


TALK = (("assistant", "10:00", "I recommend a block."), ("user", "10:05", "Sounds good."),
        ("assistant", "10:06", "Building it."), ("user", "17:00", "Make it wider."))


def _choice(ts="2026-12-01T10:30:00+00:00", **fields):
    return {"event": "choice", "ts": ts, "branch": "b", "session_id": "s-1", "verdict": "block-rule",
            "recommended": "block-rule", "response": "accepted", **fields}


def _measure(*events, branch="b"):
    return rc.measure(branch, "Block x", "It blocks x.", OPENED, list(events))


def test_the_exchange_splits_at_his_first_words_and_stops_at_the_opening(transcript):
    transcript(*TALK)
    before = ("RECOMMENDATION:\nI recommend a block.\n\nWHAT FOLLOWED:\nRUSSELL: Sounds good.\n\nSESSION: Building it.")
    assert rc.recommendation_and_reply("s-1", OPENED) == before
    assert rc.recommendation_and_reply("s-1") == before + "\n\nRUSSELL: Make it wider."
    assert rc.recommendation_and_reply("gone") is None


def test_his_last_words_reach_the_judges_however_long_the_talk(transcript):
    transcript(TALK[0], TALK[1], *[("assistant", f"11:{n:02}", "z" * 3000) for n in range(18)],
               ("user", "12:00", "only read-only flags"))
    assert rc.recommendation_and_reply("s-1").endswith("RUSSELL: only read-only flags")


def test_an_answer_that_cannot_be_read_replaces_the_one_before_it(judge, transcript):
    transcript(*TALK)
    judge["read"] = clear = {"recommended": "block-rule", "response": "changed-scope", "change": "widened", "what": "more"}
    assert clear.items() <= rc.record_choice("block-rule", "b", "s-1").items()
    for bad in ({"recommended": "block-rule"}, {**clear, "recommended": "maybe"}, {**clear, "change": "some"},
                {**clear, "response": "accepted"}, None):
        judge["read"] = bad
        assert rc.record_choice("block-rule", "b", "s-1")["response"] is None
    unread = rc.record_choice("block-rule", "b", None)
    assert len(sc.load_events("code-log-*.jsonl")) == 7
    assert set(_measure(_choice(), {**unread, "ts": "2026-12-01T11:00:00+00:00"}).values()) == {None}


def test_a_pr_carries_his_answer_and_whether_it_kept_to_it(judge, transcript):
    transcript(*TALK)
    assert _measure(_choice()) == {"recommended": "block-rule", "response": "accepted", "as_recommended": True,
                                   "matches_answer": True}
    assert judge["asked"][0].endswith("PULL REQUEST:\nBlock x\n\nIt blocks x.") and "wider" not in judge["asked"][0]


@pytest.mark.parametrize("read, matches", [({"same_rule": False}, False), ({"same_rule": "true"}, None), (None, None)])
def test_only_a_clear_reading_counts(judge, transcript, read, matches):
    transcript(*TALK)
    judge["read"] = read
    assert _measure(_choice())["matches_answer"] is matches


def test_without_the_transcript_whether_it_kept_to_his_answer_is_unknown(judge):
    assert _measure(_choice())["matches_answer"] is None and not judge["asked"]


def test_the_newest_choice_before_the_opening_counts(transcript):
    transcript(*TALK)
    found = _measure(_choice(), _choice("2026-12-01T11:00:00+00:00", verdict="allow-rule", response="chose-other"),
                     _choice("2026-12-01T18:00:00+00:00", verdict="stays-prompt", response="no-decision"))
    assert (found["response"], found["as_recommended"]) == ("chose-other", False)


def test_a_pr_with_no_choice_is_unmeasured_and_asks_no_judge(judge, transcript):
    transcript(*TALK)
    assert set(_measure(_choice(), branch="other").values()) == {None}
    assert not judge["asked"]
