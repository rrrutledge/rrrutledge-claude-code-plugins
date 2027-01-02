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
import send_confidence_model as scm  # noqa: E402

URL = "https://github.com/Owner/Repo/pull/12"


@pytest.fixture(autouse=True)
def _isolated_env(tmp_path, monkeypatch):
    monkeypatch.setenv("SEND_CONFIDENCE_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("SEND_CONFIDENCE_JUDGE", "off")


@pytest.fixture(autouse=True)
def launched(monkeypatch):
    """The detached processes a test would have started, each as its arguments after the script."""
    started = []
    monkeypatch.setattr(sc, "_spawn_detached", lambda args: started.append(args[2:]))
    return started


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


def test_diff_stats_counts_lines_prose_and_tests():
    files = [_file("plugins/a/x.py", 10, 2), _file("plugins/a/SKILL.md", 4, 4),
             _file("docs/img.png", 0), _file("docs/notes.txt", 5), _file("plugins/b/tests/test_b.py", 3)]
    assert cc.diff_stats(files) == {
        "lines_added": 22, "lines_deleted": 6, "files_changed": 5,
        "prose_share": round(8 / 28, 4), "tests_changed": True}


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


PR = {"title": "T", "body": "B", "createdAt": "2026-12-01T16:00:00Z", "paths": ["plugins/x/a.py"], "headRefName": "b", "headRefOid": "abcdef1234567890", "baseRefName": "main",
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
        if args[0] == "api":
            return "plugins/x/a.py\nplugins/old/a.py\n"
        return json.dumps(PR) if args[1] == "view" else "the diff"

    monkeypatch.setattr(cc, "_gh", fake_gh)
    assert cc.cmd_auto_score(job) == 0
    assert not os.path.exists(job)
    assert calls == [["pr", "view"], ["api", "--paginate"], ["pr", "diff"], ["pr", "view"]]  # the last settles ended PRs
    (row,) = [e for e in cc.load_events() if e["event"] == "scored"]
    assert row["head"] == "abcdef1234567890" and row["attributes"]["stakes"] is None
    assert row["attributes"]["areas"] == ["plugins/old", "plugins/x"]  # a file moved out of the other counts there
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
        return json.dumps(PR) if args[0] == "pr" else ""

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

OPENED, ENDED = "2026-12-01T16:00:00+00:00", "2026-12-02T16:00:00Z"


def _scored(url=URL, head="h1", areas=("plugins/x",), draft_id="c-1", attributes=None):
    sc._append_event({"event": "scored", "ts": "2026-12-01T16:00:05+00:00", "draft_id": draft_id,
                      "url": url, "session_id": "s-1", "base": "main", "head": head,
                      "attributes": {"areas": list(areas), **(attributes or {})}},
                     cc.log_path())


def _commit(oid, at, headline="work"):
    return {"oid": oid, "committedDate": at, "messageHeadline": headline}


def _view(monkeypatch, state="MERGED", commits=(), inline=(), **pr):
    calls = []

    def fake_gh(args):
        calls.append(args)
        if args[0] == "api":
            return "\n".join(json.dumps(c) for c in inline)
        return json.dumps({"state": state, "createdAt": OPENED, "mergedAt": ENDED,
                           "closedAt": None if state == "OPEN" else ENDED,
                           "title": "T", "body": "B", "author": {"login": "russ"}, **pr,
                           "commits": [_commit("h1", "2026-12-01T15:59:00Z"), *commits]})

    monkeypatch.setattr(cc, "_gh", fake_gh)
    return calls


def _outcomes():
    return [e for e in cc.load_events() if e["event"] == "outcome"]


YES = (True, True, True)
LATER = _commit("h2", "2026-12-01T16:30:00Z", "Rename the flag")


@pytest.fixture
def session(tmp_path, monkeypatch):
    """Writes the opening session's transcript: (time, text) prompts typed by a person, or a whole record."""
    monkeypatch.setattr(cc.os.path, "expanduser", lambda p: p.replace("~", str(tmp_path / "home")))

    def write(*prompts):
        folder = tmp_path / "home" / ".claude-background" / "projects" / "p"
        folder.mkdir(parents=True, exist_ok=True)
        records = [p if isinstance(p, dict) else _typed(*p) for p in prompts]
        (folder / "s-1.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    return write


def _typed(at, text, **extra):
    return {"type": "user", "origin": {"kind": "human"}, "timestamp": at, "message": {"content": text}, **extra}


JUST_AFTER_END = (cc.sc._parse_ts(ENDED) + cc.datetime.timedelta(minutes=1)).isoformat()
BEFORE_LATER, AFTER_LATER = "2026-12-01T16:20:00Z", "2026-12-01T16:40:00Z"


def _queued(text, kind="human"):
    return {"type": "attachment", "timestamp": BEFORE_LATER,
            "attachment": {"type": "queued_command", "prompt": text, "origin": {"kind": kind}}}


def _judge(monkeypatch, *answers):
    """Stubs the judge's readings, None for one that failed. Returns what each was given to read."""
    left, read = list(answers), []

    def call(system, text, *_, **__):
        read.append(text)
        answer = left.pop()
        return ({"asked": answer, "reason": "his words"}, None) if answer is not None else (None, "down")

    monkeypatch.setattr(sc, "_call_model", call)
    return read


def _recorded(monkeypatch, *answers, **view):
    """The outcome the PR gets when the judge answers `answers`, and how many readings it took."""
    _view(monkeypatch, **view)
    read = _judge(monkeypatch, *answers)
    event = cc.record_outcome(URL)[1]
    return event["disposition"], len(read)


@pytest.mark.parametrize("headline", [
    "Merge branch 'main' into b", "Merge remote-tracking branch 'origin/main' into b",
    "Merge origin/main into b", "Merge main", "Merge main after the refactor PR",
    "Merge origin/main; move the rule into the git spec"])
def test_a_merge_of_the_base_branch_is_never_a_change(monkeypatch, session, headline):
    _scored()
    session((BEFORE_LATER, "Looks good, you can ship it."))
    assert _recorded(monkeypatch, commits=[_commit("m", "2026-12-01T17:00:00Z", headline)]) == ("merged-as-is", 0)


@pytest.mark.parametrize("headline", ["Merge the parser rewrite", "Merge main-menu into b", "Merge main config loaders"])
def test_a_merge_of_anything_else_counts(monkeypatch, session, headline):
    _scored()
    session((BEFORE_LATER, "Bring in the other branch."))
    assert _recorded(monkeypatch, *YES, commits=[_commit("m", "2026-12-01T17:00:00Z", headline)]) == ("changed", 3)


@pytest.mark.parametrize("answers, disposition", [
    (YES, "changed"), ((True, False, True), "changed"), ((False, True, False), "merged-as-is"), ((None, True, True), "changed")])
def test_most_of_three_readings_decide_whether_he_asked(monkeypatch, session, answers, disposition):
    _scored()
    session((BEFORE_LATER, "Looks good, you can ship it."))
    assert _recorded(monkeypatch, *answers, commits=[LATER]) == (disposition, 3)
    assert _outcomes()[0]["reason"] == "his words"


@pytest.mark.parametrize("answers", [(None, None, None), (None, None, True), (None, True, False)])
def test_a_reading_with_no_majority_records_nothing(monkeypatch, session, answers):
    _scored()
    session((BEFORE_LATER, "Rename the flag"))
    _view(monkeypatch, commits=[LATER])
    _judge(monkeypatch, *answers)
    assert cc.record_outcome(URL) == ("unread", None) and not _outcomes()


def test_the_judge_reads_his_words_whole_the_end_of_each_reply_and_the_commits(monkeypatch, session):
    _scored()
    session((BEFORE_LATER, "Rename the flag. " + "a" * 3000),
            {"type": "assistant", "timestamp": BEFORE_LATER, "message": {"content": [
                {"type": "text", "text": "opening words" + "b" * 2000 + "closing words"}]}},
            ("2026-12-03T16:00:00Z", "After the merge"))
    _view(monkeypatch, commits=[LATER])
    read = _judge(monkeypatch, *YES)
    cc.record_outcome(URL)
    assert "a" * 3000 in read[0] and "closing words" in read[0] and "COMMIT TO THE PULL REQUEST: Rename the flag" in read[0]
    assert "opening words" not in read[0] and "After the merge" not in read[0]


@pytest.mark.parametrize("words, answers, moot, target", [
    (((BEFORE_LATER, "Skip this one"),), YES, False, 0),
    (((JUST_AFTER_END, "I closed it, we don't want this rule"),), YES, False, 0),
    (((BEFORE_LATER, "The other one covers it"),), (False,) * 3, True, None),
    ((), (), True, None)])  # he said nothing
def test_a_closed_pr_is_a_miss_only_when_his_words_turned_it_down(monkeypatch, session, words, answers, moot, target):
    _scored()
    session(*words)
    assert _recorded(monkeypatch, *answers, state="CLOSED") == ("discarded", len(answers))
    (event,) = _outcomes()
    assert event["moot"] is moot and scm.target(event) == target


def test_settling_covers_this_computers_ended_prs_and_outlives_one_it_cannot_read(monkeypatch, session):
    session()
    urls = [f"https://github.com/Owner/Repo/pull/{n}" for n in range(1, 7)]
    for n, url in enumerate(urls):
        ts = cc._now() - (cc.SETTLE_WINDOW * 2 if n == 4 else cc.datetime.timedelta())
        sc._append_event({"event": "scored", "ts": ts.isoformat(), "draft_id": f"c-{n}", "url": url, "session_id": "s-1",
                          "machine": "elsewhere" if n == 3 else cc.socket.gethostname(), "attributes": {}}, cc.log_path())
    sc._append_event({"event": "release", "ts": cc._now().isoformat(), "draft_id": "c-5"}, cc.log_path())
    asked = []

    def gh(args):
        asked.append(args[2])
        if args[2] == urls[1]:
            raise RuntimeError("gone")
        return json.dumps({"state": "OPEN" if args[2] == urls[2] else "CLOSED", "createdAt": OPENED, "closedAt": ENDED,
                           "title": "T", "body": "B", "commits": [], "author": {"login": "russ"}})

    monkeypatch.setattr(cc, "_gh", gh)
    cc.settle()
    assert asked == urls[:3] and [e["url"] for e in _outcomes()] == [urls[0]]
    asked.clear()
    cc.settle()
    assert asked == urls[1:3]


def test_only_one_settling_pass_runs_at_a_time(monkeypatch):
    sc._append_event({"event": "scored", "ts": cc._now().isoformat(), "draft_id": "c-1", "url": URL,
                      "machine": cc.socket.gethostname(), "attributes": {}}, cc.log_path())
    calls, lock = _view(monkeypatch), os.path.join(cc.pending_dir(), f"settle-{cc.socket.gethostname()}.json")
    sc._claim_job(lock, {})
    cc.settle()
    assert not calls
    os.remove(lock)
    cc.settle()
    assert calls and not os.path.exists(lock)


def test_a_message_typed_while_the_session_works_counts(monkeypatch, session):
    _scored()
    session(_queued("Rename the flag"))
    assert _recorded(monkeypatch, *YES, commits=[LATER]) == ("changed", 3)


def test_a_commit_he_asked_for_counts_even_when_the_scored_head_holds_it(monkeypatch, session):
    _scored(head="h2")
    session((BEFORE_LATER, "Rename the flag"))
    assert _recorded(monkeypatch, *YES, commits=[LATER]) == ("changed", 3)


@pytest.mark.parametrize("prompt", [
    ("2026-12-01T15:30:00Z", "Build the flag"),
    (AFTER_LATER, "Looks good, you can ship it."),
    (BEFORE_LATER, "Daily digest Your task instructions are in 'x.md' - open it"),
    (BEFORE_LATER, "Resume from the handoff at x.md. Read it fully"),
    _queued("Build finished", kind="task-notification"),
    (BEFORE_LATER, "<system-reminder>Check the list</system-reminder>"),
    _typed(BEFORE_LATER, "Skill text", isMeta=True),
    _typed(BEFORE_LATER, "Build finished", origin={"kind": "task-notification"})])
def test_a_commit_the_session_made_on_its_own_is_as_is(monkeypatch, session, prompt):
    _scored()
    session(prompt)
    assert _recorded(monkeypatch, commits=[LATER]) == ("merged-as-is", 0)


def test_an_answer_he_picks_in_a_question_dialog_counts(monkeypatch, session):
    _scored()
    session({"type": "user", "timestamp": BEFORE_LATER, "message": {"content": []},
             "toolUseResult": {"answers": {"Which color?": "Blue"}}})
    assert _recorded(monkeypatch, *YES, commits=[LATER]) == ("changed", 3)


@pytest.mark.parametrize("quote, answers, disposition", [
    ("make it blue", YES, "changed"), ("looks good, ship it", (False,) * 3, "merged-as-is")])
def test_a_commit_that_quotes_him_is_judged(monkeypatch, session, quote, answers, disposition):
    _scored()
    session()
    _view(monkeypatch, commits=[{**LATER, "messageBody": "w" * 2000 + f'\nRussell asked: "{quote}"'}])
    read = _judge(monkeypatch, *answers)
    assert cc.record_outcome(URL)[1]["disposition"] == disposition and quote in read[0]


def test_a_quote_with_no_transcript_is_never_judged(monkeypatch, session):
    _scored()
    _view(monkeypatch, commits=[{**LATER, "messageBody": 'Russell asked: "make it blue"'}])
    read = _judge(monkeypatch, *YES)
    assert cc.record_outcome(URL) == ("no-transcript", None) and not read


def test_an_inline_comments_words_reach_the_judge(monkeypatch, session):
    _scored()
    session()
    _view(monkeypatch, commits=[LATER], reviews=[{"author": {"login": "russ"}, "body": "", "submittedAt": BEFORE_LATER}],
          inline=[{"author": {"login": "russ"}, "body": "Rename this flag", "createdAt": BEFORE_LATER}])
    read = _judge(monkeypatch, *YES)
    cc.record_outcome(URL)
    assert "Rename this flag" in read[0]


@pytest.mark.parametrize("answers, learns", [(YES, True), ((False,) * 3, False)])
def test_a_pr_closed_today_has_no_outcome_yet_and_is_judged_once_per_close(monkeypatch, session, launched, answers, learns):
    _scored()
    session((BEFORE_LATER, "Skip this one"))
    read = []
    for closed_at in (cc._now() - cc.datetime.timedelta(hours=1), cc._now()):  # closed, reopened, closed again
        _view(monkeypatch, state="CLOSED", closedAt=closed_at.isoformat())
        read.append(_judge(monkeypatch, *answers))
        assert cc.record_outcome(URL) == cc.record_outcome(URL) == ("just-closed", None)
    assert [len(r) for r in read] == [3, 3] and not _outcomes() and cc.scored_prs()[URL]["outcome"] is None
    assert [args[0] for args in launched] == ["learn"] * learns


# --- the learning session ---

@pytest.fixture
def reviews(monkeypatch):
    """Stands in for review_miss.py: `started` holds the (PR, feedback) of each session, and `fails` has the start fail."""
    class Reviews:
        started, receipts, fails = [], [], False

        def sessions(self, url):
            return self.receipts

        def record(self, url, feedback):
            if self.fails:
                raise SystemExit("no session")
            self.started.append((url, feedback))
            self.receipts.append(__file__)

    fake = Reviews()
    monkeypatch.setitem(sys.modules, "review_miss", fake)
    monkeypatch.setattr(sc, "_client_script", lambda *_, **__: os.path.join("x", "review_miss.py"))
    return fake


def _miss(monkeypatch, session, launched):
    """Records a PR he had changed, and returns the learn job it started."""
    _scored()
    session(("2026-12-01T15:00:00Z", "Build it"), (BEFORE_LATER, "Rename the flag"))
    _recorded(monkeypatch, *YES, commits=[LATER])
    (job,) = _started(launched, "learn")
    return job


def _started(launched, kind):
    return [args[1] for args in launched if args[0] == kind]


def test_a_miss_starts_one_session_on_what_was_said_since_the_pr_opened(monkeypatch, session, launched, reviews):
    job = _miss(monkeypatch, session, launched)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s-9")
    assert cc.cmd_learn(job) == 0
    (url, feedback), = reviews.started
    assert url == URL and feedback.index("RUSSELL: Rename the flag") < feedback.index("COMMIT TO THE PULL REQUEST")
    assert feedback.startswith("HOW THE PULL REQUEST ENDED: changed: his words") and "Build it" not in feedback
    assert "CLAUDE_CODE_SESSION_ID" not in os.environ
    cc.learn_from_miss(URL, "changed")
    cc.cmd_learn(_started(launched, "learn")[1])
    assert len(reviews.started) == 1 and not [f for f in os.listdir(cc.pending_dir()) if f.startswith("learn")]


def test_a_miss_says_how_the_pr_differed_from_the_rule_recommended(monkeypatch, session, launched, reviews):
    _scored(attributes={"difference": "it drops -x"})
    session()
    _view(monkeypatch)
    cc.learn_from_miss(URL, "changed: his words")
    cc.cmd_learn(launched[0][1])
    assert "HOW IT DIFFERED FROM THE RULE RECOMMENDED: it drops -x" in reviews.started[0][1]


@pytest.mark.parametrize("state, ended, age, starts", [  # a receipt `age` minutes older than the PR's end
    ("MERGED", "changed: his words", 1, 0), ("CLOSED", "discarded: his words", 1, 1),
    ("CLOSED", "discarded: his words", -1, 0), ("MERGED", "Russell took it back", 1, 1),
    ("OPEN", "Russell took it back", 1, 1)])
def test_a_session_from_the_review_does_not_stand_for_a_turn_down(
        monkeypatch, tmp_path, session, launched, reviews, state, ended, age, starts):
    _scored()
    session((BEFORE_LATER, "Skip this one"))
    _view(monkeypatch, state=state)
    receipt = tmp_path / "receipt"
    receipt.write_text("s-2")
    at = sc._parse_ts(ENDED).timestamp() - age * 60
    os.utime(receipt, (at, at))
    reviews.receipts.append(str(receipt))
    cc.learn_from_miss(URL, ended)
    cc.cmd_learn(launched[0][1])
    assert len(reviews.started) == starts


def test_a_start_that_failed_is_tried_again_by_a_later_settling_pass(monkeypatch, session, launched, reviews):
    job = _miss(monkeypatch, session, launched)
    reviews.fails = True
    with pytest.raises(SystemExit):
        cc.cmd_learn(job)
    cc.settle()
    assert _started(launched, "learn") == [job]  # it may still be starting
    os.utime(job, (0, 0))
    cc.settle()
    assert _started(launched, "learn") == [job] * 2


def test_a_pr_that_merged_as_it_was_starts_no_session(monkeypatch, launched):
    _scored()
    assert _recorded(monkeypatch) == ("merged-as-is", 0) and not _started(launched, "learn")


# --- a PR undone later ---

LATER_PR = f"{cc.PLUGINS_REPO}/pull/50"


def _earlier(n, verdict="allow-rule", disposition="merged-as-is"):
    """A scored PR of the plugins repo that made the rule of `verdict`, and how it ended."""
    url = f"{cc.PLUGINS_REPO}/pull/{n}"
    sc._append_event({"event": "scored", "ts": OPENED, "draft_id": f"c-{n}", "url": url, "session_id": f"s-{n}", "branch": f"b-{n}",
                      "message_type": "code",
                      "base": "main", "head": "h1", "attributes": {}}, cc.log_path())
    sc._append_event({"event": "choice", "ts": "2026-12-01T15:00:00+00:00", "branch": f"b-{n}", "verdict": verdict}, cc.log_path())
    if disposition:
        sc._append_event({"event": "outcome", "ts": ENDED, "draft_id": f"c-{n}", "disposition": disposition}, cc.log_path())
    return url


def _undone(monkeypatch, launched, reviews, found=(), **view):
    """Runs the job a merge of LATER_PR starts, with what taken_back.py prints for it. Returns the PRs now a miss."""
    reviews.CLONE = "clone"
    _earlier(50, disposition=None)
    _view(monkeypatch, mergeCommit={"oid": "m50"}, **view)
    monkeypatch.setattr(cc.subprocess, "run", lambda cmd, **_: cc.subprocess.CompletedProcess(cmd, 0, stdout=json.dumps([
        {"pr": pr, "was": was, "examples": [{"call": "x --write", "now": "PROMPT"}]}
        for pr, was in found])))
    assert cc.record_outcome(LATER_PR)[1]["disposition"] == "merged-as-is"
    (job,) = _started(launched, "undone")
    cc.cmd_undone(job)
    assert not os.path.exists(job)
    return sorted(int(url.rsplit("/", 1)[1]) for url, pr in cc.scored_prs().items() if scm.target(pr["outcome"]) == 0)


def test_rules_a_later_pr_took_back_are_misses_that_share_one_learning_session(monkeypatch, session, launched, reviews):
    _earlier(10)
    _earlier(11, disposition="auto-sent")
    assert _undone(monkeypatch, launched, reviews, [(10, "ALLOW"), (11, "ALLOW"), (None, "ALLOW"), (9, "ALLOW")]) == [10, 11]
    outcome = cc.scored_prs()[f"{cc.PLUGINS_REPO}/pull/10"]["outcome"]
    assert outcome["reason"] == f"{LATER_PR} took it back: `x --write` was ALLOW and is now PROMPT"
    (learn,) = _started(launched, "learn")
    session()
    cc.cmd_learn(learn)
    (url, feedback), = reviews.started
    assert url.endswith("/pull/10") and LATER_PR in feedback and "/pull/11/changes" in feedback


@pytest.mark.parametrize("verdict, was, missed", [
    ("allow-rule", "ALLOW", [10]), ("block-rule", "BLOCK", [10]), (None, "ALLOW", [10]),
    ("allow-rule", "BLOCK", []), ("block-rule", "ALLOW", []), (None, "BLOCK", [])])
def test_only_the_kind_of_rule_a_pr_made_can_be_taken_back(monkeypatch, launched, reviews, verdict, was, missed):
    _earlier(10, verdict)
    assert _undone(monkeypatch, launched, reviews, [(10, was)]) == missed


def test_a_pr_that_was_a_miss_already_teaches_nothing_new(monkeypatch, launched, reviews):
    _earlier(10)
    _earlier(11, disposition="changed")
    assert _undone(monkeypatch, launched, reviews, [(10, "ALLOW"), (11, "ALLOW")]) == [10, 11]
    (learn,) = _started(launched, "learn")
    assert "/pull/11" not in cc.retried_jobs.read(learn)["ended"]


def test_an_undone_check_that_fails_leaves_the_merges_outcome_and_is_kept(monkeypatch, launched, reviews):
    _earlier(10)

    def down(*_, **__):
        raise OSError("git is down")

    monkeypatch.setattr(cc, "rules_taken_back", down)
    with pytest.raises(OSError):
        _undone(monkeypatch, launched, reviews)
    assert cc.scored_prs()[LATER_PR]["outcome"] and os.path.exists(_started(launched, "undone")[0])


def test_a_miss_whose_start_cannot_be_kept_has_no_outcome_yet(monkeypatch, session):
    _scored()
    session((BEFORE_LATER, "Rename the flag"))
    _view(monkeypatch, commits=[LATER])
    _judge(monkeypatch, *YES)

    def locked(*_):
        raise OSError("locked")

    monkeypatch.setattr(sc, "_claim_job", locked)
    with pytest.raises(OSError):
        cc.record_outcome(URL)
    assert not _outcomes()


def test_a_closed_pr_is_read_in_a_process_of_its_own(launched):
    (url,) = cc.prs_closed("\u2713 Closed pull request Owner/Repo#12 (Add x)\n\u2713 Deleted branch b\n")
    cc.record_pr_closed(url)
    assert url == URL and launched == [["outcome", "--url", URL]]


def test_a_typed_slash_command_counts(monkeypatch, session):
    _scored()
    session((BEFORE_LATER, "<command-message>ship</command-message>\n<command-name>/ship</command-name>"))
    assert _recorded(monkeypatch, *YES, commits=[LATER]) == ("changed", 3)


@pytest.mark.parametrize("login,disposition", [("russ", "changed"), ("a-bot", "merged-as-is")])
@pytest.mark.parametrize("field,at", [("comments", "createdAt"), ("reviews", "submittedAt")])
def test_his_words_on_the_pr_count(monkeypatch, session, field, at, login, disposition):
    _scored()
    session()
    said = {field: [{"author": {"login": login}, "body": "Rename it", at: BEFORE_LATER}]}
    assert _recorded(monkeypatch, *YES, commits=[LATER], **said)[0] == disposition


@pytest.mark.parametrize("command, disposition", [
    ("gh pr comment 12 --body-file x.md", "merged-as-is"), ('gh pr close 12 --comment "Done"', "merged-as-is"),
    ("gh pr close 11 --delete-branch", "changed"), ("gh pr view 12", "changed")])
def test_a_comment_the_session_posted_is_not_his(monkeypatch, session, command, disposition):
    _scored()
    session({"type": "assistant", "timestamp": "2026-12-01T16:19:30Z",
             "message": {"content": [{"type": "tool_use", "input": {"command": command}}]}})
    said = [{"author": {"login": "russ"}, "body": "Rename it", "createdAt": BEFORE_LATER}]
    assert _recorded(monkeypatch, *YES, commits=[LATER], comments=said)[0] == disposition


def test_later_commits_with_no_transcript_record_nothing(monkeypatch, session):
    _scored()
    _view(monkeypatch, commits=[LATER])
    assert cc.record_outcome(URL) == ("no-transcript", None)
    assert not _outcomes()


def test_an_outcome_whose_scored_row_has_not_synced_is_skipped():
    sc._append_event({"event": "outcome", "draft_id": "c-elsewhere", "url": OTHER,
                      "disposition": "merged-as-is"}, cc.log_path())
    assert cc.scored_prs() == {} and cc.familiarity(URL, ["plugins/x"]) == 0


def test_unscored_open_and_settled_prs_record_nothing(monkeypatch):
    assert cc.record_outcome(URL) == ("unscored", None)
    _scored()
    _view(monkeypatch, state="OPEN")
    assert cc.record_outcome(URL) == ("open", None)
    _view(monkeypatch)
    first = cc.record_outcome(URL)[1]
    calls = _view(monkeypatch)
    assert cc.record_outcome(URL) == ("settled", first) and not calls
    assert len(_outcomes()) == 1


def test_familiarity_counts_clean_merges_in_the_same_repo_and_area(monkeypatch):
    _view(monkeypatch)
    for n, areas in ((1, ["plugins/x"]), (2, ["plugins/y"]), (3, ["plugins/x", "docs"])):
        url = f"https://github.com/Owner/Repo/pull/{n}"
        _scored(url=url, areas=areas, draft_id=f"c-{n}")
        cc.record_outcome(url)
    _scored(url="https://github.com/Other/Repo/pull/1", draft_id="c-9")
    cc.record_outcome("https://github.com/Other/Repo/pull/1")
    assert cc.familiarity(URL, ["plugins/x"]) == 2
    assert cc.familiarity("https://github.com/Owner/Repo/pull/3", ["plugins/x"]) == 1
    assert cc.familiarity(URL, ["scripts"]) == 0


def test_the_scored_row_carries_familiarity(monkeypatch):
    _view(monkeypatch)
    _scored(url="https://github.com/Owner/Repo/pull/1", draft_id="c-1")
    cc.record_outcome("https://github.com/Owner/Repo/pull/1")
    cc.score_and_log({"url": URL}, PR, "", {})
    row = [e for e in cc.load_events() if e["event"] == "scored" and e["url"] == URL][0]
    assert row["attributes"]["familiarity"] == 1


def test_scoring_counts_what_he_said_before_the_pr_opened(monkeypatch, session):
    monkeypatch.setattr(cc.sc, "_call_model", lambda *a, **k: (None, "no key"))
    session(("2026-12-01T14:00:00Z", "One."), ("2026-12-01T14:10:00Z", "Two."), ("2027-01-01T00:00:00Z", "Later."))
    cc.score_and_log({"url": URL, "session_id": "s-1"}, {**PR, "createdAt": "2026-12-01T15:00:00Z"}, "", {})
    assert cc.scored_prs()[URL]["scored"]["attributes"]["his_messages"] == 2


# --- merging without Russell ---

AREA = "plugins/safe-compounds"
RULE = {"areas": [AREA], "recommended": "allow-rule", "response": "accepted", "as_recommended": True,
        "matches_answer": True}


def _rule_pr(n, disposition=None, **extra):
    url = f"https://github.com/Owner/Repo/pull/{n}"
    sc._append_event({"event": "scored", "ts": OPENED, "draft_id": f"c-{n}", "message_type": "code", "url": url,
                      "session_id": "s-1", "base": "main", "head": "h1", "attributes": RULE, "sha256": f"sha-{n}", **extra},
                     cc.log_path())
    if disposition:
        sc._append_event({"event": "outcome", "ts": OPENED, "draft_id": f"c-{n}", "disposition": disposition}, cc.log_path())
    return url


@pytest.fixture
def record():
    os.makedirs(os.path.dirname(sc.model_path()), exist_ok=True)
    with open(sc.model_path(), "w", encoding="utf-8") as fh:
        json.dump({"version": 3}, fh)
    for n in range(100, 150):
        _rule_pr(n, "merged-as-is")


DIFF = "diff --git a/x b/x\n+y\n"


def _score_rule(monkeypatch, diff=DIFF, **pr):
    monkeypatch.setattr(cc.rule_choice, "_ask", lambda *a: {"same_rule": True})
    monkeypatch.setattr(cc.rule_choice, "recommendation_and_reply", lambda *a: "RECOMMENDATION: x")
    sc._append_event({"event": "choice", "ts": "2026-12-01T15:00:00+00:00", "branch": "b", "session_id": "s-1",
                      "verdict": "allow-rule", "recommended": "allow-rule", "response": "accepted"}, cc.log_path())
    cc.score_and_log({"url": URL, "session_id": "s-1"}, {**PR, "paths": [f"{AREA}/x.py"], **pr}, diff, {})
    return cc.scored_prs()[URL]["scored"]


def test_an_accepted_rule_is_scored_on_its_record_when_it_opens(monkeypatch, record):
    model = _score_rule(monkeypatch)["model"]
    assert (model["record"], model["support"], model["auto_send"]) == ("accepted rule", 50, True)


def test_any_other_pr_has_no_score_until_a_pull_request_model_ships(monkeypatch, record):
    assert _score_rule(monkeypatch, paths=[f"{AREA}/x.py", "docs/x.md"])["model"] is None


def _ship_pr_model(text):
    with open(sc.model_path("code"), "w", encoding="utf-8") as fh:
        fh.write(text)


SURE_MODEL = {"version": 7, "binary_terms": [["accepted"]], "value_terms": [], "values": {}, "intercept": [6.0],
              "beta": [[0.0]], "clear_binary": [0], "support_rows": [[0]] * 25}


def test_any_other_pr_is_scored_by_the_pull_request_model_and_still_waits(monkeypatch, record):
    _ship_pr_model(json.dumps(SURE_MODEL))
    scored = _score_rule(monkeypatch, paths=[f"{AREA}/x.py", "docs/x.md"])
    model = scored["model"]
    assert (model["version"], model["record"], model["support"], model["auto_send"]) == (7, None, 25, True)
    assert sc.why_not(scored) == "it matches no record in send_confidence_model.RECORDS"


def test_an_accepted_rule_never_reads_the_pull_request_model(monkeypatch, record):
    _ship_pr_model("not json")
    scored = _score_rule(monkeypatch)
    assert scored["model"]["record"] == "accepted rule" and sc.why_not(scored) is None


def _auto_merge(monkeypatch, diff=DIFF, checks="no checks reported on the 'b' branch", ship_exit=0, merges=True, scored=DIFF,
                records=True, **view):
    """`auto-merge` on a scored PR as GitHub shows it: (its exit code, the flags of each ship.py run)."""
    _score_rule(monkeypatch, scored)
    pr = {"state": "OPEN", "mergeable": "MERGEABLE", "url": URL, "baseRefName": "main",
          "defaultBranchRef": {"name": "main"}, "title": "T", "body": "B", "createdAt": OPENED,
          "commits": [], "author": {"login": "russ"}, "comments": [], "reviews": [], **view}
    shipped = []

    def gh(args, **_):
        if args[1] == "checks" and checks:
            raise cc.subprocess.CalledProcessError(1, "gh", stderr=checks)
        return diff if args[1] == "diff" else json.dumps(pr)

    def run_ship(cmd):
        shipped.append(cmd[2:])
        if merges:
            pr.update(state="MERGED", mergedAt=cc._now().isoformat())
            if records:
                cc.record_outcome(URL)  # as ship.py does right after the merge
        return cc.subprocess.CompletedProcess(cmd, ship_exit)

    monkeypatch.setattr(cc, "_gh", gh)
    monkeypatch.setattr(cc.subprocess, "run", run_ship)
    return cc.cmd_auto_merge(["--pr", "1"]), shipped


@pytest.mark.parametrize("ship_exit", [0, 1, 3])  # done; its plugin sync failed; it needs the worktree left
@pytest.mark.parametrize("span", [cc.RELEASE_SPAN, -cc.RELEASE_SPAN])  # the second makes the merge a slow one
def test_a_pr_nothing_has_touched_ships_the_normal_way(monkeypatch, record, session, ship_exit, span):
    session(("2026-12-01T14:30:00Z", "Sounds good."))
    monkeypatch.setattr(cc, "RELEASE_SPAN", span)
    assert _auto_merge(monkeypatch, ship_exit=ship_exit) == (ship_exit, [["--pr", URL.rsplit("/", 1)[1]]])
    assert cc.scored_prs()[URL]["outcome"]["disposition"] == "auto-sent"
    assert [e.get("disposition") for e in cc.load_events()].count("auto-sent") == 1  # the digest lists each


def test_a_merge_ship_py_did_not_record_is_still_checked_for_what_it_took_back(monkeypatch, record, session, launched):
    session(("2026-12-01T14:30:00Z", "Sounds good."))
    assert _auto_merge(monkeypatch, records=False)[0] == 0
    assert len(_started(launched, "undone")) == 1 and cc.scored_prs()[URL]["outcome"]["disposition"] == "auto-sent"


def test_a_pr_left_for_him_says_how_it_differs_from_the_rule_recommended(monkeypatch, capsys, record, session):
    session()
    monkeypatch.setattr(cc, "wait_for_score", lambda url, real=cc.wait_for_score: {**real(url), "attributes": {"difference": "it drops -x"}})
    assert _auto_merge(monkeypatch, body="B, wider")[0] == cc.WAITS
    assert capsys.readouterr().out.endswith("\nDIFFERS FROM THE RULE RECOMMENDED: it drops -x\n")


def test_a_ship_that_stops_before_the_merge_is_not_tried_again(monkeypatch, capsys, record, session):
    session()
    assert _auto_merge(monkeypatch, ship_exit=1, merges=False)[0] == cc.WAITS
    assert "stopped before the merge" in capsys.readouterr().out
    assert cc.cmd_auto_merge(["--pr", "1"]) == cc.WAITS
    assert "may have gone out" in capsys.readouterr().out


@pytest.mark.parametrize("change, reason", [
    ({"body": "B, wider"}, "not what was scored"),
    ({"diff": DIFF + "+z\n"}, "not what was scored"),
    ({"diff": ""}, "not what was scored"),
    ({"comments": [{"author": {"login": "russ"}, "createdAt": BEFORE_LATER}]}, "spoken since"),
    ({"state": "MERGED"}, "already merged"),
    ({"mergeable": "CONFLICTING"}, "conflicts"),
    ({"checks": "1 failing"}, "checks did not pass"),
    ({"baseRefName": "some-refactor"}, "stacked"),
])
def test_what_the_pr_shows_holds_it(monkeypatch, capsys, record, session, change, reason):
    session()
    assert _auto_merge(monkeypatch, **change) == (cc.WAITS, [])
    assert reason in capsys.readouterr().out
    assert not cc.scored_prs()[URL]["unsettled"]


@pytest.mark.parametrize("went_ahead, waits", [(True, True), (False, False)])
def test_a_rule_built_before_he_answered_waits_on_any_record(monkeypatch, capsys, record, session, went_ahead, waits):
    session()
    sc._append_event({"event": "scored", "ts": "2026-12-01T14:00:00+00:00", "draft_id": "r-1", "session_id": "s-1",
                      "branch": "b", "attributes": {}, "recommendation": "x", "went_ahead": went_ahead}, sc.log_path(sc.DECISION))
    exit_code, shipped = _auto_merge(monkeypatch)
    assert (exit_code == cc.WAITS, not shipped) == (waits, waits)
    assert ("before Russell answered" in capsys.readouterr().out) == waits


@pytest.mark.parametrize("name, line", [("transcript_approvable.json", "+y"), ("transcript_approval.py", "+y"),
                                        ("config.py", '+    "transcript_approval_general": "on",')])
def test_a_pr_that_edits_what_runs_on_his_word_waits(monkeypatch, capsys, record, session, name, line):
    session()
    path = f"{AREA}/safe_compounds/{name}"
    diff = f"diff --git a/{path} b/{path}\n{line}\n"
    assert _auto_merge(monkeypatch, diff=diff, scored=diff) == (cc.WAITS, [])
    assert "Russell's word" in capsys.readouterr().out


@pytest.mark.parametrize("at", [BEFORE_LATER, "2026-12-01T15:30:00Z"])  # after it opened; after his answer was read
def test_what_he_said_in_the_session_holds_it(monkeypatch, capsys, record, session, at):
    session((at, "Hold on"))
    assert _auto_merge(monkeypatch) == (cc.WAITS, [])
    assert "spoken since" in capsys.readouterr().out


def test_a_session_nobody_can_read_holds_it(monkeypatch, capsys, record, session):
    assert _auto_merge(monkeypatch) == (cc.WAITS, [])
    assert "transcript is gone" in capsys.readouterr().out


@pytest.mark.parametrize("merged, words, disposition", [
    ("2026-12-01T18:02:00Z", (), "auto-sent"),
    ("2026-12-01T20:00:00Z", (), "merged-as-is"),  # he merged it himself, after the run died
    ("2026-12-01T18:02:00Z", (("2026-12-01T18:01:00Z", "ship it"),), "merged-as-is"),
    ("2026-12-01T18:02:00Z", ((BEFORE_LATER, "Rename the flag"),), "changed"),
])
def test_a_merge_whose_run_died_is_without_him_when_it_followed_at_once(monkeypatch, session, merged, words, disposition):
    url = _rule_pr(900)
    sc._append_event({"event": "release", "draft_id": "c-900", "ts": "2026-12-01T18:00:00+00:00"}, cc.log_path())
    session(*words)
    _view(monkeypatch, commits=[LATER], mergedAt=merged)
    _judge(monkeypatch, *YES)
    assert cc.record_outcome(url)[1]["disposition"] == disposition


@pytest.mark.parametrize("state, refused, code, said", [
    ("MERGED", False, 0, "reverts it is https://github.com/Owner/Repo/pull/2"),
    ("CLOSED", False, 0, "nothing to revert"),
    ("MERGED", True, 1, "still merged - conflict"),
])
def test_an_undo_is_a_miss_whether_or_not_a_revert_opens(monkeypatch, capsys, launched, state, refused, code, said):
    url = _rule_pr(900, "auto-sent" if state == "MERGED" else None)

    def gh(args):
        if args[1] == "view":
            return json.dumps({"state": state})
        if refused:
            raise cc.subprocess.CalledProcessError(1, "gh", stderr="conflict")
        return "https://github.com/Owner/Repo/pull/2\n"

    monkeypatch.setattr(cc, "_gh", gh)
    assert cc.cmd_undo(["--url", url]) == code
    assert said in capsys.readouterr().out
    assert scm.target(cc.scored_prs()[url]["outcome"]) == 0 and [args[0] for args in launched] == ["learn"]


def test_a_scorer_is_running_done_or_failed(monkeypatch):
    monkeypatch.setattr(cc, "SCORE_TIMEOUT", 0)
    with pytest.raises(RuntimeError, match="no score yet"):
        cc.wait_for_score(URL)
    cc._log_failure(URL, "gh down")
    with pytest.raises(RuntimeError, match="scorer failed"):
        cc.wait_for_score(URL)
    assert cc.wait_for_score(_rule_pr(900))["draft_id"] == "c-900"


def test_a_clean_merge_of_the_base_leaves_a_pr_s_hash_and_any_other_change_moves_it():
    def sha(diff):
        return cc.pr_sha(PR, diff)

    text = "diff --git a/x b/x\nindex 1..2 100644\n@@ -1 +1 @@\n a\n-b\n+c\n"
    assert sha(text) == sha(text.replace("1..2", "3..4").replace("@@ -1 +1 @@", "@@ -9 +9 @@"))
    assert sha(text) != sha(text.replace("+c", "+d")) and sha("") is None
    binary = "diff --git a/x b/x\nindex 1..2 100644\nBinary files a/x and b/x differ\n"
    assert sha(binary) != sha(binary.replace("1..2", "1..3"))
