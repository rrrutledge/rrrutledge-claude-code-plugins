"""Tests for ship confidence on code (code_confidence.py).

Data goes to a per-test temp dir through SEND_CONFIDENCE_DIR, the judge is off unless a test
stubs the model call, and `gh` is stubbed wherever the scorer would call it.
"""
import json
import os
import socket
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
PACKAGE_DIR = os.path.dirname(HERE)
sys.path.insert(0, PACKAGE_DIR)
import code_confidence as cc  # noqa: E402
import send_confidence as sc  # noqa: E402

URL = "https://github.com/Owner/Repo/pull/12"


@pytest.fixture(autouse=True)
def _isolated_env(tmp_path, monkeypatch):
    monkeypatch.setenv("SEND_CONFIDENCE_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("SEND_CONFIDENCE_JUDGE", "off")
    monkeypatch.setattr(cc, "PROJECTS_DIR", str(tmp_path / "projects"))
    monkeypatch.setattr(cc, "REVIEW_LOG_DIR", str(tmp_path / "review-log"))


def _file(path, additions, deletions=0):
    return {"path": path, "additions": additions, "deletions": deletions}


@pytest.mark.parametrize("path,expected", [
    ("plugins/safe-compounds/hooks/x.py", "plugins/safe-compounds"),
    ("scripts/run.py", "scripts"),
    ("README.md", "(root)"),
    ("plugins/README.md", "plugins"),
])
def test_area(path, expected):
    assert cc.area(path) == expected


@pytest.mark.parametrize("path,expected", [
    ("plugins/x/tests/test_a.py", True),
    ("test_a.py", True),
    ("pkg/a_test.py", True),
    ("plugins/x/a.py", False),
    ("plugins/x/contest.py", False),
    ("src/__tests__/parser.ts", True),
    ("src/parser.test.js", True),
    ("src/parser.spec.ts", True),
    ("src/spectrum.ts", False),
])
def test_is_test_path(path, expected):
    assert cc.is_test_path(path) is expected


def test_diff_stats_counts_lines_prose_tests_and_areas():
    files = [_file("plugins/a/x.py", 10, 2), _file("plugins/a/SKILL.md", 4, 4),
             _file("docs/img.png", 0), _file("docs/notes.txt", 5), _file("plugins/b/tests/test_b.py", 3)]
    assert cc.diff_stats(files) == {
        "lines_added": 22, "lines_deleted": 6, "files_changed": 5,
        "prose_share": round(8 / 28, 4), "tests_changed": True,
        "areas": ["docs", "plugins/a", "plugins/b"]}


def test_empty_pr_has_no_prose_share():
    assert cc.diff_stats([])["prose_share"] is None


OTHER = "https://github.com/o/b/pull/3"


@pytest.mark.parametrize("text,expected", [
    (f"Creating pull request...\n{URL}\n", [URL]),
    (f"{URL}\n{OTHER}\n{URL}\n", [URL, OTHER]),
    ("Opening github.com/o/r/pull/new/b in your browser.", []),
    ("", []),
    (None, []),
])
def test_prs_from_output(text, expected):
    assert cc.prs_from_output(text) == expected


def test_code_rows_stay_out_of_the_message_log(monkeypatch):
    monkeypatch.setattr(sc, "_spawn_detached", lambda args: None)
    cc.record_pr_open({"url": URL})
    assert sc.load_events() == []
    assert [e["event"] for e in cc.load_events()] == ["staged"]


def _reading(latitude, stakes, kind):
    return {"content_latitude": {"rating": latitude, "rationale": "r"},
            "stakes": {"rating": stakes, "rationale": "s"}, "kind": kind}


def test_run_judge_validates_and_labels(monkeypatch):
    monkeypatch.setattr(sc, "_call_model", lambda *a, **k: (_reading(3, 4, "Fix"), None))
    reading, error = cc.run_judge({"ask": "fix it"}, "diff", "aspects", "key")
    assert error is None and reading["kind"] == "fix"
    monkeypatch.setattr(sc, "_call_model", lambda *a, **k: (_reading(3, 4, "refactor"), None))
    assert cc.run_judge({}, "diff", "", "key")[0]["kind"] is None
    monkeypatch.setattr(sc, "_call_model", lambda *a, **k: ({"stakes": {"rating": 2}}, None))
    assert cc.run_judge({}, "diff", "", "key") == (None, "judge response missing expected fields")


def test_judge_prompt_carries_the_aspects_file_and_every_file(monkeypatch):
    seen = {}

    def fake(system, user, *a, **k):
        seen["system"], seen["user"] = system, json.loads(user)
        return _reading(2, 2, "prose"), None

    monkeypatch.setattr(sc, "_call_model", fake)
    aspects, _ = sc._load_aspects(cc.ASPECTS_PATH)
    files = [_file("a.py", 1)]
    cc.run_judge({"ask": "the ask", "title": "T", "files": files}, "x" * (sc.DIFF_CHAR_CAP + 5), aspects, "key")
    assert "## Stakes" in seen["system"] and "rule-lesson" in seen["system"]
    assert seen["user"]["ask"] == "the ask" and seen["user"]["pr_title"] == "T"
    assert seen["user"]["files"] == files and len(seen["user"]["diff"]) == sc.DIFF_CHAR_CAP


def test_no_ask_leaves_latitude_unmeasured():
    attrs = cc.measure_attributes(cc.diff_stats([]), {}, [_reading(3, 4, "fix")])
    assert attrs["content_latitude"] is None and attrs["stakes"] == [4]


PR = {"title": "T", "headRefName": "b", "headRefOid": "abcdef1234567890", "baseRefName": "main",
      "additions": 5, "deletions": 1, "changedFiles": 1,
      "files": [{"path": "plugins/x/a.py", "additions": 5, "deletions": 1, "changeType": "MODIFIED"}]}


def test_score_and_log_writes_the_scored_row(monkeypatch):
    answers = iter([_reading(2, 3, "fix"), _reading(3, 3, "fix"), _reading(2, 4, "feature")])
    monkeypatch.setattr(sc, "_call_model", lambda *a, **k: (next(answers), None))
    meta = {"url": URL, "session_id": "s"}
    draft_id = cc.score_and_log(meta, PR, "the diff", {"ask": "do it", "turns_before_draft": 2})
    (row,) = [e for e in cc.load_events() if e["event"] == "scored"]
    assert draft_id == row["draft_id"] and draft_id.startswith("c-abcdef123456-")
    assert row["message_type"] == "code" and row["model"] is None
    assert (row["url"], row["session_id"], row["branch"], row["base"], row["head"]) == (
        URL, "s", "b", "main", "abcdef1234567890")
    attrs = row["attributes"]
    assert sorted(attrs["content_latitude"]) == [2, 2, 3] and sorted(attrs["stakes"]) == [3, 3, 4]
    assert attrs["kind"] == {"label": "fix", "agreement": 2}
    assert attrs["turn_count"] == 2 and attrs["lines_added"] == 5 and attrs["areas"] == ["plugins/x"]


def test_record_pr_open_stages_and_launches_one_scorer_per_pr(monkeypatch):
    launched = []
    monkeypatch.setattr(sc, "_spawn_detached", launched.append)
    meta = {"url": URL}
    assert cc.record_pr_open(meta)
    assert cc.record_pr_open(meta) is None
    assert len(launched) == 1
    assert [e["event"] for e in cc.load_events()] == ["staged", "staged"]


def _job(monkeypatch):
    monkeypatch.setattr(sc, "_spawn_detached", lambda args: None)
    return cc.record_pr_open({"url": URL})


def test_auto_score_reads_the_pr_from_github(monkeypatch):
    job = _job(monkeypatch)
    calls = []

    def fake_gh(args):
        calls.append(args[:2])
        return json.dumps(PR) if args[1] == "view" else "the diff"

    monkeypatch.setattr(cc, "_gh", fake_gh)
    assert cc.cmd_auto_score(job) == 0
    assert not os.path.exists(job)
    assert calls == [["pr", "view"], ["pr", "diff"]]
    (row,) = [e for e in cc.load_events() if e["event"] == "scored"]
    assert row["head"] == "abcdef1234567890" and row["attributes"]["stakes"] is None
    assert row["errors"] == ["judge disabled (SEND_CONFIDENCE_JUDGE=off)"]


def test_totals_come_from_the_pr_when_gh_lists_only_some_files(monkeypatch):
    pr = {**PR, "additions": 900, "deletions": 40, "changedFiles": 140}
    cc.score_and_log({"url": URL}, pr, "", {})
    (row,) = [e for e in cc.load_events() if e["event"] == "scored"]
    attrs = row["attributes"]
    assert (attrs["lines_added"], attrs["lines_deleted"], attrs["files_changed"], attrs["files_listed"]) == (
        900, 40, 140, 1)


def test_a_diff_github_wont_serve_still_scores(monkeypatch):
    job = _job(monkeypatch)

    def fake_gh(args):
        if args[1] == "diff":
            raise RuntimeError("diff too large")
        return json.dumps(PR)

    monkeypatch.setattr(cc, "_gh", fake_gh)
    cc.cmd_auto_score(job)
    (row,) = [e for e in cc.load_events() if e["event"] == "scored"]
    assert "diff too large" in row["errors"][0]


def test_a_failed_launch_frees_the_job_and_logs_it(monkeypatch):
    def broken(args):
        raise RuntimeError("no session-mgr")

    monkeypatch.setattr(sc, "_spawn_detached", broken)
    assert cc.record_pr_open({"url": URL}) is None
    assert not os.listdir(cc.pending_dir())
    (failed,) = [e for e in cc.load_events() if e["event"] == "score-failed"]
    assert "no session-mgr" in failed["error"]


def test_spawn_off_stages_without_a_job(monkeypatch):
    monkeypatch.setenv("SEND_CONFIDENCE_SPAWN", "off")
    assert cc.record_pr_open({"url": URL}) is None
    assert [e["event"] for e in cc.load_events()] == ["staged"]
    assert not os.path.exists(cc.pending_dir())


def test_transcript_is_read_only_up_to_the_pr_open(tmp_path):
    def human(text):
        return json.dumps({"type": "user", "message": {"content": text}}) + "\n"

    path = tmp_path / "t.jsonl"
    path.write_text(json.dumps({"type": "user", "message": {"content": "pasted text"}},
                               ensure_ascii=False) + "\n" + human("open the PR"), encoding="utf-8")
    size = path.stat().st_size
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(human("rename that flag"))
    full, cut = sc.transcript_context(str(path)), sc.transcript_context(str(path), size)
    assert full["turns_before_draft"] == 2 and "rename" in full["ask"]
    assert cut["turns_before_draft"] == 1 and cut["ask"] == "pasted text\n\nopen the PR"
    assert sc.transcript_context(str(path), 0)["ask"] is None


def test_auto_score_logs_a_failure(monkeypatch):
    job = _job(monkeypatch)

    def broken(args):
        raise RuntimeError("gh is down")

    monkeypatch.setattr(cc, "_gh", broken)
    assert cc.cmd_auto_score(job) == 0
    assert not os.path.exists(job)
    failed = [e for e in cc.load_events() if e["event"] == "score-failed"]
    assert failed and failed[0]["url"] == URL and "gh is down" in failed[0]["error"]


# --- the outcome ---

OPENED = "2026-12-01T16:00:00+00:00"


def _scored(url=URL, session_id="s1", head="h1", areas=("plugins/x",), draft_id="c-1", machine=None):
    sc._append_event({"event": "staged", "ts": OPENED, "url": url, "session_id": session_id}, cc.log_path())
    sc._append_event({"event": "scored", "ts": "2026-12-01T16:00:05+00:00", "draft_id": draft_id,
                      "machine": machine or socket.gethostname(),
                      "url": url, "session_id": session_id, "branch": "b", "base": "main", "head": head,
                      "attributes": {"areas": list(areas)}}, cc.log_path())


def _commit(oid, at, headline="work"):
    return {"oid": oid, "committedDate": at, "messageHeadline": headline}


def _view(monkeypatch, state="MERGED", commits=(), closed_at="2026-12-01T18:00:00Z"):
    calls = []

    def fake_gh(args):
        calls.append(args)
        return json.dumps({"state": state, "title": "T", "createdAt": OPENED, "closedAt": closed_at,
                           "commits": [_commit("h1", "2026-12-01T15:59:00Z"), *commits]})

    monkeypatch.setattr(cc, "_gh", fake_gh)
    return calls


def _transcript(tmp_path, session_id, *lines, folder="C--proj"):
    path = tmp_path / "projects" / folder / f"{session_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    return path


def _said(text, at):
    return {"type": "user", "timestamp": at, "message": {"content": text}}


def _judge(monkeypatch, answer):
    seen = []

    def fake(system, user, *a, **k):
        seen.append((system, json.loads(user)))
        return answer

    monkeypatch.setattr(sc, "_call_model", fake)
    return seen


def _outcomes():
    return [e for e in cc.load_events() if e["event"] == "outcome"]


LATER = _commit("h2", "2026-12-01T16:30:00Z", "Rename the flag")


def test_a_merge_of_the_scored_head_is_as_is_without_reading_anything(monkeypatch):
    _scored()
    _view(monkeypatch, commits=[_commit("m", "2026-12-01T17:00:00Z", "Merge branch 'main' into b")])
    status, event = cc.settle(URL, source="ship")
    assert status == "recorded"
    assert (event["disposition"], event["signal"], event["draft_id"], event["source"]) == (
        "merged-as-is", "head-unchanged", "c-1", "ship")
    assert _outcomes() == [event]


def test_a_later_commit_with_no_message_from_russell_is_as_is(tmp_path, monkeypatch):
    _scored()
    _view(monkeypatch, commits=[LATER])
    _transcript(tmp_path, "s1", _said("open the PR", "2026-12-01T15:00:00Z"),
                _said("ship it", "2026-12-01T16:40:00Z"))
    seen = _judge(monkeypatch, (None, "unused"))
    assert cc.settle(URL, source="sweep")[1]["signal"] == "no-message"
    assert _outcomes()[0]["disposition"] == "merged-as-is" and not seen


def test_a_message_before_a_later_commit_goes_to_the_judge(tmp_path, monkeypatch):
    _scored()
    _view(monkeypatch, commits=[LATER])
    _transcript(tmp_path, "s1", _said("open the PR", "2026-12-01T15:00:00Z"))
    _transcript(tmp_path, "s2", _said(f"on {URL}: rename the flag", "2026-12-01T16:10:00Z"), folder="C--other")
    _transcript(tmp_path, "s3", _said(f"{URL}3 looks off", "2026-12-01T16:11:00Z"))
    seen = _judge(monkeypatch, ({"yes": True, "evidence": "rename the flag"}, None))
    status, event = cc.settle(URL, source="sweep")
    assert (event["disposition"], event["signal"], event["evidence"]) == ("changed", "judge", "rename the flag")
    ((system, user),) = seen
    assert "however small" in system and user["later_commits"] == ["Rename the flag"]
    assert "[other session] on " in user["messages"] and "looks off" not in user["messages"]


def test_a_commit_after_the_open_counts_even_when_the_scored_head_holds_it(tmp_path, monkeypatch):
    _scored(head="h2")
    _view(monkeypatch, commits=[LATER])
    _transcript(tmp_path, "s1", _said("[Request interrupted by user]", "2026-12-01T16:05:00Z"),
                _said("fix the typo", "2026-12-01T16:10:00Z"))
    seen = _judge(monkeypatch, ({"yes": True, "evidence": "fix the typo"}, None))
    assert cc.settle(URL, source="sweep", dry_run=True) == ("would-judge", None) and not seen
    assert cc.settle(URL, source="sweep")[1]["disposition"] == "changed"
    assert "interrupted" not in seen[0][1]["messages"]


def test_judge_no_on_a_merge_is_as_is(tmp_path, monkeypatch):
    _scored()
    _view(monkeypatch, commits=[LATER])
    _transcript(tmp_path, "s1", _said("how's CI?", "2026-12-01T16:10:00Z"))
    _judge(monkeypatch, ({"yes": False, "evidence": ""}, None))
    assert cc.settle(URL, source="sweep")[1]["disposition"] == "merged-as-is"


def test_without_the_opening_sessions_transcript_it_waits(monkeypatch):
    _scored()
    _view(monkeypatch, commits=[LATER])
    assert cc.settle(URL, source="sweep") == ("no-transcript", None)
    assert _outcomes() == []


def test_a_failed_judge_call_waits(tmp_path, monkeypatch):
    _scored()
    _view(monkeypatch, commits=[LATER])
    _transcript(tmp_path, "s1", _said("rename it", "2026-12-01T16:10:00Z"))
    assert cc.settle(URL, source="sweep") == ("judge-failed", None)
    assert _outcomes() == []


def test_a_review_miss_for_this_pr_decides_it(tmp_path, monkeypatch):
    _scored()
    _view(monkeypatch)
    log = tmp_path / "review-log" / "Owner_Repo__b.jsonl"
    log.parent.mkdir()
    other = {"kind": "miss", "url": "https://github.com/Owner/Repo/pull/9"}
    log.write_text(json.dumps(other) + "\n", encoding="utf-8")
    assert cc.settle(URL, source="sweep", dry_run=True)[1]["signal"] == "head-unchanged"
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"kind": "miss", "url": URL, "at": "2026-12-02T09:00:00+00:00"}) + "\n")
    assert cc.settle(URL, source="sweep", dry_run=True)[1]["signal"] == "head-unchanged"
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"kind": "miss", "url": URL, "at": "2026-12-01T17:00:00+00:00"}) + "\n")
    assert cc.settle(URL, source="sweep")[1]["disposition"] == "changed"


