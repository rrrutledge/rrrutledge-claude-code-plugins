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

Every scored PR gets one `outcome` event once it merges or closes, keyed by its `url` and its
scored row's `draft_id`, with one of four dispositions:
- `merged-as-is`: merged with no change asked;
- `changed`: merged after he asked for any change, however small;
- `closed-for-content`: closed because the change itself was wrong or unwanted;
- `closed-other`: closed for some other reason, which keeps it out of the fit.
A commit that merges the base branch into the PR's branch (as `ship.py` does to a branch that is
behind) is never a change. The outcome is settled in this order, and the `signal` field names
the step that decided it:
1. `review-miss`: the branch's review log (`~/.claude/review-log/`, kept by git-workflow's
   `review_miss.py`) holds a `miss` entry for this PR's url logged before it merged or closed - a
   change asked, or a close for its content.
2. `head-unchanged`: merged with no later commit.
3. `no-message`: Russell sent no message between the PR's open and its last later commit
   (merged) or its close (closed). His messages come from the session that opened the PR and from
   every other local transcript written since then that names the PR's url, since he often gives
   feedback in a later session.
4. `judge`: one Haiku call reads the PR title, the later commits, and his messages, and answers
   whether he asked for any change (merged) or closed it for its content (closed); `evidence`
   carries the words it rests on.
A PR that is still open, whose opening session's transcript isn't on this machine when step 3 or 4
needs it, or whose judge call failed, stays unsettled for a later run. `ship.py` settles a PR right
after merging it (`source: ship`); `send_confidence.py sweep`, which the weekly report runs, settles
every other PR scored on the machine it runs on (`source: sweep`), since the review log and the
transcripts are local.

The log is its own append-only JSONL file per machine, `code-log-<host>.jsonl`, in the
send-confidence folder, so the message readers' `log-*.jsonl` pattern never picks up a PR. The
log helpers, the judge call, the transcript reading, the detached launch, and the job claim are
send-confidence's own (`send_confidence.py`).

CLI:
    python code_confidence.py auto-score <job.json>   (launched by the review gate, not by hand)
    python code_confidence.py outcome --url <PR url>   (ship.py runs it)
"""

import datetime
import glob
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
HOME = os.path.expanduser("~")
PROJECTS_DIR = os.path.join(HOME, ".claude", "projects")
REVIEW_LOG_DIR = os.path.join(HOME, ".claude", "review-log")
MERGED_AS_IS, CHANGED, CLOSED_FOR_CONTENT, CLOSED_OTHER = (
    "merged-as-is", "changed", "closed-for-content", "closed-other")
# Each message is cut to its opening, so a long paste in an unrelated session that names the PR
# can't crowd his feedback out of the judge's window.
MESSAGE_CHAR_CAP = 1000
MESSAGES_CHAR_CAP = 40000

OUTCOME_SYSTEM = """You read Russell's chat messages from the Claude Code sessions around one pull \
request, in time order, and answer one yes-or-no question about them. A message marked \
[other session] comes from a session that named the pull request but may be about other work.

{question}

