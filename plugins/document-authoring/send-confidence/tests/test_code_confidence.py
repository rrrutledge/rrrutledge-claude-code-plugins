"""Tests for ship confidence on code (code_confidence.py).

Data goes to a per-test temp dir through SEND_CONFIDENCE_DIR, the judge is off unless a test
stubs the model call, and `gh` is stubbed wherever the scorer would call it.
"""
import json
import os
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
