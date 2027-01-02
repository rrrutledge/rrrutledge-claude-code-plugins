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
  `plugins/<name>`, else the top-level folder, a renamed file's old path included), and familiarity:
  how many earlier PRs in the same repo touched one of those areas and merged with no change asked;
- how many messages and dialog answers of Russell's its session held when it opened;
- for a PR that followed a safe-compounds recommendation, how Russell answered it, whether the PR
  still makes the rule he accepted, and what differs when it doesn't (`rule_choice.py`).
Its `model` block is the PR's score on its record, or for a PR that matches no row of
`send_confidence_model.RECORDS`, under the pull requests' own fitted model (`refit.py`), null until one has
shipped. Only a PR on a record can merge without Russell.

`auto-merge` ships a PR whose record passes: it runs `send_confidence.release` with `PullRequest` below, which
holds the PR when `PullRequest.why_changed` names a reason (its checks, its state or a conflict, a stacked base, a
change since the scored row, an edit to what runs on Russell's word, a rule built before he answered its
recommendation, anything Russell has said since, or a transcript that is gone), and otherwise runs `ship.py` on it.

Each scored PR gets one `outcome` event once it merges or closes, keyed by its `url` and its scored row's
`draft_id`:
- `merged-as-is`, or `changed` for a merged PR that his words had the session change;
- `discarded` for one closed unmerged, with `moot` false when his words turned it down or sent it back, and
  `moot` true when they did neither or he said nothing;
- `auto-sent` for one that merged without Russell. `undo` turns any of these into `discarded`.
`asked_for_change` decides whether his words asked for the PR to be different or turned it down, from plain code
where that settles it and else from a cold judge's majority over JUDGE_RUNS readings of the conversation; the
event's `reason` is a line from the judge. A change the session made on its own, even after he spoke, is not one he
asked for.
`ship.py` records the outcome of a PR it merges. Every other way a PR ends (closed, or merged on GitHub) and any
reading that failed is picked up by `settle`, which each scorer runs for this computer's PRs, since only the
computer that ran a PR's session can read what was said in it. A PR closed less than CLOSE_STANDS ago may still be
reopened, so it has no outcome yet. A PR whose transcript is gone may get no outcome, and a PR with none stays out of the
fit.

A PR undone later is a miss, however long after. Every merge of a scored PR starts an `undone` job (`cmd_undone`),
which looks for the scored PRs it took back: the ones its description says it reverts, and the ones whose
safe-compounds rule it took back, as that plugin's `tools/taken_back.py` reads it. Each gets a newer `discarded`
outcome naming the later PR, and one learning session covers them all.

Each miss (`send_confidence_model.target`) read from how its own PR ended starts that PR's learning session, unless it
has one, as soon as it is read,
so Russell still remembers his reason (`learn_from_miss`). A close is read for one when it happens: the review gate's PostToolUse side calls `record_pr_closed`
for a `gh pr close`, and the verdict is kept as a `close-judged` event, so a later pass that day doesn't judge it again.

The log is its own append-only JSONL file per machine, `code-log-<host>.jsonl`, in the
send-confidence folder, so the message readers' `log-*.jsonl` pattern never picks up a PR. The
log helpers, the judge call, the transcript reading, the detached launch, and the job claim are
send-confidence's own (`send_confidence.py`).

CLI:
    python code_confidence.py auto-score <job.json>   (launched by the review gate, not by hand)
    python code_confidence.py outcome --url <PR url>   (ship.py runs it, and `record_pr_closed` launches it)
    python code_confidence.py auto-merge --pr <n>   (from a checkout of the PR's repo: runs ship.py on a PR that
                                                     may merge without Russell, and exits with its code; on any
                                                     other it prints `WAITS: <why>`, and `DIFFERS FROM THE RULE
                                                     RECOMMENDED: <how>` when the PR does, and exits 4)
    python code_confidence.py undo --url <PR url>   (records that Russell took back or dropped a PR, and
                                                     opens the PR that reverts a merged one)
    python code_confidence.py learn <job.json>   (launched by `retried_jobs.py`, not by hand)
    python code_confidence.py undone <job.json>   (the same)
