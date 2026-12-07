#!/usr/bin/env python3
"""Ship confidence for code - estimates how likely a pull request is to draw a change request
from Russell before he merges it.

A PR is send-confidence's second kind of artifact: the code counterpart of a staged message.
The stage gate (`hooks/verify_gate.py`) calls `record_pr_open` for every `gh pr create` it lets
through, with the repo, branch, base, and head commit the PR opens on. That appends a `staged`
event and, when the head commit has no `scored` row yet, launches a detached `auto-score`
process, so the PR opens at once. The scorer reads the diff from git, the ask and the turn count
from the session transcript, and familiarity from this log, then runs the judge and appends the
`scored` event. Scoring is fail-open: nothing here ever blocks a PR.

The scored event's `attributes` hold the raw inputs a model fit reads:
- judged, three readings each from a cold judge that reads `code-aspects.md` whole: content
  latitude and stakes, plus the kind (fix, feature, rule-lesson, prose, config) with how many
  readings agreed;
- exact, from plain code: the turn count, familiarity, lines added and deleted, files changed,
  the share of changed lines in prose files, whether a test file changed, and the areas touched
  (each `plugins/<name>`, else the top-level folder).
Its `model` block is null until a code model ships.

The log is its own append-only JSONL file per machine, `code-log-<host>.jsonl`, in the
send-confidence folder, so the message readers' `log-*.jsonl` pattern never picks up a PR. The
judge call, the transcript reading, the detached launch, and the job claim are send-confidence's
own (`send_confidence.py`).

CLI:
    python code_confidence.py auto-score <job.json>   (launched by the stage gate, not by hand)
    python code_confidence.py show <draft_id>
"""

import datetime
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
import send_confidence as sc  # noqa: E402

ASPECTS_PATH = os.path.join(SCRIPT_DIR, "code-aspects.md")
CODE = "code"
CODE_KINDS = ("fix", "feature", "rule-lesson", "prose", "config")
PROSE_EXTENSIONS = (".md", ".markdown", ".txt", ".rst")
# The outcome disposition of a PR merged with no change requested (outcomes land with the
# outcome recorder); familiarity counts these.
MERGED_CLEAN = "merged-as-is"

JUDGE_SYSTEM = """You are estimating, for Russell's ship-confidence system, how likely it is \
that he will ask for a change to a pull request before merging it. You never judge whether \
the code is correct - separate reviewers do that. You rate the situation the change is in.

The aspects of uncertainty, with their rating scales:

{aspects}

Rate Content latitude and Stakes on their 1-5 scales and label the change's Kind. The other \
aspects are measured elsewhere; ignore them.

Respond with ONLY this JSON, no other text:
{{"content_latitude": {{"rating": 1-5, "rationale": "..."}}, "stakes": {{"rating": 1-5, \
"rationale": "..."}}, "kind": "{kinds}"}}"""


# --- data layout ---

def log_path():
    return os.path.join(sc.data_dir(), f"code-log-{socket.gethostname()}.jsonl")


def drafts_dir():
    return os.path.join(sc.data_dir(), "code-drafts")


def pending_dir():
    return os.path.join(sc.data_dir(), "code-pending")


def _append_event(event):
    os.makedirs(sc.data_dir(), exist_ok=True)
    with open(log_path(), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(event) + "\n")


def load_events():
    events = []
    folder = sc.data_dir()
    if not os.path.isdir(folder):
        return events
    for name in sorted(os.listdir(folder)):
        if not (name.startswith("code-log-") and name.endswith(".jsonl")):
            continue
        try:
            with open(os.path.join(folder, name), "r", encoding="utf-8") as fh:
                for line in fh:
                    try:
                        events.append(json.loads(line))
                    except ValueError:
                        continue
        except OSError:
            continue
    return events


