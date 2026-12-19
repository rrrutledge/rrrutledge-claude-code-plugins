"""The push half of the review gate: an open PR gets one commit per turn of Russell's.

`verify_gate.py` calls `push_block_reason` for a Bash command that mentions a push. A `git push`
to a branch with an open GitHub PR is denied when:

  * the same command first moves HEAD or adds commits, so what it would push can't be counted;
  * more than one commit would land, leaving out merges and what the base branch already has;
  * no turn of Russell's falls after the later of the PR opening and the newest commit the PR
    branch holds, merges aside, and before the commit being pushed was made. He speaks by typing
    into the session, answering one of its question dialogs, or commenting on or reviewing the
    PR. A turn of his in another session counts when the commit message quotes it on a
    `Russell asked: "<words>"` line and some session's transcript since that commit holds the
    words.

A first push, a branch with no open PR, a delete or tag push, and anything that can't be worked
out all pass. A script that pushes through its own subprocess reaches no hook.
"""

import datetime
import glob
import json
import os
import re
import subprocess
import sys

from verify_gate import _REDIRECTS, command_segments, git_output, resolve_body_path

sys.path.insert(0, os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "send-confidence"))
import code_confidence  # noqa: E402

# Subcommands that change what a later push in the same Bash call would send.
HEAD_MOVERS = {"commit", "reset", "merge", "rebase", "cherry-pick", "revert", "pull", "am",
               "checkout", "switch"}
# `git push` options that take the next token as their value.
VALUE_OPTIONS = {"-o", "--push-option", "--repo", "--receive-pack", "--exec"}
# A push with one of these adds no commit to a PR branch, or isn't a push of one branch.
PASS_OPTIONS = {"--delete", "--dry-run", "--tags", "--all", "--branches", "--mirror", "--prune"}
# Words that run the command after them: `timeout 60 git push`, `then git push`.
WRAPPERS = {"timeout", "env", "time", "nice", "nohup", "if", "elif", "while", "until", "then", "do",
            "else", "{", "!"}
# The words that run the command after them with a repo's pinned tools.
MISE_EXEC = (["mise", "x", "--"], ["mise", "exec", "--"])
# A command that writes a comment or review to a PR, and how soon after it the post appears.
POSTS_ON_PR = re.compile(r"\bgh (pr (comment|review)\b|api\b.*(comments|reviews|replies))")
POST_LAG = datetime.timedelta(minutes=2)
# The fewest words a `Russell asked:` quote needs, so a bare "yes" can't vouch for a commit.
MIN_QUOTE_WORDS = 3


def _git(cwd, *args):
    """A git command's stdout, stripped, or None when it fails."""
    try:
        return git_output(["-C", cwd, *args]).strip()
    except RuntimeError:
        return None


def _command_words(segment):
    """The segment's words minus redirects, leading assignments, and wrappers with their options."""
    words, skip = [], False
    for tok in segment:
        if skip:
            skip = False
        elif tok in _REDIRECTS:
            skip = True
            if words and words[-1].isdigit():
                words.pop()
        else:
            words.append(tok)
    wrapped = False
    while words and (re.match(r"^\w+=", words[0]) or words[0] in WRAPPERS or words[:3] in MISE_EXEC
                     or (wrapped and re.match(r"^(-|\d+(\.\d+)?[smhd]?$)", words[0]))):
        wrapped = True
        words = words[3 if words[:3] in MISE_EXEC else 1:]
    return words


def _directory(path, cwd):
    """The directory `cd <path>` or `git -C <path>` reaches from `cwd`, or None when unknown."""
    if cwd is None:
        return None
    if path == "~" or path.startswith("~/"):
        path = os.path.expanduser(path)
    return resolve_body_path(path, cwd)


