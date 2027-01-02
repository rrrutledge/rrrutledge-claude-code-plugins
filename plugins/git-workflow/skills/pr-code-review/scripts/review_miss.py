"""Keep each branch's review log, and start the learning session for a miss a reviewer found.

    python review_miss.py log --kind <kind> (--agent <subagent id> | --file <file>)
    python review_miss.py record --pr <url> --feedback-file <file>
    python review_miss.py miss --pr <url> --review <time> --file <file>
    python review_miss.py count [--since YYYY-MM-DD]

`log` appends one entry to the current branch's log under ~/.claude/review-log/, which outlives
the worktree the review ran in: the kind (`design-note`, `design-review`, `correctness`, `lean`),
the text, the model that wrote it, the time, and the working directory. `--agent` takes the text and
the model from that subagent's transcript. `--file` takes the text from a file this session wrote,
and the model from this session's transcript, or null when that can't be read. `log`
refuses a detached HEAD and the default branch, neither of which is a PR's head branch that `record`
could later look up; a session whose worktree is on the PR's branch but whose shell sits in the main
checkout reads the default branch, and the refusal sends it back to the worktree.

A stack's one design review (`design-review`'s "How to run it") can sit in another branch's log. So
a GitHub PR's record is its own branch's log plus the design notes and design reviews of every other branch in its stack:
each base branch the PR has had, the head branch of each PR now based on its branch, and the head
branch of each PR that holds its first commit.

`miss` appends one diagnosed miss to the branch log that holds the review. `--review` is the time of
the logged review that passed the problem, as the brief prints it, and the miss takes that review's
kind (as `missed_by`), model, and time.

`count` prints, for each kind of review and model, the branches it reviewed and the misses recorded
against it. `--since` limits both to reviews from that date on.

The script reads GitHub through `gh` and GitLab through `glab`; "PR" covers a GitLab merge request.

`record` reads the PR, joins it with the PR's record and the reviewer's feedback, writes a
handoff brief into the plugins repo clone's `.tmp/`, one per call, and starts the learning session
that follows `learn-from-miss.md`, rooted in that clone. The session runs
alongside the one that recorded the miss, which still has its own work to finish. send-confidence's
`code_confidence.py` calls it too (its docstring says when). The brief
carries the PR link, size, and body, the reviewer's words, the logged design notes and reviews in order, and the
transcript folder of each session that logged one; a log line that isn't a whole entry is skipped.
"""
import argparse
import collections
import datetime
import glob
import json
import os
import re
import subprocess
import sys

HOME = os.path.expanduser("~")
CLONE = os.path.join(HOME, "Dev", "rrrutledge", "rrrutledge-claude-code-plugins")
LOG_DIR = os.path.join(HOME, ".claude", "review-log")
BRIEF_DIR = os.path.join(CLONE, ".tmp")
# The clone's copy, since a session stops on a permission prompt to read the installed plugin's.
PROCEDURE = os.path.join(CLONE, "plugins", "git-workflow", "skills", "pr-code-review", "learn-from-miss.md")
REVIEWS = ("design-review", "correctness", "lean")
KINDS = ("design-note",) + REVIEWS
DESIGN_KINDS = ("design-note", "design-review")
BASES_QUERY = """query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    defaultBranchRef { name }
    pullRequest(number: $number) {
      baseRefName
      timelineItems(first: 20, itemTypes: [BASE_REF_CHANGED_EVENT, AUTOMATIC_BASE_CHANGE_SUCCEEDED_EVENT]) {
        nodes {
          ... on BaseRefChangedEvent { previousRefName }
          ... on AutomaticBaseChangeSucceededEvent { oldBase }
        }
      }
    }
  }
}"""


def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          check=True).stdout.strip()


def current_repo():
    """The checkout's (slug, default branch)."""
    if re.search(r"^origin\s+\S*?(?:@|//)[^/:\s]*gitlab[^/:\s]*[/:]", run(["git", "remote", "-v"]), re.M):
        repo = json.loads(run(["glab", "repo", "view", "-F", "json"]))
        return repo["path_with_namespace"], repo["default_branch"]
    repo = json.loads(run(["gh", "repo", "view", "--json", "nameWithOwner,defaultBranchRef"]))
    return repo["nameWithOwner"], repo["defaultBranchRef"]["name"]


