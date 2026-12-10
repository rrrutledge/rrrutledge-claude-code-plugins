#!/usr/bin/env python3
"""Review gate - nothing reaches Russell until a fresh review has run on that exact content.

Writing cannot reach him until a writing-review pass has run against it, and code cannot
reach him in a PR until a code review (git-workflow's pr-code-review skill) has run against
it. Each review flow proves it ran by minting a receipt keyed to a hash of the reviewed file
and tagged with its kind ("prose" or "code"); this hook, at the moment the work would reach
him, recomputes that hash and blocks unless a fresh receipt of the right kind exists.

Two surfaces reach Russell, and the hook gates both against one receipt store:

  * An outward message reaches him when a stage command puts it where he'll send it. The
    gate keys on the body FILE that command passes (gmail.js / mail.js / slack.js /
    teams-chat.js --body-file; ms-rest outlook-mail.js --json; a browser-chauffeur composer's
    declared --body-file).
  * A PR reaches him when it opens: a PR exists for him to read as a human on the Files
    Changed tab, so every review runs before it opens. The gate fires on
    `gh pr create` (a draft counts; Russell reviews drafts there), computes the PR diff
    itself, classifies each changed file as prose, code, or neither, and denies once,
    listing every unreviewed file of either kind. It does NOT fire on `gh pr ready` or
    `gh pr merge`, which act on an already-open PR he has already seen - readying and
    merging are the time-to-merge step, not a fresh reaches-Russell moment.

Six modes in one file (single source of truth for the hash + receipt layout, so the
minting side and the gating side can never drift apart):

  * hook mode  - no args, reads a PreToolUse payload on stdin. Vetoes (deny) a stage
                 command whose body file has no fresh receipt, or a PR-open whose changed
                 prose or code files have no fresh receipt of their kind; defers otherwise.
  * mint <f>.. - a review flow's final step: hash each file, write its receipt. `--kind code`
                 marks a code review (default prose); `--pending [--base/--head]` in
                 place of files mints every file of that kind the PR gate would deny. Optional `--rule-coverage <1-5>` and
                 `--uncertain-spots-file <file>` record the final writing-review round's
                 rating and unsettled spots on the receipt, for scoring.
  * pending [gh pr create args]
               - list the branch's files the PR gate would deny, as `<kind>: <path>` lines.
  * check <f>  - exit 0 if <f> has a fresh receipt (or is a pure reaction), else exit 1.
                 For surfaces the hook can't see (the Teams composer), where the flow
                 asserts the receipt itself rather than a stage command triggering the gate.
  * stage <f> --meta <m.json>
               - the hook's stage recording, for a script that sends from inside itself
                 where the hook can't see it: logs the stage and scores it before returning.
  * post       - PostToolUse mode, reads the payload on stdin: records a PR that a
                 `gh pr create` just opened for ship confidence. Never decides anything.

The gate is also the one place send-confidence
(`plugins/document-authoring/send-confidence/send_confidence.py`) scores a draft. For every
message stage it lets through, the hook appends a `staged` event (the body hash, the channel
and recipient the command carries, the session id) to the send-confidence log, and when that
hash has no `scored` row yet it launches a detached scorer and returns at once. The scorer
takes the reviewer's rule coverage and uncertain spots off the receipt and the ask and inputs
from the session transcript the payload names. Both steps are fail-open and add no API call to
the hook itself; the score never surfaces per draft, only in the weekly trend.
A PR is scored the same way, as a code draft, by `send-confidence/code_confidence.py`, once it
has opened: the `post` mode, a PostToolUse hook, hands it the URL a `gh pr create` printed, and
a detached scorer reads the PR from GitHub and the ask from the transcript.
`SEND_CONFIDENCE_AUTO=off` switches all of it off.

Why the binding is exact: the reviewer reviews a file, the flow mints on that file, and the
gate rehashes that same file - the message body the stage command consumes, or the
working-tree markdown file the PR diff names. Hashing the file's content matches on both
sides with no per-format normalization. Edit the file and the hash changes, so a stale
review can't satisfy the gate. The receipt attests that a review ran, not that it was clean
- the writer's standing-to-disagree is preserved; this enforces process, not verdict.

The hook is a pure veto: it only ever denies or defers, never approves, so it composes
with safe-compounds without granting anything. On any internal error it defers (fail-open)
- it must never be the mysterious reason a legitimate stage or PR fails; its job is catching
the common case of no review at all, and the deny message always spells out the fix.
A direct send (DIRECT_SEND_VERBS) is the one exception: it posts with no draft for Russell
to catch, so when the gate can't tie it to the exact file it posts - another command in the
same Bash call, a body path it can't resolve, a missing file - it denies and says how
to write the send so it can be checked. Every stage command in a compound command is gated,
not just the first.
"""

import sys
import os
import re
import json
import time
import shlex
import hashlib
import functools
import datetime
import subprocess

RECEIPT_DIR = os.environ.get("WRITING_REVIEW_RECEIPT_DIR") or os.path.expanduser(
    "~/.claude/writing-review/receipts"
)
TTL_SECONDS = 24 * 3600

# Known stage commands, keyed by script basename. A command is a stage command when it
# names one of these scripts, carries one of its compose verbs, and supplies its body flag.
# Send-of-a-staged-draft (gmail --send-draft, outlook-mail send-draft, slack.js --send-draft) carries no body and
# is intentionally absent - a draft the session staged was gated at stage time, any edit in it is
# Russell's own, and the send is his explicit act. ms-graph --send-self composes fresh into a body file, so it is
# gated like a stage. slack.js --send and teams-chat.js send carry the body they post (like
# --send-self) rather than referencing an already-gated draft - so they are gated here, and
# the receipt binds the reviewed bytes each one posts. slack.js --create-draft stages a server-side draft
# from a body file, so it is gated like any other stage.
STAGE_SCRIPTS = {
    "gmail.js": {"verbs": {"--reply", "--draft-new"}, "body_flag": "--body-file"},
    "mail.js": {"verbs": {"--reply", "--draft-new", "--send-self"}, "body_flag": "--body-file"},
    "outlook-mail.js": {"verbs": {"create-draft", "create-reply"}, "body_flag": "--json"},
    "slack.js": {"verbs": {"--send", "--create-draft"}, "body_flag": "--body-file"},
    "teams-chat.js": {"verbs": {"send"}, "body_flag": "--body-file"},
}