Respond with ONLY this JSON, no other text:
{{"yes": true|false, "evidence": "a short quote of his words the answer rests on, at most 30 \
words, or empty"}}"""

MERGED_QUESTION = """The pull request was merged, and the session pushed the listed commits after \
it opened. Did any message ask for a change to this pull request, however small: a fix, a rename, \
a wording tweak, a different approach, something added or removed? A question, an approval, \
"ship it", or a request about other work is not a change to this pull request."""

CLOSED_QUESTION = """The pull request was closed without merging. Was it closed for its content: \
the change was wrong, unwanted, or he wanted it done a different way? Answer no when something \
unrelated to its quality replaced it, or the need went away."""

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
               and (pr["outcome"] or {}).get("disposition") == MERGED_AS_IS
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

def review_miss_logged(url, branch, until):
    """Whether the branch's review log holds a `miss` entry for this PR logged by `until`, its
    merge or close. The path is `review_miss.py`'s own `log_path`."""
    slug = "/".join(url.split("/")[3:5])
    path = os.path.join(REVIEW_LOG_DIR, re.sub(r"[^A-Za-z0-9._-]", "_", f"{slug}__{branch}") + ".jsonl")
    try:
        with open(path, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return False
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if (isinstance(entry, dict) and entry.get("kind") == "miss" and entry.get("url") == url
                and (sc._parse_ts(entry.get("at")) or until) <= until):
            return True
    return False


def later_commits(commits, head, opened, base):
    """The PR's commits after the scored head or made after the PR opened (the scorer reads the
    head a moment after the open), leaving out merges of the base branch."""
    oids = [c.get("oid") for c in commits]
    first = oids.index(head) + 1 if head in oids else len(commits)
    after = [c for i, c in enumerate(commits)
             if i >= first or (sc._parse_ts(c.get("committedDate")) or opened) > opened]
    base_merge = re.compile(rf"^Merge (?:remote-tracking )?branch '(?:origin/)?{re.escape(base or 'main')}'")
    return [c for c in after if not base_merge.match(c.get("messageHeadline") or "")]


def opening_transcript(session_id):
    found = glob.glob(os.path.join(PROJECTS_DIR, "*", f"{session_id}.jsonl")) if session_id else []
    return found[0] if found else None


def other_transcripts(own, url, opened):
    """Every other local transcript written since the PR opened that names its url."""
    mention = re.compile(re.escape(url.encode("utf-8")) + rb"(?!\d)")
    paths = []
    for path in glob.glob(os.path.join(PROJECTS_DIR, "*", "*.jsonl")):
        if path == own:
            continue
        try:
            if os.path.getmtime(path) < opened.timestamp():
                continue
            with open(path, "rb") as fh:
                if any(mention.search(line) for line in fh):
                    paths.append(path)
        except OSError:
            continue
    return paths


def russell_messages(own, others, start, end):
    """[(time, text, from another session)] of every human message in the opening transcript
    `own` and the `others` after `start` and up to `end` (no bound when None), in time order; a
    message a resumed transcript repeats counts once."""
    found = {}
    for path, other in ([(own, False)] if own else []) + [(p, True) for p in others]:
        for raw in sc._transcript_lines(path, None):
            try:
                e = json.loads(raw.decode("utf-8", errors="replace"))
            except ValueError:
                continue
            if e.get("type") != "user" or e.get("isMeta") or e.get("isSidechain") or e.get("isCompactSummary"):
                continue
            content = (e.get("message") or {}).get("content")
            if isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "tool_result"
                                                 for b in content):
                continue
            text = sc._TAG_BLOCK.sub("", sc._block_text(content)).strip()
            ts = sc._parse_ts(e.get("timestamp"))
            if (not text or text.startswith("[Request interrupted") or not ts or ts <= start
                    or (end is not None and ts > end)):
                continue
            found.setdefault((ts, text[:MESSAGE_CHAR_CAP]), other)
    return sorted((ts, text, other) for (ts, text), other in found.items())


def judge_outcome(pr, merged, later, messages):
    """One Haiku call: did Russell ask for a change (merged) or close it for its content
    (closed)? Returns (yes, evidence, error)."""
    system = OUTCOME_SYSTEM.format(question=MERGED_QUESTION if merged else CLOSED_QUESTION)
    text = "\n\n".join(f"[{ts.isoformat()}]{' [other session]' if other else ''} {m}"
                       for ts, m, other in messages)[-MESSAGES_CHAR_CAP:]
    user = json.dumps({"pr_title": pr.get("title") or "",
                       "later_commits": [c.get("messageHeadline") or "" for c in later],
                       "messages": text})
    parsed, error = sc._call_model(system, user, sc._anthropic_api_key(), 1024)
    if error:
        return None, None, error
    if not isinstance(parsed.get("yes"), bool):
        return None, None, "judge response missing expected fields"
    return parsed["yes"], str(parsed.get("evidence") or "")[:500] or None, None