def stack_branches(repo_url, number, branch, commits):
    """The other branches of the PR's stack.

    GitHub moves a stacked PR's base to the default branch once the PR below it merges, so its
    earlier bases count too. A PR stacked on this one names this branch as its base while this PR is
    open, with none of this PR's commits in its own list; once moved to the default branch, it lists
    them.
    """
    host, owner, name = repo_url.split("/")[-3:]
    repo = json.loads(run(["gh", "api", "graphql", "--hostname", host, "-f", f"query={BASES_QUERY}",
                           "-f", f"owner={owner}", "-f", f"name={name}", "-F", f"number={number}"]))
    repo = repo["data"]["repository"]
    branches = {repo["pullRequest"]["baseRefName"]}
    branches |= {e.get("previousRefName") or e.get("oldBase")
                 for e in repo["pullRequest"]["timelineItems"]["nodes"]}
    find = ["gh", "pr", "list", "-R", repo_url, "--state", "all"]
    branches |= {p["headRefName"] for p in json.loads(run([*find, "--base", branch, "--json", "headRefName"]))}
    for first in commits[:1]:
        holders = json.loads(run([*find, "--search", first["oid"], "--json", "headRefName,commits"]))
        branches |= {p["headRefName"] for p in holders if any(c["oid"] == first["oid"] for c in p["commits"])}
    return sorted(branches - {branch, repo["defaultBranchRef"]["name"]})


def parse_url(url):
    m = re.match(r"(https://[^/]+/(.+?))/(-/merge_requests|pull)/(\d+)", url)
    if not m:
        raise SystemExit(f"review_miss: not a pull request or merge request URL: {url}")
    return m


def read_pr(url):
    """The PR at `url`, in one shape for both forges."""
    m = parse_url(url)
    repo_url, slug, kind, number = m.groups()
    if kind == "pull":
        pr = json.loads(run(["gh", "pr", "view", m.group(0), "--json",
                             "title,body,additions,deletions,headRefName,commits"]))
        size = f"+{pr['additions']} / -{pr['deletions']} lines, {len(pr['commits'])} commits"
        body, branch, tab = pr["body"], pr["headRefName"], "changes"
        stack = stack_branches(repo_url, number, branch, pr["commits"])
    else:
        pr = json.loads(run(["glab", "mr", "view", number, "-R", repo_url, "-F", "json"]))
        size = f"{pr['changes_count']} files changed"
        body, branch, tab = pr["description"], pr["source_branch"], "diffs"
        stack = []
    return {"slug": slug, "number": number, "title": pr["title"], "link": f"{m.group(0)}/{tab}",
            "size": size, "body": body or "", "branch": branch, "stack": stack}


def log_path(slug, branch):
    return os.path.join(LOG_DIR, re.sub(r"[^A-Za-z0-9._-]", "_", f"{slug}__{branch}") + ".jsonl")


def projects(*parts):
    """Paths matching `parts` under any Claude account's projects folder."""
    return glob.glob(os.path.join(HOME, ".claude*", "projects", *parts))


def transcript_dirs(cwd):
    return projects(re.sub(r"[^A-Za-z0-9-]", "-", cwd))


def json_lines(path):
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                yield json.loads(line)
            except ValueError:
                continue


def last_reply(paths):
    """The model, and the text the transcript ends on, from the newest of `paths`.

    A run that stopped on a tool call or an API error (a `<synthetic>` message) has no text. A session
    that moved between Claude accounts leaves its older transcript behind, so the newest is the live one.
    """
    model = text = None
    for entry in json_lines(max(paths, key=os.path.getmtime)) if paths else ():
        if entry.get("type") != "assistant":
            continue
        message, text = entry["message"], None
        if message.get("model") != "<synthetic>":
            model = message.get("model")
            text = "\n".join(b["text"] for b in message["content"] if b.get("type") == "text")
    return model, text