def test_an_outcome_whose_scored_row_has_not_synced_is_skipped():
    sc._append_event({"event": "outcome", "draft_id": "c-elsewhere", "url": OTHER,
                      "disposition": "merged-as-is"}, cc.log_path())
    assert cc.scored_prs() == {} and cc.familiarity(URL, ["plugins/x"]) == 0


def test_the_sweep_leaves_prs_scored_on_another_machine(monkeypatch):
    _scored(machine="ELSEWHERE")
    _view(monkeypatch)
    assert cc.sweep() == {"errors": {}} and _outcomes() == []


def test_closed_with_no_message_is_out_of_the_fit(tmp_path, monkeypatch):
    _scored()
    _view(monkeypatch, state="CLOSED", closed_at="2026-12-01T18:00:00Z")
    _transcript(tmp_path, "s1", _said("open the PR", "2026-12-01T15:00:00Z"))
    assert cc.settle(URL, source="sweep")[1]["disposition"] == "closed-other"


def test_closed_for_its_content_is_a_miss(tmp_path, monkeypatch):
    _scored()
    _view(monkeypatch, state="CLOSED", closed_at="2026-12-01T18:00:00Z")
    _transcript(tmp_path, "s1", _said("this is the wrong approach, close it", "2026-12-01T17:00:00Z"),
                _said("later chatter", "2026-12-01T19:00:00Z"))
    seen = _judge(monkeypatch, ({"yes": True, "evidence": "wrong approach"}, None))
    assert cc.settle(URL, source="sweep")[1]["disposition"] == "closed-for-content"
    assert "closed without merging" in seen[0][0] and "later chatter" not in seen[0][1]["messages"]