def find_pushes(segments, cwd):
    """(directory, push arguments, whether an earlier command moved that directory's HEAD) for each
    `git push` among a command's segments, following `cd` and `git -C`. A push from a directory
    that can't be worked out is left out."""
    pushes, moved = [], set()
    for segment in segments:
        tokens = _command_words(segment)
        if len(tokens) == 2 and tokens[0] == "cd":
            cwd = _directory(tokens[1], cwd)
            continue
        if not tokens or tokens[0].replace("\\", "/").rsplit("/", 1)[-1] not in ("git", "git.exe"):
            continue
        directory, i = cwd, 1
        while i < len(tokens) and tokens[i].startswith("-"):
            if tokens[i] == "-C" and i + 1 < len(tokens):
                directory = _directory(tokens[i + 1], directory)
            i += 2 if tokens[i] in ("-C", "-c") else 1
        if i >= len(tokens) or directory is None or tokens[i] not in HEAD_MOVERS | {"push"}:
            continue
        if tokens[i] == "checkout" and "--" in tokens:  # restores files, HEAD stays
            continue
        # Two spellings of one checkout share its git directory.
        checkout = _git(directory, "rev-parse", "--absolute-git-dir") or directory
        if tokens[i] == "push":
            pushes.append((directory, tokens[i + 1:], checkout in moved))
        else:
            moved.add(checkout)
    return pushes


def push_targets(cwd, args):
    """(remote, source ref, destination branch) for each branch a `git push <args>` updates."""
    words, skip = [], False
    for tok in args:
        if skip:
            skip = False
        elif tok in VALUE_OPTIONS:
            skip = True
        elif tok.startswith("-"):
            cluster = "" if tok.startswith("--") else tok[1:]
            if tok in PASS_OPTIONS or "d" in cluster or "n" in cluster:
                return []
        else:
            words.append(tok)
    current = _git(cwd, "symbolic-ref", "--short", "--quiet", "HEAD")
    remote, refspecs = (words[0], words[1:]) if words else (None, [])
    if remote is None:
        if not current:
            return []
        upstream = _git(cwd, "rev-parse", "--abbrev-ref", f"{current}@{{push}}")
        if upstream and "/" in upstream:
            remote, branch = upstream.split("/", 1)
            return [(remote, current, branch)]
        return [("origin", current, current)]
    targets = []
    for spec in refspecs or ["HEAD"]:
        src, colon, dst = spec.lstrip("+").partition(":")
        dst = dst if colon else src
        if dst == "HEAD":
            dst = current
        if not src or not dst:
            continue
        targets.append((remote, src, dst.removeprefix("refs/heads/")))
    return targets


def _bases(cwd, remote, *names):
    """The remote's default branch and each of `names` there, as far as they exist."""
    refs = [f"refs/remotes/{remote}/{n}" for n in ("HEAD", "main", "master", *names)]
    return [r for r in refs if _git(cwd, "rev-parse", "--verify", "--quiet", r)]


def _new_commits(cwd, source, exclude):
    """The non-merge commits reachable from `source` and from none of `exclude`."""
    out = _git(cwd, "rev-list", "--no-merges", source, "--not", *exclude)
    if out is None:
        raise RuntimeError("git rev-list failed")
    return out.split()


def committed_at(cwd, *revisions):
    """When the newest non-merge commit among `revisions` was committed, or None when there is none."""
    seconds = _git(cwd, "log", "-1", "--no-merges", "--format=%ct", *revisions)
    return datetime.datetime.fromtimestamp(int(seconds), datetime.timezone.utc) if seconds else None