# Native Gmail connector compose/send verbs. Staging Russell's mail this way bypasses both
# this gate and the gmail skill's signature/threading handling, so it is denied outright
# with a redirect. Read-only Gmail verbs (search/get/list/label/...) are untouched.
GMAIL_MCP_WRITE = {
    "mcp__claude_ai_Gmail__create_draft",
    "mcp__claude_ai_Gmail__update_draft",
    "mcp__claude_ai_Gmail__reply",
    "mcp__claude_ai_Gmail__forward",
    "mcp__claude_ai_Gmail__send_message",
}


# --- shared hash + receipt layout (used identically by hook, mint, and check) ---

def normalize(raw):
    """The canonical text both sides hash, from a file's bytes. Line endings are unified
    and surrounding whitespace trimmed so a stray CRLF or trailing newline can't split a
    genuine match; nothing else is altered, so any content change moves the hash."""
    text = raw.decode("utf-8", errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()


def normalized_text(path):
    with open(path, "rb") as fh:
        return normalize(fh.read())


def content_hash(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def has_prose(text):
    """A body with no alphabetic character is a pure emoji/symbol reaction (a bare 👍),
    which has no prose to review and is exempt from the gate."""
    return re.search(r"[A-Za-z]", text) is not None


def receipt_path(h):
    return os.path.join(RECEIPT_DIR, h + ".json")


def receipt_kinds(receipt):
    """Which reviews a receipt attests to: "prose" (writing-review) and/or "code"
    (pr-code-review). A receipt minted before kinds existed is a writing-review receipt."""
    return receipt.get("kinds") or ["prose"]


def fresh_receipt(h):
    """The receipt for content hash `h` if one exists within the TTL, else None."""
    path = receipt_path(h)
    if not os.path.isfile(path):
        return None
    if (time.time() - os.path.getmtime(path)) > TTL_SECONDS:
        return None
    return read_receipt(h)


def has_fresh_receipt(h, kind="prose"):
    receipt = fresh_receipt(h)
    return receipt is not None and kind in receipt_kinds(receipt)


# --- command parsing ---

_SHELL_PUNCTUATION = "();<>|&\n"

# Punctuation runs that redirect a stream inside one command rather than end it.
_REDIRECTS = {">", ">>", "<", "<<", "<<<", ">&", "<&", "&>", "&>>", ">|", "<>"}


def strip_comments(command):
    """`command` with its bash comments removed: a `#` that is unquoted and starts a word
    runs to the end of its line, newline kept. A `#` inside a word (`--channel=#general`),
    in quotes, or escaped is literal."""
    out, quote, i = [], None, 0
    while i < len(command):
        c = command[i]
        if c == "\\" and quote != "'":
            out.append(command[i:i + 2])
            i += 2
            continue
        if quote:
            quote = None if c == quote else quote
        elif c in "'\"":
            quote = c
        elif c == "#" and (i == 0 or command[i - 1] in " \t\n;&|()"):
            while i < len(command) and command[i] != "\n":
                i += 1
            continue
        out.append(c)
        i += 1
    return "".join(out)


def command_segments(command):
    """The simple commands in `command`, as one token list each, split wherever the shell
    starts a new command: `;`, `&&`, `||`, `|`, `&`, a newline, or a subshell paren, glued to a
    word or not, after bash comments are stripped. Returns None when the command doesn't
    parse (an unbalanced quote, or quoting bash accepts and shlex doesn't)."""
    lexer = shlex.shlex(strip_comments(command), posix=True,
                        punctuation_chars=_SHELL_PUNCTUATION)
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    segments, current = [], []
    try:
        for tok in lexer:
            if tok and all(c in _SHELL_PUNCTUATION for c in tok) and tok not in _REDIRECTS:
                if current:
                    segments.append(current)
                current = []
            else:
                current.append(tok)
    except ValueError:
        return None
    if current:
        segments.append(current)
    return segments


def find_stages(segments):
    """Every stage command among a command's `segments`, in order, as {"script", "verb",
    "args", "tokens", "body_path", "alone"}. `script` is None for a browser-chauffeur
    composer run, and `alone` says it is the Bash call's only command.

    Two shapes count as a stage command. A named script (a `STAGE_SCRIPTS` entry)
    carrying its compose verb and body flag is one. A browser-chauffeur
    composer run is the other: a `--cdp-port` browser session that declares the message it
    will type via `--body-file`. The Teams composer types into a web page rather
    than into a script argument, so message-draft routes its body through a declared file,
    which is what lets this gate reach it the same way it reaches mail. A browser-chauffeur
    run that carries no `--body-file` (a screenshot, a scrape) is not a stage command and
    passes straight through."""
    stages = []
    for tokens in segments:
        stage = _segment_stage(tokens)
        if stage:
            stages.append({**stage, "tokens": tokens, "alone": len(segments) == 1})
    return stages


# Programs that run text they are handed as a command: shells and interpreters, plus `eval`
# and `xargs`, which always run their arguments.
_RUNNERS = {"bash", "sh", "zsh", "dash", "ksh", "pwsh", "powershell", "cmd", "node",
            "python", "python3", "py", "perl", "ruby"}

# A runner's flag that makes its next argument the command to run: `bash -c` / `-lc`,
# `node -e` / `-p` / `--eval`, `cmd /c` / `/k`, `pwsh -Command`.
_RUNS_STRING_FLAG = re.compile(
    r"^(-[a-z]*c[a-z]*|-e|-p|--eval(=.*)?|--print(=.*)?|//?[ck]|-command)$", re.I | re.S)


def hidden_direct_send(command, segments):
    """True when `command` names a direct send the segment parse can't vouch for: the whole
    command failed to parse; `eval`, `xargs`, or a runner's command-string flag (`bash -c`)
    runs text that names one; a runner is handed one as a here-string; or a bare runner reads
    its commands from a pipe in a call that names one."""
    def names_send(text):
        return any(re.search(rf"(?<![\w.-]){re.escape(script)}\b.*?(?<![\w-])"
                             rf"{re.escape(verb)}(?![\w-])", text, re.S | re.I)
                   for script, verb in DIRECT_SEND_VERBS)
    if segments is None:
        return names_send(command)
    for tokens in segments:
        runner = tokens[0].replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe")
        if runner in ("eval", "xargs") or (
                runner in _RUNNERS and any(_RUNS_STRING_FLAG.match(t) for t in tokens[1:])):
            if names_send(" ".join(tokens)):
                return True
        elif runner in _RUNNERS:
            if "<<<" in tokens and names_send(" ".join(tokens)):
                return True
            if all(t.startswith("-") for t in tokens[1:]) and names_send(command):
                return True
    return False


def _segment_stage(tokens):
    """The segment's stage, if it runs one. A direct-send verb anywhere in the arguments
    makes it a direct send whatever else is there (slack.js sends on `--send` even beside
    `--create-draft`), and `--verb=value` counts as the verb, as the scripts read it. A direct
    send with no literal body value (`--body-file <(...)`, xargs supplying it) still counts,
    with body_path None, so the gate denies it rather than missing it."""
    for i, tok in enumerate(tokens):
        base = tok.replace("\\", "/").rsplit("/", 1)[-1].lower()
        spec = STAGE_SCRIPTS.get(base)
        if not spec:
            continue
        rest = tokens[i + 1:]
        verbs = [t.split("=", 1)[0] for t in rest if t.split("=", 1)[0] in spec["verbs"]]
        if not verbs:
            continue
        verb = next((v for v in verbs if (base, v) in DIRECT_SEND_VERBS), verbs[0])
        path = extract_flag_value(rest, spec["body_flag"])
        if path or (base, verb) in DIRECT_SEND_VERBS:
            return {"script": base, "verb": verb, "args": rest, "body_path": path}
    if any(t == "--cdp-port" or t.startswith("--cdp-port=") for t in tokens):
        path = extract_flag_value(tokens, "--body-file")
        if path:
            return {"script": None, "verb": None, "args": tokens, "body_path": path}
    return None


def resolve_body_path(path, cwd):
    """The absolute path the shell hands the stage script for `path`, or None when the gate
    can't know it: a shell variable, command substitution, or glob the shell expands at run
    time, stdin (`-`), a leading `~` (bash expands it in `--flag ~/x` but not `--flag=~/x`,
    and the parsed token no longer says which form it came from), or on Windows a POSIX path
    Git Bash maps somewhere the gate can't see. Git Bash's `/c/...` drive form becomes
    `C:/...`, matching what node receives after MSYS converts it."""
    if not path or path == "-" or path.startswith("~") or any(c in path for c in "$`*?["):
        return None
    if os.name == "nt" and path.startswith("/"):
        drive = re.match(r"^/([a-zA-Z])(/|$)", path)
        if not drive:
            return None
        path = f"{drive.group(1).upper()}:/{path[3:]}"
    if not os.path.isabs(path):
        path = os.path.join(cwd, path)
    return os.path.normpath(path)


def extract_flag_value(tokens, flag):
    """Read a flag value in either `--flag=value` or `--flag value` form."""
    prefix = flag + "="
    for j, tok in enumerate(tokens):
        if tok == flag and j + 1 < len(tokens):
            return tokens[j + 1]
        if tok.startswith(prefix):
            return tok[len(prefix):]
    return None


# --- PR gate: a PR's prose and code reach Russell when it opens ---

# A control operator ends the previous command, so a `gh` right after one is a fresh
# command rather than an argument. shlex keeps these as their own tokens, so a quoted
# "gh pr create" inside another command (a grep pattern, an echo) stays one token and
# never matches - it is not at a command position.
_COMMAND_BOUNDARIES = {"&&", "||", ";", "|", "(", "{"}


def find_gh_pr_action(command):
    """Return ('create', args_after_the_verb) if `command` opens a PR, else None. Only a
    `gh pr create` at a command position counts. `gh pr ready` and `gh pr merge` act on an
    already-open PR - its diff reached Russell when it was created - so the create is the
    one moment gated here."""
    try:
        tokens = shlex.split(command, posix=True)
    except ValueError:
        return None
    for i, tok in enumerate(tokens):
        if tok != "gh":
            continue
        if i > 0 and tokens[i - 1] not in _COMMAND_BOUNDARIES:
            continue
        rest = tokens[i + 1:]
        if len(rest) >= 2 and rest[0] == "pr" and rest[1] == "create":
            return rest[1], rest[2:]
    return None


# Extensions of languages a person writes program logic in. Data and config formats (JSON,
# YAML, TOML, INI, lockfiles) are deliberately absent: they carry no logic that a
# correctness, dead-code, or smallest-change review can judge.
CODE_EXTENSIONS = {
    ".py", ".pyw", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".vue", ".svelte",
    ".ps1", ".psm1", ".sh", ".bash", ".zsh", ".bat", ".cmd",
    ".go", ".rs", ".java", ".kt", ".scala", ".groovy", ".dart", ".cs", ".rb", ".php",
    ".swift", ".lua", ".r", ".c", ".h", ".cpp", ".hpp", ".sql", ".tf",
    ".html", ".css", ".scss",
}

# Build files whose fixed name, rather than an extension, marks them as program logic.
CODE_FILENAMES = {"makefile", "dockerfile", "justfile"}

# A tool's generated-file header: a comment line that opens with `@generated`, or opens by
# saying the file was generated and goes on to say not to edit it. Such a file has no
# author to hold to the review's checks.
GENERATED_HEADER = re.compile(
    r"^\W*(@generated\b|(code )?generated (by|from)\b.*\bdo not edit)", re.IGNORECASE)


def classify_changed_file(rel_path, read_text):
    """Which review a changed file in a PR diff needs: "prose", "code", or None.

    `read_text()` returns the file's content; it is called only when the path alone leaves
    the kind open, so most files in a large diff are never read.

    The test: a file is prose when it is markdown that ships in Russell's voice, and code
    when a person wrote program logic in it - a source-language or build file, or an
    extensionless script with a shebang - and it does not carry a generated-file header.
    Everything else (data, config, lockfiles, binaries, generated output) has nothing
    either review can judge.

    `.tmp/` (plans, specs, handoffs, scratch) and a top-level `handoffs/` directory are
    change-explanations, not shipped artifacts, so neither review applies there. A commit
    message and a PR body are change-explanations too, and never appear as files in a diff,
    so they need no exclusion here."""
    p = rel_path.replace("\\", "/")
    segments = p.split("/")
    if ".tmp" in segments or segments[0] == "handoffs":
        return None
    if p.lower().endswith(".md"):
        return "prose"
    name = segments[-1].lower()
    ext = os.path.splitext(name)[1]
    if ext not in CODE_EXTENSIONS and name not in CODE_FILENAMES and ext != "":
        return None
    text = read_text()
    if ext == "" and name not in CODE_FILENAMES and not text.startswith("#!"):
        return None
    if any(GENERATED_HEADER.search(line) for line in text.splitlines()[:5]):
        return None
    return "code"


def git_output(args):
    """Run a git command in the current working directory and return its stdout, raising on
    any non-zero exit so the caller can fail open."""
    result = subprocess.run(
        ["git", *args], cwd=os.getcwd(), capture_output=True, text=True, encoding="utf-8",
        errors="replace"
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or f"git {args[0]} failed")
    return result.stdout


def _ref_exists(ref):
    try:
        git_output(["rev-parse", "--verify", "--quiet", ref])
        return True
    except Exception:
        return False


def normalize_repo(value):
    """Reduce a repo reference to a lowercase `owner/repo` slug, or None if it doesn't look
    like one. Handles every shape `gh --repo` accepts and every shape a git remote URL takes:
    bare `owner/repo` shorthand, gh's `[HOST/]owner/repo`, an https URL, and an scp-style ssh
    URL (`git@github.com:owner/repo.git`). The host is dropped so an https flag value matches
    an ssh remote for the same repo; the trailing `.git` and any surrounding slashes are
    stripped, and the last two path segments are taken as owner and repo."""
    if not value:
        return None
    v = value.strip()
    scp = re.match(r"^[^@/]+@[^:/]+:(.+)$", v)
    if scp:
        v = scp.group(1)
    else:
        v = re.sub(r"^[a-zA-Z][a-zA-Z0-9+.\-]*://", "", v)
    if v.endswith(".git"):
        v = v[:-4]
    parts = [p for p in v.split("/") if p]
    if len(parts) < 2:
        return None
    owner, repo = parts[-2], parts[-1]
    if not owner or not repo:
        return None
    return f"{owner.lower()}/{repo.lower()}"


def cwd_repo_slugs():
    """Normalized `owner/repo` slugs for every git remote of the cwd's repo, empty on any
    failure (not a repo, no remotes, git error) so the caller fails open."""
    try:
        out = git_output(["remote", "-v"])
    except Exception:
        return set()
    slugs = set()
    for line in out.splitlines():
        cols = line.split()
        if len(cols) >= 2:
            slug = normalize_repo(cols[1])
            if slug:
                slugs.add(slug)
    return slugs


def repo_flag_targets_other_repo(args):
    """True when a `--repo`/`-R` flag names a repo other than the cwd's own - the only case
    where the cwd diff would gate the wrong repo's files, so the PR gate must defer. Absent
    the flag, or when it names this same repo (matching any of the cwd's remotes), returns
    False so the gate runs on the cwd diff. Fails toward deferring (True) when the flag is
    present but the flag value can't be parsed or the cwd's own repo can't be resolved, so an
    unverifiable target never gates possibly-wrong prose."""
    value = extract_flag_value(args, "--repo") or extract_flag_value(args, "-R")
    if not value:
        return False
    target = normalize_repo(value)
    if not target:
        return True
    own = cwd_repo_slugs()
    if not own:
        return True
    return target not in own


def resolve_pr_base(args):
    """The ref the PR diffs against, matching what GitHub shows. `gh pr create --base <b>`
    diffs against the branch <b> on the remote, so a named base resolves to its
    remote-tracking ref (`origin/<b>`) when that exists, falling back to a local branch of
    that name only when there is no remote - this is what keeps the gate honest when the
    local `main` lags `origin/main`. With no --base, use the remote's default branch. Returns
    None when nothing resolves (fail-open)."""
    name = extract_flag_value(args, "--base") or extract_flag_value(args, "-B")
    if name:
        for candidate in (f"origin/{name}", name):
            if _ref_exists(candidate):
                return candidate
        return None
    try:
        ref = git_output(["rev-parse", "--abbrev-ref", "origin/HEAD"]).strip()
        if ref and _ref_exists(ref):
            return ref
    except Exception:
        pass
    for candidate in ("origin/main", "main"):
        if _ref_exists(candidate):
            return candidate
    return None


def resolve_pr_head(args):
    """The ref holding the PR's commits. `gh pr create --head <b>` opens a PR for branch <b>
    whatever the cwd has checked out, so a named head resolves to the local branch the work
    was committed on, then its remote-tracking ref; an `owner:branch` head names the branch
    after the colon. With no --head, the PR is for the checked-out branch. Returns None when
    a named head resolves to nothing (fail-open)."""
    name = extract_flag_value(args, "--head") or extract_flag_value(args, "-H")
    if not name:
        return "HEAD"
    name = name.rsplit(":", 1)[-1]
    for candidate in (name, f"origin/{name}"):
        if _ref_exists(candidate):
            return candidate
    return None


def committed_text(head, rel):
    """A file's normalized content as committed at `head` - the bytes the PR shows."""
    result = subprocess.run(["git", "show", f"{head}:{rel}"], cwd=os.getcwd(),
                            capture_output=True)
    if result.returncode != 0:
        raise RuntimeError(f"git show {head}:{rel} failed")
    return normalize(result.stdout)


def head_checkout_root(head):
    """The working tree holding the PR's head, where the review flow mints: the cwd's own
    repo root for the checked-out branch, else the worktree that has branch `head` checked
    out, falling back to the cwd's root when none does."""
    root = git_output(["rev-parse", "--show-toplevel"]).strip()
    if head == "HEAD":
        return root
    worktree = None
    for line in git_output(["worktree", "list", "--porcelain"]).splitlines():
        if line.startswith("worktree "):
            worktree = line[len("worktree "):]
        elif line == f"branch refs/heads/{head}":
            return worktree.replace("\\", "/")
    return root


def changed_files(base, head):
    """(repo-root-relative path, kind, committed text) for each prose or code file the PR
    adds or changes, against `base` at the merge base (three-dot, matching the diff GitHub
    shows). Deletions are excluded - a removed file has no content to review. A file whose
    content git can't show (a submodule pointer) is skipped; the rest are still gated."""
    out = git_output(
        ["diff", "--name-only", "-z", "--diff-filter=ACMR", f"{base}...{head}"]
    )
    files = []
    for rel in filter(None, out.split("\0")):
        read_text = functools.cache(lambda: committed_text(head, rel))
        try:
            kind = classify_changed_file(rel, read_text)
            if kind:
                files.append((rel, kind, read_text()))
        except Exception:
            continue
    return files


# --- hook decision output (the PreToolUse contract) ---

def deny(reason):
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": reason,
    }}))
    sys.exit(0)


