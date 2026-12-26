#!/usr/bin/env python3
"""Send-confidence for code - scores a pull request as a code draft: how likely it is to draw a
change request from Russell before he merges it.

A PR is send-confidence's code draft: the code counterpart of a staged message.
After a `gh pr create` succeeds, the review gate's PostToolUse side (`hooks/verify_gate.py
post`) calls `record_pr_open` with the URL the command printed, when it printed exactly one. That appends a `staged` event
and, when the PR has no `scored` row yet, launches a detached `auto-score` process, so the
session goes on at once. The scorer reads the PR from GitHub (`gh pr view`, `gh pr diff`), so it
needs no local checkout, and the ask and the turn count from the session transcript; then it
runs the judge and appends the `scored` event. Scoring is fail-open: nothing here ever blocks a
PR. A scorer that fails appends a `score-failed` event naming the error.

The scored event's `attributes` hold the raw inputs a model fit reads:
- judged, three readings each from a cold judge that reads `code-aspects.md` whole: content
  latitude and stakes, plus the kind from that file's Kind list with how many readings agreed;
- exact, from plain code: the turn count, lines added and deleted, files changed, the share of
  changed lines in Markdown files, whether a test file changed, the areas touched (each
  `plugins/<name>`, else the top-level folder), and familiarity: how many earlier PRs in the
  same repo touched one of those areas and merged with no change asked.
Its `model` block is null until a code model ships.

`ship.py` records each scored PR's `outcome` event right after merging it, keyed by its `url` and
its scored row's `draft_id`: `merged-as-is` or `changed`, or `auto-sent` for one that merged without
Russell (`merged_on_clearance`). `undo` turns any of them into `discarded`, a miss.
`settle_cleared`, run by the drainer's digest, records the outcome of a cleared PR whose ship run died after
the merge. Only a change Russell asked for makes a PR
`changed`. `later_commits` counts the commits after the scored head or made after the PR opened (the
scorer reads the head a moment after the open), leaving out merges of the base branch, which
sessions and `ship.py` make to a branch that is behind. `asked_commits` counts those made after Russell
first spoke once the PR was open: the earliest message he typed in the session that opened it, or
answer he gave to one of its question dialogs, or comment or review he left on it. A commit whose
message quotes him on a `Russell asked:` line counts too, which is how a change he asked for in
another session is seen. One or more makes it `changed`. What he said isn't judged, so a
question that a commit follows counts as asking. A PR closed unmerged gets an outcome
only when Russell dropped it and `undo` recorded that, and a PR with later commits whose session transcript
is gone gets none. A PR with no outcome stays out of the fit.

The log is its own append-only JSONL file per machine, `code-log-<host>.jsonl`, in the
send-confidence folder, so the message readers' `log-*.jsonl` pattern never picks up a PR. The
log helpers, the judge call, the transcript reading, the detached launch, and the job claim are
send-confidence's own (`send_confidence.py`).

CLI:
    python code_confidence.py auto-score <job.json>   (launched by the review gate, not by hand)
    python code_confidence.py outcome --url <PR url>   (ship.py runs it)
    python code_confidence.py undo --url <PR url>   (records that Russell took back or dropped a PR, and
                                                     opens the PR that reverts a merged one)
"""

import datetime
import hashlib
import json
import os
import re
import socket
import subprocess
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
import send_confidence as sc  # noqa: E402

ASPECTS_PATH = os.path.join(SCRIPT_DIR, "code-aspects.md")
CODE = "code"
CODE_KINDS = ("fix", "feature", "rule-lesson", "prose", "config")
PR_URL_RE = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+")
MERGED_AS_IS, CHANGED = "merged-as-is", "changed"
# The message log's own names for a send that went out without Russell, and one he took back.
AUTO_SENT, DISCARDED = "auto-sent", "discarded"
MERGE_WINDOW = datetime.timedelta(minutes=10)
# A commit message line carrying what Russell said, in another session, to ask for the commit.
ASKED_RE = re.compile(r'^Russell asked: "(.*?)"[ \t\r]*$', re.M | re.S)