def open_pr(cwd, branch):
    """The open PR for `branch`, or None when there is none or GitHub can't be asked."""
    r = subprocess.run(
        ["gh", "pr", "view", branch, "--json",
         "url,state,createdAt,author,comments,reviews,baseRefName"],
        cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    if r.returncode != 0:
        return None
    pr = json.loads(r.stdout)
    return pr if pr.get("state") == "OPEN" else None


def quote_is_his(messages, after):
    """True when a `Russell asked:` line in the commit messages quotes words that some session's
    transcript shows him typing or picking after `after`."""
    quotes = [" ".join(q.split()).lower() for q in code_confidence.ASKED_RE.findall(messages)]
    quotes = [q for q in quotes if len(q.split()) >= MIN_QUOTE_WORDS]
    if not quotes:
        return False
    pattern = os.path.join(os.path.expanduser("~"), ".claude*", "projects", "*", "*.jsonl")
    for path in glob.glob(pattern):
        try:
            if os.path.getmtime(path) <= after.timestamp():
                continue
            for _at, text in code_confidence.said_in_transcript(path, after):
                said = " ".join(text.split()).lower()
                if any(q in said for q in quotes):
                    return True
        except OSError:  # a transcript cleaned up since it was listed
            continue
    return False


def session_post_times(session_id):
    """When the session ran a command that posts a comment or review on a PR."""
    pattern = os.path.join(os.path.expanduser("~"), ".claude*", "projects", "*", f"{session_id}.jsonl")
    times = []
    for path in glob.glob(pattern):
        for line in code_confidence.sc._transcript_lines(path, None):
            if b'"tool_use"' not in line or not POSTS_ON_PR.search(line.decode("utf-8", errors="replace")):
                continue
            entry = json.loads(line)
            content = (entry.get("message") or {}).get("content")
            if any(b.get("type") == "tool_use" and POSTS_ON_PR.search(str(b.get("input", {}).get("command")))
                   for b in content if isinstance(b, dict)):
                times.append(code_confidence.sc._parse_ts(entry.get("timestamp")))
    return times


def his_pr_words(pr, session_id):
    """When he commented on or reviewed the PR. The session posts under his login, so what appears
    right after it ran a posting command is the session's own."""
    posted = session_post_times(session_id)
    return [at for at in code_confidence.spoke_on_pr(pr)
            if not any(run <= at <= run + POST_LAG for run in posted)]


def target_block_reason(cwd, remote, source, branch, moved, session_id):
    """Why the push of `source` to `remote`'s `branch` is denied, or None."""
    tracking = f"refs/remotes/{remote}/{branch}"
    if not _git(cwd, "rev-parse", "--verify", "--quiet", tracking):
        return None
    if not moved and not _new_commits(cwd, source, [tracking, *_bases(cwd, remote)]):
        return None
    pr = open_pr(cwd, branch)
    if not pr:
        return None
    head = f"Blocked: {pr['url']} is open, and an open PR gets one commit per turn of Russell's.\n"
    if moved:
        return head + ("This command changes HEAD before it pushes, so what would land can't be "
                       "counted. Run the push as its own command.")
    bases = _bases(cwd, remote, pr.get("baseRefName") or "main")
    commits = _new_commits(cwd, source, [tracking, *bases])
    if not commits:
        return None
    if len(commits) > 1:
        return head + (
            f"This push would land {len(commits)} commits. Squash them into one (`git reset --soft "
            f"{remote}/{branch}` and one commit; when the range holds a merge of the base branch, "
            "keep the merge and squash the commits after it), then push as its own command.")
    # His turn has to fall after what the PR already holds was committed, and before the commit
    # being pushed was: a message he typed while the last round was still being worked counts for
    # the next one, and a commit held from before his message is re-committed to join its round.
    opened = code_confidence.sc._parse_ts(pr["createdAt"])
    remote_work = committed_at(cwd, tracking, "--not", *bases)
    since = max(opened, remote_work) if remote_work else opened
    said = code_confidence.spoke_in_session(session_id, since)
    if said is None:
        return None
    until = committed_at(cwd, commits[0]) + datetime.timedelta(seconds=1)  # git drops the fraction
    if any(since < at <= until for at in said + his_pr_words(pr, session_id)):
        return None
    messages = _git(cwd, "log", "-1", "--format=%B", commits[0]) or ""
    if quote_is_his(messages, since):
        return None
    return head + (
        "No turn of his falls between the last commit on the PR and this one. Keep the commit "
        "local. In your reply, say what it changes, and that it isn't on the PR yet: `ship it` "
        "includes it, the Merge button leaves it out. After his next message, squash it with that "
        "round's work, or `git commit --amend --no-edit` when there is none, then push. A fix for "
        "a build you broke waits the same way.\n"
        "When he asked for this change in another session, put his words in the commit message "
        f"on their own line, `Russell asked: \"<at least {MIN_QUOTE_WORDS} of his words, "
        "exactly>\"`, and push again.")


def push_block_reason(command, cwd, session_id):
    """The deny reason for the first push in `command` that an open PR's rule stops, else None."""
    for directory, args, moved in find_pushes(command_segments(command) or [], cwd):
        try:
            for remote, source, branch in push_targets(directory, args):
                reason = target_block_reason(directory, remote, source, branch, moved, session_id)
                if reason:
                    return reason
        except Exception:
            continue
    return None