def defer():
    sys.exit(0)


def stage_block_reason(body_path, h, direct=False):
    what = "this command posts a message directly, so it" if direct else "staging this draft"
    return (
        f"Blocked: {what} needs a fresh writing-review pass first.\n"
        f"The body file {body_path} has no review receipt (content {h[:12]}...).\n"
        "Do this, then re-run the command unchanged:\n"
        "  1. Dispatch the writing-review skill on this exact body file - a fresh "
        "subagent that did not write the draft, per the drafting loop's Verify step.\n"
        "  2. When the review loop converges, mint the receipt:\n"
        f'     python "{os.path.abspath(__file__)}" mint "{body_path}"\n'
        "The receipt binds to the file's content, so any later edit needs a fresh review "
        "and mint. A pure emoji/reaction body (no letters) never reaches this gate."
    )


def pr_block_reason(unreviewed, root):
    """`unreviewed` maps "prose"/"code" to the repo-relative files of that kind lacking a
    fresh receipt; the mint commands name them under `root` so they run from any cwd."""
    script = os.path.abspath(__file__)
    prose, code = unreviewed.get("prose", []), unreviewed.get("code", [])

    def quoted(files):
        return " ".join(f'"{root}/{f}"' for f in files)

    lines = [
        "Blocked: opening this PR needs a fresh review of everything unreviewed in its diff.",
        "A PR exists for Russell to read as a human on the Files Changed tab, so every "
        "review runs on the branch's committed work before the PR opens.",
    ]
    if prose:
        lines.append("Markdown with no writing-review receipt for its current content:")
        lines.extend(f"  - {f}" for f in prose)
        lines.append(
            "  Dispatch the writing-review skill on each as a fresh subagent that did not "
            "write it, per writing-flow's Review step; when it converges, mint:"
        )
        lines.append(f'     python "{script}" mint {quoted(prose)}')
    if code:
        lines.append("Code with no code-review receipt for its current content:")
        lines.extend(f"  - {f}" for f in code)
        lines.append(
            "  Run the git-workflow plugin's pr-code-review skill on the branch diff; when "
            "its loop converges, mint:"
        )
        lines.append(f'     python "{script}" mint --kind code {quoted(code)}')
    lines.append(
        "Then re-run the gh command unchanged. A receipt binds to the file's content, so "
        "any later edit needs a fresh review and mint. `.tmp/`, `handoffs/`, data, config, "
        "and generated files never reach this gate."
    )
    return "\n".join(lines)


