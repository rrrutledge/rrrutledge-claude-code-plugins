"""Tests for whether a safe-compounds recommendation goes ahead before Russell answers it, and how it turned out
(rule_decision.py).

Data goes to a per-test temp dir through SEND_CONFIDENCE_DIR; the model call, GitHub, and the transcript are stubbed.
"""
import datetime
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import rule_choice as rc  # noqa: E402
import rule_decision as rd  # noqa: E402
import send_confidence as sc  # noqa: E402
import send_confidence_model as scm  # noqa: E402

MESSAGE = "I recommend allowing it."
URL = "https://github.com/Owner/Repo/pull/12"
KNOWN = {"recommended": "allow-rule", "options_offered": 1, "effect": "read-only", "novelty": "known-command"}
ATTRIBUTES = {**KNOWN, "novelty": "known"}


def _at(minute):
    return f"2026-12-01T10:{minute:02}:00+00:00"


def _said(minute, who, text):
    return datetime.datetime.fromisoformat(_at(minute)), who, text


@pytest.fixture(autouse=True)
def world(tmp_path, monkeypatch):
    """What the session and Russell said, each judge reading in turn (the last repeats), his words on the PR, and the
    PR's own outcome, None while it is open."""
    monkeypatch.setenv("SEND_CONFIDENCE_DIR", str(tmp_path / "data"))
    os.makedirs(os.path.dirname(sc.model_path()))
    with open(sc.model_path(), "w", encoding="utf-8") as fh:
        json.dump({"version": 3}, fh)
    state = {"said": [_said(0, "SESSION", "I recommend allowing it.")], "readings": [KNOWN], "asked": [],
             "pr": {"author": {"login": "russ"}, "title": "Allow it", "body": "It allows it.", "createdAt": _at(10), "comments": [],
                    "reviews": [], "commits": []}, "ended": None}

    def ask(system, user):
        state["asked"].append(user)
        return state["readings"].pop(0) if len(state["readings"]) > 1 else state["readings"][0]

    monkeypatch.setattr(rc, "_ask", ask)
    monkeypatch.setattr(sc, "_call_model", lambda system, user, *a, **k: (ask(system, user), None))
    monkeypatch.setattr(sc, "conversation", lambda session_id: list(state["said"]))
    (tmp_path / "transcript.jsonl").touch()
    (tmp_path / "message.md").write_text(MESSAGE, encoding="utf-8")
    state["file"] = str(tmp_path / "message.md")
    monkeypatch.setattr(rd.cc, "_now", lambda: datetime.datetime.fromisoformat(_at(50)))
    monkeypatch.setattr(sc, "session_transcripts",
                        lambda session_id: [str(tmp_path / "transcript.jsonl")] if state["said"] else [])
    monkeypatch.setattr(rd.cc, "_gh", lambda args: json.dumps(state["pr"]))
    monkeypatch.setattr(rd.cc, "record_outcome", lambda url: ("settled", state["ended"]))
    return state


def _ended(disposition, **fields):
    return {"event": "outcome", "disposition": disposition, **fields}


def _reading(change, response="changed-scope"):
    return {"recommended": "allow-rule", "response": "accepted" if change == "none" else response, "change": change, "what": ""}


def _past(kept, missed=0):
    """Past decisions of the known kind, all settled."""
    for n in range(kept + missed):
        _decision(f"past-{n}", went_ahead=False)
        sc._append_event({"event": "outcome", "ts": _at(1), "draft_id": f"r-past-{n}", "settled": True,
                          "disposition": "accepted" if n < kept else "narrowed"}, sc.log_path(sc.DECISION))


def _decision(session_id="s-1", went_ahead=True, minute=0):
    sc._append_event({"event": "scored", "ts": _at(minute), "draft_id": f"r-{session_id}", "branch": "b" if session_id == "s-1" else session_id,
                      "session_id": session_id, "recommendation": "I recommend allowing it.", "attributes": ATTRIBUTES,
                      "went_ahead": went_ahead}, sc.log_path(sc.DECISION))


def _choice(change, verdict="allow-rule", minute=5):
    sc._append_event({"event": "choice", "ts": _at(minute), "branch": "b", "session_id": "s-1", "verdict": verdict,
                      "recommended": "allow-rule", "response": "accepted", "change": change}, sc.log_path(sc.CODE))


def _pr(outcome=None, **fields):
    sc._append_event({"event": "scored", "ts": _at(10), "draft_id": "c-1", "url": URL, "branch": "b",
                      "attributes": {}}, sc.log_path(sc.CODE))
    if outcome:
        sc._append_event({"event": "outcome", "ts": _at(20), "draft_id": "c-1", "disposition": outcome, **fields}, sc.log_path(sc.CODE))


