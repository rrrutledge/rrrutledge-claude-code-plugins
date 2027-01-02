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
STARTED = datetime.datetime(2026, 12, 1, 18, 0, tzinfo=datetime.timezone.utc)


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
                                   "matches_answer": True, "difference": None}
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


def test_what_differs_is_kept_only_for_a_pr_that_drifted(judge, transcript):
    transcript(*TALK)
    judge["read"] = {"same_rule": False, "difference": "it drops -x"}
    assert _measure(_choice())["difference"] == "it drops -x"
    judge["read"] = {"same_rule": True, "difference": "none"}
    assert _measure(_choice())["difference"] is None


def test_a_rule_built_before_he_answered_is_compared_with_the_recommendation(judge, transcript):
    transcript(("assistant", "10:00", "Building it."))
    sc._append_event({"event": "scored", "ts": "2026-12-01T09:59:00+00:00", "draft_id": "r-1", "session_id": "s-1",
                      "recommendation": "Allow x -r.", "went_ahead": True, "attributes": {}}, sc.log_path(sc.DECISION))
    assert _measure(_choice(response="not-asked"))["matches_answer"] is True
    assert judge["asked"][0].startswith("RECOMMENDATION:\nAllow x -r.")


# --- the lesson ---

@pytest.fixture
def lessons(monkeypatch):
    """`jobs` holds each lesson job's arguments, `started` the brief and work of each learning session, and `fails` has
    the start fail."""
    class Lessons:
        jobs, started, made, fails = [], [], [], False

        def receipts(self, stem):
            return self.made

        def fenced(self, text):
            return [text]

        def start_learning(self, stem, title, text, work):
            if self.fails:
                raise SystemExit("no session")
            self.started.append((text, work))
            self.made.append(__file__ + ".session")

    fake = Lessons()
    monkeypatch.setattr(sc, "_spawn_detached", lambda args: fake.jobs.append(args[2:]))
    monkeypatch.setattr(rc.retried_jobs, "review_miss", lambda: fake)
    monkeypatch.setattr(rc.os.path, "getmtime", lambda path, real=os.path.getmtime: STARTED.timestamp() if path == __file__ else real(path))
    return fake


def _answer(change, **fields):
    response = "accepted" if change == "none" else "chose-other" if change == "rejected" else "changed-scope"
    return {"recommended": "block-rule", "response": response, "change": change, "what": "add -y", **fields}


@pytest.mark.parametrize("change, teaches", [("widened", True), ("narrowed", True), ("redesigned", True), ("rejected", True),
                                             ("none", False)])
def test_an_answer_that_changed_the_recommendation_teaches(judge, transcript, lessons, change, teaches):
    transcript(*TALK)
    judge["read"] = _answer(change)
    rc.record_choice("covered", "", "s-1")
    assert [job[0] for job in lessons.jobs] == ["lesson"] * teaches


def test_once_the_session_has_a_scored_pr_its_lessons_come_from_the_pr(judge, transcript, lessons):
    transcript(*TALK)
    judge["read"] = _answer("narrowed")
    sc._append_event({"event": "scored", "ts": OPENED.isoformat(), "draft_id": "c-1", "session_id": "s-1"}, sc.log_path(sc.CODE))
    rc.record_choice("stays-prompt", "b", "s-1")
    assert not lessons.jobs


def test_a_lesson_starts_one_session_until_he_says_more(judge, transcript, lessons):
    transcript(*TALK)
    judge["read"] = _answer("widened")
    for _ in range(2):
        rc.record_choice("block-rule", "b", "s-1")
        rc.start_lesson(lessons.jobs[-1][1])
    ((brief, work),) = lessons.started
    assert "widened - add -y" in brief and "RUSSELL: Make it wider." in brief and work == "learn-from-decision:s-1"
    assert len(lessons.jobs) == 2 and not os.listdir(rc.retried_jobs.pending_dir())
    transcript(*TALK, ("user", "19:00", "And -z."))
    rc.start_lesson(_job(lessons))
    assert len(lessons.started) == 2


def _job(lessons):
    rc.retried_jobs.start("lesson", "s-1", {"session_id": "s-1", "verdict": "block-rule", "recommended": "block-rule",
                                            "change": "widened", "what": "add -y"})
    return lessons.jobs[-1][1]


def test_a_lesson_tried_again_carries_what_he_said_until_the_sessions_first_pr(transcript, lessons):
    transcript(*TALK)
    lessons.fails = True
    job = _job(lessons)
    with pytest.raises(SystemExit):
        rc.start_lesson(job)
    lessons.fails = False
    sc._append_event({"event": "scored", "ts": "2026-12-01T17:45:00+00:00", "draft_id": "c-1", "session_id": "s-1"}, sc.log_path(sc.CODE))
    transcript(*TALK, ("user", "17:30", "And -z."), ("user", "17:50", "Rename it."))
    rc.start_lesson(job)
    assert "RUSSELL: And -z." in lessons.started[0][0] and "Rename it." not in lessons.started[0][0]
    assert not os.path.exists(job)
