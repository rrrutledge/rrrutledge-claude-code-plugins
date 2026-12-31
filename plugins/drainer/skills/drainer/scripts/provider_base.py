"""Shared base for drainer poller provider adapters.

Each source the poller drives ships a `providers/<name>-adapter.py` next to its prose
`providers/<name>-provider.md`, defining a `Provider(ProviderBase)` with `name` + `enumerate` +
`stable_id` + `capture`. `run-poller.py` loads these dynamically - no provider mechanics live in the
poller itself. This module is the small shared surface (subprocess + slug helpers + the interface).
"""
import contextlib
import glob
import hashlib
import html
import importlib.util
import inspect
import json
import os
import re
import subprocess
import sys
import threading
import time
import zipfile
from datetime import datetime, timezone

import pending as pending_list  # noqa: E402  (the poller's pending list, a sibling module)

# Suppress the brief console window each child process would otherwise flash when the poller runs
# under pythonw (no parent console). 0 on non-Windows.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# The neutral priority band - the rank of any drained item carrying no priority label (all email/Slack,
# and every Trello card the job-board poller didn't tag). The trello adapter assigns it to unlabeled
# cards and dispatch.py falls back to it in the cross-source sort, so both agree on where "no priority"
# sits. Which fit tiers rank above or below neutral is defined in one place: the trello adapter's
# _PRIORITY_BAND.
NEUTRAL_PRIORITY_BAND = 1
# The two bands above neutral: a started card with an incomplete Due date within a week (overdue
# counts; a later Due stays neutral), and the top band (contact, in-progress, a P1 Director-or-above
# or well-paid manager). Larger is worked sooner.
DUE_PRIORITY_BAND = NEUTRAL_PRIORITY_BAND + 1
TOP_PRIORITY_BAND = NEUTRAL_PRIORITY_BAND + 2


def band_rank(it):
    """The cross-source queue order, defined in ONE place: priority band, then due rank, level, referral.
    Every drained item (email/Slack, ordinary Trello cards, and job-search cards) is ranked by this
    tuple; only job-search cards carry a non-neutral value in any band (the trello adapter stamps
    `_priority_band`/`_level_band`/`_referral_band` - see its _PRIORITY_BAND, _level_band, _referral_band
    for what each value means). To reorder the whole queue - e.g. put referral back ahead of level -
    change the tuple HERE; both sort sites (trello-adapter._enumerate and dispatch.py's cross-source
    needs-you sort) and the band-ranking test read it, so the policy lives at one spot. Each caller
    appends its own trailing date key (the adapter's `_sort_dt`, the poller's `received`), which breaks
    the final tie most-recent-first. `_due_rank` is the negated Due epoch seconds of a card in the due
    band (0 for every other item), so the descending sort puts the soonest Due first within that band."""
    return (it.get("_priority_band", NEUTRAL_PRIORITY_BAND),
            it.get("_due_rank", 0),
            it.get("_level_band", 0),
            it.get("_referral_band", 0))


def config_path(repo):
    """Where `repo`'s drainer config is: `drainer-local/config.md`, outside `.claude/` because Claude Code asks
    before every edit there. A repo that only has `.claude/drainer.local.md` is read from it."""
    path = os.path.join(repo, "drainer-local", "config.md")
    old = os.path.join(repo, ".claude", "drainer.local.md")
    return old if not os.path.isfile(path) and os.path.isfile(old) else path