def _outcome():
    """The decision's outcome after `settle`: (disposition, settled), or None."""
    rd.settle()
    outcome = rc.newest_decisions()["s-1"]["outcome"]
    return outcome and (outcome["disposition"], outcome["settled"])


# --- going ahead ---

def test_a_known_allow_rule_goes_ahead_on_a_passing_record_and_keeps_its_recommendation(world):
    _past(60)
    assert rd.recommend("b", "s-1", world["file"]) is None
    scored = rc.newest_decisions()["s-1"]["scored"]
    assert scored["went_ahead"] and scored["recommendation"] == "I recommend allowing it."
    assert scored["attributes"] == ATTRIBUTES


@pytest.mark.parametrize("kept, missed", [(0, 0), (15, 0), (60, 10)])
def test_a_record_under_the_bar_asks_him(world, kept, missed):
    _past(kept, missed)
    assert "under the bar" in rd.recommend("b", "s-1", world["file"])
    assert rc.newest_decisions()["s-1"]["scored"]["went_ahead"] is False


@pytest.mark.parametrize("odd", [{**KNOWN, "recommended": "block-rule"}, {**KNOWN, "options_offered": 2},
                                 {**KNOWN, "novelty": "new-command"}])
def test_one_reading_that_differs_asks_him(world, odd):
    _past(60)
    world["readings"] = [KNOWN, odd, KNOWN]
    assert "no record" in rd.recommend("b", "s-1", world["file"])


def test_a_known_command_and_a_misreading_of_one_are_the_same_kind(world):
    _past(60)
    world["readings"] = [KNOWN, {**KNOWN, "novelty": "misread"}, {**KNOWN, "effect": "external"}]
    assert rd.recommend("b", "s-1", world["file"]) is None


def test_once_he_has_spoken_he_is_asked_and_nothing_is_logged(world):
    _past(60)
    world["said"].append(_said(3, "RUSSELL", "Hold on."))
    assert "spoken" in rd.recommend("b", "s-1", world["file"])
    assert "s-1" not in rc.newest_decisions() and not world["asked"]


def test_an_unreadable_session_asks_him(world):
    _past(60)
    assert "id is unknown" in rd.recommend("b", None, world["file"])
    world["said"] = []
    assert "transcript" in rd.recommend("b", "s-1", world["file"])


def test_one_missing_reading_of_three_asks_him(world):
    _past(60)
    world["readings"] = [KNOWN, {}, KNOWN]
    assert "reading failed" in rd.recommend("b", "s-1", world["file"])
    assert not rc.newest_decisions()["s-1"]["scored"]["went_ahead"]


def test_a_failed_reading_is_named_as_the_reason(world, monkeypatch):
    _past(60)
    monkeypatch.setattr(sc, "_call_model", lambda *a, **k: (None, "no API key"))
    assert "no API key" in rd.recommend("b", "s-1", world["file"])


def test_a_run_that_fails_still_replaces_the_recommendation_before_it(world, monkeypatch):
    for n, fail in enumerate((lambda: 1 / 0, None)):
        _decision(f"s-{n}", minute=1)
        monkeypatch.setattr(rd, "settle", fail)
        with pytest.raises((ZeroDivisionError, OSError)):
            rd.recommend("b", f"s-{n}", world["file"] if fail else "missing.md")
        assert rc.newest_decisions()[f"s-{n}"]["scored"]["went_ahead"] is False


def test_settling_leaves_out_what_is_too_old_and_a_release_with_no_end(monkeypatch):
    _decision(went_ahead=False)
    _choice("none")
    monkeypatch.setattr(rd.cc, "_now", lambda: datetime.datetime.fromisoformat(_at(50)) + rd.cc.SETTLE_WINDOW)
    assert _outcome() is None
    monkeypatch.setattr(rd.cc, "_now", lambda: datetime.datetime.fromisoformat(_at(50)))
    _pr()
    sc._append_event({"event": "release", "ts": _at(12), "draft_id": "c-1"}, sc.log_path(sc.CODE))
    assert _outcome() is None


def test_the_newest_decision_is_settled_first(monkeypatch):
    seen = []
    _decision("s-1", minute=1)
    _decision("s-2", minute=2)
    monkeypatch.setattr(rd, "_outcome", lambda scored, choice, url: seen.append(scored["session_id"]))
    rd.settle()
    assert seen == ["s-2", "s-1"]