MCP_REDIRECT_REASON = (
    "Blocked: staging or sending Russell's mail through the native Gmail connector bypasses "
    "the writing-review gate and the gmail skill's signature/threading handling. Stage "
    "through the gmail skill's gmail.js instead: write the body to a file, dispatch "
    "writing-review on it, mint a receipt, then "
    "`node <gmail.js> --reply --message-id=<id> --body-file=<file>` (or --draft-new). "
    "Read-only Gmail lookups (search/get/list) stay fine through the connector."
)


def unchecked_send_reason(stage, command, body_path):
    """Why the gate can't tie a direct send to the exact text it posts, or None when it can.

    A direct send posts with no draft for Russell to catch, so the gate vouches for it only
    when the file it hashes is the file the send reads, unchanged in between. Any other
    command in the same Bash call - a `cp` onto the body file before it, a `cd`, a second
    send, a backgrounded or piped command running alongside it, a command substitution -
    breaks that, as does a body path the gate can't resolve or a body flag given twice."""
    if not stage["alone"]:
        return ("another command runs in the same Bash call, and it could rewrite the body "
                "file or change directory before the send reads it")
    if any(s in command for s in ("$(", "`", "<(", ">(")):
        return ("the command runs a command substitution, which runs before the send and "
                "could rewrite the body file")
    flag = STAGE_SCRIPTS[stage["script"]]["body_flag"]
    if sum(t == flag or t.startswith(flag + "=") for t in stage["args"]) > 1:
        return f"{flag} is given more than once, and the send may read a different one"
    if not stage["body_path"]:
        return f"{flag} has no literal value the gate can read"
    if body_path is None:
        return (f"the body path {stage['body_path']} is a shell variable, `~`, glob, or "
                "path the gate can't resolve to a file")
    if not os.path.isfile(body_path):
        return f"the body file {body_path} doesn't exist"
    return None