def fold_drafts(events=None):
    """{draft_id: {"scored": event, "outcome": newest outcome event or None}}."""
    events = events if events is not None else load_events()
    drafts = {}
    for e in events:
        did, kind = e.get("draft_id"), e.get("event")
        if not did or kind not in ("scored", "outcome"):
            continue
        d = drafts.setdefault(did, {"scored": None, "outcome": None})
        if kind == "scored":
            d["scored"] = e
        elif d["outcome"] is None or e.get("ts", "") >= d["outcome"].get("ts", ""):
            d["outcome"] = e
    return drafts


def has_scored(repo, head, events=None):
    events = events if events is not None else load_events()
    return any(e.get("event") == "scored" and e.get("repo") == repo and e.get("head") == head
               for e in events)


# --- the diff ---

def _git(root, args):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", check=True).stdout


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


def diff_stats(numstat):
    """The exact size attributes from `git diff --numstat` output. A binary file counts as a
    changed file with no lines."""
    added = deleted = prose = 0
    paths = []
    for line in numstat.splitlines():
        cols = line.split("\t")
        if len(cols) < 3:
            continue
        a, d, path = cols[0], cols[1], cols[-1]
        path = re.sub(r"\{[^{}]* => ([^{}]*)\}", r"\1", path).replace("//", "/")
        if " => " in path:
            path = path.split(" => ")[-1]
        a = int(a) if a.isdigit() else 0
        d = int(d) if d.isdigit() else 0
        added += a
        deleted += d
        if path.lower().endswith(PROSE_EXTENSIONS):
            prose += a + d
        paths.append(path)
    total = added + deleted
    return {
        "lines_added": added, "lines_deleted": deleted, "files_changed": len(paths),
        "prose_share": round(prose / total, 4) if total else None,
        "tests_changed": any(is_test_path(p) for p in paths),
        "areas": sorted({area(p) for p in paths}),
    }


def familiarity(repo, areas, events=None):
    """How many earlier PRs in the same repo touched one of these areas and merged clean."""
    wanted = set(areas or [])
    if not wanted:
        return 0
    count = 0
    for d in fold_drafts(events).values():
        scored, outcome = d["scored"], d["outcome"]
        if not scored or not outcome or scored.get("repo") != repo:
            continue
        if outcome.get("disposition") == MERGED_CLEAN and wanted & set(
                (scored.get("attributes") or {}).get("areas") or []):
            count += 1
    return count


# --- the judge ---

def _load_aspects():
    try:
        with open(ASPECTS_PATH, "r", encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        text = ""
    return text, hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def run_judge(ctx, diff, aspects, api_key):
    """One judge reading of content latitude, stakes, and kind. Returns (reading, error)."""
    user = json.dumps({"ask": ctx.get("ask") or "", "pr_title": ctx.get("title") or "",
                       "diff": diff[:sc.DIFF_CHAR_CAP]})
    system = JUDGE_SYSTEM.format(aspects=aspects or "", kinds="|".join(CODE_KINDS))
    parsed, error = sc._call_model(system, user, api_key, 1024, temperature=sc.JUDGE_TEMPERATURE)
    if error:
        return None, error
    if not all(sc._rating(parsed, k) for k in ("content_latitude", "stakes")):
        return None, "judge response missing expected fields"
    kind = str(parsed.get("kind") or "").strip().lower()
    parsed["kind"] = kind if kind in CODE_KINDS else None
    return parsed, None


def run_judges(ctx, diff, aspects, api_key):
    with ThreadPoolExecutor(max_workers=sc.JUDGE_RUNS) as pool:
        results = list(pool.map(lambda _: run_judge(ctx, diff, aspects, api_key), range(sc.JUDGE_RUNS)))
    return [r for r, _ in results if r], list(dict.fromkeys(e for _, e in results if e))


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
        "familiarity": ctx.get("familiarity"),
        **stats,
    }


# --- recording and scoring ---