JUDGE_SYSTEM = """You are estimating, for Russell's ship-confidence system, how likely it is \
that he will ask for a change to a pull request before merging it. You rate the situation the \
change is in.

The aspects of uncertainty, with their rating scales:

{aspects}

Rate Content latitude and Stakes on their 1-5 scales and label the change's Kind. The files \
list names the changed files, including any the diff was cut before reaching.

Respond with ONLY this JSON, no other text:
{{"content_latitude": {{"rating": 1-5, "rationale": "..."}}, "stakes": {{"rating": 1-5, \
"rationale": "..."}}, "kind": "{kinds}"}}"""


# --- the log ---

def log_path():
    return os.path.join(sc.data_dir(), f"code-log-{socket.gethostname()}.jsonl")


def pending_dir():
    return os.path.join(sc.data_dir(), "code-pending")


def load_events():
    return sc.load_events("code-log-*.jsonl")


def has_scored(url):
    return any(e.get("event") == "scored" and e.get("url") == url for e in load_events())


def scored_prs(events=None):
    """{url: {"scored", "outcome"}}: each PR's first scored row with its newest outcome, by
    send-confidence's own fold."""
    prs = {}
    for d in sc.fold_drafts(events if events is not None else load_events()).values():
        if d["scored"]:  # an outcome whose scored row hasn't synced yet folds with none
            prs.setdefault(d["scored"]["url"], d)
    return prs


def repo_of(url):
    return url.rsplit("/pull/", 1)[0]


def familiarity(url, areas, events=None):
    """How many other PRs in this PR's repo touched one of `areas` and merged as-is."""
    return sum(1 for other, pr in scored_prs(events).items()
               if other != url and repo_of(other) == repo_of(url)
               and (pr["outcome"] or {}).get("disposition") in (MERGED_AS_IS, AUTO_SENT)
               and set(areas) & set((pr["scored"].get("attributes") or {}).get("areas") or []))


def prs_from_output(text):
    """Every distinct PR URL in a command's output, in order."""
    return list(dict.fromkeys(PR_URL_RE.findall(text or "")))


# --- the PR ---