def config_text(repo):
    """The text of `repo`'s drainer config, or "" when it can't be read."""
    try:
        with open(config_path(repo), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def spawn_silent(prompt_file, model, cwd):
    """Run a Claude worker silently: a one-shot `claude --print` call, not a session, so nothing to
    reach from the phone and no self-close needed.

    `--print` is single-turn non-interactive mode: Claude runs tools, completes the task, and exits.
    For background maintenance tasks (e.g. Teams mark-read) that need no human review.
    """
    args = ["claude", "--print"]
    if model:
        args += ["--model", model]
    args += ONE_SHOT_CACHE_FLAGS
    args.append(prompt_seed(prompt_file))
    _load_session_mgr("background_process").spawn_background(args, cwd=cwd)


class ProviderError(Exception):
    """A provider's enumerate (or adapter load) failed for THIS provider only.

    The poller catches this per-provider so one source's failure never aborts the cycle for the
    others; it records the failure to provider-health.json so the daily digest can surface a stuck
    provider for Russell to fix. `kind` distinguishes the two failure modes the digest reports
    differently:
      - "auth" - a transient credential / network failure (expired token, network blip). Expected
                   occasionally; self-heals once the credential is refreshed.
      - "timeout" - a helper that ran past its time limit and was killed. Transient like "auth" (the
                   next cycle retries), but not a credential problem, so the digest reports it as its own kind.
      - "config" - a deploy/config error: a helper .js couldn't be located, or a helper ran but
                   crashed on a missing npm dependency (its skill's shared node_modules store lacks a
                   required package). Rare and loud; it won't self-heal until a human reinstalls, so the
                   poller escalates it immediately and the digest flags it distinctly.
    """

    def __init__(self, message, kind="auth"):
        super().__init__(message)
        self.kind = kind


class ListingSkipped(ProviderError):
    """A provider's enumerate deliberately did not list this cycle (a self-throttle), so it has nothing to
    say about which of its items are still waiting.

    An empty list would read as "nothing of mine is new any more", and the poller would prune every pending
    entry of that source - so a self-throttled source raises this instead. The poller treats it like a
    failed listing for the pending list (the source's entries stay as they were) but records no failure.
    A ProviderError, so every other caller that isolates a source's listing isolates this one too."""

    def __init__(self, message):
        super().__init__(message, kind="skipped")


# Bounded subprocess calls - the shared fix for a whole class of hangs discovered live on 2026-09-24.
#
# `subprocess.run(..., timeout=X, capture_output=True)` on Windows has a hang buried in its own stdlib
# implementation: when the timeout fires, `subprocess.run` kills the process and then calls
# `communicate()` a SECOND time with NO timeout at all, to drain whatever output is left, before
# re-raising TimeoutExpired. If the killed child doesn't release its stdout/stderr pipes promptly, that
# second call blocks forever - and every caller in this codebase that passes `timeout=` to
# `subprocess.run` is exposed to it, not just node helpers. It first surfaced as a wedged node/ImapFlow
# child in the gmail adapter (pipes stayed open 45+ minutes after being killed); the same signature
# (MainThread blocked in `communicate -> _communicate -> join` against an alive-but-idle, 0%-CPU child)
# then recurred independently ~20 minutes later in the poller's headless `claude -p` triage call - a
# completely different code path, confirming this is a property of the pattern, not of node.exe.
# A hung child stalls the feed cycle or dispatch pass that called it. The keeper kills a feed cycle at
# `feed_timeout`, but a dispatch pass has no such kill, so bounding each child is what keeps dispatch
# moving.
#
# `run_subprocess_bounded` is used everywhere in this codebase a subprocess call needs a
# timeout: it runs the child via `Popen` directly instead of `subprocess.run(timeout=...)`, so the
# post-kill drain gets its own short, separately-bounded timeout. Total wall-clock time is always capped
# at `timeout + drain_timeout`, no matter what the child does after being killed.
NODE_TIMEOUT_SECONDS = 90

# For any call that may have to renew a sign-in through the browser: room for browser-chauffeur's connect to
# recover and the page to load after it. slack.js can need that on any call, since a device-bound Slack
# cookie expires about every 30 minutes, so `run_node` gives it this bound by default.
BROWSER_SIGN_IN_TIMEOUT_SECONDS = 200

# How long to wait, after killing a timed-out child, for its stdout/stderr pipes to actually drain.
# Deliberately separate from the caller's own timeout and deliberately short: it bounds the worst case at
# that timeout + this, no matter how long the killed child takes to release its pipes.
DRAIN_TIMEOUT_SECONDS = 10


def run_subprocess_bounded(args, timeout, drain_timeout=DRAIN_TIMEOUT_SECONDS, check=False, **kw):
    """Run `args` bounded end-to-end at `timeout + drain_timeout`, no matter what the child does.

    Deliberately does NOT use `subprocess.run(..., timeout=...)` - see the module comment above for why
    that hangs unboundedly on Windows once a killed child fails to release its stdout/stderr pipes
    promptly. Popen here gives the post-kill drain its own short, separately-bounded timeout instead.

    Kills the whole process tree (`taskkill /F /T`), not just the immediate child, in case the child (or
    a library it uses) spawns its own child process - a lone `proc.kill()` would only terminate the
    immediate process and could leave a grandchild alive, still holding the pipe open and reproducing the
    same hang one level down.

    `input=` (stdin text) is supported like `subprocess.run`. `check=True` raises
    `subprocess.CalledProcessError` on a nonzero exit, mirroring `subprocess.run(check=True)`, so an
    existing caller that relies on that contract (e.g. drainer_config._git) can drop in unchanged.

    Never raises `subprocess.TimeoutExpired` itself (a real timeout instead comes back as an ordinary
    failed CompletedProcess, same as `run_node`'s existing contract) - a caller that needs to tell a
    timeout apart from any other nonzero exit reads the `timed_out` attribute this stamps onto the
    returned CompletedProcess (absent, i.e. falsy via getattr, on the non-timeout path).
    """
    input_data = kw.pop("input", None)
    stdin = subprocess.PIPE if input_data is not None else kw.pop("stdin", None)
    proc = subprocess.Popen(args, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, encoding="utf-8", errors="replace", **kw)
    try:
        stdout, stderr = proc.communicate(input=input_data, timeout=timeout)
        result = subprocess.CompletedProcess(args, proc.returncode, stdout, stderr)
    except subprocess.TimeoutExpired:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                        capture_output=True, creationflags=NO_WINDOW)
        try:
            stdout, stderr = proc.communicate(timeout=drain_timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            stdout, stderr = "", ""
        result = subprocess.CompletedProcess(
            args, 1, stdout=stdout or "",
            stderr=((stderr or "") + f"\ntimed out after {timeout}s: "
                    f"{' '.join(str(a) for a in args)}")[:500])
        result.timed_out = True
    if check and result.returncode != 0:
        raise subprocess.CalledProcessError(result.returncode, args, result.stdout, result.stderr)
    return result


def write_json_atomic(path, data):
    """Write JSON via a temp file + replace, so a reader never sees a half-written state. The Python
    mirror of seen-state.js's writeJsonAtomic, shared by the health and reconcile state files."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"  # the feed and the keeper may write at once
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    # On Windows a replace fails while another process has the target open for a read, which is over in
    # milliseconds, so a few short retries cover it.
    for attempt in range(5):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.05 * (attempt + 1))


def remove_older_than(pattern, seconds):
    """Delete the files matching the glob `pattern` last written over `seconds` ago, and return how many
    went. A file that can't be read or removed is left for the next call."""
    removed = 0
    for path in glob.glob(pattern):
        with contextlib.suppress(OSError):
            if time.time() - os.path.getmtime(path) > seconds:
                os.remove(path)
                removed += 1
    return removed


def run_node(args, **kw):
    """Every adapter's IMAP/REST/API call goes through here, so a single stalled node helper (a hung socket
    read, an IMAP server that accepts the connection but never answers) would otherwise be able to block a
    run_node call - and with it the whole poller cycle, since every provider enumerates sequentially in one
    process. See `run_subprocess_bounded` above for the bound this relies on. Bounded at `timeout`
    (the caller's, else the default chosen below) + DRAIN_TIMEOUT_SECONDS: the call fails after that,
    the adapter's own `res.returncode != 0` check raises ProviderError like any other node-helper failure,
    per-provider isolation keeps the rest of the cycle draining, and the next cycle just retries.
    """
    default = BROWSER_SIGN_IN_TIMEOUT_SECONDS if os.path.basename(args[0]) == "slack.js" else NODE_TIMEOUT_SECONDS
    timeout = kw.pop("timeout", default)
    return run_subprocess_bounded(["node", *args], timeout=timeout, creationflags=NO_WINDOW, **kw)


def run_skill_script(plugin, *argv):
    """One call of a sibling skill's `scripts/<plugin>.js`, returning its output; raises RuntimeError
    with the script's own error on failure."""
    path = find_skill_script(__file__, plugin, os.path.join("scripts", f"{plugin}.js"))
    if not path:
        raise RuntimeError(f"the {plugin} skill's {plugin}.js was not found")
    res = run_node([path, *argv])
    if res.returncode != 0:
        raise RuntimeError(f"{plugin}.js {argv[0].split('=')[0]} failed: {(res.stderr or res.stdout).strip()[-300:]}")
    return res.stdout


# A Node helper that dies on `Error: Cannot find module 'x'` failed because a required npm package is
# absent from its skill's shared node_modules store - a broken deploy, not a credential problem. It will
# fail identically every cycle until someone reinstalls the dependency, so it must be classified "config"
# (loud, won't self-heal, escalated at once), never lumped into the transient "auth" bucket. An adapter
# routes its enumerate's nonzero-exit stderr through here to pick the right kind for the ProviderError.
_NODE_DEP_MISSING_RE = re.compile(r"Cannot find module|MODULE_NOT_FOUND|ERR_MODULE_NOT_FOUND")


def node_failure_kind(stderr):
    """Classify a node helper's nonzero-exit stderr: "config" for a missing-dependency crash (a broken
    deploy), else the default transient "auth" bucket."""
    return "config" if _NODE_DEP_MISSING_RE.search(stderr or "") else "auth"


def slug(s, maxlen=18):
    s = re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")
    return s[:maxlen].strip("-")


ID_MAX = 72
ID_TAG_LEN = 8


def readable_id(name, when, who, words):
    """`<source>-<when>-<who>-<first words>`, capped at ID_MAX: the readable part of an item id.
    Items recorded seen under this readable form are matched through `ProviderBase.legacy_ids`."""
    return f"{name}-{when}-{slug(who)}-{slug(words)}".strip("-")[:ID_MAX]


def tagged_id(readable, source_key):
    """The item id: the readable part, then a short hash of the source's own unique key for the object
    (an email's message id, a Teams conversation id).

    The readable part alone can repeat: two messages from one sender in the same second under one
    subject read identically, and the poller would treat them as one item. The hash keeps two distinct
    objects apart however alike they read. With no source key it falls back to the readable part."""
    if not source_key:
        return readable
    tag = hashlib.sha1(str(source_key).encode("utf-8")).hexdigest()[:ID_TAG_LEN]
    return f"{readable[:ID_MAX - ID_TAG_LEN - 1].rstrip('-')}-{tag}"


def find_skill_script(start_file, plugin, rel_path, skill=None):
    """Locate a sibling plugin's script/module across the two layouts a plugin actually runs from.

    Dev repo:   <plugins>/<plugin>/skills/<skill>/<rel_path>                   (sibling of drainer)
    Installed:  <plugins>/cache/<marketplace>/<plugin>/<ver>/skills/<skill>/<rel_path>
    `skill` defaults to `plugin`, the usual layout; pass it when they differ (session-mgr's skill is
    `resume-sessions`).
    Walks up from `start_file` to the first ancestor directory literally named `plugins`, tries the
    dev-repo sibling path, and otherwise globs the installed-cache layout specifically, returning the
    highest real version (parsed as a digit tuple, so `1.10.1` correctly beats `1.9.0`) among the
    matches.

    Deliberately never falls back to a bare recursive glob under `<plugins>/`: that would also match
    `<plugins>/marketplaces/<marketplace>/plugins/<skill>/...` - a raw git checkout of the plugin
    source kept in sync for `claude plugin update` to read, never `npm install`-ed, so a script found
    there can't actually run (e.g. a missing `node_modules` dependency). Only the two layouts a plugin
    is actually installed/run from are searched.

    Returns None if nothing resolves; the caller raises its own ProviderError with a source-specific
    message.
    """
    skill = skill or plugin
    d = _plugins_root(start_file)
    if not d:
        return None
    sibling = os.path.join(d, plugin, "skills", skill, rel_path)
    if os.path.exists(sibling):
        return sibling
    suffix = os.path.join("skills", skill, rel_path)
    matches = glob.glob(os.path.join(d, "cache", "*", plugin, "*", suffix))
    if not matches:
        return None

    def version_tuple(path):
        ver = path[:-(len(suffix) + 1)].rsplit(os.sep, 1)[-1]
        return tuple(int(n) for n in re.findall(r"\d+", ver))

    return max(matches, key=version_tuple)


def _plugins_root(start_file):
    """The first ancestor of `start_file` literally named `plugins`, or None."""
    d = os.path.dirname(os.path.abspath(start_file))
    while os.path.basename(d) != "plugins":
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent
    return d


def resolve_skill_dirs(start_file):
    """Map every sibling plugin's skill name to its resolved skill directory, using exactly the
    dev-repo-sibling-then-highest-installed-version choice `find_skill_script` makes.

    A worker session is told these up front because it otherwise has no way to turn a provider doc's
    `<name-skill>/scripts/x.js` placeholder into a real path: the version segment of the installed layout
    changes on every release, a SKILL.md names its scripts relative to its own directory, and the
    worker's cwd is the drainer's repo. Left to guess, a worker falls back to a drive-wide `find /`,
    which safe-compounds blocks (see its `detect_unbounded_wide_find` for why).

    Candidate names come from both layouts (the dev-repo siblings and every installed-cache plugin);
    a plugin whose skill isn't named after it (`<p>/skills/<p>/SKILL.md` missing) is simply omitted.
    """
    root = _plugins_root(start_file)
    if not root:
        return {}
    names = {n for n in os.listdir(root) if os.path.isdir(os.path.join(root, n))}
    names.update(os.path.basename(p) for p in glob.glob(os.path.join(root, "cache", "*", "*")))
    checkout = find_plugins_checkout()
    dirs = {}
    for name in sorted(names):
        skill_md = find_skill_script(start_file, name, "SKILL.md")
        if skill_md:
            dirs[name] = os.path.dirname(skill_md)
            local = _checkout_skill_dir(checkout, name)
            if local and _under_cache(dirs[name], root):
                dirs[name] = local
    return dirs


def _under_cache(path, plugins_root):
    return os.path.abspath(path).startswith(os.path.join(os.path.abspath(plugins_root), "cache") + os.sep)


def find_plugins_checkout():
    """The `plugins/` directory of this machine's local clone of the plugin marketplace repo, or None.

    A worker reads and edits plugin source in the clone because the installed cache is blocked to the
    Bash hook and overwritten on every update. The clone is found by looking for a git repo two levels
    under `~/Dev` (`~/Dev/<org>/<repo>`) whose origin names the marketplace repo, so no location is
    hardcoded.
    """
    for repo in sorted(glob.glob(os.path.join(os.path.expanduser("~"), "Dev", "*", "*"))):
        cfg = os.path.join(repo, ".git", "config")
        plugins = os.path.join(repo, "plugins")
        if not (os.path.isfile(cfg) and os.path.isdir(plugins)):
            continue
        try:
            with open(cfg, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        if re.search(r"url\s*=.*[/:]rrrutledge/rrrutledge-claude-code-plugins(\.git)?\s*$", text, re.M):
            return plugins
    return None


def _checkout_skill_dir(checkout, name):
    """`<checkout>/<name>/skills/<name>` when it exists and its Node dependencies resolve there, else None.

    A plugin whose package.json sits at the plugin root resolves its dependencies by Node's upward
    node_modules walk, so the clone needs `node_modules` beside that package.json (ship-plugin's sync
    installs it); a skill that installs into a per-user store resolves them from anywhere.
    """
    if not checkout:
        return None
    skill_dir = os.path.join(checkout, name, "skills", name)
    if not os.path.isfile(os.path.join(skill_dir, "SKILL.md")):
        return None
    pkg = os.path.join(checkout, name, "package.json")
    if os.path.isfile(pkg):
        try:
            with open(pkg, encoding="utf-8") as f:
                has_deps = bool(json.load(f).get("dependencies"))
        except (OSError, ValueError):
            has_deps = False
        if has_deps and not os.path.isdir(os.path.join(checkout, name, "node_modules")):
            return None
    return skill_dir


# ------------------------------------------------------------------------------ session launching
#
# Every Claude session the drainer starts - a worker, a diagnostic, the digest, a crash resume - is a
# headless `claude --bg` background session launched by session-mgr's bg_session module, the one
# launcher every plugin shares. It is resolved like any sibling skill script (dev-repo sibling first,
# else the highest installed version) and loaded once under the module name `bg_session`, so the
# drainer and its tests can stub its functions in one place. The names below are re-exported so the
# poller, the digest, and the tests keep importing them from here.

def session_mgr_script(name, skill="resume-sessions"):
    """Path to one of session-mgr's `<skill>/scripts/<name>` files, or None."""
    return find_skill_script(__file__, "session-mgr", os.path.join("scripts", name), skill=skill)


def _load_session_mgr(name, skill="resume-sessions"):
    """session-mgr's `<name>` module, loaded once under that name."""
    if name in sys.modules:
        return sys.modules[name]
    path = session_mgr_script(f"{name}.py", skill)
    if not path:
        raise ImportError(f"drainer: session-mgr's {name}.py was not found - install or update the "
                          "session-mgr plugin, which launches everything the drainer starts.")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


bg_session = _load_session_mgr("bg_session")
spawn_bg = bg_session.spawn_bg
ensure_session = bg_session.ensure_session
if "scratch_only" not in inspect.signature(ensure_session).parameters:
    # An installed session-mgr whose launch takes no scratch_only: start the session with spawn_bg, then
    # write the receipt, adding no before-you-start section beyond the one a caller writes itself.
    def ensure_session(*, cwd, model, name, prompt_file, lead, scratch_only=False):
        short_id = bg_session.spawn_bg(bg_session.prompt_seed(prompt_file, lead), model, cwd, name,
                                       scratch_only=scratch_only)
        return (short_id, bg_session.write_receipt(prompt_file, short_id)) if short_id else (None, None)
# Whether the installed session-mgr keeps the work record (a launch names its `work`, and work_holders
# says who holds each key), and the short id ensure_session returns when it handed an item to a running holder.
# An older one keeps none, so no conversation has a holder and each follow-up gets its own worker.
WORK_KEYS = "work" in inspect.signature(ensure_session).parameters
HANDED = getattr(bg_session, "HANDED", "handed")
work_holders = getattr(bg_session, "work_holders", lambda prefix="", agents=None: {})
write_receipt = bg_session.write_receipt
prompt_seed = bg_session.prompt_seed
session_name = bg_session.session_name
claude_agents = bg_session.claude_agents
# The Claude accounts registered under a name, `{name: config dir}`: none on an older session-mgr.
account_names = getattr(bg_session, "account_names", lambda: {})


def named_account(item):
    """The registered account an item's work runs on, or None for the general one, which also takes a name
    nobody has registered."""
    name = item.get("account")
    return name if name and name in account_names() else None


def launch_on(item):
    """The `account` keyword for a session-mgr call about a session on `item`: none for the general account."""
    name = named_account(item)
    return {"account": name} if name else {}


# An older session-mgr has no one-shot cache flags, so those calls keep the default cache.
ONE_SHOT_CACHE_FLAGS = getattr(bg_session, "ONE_SHOT_CACHE_FLAGS", [])
# The launch-time duplicate check every launched session gets. The two plugins update separately, so an
# installed session-mgr older than this builder adds no section rather than breaking every launch.
duplicate_check_section = getattr(bg_session, "duplicate_check_section", lambda agents, parent_id=None: "")
# The sessions that closed paused, waiting to be resumed, and every session that may now carry a
# worker's item: the guid its history continues under, then each session it handed its work to. An
# older session-mgr records no handoffs, or neither.
paused_sessions = getattr(bg_session, "paused_sessions", lambda agents: {})
def _own_chain_only():
    resolve = getattr(bg_session, "session_resolver", lambda: lambda session_guid: session_guid)()
    return lambda receipt: [(resolve(receipt), 0)]


holder_resolver = getattr(bg_session, "holder_resolver", _own_chain_only)
# Finding a live session and handing it a note. An older session-mgr offers no note, so the orphan wake
# note goes unsent; the live-entry lookup also serves the parked-worker close, so it has its own fallback.
live_agent = getattr(bg_session, "live_agent", lambda receipt, agents: next(
    (a for a in agents or [] if receipt in (a.get("id"), a.get("sessionId")) and a.get("pid")), None))
session_address = getattr(bg_session, "session_address", lambda receipt, agents: None)
send_note = getattr(bg_session, "send_note", lambda address, message, cwd: False)
# The session modes (opening.py asks the ones that judge the work). None on a session-mgr too old to have
# any of those, which reads as no mode being on.
try:
    modes = _load_session_mgr("modes", skill="modes")
except ImportError:
    modes = None
if not hasattr(modes, "active"):
    modes = None


def orphan_session_name(session_id, home=None):
    """The orphaned session's own name, read from its transcript (`~/.claude*/projects/*/<id>.jsonl`, which
    covers every account's config dir): the last `custom-title` record's name, else the last `ai-title`'s,
    else None. A leading `Resume: ` is dropped. Lines are
    screened by substring before parsing because a transcript can run to many MB."""
    home = home or os.path.expanduser("~")
    hits = glob.glob(os.path.join(home, ".claude*", "projects", "*", f"{session_id}.jsonl"))
    custom = ai = None
    for path in hits:
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                for line in f:
                    if '"custom-title"' in line:
                        key = "customTitle"
                    elif '"ai-title"' in line:
                        key = "aiTitle"
                    else:
                        continue
                    try:
                        rec = json.loads(line)
                    except ValueError:
                        continue
                    name = rec.get(key)
                    if isinstance(name, str) and name.strip():
                        if key == "customTitle" and rec.get("type") == "custom-title":
                            custom = name
                        elif key == "aiTitle" and rec.get("type") == "ai-title":
                            ai = name
        except OSError:
            continue
    name = (custom or ai or "").strip()
    if name.startswith("Resume:"):
        name = name[len("Resume:"):].strip()
    return name or None


# ---------------------------------------------------------------------------- correspondent identity
#
# `ProviderBase.correspondent` needs a stable answer to "who is this from" per item. For a DIRECT sender
# the envelope From address is that answer. For a RELAY sender it is NOT: a shared no-reply address (Securus/JPay's
# donotreply@jpay.com serves every incarcerated contact; LinkedIn notification mail comes from
# LinkedIn, not the person who wrote) fronts many real people, so the real identity has to be parsed
# out of the notification body. `RELAY_CORRESPONDENTS` is that per-relay parse; extend it by adding an
# entry.

RELAY_CORRESPONDENTS = (
    # Securus / JPay inmate-messaging notifications: "...new Message from: SAM RIVERA Please login...".
    {
        "tag": "securus",
        "from_rx": re.compile(r"@(?:jpay|securustech)\.(?:com|net)", re.I),
        "name_rxs": (re.compile(r"Message from:\s*(.+?)(?:\s+Please\b|[.\n]|$)", re.I),),
    },
    # LinkedIn message notifications: the person's name is in the subject, never the sender address.
    {
        "tag": "linkedin",
        "from_rx": re.compile(r"@linkedin\.com", re.I),
        "name_rxs": (
            re.compile(r"(?:new )?messages? from\s+(.+?)(?:\s+on LinkedIn|[.\n]|$)", re.I),
            re.compile(r"^(.+?)\s+sent you a message", re.I),
        ),
    },
)


def self_directed(item):
    """True when an email item is one Russell sent to himself - both `fromMe` and `toMe` set. That shape
    means the message is a deliberate self-note he captured for the pod (a task to kick off, or a memo to
    keep), never inbound mail from someone else. It is the same from-and-to-me shape `relay_correspondent`
    gives no correspondent identity. A source that sets neither field (Slack/Teams/Trello) is never
    self-directed, so this reads False for them and the triage signal built on it stays email-only without
    any per-source branching."""
    return bool(item.get("fromMe") and item.get("toMe"))


def written_by_owner(item):
    """True for an inbox message Russell wrote, to himself or to anyone else (`ProviderBase.mark_own_mail`). A
    bare `fromMe` is not enough: a Teams chat carries it to say he sent the chat's last message."""
    return self_directed(item) or bool(item.get("ownMail"))


# The header lines the email helpers' show output carries (ms-graph `mail.js --show`, gmail
# `gmail.js --show-imap`), in the block above the body: `Attachments:` names each file attachment as
# `name (contentType)`, joined by ` | `; `Inline images:` names the images the body shows the same way,
# with their size; and the "Look at the inline images" line after it tells a reader how to save them.
ATTACHMENTS_LINE = re.compile(r"^Attachments: (.+)$", re.MULTILINE)
INLINE_IMAGES_LINE = re.compile(r"^Inline images: (.+)$", re.MULTILINE)
_LOOK_LINE = re.compile(r"^Look at the inline images:.*\n?", re.MULTILINE)


def _header_entries(show_text, line_re):
    # Only the header block is searched (everything before the first blank line), so a body that happens
    # to quote one of these lines is never mistaken for it.
    header = (show_text or "").split("\n\n", 1)[0]
    m = line_re.search(header)
    return [a.strip() for a in m.group(1).split(" | ") if a.strip()] if m else []


def parse_attachments(show_text):
    """The file attachments named in a show dump's header, in the order the helper listed them."""
    return _header_entries(show_text, ATTACHMENTS_LINE)


def parse_inline_images(show_text):
    """The inline images named in a show dump's header: pictures the message's body shows."""
    return _header_entries(show_text, INLINE_IMAGES_LINE)


def new_message_excerpt(raw, limit=1500):
    """From a `gmail.js --show` dump (Subject/From/To/Cc/Date header lines, then the body), keep the
    header lines and the new message text, dropping the quoted reply chain. The To/Cc lines are kept
    on purpose - they're how triage tells a message aimed at Russell from one where he's only a CC.
    The quote chain begins at the first `On <date> … wrote:` attribution or the first `>`-quoted line."""
    kept = []
    for line in drop_look_line(raw).splitlines():
        s = line.strip()
        if s.startswith(">") or re.match(r"^On .*wrote:\s*$", s):
            break
        kept.append(line)
    return "\n".join(kept).strip()[:limit]


def drop_look_line(show_text):
    """A show dump without the header's "Look at the inline images" line. That line addresses a reader at
    the command line: triage and the security screen can open nothing, and a captured item's images are
    already saved. A body line with the same words stays, since only the header block is edited."""
    header, sep, body = (show_text or "").partition("\n\n")
    return _LOOK_LINE.sub("", header).rstrip("\n") + sep + body


ATTACHMENT_TEXT_LIMIT = 20000
_TEXT_EXTS = {".txt", ".csv", ".md", ".json", ".ics", ".eml", ".log"}
_HTML_EXTS = {".html", ".htm"}


def _strip_tags(markup):
    return html.unescape(re.sub(r"<[^>]+>", " ", markup))


def draft_body(shown):
    """The body of a draft as `gmail.js --show-draft` or `mail.js --show --html` prints it: everything
    after the header block, which ends at the first blank line."""
    return (shown or "").replace("\r\n", "\n").partition("\n\n")[2].strip()


def attachment_text(path):
    """The readable text of one saved attachment, or None when the file is a kind plain code can't read
    (an image, a spreadsheet, a zip) and the worker opens it from its saved path instead. PDF via pypdf,
    .docx from its word/document.xml, HTML with tags stripped, plain-text kinds as-is; capped at
    ATTACHMENT_TEXT_LIMIT characters."""
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext == ".pdf":
            from pypdf import PdfReader
            text = "\n".join(page.extract_text() or "" for page in PdfReader(path).pages)
        elif ext == ".docx":
            with zipfile.ZipFile(path) as z:
                xml = z.read("word/document.xml").decode("utf-8", "replace")
            text = _strip_tags(re.sub(r"</w:p>", "\n", xml))
        elif ext in _HTML_EXTS:
            with open(path, encoding="utf-8", errors="replace") as f:
                text = _strip_tags(f.read())
        elif ext in _TEXT_EXTS:
            with open(path, encoding="utf-8", errors="replace") as f:
                text = f.read()
        else:
            return None
    except Exception:  # noqa: BLE001 - a corrupt or encrypted file is just unreadable, never a capture failure
        return None
    text = "\n".join(re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines())
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    text = text[:ATTACHMENT_TEXT_LIMIT] if text else ""
    links = _attachment_links(path, ext)
    if links:
        text += "\n\nLinks in this file:\n" + "\n".join(f"- {u}" for u in links)
    return text.strip() or None


def _attachment_links(path, ext):
    """The hyperlink targets inside a PDF or .docx, which the extracted text drops (a figure's source link
    is usually only a link behind its words). Deduplicated in file order; empty for other kinds."""
    try:
        if ext == ".pdf":
            from pypdf import PdfReader
            urls = []
            for page in PdfReader(path).pages:
                for ref in page.get("/Annots") or []:
                    action = ref.get_object().get("/A")
                    uri = action.get_object().get("/URI") if action else None
                    if uri:
                        urls.append(str(uri))
        elif ext == ".docx":
            with zipfile.ZipFile(path) as z:
                rels = z.read("word/_rels/document.xml.rels").decode("utf-8", "replace")
            urls = [html.unescape(m) for m in re.findall(r'Target="([^"]+)"[^>]*TargetMode="External"', rels)]
        else:
            return []
    except Exception:  # noqa: BLE001 - links are a bonus; an unreadable structure just yields none
        return []
    return list(dict.fromkeys(urls))


_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".heic", ".heif", ".avif", ".tif", ".tiff"}
_IMAGE_NOTE = ("(an image in this message, part of what it says - open the saved file and look at it before "
               "judging or answering the message)")
_IMAGES_UNSAVED = ("Saving these inline images failed: {}. Save them with the mail skill's save command for the "
                   "MessageId above, and look at them before judging or answering the message.")


def attachments_section(att_dir, inline_images=()):
    """The `## Attachments` section a captured email body ends with: one entry per file saved in att_dir
    (the file attachments and the inline images the body shows), each with its saved path and its text (or
    a line saying to open the file when it has no extractable text). Any of the message's `inline_images`
    (the header's entries) with no saved file is named as still needing saving. Empty when there is neither."""
    files = sorted(os.listdir(att_dir)) if os.path.isdir(att_dir) else []
    unsaved = [name for name in (e.rsplit(" (", 1)[0] for e in inline_images) if name not in files]
    if not files and not unsaved:
        return ""
    parts = ["\n\n## Attachments\n"]
    if unsaved:
        parts.append(f"\n{_IMAGES_UNSAVED.format(', '.join(unsaved))}\n")
    for name in files:
        path = os.path.join(att_dir, name)
        text = attachment_text(path)
        unread = (_IMAGE_NOTE if os.path.splitext(name)[1].lower() in _IMAGE_EXTS
                  else "(no text extracted - open the saved file to read it)")
        parts.append(f"\n### {name}\n\nSaved: {path}\n\n{text or unread}\n")
    return "".join(parts)


def from_identity(item):
    """The default correspondent identity for a DIRECT sender: their email address, lowercased. When a
    person emails from their own address the From address IS the correspondent, so two messages from them
    share this key. Returns None when there is no address at all (a source with no sender notion)."""
    addr = (item.get("fromAddress") or "").strip().lower()
    if not addr:
        m = re.search(r"<([^>]+)>", item.get("from") or "")
        addr = (m.group(1) if m else (item.get("from") or "")).strip().lower()
    return addr or None


def relay_correspondent(item, get_body):
    """Correspondent identity for a sender whose envelope From address should NOT be used as-is. Covers
    two distinct cases, both resolved here so `correspondent()` stays a plain two-way dispatch:
      - a RELAY: a shared no-reply that fronts many real people and so does not identify who wrote
        (e.g. Securus/JPay). Its identity has to be extracted from the subject/preview/body instead.
      - Russell's OWN MAIL (a self-note, or `ownMail`): it all shares his own few
        addresses, so using the address as-is would collapse it all into one correspondent. Content
        extraction is the wrong tool here too (recurring or near-duplicate subjects, e.g. two "Research
        plane ticket prices" notes sent seconds apart, would collide) - his own mail has no correspondent.

    Returns one of three things:
      - a namespaced identity string when the item is from a known relay and the correspondent's name is
        extractable from its subject / preview / body (e.g. Securus's "Message from: SAM RIVERA"),
      - None when there is no identity - a relay whose name can't be extracted, or his own mail -
        rather than the shared From address, which would wrongly collapse two different real people
        (or all his own mail) onto one key,
      - False when the sender is a plain direct sender, so the caller uses the ordinary from-address
        identity.

    The tag namespaces the extracted name so it can never collide with a real from-address, and the body
    (`get_body()`, an expensive per-item fetch) is consulted only after the cheap in-memory subject and
    preview both miss."""
    if written_by_owner(item):
        return None
    sender = item.get("fromAddress") or item.get("from") or ""
    for relay in RELAY_CORRESPONDENTS:
        if not relay["from_rx"].search(sender):
            continue

        def extract(text):
            for rx in relay["name_rxs"]:
                m = rx.search(text or "")
                if m:
                    name = re.sub(r"\s+", " ", m.group(1)).strip().lower()
                    if name:
                        return f"relay|{relay['tag']}|{name}"
            return None

        for text in (item.get("subject"), item.get("preview")):
            hit = extract(text)
            if hit:
                return hit
        return extract(get_body())  # body fetched only after the cheap fields miss; None -> never hold
    return False


# ---------------------------------------------------------------------------- envelope authentication
#
# The security screen judges an email's CONTENT, but the `From:` line it judges against is spoofable.
# The real provenance is the SPF/DKIM/DMARC verdict the RECEIVING system stamps into the message's
# `Authentication-Results` header (and the standalone `Received-SPF`) - a header the sender cannot forge,
# since it's written on arrival. The email adapters fetch those raw header values (mail.js / gmail.js
# `--auth`) and hand them here; this turns them into a compact summary the screen weighs alongside the
# content. Parsing lives in this ONE place so both email adapters interpret identically.

def _auth_domain_of(value):
    """The bare domain from an Authentication-Results value that may be an email (`bounce@x.com`), an
    address in angle brackets, or already a bare domain. Lowercased, with any leading/trailing dots or
    quotes stripped. Returns None for an empty value."""
    v = (value or "").strip().strip('<>"\'').lower()
    if "@" in v:
        v = v.split("@", 1)[1]
    v = v.strip().strip(".")
    return v or None


def _registrable_domain(domain):
    """A crude eTLD+1 (the last two labels) for the alignment hint only - `mail.chase.com` and
    `chase.com` share `chase.com`, so a subdomain still reads as aligned. Deliberately approximate
    (it treats `co.uk` as the registrable domain); the screen uses `aligned` as one advisory signal,
    never as a hard verdict, and DMARC=pass already establishes real alignment on its own."""
    if not domain:
        return None
    parts = domain.split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else domain


def _auth_verdict(method, blob):
    """The verdict for one auth method (`dmarc`/`dkim`/`spf`) parsed out of the combined
    Authentication-Results text. DKIM can appear several times (one per signature); a single valid
    signature authenticates, so a `pass` among them wins, else the first verdict seen. Returns the
    lowercased verdict word (`pass`, `fail`, `softfail`, `none`, ...) or None when the method is absent."""
    vals = [m.lower() for m in re.findall(rf'\b{method}=([A-Za-z]+)', blob or "", re.I)]
    if not vals:
        return None
    return "pass" if "pass" in vals else vals[0]


def parse_email_auth(from_address, auth_results, received_spf=None):
    """A compact envelope-authentication summary for the security screen, or None when the receiving
    system stamped no auth headers at all (so there's nothing to weigh - absence is never treated as a
    signal, since it can be a fetch limitation rather than a real gap). `auth_results` and `received_spf`
    are the raw header-value lists the adapters get from mail.js / gmail.js `--auth`.

    The returned dict carries the verdicts (`dmarc`/`dkim`/`spf`, plus Microsoft's composite
    `compauth` when present - each a verdict word or None), the domain the recipient SEES (`fromDomain`,
    from the From address) versus the domain that actually authenticated (`sendingDomain`, the SPF
    envelope-from or the DKIM signing domain), an `aligned` hint, and a one-line `summary` the screen can
    read directly. The screen weighs it per engine/screen.md: an auth failure paired with a
    red-line-inducing or impersonation ask is a strong flag, while authenticated mail from a known party
    is corroboration.

    `compauth` (composite authentication) is Microsoft's own verdict on same-domain provenance: it is
    what a shared-domain provider like outlook.com needs to tell one mailbox's mail from another user
    spoofing that mailbox's From, since DKIM/DMARC there only prove the message came from *some*
    outlook.com sender (the signing domain is shared). A self-addressed message that passes both DMARC
    and compauth is genuinely from the owner's own mailbox - the basis the poller uses to mark an
    authenticated self-email (see judging's `_self_authenticated`)."""
    ar = " ; ".join(a for a in (auth_results or []) if a)
    spf_hdr = " ; ".join(s for s in (received_spf or []) if s)
    if not ar and not spf_hdr:
        return None

    dmarc = _auth_verdict("dmarc", ar)
    dkim = _auth_verdict("dkim", ar)
    spf = _auth_verdict("spf", ar)
    compauth = _auth_verdict("compauth", ar)
    if spf is None and spf_hdr:  # a standalone Received-SPF header leads with its verdict word
        m = re.match(r'\s*([A-Za-z]+)', spf_hdr)
        spf = m.group(1).lower() if m else None

    from_domain = _auth_domain_of(from_address)
    mailfrom = None
    m = re.search(r'smtp\.mailfrom=([^\s;]+)', ar, re.I)
    if m:
        mailfrom = _auth_domain_of(m.group(1))
    if not mailfrom and spf_hdr:
        m = re.search(r'envelope-from=([^\s;]+)', spf_hdr, re.I)
        if m:
            mailfrom = _auth_domain_of(m.group(1))
    dkim_d = None
    m = re.search(r'header\.d=([^\s;]+)', ar, re.I)
    if m:
        dkim_d = _auth_domain_of(m.group(1))
    sending_domain = mailfrom or dkim_d

    # DMARC=pass means SPF or DKIM passed AND aligned with the From domain, so it establishes alignment on
    # its own. Otherwise fall back to the crude registrable-domain comparison, and leave it unknown when a
    # domain is missing.
    if dmarc == "pass":
        aligned = True
    elif from_domain and sending_domain:
        aligned = _registrable_domain(from_domain) == _registrable_domain(sending_domain)
    else:
        aligned = None

    def word(v):
        return v if v else "absent"

    parts = [f"DMARC={word(dmarc)}", f"DKIM={word(dkim)}", f"SPF={word(spf)}"]
    if compauth:
        parts.append(f"compAuth={compauth}")
    summary = " ".join(parts)
    if from_domain:
        summary += f"; From domain {from_domain}"
        if sending_domain and sending_domain != from_domain:
            summary += f", authenticated sending domain {sending_domain}"
            if aligned is False:
                summary += " (misaligned with From)"
    return {
        "dmarc": dmarc, "dkim": dkim, "spf": spf, "compauth": compauth,
        "fromDomain": from_domain, "sendingDomain": sending_domain,
        "aligned": aligned, "summary": summary,
    }


SEEN_STATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "seen-state.js")


