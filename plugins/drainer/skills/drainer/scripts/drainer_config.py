"""Shared reader for `drainer-local/config.md` - the per-machine drainer settings.

Both entry points use it: the fast-loop poller (`run-poller.py`) and the once-a-day digest
launcher (`run-digest.py`). Keeping the parse in one place means the two never drift on knob
names or defaults. Everything here is deterministic string/int parsing of the YAML frontmatter.

It also resolves the CONFIG ROOT the poller/digest read from (`ensure_main_worktree`): a drainer-owned
git worktree pinned to origin/main, so config always reflects merged main regardless of which branch a
human session left checked out at the real repo root.
"""
import os
import re
import subprocess

from provider_base import ProviderBase, config_text, run_subprocess_bounded

# The provider adapters and docs shipped with the plugin.
PROVIDERS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "providers")

# The drainer-owned config worktree, pinned to origin/main. A stable, machine-local path next to the
# scheduled-task launcher (`~/.claude/drainer/`), independent of where the repo itself lives.
DEFAULT_MAIN_WORKTREE = os.path.join(
    os.path.expanduser("~"), ".claude", "drainer", "main-worktree")


def _git(args, timeout=60):
    """Run one git command, raising on a nonzero exit (so the caller's try/except can fall back).
    Bounded via run_subprocess_bounded (not a bare subprocess.run timeout) so a git process that hangs
    past its timeout and then doesn't tear down promptly can't freeze the poller the way a wedged node
    helper once did - see provider_base's module comment for the full story. creationflags keeps it
    window-less under the pythonw poller."""
    return run_subprocess_bounded(
        ["git", *args], timeout=timeout, check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def ensure_main_worktree(source_repo, worktree=DEFAULT_MAIN_WORKTREE):
    """Return the path the poller/digest should read CONFIG from: a drainer-owned git worktree pinned
    to origin/main, refreshed to the latest merged main on every call.

    Why this exists: the poller/digest read their config (drainer-local/config.md knobs, context.md, provider
    overlays, trello-boards.yaml, initiatives/) from a working tree. Pointed at the real repo root, that
    tree sits on whatever branch a human session last checked out, so a merged config change stays
    dormant until someone restores main by hand. A worktree that ONLY the drainer owns, and that only
    ever holds origin/main, removes the coupling: config always reflects merged main.

    Resetting it every cycle is safe because nothing writes to it in place - worker sessions run with
    cwd = the real repo, and (per the git-workflow skill) any branch work creates its own worktree
    rather than checking out here, so this one stays a clean detached origin/main.

    Fail-safe: on any git error (offline, no origin, or a refresh race between the poller and the daily
    digest) this returns `source_repo`, so the drainer still runs against the real repo - the prior
    behavior - rather than not running at all.
    """
    try:
        _git(["-C", source_repo, "fetch", "--quiet", "origin", "main"], timeout=90)
        # A registered worktree carries a `.git` FILE (a gitdir pointer), not a directory.
        if os.path.isfile(os.path.join(worktree, ".git")):
            _git(["-C", worktree, "checkout", "--detach", "--force", "origin/main"])
        else:
            os.makedirs(os.path.dirname(worktree), exist_ok=True)  # parent only; git creates the leaf
            # --detach so no local branch can diverge; --force tolerates a stale registration at the path.
            _git(["-C", source_repo, "worktree", "add", "--detach", "--force", worktree, "origin/main"])
        return worktree
    except (OSError, subprocess.SubprocessError):
        return source_repo


def parse_provider_names(text):
    """The immediate child keys under the `providers:` block (e.g. outlook-graph, trello)."""
    names, in_block = [], False
    for line in text.splitlines():
        if re.match(r"^\s*providers\s*:\s*$", line):
            in_block = True
            continue
        if in_block:
            if re.match(r"^\S", line) or line.strip() in ("---", ""):
                if line.strip() == "":
                    continue
                if re.match(r"^\S", line):
                    break
            m = re.match(r"^\s{2}([A-Za-z0-9_-]+)\s*:", line)
            if m:
                names.append(m.group(1))
    return names


def parse_computers(text):
    """The other computers, from the top-level `computers:` block:
    `{Windows computer name: {"host", "python", "repo", "skip_sources", "runs_drainer"}}`. Every computer reads
    the same file, so the entry naming this one is left out. Any other entry stays, a half-filled one
    included, since a computer missing from here counts as removed (remote_workers.py refresh_computers): without
    `host`, `python` or `repo` it can't be reached."""
    here = os.environ.get("COMPUTERNAME", "").lower()
    block = re.search(r"^computers\s*:[ \t]*(?:#.*)?\n((?:[ \t]+.*\n?|[ \t]*(?:#.*)?\n)*)", text, re.MULTILINE)
    found, fields, indent = {}, None, None
    for line in block.group(1).splitlines() if block else []:
        m = re.match(r"^( +)([\w-]+)\s*:\s*(.*?)\s*(?:(?<!\S)#.*)?$", line)
        if not m:
            continue
        indent = indent or len(m.group(1))
        if len(m.group(1)) == indent:
            fields = found.setdefault(m.group(2), {})
        elif fields is not None:
            fields[m.group(2)] = m.group(3).strip("\"'")
    computers = {}
    for name, fields in found.items():
        if name.lower() == here:
            continue
        sources = fields.get("skip_sources", "").strip("[]").split(",")
        computers[name] = {**{k: fields.get(k, "") for k in ("host", "python", "repo")},
                           "skip_sources": [s.strip().strip("\"'") for s in sources if s.strip()],
                           "runs_drainer": fields.get("runs_drainer", "").lower() == "true"}
    return computers


def read_config(repo, runtime_root=None):
    """Pull the scalar knobs + enabled provider names out of drainer-local/config.md frontmatter.

    `repo` is the CONFIG root - under the main-worktree setup this is the drainer-owned worktree pinned
    to origin/main (see `ensure_main_worktree`), so a feature branch left checked out at the real repo
    root can't make the poller read stale config. Everything config-shaped resolves against it:
    drainer-local/config.md itself, a relative `local_dir` (context.md, provider overlays), and `cfg["repo"]`
    (which the trello adapter re-reads for trello-boards.yaml).

    `runtime_root` is where RUNTIME state lives (seen.json, provider-health.json, digest-queue.json,
    seeds/, items/) - the REAL repo, passed separately so a relative `runtime_dir` stays anchored there
    and never migrates into the throwaway worktree. Defaults to `repo` when omitted (single-root callers
    and tests), preserving the original behavior."""
    text = config_text(repo)
    runtime_root = runtime_root or repo

    def scalar(key, default):
        m = re.search(rf"^\s*{re.escape(key)}\s*:\s*(.+?)\s*$", text, re.MULTILINE)
        return m.group(1).strip().strip('"\'') if m else default

    runtime_dir = scalar("runtime_dir", ".tmp/drainer")
    if not os.path.isabs(runtime_dir):
        runtime_dir = os.path.join(runtime_root, runtime_dir)
    # A relative local_dir resolves against the config root (the main-worktree), so context.md and the
    # provider overlays come from merged main; an absolute local_dir is honored verbatim (the pre-setup
    # form, and the safe no-op during rollout before drainer-local/config.md is switched to the relative value).
    local_dir = scalar("local_dir", "drainer-local")
    if not os.path.isabs(local_dir):
        local_dir = os.path.join(repo, local_dir)
    others = parse_computers(text)
    return {
        "providers": parse_provider_names(text),
        # The ones this poller may open workers on. The one that runs the drainer opens its own workers, and asking it for
        # its status would take the entries off its digest queue.
        "computers": {name: entry for name, entry in others.items() if not entry["runs_drainer"]},
        "searched_computers": others,  # search_around.py searches the sessions on every one
        "repo": repo,  # so adapters that drain configured targets (e.g. trello boards) can re-read this file
        "runtime_dir": runtime_dir,
        "local_dir": local_dir,
        # Every email address that is Russell's, as an inline list (ProviderBase.mark_own_mail).
        "own_addresses": ProviderBase._list_knob(text, "own_addresses"),
        # How many sessions the dispatch loop keeps waiting for Russell, across every computer
        # (sessions.waiting_count, engine/poller-core.md step 5). It is read from the process
        # environment, so the keeper sees a changed value when it recycles (at most 4 hours) and each
        # feed cycle, a fresh process, sees it at once.
        "target_reviewable": int(os.environ.get("DRAINER_TARGET_REVIEWABLE", "5")),
        # Worker sessions need an explicit model - otherwise they inherit the session default, which may
        # not be what a given worker should run. The poller picks per item by triage complexity:
        # simple -> worker_model, complex -> worker_model_complex. Both models report a 1M context
        # window, so native auto-compact (~967K) is not a usable cost control on its own - the
        # session-lifecycle hook (`~/OneDrive/Claude/scripts/session-lifecycle.py`) is what actually
        # judges a reset, dynamically, at each turn boundary.
        "worker_model": scalar("worker_model", "sonnet"),
        "worker_model_complex": scalar("worker_model_complex", "opus"),
        # The triage call must also pin a model - under the scheduled task it has no parent session,
        # so it would otherwise inherit whatever the session default happens to be. Sonnet.
        "triage_model": scalar("triage_model", "sonnet"),
        # The once-a-day sessions run-digest.py launches: the digest (summarizes fyi, groups junk with
        # source-stop proposals) and the ack review.
        "digest_model": scalar("digest_model", "sonnet"),
        # A CLAUDE_CONFIG_DIR to run the unattended headless calls under - the triage and screen
        # `claude -p` subprocesses - so they draw from a dedicated background Claude subscription
        # instead of the account Russell types into interactively. Empty (the default) leaves
        # CLAUDE_CONFIG_DIR unset, so those calls use the same account as everything else. Set it in the
        # machine-local drainer-local/config.md once that background account's CLI is authenticated under the
        # given directory. Background sessions - workers, diagnostics, the digest, orphan resumes - don't read
        # it: session-mgr's launcher picks their account (engine/poller-core.md, "Which account an item runs on").
        "background_config_dir": scalar("background_config_dir", ""),
        # Reconcile grace: a dispatched item with no live worker session is treated as unfinished and
        # re-queued, but only once it's been launched at least this many minutes - so a just-dispatched
        # worker whose session file isn't written yet isn't misread as dead.
        "orphan_grace_minutes": int(scalar("orphan_grace_minutes", "15")),
        # Wall-clock time (HH:MM, 24h) the daily digest task fires; consumed by the installer.
        "digest_time": scalar("digest_time", "17:00"),
        # Whether the digest leads with the backlog-depth barometer - see config.example.md.
        "show_backlog_depth": scalar("show_backlog_depth", "true").split("#")[0].strip().strip('"\'').lower()
                              not in ("false", "no", "off", "0"),
    }


def provider_search_dirs(plugin_providers_dir, local_dir):
    """Where a provider's files are looked up, in order: the plugin's own `providers/`, then the
    machine-local `<local_dir>/providers/`. The plugin ships the generic, identity-free providers; a
    machine keeps work- or personal-specific providers (that shouldn't live in the shared plugin) in
    `<local_dir>/providers/` and enables them by name in drainer-local/config.md exactly like a shipped one."""
    dirs = [plugin_providers_dir]
    if local_dir:
        dirs.append(os.path.join(local_dir, "providers"))
    return dirs


def find_provider_file(plugin_providers_dir, local_dir, name, suffix):
    """Resolve `<name><suffix>` (e.g. `-adapter.py` / `-provider.md`) across the search dirs above.
    Returns the first existing path, or None if no dir has it."""
    for d in provider_search_dirs(plugin_providers_dir, local_dir):
        path = os.path.join(d, f"{name}{suffix}")
        if os.path.exists(path):
            return path
    return None
