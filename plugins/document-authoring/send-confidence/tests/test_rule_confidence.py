"""Tests for the auto-merge test on safe-compounds rule PRs (rule_confidence.py).

Data goes to a per-test temp dir through SEND_CONFIDENCE_DIR; `gh`, the transcripts, and the model call
are stubbed.
"""
import json
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import code_confidence as cc  # noqa: E402
import rule_confidence as rc  # noqa: E402
import send_confidence as sc  # noqa: E402

URL = "https://github.com/Owner/Repo/pull/900"
OPENED = "2026-12-01T16:00:00+00:00"
AT = "2026-12-01T15:00:00+00:00"
# A quote from before the PR opened is part of the rule he accepted.
QUOTED = {"messageBody": 'Russell asked: "make it narrower please"', "committedDate": "2026-12-01T15:50:00Z"}


def choice(branch, recommended="allow-rule", response="accepted", verdict=None, ts=AT):
    sc._append_event({"event": "choice", "ts": ts, "branch": branch, "session_id": "s-1",
                      "verdict": verdict or recommended, "recommended": recommended, "response": response}, cc.log_path())


def scored(n, branch, areas=(rc.AREA,)):
    url = f"https://github.com/Owner/Repo/pull/{n}"
    sc._append_event({"event": "scored", "ts": AT, "draft_id": f"c-{n}", "message_type": "code", "url": url,
                      "branch": branch, "attributes": {"areas": list(areas)}}, cc.log_path())
    return url


def past(n, disposition="merged-as-is", areas=(rc.AREA,), **chosen):
    choice(f"b{n}", **chosen)
    url = scored(n, f"b{n}", areas)
    cc._append_outcome(cc.scored_prs()[url]["scored"], disposition=disposition)
    return url