def load_seen(runtime_dir, source):
    """The `{id: {triage}}` map of every item the poller has already recorded for `source` in
    `<runtime_dir>/seen.json`; a missing or corrupt file reads as `{}` (fail-safe).

    An id is recorded here the moment the poller acts on the item - dispatches a worker for a needs-you or
    auto-handle item, or queues an fyi/junk item for the digest. An item the poller held (a correspondent
    still being worked, or poller-core step 5 held it) is left UNrecorded and waits on the pending list for a later dispatch pass,
    so exactly the not-yet-started items are the ones absent from this map. `collect_new` in the poller
    reads it to drop already-seen items from a cycle; the digest reads it to count the not-yet-started
    backlog the same way, off persisted state rather than any live-process scan. Stdlib-only, so both the
    headless poller and the digest launcher share it without a Node round-trip.

    A key starting with `_` is reserved (the acknowledgement ledger lives under `_acks`, see
    `load_ack_ledger`) and is never a source, so asking for one reads as nothing seen."""
    if not source or source.startswith("_"):
        return {}
    try:
        with open(os.path.join(runtime_dir, "seen.json"), encoding="utf-8") as f:
            return (json.load(f) or {}).get(source, {})
    except (OSError, ValueError, AttributeError):
        return {}


ACK_LEDGER_KEY = "_acks"


