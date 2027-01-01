"""Tests for the regular-process labels and track records (processes.py)."""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import processes  # noqa: E402
import send_confidence as sc  # noqa: E402
import send_confidence_model as scm  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated_env(tmp_path, monkeypatch):
    monkeypatch.setenv("SEND_CONFIDENCE_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("SEND_CONFIDENCE_JUDGE", "off")
    monkeypatch.setattr(sc, "_anthropic_api_key", lambda: "key")
    monkeypatch.setattr(sc, "session_transcripts", lambda session_id="*": [])


class Log:
    """Writes drafts to the log in order, each a minute after the last."""

    def __init__(self):
        self.n = 0

    def add(self, disposition="sent-as-is", process=None, words=20, session=None, recipient=None, feedback=None,
            stage_kind="draft", sha256=None, **attributes):
        self.n += 1
        draft_id, ts = f"d-{self.n}", f"2026-10-01T{self.n // 60:02}:{self.n % 60:02}:00+00:00"
        os.makedirs(sc.drafts_dir(), exist_ok=True)
        with open(os.path.join(sc.drafts_dir(), f"{draft_id}.txt"), "w", encoding="utf-8") as fh:
            fh.write(f"Could you introduce me to person {self.n}?")
        attributes = {"word_count": words, "placeholder": False, "approval": 0, **attributes}
        if process:
            attributes.update(process=process, process_list=processes.LIST_SHA)
        sc._append_event({"event": "scored", "draft_id": draft_id, "ts": ts, "sha256": sha256 or draft_id, "channel": "gmail",
                          "session_id": session or f"s-{self.n}", "recipient": recipient or f"p{self.n}@example.org",
                          "thread_ref": None, "message_type": "words", "stage_kind": stage_kind,
                          "turns_before_draft": 0, "attributes": attributes})
        if disposition:
            sc._append_event({"event": "outcome", "draft_id": draft_id, "ts": ts, "disposition": disposition,
                              "edit_distance": {"sent-as-is": 0.0, "edited": 0.4}.get(disposition),
                              "material": disposition == "edited", "feedback": feedback})
        return draft_id


@pytest.fixture
def log():
    return Log()


def _record(name):
    return next(r for r in processes.records(sc.fold_drafts()) if r["name"] == name)


def _counted():
    return [r["draft_id"] for r in processes.counted(sc.fold_drafts())]


def _answer(monkeypatch, *replies):
    """Have the model give each reply in turn, the last one from then on; returns the requests it got."""
    queue, requests = list(replies), []
    monkeypatch.setattr(processes, "LABEL_WORKERS", 1)

    def call(system, user, *args, **kwargs):
        requests.append(json.loads(user))
        return queue.pop(0) if len(queue) > 1 else queue[0]

    monkeypatch.setattr(sc, "_call_model", call)
    return requests


def test_a_version_written_after_his_feedback_does_not_count(log):
    first = log.add("superseded", session="s", recipient="a@example.org", feedback=True)
    log.add("sent-as-is", session="s", recipient="a@example.org")
    other = log.add("sent-as-is", session="s", recipient="b@example.org")
    assert _counted() == [first, other]


def test_a_version_the_session_replaced_on_its_own_leaves_the_next_one_first(log):
    log.add("superseded", session="s", recipient="a@example.org", feedback=False)
    second = log.add("sent-as-is", session="s", recipient="a@example.org")
    assert _counted() == [second]


def test_a_rewrite_of_a_draft_he_turned_down_does_not_count(log):
    first = log.add("discarded", session="s", recipient="a@example.org")
    log.add("sent-as-is", session="s", recipient="a@example.org")
    assert _counted() == [first]


def test_a_rewrite_of_a_slot_draft_he_turned_down_does_not_count(log):
    log.add("unscored", session="s", recipient="a@example.org", placeholder=True)
    log.add("sent-as-is", session="s", recipient="a@example.org")
    assert _counted() == []


def test_a_new_message_after_the_rewrite_went_out_counts(log):
    first = log.add("superseded", session="s", recipient="a@example.org", feedback=True)
    log.add("sent-as-is", session="s", recipient="a@example.org")
    third = log.add("edited", session="s", recipient="a@example.org")
    assert _counted() == [first, third]


def test_a_new_message_after_one_he_edited_and_sent_counts(log):
    first = log.add("edited", session="s", recipient="a@example.org")
    second = log.add("sent-as-is", session="s", recipient="a@example.org")
    assert _counted() == [first, second]


def test_one_body_scored_twice_counts_once(log):
    first = log.add(sha256="same")
    log.add(sha256="same")
    assert _counted() == [first]


@pytest.mark.parametrize("what", [{"approval": 2}, {"approval": None}, {"stage_kind": "send"}, {"placeholder": True},
                                  {"disposition": None}])
def test_a_draft_that_is_no_evidence_for_an_unseen_send_does_not_count(log, what):
    log.add(**what)
    assert _counted() == []


def test_a_short_draft_counts_for_its_process_and_for_the_short_record(log):
    log.add(process="introductions", words=40)
    log.add("edited", process="introductions", words=41)
    log.add(process=processes.ONE_OFF, words=5)
    assert (_record("introductions")["kept"], _record("introductions")["missed"]) == (1, 1)
    assert (_record("introductions, short")["kept"], _record("introductions, short")["missed"]) == (1, 0)
    assert _record("one-off, short")["kept"] == 1


def test_a_record_counts_only_its_newest_drafts(log):
    for _ in range(3):
        log.add("edited", process="job search")
    for _ in range(processes.RECORD_WINDOW):
        log.add(process="job search")
    record = _record("job search")
    assert (record["kept"], record["missed"], record["ready"]) == (processes.RECORD_WINDOW, 0, True)


@pytest.mark.parametrize("kept,missed,ready", [(27, 0, False), (28, 0, True), (18, 2, False), (48, 2, False),
                                               (49, 1, True)])
def test_ready_takes_the_test_reactions_take(log, kept, missed, ready):
    for _ in range(missed):
        log.add("edited", process="hiring")
    for _ in range(kept):
        log.add(process="hiring")
    assert _record("hiring")["ready"] is ready


def test_an_empty_record_is_not_ready():
    record = _record("sponsorship")
    assert (record["kept"], record["missed"], record["support"], record["ready"]) == (0, 0, 0, False)


def test_a_label_is_logged_once_and_a_failed_one_is_tried_again(log, monkeypatch):
    log.add()
    log.add()
    requests = _answer(monkeypatch, (None, "model call failed"), ({"process": "introductions"}, None))
    assert processes.label_missing() == (1, ["model call failed"])
    assert processes.label_missing() == (1, [])
    assert processes.label_missing() == (0, [])
    assert len(requests) == 3
    assert _record("introductions")["kept"] == 2


@pytest.mark.parametrize("answer", ["gardening", ["hiring"]])
def test_a_process_outside_the_list_is_an_error(log, monkeypatch, answer):
    log.add()
    _answer(monkeypatch, ({"process": answer}, None))
    assert processes.label_missing() == (0, [f"unknown process {answer!r}"])


def test_a_call_that_raises_costs_only_its_own_label(log, monkeypatch):
    log.add()
    log.add()
    answers = iter([OSError("cut off"), ({"process": "hiring"}, None)])

    def call(*args, **kwargs):
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(processes, "LABEL_WORKERS", 1)
    monkeypatch.setattr(sc, "_call_model", call)
    assert processes.label_missing() == (1, ["OSError: cut off"])


def test_the_newest_label_wins_whichever_machine_logged_it(log):
    draft_id = log.add()
    for machine, ts, name in (("ABLE", "2026-12-02", "hiring"), ("ZED", "2026-12-01", "job search")):
        sc._append_event({"event": "measured", "draft_id": draft_id, "ts": f"{ts}T00:00:00+00:00",
                          "attributes": {"process": name, "process_list": processes.LIST_SHA}},
                         os.path.join(sc.data_dir(), f"log-{machine}.jsonl"))
    assert _record("hiring")["kept"] == 1 and _record("job search")["kept"] == 0


def test_a_changed_list_relabels_the_past(log, monkeypatch):
    log.add(process=processes.ONE_OFF)
    _answer(monkeypatch, ({"process": "hiring"}, None))
    assert processes.label_missing() == (0, [])
    monkeypatch.setattr(processes, "LIST_SHA", "another")
    assert _record("one-off")["kept"] == 0
    assert processes.label_missing() == (1, [])
    assert _record("hiring")["kept"] == 1 and _record("one-off")["kept"] == 0


def test_the_label_reads_what_was_asked_before_the_draft_and_nothing_after(log, tmp_path, monkeypatch):
    log.add(session="s")
    lines = [{"type": "user", "timestamp": ts, "message": {"content": text}}
             for ts, text in (("2026-10-01T00:00:30Z", "Ask for an introduction."),
                              ("2026-10-01T00:05:00Z", "Shorter, please."))]
    path = tmp_path / "s.jsonl"
    path.write_text("\n".join(map(json.dumps, lines)) + "\n", encoding="utf-8")
    monkeypatch.setattr(sc, "session_transcripts", lambda session_id="*": [str(path)])
    requests = _answer(monkeypatch, ({"process": "introductions"}, None))
    processes.label_missing()
    assert requests[0]["ask"] == "Ask for an introduction."


def test_the_sweep_labels_and_reports_a_failure(log, monkeypatch, capsys):
    log.add()
    _answer(monkeypatch, (None, "no API key"))
    assert sc.cmd_sweep(["--dry-run"]) == 0
    assert "process" not in capsys.readouterr().out
    assert sc.cmd_sweep([]) == 0
    assert "could not read the process of every draft (1 failed), retried next sweep: no API key" in capsys.readouterr().out


def test_the_sweep_still_reports_when_labeling_breaks(monkeypatch, capsys):
    def broken():
        raise PermissionError("log locked")

    monkeypatch.setattr(processes, "label_missing", broken)
    assert sc.cmd_sweep([]) == 0
    out = capsys.readouterr().out
    assert "outcome sweep" in out and "PermissionError: log locked" in out


def test_a_draft_of_a_ready_process_still_waits_for_russell(log):
    for _ in range(processes.RECORD_WINDOW):
        draft_id = log.add(process="introductions")
    assert _record("introductions")["ready"]
    scored = sc.fold_drafts()[draft_id]["scored"]
    assert scm.record_name(scored["attributes"]) is None
    assert sc.why_not(scored)