"""

import datetime
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import time

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
import retried_jobs  # noqa: E402
import rule_choice  # noqa: E402
import send_confidence as sc  # noqa: E402
import send_confidence_model as scm  # noqa: E402
from retried_jobs import pending_dir  # noqa: E402

ASPECTS_PATH = os.path.join(SCRIPT_DIR, "code-aspects.md")
CODE = sc.CODE
CODE_KINDS = ("fix", "feature", "rule-lesson", "prose", "config")
PLUGINS_REPO = "https://github.com/rrrutledge/rrrutledge-claude-code-plugins"
REVERTS_RE = re.compile(r"^Reverts ([\w.-]+/[\w.-]+)#(\d+)", re.M)  # what GitHub's revert button writes
PR_URL_RE = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+")
CLOSED_RE = re.compile(r"Closed pull request ([\w.-]+/[\w.-]+)#(\d+)")
MERGED_AS_IS, CHANGED = "merged-as-is", "changed"
# How soon after a release's start a merge is taken to be that release's, when its run died before saying so.
RELEASE_SPAN = datetime.timedelta(minutes=10)
CLOSE_STANDS = datetime.timedelta(days=1)
# How long after a PR was scored `settle` keeps trying to read its outcome.
SETTLE_WINDOW = datetime.timedelta(days=30)
SCORE_TIMEOUT, CHECKS_TIMEOUT = 2 * 60, 30 * 60
WAITS = 4
# A command that writes a comment or review to a PR, and how soon after it the post appears.
POSTS_ON_PR = re.compile(r"\bgh (pr (comment|review)\b|pr close\b[^&|;]*\s(--comment|-c)\b|api\b.*(comments|reviews|replies))")
POST_LAG = datetime.timedelta(minutes=2)
# A commit message line quoting what Russell said, often in another session, that led to the commit. It can quote
# a plain approval, so it is his words to judge and no proof that he asked.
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

ASKED_SYSTEM = """A background coding session opened a pull request for its owner, Russell, who decides what \
becomes of it. You see what was said and committed from its opening until it merged, or until a day after \
it closed. Russell often dictates, so his words can be garbled. Judge whether anything he said asked for the pull request to be different, \
or turned it down. Respond with ONLY this JSON:
{"reason": "<one line naming the message of his that did, or saying none did>", "asked": true|false}
Weigh every message of his in the conversation, not only the last: a request the session carried out counts even \
though he approved the result afterward. The request the pull request was opened to carry out, which its \
description may quote, doesn't count. A commit's `Russell asked:` line quotes words of his, which he may have \
said in another session. A comment under his login may be one a session posted for him, so it counts as far as it \
shows what he decided.
"asked" is true when:
- he asked for something in the pull request to be added, removed, redesigned, reworded, fixed, or split into \
several pull requests;
- he agreed to a change or an addition the session proposed making to it;
- the session changed it in answer to his question, his objection, his correction of the work it describes, or \
his account of what it should say, which a commit after his message shows;
- he turned it down: he closed it, said it isn't wanted or needed, said to skip it or not to bother learning from \
it, or agreed when the session recommended giving it up.
"asked" is false when he only approved it, told the session to ship, merge, or carry on, asked something the \
session answered without changing it, or talked about other work or another pull request. A change the session made \
on its own, such as fixing a failing test, resolving a conflict, or applying a review it ran, is not one he asked \
for, even when it came after he spoke. For a pull request closed because another one carries the same \
work, "asked" is false, unless his words asked for the difference."""


# --- the log ---

def log_path():
    return sc.log_path(CODE)


def load_events():
    return sc.load_events("code-log-*.jsonl")


def has_scored(url):
    return any(e.get("event") == "scored" and e.get("url") == url for e in load_events())


def scored_prs(events=None):
    """{url: draft}: each PR's first scored row with its newest outcome, by send-confidence's own fold."""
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
               and (pr["outcome"] or {}).get("disposition") in (MERGED_AS_IS, "auto-sent")
               and set(areas) & set((pr["scored"].get("attributes") or {}).get("areas") or []))


def prs_from_output(text):
    """Every distinct PR URL in a command's output, in order."""
    return list(dict.fromkeys(PR_URL_RE.findall(text or "")))