def read_log(path):
    if not os.path.exists(path):
        return []
    return [e for e in json_lines(path) if isinstance(e, dict) and {"kind", "at", "cwd", "text"} <= e.keys()]


def pr_record(pr):
    """The PR's notes and reviews in time order, each with the `branch` whose log holds it."""
    entries = [{**e, "branch": branch} for branch in [pr["branch"], *pr["stack"]]
               for e in read_log(log_path(pr["slug"], branch))
               if e["kind"] in (KINDS if branch == pr["branch"] else DESIGN_KINDS)]
    return sorted(entries, key=lambda e: datetime.datetime.fromisoformat(e["at"]))


def append(slug, branch, **fields):
    entry = {"at": datetime.datetime.now().astimezone().isoformat(timespec="milliseconds"),
             "cwd": os.getcwd(), **fields}
    os.makedirs(LOG_DIR, exist_ok=True)
    with open(log_path(slug, branch), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


def cmd_log(args):
    slug, default_branch = current_repo()
    branch = run(["git", "rev-parse", "--abbrev-ref", "HEAD"])
    if branch in ("HEAD", default_branch):
        raise SystemExit(f"review_miss: this checkout is on {branch}, not a PR's branch; "
                         "run it from the worktree with the PR's branch checked out")
    if args.agent:
        model, text = last_reply(projects("*", "*", "subagents", f"agent-{args.agent}.jsonl"))
        if not text:
            raise SystemExit(f"review_miss: no reply found in a transcript of subagent {args.agent}")
    else:
        model, _ = last_reply(projects("*", f"{os.environ.get('CLAUDE_CODE_SESSION_ID')}.jsonl"))
        with open(args.file, encoding="utf-8") as fh:
            text = fh.read()
    append(slug, branch, kind=args.kind, model=model, text=text)
    print(f"logged {args.kind} by {model} for {slug} {branch}")


def fenced(text):
    """`text` in a fence longer than any tilde run inside it, so nothing in it can close the block."""
    fence = "~" * max(5, 1 + max(map(len, re.findall("~+", text)), default=0))
    return [fence, text.strip(), fence, ""]


def build_brief(pr, feedback, entries):
    lines = [
        f"# Review miss: {pr['slug']} PR {pr['number']}",
        "",
        f"Read `{PROCEDURE}` and follow it, using this brief.",
        "",
        "## The reviewer's feedback",
        "",
        *fenced(feedback),
        "## The PR",
        "",
        f"- [{pr['title']}]({pr['link']})",
        f"- {pr['size']}, branch `{pr['branch']}`",
        "",
        "### PR body",
        "",
        pr["body"].strip(),
        "",
        "## The review record",
        "",
    ]
    if not entries:
        lines += ["Nothing was logged for this PR.", ""]
    for e in entries:
        source = "" if e["branch"] == pr["branch"] else f", logged on `{e['branch']}`"
        lines += [f"### {e['kind']} ({e['at']}){source}", "", *fenced(e["text"])]
    dirs = sorted({d for e in entries for d in transcript_dirs(e["cwd"])})
    if dirs:
        lines += ["## Transcript folders", ""] + [f"- `{d}`" for d in dirs] + [""]
    return "\n".join(lines)


def brief_name(slug, number):
    return re.sub(r"[^A-Za-z0-9._-]", "_", f"handoff-review-miss-{slug}-pr{number}-")


def receipts(stem):
    """The receipt `ensure-session.py` left for each session `start_learning` started under `stem` on this computer."""
    return glob.glob(os.path.join(glob.escape(BRIEF_DIR), stem + "*.md.session"))


def start_learning(stem, title, text, work=None):
    """Write `text` as a brief whose file name starts with `stem`, and start the learning session on it. `work` names
    what the session learns from, and one still running on the same work is told to read the new brief instead. Returns
    what the launch printed."""
    os.makedirs(BRIEF_DIR, exist_ok=True)
    brief = os.path.join(BRIEF_DIR, f"{stem}{datetime.datetime.now():%Y%m%d-%H%M%S}.md")
    with open(brief, "w", encoding="utf-8") as fh:
        fh.write(text)
    spawn = os.path.join(CLONE, "plugins", "session-mgr", "skills", "resume-sessions", "scripts", "ensure-session.py")
    cmd = [sys.executable, spawn, "--title", title,
           "--cwd", CLONE, "--brief", brief, "--model", "sonnet", "--keep-open"]
    note = f"{brief}.note"
    if work:
        with open(note, "w", encoding="utf-8") as fh:
            fh.write("There is more to learn from in the work you are on. "
                     f"Read the new brief, {brief.replace(os.sep, '/')}, and take it in place of the one you have.")
        cmd += ["--work", work, "--note", note]
    try:
        return run(cmd)
    except subprocess.CalledProcessError as e:
        if e.returncode == 3:  # a running session took the note
            return e.stdout.strip()
        os.remove(brief)
        raise SystemExit(f"review_miss: the learning session did not start: {(e.stdout or e.stderr or '').strip()}")
    finally:
        if work:
            os.remove(note)


def sessions(url):
    """The receipt of each learning session started on the PR from this computer."""
    _, slug, _, number = parse_url(url).groups()
    return receipts(brief_name(slug, number))


def record(url, feedback):
    """Start the learning session on the PR's brief. Returns what the launch printed."""
    pr = read_pr(url)
    slug, number = pr["slug"], pr["number"]
    return start_learning(brief_name(slug, number), f"Review miss: PR {number} in {slug.split('/')[-1]}",
                          build_brief(pr, feedback, pr_record(pr)))


def cmd_record(args):
    with open(args.feedback_file, encoding="utf-8") as fh:
        print(record(args.pr, fh.read()))


def cmd_miss(args):
    pr = read_pr(args.pr)
    review = next((e for e in pr_record(pr) if e["at"] == args.review and e["kind"] in REVIEWS), None)
    if not review:
        raise SystemExit(f"review_miss: no review is logged at {args.review} for {pr['slug']} PR {pr['number']}")
    with open(args.file, encoding="utf-8") as fh:
        append(pr["slug"], review["branch"], kind="miss", missed_by=review["kind"], model=review.get("model"),
               at=review["at"], text=fh.read())
    print(f"recorded a miss by {review['kind']} on {review.get('model')}")


def cmd_count(args):
    branches, misses = collections.Counter(), collections.Counter()
    for path in glob.glob(os.path.join(LOG_DIR, "*.jsonl")):
        entries = [e for e in read_log(path) if e["at"][:10] >= str(args.since)]
        branches.update({(e["kind"], e.get("model")) for e in entries if e["kind"] in REVIEWS})
        misses.update((e["missed_by"], e.get("model")) for e in entries if "missed_by" in e)
    print(f"{'review':<15}{'model':<28}{'branches':>8}{'misses':>8}")
    for kind, model in sorted(branches | misses, key=str):
        print(f"{kind:<15}{model or 'unknown':<28}{branches[kind, model]:>8}{misses[kind, model]:>8}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    lg = sub.add_parser("log")
    lg.add_argument("--kind", choices=KINDS, required=True)
    source = lg.add_mutually_exclusive_group(required=True)
    source.add_argument("--agent", help="id of the subagent whose final reply is the review")
    source.add_argument("--file")
    rc = sub.add_parser("record")
    rc.add_argument("--pr", required=True, help="the PR's or merge request's URL")
    rc.add_argument("--feedback-file", required=True)
    ms = sub.add_parser("miss")
    ms.add_argument("--pr", required=True, help="the PR's or merge request's URL")
    ms.add_argument("--review", required=True, help="the time in the brief's heading for the review that passed it")
    ms.add_argument("--file", required=True, help="a sentence on what was missed")
    ct = sub.add_parser("count")
    ct.add_argument("--since", type=datetime.date.fromisoformat, default=datetime.date.min, metavar="YYYY-MM-DD")
    args = ap.parse_args(argv)
    {"log": cmd_log, "record": cmd_record, "miss": cmd_miss, "count": cmd_count}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