@pytest.fixture(autouse=True)
def world(tmp_path, monkeypatch):
    """A PR that may merge: accepted, in the area, scored, silent since, and a record of 47 of 48."""
    monkeypatch.setenv("SEND_CONFIDENCE_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(rc, "SCORED_WAIT", 0)
    w = {"paths": [f"{rc.AREA}/x.py"],
         "pr": {"title": "t", "body": "b", "headRefName": "mine", "createdAt": OPENED, "author": {"login": "russ"}, "comments": [], "reviews": [],
                "commits": [QUOTED], "headRefOid": "h1"},
         "said": [], "read": {"same_rule": True, "difference": ""}, "asked": []}
    monkeypatch.setattr(cc, "_gh", lambda args: "\n".join(w["paths"]) if args[0] == "api"
                        else json.dumps(w["pr"]))
    monkeypatch.setattr(cc, "spoke_in_session", lambda session, after: w["said"])
    monkeypatch.setattr(rc, "recommendation_and_reply", lambda session: w.get("exchange", "RECOMMENDATION: x"))

    def model(system, user, *a, **k):
        w["asked"].append(user)
        return (w["read"], None) if w["read"] else (None, "unparseable")
    monkeypatch.setattr(sc, "_call_model", model)
    monkeypatch.setattr(sc, "_anthropic_api_key", lambda: "k")
    return w


@pytest.fixture
def ready(world):
    for n in range(48):
        past(n, "changed" if n == 0 else "merged-as-is")
    choice("mine")
    scored(900, "mine")
    return world


def test_an_accepted_rule_over_the_bar_may_merge(ready):
    assert rc.why_not(URL) is None
    assert [(e["url"], e["head"]) for e in cc.load_events() if e["event"] == "cleared"] == [(URL, "h1")]


def test_one_more_miss_puts_allow_rules_back_to_asking(ready):
    past(48, "changed")
    assert "under the bar" in rc.why_not(URL)


@pytest.mark.parametrize("change, reason", [
    ({"comments": [{"author": {"login": "russ"}, "createdAt": "2026-12-01T17:00:00Z"}]}, "spoken"),
    ({"headRefName": "other"}, "no record that he took"),
    ({"commits": [{**QUOTED, "committedDate": "2026-12-01T16:10:00Z"}]}, "spoken"),
])
def test_what_the_pr_shows_can_hold_it(ready, change, reason):
    ready["pr"].update(change)
    assert reason in rc.why_not(URL)
    assert not any(e["event"] == "cleared" for e in cc.load_events())


@pytest.mark.parametrize("change, reason", [
    ({"said": ["then"]}, "spoken"),
    ({"paths": [f"{rc.AREA}/x.py", "plugins/other/y.py"]}, "touches more"),
    ({"said": None}, "transcript is gone"),
    ({"read": {"same_rule": False, "difference": "also blocks x"}}, "also blocks x"),
    ({"read": {"same_rule": "true"}}, "no clear reading"),
    ({"read": None}, "no clear reading"),
    ({"exchange": None}, "no clear reading"),
])
def test_what_the_session_shows_can_hold_it(ready, change, reason):
    ready.update(change)
    assert reason in rc.why_not(URL)


@pytest.mark.parametrize("answer, reason", [
    ({"response": "changed-scope"}, "no record that he took"),
    ({"response": "no-decision"}, "no record that he took"),
    ({"recommended": "transcript-rule"}, "always waits"),
    ({"recommended": "stays-prompt"}, "always waits"),
    ({"recommended": "allow-rule", "verdict": "transcript-rule"}, "verdict recorded is transcript-rule"),
])
def test_his_newest_answer_decides(ready, answer, reason):
    choice("mine", ts="2026-12-01T15:30:00+00:00", **answer)
    assert reason in rc.why_not(URL)


def test_a_pr_with_no_scored_row_waits(world):
    choice("mine")
    assert "never scored" in rc.why_not(URL)


def test_a_failure_is_a_no(ready, monkeypatch, capsys):
    monkeypatch.setattr(cc, "_gh", lambda args: 1 / 0)
    monkeypatch.setattr(sys, "argv", ["rule_confidence.py", "can-auto-merge", "--url", URL])
    assert rc.main() == 1
    assert "no - the test failed: ZeroDivisionError" in capsys.readouterr().out


def test_allow_counts_allow_and_block_counts_both(world):
    past(1)
    past(2, recommended="block-rule")
    past(3, "changed", recommended="block-rule")
    past(4, recommended="transcript-rule")
    past(5, response="changed-scope")
    past(6, areas=[rc.AREA, "plugins/other"])
    events = rc.rule_events()
    assert rc.record("allow-rule", events) == (1, 0)
    assert rc.record("block-rule", events) == (2, 1)


def test_a_pr_that_merged_without_him_counts_once_seen_and_an_undo_is_a_miss(world, monkeypatch, capsys):
    url = past(1, cc.AUTO_SENT)
    assert rc.record("allow-rule", rc.rule_events()) == (0, 0)
    sc.record_seen(["c-1"])  # the digest's mark lands in the message log
    assert rc.record("allow-rule", rc.rule_events()) == (1, 0)
    ran = []

    def gh(args):
        ran.append(args[1])
        return json.dumps({"state": "MERGED"}) if args[1] == "view" else "https://github.com/Owner/Repo/pull/2\n"
    monkeypatch.setattr(cc, "_gh", gh)
    assert cc.cmd_undo(["undo", "--url", url]) == 0
    assert ran == ["view", "revert"] and "pull/2" in capsys.readouterr().out
    assert rc.record("allow-rule", rc.rule_events()) == (0, 1)


def test_an_undo_counts_when_the_revert_pr_does_not_open(world, monkeypatch):
    url = past(1, cc.AUTO_SENT)

    def refuse(args):
        if args[1] == "view":
            return json.dumps({"state": "MERGED"})
        raise subprocess.CalledProcessError(1, "gh", stderr="conflict")
    monkeypatch.setattr(cc, "_gh", refuse)
    assert cc.cmd_undo(["undo", "--url", url]) == 1
    assert rc.record("allow-rule", rc.rule_events()) == (0, 1)


def test_words_he_adds_while_the_judge_reads_hold_the_pr(ready, monkeypatch):
    def model(*a, **k):
        ready["said"] = ["wait"]
        return {"same_rule": True}, None
    monkeypatch.setattr(sc, "_call_model", model)
    assert "spoken" in rc.why_not(URL)


def test_a_rule_he_drops_at_the_pr_is_a_miss_with_nothing_to_revert(world, monkeypatch, capsys):
    choice("mine")
    scored(900, "mine")
    monkeypatch.setattr(cc, "_gh", lambda args: json.dumps({"state": "CLOSED"}))
    assert cc.cmd_undo(["undo", "--url", URL]) == 0
    assert "nothing to revert" in capsys.readouterr().out
    choice("mine", recommended="allow-rule", verdict="stays-prompt", response="chose-other", ts="2026-12-02T00:00:00+00:00")
    assert rc.record("allow-rule", rc.rule_events()) == (0, 1)


@pytest.mark.parametrize("state, head, merged, disposition", [
    ("MERGED", "h1", "2026-12-01T16:31:00Z", "auto-sent"),
    ("MERGED", "h2", "2026-12-01T16:31:00Z", "changed"),  # pushed after the yes
    ("MERGED", "h1", "2026-12-01T19:00:00Z", "changed"),  # left open, so he merged it
    ("OPEN", "h1", None, None),
])
def test_only_a_merge_on_the_clearance_is_logged_as_without_him(world, monkeypatch, state, head, merged, disposition):
    scored(900, "mine")
    sc._append_event({"event": "cleared", "ts": "2026-12-01T16:30:00+00:00", "url": URL, "head": "h1"}, cc.log_path())
    monkeypatch.setattr(cc, "_gh", lambda args: json.dumps(
        {"state": state, "title": "allow x", "headRefOid": head, "mergedAt": merged}))
    monkeypatch.setattr(cc, "read_outcome", lambda s: ("merged", {"disposition": "changed"})
                        if state == "MERGED" else ("not-merged", None))
    cc.settle_cleared()
    assert [e["disposition"] for e in cc.load_events() if e["event"] == "outcome"] == [disposition] * bool(disposition)


def test_a_cleared_pr_github_wont_serve_waits_for_the_next_digest(world, monkeypatch):
    scored(900, "mine")
    sc._append_event({"event": "cleared", "ts": AT, "url": URL, "head": "h1"}, cc.log_path())
    monkeypatch.setattr(cc, "_gh", lambda args: 1 / 0)
    cc.settle_cleared()
    assert not any(e["event"] == "outcome" for e in cc.load_events())


def test_his_last_words_reach_the_judges_however_long_the_talk(monkeypatch):
    monkeypatch.undo()
    monkeypatch.setattr(sc, "session_transcripts", lambda s: ["p"])
    monkeypatch.setattr(sc, "shown_in_transcript", lambda p: [(0, "I recommend x.")] + [(n, "z" * 3000) for n in range(2, 20)])
    monkeypatch.setattr(sc, "said_in_transcript", lambda p, after: [(1, "sounds good"), (20, "only read-only flags")])
    assert rc.recommendation_and_reply("s").endswith("RUSSELL: only read-only flags")


def test_a_choice_is_logged_only_when_the_reading_is_whole(world):
    world["read"] = {"recommended": "block-rule", "response": "accepted"}
    assert rc.record_choice("block-rule", "b", "s-1")["recommended"] == "block-rule"
    for bad in ({"recommended": "block-rule"}, {"recommended": "maybe", "response": "accepted"}, None):
        world["read"] = bad
        assert rc.record_choice("block-rule", "b2", "s-1") is None
    assert rc.record_choice("block-rule", "b3", None) is None
    assert [e["branch"] for e in cc.load_events()] == ["b"]


def test_the_exchange_splits_at_his_first_words(monkeypatch, tmp_path):
    monkeypatch.undo()
    folder = tmp_path / ".claude" / "projects" / "p"
    folder.mkdir(parents=True)

    def said(kind, at, text):
        return {"type": kind, "timestamp": at, "message": {"content": [{"type": "text", "text": text}]},
                **({"origin": {"kind": "human"}} if kind == "user" else {})}
    rows = [said("assistant", "2026-12-01T10:00:00Z", "I recommend a block."),
            said("user", "2026-12-01T10:05:00Z", "Sounds good."),
            said("assistant", "2026-12-01T10:06:00Z", "Building it.")]
    (folder / "s-1.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    monkeypatch.setattr(sc.os.path, "expanduser", lambda p: p.replace("~", str(tmp_path)))
    assert rc.recommendation_and_reply("s-1") == ("RECOMMENDATION:\nI recommend a block.\n\n"
                                  "WHAT FOLLOWED:\nRUSSELL: Sounds good.\n\nSESSION: Building it.")
    assert rc.recommendation_and_reply("gone") is None