def unchecked_send_block_reason(why):
    return (
        "Blocked: this command posts a message directly, and the gate can't confirm the "
        "exact text it posts has a fresh writing-review receipt.\n"
        f"Why: {why}.\n"
        "Run the send as its own Bash command, with nothing else in the same call and no "
        "`bash -c` or `eval` around it, and pass the body flag once, as a literal path - "
        "absolute, or relative to the working directory - to the file writing-review passed "
        "and you minted. Do any file prep, `cd`, or other send in a separate call."
    )


def stage_decision(command, cwd):
    """(deny reason, stages) for every stage command in `command`: the reason to deny, or
    None with each gated stage's parsed shape plus its body's text and hash, for logging.
    A draft stage whose body the gate can't read is skipped, since it still lands unsent in
    front of Russell; a direct send in that state denies (unchecked_send_reason)."""
    segments = command_segments(command)
    if hidden_direct_send(command, segments):
        return unchecked_send_block_reason(
            "the send is inside a `bash -c` or `eval` string, or in a command the gate "
            "can't parse"), []
    gated = []
    for stage in find_stages(segments or []):
        body_path = resolve_body_path(stage["body_path"], cwd)
        direct = (stage["script"], stage["verb"]) in DIRECT_SEND_VERBS
        if direct:
            why = unchecked_send_reason(stage, command, body_path)
            if why:
                return unchecked_send_block_reason(why), []
        elif body_path is None or not os.path.isfile(body_path):
            continue
        try:
            text = normalized_text(body_path)
        except OSError as e:
            if direct:
                return unchecked_send_block_reason(f"the body file can't be read ({e})"), []
            continue
        if not has_prose(text):
            continue
        h = content_hash(text)
        if not has_fresh_receipt(h):
            return stage_block_reason(body_path, h, direct), []
        gated.append({**stage, "body_path": body_path, "text": text, "sha256": h})
    return None, gated