def test_open_unscored_and_settled_prs_record_nothing(monkeypatch):
    assert cc.settle(URL, source="ship") == ("unscored", None)
    _scored()
    _view(monkeypatch, state="OPEN")
    assert cc.settle(URL, source="ship") == ("open", None)
    _view(monkeypatch)
    first = cc.settle(URL, source="ship")[1]
    calls = _view(monkeypatch)
    assert cc.settle(URL, source="ship") == ("settled", first) and not calls


def test_sweep_settles_pending_prs_and_reports_errors(monkeypatch):
    _scored()
    _scored(url=OTHER, draft_id="c-2")

    def fake_gh(args):
        if args[2] == OTHER:
            raise RuntimeError("gh is down")
        return json.dumps({"state": "MERGED", "createdAt": OPENED, "closedAt": "2026-12-01T18:00:00Z",
                           "commits": [_commit("h1", "2026-12-01T15:59:00Z")]})

    monkeypatch.setattr(cc, "_gh", fake_gh)
    assert cc.sweep(dry_run=True)["would-record"] == [URL] and _outcomes() == []
    result = cc.sweep()
    assert result["recorded"] == [URL] and "gh is down" in result["errors"][OTHER]
    assert cc.sweep() == {"errors": {OTHER: "RuntimeError: gh is down"}}