def prs_closed(text):
    """The URL of every PR that `gh pr close` says it closed in `text`."""
    return [f"https://github.com/{repo}/pull/{number}" for repo, number in CLOSED_RE.findall(text or "")]


# --- the PR ---

def _gh(args, timeout=60):
    return subprocess.run(["gh", *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", check=True, timeout=timeout).stdout


def _pr_list(url, part, jq):
    """The lines `jq` prints from every page of one of the PR's REST lists."""
    repo, number = repo_of(url).removeprefix("https://github.com/"), url.rsplit("/", 1)[1]
    return _gh(["api", "--paginate", f"repos/{repo}/pulls/{number}/{part}", "--jq", jq]).splitlines()


def changed_paths(url):
    """Every path the PR changes, a renamed file's old one included."""
    return _pr_list(url, "files", ".[] | .filename, (.previous_filename // empty)")


def pr_sha(pr, diff):
    """The hash of a PR's title, description, and diff, its `sha256` in the scored row, or None with no diff. The
    lines a clean merge of the base branch moves are left out: hunk positions, and blob ids unless a binary file,
    whose diff shows nothing else, changed."""
    skip = ("@@ ",) if "\nBinary files " in diff else ("@@ ", "index ")
    kept = "\n".join(line for line in diff.split("\n") if not line.startswith(skip))
    return hashlib.sha256(f"{pr['title']}\n\n{pr['body']}\n\n{kept}".encode("utf-8")).hexdigest() if diff else None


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


def record_pr_closed(url):
    """The review gate's call for every PR a `gh pr close` closed: reads its outcome in a detached process."""
    sc._spawn_detached([sys.executable, os.path.abspath(__file__), "outcome", "--url", url])


def score_and_log(meta, pr, diff, ctx, errors=()):
    """Judge and measure one PR, append its scored event, and return its id. `pr` is the
    `gh pr view` JSON with every changed path as `paths`; its totals count every file, while `gh` lists at
    most the first 100, so the tests and prose share read from the listed ones and `files_listed` says how many.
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
                  "areas": sorted({area(path) for path in pr["paths"]})})
    events = load_events()
    stats["familiarity"] = familiarity(meta["url"], stats["areas"], events)
    opened = sc._parse_ts(pr["createdAt"])
    said = spoke_in_session(meta["session_id"], sc.EPOCH) if meta.get("session_id") else None
    stats["his_messages"] = None if said is None else sum(at < opened for at in said)
    stats.update(rule_choice.measure(pr.get("headRefName"), pr["title"], pr["body"], opened, events))
    attributes = measure_attributes(stats, ctx, readings)
    sha256 = pr_sha(pr, diff)
    ts = _now()
    draft_id = f"c-{(pr.get('headRefOid') or '')[:12]}-{ts.strftime('%Y%m%d%H%M%S')}"
    sc._append_event({
        "event": "scored", "v": 1, "draft_id": draft_id, "ts": ts.isoformat(),
        "machine": socket.gethostname(), "message_type": CODE, "sha256": sha256, "title": pr["title"],
        **{k: meta.get(k) for k in ("url", "session_id")},
        "branch": pr.get("headRefName"), "base": pr.get("baseRefName"), "head": pr.get("headRefOid"),
        "session_kind": ctx.get("session_kind") or meta.get("session_kind"),
        "turns_before_draft": ctx.get("turns_before_draft"),
        "aspects_sha": aspects_sha, "judge_model": sc.JUDGE_MODEL,
        "attributes": attributes, "errors": errors,
        "model": sc.model_score(attributes, seed=sha256, message_type=CODE),
    }, log_path())
    return draft_id


def cmd_auto_score(job_path):
    """The detached scorer: read the PR and the transcript, score unless a row for this PR
    landed meanwhile, remove the job, then `settle` the PRs that ended. A failure to score appends a
    `score-failed` event. Always exits 0 - nobody is waiting on it."""
    meta = {}
    try:
        with open(job_path, "r", encoding="utf-8") as fh:
            meta = json.load(fh)
        if not has_scored(meta["url"]):
            pr = json.loads(_gh(["pr", "view", meta["url"], "--json",
                                 "title,body,createdAt,headRefName,headRefOid,baseRefName,files,"
                                 "additions,deletions,changedFiles"]))
            pr["paths"] = changed_paths(meta["url"])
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
    try:
        settle()
    except OSError:  # OneDrive can hold the lock file while it syncs; the next scorer settles
        pass
    return 0


# --- the outcome ---

def later_commits(commits, head, opened, base):
    """The commits after the scored head or made after the PR opened (the scorer reads the head a moment after the
    open), leaving out merges of the base branch, which sessions and `ship.py` make to a branch that is behind."""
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


def session_post_times(session_id):
    """When the session ran a command that posts a comment or review on a PR."""
    times = []
    for path in sc.session_transcripts(session_id):
        for line in sc._transcript_lines(path, None):
            if b'"tool_use"' not in line or not POSTS_ON_PR.search(line.decode("utf-8", errors="replace")):
                continue
            try:
                entry = json.loads(line)
            except ValueError:  # a line still being written
                continue
            content = (entry.get("message") or {}).get("content") or []
            at = sc._parse_ts(entry.get("timestamp"))  # a copy kept inside another record has none
            if at and any(b.get("type") == "tool_use" and POSTS_ON_PR.search(str(b.get("input", {}).get("command")))
                          for b in content if isinstance(b, dict)):
                times.append(at)
    return times


def said_on_pr(pr, session_id=None):
    """(time, words) for each comment and review left on the PR under the login of Russell, who opened it. A
    review carries an inline comment's time but not its words, which `view_pr` adds to `pr["comments"]`. The
    session posts under his login too, so with `session_id`, what appears right after that session ran a posting
    command is left out as its own."""
    said = [(c, c.get("createdAt")) for c in pr.get("comments") or []]
    said += [(r, r.get("submittedAt")) for r in pr.get("reviews") or []]
    his = [(sc._parse_ts(at), c.get("body") or "") for c, at in said
           if at and (c.get("author") or {}).get("login") == pr["author"]["login"]]
    posted = session_post_times(session_id) if his and session_id else []
    return [(at, text) for at, text in his if not any(run <= at <= run + POST_LAG for run in posted)]


def run_asked_judge(_ctx, text, system, api_key):
    """One judge reading of whether his words asked for a change. Returns (reading, error)."""
    parsed, error = sc._call_model(system, text, api_key, 4000, timeout=60)
    if not error and not isinstance(parsed.get("asked"), bool):
        error = "judge response missing expected fields"
    return (None, error) if error else (parsed, None)


def view_pr(scored):
    """(The PR as GitHub shows it now, its `later_commits`)."""
    pr = json.loads(_gh(["pr", "view", scored["url"], "--json",
                         "state,title,body,commits,createdAt,closedAt,mergedAt,author,comments,reviews"]))
    if pr.get("reviews"):  # a review doesn't carry the words of its inline comments
        pr["comments"] = (pr.get("comments") or []) + [json.loads(line) for line in _pr_list(
            scored["url"], "comments", ".[] | {author: {login: .user.login}, body, createdAt: .created_at}")]
    return pr, later_commits(pr.get("commits") or [], scored.get("head"), sc._parse_ts(pr["createdAt"]), scored.get("base"))


def asked_on_pr(url):
    """(time, words) for all Russell said about a scored PR outside its session: what `said_on_pr` finds, and what its
    commits quote on a `Russell asked:` line."""
    scored = scored_prs()[url]["scored"]
    pr, _ = view_pr(scored)
    return said_on_pr(pr, scored.get("session_id")) + [(sc._parse_ts(c["committedDate"]), words) for c in pr["commits"]
                                                       for words in ASKED_RE.findall(c.get("messageBody") or "")]


def said_since_open(scored, pr):
    """[(time, who, words)] said in the PR's session and on the PR since it opened."""
    session_id, opened = scored.get("session_id"), sc._parse_ts(pr["createdAt"])
    said = sc.conversation(session_id)
    said += [(at, "COMMENT ON THE PULL REQUEST UNDER RUSSELL'S LOGIN", text) for at, text in said_on_pr(pr, session_id)]
    return [s for s in said if s[0] > opened]


def conversation_with_commits(said, later):
    """What was said, with the PR's later commits among it in time order, as text."""
    commits = [(sc._parse_ts(c["committedDate"]), "COMMIT TO THE PULL REQUEST",
                f"{c.get('messageHeadline')}\n{c.get('messageBody') or ''}") for c in later]
    return sc.conversation_text(sorted(said + commits, key=lambda s: s[0]))


def asked_for_change(scored, pr, later):
    """(Whether Russell's words, from the PR's opening to its merge or CLOSE_STANDS after its close, asked for it to
    be different or turned it down, a judge's line saying why or None). When that can't be told: (None,
    `no-transcript` or `unread`, which is too few judge readings agreeing). `later` is the PR's `later_commits`."""
    merged = pr["state"] == "MERGED"
    if merged and not later:
        return False, None
    ended = sc._parse_ts(pr["closedAt"]) + (datetime.timedelta() if merged else CLOSE_STANDS)
    if not sc.session_transcripts(scored.get("session_id")):
        return None, "no-transcript"
    quoted = any(ASKED_RE.search(c.get("messageBody") or "") for c in later)
    said = [s for s in said_since_open(scored, pr) if s[0] <= ended]
    spoke = min((at for at, who, _ in said if who != "SESSION"), default=None)
    if not quoted and (not spoke or merged and not any(sc._parse_ts(c["committedDate"]) > spoke for c in later)):
        return False, None
    text = (f"PULL REQUEST ({pr['state'].lower()}): {pr['title']}\n\n{pr['body']}\n\nTHE CONVERSATION SINCE IT "
            f"OPENED:\n{conversation_with_commits(said, later)}")
    readings, _ = sc.run_judges(None, text, ASKED_SYSTEM, sc._anthropic_api_key(), judge=run_asked_judge)
    for asked in (True, False):
        reasons = [r.get("reason") for r in readings if r["asked"] is asked]
        if len(reasons) > sc.JUDGE_RUNS / 2:
            return asked, reasons[0]
    return None, "unread"


def read_outcome(scored):
    """The PR's outcome as GitHub and its session's transcript show it now. Returns (status, fields): `ended` with
    the outcome event's own fields; `just-closed` with the fields as they would be now, or None when this close was
    judged before; else None with `open` or why `asked_for_change` can't tell."""
    pr, later = view_pr(scored)
    if pr["state"] == "OPEN":
        return "open", None
    just_closed = pr["state"] == "CLOSED" and _now() - sc._parse_ts(pr["closedAt"]) < CLOSE_STANDS
    if just_closed and any(e.get("event") == "close-judged" and e["url"] == scored["url"]
                           and e["closed_at"] == pr["closedAt"] for e in load_events()):
        return "just-closed", None
    asked, reason = asked_for_change(scored, pr, later)
    if asked is None:
        return reason, None
    if pr["state"] == "MERGED":
        fields = {"disposition": CHANGED if asked else MERGED_AS_IS, "merged_at": pr["mergedAt"]}
    else:
        fields = {"disposition": "discarded", "moot": not asked, "closed_at": pr["closedAt"]}
    return "just-closed" if just_closed else "ended", {**fields, "reason": reason}


def record_outcome(url):
    """Append the outcome of a PR that merged or closed, and start its learning session when it is a miss. A PR that
    just closed gets a `close-judged` event in place of the outcome. Returns (status, event): status is `recorded`, or
    why no outcome was - `unscored`, `settled` (an outcome exists; the event is that one), or
    `read_outcome`'s own reason. A PR merged as it was within RELEASE_SPAN of a release that logged no end
    merged without Russell, unless he spoke in the session after the release began."""
    found = scored_prs().get(url)
    if not found:
        return "unscored", None
    if found["outcome"]:
        return "settled", found["outcome"]
    scored = found["scored"]
    status, fields = read_outcome(scored)
    if not fields:
        return status, None
    logged = scored_prs()[url]["outcome"]
    if logged:  # another process settled it during the reading
        return "settled", logged
    if "merged_at" in fields:  # before any outcome, for the reason given below
        retried_jobs.start("undone", url, {"url": url})
    if found["unsettled"] and fields["disposition"] == MERGED_AS_IS:
        started = sc._parse_ts(found["unsettled"]["ts"])
        if (started <= sc._parse_ts(fields["merged_at"]) <= started + RELEASE_SPAN
                and not spoke_in_session(scored.get("session_id"), started)):
            return "recorded", sc.record_auto_sent(scored)
    event = {"event": "outcome" if status == "ended" else "close-judged", "v": 1, "ts": _now().isoformat(),
             "machine": socket.gethostname(), "message_type": CODE, "draft_id": scored.get("draft_id"), "url": url, **fields}
    if scm.target(event) == 0:  # first, since a PR whose outcome is logged is never looked at again
        learn_from_miss(url, f"{event['disposition']}: {event['reason']}")
    sc._append_event(event, log_path())
    return ("recorded", event) if status == "ended" else (status, None)


def learn_from_miss(url, ended):
    """Start the PR's learning session in a detached process, unless one is starting. `ended` says how the PR ended."""
    retried_jobs.start("learn", url, {"url": url, "ended": ended})


def _review_miss():
    sys.path.insert(0, os.path.dirname(sc._client_script("git-workflow", "review_miss.py", skill="pr-code-review")))
    import review_miss
    return review_miss


def cmd_learn(job_path):
    """Start the learning session of the PR in the job, on everything said since it opened. One started during the
    review stands for the changes he asked for, only one started since the PR ended stands for one he turned down or
    took back, and only one started since the job's `since` stands for one a later PR took back."""
    job = retried_jobs.read(job_path)
    review_miss = _review_miss()
    # The launcher would mark the new session as the handoff of the session this names.
    os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
    scored = scored_prs()[job["url"]]["scored"]
    pr, later = view_pr(scored)
    # An undo's job can run before the undo closes the PR, when no session can have started since.
    stands_from = job.get("since") or (pr["createdAt"] if job["ended"].startswith("changed") else pr["closedAt"])
    if not stands_from or not any(os.path.getmtime(receipt) >= sc._parse_ts(stands_from).timestamp()
                                  for receipt in review_miss.sessions(job["url"])):
        review_miss.record(job["url"], f"HOW THE PULL REQUEST ENDED: {job['ended']}\n\n"
                                       f"{conversation_with_commits(said_since_open(scored, pr), later)}")
    os.remove(job_path)
    return 0


def rules_taken_back(url, commit):
    """{the URL of an earlier PR: how the PR at `url`, merged as `commit`, took back the safe-compounds rule it made}.
    An example that stopped being blocked counts only against a PR that made a block rule, and one that stopped being
    allowed against any other PR, since the examples that mark a rule's limits aren't the rule."""
    clone = _review_miss().CLONE
    subprocess.run(["git", "-C", clone, "fetch", "origin"], capture_output=True, check=True, timeout=120)
    tool = os.path.join(clone, "plugins", "safe-compounds", "tools", "taken_back.py")
    found = json.loads(subprocess.run([sys.executable, tool, commit], capture_output=True, text=True, encoding="utf-8",
                                      check=True, timeout=sc.STALE_JOB_SECONDS).stdout)
    events, taken = load_events(), {}
    prs = scored_prs(events)
    for back in found:
        earlier = f"{PLUGINS_REPO}/pull/{back['pr']}"
        if earlier not in prs or earlier == url:
            continue
        scored = prs[earlier]["scored"]
        made = rule_choice.newest_choice(scored.get("branch"), sc._parse_ts(scored["ts"]), events).get("verdict")
        if (made == "block-rule") == (back["was"] == "block"):
            taken[earlier] = "; ".join(f"`{e['call']}` was {back['was'].upper()} and is now {e['now']}" for e in back["examples"][:5])
    return taken


def cmd_undone(job_path):
    """Record a miss for each scored PR that the merged PR in the job took back and that isn't one yet, and start one
    learning session for them all."""
    url = retried_jobs.read(job_path)["url"]
    pr = json.loads(_gh(["pr", "view", url, "--json", "title,body,mergedAt,mergeCommit"]))
    taken = {}
    if repo_of(url) == PLUGINS_REPO and any(area(p) == "plugins/safe-compounds" and is_test_path(p) for p in changed_paths(url)):
        taken = rules_taken_back(url, pr["mergeCommit"]["oid"])
    taken.update({f"https://github.com/{repo}/pull/{number}": "it was reverted"
                  for repo, number in REVERTS_RE.findall(pr["body"])})
    prs = scored_prs()
    missed = {earlier: how for earlier, how in taken.items()
              if earlier in prs and scm.target(prs[earlier]["outcome"]) != 0}
    if missed:
        listed = "\n".join(f"- {earlier}/changes: {how}" for earlier, how in missed.items())
        # Before the outcomes, since a PR that is a miss already is passed over when this runs again.
        retried_jobs.start("learn", f"undone by {url}", {
            "url": next(iter(missed)), "since": pr["mergedAt"],
            "ended": f"undone by a later pull request, {pr['title']} ({url}/changes), which took back:\n{listed}"})
    for earlier, how in missed.items():
        sc._append_event({"event": "outcome", "v": 1, "ts": _now().isoformat(), "machine": socket.gethostname(),
                          "message_type": CODE, "draft_id": prs[earlier]["scored"]["draft_id"], "url": earlier,
                          "disposition": "discarded", "moot": False, "undone_by": url,
                          "reason": f"{url} took it back: {how}"}, log_path())
    os.remove(job_path)
    return 0


def settle():
    """Record the outcome of every PR scored on this computer in the last SETTLE_WINDOW that ended without one, and
    retry each job that failed (`retried_jobs.py`), one pass at a time. A PR whose release logged no end is left to the digest, which tells Russell about it."""
    lock = os.path.join(pending_dir(), f"settle-{socket.gethostname()}.json")
    if not sc._claim_job(lock, {}):
        return
    try:
        for url, pr in scored_prs().items():
            scored = pr["scored"]
            if (pr["outcome"] or pr["unsettled"] or scored.get("machine") != socket.gethostname()
                    or _now() - sc._parse_ts(scored["ts"]) > SETTLE_WINDOW):
                continue
            try:
                os.utime(lock)  # a long pass keeps its claim
                record_outcome(url)
            except Exception:  # the next pass tries this PR again
                pass
        retried_jobs.retry()
    finally:
        os.remove(lock)


# --- merging without Russell ---

def wait_for_score(url):
    """The PR's scored row, once its scorer is done. Raises when the scorer failed or takes too long."""
    deadline = time.time() + SCORE_TIMEOUT
    while True:
        events = load_events()
        found = scored_prs(events).get(url)
        if found:
            return found["scored"]
        if any(e.get("event") == "score-failed" and e.get("url") == url for e in events):
            raise RuntimeError("its scorer failed")
        if time.time() >= deadline:
            raise RuntimeError("it has no score yet")
        time.sleep(5)


def checks_pass(url):
    """Whether the PR's checks pass once they finish. A PR with none passes."""
    try:
        _gh(["pr", "checks", url, "--watch", "--fail-fast"], timeout=CHECKS_TIMEOUT)
    except subprocess.CalledProcessError as e:
        return "no checks reported" in (e.stderr or "")
    return True


# A diff header or changed line naming the code, table, or setting that decides which irreversible calls run on
# Russell's word. Such a PR waits for him, whatever record it is on and whether or not a recommendation was read.
WORD_APPROVAL_DIFF = re.compile(r"^(?:diff --git .*|[+-].*)transcript_approv", re.M)


class PullRequest:
    """A pull request's releaser (`send_confidence.release`). `ship_exit` is the code `ship.py` exited with."""

    ship_exit = None

    def why_changed(self, scored):
        decision = rule_choice.newest_decisions().get(scored.get("session_id")) or {"scored": {}}
        if decision["scored"].get("went_ahead"):
            return "it was built before Russell answered its recommendation"
        # The wait for checks comes first, since Russell may speak while they run.
        if not checks_pass(scored["url"]):
            return "its checks did not pass, or could not be read"
        pr = json.loads(_gh(["pr", "view", scored["url"], "--json",
                             "state,mergeable,baseRefName,title,body,createdAt,author,comments,reviews"]))
        if pr["state"] != "OPEN":
            return f"it is already {pr['state'].lower()}"
        if pr["mergeable"] == "CONFLICTING":
            return "it conflicts with its base branch"
        repo = json.loads(_gh(["repo", "view", repo_of(scored["url"]), "--json", "defaultBranchRef"]))
        if pr["baseRefName"] != repo["defaultBranchRef"]["name"]:
            return "it is stacked on a branch that has not merged"
        diff = _gh(["pr", "diff", scored["url"]])
        if pr_sha(pr, diff) != (scored.get("sha256") or ""):
            return "its title, description, or diff is not what was scored"
        if WORD_APPROVAL_DIFF.search(diff):
            return "it edits what runs on Russell's word"
        opened = sc._parse_ts(pr["createdAt"])
        # What he said once his answer was read was never scored, even before the PR opened.
        read = rule_choice.newest_choice(scored.get("branch"), opened, load_events()).get("ts")
        said = spoke_in_session(scored.get("session_id"), sc._parse_ts(read) if read else opened)
        if said is None:
            return "its session's transcript is gone, so what Russell said since can't be read"
        # Every comment under his login holds it, the session's own included: he can lift a hold, while a wrong merge
        # takes a revert PR to undo.
        return "Russell has spoken since it was scored" if said or said_on_pr(pr) else None

    def send(self, scored):
        ship = sc._client_script("ship-plugin", "ship.py")
        if not ship:
            raise RuntimeError("the ship-plugin plugin is not installed")
        self.ship_exit = subprocess.run([sys.executable, ship, "--pr", scored["url"].rsplit("/", 1)[1]]).returncode
        # It exits 0 or 3 only once the PR has merged, and 1 on an error before or after that.
        if self.ship_exit not in (0, 3) and not self.merged(scored):
            raise RuntimeError("ship.py stopped before the merge")
        logged = scored_prs()[scored["url"]]["outcome"]
        if not logged:  # ship.py recorded none, so `release` will
            retried_jobs.start("undone", scored["url"], {"url": scored["url"]})
        if logged and logged["disposition"] == MERGED_AS_IS:  # a merge slower than RELEASE_SPAN reads as Russell's own
            sc.record_auto_sent(scored)

    def merged(self, scored):
        return json.loads(_gh(["pr", "view", scored["url"], "--json", "state"]))["state"] == "MERGED"

    def take_back(self, scored):
        url = scored["url"]
        if not self.merged(scored):
            return "the PR never merged, so there is nothing to revert"
        return f"the PR that reverts it is {_gh(['pr', 'revert', url]).strip()}"


def cmd_auto_merge(argv):
    number, releaser = sc._flag_value(argv, "--pr"), PullRequest()
    if not number:
        print("auto-merge: --pr is required", file=sys.stderr)
        return 2
    difference = None
    try:
        scored = wait_for_score(json.loads(_gh(["pr", "view", number, "--json", "url"]))["url"])
        difference = (scored.get("attributes") or {}).get("difference")
        waits = sc.release(scored["draft_id"], releaser)
    except Exception as e:
        waits = f"{type(e).__name__}: {e}"
    if waits:
        print(f"WAITS: {waits}")
        if difference:
            print(f"DIFFERS FROM THE RULE RECOMMENDED: {difference}")
        return WAITS
    return releaser.ship_exit


def cmd_undo(argv):
    found = scored_prs().get(sc._flag_value(argv, "--url"))
    if not found:
        print("undo: --url must name a scored PR", file=sys.stderr)
        return 2
    # First, since a PR whose outcome is logged is never looked at again.
    learn_from_miss(found["scored"]["url"], "Russell took it back after it merged, or dropped it, in the session "
                                            f"{os.environ.get('CLAUDE_CODE_SESSION_ID')}")
    try:
        print(f"undo: recorded; {sc.undo(found['scored']['draft_id'], PullRequest())}")
    except subprocess.CalledProcessError as e:
        print(f"undo: recorded, but no revert PR opened, so the change is still merged - {(e.stderr or '').strip()}")
        return 1
    except subprocess.TimeoutExpired:
        print("undo: recorded, but GitHub took too long to answer, so look for a revert PR and open one if there is none")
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
    if len(argv) == 2 and argv[0] == "learn":
        return cmd_learn(argv[1])
    if len(argv) == 2 and argv[0] == "undone":
        return cmd_undone(argv[1])
    if argv[:1] == ["outcome"]:
        return cmd_outcome(argv[1:])
    if argv[:1] == ["auto-merge"]:
        return cmd_auto_merge(argv[1:])
    if argv[:1] == ["undo"]:
        return cmd_undo(argv[1:])
    print(__doc__.split("CLI:")[1].rstrip(), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