# --- send-confidence: every stage that passes is logged and scored ---

# The channel each stage script reaches, in send-confidence's channel vocabulary.
STAGE_CHANNELS = {
    "gmail.js": "gmail",
    "mail.js": "outlook-personal",
    "outlook-mail.js": "outlook-work",
    "slack.js": "slack",
    "teams-chat.js": "teams",
}

# Verbs that post the body directly rather than leaving a draft for Russell to send.
DIRECT_SEND_VERBS = {("slack.js", "--send"), ("mail.js", "--send-self"),
                     ("teams-chat.js", "send")}


def stage_meta(stage, payload):
    """What the stage command itself says about the draft: channel, account, recipient, and
    thread, read off its arguments (and, for work Outlook, its JSON payload). Anything the
    command doesn't carry comes back None rather than being guessed."""
    script, verb, args = stage["script"], stage["verb"], stage["args"]
    meta = {
        "script": script, "verb": verb,
        "channel": STAGE_CHANNELS.get(script, "other"),
        "account": None, "recipient": None, "thread_ref": None,
        "stage_kind": "send" if (script, verb) in DIRECT_SEND_VERBS else "draft",
        "body_format": "text",
        "session_id": payload.get("session_id"),
        "session_kind": "background" if os.environ.get("CLAUDE_JOB_DIR") else "live",
        "transcript_path": payload.get("transcript_path"),
    }
    receipt = read_receipt(stage["sha256"])
    meta["rule_coverage"] = receipt.get("rule_coverage")
    meta["uncertain_spots"] = receipt.get("uncertain_spots")
    if script in ("gmail.js", "mail.js"):
        meta["account"] = extract_flag_value(args, "--account")
        meta["recipient"] = extract_flag_value(args, "--to")
        meta["thread_ref"] = extract_flag_value(args, "--message-id")
        if verb == "--send-self":
            meta["recipient"] = "self"
    elif script == "slack.js":
        meta["recipient"] = extract_flag_value(args, "--channel")
        meta["thread_ref"] = extract_flag_value(args, "--thread-ts")
    elif script == "teams-chat.js":
        i = next(j for j, a in enumerate(args) if a.split("=", 1)[0] == verb)
        if i + 1 < len(args) and not args[i + 1].startswith("-"):
            meta["recipient"] = args[i + 1]
    elif script == "outlook-mail.js":
        meta["body_format"] = "outlook-json"
        i = next(j for j, a in enumerate(args) if a.split("=", 1)[0] == verb)
        if verb == "create-reply" and i + 1 < len(args) and not args[i + 1].startswith("-"):
            meta["thread_ref"] = args[i + 1]
        try:
            to = json.loads(stage["text"]).get("to")
            if isinstance(to, list) and to:
                meta["recipient"] = ",".join(str(t) for t in to)
            elif isinstance(to, str) and to:
                meta["recipient"] = to
        except Exception:
            pass
    else:
        joined = " ".join(stage["tokens"]).lower()
        meta["channel"] = "teams" if "teams" in joined else "other"
    return meta