def load_ack_ledger(runtime_dir):
    """The acknowledgement ledger, `{conversation key: entry}`, read from the reserved `_acks` key in
    seen.json. Writes go through `seen-state.js ack-set`, the one writer of seen.json. A missing or corrupt
    file reads as `{}`; the live-thread check still blocks a second ack then, because the first ack is a
    message from Russell sent after the item arrived."""
    try:
        with open(os.path.join(runtime_dir, "seen.json"), encoding="utf-8") as f:
            ledger = (json.load(f) or {}).get(ACK_LEDGER_KEY, {})
        return ledger if isinstance(ledger, dict) else {}
    except (OSError, ValueError, AttributeError):
        return {}


def load_providers(provider_names, search_dirs, cfg=None, on_error=None):
    """Load each enabled provider's `Provider(ProviderBase)` from `<dir>/<name>-adapter.py`, trying
    `search_dirs` in order (the plugin's own `providers/` first, then a machine-local `providers/`).

    Shared by the two entry points that drive providers - the fast-loop poller and the daily digest -
    so they resolve, construct, and configure adapters identically. When `cfg` is given each instance's
    `configure(cfg)` runs. Each provider is isolated: a missing adapter, a typed `ProviderError`, or any
    import/construction error is handed to `on_error(name, message, kind)` (when supplied) and that one
    provider is skipped, so a single broken adapter never blocks the rest. `kind` is `"missing"` when no
    adapter file exists, the `ProviderError.kind` (`auth`/`config`) for a typed failure, else `"config"`.
    Returns the list of loaded instances."""
    providers = []
    for name in provider_names:
        path = next((os.path.join(d, f"{name}-adapter.py") for d in search_dirs
                     if os.path.exists(os.path.join(d, f"{name}-adapter.py"))), None)
        if not path:
            if on_error:
                on_error(name, f"no adapter at {name}-adapter.py in any of {search_dirs}", "missing")
            continue
        try:
            spec = importlib.util.spec_from_file_location(f"{name.replace('-', '_')}_adapter", path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            prov = mod.Provider()
            if cfg is not None:
                prov.own_addresses = cfg.get("own_addresses") or ()
                prov.configure(cfg)
                prov.account = prov._str_knob(prov._config_block(cfg.get("repo")), "account")
            providers.append(prov)
        except ProviderError as e:
            if on_error:
                on_error(name, str(e), e.kind)
        except Exception as e:  # a broken adapter import shouldn't take the whole load down
            if on_error:
                on_error(name, f"adapter load error: {e}", "config")
    return providers


def received_dt(item):
    """When an enumerated item arrived, as a timezone-aware datetime: its `arrived` field where the
    adapter sets one (its `received` is then a ranking date), else `received`. None when it is
    absent or not a real timestamp. A naive value is read as UTC; a trailing `Z` is accepted. Trello's
    `received` sentinel (`(no date)`) and any other non-timestamp string return None, so the backlog
    barometer's oldest-pending computation simply skips items that carry no real arrival time."""
    ts = item.get("arrived") or item.get("received")
    if not ts or not isinstance(ts, str):
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class ProviderBase:
    """The interface the poller drives. Subclasses live in providers/<name>-adapter.py."""
    name = None

    # Whether this provider's pending items are a human-touch work queue that belongs in the digest's
    # backlog-depth barometer. True for the queues Russell actually drains (inbox mail, Slack, Trello,
    # Teams). A scanner over a standing folder that is never worked to zero - the Junk-folder
    # false-positive net - sets this False so its hundreds of resident messages don't swamp the "how much
    # is left to drain" signal; such a provider is skipped entirely by the barometer (its own listing is
    # never even fetched for the count).
    count_in_backlog = True

    # The `account:` line of the provider's block in drainer-local/config.md, set by load_providers.
    account = None

    # Every email address that is Russell's: the top-level `own_addresses:` line of drainer-local/config.md, set by
    # load_providers.
    own_addresses = ()

    def account_for(self, item):
        """The name of the Claude account `item`'s work runs on, or None for the general one. A provider whose
        items don't all share the source's own account overrides this."""
        return self.account

    def configure(self, cfg):
        """Optional hook: receive the parsed drainer config (incl. `repo`) after construction. Adapters
        that drain user-configured targets (e.g. trello boards) override this; inbox adapters ignore it."""
        return None

    def _config_block(self, repo, name=None):
        """The indented body of `providers.<name>` (default: this provider's) in the repo's
        drainer-local/config.md, or "" when there is no repo, file, or block."""
        if not repo:
            return ""
        out, in_block = [], False
        for line in config_text(repo).splitlines():
            if re.match(rf"^  {re.escape(name or self.name)}\s*:\s*(?:#.*)?$", line):
                in_block = True
                continue
            if in_block:
                if re.match(r"^  \S", line) or re.match(r"^\S", line):
                    break
                out.append(line)
        return "\n".join(out)

    @staticmethod
    def _int_knob(block, key, default):
        m = re.search(rf"^\s*{re.escape(key)}\s*:\s*(\d+)\s*(?:#.*)?$", block, re.MULTILINE)
        return int(m.group(1)) if m else default

    @staticmethod
    def _str_knob(block, key):
        # The lazy `.+?` stops right before a trailing ` # comment`, so an inline comment is never
        # captured as part of the value.
        m = re.search(rf"^\s*{re.escape(key)}\s*:\s*(.+?)\s*(?:#.*)?$", block, re.MULTILINE)
        return m.group(1).strip().strip('"\'') if m else None

    @staticmethod
    def _list_knob(block, key):
        """An inline list `key: [a, b, c]` from the block, [] when absent or empty."""
        m = re.search(rf"^\s*{re.escape(key)}\s*:\s*\[(.*?)\]\s*(?:#.*)?$", block, re.MULTILINE)
        if not m or not m.group(1).strip():
            return []
        return [x.strip().strip('"\'') for x in m.group(1).split(",") if x.strip()]

    def enumerate(self, limit):
        """Return a list of candidate item dicts (newest-first, up to `limit`). A provider that skips its
        listing this cycle raises ListingSkipped rather than returning an empty list."""
        raise NotImplementedError

    def mark_own_mail(self, msgs):
        """An inbox listing with the mail Russell wrote marked, from any of `own_addresses`: `fromMe` and `toMe`
        both set on a note to himself, one whose every recipient is an address of his, and `ownMail` on any
        other. `fromOtherAddress` marks one sent from an address other than the mailbox's own. A Junk listing
        stays unmarked: forging the owner's From is a common spam trick, and a mark argues for keeping it.
        A listing with no `recipients`, from an older mail script, keeps the script's own `toMe`."""
        own = {a.lower() for a in self.own_addresses}
        for m in msgs:
            sender = (m.get("fromAddress") or "").lower()
            if not m.get("fromMe") and sender in own:
                m["fromMe"] = m["fromOtherAddress"] = True
            if m.get("fromMe"):
                if "recipients" in m:
                    to = [a.lower() for a in m["recipients"]]
                    m["toMe"] = bool(to) and all(a in own or a == sender for a in to)
                m["ownMail"] = not m["toMe"]
        return msgs

    def skipped(self):
        """Items the last enumerate set aside as never to be read. They are in none of its results; a
        live poll passes each to `clear`."""
        return []

    # A self-throttle for a provider whose listing is too heavy to run every cycle: enumerate calls
    # skip_if_polled_within first, and mark_polled once a listing completes, so a failed listing is retried
    # next cycle. The last run is kept in `<runtime_dir>/<name>-poll-state.json`; with no runtime_dir (a
    # test, a dry tool) nothing is throttled.
    def _poll_state_path(self):
        runtime_dir = getattr(self, "runtime_dir", None)
        return os.path.join(runtime_dir, f"{self.name}-poll-state.json") if runtime_dir else None

    def skip_if_polled_within(self, minutes):
        """Raise ListingSkipped when the last completed listing ran less than `minutes` ago."""
        p = self._poll_state_path()
        try:
            with open(p, encoding="utf-8") as f:
                last = datetime.fromisoformat(json.load(f)["last_run"])
        except (TypeError, OSError, ValueError, KeyError):
            return
        if (datetime.now(timezone.utc) - last).total_seconds() < minutes * 60:
            raise ListingSkipped(f"{self.name}: listed within the last {minutes} minutes; skipped this cycle")

    def mark_polled(self):
        p = self._poll_state_path()
        if not p:
            return
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(f"{p}.tmp", "w", encoding="utf-8") as f:
            json.dump({"last_run": datetime.now(timezone.utc).isoformat()}, f)
        os.replace(f"{p}.tmp", p)

    def pending_summary(self, exclude_ids=frozenset(), limit=500):
        """A cheap read-only measure of what this provider currently has waiting, for the daily digest's
        backlog-depth barometer (never the poller). Returns `{"count": int, "oldest_received": <iso str
        or None>, "capped": bool}`.

        The default reads it straight off `enumerate(limit)` - the same envelope-only candidate listing
        the poller starts a cycle from, which captures no bodies, so this adds no body-fetch cost. Each
        listed item not `recorded` in `exclude_ids` (under its `stable_id` or a legacy id) counts as
        pending; `exclude_ids` is the set
        of this provider's ids already parked in the digest queue (fyi/junk/auto-handle items
        intentionally awaiting the digest), so those never inflate the needs-you barometer. `oldest_received`
        is the earliest real arrival time among the pending items (via `received_dt`, which skips items with
        no timestamp), rendered ISO-8601 UTC; it is None when no pending item carries one. `capped` is True
        when the listing filled the whole `limit` page, so the real count is at least this many (the report
        renders it as "N+").

        A provider that can't enumerate this run raises `ProviderError`, which the caller isolates per
        source, so one dark source degrades to "unavailable" rather than aborting the whole report. A
        provider that skips its listing this run (ListingSkipped, a self-throttle) is measured from its
        entries on the poller's pending list instead, which hold every item it last listed that still
        waits for a worker."""
        try:
            listing = self.enumerate(limit)
        except ListingSkipped:
            listing = [e for e in pending_list.load_all(getattr(self, "runtime_dir", None) or "")
                       if e.get("_source") == self.name]
        pending = [it for it in listing if not self.recorded(it, exclude_ids)]
        received = sorted(dt for dt in (received_dt(it) for it in pending) if dt)
        oldest = received[0].astimezone(timezone.utc).isoformat() if received else None
        return {"count": len(pending), "oldest_received": oldest, "capped": len(listing) >= limit}

    def triage_text(self, item):
        """The body text the triage step shows the model for this item. Default: the light `preview`
        that `enumerate` already attached. Adapters whose `enumerate` returns no usable body (e.g. the
        gmail adapter, where the envelope listing carries no preview) override this to fetch a
        quote-stripped excerpt of the new message - so triage classifies on real content, not just the
        subject line. Called only for the NEW items being triaged, so a per-item fetch here stays cheap."""
        return item.get("preview") or ""

    def triage_signal(self, item):
        """A compact per-item signal the TRIAGE step weighs on top of the content, merged into the triage
        payload, or None when this source contributes none. The default surfaces the self-directed flag
        (`{"selfEmail": True}` for a self-note, per `self_directed`) so triage never has to
        infer that a note is Russell-to-Russell by matching the From line against context.md - a self-note
        is flagged deterministically off the enumerate fields. It lives in the base (not an email-only
        override like screen_signal) because it needs no per-item fetch: `self_directed` reads fields the
        enumerate already carried, and a source with no such fields reads False, so platform sources
        inherit None without any branching. Mail he wrote to anyone else (`mark_own_mail`) gets
        `{"ownMail": True, "recipients": [...]}` instead, so triage can tell a note to himself from mail to someone
        else. An adapter with an additional triage signal overrides this and
        merges the base result in. Called only for items being triaged, so it stays cheap."""
        if self_directed(item):
            return {"selfEmail": True}
        return {"ownMail": True, "recipients": item.get("recipients") or []} if item.get("ownMail") else None

    def screen_signal(self, item):
        """A compact per-item signal the security screen weighs ON TOP OF the content, or None when this
        source has none. Email adapters override it to surface the envelope-authentication summary
        (SPF/DKIM/DMARC verdict + the true sending domain vs the From display, via parse_email_auth) -
        the provenance the spoofable `From:` line can't give. Platform sources (Slack/Teams/Trello) have
        native auth and no envelope to spoof, so they inherit this None and the screen weighs content
        alone. Called only for items being screened (a subset of a cycle), so a per-item fetch here is
        cheap, mirroring triage_text."""
        return None

    def _fetch_body(self, item):
        """The message body used only for relay-correspondent extraction, and only when the subject and
        preview don't already carry the name. Empty by default; email adapters that can fetch a body
        override it so a relay whose name lives only in the body still resolves."""
        return ""

    # Whether the poller holds a second item sharing this source's `correspondent()` identity out of
    # dispatch while an earlier one has an open worker - a source's single-flight lock; see
    # engine/poller-core.md "Hold by correspondent".
    holds_by_correspondent = False

    def correspondent(self, item):
        """A stable identity for WHO an item is from. The ack sweep sends one ack per person and skips a
        person with a worker open; a source with `holds_by_correspondent` also holds dispatch on it. A
        direct sender keys on their from-address; a sender whose address shouldn't be used as-is (a relay
        fronting many real people, or his own) is resolved by `relay_correspondent` instead - see its
        docstring. None means there is no identity."""
        relay = relay_correspondent(item, lambda: self._fetch_body(item))
        return relay if relay is not False else from_identity(item)

    def conversation_key(self, item):
        """A stable key for the conversation an item belongs to: an email thread, a Slack thread, a chat.
        The poller hands a new item to the live worker already holding its conversation instead of
        launching a second worker on it, so one conversation has one live worker, and the ack sweep keys
        its ledger on it. `<source>|<conversation>`, namespaced by provider so two sources' ids never
        collide; the ack ledger stores this form, so it stays fixed. None (the default) means the source
        has no conversation to key on, so its items always dispatch on their own.
        Pending needs-you items sharing a key in one dispatch pass launch together as one batch worker,
        so a source can also key a batch of like items on it."""
        return None

    def batch_title(self, items):
        """The subject part of a batch worker's session title, given the batch's items as enumerated,
        lead first; called only for a launch holding more than one item. The poller puts the source label
        in front, as it does for one item's subject. A subject also marks the conversation as a named batch,
        which forwarding caps (see BATCH_MAX in dispatch.py). None (the default) titles the launch by its
        lead item's title plus "(+N more)"."""
        return None

    def stable_id(self, item):
        """A deterministic id for an item (stable across cycles), used for seen-state. Give each
        distinct object its own id by keying it on the source's own unique id (see `tagged_id`): the
        poller keys triage, capture and dispatch on it, so a shared id merges two messages into one item."""
        raise NotImplementedError

    def legacy_ids(self, item):
        """Ids this item may have been recorded under by an earlier id scheme, so changing `stable_id`
        keeps already-handled items recorded (see `recorded`). The default, no earlier scheme, is empty.
        Any item whose old id matches a key recorded before the change counts as recorded, so a message
        the old scheme merged into another stays merged."""
        return ()

    def recorded(self, item, ids):
        """True when `ids` (seen-state keys, digest-queue ids) holds the item under its id or a legacy id."""
        return (item.get("_id") or self.stable_id(item)) in ids or any(i in ids for i in self.legacy_ids(item))

    def capture(self, item, iid, runtime_dir):
        """Write the item's files under <runtime_dir>/items/ and return the path to <id>.json."""
        raise NotImplementedError

    def clear(self, item):
        """Archive this item's source object at triage time: for an fyi/junk item being queued for the
        daily digest, and for a needs-you item the moment its worker spawns (the open session is then the
        tracker, so the source holds only untriaged items). An inbox provider whose CLEAR is a reversible archive overrides this so a message
        Russell has effectively already dispositioned leaves his inbox the moment it's triaged, rather
        than sitting there as noise until he approves clearing it at the digest. Return True on a
        successful archive, False on a failure. The default returns None: the provider has no safe
        poll-time archive (its CLEAR isn't a plain archive, or the source has no inbox), so its fyi/junk
        items stay put and the digest clears them on Russell's approval.

        Called by the poller for a `skipped()` item as soon as it is listed, and for every other item only
        AFTER it is safely captured, queued for the digest, and recorded seen, so a failed or absent clear never loses the item: an item whose clear fails just stays in
        the inbox until the digest, which still clears it on Russell's review."""
        return None

    def rescue(self, item):
        """Move a misfiled item out of a holding folder into the folder another provider enumerates, so that
        provider's normal path (triage, worker or digest) handles it. Only a provider whose folder is a
        holding area, not a work queue (the Junk folder), overrides this; it is the only thing such a
        provider does with a non-junk item, so an item is never worked from two providers at once. Return
        True on success, False on failure (the poller leaves a failed item unrecorded and retries next
        cycle). The default returns None: this provider dispatches its own items."""
        return None

    # ---- conversations: read a thread, reply into it ----
    # A conversational source (the email providers and Slack) overrides these; the defaults mark a source
    # with no conversation to read or reply into.

    def thread_state(self, item):
        """The live state of the item's conversation, read fresh from the source:
        `{"messages": [{"fromMe": bool, "sent": iso, "isDraft": bool}], "hasDraft": bool,
        "listUnsubscribe": bool, "link": str}`. None when the read failed. A source that shows who reacted
        to a message sets `"reactedByMe": True` on each message Russell reacted to; a reaction that arrives
        as its own message is already a message from him."""
        return None

    def find_message(self, message_id):
        """This source's own copy of an email, by RFC822 Message-ID, as an item `thread_state`,
        `reply_target`, and `send_reply` accept; None when the source doesn't hold it or isn't a mailbox.
        Raises ProviderError when the lookup fails."""
        return None

    def reply_target(self, item):
        """Where a reply to the item goes, as `{flag: value}` for the source's own stage and send-draft
        commands (`--<flag>=<value>`). The default is an email reply, to the item's message."""
        return {"message-id": item.get("id") or item.get("messageId")}

    def send_reply(self, item, draft_id):
        """Send the reply draft `draft_id`, staged at `reply_target(item)`, as it stands, Russell's edits
        included, through the source's own `--send-draft`, leaving the item itself untouched (still in the
        inbox, still unread). Returns a reference to the sent message whose `text` is what went out, plus
        a `warning` when it went out with a side effect to tell Russell about; raises ProviderError when
        nothing was sent."""
        raise ProviderError(f"{self.name} has no reply send path", kind="config")

    def still_in_inbox_ids(self):
        """Optional: the set of this provider's message ids currently sitting in the live Inbox. This
        is what the poller's reconcile reads completion off - an item whose message is gone from the
        inbox was handled; one still sitting there, with no live worker session on it, was not.
        Return None if this provider has no such check available this run (a transient failure) or no
        meaningful notion of "still in inbox" at all (Slack, Teams) -- the reconcile skips it. The trello
        adapter overrides this: its analog is the set of currently-startable card ids (see its override).
        """
        return None

    def search_records(self, terms):
        """The records this source keeps that name any of `terms` (people, companies, platforms, email
        addresses, identifiers), for worker-core §2's "Search around before concluding", which runs it
        through `search_around.py` for every enabled provider. Each term arrives as the worker typed it,
        so match it as whole words with case ignored. Returns `[{"title", "url", "lines"}]`, one
        per record, `lines` holding what a worker reads before deciding the move: the record's fields and
        its newest history. A source whose items are tracked records (a tracking sheet, a CRM) overrides
        this, so an item that arrives on another source still finds its record. Raises ProviderError when
        the read fails. The default returns [], for a source that keeps no records or whose search
        `search_around.py` already runs itself (Trello)."""
        return []

    def finished_since(self, records):
        """Optional: `{item id: when it finished}` for each captured item record (`{item id: record}`)
        whose source object has reached a terminal state that no worker can still act on, the time
        being when the source last changed. The poller closes a parked worker whose every item is in
        this map (close_finished_workers). An item whose state
        can't be read this run is left out. A provider with no terminal state returns {}.
        """
        return {}