def test_settling_stops_at_its_time_limit(monkeypatch):
    _decision(went_ahead=False)
    _choice("none")
    monkeypatch.setattr(rd, "SETTLE_SECONDS", -1)
    assert _outcome() is None


def test_the_message_in_the_file_is_what_the_judges_read(world, monkeypatch, tmp_path):
    (tmp_path / "other.md").write_text("Allow it \u2192 \u00e9", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["rule_decision.py", "recommend", "--branch", "b", "--file", str(tmp_path / "other.md")])
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s-1")
    assert rd.main() == 0
    assert set(world["asked"]) == {"RECOMMENDATION:\nAllow it \u2192 \u00e9"}


def test_a_failure_prints_ask(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(sys, "argv", ["rule_decision.py", "recommend", "--branch", "b", "--file", str(tmp_path / "message.md")])
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s-1")
    monkeypatch.setattr(rd, "settle", lambda: 1 / 0)
    assert rd.main() == 0
    assert capsys.readouterr().out.startswith("ASK RUSSELL: ZeroDivisionError")


def test_a_miss_found_while_settling_counts_before_the_record_is_tested(world):
    """A 30-item record passes with no miss and fails with one."""
    _past(30)
    _decision("s-1")
    _pr()
    world["ended"] = _ended("discarded", moot=False)
    assert "under the bar" in rd.recommend("b2", "s-2", world["file"])


def test_one_decision_that_cannot_be_read_leaves_the_rest(world, monkeypatch):
    _past(60)
    _decision()
    _pr()
    monkeypatch.setattr(rd.cc, "record_outcome", lambda url: 1 / 0)
    assert rd.recommend("b2", "s-2", world["file"]) is None


def test_words_he_says_while_the_judges_read_stop_it(world, monkeypatch):
    _past(60)

    def judge(*a, **k):
        world["said"].append((datetime.datetime.now().astimezone(), "RUSSELL", "No, leave it as a prompt."))
        return KNOWN, None

    monkeypatch.setattr(sc, "_call_model", judge)
    assert "spoken" in rd.recommend("b", "s-1", world["file"])
    scored = rc.newest_decisions()["s-1"]["scored"]
    assert not scored["went_ahead"] and len(rc.since(scored)) == 3


# --- how it turned out ---

@pytest.mark.parametrize("change, outcome", [
    ("none", ("accepted", False)), ("widened", ("widened", False)), ("narrowed", ("narrowed", False)),
    ("redesigned", ("redesigned", False)), ("rejected", ("rejected", False)), (None, None)])
def test_an_answer_he_gave_is_the_outcome(change, outcome):
    _decision(went_ahead=False)
    _choice(change)
    assert _outcome() == outcome


def test_one_that_went_ahead_has_no_outcome_until_its_pr_merges(world):
    _decision()
    _choice("undecided")
    assert _outcome() is None
    _pr()
    assert _outcome() is None
    world.update(ended=_ended("merged-as-is"), readings=[{"same_rule": True}])
    assert _outcome() == ("accepted", True)


@pytest.mark.parametrize("same, outcome", [(False, ("undecided", True)), (None, None)])
def test_a_silent_merge_of_a_rule_the_reviews_changed_is_no_hit(world, same, outcome):
    _decision()
    _choice("undecided")
    _pr()
    world.update(ended=_ended("merged-as-is"), readings=[{"same_rule": same}])
    assert _outcome() == outcome


@pytest.mark.parametrize("change, outcome", [("narrowed", ("narrowed", True)), ("none", ("accepted", True)), (None, None)])
def test_what_he_said_before_an_unchanged_merge_is_the_outcome(world, change, outcome):
    _decision()
    _choice(change)
    _pr()
    world["ended"] = _ended("merged-as-is")
    assert _outcome() == outcome


@pytest.mark.parametrize("answer, read, outcome", [
    ("undecided", "none", "accepted"), ("undecided", "widened", "widened"), ("undecided", "narrowed", "narrowed"),
    ("undecided", "undecided", "undecided"), ("widened", "none", "widened"), ("none", "redesigned", "redesigned")])
def test_a_pr_he_had_changed_is_read_for_what_he_changed(world, answer, read, outcome):
    _decision()
    _choice(answer)
    _pr()
    world.update(ended=_ended("changed"), readings=[_reading(read)])
    world["said"] += [_said(12, "SESSION", "The PR is up."), _said(13, "RUSSELL", "Change it.")]
    world["pr"].update(comments=[{"author": {"login": "russ"}, "body": "Only the read-only form.", "createdAt": _at(14)}],
                       commits=[{"committedDate": _at(15), "messageBody": 'Russell asked: "drop the last flag"'}])
    assert _outcome() == (outcome, True)
    assert world["asked"] == ["RECOMMENDATION:\nI recommend allowing it.\n\nWHAT FOLLOWED:\nSESSION: The PR is up.\n\n"
                              "RUSSELL: Change it.\n\nRUSSELL: Only the read-only form.\n\nRUSSELL: drop the last flag"]


def test_a_changed_pr_waits_for_the_computer_that_can_read_it(world):
    _decision()
    _choice("undecided")
    _pr()
    world.update(ended=_ended("changed"), said=[])
    assert _outcome() == ("undecided", False) and not world["asked"]


def test_a_rule_he_took_that_the_reviews_gave_up_is_no_hit():
    _decision(went_ahead=False)
    _choice("none", verdict="stays-prompt")
    assert _outcome() == ("undecided", False)


@pytest.mark.parametrize("read, outcome", [("narrowed", "narrowed"), ("none", "accepted")])
def test_what_he_says_before_the_pr_opens_is_read_when_it_merges_unchanged(world, read, outcome):
    _decision()
    _choice("undecided")
    _pr()
    world["said"].append(_said(7, "RUSSELL", "Only the read-only form."))
    world.update(ended=_ended("merged-as-is"), readings=[_reading(read), {"same_rule": True}])
    assert _outcome() == (outcome, True)


@pytest.mark.parametrize("moot, outcome", [(False, ("rejected", True)), (True, ("accepted", False))])
def test_a_closed_pr_is_a_miss_only_when_he_dropped_it(world, moot, outcome):
    _decision(went_ahead=False)
    _choice("none")
    _pr()
    world["ended"] = _ended("discarded", moot=moot)
    assert _outcome() == outcome


def test_taking_back_a_settled_one_makes_it_a_miss_once(world):
    _decision()
    _choice("undecided")
    _pr()
    world.update(ended=_ended("merged-as-is"), readings=[{"same_rule": True}])
    assert _outcome() == ("accepted", True)
    world["ended"] = _ended("discarded", moot=False)
    assert _outcome() == ("accepted", True)  # the log is what shows a settled one was taken back
    sc._append_event({"event": "outcome", "ts": _at(40), "draft_id": "c-1", "disposition": "discarded", "moot": False},
                     sc.log_path(sc.CODE))
    assert _outcome() == _outcome() == ("rejected", True)
    assert len([e for e in sc.load_events("decision-log-*.jsonl") if e["event"] == "outcome"]) == 2


def test_the_newest_recommendation_of_a_session_is_the_one_settled():
    _decision(went_ahead=False)
    sc._append_event({"event": "scored", "ts": _at(4), "draft_id": "r-newer", "branch": "b", "session_id": "s-1",
                      "attributes": ATTRIBUTES, "went_ahead": False, "recommendation": "x"}, sc.log_path(sc.DECISION))
    _choice("none")
    rd.settle()
    (outcome,) = [e for e in sc.load_events("decision-log-*.jsonl") if e["event"] == "outcome"]
    assert outcome["draft_id"] == "r-newer"


@pytest.mark.parametrize("disposition, target", [
    ("accepted", 1), ("widened", 1), ("narrowed", 0), ("redesigned", 0), ("rejected", 0), ("undecided", None)])
def test_only_taking_something_away_is_a_miss(disposition, target):
    assert scm.target({"disposition": disposition}) == target


# --- the PR that follows ---

def test_a_pr_he_was_never_asked_about_matches_no_record(world):
    _decision()
    event = rc.record_choice("allow-rule", "b", "s-1")
    assert (event["recommended"], event["response"], event["change"]) == ("allow-rule", "not-asked", "undecided")
    assert not world["asked"]
    assert scm.record_name({"areas": ["plugins/safe-compounds"], "recommended": "allow-rule", "response": event["response"],
                            "as_recommended": True, "matches_answer": True}) is None


def test_what_he_says_after_it_went_ahead_is_his_answer(world):
    _decision()
    world["said"] += [_said(1, "SESSION", "Building it."), _said(2, "RUSSELL", "Only the read-only form.")]
    world["readings"] = [_reading("narrowed")]
    event = rc.record_choice("allow-rule", "b", "s-1")
    assert (event["response"], event["change"]) == ("not-asked", "narrowed")
    assert world["asked"] == ["RECOMMENDATION:\nI recommend allowing it.\n\nWHAT FOLLOWED:\nSESSION: Building it.\n\n"
                              "RUSSELL: Only the read-only form."]