def record_stage(stage, payload):
    """Log the stage to send-confidence and queue a background score when the draft has no
    scored row yet. Fail-open: any error here leaves the stage untouched."""
    if os.environ.get("SEND_CONFIDENCE_AUTO") == "off":
        return
    try:
        sys.path.insert(0, os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "send-confidence"))
        import send_confidence
        send_confidence.record_stage(stage["text"], stage["sha256"], stage_meta(stage, payload))
    except Exception:
        pass


def unreviewed_pr_files(args):
    """({"prose": [...], "code": [...]}, repo root) for the PR diff's files that lack a fresh
    receipt of their kind, or None when the diff can't be computed (fail-open). Each file is
    hashed as committed on the PR's head, the content the PR shows. A PR aimed at another
    repo also returns None, since the cwd diff isn't its diff."""
    if repo_flag_targets_other_repo(args):
        return None
    try:
        base, head = resolve_pr_base(args), resolve_pr_head(args)
        if not base or not head:
            return None
        root = head_checkout_root(head)
        files = changed_files(base, head)
    except Exception:
        return None
    unreviewed = {}
    for rel, kind, text in files:
        if not has_prose(text):
            continue
        if has_fresh_receipt(content_hash(text), kind):
            continue
        unreviewed.setdefault(kind, []).append(rel)
    return unreviewed, root


def pr_review_deny_reason(command):
    """Deny-reason for a `gh pr create` whose changed prose or code lacks fresh receipts,
    else None (defer): not a PR-open, nothing gated changed, all reviewed, or any git step
    failed (fail-open).

    The diff runs in the current directory's repo. A `-R`/`--repo` flag lets the PR target a
    repo named on the command line, which need only differ from the cwd's repo when it names
    a genuinely other one (e.g. `gh pr create -R owner/other` run from an unrelated checkout) -
    there the cwd diff would gate the wrong repo's files, so defer. When the flag names this
    same repo (the common defensive-habit case of passing the cwd's own repo redundantly), the
    cwd diff is exactly the PR's diff, so gate it normally."""
    action = find_gh_pr_action(command)
    if not action:
        return None
    _verb, args = action
    found = unreviewed_pr_files(args)
    if found and found[0]:
        return pr_block_reason(*found)
    return None


def run_post_hook():
    """PostToolUse: hand each PR that a `gh pr create` just opened to ship confidence
    (`code_confidence.py`), by the PR URL the command printed. A command that failed, was
    declined, or opened nothing printed no URL, so nothing is recorded. Fail-open and silent."""
    try:
        data = json.load(sys.stdin)
        if os.environ.get("SEND_CONFIDENCE_AUTO") == "off":
            return 0
        if not find_gh_pr_action((data.get("tool_input") or {}).get("command") or ""):
            return 0
        sys.path.insert(0, os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "send-confidence"))
        import code_confidence
        transcript = data.get("transcript_path")
        size = os.path.getsize(transcript) if transcript and os.path.isfile(transcript) else None
        urls = code_confidence.prs_from_output((data.get("tool_response") or {}).get("stdout"))
        # Another command in the same call can print other PRs' URLs, so only a lone URL is
        # surely the one this create opened.
        for url in urls if len(urls) == 1 else []:
            code_confidence.record_pr_open({
                "url": url,
                "session_id": data.get("session_id"),
                "session_kind": "background" if os.environ.get("CLAUDE_JOB_DIR") else "live",
                "transcript_path": transcript, "transcript_bytes": size,
            })
    except Exception:
        pass
    return 0


def run_hook():
    try:
        data = json.load(sys.stdin)
    except Exception:
        sys.exit(0)
    tool = data.get("tool_name", "") or ""
    tool_input = data.get("tool_input", {}) or {}
    try:
        if tool == "Bash":
            command = tool_input.get("command", "") or ""
            cwd = data.get("cwd")
            reason, stages = stage_decision(
                command, cwd if cwd and os.path.isdir(cwd) else os.getcwd())
            if reason is None:
                reason = pr_review_deny_reason(command)
            if reason:
                deny(reason)
            for stage in stages:
                record_stage(stage, data)
            defer()
        elif tool.startswith("mcp__"):
            if tool in GMAIL_MCP_WRITE:
                deny(MCP_REDIRECT_REASON)
            defer()
        else:
            defer()
    except SystemExit:
        raise
    except Exception:
        sys.exit(0)


# --- mint / check subcommands ---

