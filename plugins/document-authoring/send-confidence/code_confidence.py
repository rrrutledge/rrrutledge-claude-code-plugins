#!/usr/bin/env python3
"""Ship confidence for code - estimates how likely a pull request is to draw a change request
from Russell before he merges it.

A PR is send-confidence's code draft: the code counterpart of a staged message.
After a `gh pr create` succeeds, the review gate's PostToolUse side (`hooks/verify_gate.py
post`) calls `record_pr_open` with the URL the command printed. That appends a `staged` event
and, when the PR has no `scored` row yet, launches a detached `auto-score` process, so the
session goes on at once. The scorer reads the PR from GitHub (`gh pr view`, `gh pr diff`), so it
needs no local checkout, and the ask and the turn count from the session transcript; then it
runs the judge and appends the `scored` event. Scoring is fail-open: nothing here ever blocks a
PR. A scorer that fails appends a `score-failed` event naming the error.

The scored event's `attributes` hold the raw inputs a model fit reads:
- judged, three readings each from a cold judge that reads `code-aspects.md` whole: content
  latitude and stakes, plus the kind (fix, feature, rule-lesson, prose, config) with how many
  readings agreed;
- exact, from plain code: the turn count, lines added and deleted, files changed, the share of
  changed lines in Markdown files, whether a test file changed, and the areas touched (each
  `plugins/<name>`, else the top-level folder).
Familiarity joins the attributes once PR outcomes are recorded, since it counts clean merges.
Its `model` block is null until a code model ships.

The log is its own append-only JSONL file per machine, `code-log-<host>.jsonl`, in the
send-confidence folder, so the message readers' `log-*.jsonl` pattern never picks up a PR. The
log helpers, the judge call, the transcript reading, the detached launch, and the job claim are
send-confidence's own (`send_confidence.py`).

CLI:
    python code_confidence.py auto-score <job.json>   (launched by the review gate, not by hand)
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
LOG_PATTERN = "code-log-*.jsonl"
CODE = "code"
CODE_KINDS = ("fix", "feature", "rule-lesson", "prose", "config")
PR_URL_RE = re.compile(r"https://github\.com/([\w.-]+)/([\w.-]+)/pull/(\d+)")

JUDGE_SYSTEM = """You are estimating, for Russell's ship-confidence system, how likely it is \
that he will ask for a change to a pull request before merging it. You rate the situation the \
change is in.

The aspects of uncertainty, with their rating scales:

{aspects}

Rate Content latitude and Stakes on their 1-5 scales and label the change's Kind. The files \
list names every changed file, including any the diff was cut before reaching.

Respond with ONLY this JSON, no other text:
{{"content_latitude": {{"rating": 1-5, "rationale": "..."}}, "stakes": {{"rating": 1-5, \
"rationale": "..."}}, "kind": "{kinds}"}}"""


# --- the log ---

def log_path():
    return os.path.join(sc.data_dir(), f"code-log-{socket.gethostname()}.jsonl")


def pending_dir():
    return os.path.join(sc.data_dir(), "code-pending")


def load_events():
    return sc.load_events(LOG_PATTERN)


def has_scored(url):
    return any(e.get("event") == "scored" and e.get("url") == url for e in load_events())


def pr_from_output(text):
    """(url, "owner/repo", number) for the first PR URL in `gh pr create`'s output, else None."""
    m = PR_URL_RE.search(text or "")
    if not m:
        return None
    return m.group(0), f"{m.group(1)}/{m.group(2)}".lower(), int(m.group(3))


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
    return "tests" in parts[:-1] or "test" in parts[:-1] or name.startswith("test_") or (
        name.rsplit(".", 1)[0].endswith("_test"))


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


def record_pr_open(meta):
    """The review gate's call for every PR that opened. `meta` carries url, repo, number,
    session_id, session_kind, and transcript_path. Appends a `staged` event and, when the PR has
    no scored row yet, launches the detached scorer. Returns the job path when a scorer
    launched, else None."""
    sc._append_event({"event": "staged", "v": 1, "ts": _now().isoformat(),
                      "machine": socket.gethostname(), "message_type": CODE,
                      **{k: meta.get(k) for k in ("url", "repo", "number", "session_id", "session_kind")}},
                     log_path())
    if has_scored(meta.get("url")):
        return None
    key = hashlib.sha256(meta["url"].encode("utf-8")).hexdigest()
    path = os.path.join(pending_dir(), f"{key}.json")
    if not sc._claim_job(path, meta):
        return None
    sc._spawn_detached([sys.executable, os.path.abspath(__file__), "auto-score", path])
    return path


def score_and_log(meta, pr, diff, ctx):
    """Judge and measure one PR, append its scored event, and return its id. `pr` is the
    `gh pr view` JSON."""
    files = [{"path": f["path"], "additions": f.get("additions"), "deletions": f.get("deletions")}
             for f in pr.get("files") or []]
    ctx = {**ctx, "title": pr.get("title"), "files": files}
    aspects, aspects_sha = sc._load_aspects(ASPECTS_PATH)
    readings, errors = sc.run_judges(ctx, diff, aspects, sc._anthropic_api_key(), judge=run_judge)
    attributes = measure_attributes(diff_stats(files), ctx, readings)
    ts = _now()
    draft_id = f"c-{(pr.get('headRefOid') or '')[:12]}-{ts.strftime('%Y%m%d%H%M%S')}"
    sc._append_event({
        "event": "scored", "v": 1, "draft_id": draft_id, "ts": ts.isoformat(),
        "machine": socket.gethostname(), "message_type": CODE,
        **{k: meta.get(k) for k in ("url", "repo", "number", "session_id")},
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
                                 "title,headRefName,headRefOid,baseRefName,files"]))
            diff = _gh(["pr", "diff", meta["url"]])
            try:
                found = sc.transcript_context(meta.get("transcript_path"))
            except Exception:
                found = {}
            ctx = {"ask": found.get("ask"), "turns_before_draft": found.get("turns_before_draft"),
                   "session_kind": found.get("session_kind")}
            score_and_log(meta, pr, diff, ctx)
    except Exception as e:
        try:
            sc._append_event({"event": "score-failed", "v": 1, "ts": _now().isoformat(),
                              "machine": socket.gethostname(), "url": meta.get("url"),
                              "error": f"{type(e).__name__}: {e}"[:500]}, log_path())
        except Exception:
            pass
    finally:
        try:
            os.remove(job_path)
        except OSError:
            pass
    return 0


def main():
    argv = sys.argv[1:]
    if len(argv) == 2 and argv[0] == "auto-score":
        return cmd_auto_score(argv[1])
    print(__doc__.split("CLI:")[1].rstrip(), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