def settle(url, *, source, dry_run=False, events=None):
    """Settle one PR's outcome by the steps in the module docstring and append it unless
    `dry_run`, which also skips the judge call. Returns (status, event): status is `recorded`, or
    why nothing was - `unscored`, `settled` (an outcome exists; the event is that one), `open`,
    `no-transcript`, `judge-failed`, or, in a dry run, `would-record` or `would-judge`."""
    found = scored_prs(events).get(url)
    if not found:
        return "unscored", None
    scored = found["scored"]
    if found["outcome"]:
        return "settled", found["outcome"]
    pr = json.loads(_gh(["pr", "view", url, "--json", "state,title,commits,createdAt,closedAt"]))
    merged = pr.get("state") == "MERGED"
    if not merged and pr.get("state") != "CLOSED":
        return "open", None
    opened, closed = sc._parse_ts(pr["createdAt"]), sc._parse_ts(pr["closedAt"])
    later = later_commits(pr.get("commits") or [], scored.get("head"), opened, scored.get("base"))
    evidence = None
    if review_miss_logged(url, scored["branch"], closed):
        disposition, signal = (CHANGED if merged else CLOSED_FOR_CONTENT), "review-miss"
    elif merged and not later:
        disposition, signal = MERGED_AS_IS, "head-unchanged"
    else:
        own = opening_transcript(scored.get("session_id"))
        if scored.get("session_id") and not own:
            return "no-transcript", None
        times = [t for t in (sc._parse_ts(c.get("committedDate")) for c in later) if t]
        end = (max(times) if times else None) if merged else closed
        messages = russell_messages(own, other_transcripts(own, url, opened), opened, end)
        if not messages:
            disposition, signal = (MERGED_AS_IS if merged else CLOSED_OTHER), "no-message"
        elif dry_run:
            return "would-judge", None
        else:
            yes, evidence, error = judge_outcome(pr, merged, later, messages)
            if error:
                return "judge-failed", None
            disposition = ((CHANGED if yes else MERGED_AS_IS) if merged
                           else (CLOSED_FOR_CONTENT if yes else CLOSED_OTHER))
            signal = "judge"
    event = {"event": "outcome", "v": 1, "ts": _now().isoformat(), "machine": socket.gethostname(),
             "message_type": CODE, "draft_id": scored.get("draft_id"), "url": url,
             "disposition": disposition, "signal": signal, "evidence": evidence,
             "later_commits": len(later), "source": source}
    if dry_run:
        return "would-record", event
    sc._append_event(event, log_path())
    return "recorded", event


def sweep(*, dry_run=False):
    """Settle every PR scored on this machine with no outcome, since its review log and
    transcripts are this machine's. Returns {status: [url]} for each status `settle` gave, plus
    "errors": {url: error} for a PR it couldn't read."""
    out = {"errors": {}}
    events = load_events()
    for url, pr in scored_prs(events).items():
        if pr["outcome"] or pr["scored"].get("machine") != socket.gethostname():
            continue
        try:
            status, _ = settle(url, source="sweep", dry_run=dry_run, events=events)
        except Exception as e:
            out["errors"][url] = f"{type(e).__name__}: {e}"[:300]
            continue
        out.setdefault(status, []).append(url)
    return out


def cmd_outcome(argv):
    url = sc._flag_value(argv, "--url")
    if not url:
        print("outcome: --url is required", file=sys.stderr)
        return 2
    try:
        status, event = settle(url, source="ship")
    except Exception as e:
        print(f"outcome: not recorded - {type(e).__name__}: {e}")
        return 1
    if status in ("recorded", "settled"):
        print(f"outcome: {event['disposition']} ({event['signal']})")
    else:
        print(f"outcome: not recorded - {status}")
    return 0


def main():
    argv = sys.argv[1:]
    if len(argv) == 2 and argv[0] == "auto-score":
        return cmd_auto_score(argv[1])
    if argv[:1] == ["outcome"]:
        return cmd_outcome(argv[1:])
    print(__doc__.split("CLI:")[1].rstrip(), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