def _gh(args):
    return subprocess.run(["gh", *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", check=True).stdout


def area(path):
    """The part of the repo a path belongs to: `plugins/<name>` for a plugin, else its top-level
    folder, or `(root)` for a file at the top."""
    parts = path.replace("\\", "/").split("/")
    if parts[0] == "plugins" and len(parts) > 2:
        return "/".join(parts[:2])
    return parts[0] if len(parts) > 1 else "(root)"


def is_test_path(path):
    parts = path.replace("\\", "/").split("/")
    name = parts[-1]
    return bool({"tests", "test", "__tests__"} & set(parts[:-1])) or name.startswith("test_") or (
        name.rsplit(".", 1)[0].endswith("_test")) or bool(re.search(r"\.(test|spec)\.", name))


def diff_stats(files):
    """The exact size attributes from `gh pr view --json files`: one {path, additions,
    deletions} per changed file. Markdown is the prose the review gate gates."""
    added = sum(f.get("additions") or 0 for f in files)
    deleted = sum(f.get("deletions") or 0 for f in files)
    prose = sum((f.get("additions") or 0) + (f.get("deletions") or 0)
                for f in files if f["path"].lower().endswith(".md"))
    total = added + deleted
    return {
        "lines_added": added, "lines_deleted": deleted, "files_changed": len(files),
        "prose_share": round(prose / total, 4) if total else None,
        "tests_changed": any(is_test_path(f["path"]) for f in files),
        "areas": sorted({area(f["path"]) for f in files}),
    }


# --- the judge ---

def run_judge(ctx, diff, aspects, api_key):
    """One judge reading of content latitude, stakes, and kind. Returns (reading, error)."""
    user = json.dumps({"ask": ctx.get("ask") or "", "pr_title": ctx.get("title") or "",
                       "files": ctx.get("files") or [], "diff": diff[:sc.DIFF_CHAR_CAP]})
    system = JUDGE_SYSTEM.format(aspects=aspects or "", kinds="|".join(CODE_KINDS))
    parsed, error = sc._call_model(system, user, api_key, 1024, temperature=sc.JUDGE_TEMPERATURE)
    if error:
        return None, error
    if not all(sc._rating(parsed, k) for k in ("content_latitude", "stakes")):
        return None, "judge response missing expected fields"
    kind = str(parsed.get("kind") or "").strip().lower()
    parsed["kind"] = kind if kind in CODE_KINDS else None
    return parsed, None


def measure_attributes(stats, ctx, readings):
    """Every attribute's raw value. A judged attribute keeps one value per reading, and is None
    when no reading succeeded; content latitude is also None with no ask to measure against."""
    grounded = bool(ctx.get("ask"))
    return {
        "content_latitude": [sc._rating(r, "content_latitude") for r in readings]
        if readings and grounded else None,
        "stakes": [sc._rating(r, "stakes") for r in readings] if readings else None,
        "kind": sc._kind_majority(readings) if readings else None,
        "turn_count": ctx.get("turns_before_draft"),
        **stats,
    }


# --- recording and scoring ---

def _now():
    return datetime.datetime.now().astimezone()


def _log_failure(url, error):
    sc._append_event({"event": "score-failed", "v": 1, "ts": _now().isoformat(),
                      "machine": socket.gethostname(), "url": url, "error": error[:500]}, log_path())


def record_pr_open(meta):
    """The review gate's call for every PR that opened. `meta` carries url, session_id,
    session_kind, transcript_path, and transcript_bytes (the transcript's size when the PR
    opened, so the scorer reads nothing Russell said after). Appends a `staged` event and
    launches the detached scorer, which skips a PR already scored; a live job for the same PR
    launches nothing. Returns the job path
    when a scorer launched, else None. A launch that fails frees the job and logs the failure.
    `SEND_CONFIDENCE_SPAWN=off` stages without launching, for tests."""
    sc._append_event({"event": "staged", "v": 1, "ts": _now().isoformat(),
                      "machine": socket.gethostname(), "message_type": CODE,
                      **{k: meta.get(k) for k in ("url", "session_id", "session_kind")}},
                     log_path())
    if os.environ.get("SEND_CONFIDENCE_SPAWN") == "off":
        return None
    key = hashlib.sha256(meta["url"].encode("utf-8")).hexdigest()
    path = os.path.join(pending_dir(), f"{key}.json")
    if not sc._claim_job(path, meta):
        return None
    try:
        sc._spawn_detached([sys.executable, os.path.abspath(__file__), "auto-score", path])
    except Exception as e:
        os.remove(path)
        _log_failure(meta["url"], f"launch failed: {type(e).__name__}: {e}")
        return None
    return path


def score_and_log(meta, pr, diff, ctx, errors=()):
    """Judge and measure one PR, append its scored event, and return its id. `pr` is the
    `gh pr view` JSON; its totals count every file, while `gh` lists at most the first 100, so
    the areas, tests, and prose share read from the listed ones and `files_listed` says how many.
    `errors` carries any earlier step's failure into the row."""
    files = [{"path": f["path"], "additions": f.get("additions"), "deletions": f.get("deletions")}
             for f in pr.get("files") or []]
    ctx = {**ctx, "title": pr.get("title"), "files": files}
    aspects, aspects_sha = sc._load_aspects(ASPECTS_PATH)
    readings, judge_errors = sc.run_judges(ctx, diff, aspects, sc._anthropic_api_key(), judge=run_judge)
    errors = [*errors, *judge_errors]
    stats = diff_stats(files)
    stats.update({"lines_added": pr["additions"], "lines_deleted": pr["deletions"],
                  "files_changed": pr["changedFiles"], "files_listed": len(files),
                  "familiarity": familiarity(meta["url"], stats["areas"])})
    attributes = measure_attributes(stats, ctx, readings)
    ts = _now()
    draft_id = f"c-{(pr.get('headRefOid') or '')[:12]}-{ts.strftime('%Y%m%d%H%M%S')}"
    sc._append_event({
        "event": "scored", "v": 1, "draft_id": draft_id, "ts": ts.isoformat(),
        "machine": socket.gethostname(), "message_type": CODE,
        **{k: meta.get(k) for k in ("url", "session_id")},
        "branch": pr.get("headRefName"), "base": pr.get("baseRefName"), "head": pr.get("headRefOid"),
        "session_kind": ctx.get("session_kind") or meta.get("session_kind"),
        "turns_before_draft": ctx.get("turns_before_draft"),
        "aspects_sha": aspects_sha, "judge_model": sc.JUDGE_MODEL,
        "attributes": attributes, "model": None, "errors": errors,
    }, log_path())
    return draft_id


def cmd_auto_score(job_path):
    """The detached scorer: read the PR and the transcript, score unless a row for this PR
    landed meanwhile, then remove the job. A failure appends a `score-failed` event. Always
    exits 0 - nobody is waiting on it."""
    meta = {}
    try:
        with open(job_path, "r", encoding="utf-8") as fh:
            meta = json.load(fh)
        if not has_scored(meta["url"]):
            pr = json.loads(_gh(["pr", "view", meta["url"], "--json",
                                 "title,headRefName,headRefOid,baseRefName,files,"
                                 "additions,deletions,changedFiles"]))
            errors = []
            try:
                diff = _gh(["pr", "diff", meta["url"]])
            except Exception as e:
                diff = ""
                errors.append(f"diff unavailable: {type(e).__name__}: {e}"[:500])
            try:
                found = sc.transcript_context(meta.get("transcript_path"), meta.get("transcript_bytes"))
            except Exception:
                found = {}
            ctx = {"ask": found.get("ask"), "turns_before_draft": found.get("turns_before_draft"),
                   "session_kind": found.get("session_kind")}
            score_and_log(meta, pr, diff, ctx, errors)
    except Exception as e:
        try:
            _log_failure(meta.get("url"), f"{type(e).__name__}: {e}")
        except Exception:
            pass
    finally:
        try:
            os.remove(job_path)
        except OSError:
            pass
    return 0


# --- the outcome ---

def later_commits(commits, head, opened, base):
    """The PR's later commits, as the module docstring defines them."""
    oids = [c.get("oid") for c in commits]
    first = oids.index(head) + 1 if head in oids else len(commits)
    after = [c for i, c in enumerate(commits)
             if i >= first or (sc._parse_ts(c.get("committedDate")) or opened) > opened]
    base_merge = re.compile(
        rf"^Merge (?:remote-tracking )?(?:branch )?'?(?:origin/)?(?:main|{re.escape(base or 'main')})(?:$|[';:,]| into | after )")
    return [c for c in after if not base_merge.match(c.get("messageHeadline") or "")]


def spoke_in_session(session_id, opened):
    """When Russell typed or answered into the session after `opened`, or None when the session's
    transcript is gone."""
    paths = sc.session_transcripts(session_id)
    times = [at for path in paths for at, _text in sc.said_in_transcript(path, opened)]
    return times if paths else None


def spoke_on_pr(pr):
    """When Russell, who opened the PR, commented on it or reviewed it. An inline comment comes
    inside a review."""
    said = [(c, c.get("createdAt")) for c in pr.get("comments") or []]
    said += [(r, r.get("submittedAt")) for r in pr.get("reviews") or []]
    return [sc._parse_ts(at) for c, at in said
            if at and (c.get("author") or {}).get("login") == pr["author"]["login"]]


def read_outcome(scored):
    """The PR's outcome as GitHub and its session's transcript show it now. Returns (status,
    fields): `merged` with the outcome event's own fields, else `not-merged` or `no-transcript`
    with None."""
    pr = json.loads(_gh(["pr", "view", scored["url"], "--json",
                         "state,commits,createdAt,author,comments,reviews"]))
    if pr.get("state") != "MERGED":
        return "not-merged", None
    opened = sc._parse_ts(pr["createdAt"])
    later = later_commits(pr.get("commits") or [], scored.get("head"), opened, scored.get("base"))
    asked = []
    if later:
        in_session = spoke_in_session(scored.get("session_id"), opened)
        if in_session is None:
            return "no-transcript", None
        spoke = min(in_session + spoke_on_pr(pr), default=None)
        asked = [c for c in later if (spoke and sc._parse_ts(c["committedDate"]) > spoke)
                 or ASKED_RE.search(c.get("messageBody") or "")]
    return "merged", {"disposition": CHANGED if asked else MERGED_AS_IS,
                      "later_commits": len(later), "asked_commits": len(asked)}


def _append_outcome(scored, **fields):
    event = {"event": "outcome", "v": 1, "ts": _now().isoformat(), "machine": socket.gethostname(),
             "message_type": CODE, "draft_id": scored.get("draft_id"), "url": scored["url"], **fields}
    sc._append_event(event, log_path())
    return event


def merged_on_clearance(url, events):
    """The outcome fields of a PR that merged on `rule_confidence.py`'s yes: at the commit it cleared, and
    within MERGE_WINDOW of the yes, since one left open after that is Russell's to merge. Else None."""
    cleared = [e for e in events if e.get("event") == "cleared" and e.get("url") == url]
    if not cleared:
        return None
    pr = json.loads(_gh(["pr", "view", url, "--json", "state,title,headRefOid,mergedAt"]))
    merged = sc._parse_ts(pr.get("mergedAt")) if pr["state"] == "MERGED" else None
    if merged and any(e["head"] == pr["headRefOid"] and abs(merged - sc._parse_ts(e["ts"])) <= MERGE_WINDOW
                      for e in cleared):
        return {"disposition": AUTO_SENT, "title": pr["title"]}
    return None


def record_outcome(url):
    """Append the merged PR's outcome. Returns (status, event): status is `recorded`, or why
    nothing was - `unscored`, `settled` (an outcome exists; the event is that one), or
    `read_outcome`'s own reason."""
    events = load_events()
    found = scored_prs(events).get(url)
    if not found:
        return "unscored", None
    if found["outcome"]:
        return "settled", found["outcome"]
    status, fields = "merged", merged_on_clearance(url, events)
    if not fields:
        status, fields = read_outcome(found["scored"])
    if not fields:
        return status, None
    return "recorded", _append_outcome(found["scored"], **fields)


def settle_cleared():
    """Record the outcome of each PR cleared to merge without Russell that has none, so one whose ship run
    died after the merge still reaches his digest. One that can't be read waits for the next call."""
    events = load_events()
    prs = scored_prs(events)
    for url in {e["url"] for e in events if e.get("event") == "cleared"}:
        if url in prs and not prs[url]["outcome"]:
            try:
                record_outcome(url)
            except Exception:
                continue


def cmd_undo(argv):
    found = scored_prs().get(sc._flag_value(argv, "--url"))
    if not found:
        print("undo: --url must name a scored PR", file=sys.stderr)
        return 2
    url = found["scored"]["url"]
    # His no is recorded first, so it counts even when the revert PR can't be opened.
    _append_outcome(found["scored"], disposition=DISCARDED)
    try:
        if json.loads(_gh(["pr", "view", url, "--json", "state"]))["state"] != "MERGED":
            print("undo: recorded; the PR never merged, so there is nothing to revert")
        else:
            print(f"undo: recorded; the PR that reverts it is {_gh(['pr', 'revert', url]).strip()}")
    except subprocess.CalledProcessError as e:
        print(f"undo: recorded, but no revert PR opened, so the change is still merged - {(e.stderr or '').strip()}")
        return 1
    return 0


def cmd_outcome(argv):
    url = sc._flag_value(argv, "--url")
    if not url:
        print("outcome: --url is required", file=sys.stderr)
        return 2
    try:
        status, event = record_outcome(url)
    except Exception as e:
        print(f"outcome: not recorded - {type(e).__name__}: {e}")
        return 1
    if status in ("recorded", "settled"):
        print(f"outcome: {event['disposition']}")
    else:
        print(f"outcome: not recorded - {status}")
    return 0


def main():
    argv = sys.argv[1:]
    if len(argv) == 2 and argv[0] == "auto-score":
        return cmd_auto_score(argv[1])
    if argv[:1] == ["outcome"]:
        return cmd_outcome(argv[1:])
    if argv[:1] == ["undo"]:
        return cmd_undo(argv[1:])
    print(__doc__.split("CLI:")[1].rstrip(), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
