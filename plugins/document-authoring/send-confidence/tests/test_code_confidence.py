"""Tests for ship confidence on code (code_confidence.py).

Data goes to a per-test temp dir through SEND_CONFIDENCE_DIR, and the judge is off unless a test
stubs the model call.
"""
import json
import os
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
PACKAGE_DIR = os.path.dirname(HERE)
sys.path.insert(0, PACKAGE_DIR)
import code_confidence as cc  # noqa: E402
import send_confidence as sc  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated_env(tmp_path, monkeypatch):
    monkeypatch.setenv("SEND_CONFIDENCE_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("SEND_CONFIDENCE_JUDGE", "off")


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True).stdout.strip()


def make_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@t.t")
    git(repo, "config", "user.name", "T")
    (repo / "seed.txt").write_text("seed\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "seed")
    git(repo, "checkout", "-q", "-b", "feature")
    (repo / "plugins" / "x" / "tests").mkdir(parents=True)
    (repo / "plugins" / "x" / "tool.py").write_text("a = 1\nb = 2\n", encoding="utf-8")
    (repo / "plugins" / "x" / "tests" / "test_tool.py").write_text("def test(): pass\n", encoding="utf-8")
    (repo / "plugins" / "x" / "README.md").write_text("# X\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "work")
    return repo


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
])
def test_is_test_path(path, expected):
    assert cc.is_test_path(path) is expected


def test_diff_stats_counts_lines_prose_tests_and_areas():
    numstat = "10\t2\tplugins/a/x.py\n4\t4\tplugins/a/SKILL.md\n-\t-\tdocs/img.png\n3\t0\tplugins/b/tests/test_b.py\n"
    stats = cc.diff_stats(numstat)
    assert stats == {"lines_added": 17, "lines_deleted": 6, "files_changed": 4,
                     "prose_share": round(8 / 23, 4), "tests_changed": True,
                     "areas": ["docs", "plugins/a", "plugins/b"]}


def test_diff_stats_reads_a_rename_as_its_new_path():
    stats = cc.diff_stats("1\t1\tplugins/{a => b}/x.py\n1\t1\tdocs/{ => old}/y.md\n2\t0\tsrc/a.py => lib/a.py\n")
    assert stats["areas"] == ["docs", "lib", "plugins/b"]


def test_empty_diff_has_no_prose_share():
    assert cc.diff_stats("")["prose_share"] is None


def _seed(draft_id, repo, areas, disposition=None):
    cc._append_event({"event": "scored", "draft_id": draft_id, "repo": repo, "head": draft_id,
                      "ts": "2026-12-01T00:00:00", "attributes": {"areas": areas}})
    if disposition:
        cc._append_event({"event": "outcome", "draft_id": draft_id, "ts": "2026-12-02T00:00:00",
                          "disposition": disposition})


def test_familiarity_counts_clean_merges_in_the_same_repo_and_area():
    _seed("a", "o/r", ["plugins/x"], cc.MERGED_CLEAN)
    _seed("b", "o/r", ["plugins/x", "docs"], cc.MERGED_CLEAN)
    _seed("c", "o/r", ["plugins/y"], cc.MERGED_CLEAN)
    _seed("d", "o/other", ["plugins/x"], cc.MERGED_CLEAN)
    _seed("e", "o/r", ["plugins/x"], "changes-requested")
    _seed("f", "o/r", ["plugins/x"])
    assert cc.familiarity("o/r", ["plugins/x"]) == 2
    assert cc.familiarity("o/r", []) == 0


def test_code_rows_stay_out_of_the_message_log():
    _seed("a", "o/r", ["plugins/x"])
    assert sc.load_events() == []
    assert len(cc.load_events()) == 1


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


def test_judge_prompt_carries_the_aspects_file(monkeypatch):
    seen = {}

    def fake(system, user, *a, **k):
        seen["system"], seen["user"] = system, json.loads(user)
        return _reading(2, 2, "prose"), None

    monkeypatch.setattr(sc, "_call_model", fake)
    aspects, _ = cc._load_aspects()
    cc.run_judge({"ask": "the ask", "title": "T"}, "the diff", aspects, "key")
    assert "## Stakes" in seen["system"] and "rule-lesson" in seen["system"]
    assert seen["user"] == {"ask": "the ask", "pr_title": "T", "diff": "the diff"}


def test_no_ask_leaves_latitude_unmeasured():
    attrs = cc.measure_attributes(cc.diff_stats(""), {}, [_reading(3, 4, "fix")])
    assert attrs["content_latitude"] is None and attrs["stakes"] == [4]


def test_score_and_log_writes_the_snapshot_and_scored_row(monkeypatch):
    answers = iter([_reading(2, 3, "fix"), _reading(3, 3, "fix"), _reading(2, 4, "feature")])
    monkeypatch.setattr(sc, "_call_model", lambda *a, **k: (next(answers), None))
    meta = {"repo": "o/r", "branch": "b", "base": "1" * 40, "head": "abcdef1234567890", "session_id": "s"}
    draft_id = cc.score_and_log(meta, "the diff", "5\t1\tplugins/x/a.py\n", {"ask": "do it", "turns_before_draft": 2})
    row = cc.fold_drafts()[draft_id]["scored"]
    assert draft_id.startswith("c-abcdef123456-")
    assert row["message_type"] == "code" and row["model"] is None and row["repo"] == "o/r"
    attrs = row["attributes"]
    assert sorted(attrs["content_latitude"]) == [2, 2, 3] and sorted(attrs["stakes"]) == [3, 3, 4]
    assert attrs["kind"] == {"label": "fix", "agreement": 2}
    assert attrs["turn_count"] == 2 and attrs["familiarity"] == 0 and attrs["lines_added"] == 5
    with open(os.path.join(cc.drafts_dir(), f"{draft_id}.diff"), encoding="utf-8") as fh:
        assert fh.read() == "the diff"


def test_record_pr_open_stages_and_launches_one_scorer_per_head(monkeypatch):
    launched = []
    monkeypatch.setattr(sc, "_spawn_detached", launched.append)
    meta = {"repo": "o/r", "head": "h1", "base": "b1", "root": "."}
    assert cc.record_pr_open(meta)
    assert cc.record_pr_open(meta) is None
    assert len(launched) == 1
    assert [e["event"] for e in cc.load_events()] == ["staged", "staged"]


def test_auto_score_reads_the_diff_from_git(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    monkeypatch.setattr(sc, "_spawn_detached", lambda args: None)
    meta = {"repo": "o/r", "root": str(repo), "branch": "feature",
            "base": git(repo, "rev-parse", "main"), "head": git(repo, "rev-parse", "HEAD")}
    job = cc.record_pr_open(meta)
    assert cc.cmd_auto_score(job) == 0
    assert not os.path.exists(job)
    (row,) = [d["scored"] for d in cc.fold_drafts().values()]
    attrs = row["attributes"]
    assert attrs["files_changed"] == 3 and attrs["tests_changed"] is True
    assert attrs["areas"] == ["plugins/x"] and attrs["stakes"] is None
    assert row["errors"] == ["judge disabled (SEND_CONFIDENCE_JUDGE=off)"]