def test_familiarity_counts_clean_merges_in_the_same_repo_and_area(monkeypatch):
    _view(monkeypatch)
    for n, areas in ((1, ["plugins/x"]), (2, ["plugins/y"]), (3, ["plugins/x", "docs"])):
        url = f"https://github.com/Owner/Repo/pull/{n}"
        _scored(url=url, areas=areas, draft_id=f"c-{n}")
        cc.settle(url, source="ship")
    _scored(url="https://github.com/Other/Repo/pull/1", draft_id="c-9")
    cc.settle("https://github.com/Other/Repo/pull/1", source="ship")
    assert cc.familiarity(URL, ["plugins/x"]) == 2
    assert cc.familiarity("https://github.com/Owner/Repo/pull/3", ["plugins/x"]) == 1
    assert cc.familiarity(URL, ["scripts"]) == 0


def test_the_scored_row_carries_familiarity(monkeypatch):
    _view(monkeypatch)
    _scored(url="https://github.com/Owner/Repo/pull/1", draft_id="c-1")
    cc.settle("https://github.com/Owner/Repo/pull/1", source="ship")
    cc.score_and_log({"url": URL}, PR, "", {})
    row = [e for e in cc.load_events() if e["event"] == "scored" and e["url"] == URL][0]
    assert row["attributes"]["familiarity"] == 1