def cmd_mint(paths, verdict, rule_coverage, uncertain_spots_file, kind):
    if kind not in {"prose", "code"}:
        print("mint: --kind must be prose or code", file=sys.stderr)
        return 2
    missing = [p for p in paths if not os.path.isfile(p)]
    if not paths or missing:
        print(f"mint: file not found: {', '.join(missing) or '(none given)'}", file=sys.stderr)
        return 2
    if rule_coverage is not None and rule_coverage not in {"1", "2", "3", "4", "5"}:
        print("mint: --rule-coverage must be 1-5", file=sys.stderr)
        return 2
    uncertain_spots = None
    if uncertain_spots_file:
        try:
            with open(uncertain_spots_file, "r", encoding="utf-8") as fh:
                uncertain_spots = fh.read().strip() or None
        except OSError as e:
            print(f"mint: could not read --uncertain-spots-file ({e})", file=sys.stderr)
            return 2
    os.makedirs(RECEIPT_DIR, exist_ok=True)
    for path in paths:
        text = normalized_text(path)
        h = content_hash(text)
        # A file can carry both reviews (a script whose docstrings also took writing-review),
        # so minting one kind keeps a fresh receipt's other kind.
        prior = fresh_receipt(h)
        kinds = set(receipt_kinds(prior)) if prior is not None else set()
        receipt = {
            "sha256": h,
            "source_file": os.path.abspath(path),
            "created_at": datetime.datetime.now().astimezone().isoformat(),
            "verdict": verdict or "reviewed",
            "chars": len(text),
            "kinds": sorted(kinds | {kind}),
            "rule_coverage": int(rule_coverage) if rule_coverage is not None else None,
            "uncertain_spots": uncertain_spots,
        }
        with open(receipt_path(h), "w", encoding="utf-8") as fh:
            json.dump(receipt, fh, indent=2)
        print(f"{kind} review receipt minted: {h[:12]}... for {path}")
    return 0


def cmd_pending(args):
    """Print the current branch's prose and code files that still lack a fresh receipt, one
    `<kind>: <path>` line each, against the base `gh pr create <args>` would use. Exit 1 when
    any are pending, 0 when the PR would pass, 2 when the diff can't be computed."""
    found = unreviewed_pr_files(args)
    if found is None:
        print("pending: could not compute the PR diff (no base or head ref resolved?)",
              file=sys.stderr)
        return 2
    unreviewed, root = found
    for kind in ("prose", "code"):
        for rel in unreviewed.get(kind, []):
            print(f"{kind}: {root}/{rel}")
    return 1 if unreviewed else 0


def cmd_stage(path, meta_path):
    """Record a stage for a script that sends from inside itself, out of the hook's sight, and
    score it before returning so the script can record the outcome next. `meta_path` is a JSON
    file of what the script knows: channel, recipient, thread_ref, stage_kind, session_id, and
    optionally the ask and inputs. Exit 0 always - scoring never blocks the send."""
    try:
        if os.environ.get("SEND_CONFIDENCE_AUTO") == "off" or not path or not os.path.isfile(path):
            return 0
        text = normalized_text(path)
        if not has_prose(text):
            return 0
        meta = {}
        if meta_path:
            with open(meta_path, "r", encoding="utf-8") as fh:
                meta = json.load(fh)
        h = content_hash(text)
        receipt = read_receipt(h)
        meta.setdefault("body_format", "text")
        meta["rule_coverage"] = receipt.get("rule_coverage")
        meta["uncertain_spots"] = receipt.get("uncertain_spots")
        sys.path.insert(0, os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "send-confidence"))
        import send_confidence
        send_confidence.record_stage(text, h, meta, wait=True)
        print(f"send-confidence: staged {h[:12]}...")
    except Exception as e:
        print(f"send-confidence: not staged ({e})", file=sys.stderr)
    return 0


def read_receipt(h):
    """The receipt's JSON, or {} when it is missing or unreadable."""
    try:
        with open(receipt_path(h), "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {}


def cmd_check(path):
    if not path or not os.path.isfile(path):
        print(f"check: body file not found: {path}", file=sys.stderr)
        return 2
    text = normalized_text(path)
    if not has_prose(text):
        print("check: no prose (pure reaction) - no receipt required")
        return 0
    h = content_hash(text)
    if has_fresh_receipt(h):
        print(f"check: OK - fresh receipt for {h[:12]}...")
        return 0
    print(
        f"check: NO fresh receipt for {path} (content {h[:12]}...). "
        "Dispatch writing-review on this file, then mint.",
        file=sys.stderr,
    )
    return 1


def main():
    argv = sys.argv[1:]
    if argv and argv[0] == "mint":
        rest = argv[1:]
        values = {}
        for flag in ("--verdict", "--rule-coverage", "--uncertain-spots-file", "--score-context",
                     "--kind"):
            if flag in rest:
                i = rest.index(flag)
                values[flag] = rest[i + 1] if i + 1 < len(rest) else None
                rest = rest[:i] + rest[i + 2:]
        if "--score-context" in values:
            print("mint: --score-context is ignored - the stage gate scores every staged draft",
                  file=sys.stderr)
        kind = values.get("--kind", "prose")
        if "--pending" in rest:
            # The remaining args are the PR's own (--base/--head); mint every file of this
            # kind the PR gate would deny, so the review flow's last step is one call.
            found = unreviewed_pr_files([a for a in rest if a != "--pending"])
            if found is None:
                print("mint: could not compute the PR diff", file=sys.stderr)
                sys.exit(2)
            unreviewed, root = found
            rest = [f"{root}/{rel}" for rel in unreviewed.get(kind, [])]
            if not rest:
                print(f"mint: no pending {kind} files")
                sys.exit(0)
        sys.exit(cmd_mint(rest, values.get("--verdict"), values.get("--rule-coverage"),
                          values.get("--uncertain-spots-file"), kind))
    if argv and argv[0] == "pending":
        sys.exit(cmd_pending(argv[1:]))
    if argv and argv[0] == "post":
        sys.exit(run_post_hook())
    if argv and argv[0] == "stage":
        rest = argv[1:]
        meta_path = None
        if "--meta" in rest:
            i = rest.index("--meta")
            meta_path = rest[i + 1] if i + 1 < len(rest) else None
            rest = rest[:i] + rest[i + 2:]
        sys.exit(cmd_stage(rest[0] if rest else None, meta_path))
    if argv and argv[0] == "check":
        sys.exit(cmd_check(argv[1] if len(argv) > 1 else None))
    run_hook()


if __name__ == "__main__":
    main()