def record_pr_open(meta):
    """The stage gate's call for every PR open it lets through. `meta` carries repo, root,
    branch, base, head (commit shas), session_id, session_kind, and transcript_path. Appends a
    `staged` event and, when the head has no scored row yet, launches the detached scorer.
    Returns the job path when a scorer launched, else None."""
    now = datetime.datetime.now().astimezone().isoformat()
    _append_event({"event": "staged", "v": 1, "ts": now, "machine": socket.gethostname(),
                   "message_type": CODE, **{k: meta.get(k) for k in (
                       "repo", "branch", "base", "head", "session_id", "session_kind")}})
    if has_scored(meta.get("repo"), meta.get("head")):
        return None
    key = hashlib.sha256(f"{meta.get('repo')}@{meta.get('head')}".encode("utf-8")).hexdigest()
    path = os.path.join(pending_dir(), f"{key}.json")
    if not sc._claim_job(path, meta):
        return None
    sc._spawn_detached([sys.executable, os.path.abspath(__file__), "auto-score", path])
    return path


def score_and_log(meta, diff, numstat, ctx):
    """Judge and measure one PR, snapshot its diff, append its scored event, return its id."""
    aspects, aspects_sha = _load_aspects()
    readings, errors = run_judges(ctx, diff, aspects, sc._anthropic_api_key())
    stats = diff_stats(numstat)
    ctx = {**ctx, "familiarity": familiarity(meta.get("repo"), stats["areas"])}
    attributes = measure_attributes(stats, ctx, readings)
    ts = datetime.datetime.now().astimezone()
    draft_id = f"c-{(meta.get('head') or '')[:12]}-{ts.strftime('%Y%m%d%H%M%S')}"
    os.makedirs(drafts_dir(), exist_ok=True)
    with open(os.path.join(drafts_dir(), f"{draft_id}.diff"), "w", encoding="utf-8") as fh:
        fh.write(diff)
    first = readings[0] if readings else {}
    _append_event({
        "event": "scored", "v": 1, "draft_id": draft_id, "ts": ts.isoformat(),
        "machine": socket.gethostname(), "message_type": CODE, "source": "gate",
        **{k: meta.get(k) for k in ("repo", "branch", "base", "head", "session_id")},
        "session_kind": ctx.get("session_kind") or meta.get("session_kind"),
        "turns_before_draft": ctx.get("turns_before_draft"),
        "aspects_sha": aspects_sha, "judge_model": sc.JUDGE_MODEL,
        "attributes": attributes, "model": None,
        "judge": {"rationales": {k: (first.get(k) or {}).get("rationale")
                                 for k in ("content_latitude", "stakes")}} if readings else None,
        "errors": errors,
    })
    return draft_id


def cmd_auto_score(job_path):
    """The detached scorer: read the diff and the transcript, score unless a row for this head
    landed meanwhile, then remove the job. Always exits 0 - nobody is waiting on it."""
    try:
        with open(job_path, "r", encoding="utf-8") as fh:
            meta = json.load(fh)
        if not has_scored(meta.get("repo"), meta.get("head")):
            span = f"{meta['base']}...{meta['head']}"
            diff = _git(meta["root"], ["diff", span])
            numstat = _git(meta["root"], ["diff", "--numstat", span])
            try:
                found = sc.transcript_context(meta.get("transcript_path"))
            except Exception:
                found = {}
            ctx = {"ask": found.get("ask"), "turns_before_draft": found.get("turns_before_draft"),
                   "session_kind": found.get("session_kind"), "title": meta.get("title")}
            score_and_log(meta, diff, numstat, ctx)
    except Exception:
        pass
    finally:
        try:
            os.remove(job_path)
        except OSError:
            pass
    return 0


def cmd_show(draft_id):
    d = fold_drafts().get(draft_id)
    if not d:
        print(f"no code draft {draft_id}", file=sys.stderr)
        return 1
    print(json.dumps(d, indent=2))
    return 0


def main():
    argv = sys.argv[1:]
    if len(argv) == 2 and argv[0] == "auto-score":
        return cmd_auto_score(argv[1])
    if len(argv) == 2 and argv[0] == "show":
        return cmd_show(argv[1])
    print(__doc__.split("CLI:")[1].rstrip(), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
