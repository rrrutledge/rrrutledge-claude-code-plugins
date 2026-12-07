"""Keep each branch's review record, and turn a miss Russell found into a learning-session brief.

    python review_miss.py log --kind <kind> --file <reply file> [--branch <b>]
    python review_miss.py record --pr <n> --feedback-file <file> [--repo <owner/repo>]

`log` appends one entry to the branch's record under ~/.claude/review-log/: the kind
(`design-note`, `design-review`, `correctness`, `lean`), the text of the file, the time, and the
working directory, which locates the session's transcript folder. The branch defaults to the
current one, and the repo is read from the `origin` remote.

`record` reads the PR from GitHub, joins it with that branch's record and Russell's feedback, writes
a brief under ~/.claude/review-miss/, and prints the spawn command for the learning session that
follows `learn-from-miss.md`, rooted in the plugins repo clone under ~/Dev. The brief carries the PR link, size, and body, Russell's words, every
logged entry in order, and the transcript folder of each session that logged one.
"""
import argparse
import datetime
import glob
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(HERE)
HOME = os.path.expanduser("~")
LOG_DIR = os.path.join(HOME, ".claude", "review-log")
BRIEF_DIR = os.path.join(HOME, ".claude", "review-miss")
KINDS = ("design-note", "design-review", "correctness", "lean")


def git(args, cwd=None):
    return subprocess.run(["git"] + args, cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def repo_slug(url):
    m = re.search(r"github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?/?$", url)
    if not m:
        raise SystemExit(f"review_miss: can't read a GitHub owner/repo from {url!r}")
    return f"{m.group(1)}/{m.group(2)}"


def log_path(slug, branch):
    name = re.sub(r"[^A-Za-z0-9._-]", "_", f"{slug}__{branch}")
    return os.path.join(LOG_DIR, name + ".jsonl")


def transcript_dir(cwd):
    return os.path.join(HOME, ".claude", "projects", re.sub(r"[^A-Za-z0-9-]", "-", cwd))


def read_log(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def cmd_log(args):
    slug = repo_slug(git(["remote", "get-url", "origin"]))
    branch = args.branch or git(["rev-parse", "--abbrev-ref", "HEAD"])
    with open(args.file, encoding="utf-8") as fh:
        text = fh.read()
    entry = {
        "kind": args.kind,
        "at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "cwd": os.getcwd(),
        "text": text,
    }
    os.makedirs(LOG_DIR, exist_ok=True)
    with open(log_path(slug, branch), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")
    print(f"logged {args.kind} for {slug} {branch}")


def spawn_script():
    sibling = os.path.join(SKILL_DIR, "..", "..", "..", "session-mgr", "skills", "resume-sessions",
                           "scripts", "spawn-session.py")
    if os.path.exists(sibling):
        return os.path.normpath(sibling)
    pattern = os.path.join(HOME, ".claude", "plugins", "cache", "*", "session-mgr", "*", "skills",
                           "resume-sessions", "scripts", "spawn-session.py")
    found = glob.glob(pattern)
    if not found:
        return "<session-mgr>/skills/resume-sessions/scripts/spawn-session.py"

    def version(path):
        parts = path.replace("\\", "/").split("/session-mgr/")[1].split("/")[0]
        return tuple(int(p) if p.isdigit() else 0 for p in parts.split("."))

    return max(found, key=version)


def build_brief(pr, slug, feedback, entries):
    lines = [
        f"# Review miss: {slug} PR {pr['number']}",
        "",
        f"Read `{os.path.join(SKILL_DIR, 'learn-from-miss.md')}` and follow it, using this brief.",
        "",
        "## Russell's feedback",
        "",
        feedback.strip(),
        "",
        "## The PR",
        "",
        f"- [{pr['title']}]({pr['url']}/changes)",
        f"- +{pr['additions']} / -{pr['deletions']} lines, {len(pr.get('commits') or [])} commits, "
        f"branch `{pr['headRefName']}`",
        "",
        "### PR body",
        "",
        (pr.get("body") or "").strip(),
        "",
        "## The review record",
        "",
    ]
    if not entries:
        lines += ["Nothing was logged for this branch.", ""]
    for e in entries:
        lines += [f"### {e['kind']} ({e['at']})", "", e["text"].strip(), ""]
    dirs = sorted({transcript_dir(e["cwd"]) for e in entries})
    if dirs:
        lines += ["## Transcript folders", ""] + [f"- `{d}`" for d in dirs] + [""]
    return "\n".join(lines)


def cmd_record(args):
    slug = args.repo or repo_slug(git(["remote", "get-url", "origin"]))
    out = subprocess.run(
        ["gh", "pr", "view", str(args.pr), "-R", slug, "--json",
         "number,title,url,body,additions,deletions,headRefName,commits"],
        capture_output=True, text=True, check=True).stdout
    pr = json.loads(out)
    with open(args.feedback_file, encoding="utf-8") as fh:
        feedback = fh.read()
    entries = read_log(log_path(slug, pr["headRefName"]))
    os.makedirs(BRIEF_DIR, exist_ok=True)
    brief = os.path.join(BRIEF_DIR, re.sub(r"[^A-Za-z0-9._-]", "_", f"{slug}-pr{pr['number']}") + ".md")
    with open(brief, "w", encoding="utf-8") as fh:
        fh.write(build_brief(pr, slug, feedback, entries))
    print(f"brief: {brief}")
    print(f'spawn: python "{spawn_script()}" --title "Review miss: {slug.split("/")[1]} PR {pr["number"]}" '
          f'--cwd "{plugins_clone()}" --brief "{brief}" --model opus')


def plugins_clone():
    for path in (os.path.join(HOME, "Dev", "rrrutledge", "rrrutledge-claude-code-plugins"),
                 os.path.join(SKILL_DIR, "..", "..", "..", "..")):
        if os.path.exists(os.path.join(path, ".git")):
            return os.path.normpath(path)
    return "<plugins repo clone>"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    lg = sub.add_parser("log")
    lg.add_argument("--kind", choices=KINDS, required=True)
    lg.add_argument("--file", required=True)
    lg.add_argument("--branch")
    rc = sub.add_parser("record")
    rc.add_argument("--pr", type=int, required=True)
    rc.add_argument("--feedback-file", required=True)
    rc.add_argument("--repo")
    args = ap.parse_args(argv)
    {"log": cmd_log, "record": cmd_record}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
