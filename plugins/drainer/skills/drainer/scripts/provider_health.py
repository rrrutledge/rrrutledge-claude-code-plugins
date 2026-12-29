"""Each provider's health record and the poller's heartbeat, and the diagnostic sessions opened when a
provider or the session scan keeps failing.
"""
import contextlib
import json
import os
from datetime import datetime, timezone

import keeper  # noqa: E402  (the lock the health file is updated under)
import launching  # noqa: E402  (the title a diagnostic session is launched under)
import provider_base  # noqa: E402  (ensure_session)
from provider_base import slug, write_json_atomic  # noqa: E402

HEALTH_FILE = "provider-health.json"
POLLER_KEY = "_poller"  # the poller's own heartbeat entry in the health file - not a provider; the digest skips it


# ---------------------------------------------------------------------------- provider health (observability)
#
# The poller runs headless under pythonw (stdout/stderr discarded), so a provider whose credential
# expired would fail silently every cycle and Russell would never know to refresh it. We record each
# provider's outcome to <runtime_dir>/provider-health.json so the once-a-day digest (the visible,
# interactive channel) can surface a stuck provider. Stdlib-only and fail-safe, like seen-state.js:
# a missing/corrupt file reads as empty, and writes are atomic (temp + replace).

def load_health(runtime_dir):
    try:
        with open(os.path.join(runtime_dir, HEALTH_FILE), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_health(runtime_dir, health):
    write_json_atomic(os.path.join(runtime_dir, HEALTH_FILE), health)


HEALTH_LOCK_FILE = "provider-health.lock"
FEED_POLLER_FIELDS = ("last_run_ts", "last_drained_ts")  # the feed's heartbeat; the dispatch pass owns the scan fields


@contextlib.contextmanager
def health_lock(runtime_dir):
    """Held around every read-modify-write of the health file: the feed cycle and the keeper's dispatch
    pass both update it. Proceeds unlocked if the lock can't be had in 10 seconds, since a lost health
    update costs one count, never an item."""
    lock = keeper.InstanceLock(os.path.join(runtime_dir, HEALTH_LOCK_FILE))
    lock.acquire(timeout=10)
    try:
        yield
    finally:
        lock.release()


def save_feed_health(runtime_dir, health):
    """Write the feed cycle's per-provider outcomes and heartbeat onto the current health file, keeping
    the scan-failure fields a dispatch pass wrote while the cycle ran."""
    with health_lock(runtime_dir):
        current = load_health(runtime_dir)
        for name, entry in health.items():
            if name == POLLER_KEY:
                current.setdefault(POLLER_KEY, {}).update({f: entry[f] for f in FEED_POLLER_FIELDS if f in entry})
            else:
                current[name] = entry
        save_health(runtime_dir, current)


def record_health_ok(health, name):
    """A successful enumerate resets the failure streak and stamps last_ok_ts; keeps prior error fields
    for reference (so the digest can say 'recovered at <last_ok_ts> after failing since <last_error_ts>')."""
    h = health.setdefault(name, {})
    h["consecutive_failures"] = 0
    h["last_ok_ts"] = datetime.now(timezone.utc).isoformat()
    health[name] = h


def record_health_failure(health, name, error, kind):
    """A failed enumerate (or adapter load) increments the streak and records a short error + its kind
    (auth = transient/self-heals once creds refreshed; config = deploy error, won't self-heal)."""
    h = health.setdefault(name, {})
    h["consecutive_failures"] = h.get("consecutive_failures", 0) + 1
    h["last_error"] = (error or "")[:300]
    h["last_error_kind"] = kind
    h["last_error_ts"] = datetime.now(timezone.utc).isoformat()
    h.setdefault("last_ok_ts", None)
    health[name] = h


def record_heartbeat(health):
    """Stamp the poller's own liveness into the health file on every live cycle.

    Without this, a frozen provider-health.json is ambiguous: the machine slept (the scheduled task
    never fired) vs. the poller broke before its health write. The per-provider failure streak catches
    expired credentials but says nothing about the poller itself, so a genuinely dead poller is
    invisible. This heartbeat lets the daily digest flag a drain gone stale."""
    h = health.setdefault(POLLER_KEY, {})
    now = datetime.now(timezone.utc).isoformat()
    h["last_run_ts"] = now
    h["last_drained_ts"] = now
    health[POLLER_KEY] = h


# --- shared diagnostic-alert machinery -------------------------------------------------------
#
# Every "something's broken, tell Russell now instead of waiting for the daily digest" alert (a
# failed session scan, a provider's broken deploy, ...) follows the same two-part shape: a per-cooldown
# gate so a persistently-broken thing gets one diagnostic session, not a fresh one every cycle, and a
# diagnostic worker launch (write a prompt seed + a summary seed, then launch a background session).
# `_alert_due` and `_spawn_diagnostic` are that shared mechanism; each alert kind below just supplies its
# own key/threshold/cooldown and its own explanation of what broke and how to fix it.

def _alert_due(health, key, ts_field, cooldown_seconds):
    """Whether enough time has passed since the last diagnostic session recorded at health[key][ts_field]
    to spawn another. `key` is the health-dict entry (a provider name, or POLLER_KEY for a poller-wide
    alert like the session scan) and `ts_field` is that entry's own timestamp field, so alert kinds sharing
    one entry (e.g. two different poller-wide alerts under POLLER_KEY) never share a cooldown."""
    last = health.get(key, {}).get(ts_field)
    if not last:
        return True
    try:
        last_dt = datetime.fromisoformat(last)
    except ValueError:
        return True
    return (datetime.now(timezone.utc) - last_dt).total_seconds() >= cooldown_seconds


def _spawn_diagnostic(slug_prefix, title, summary_text, body, repo, runtime_dir, worker_model):
    """Write a diagnostic worker's prompt + summary seed files and launch it as a background session -
    the filesystem and launch mechanics shared by every diagnostic alert. `body` is the prompt's full
    instruction text (the caller already wrote the situation-specific explanation and fix); `slug_prefix`
    names the seed files (paired with a timestamp so concurrent alerts of different kinds never collide).
    The session's id lands in `<prompt_file>.session`, the same receipt a worker's launch writes."""
    seeds = os.path.join(runtime_dir, "seeds")
    os.makedirs(seeds, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    prompt_file = os.path.join(seeds, f"{slug_prefix}-{ts}.prompt.txt")
    with open(prompt_file, "w", encoding="utf-8") as f:
        f.write(body)
    summary_file = os.path.join(seeds, f"{slug_prefix}-{ts}.summary.txt")
    with open(summary_file, "w", encoding="utf-8") as f:
        f.write(summary_text)
    bg_id, _ = provider_base.ensure_session(cwd=repo, model=worker_model, name=launching.session_title(title, slug_prefix),
                      prompt_file=prompt_file, lead=summary_text)
    if not bg_id:
        print(f"diagnostic {slug_prefix}: headless `claude --bg` launch returned no id.")


SCAN_FAILURE_ALERT_THRESHOLD = 3  # consecutive scan failures before the first diagnostic session
SCAN_FAILURE_ALERT_COOLDOWN_SECONDS = 3600  # once past threshold, don't spawn another more than hourly


def scan_failure_alert_due(health):
    """Whether enough time has passed since the last scan-failure diagnostic session to spawn another.
    A persistently failing scan would otherwise get a fresh diagnostic session every 5-minute cycle."""
    return _alert_due(health, POLLER_KEY, "last_scan_failure_alert_ts", SCAN_FAILURE_ALERT_COOLDOWN_SECONDS)


def record_scan_failure(health):
    """Increment the session scan's own consecutive-failure streak (separate from any provider's) and
    return the new count. A single blip retries silently next cycle; only a real, sustained failure
    (SCAN_FAILURE_ALERT_THRESHOLD in a row) is worth a diagnostic session. The health key keeps its
    historical `tab_scan_` name so an existing provider-health.json carries over."""
    h = health.setdefault(POLLER_KEY, {})
    h["tab_scan_consecutive_failures"] = h.get("tab_scan_consecutive_failures", 0) + 1
    return h["tab_scan_consecutive_failures"]


def record_scan_ok(health):
    """Reset the session-scan failure streak once a scan succeeds again."""
    health.setdefault(POLLER_KEY, {})["tab_scan_consecutive_failures"] = 0


def spawn_scan_diagnostic(repo, runtime_dir, worker_model):
    """Launch a single diagnostic worker session to find out why worker_counts() failed to scan/parse.

    A failed scan means the worker-buffer throttle can't see how many background workers are running or
    waiting, so the dispatch pass fail-CLOSES (holds every needs-you item) instead of dispatching
    unbounded. This session is Russell's visible signal that it happened, and a chance to
    find and fix the real cause rather than it recurring silently every pass.
    """
    body = (
        "You are a drainer diagnostic worker. Read `~/.claude/CLAUDE.md` first.\n\n"
        "The drainer poller's `worker_counts()` (sessions.py, drainer plugin scripts/) just failed to "
        "run or parse its `claude agents --json` scan. That scan feeds the worker-buffer throttle "
        "(DRAINER_TARGET_REVIEWABLE / DRAINER_MAX_CONCURRENT), so a failed scan means dispatch was held "
        "back entirely on that pass rather than risking an unbounded burst.\n\n"
        "Diagnose why the scan failed: run the scan yourself the way `list_agents` in session-mgr's "
        "`bg_session.py` does, once per account with the command and environment it builds, and see "
        "what happens (hangs, errors, returns something unparseable). Check whether the machine was under "
        "heavy load (many open sessions, high CPU/memory) as a likely cause. If you find a concrete, safe "
        "fix, apply it. Either way, tell Russell plainly what you found and whether it's fixed or still "
        "needs his attention.\n"
    )
    _spawn_diagnostic("scan-failure-diagnostic", "drainer: session-scan failed - diagnose",
                      "Diagnose: drainer session-count scan failed", body, repo, runtime_dir, worker_model)


# A provider whose enumerate fails with kind="config" (a broken deploy - a missing helper .js or, most
# often, a missing npm dependency in the skill's shared node_modules store) will fail identically every
# cycle until a human fixes it, so the whole source stays dark. Left to the once-a-day digest, that is a
# provider down for up to a day; a missing `imapflow` did exactly that. So a config failure gets the same
# immediate treatment a failed session scan does - one diagnostic session to fix it now, not tomorrow.
CONFIG_FAILURE_ALERT_THRESHOLD = 2       # consecutive config failures before the first diagnostic session -
                                         # a single blip mid-`claude plugin update` self-clears next cycle
CONFIG_FAILURE_ALERT_COOLDOWN_SECONDS = 3600  # once alerted, don't spawn another for this provider hourly


def config_alert_due(health, name):
    """Whether enough time has passed since this provider's last config-failure diagnostic session to
    spawn another. Keyed per provider (not the shared poller entry) so two providers breaking at once each
    get their own session, and a persistently-broken one doesn't get a fresh one every 5-minute cycle."""
    return _alert_due(health, name, "last_config_alert_ts", CONFIG_FAILURE_ALERT_COOLDOWN_SECONDS)


def spawn_provider_config_diagnostic(name, error, repo, runtime_dir, worker_model):
    """Launch a single diagnostic worker session to fix a provider whose enumerate failed with a deploy/config
    error, so a dead source is repaired within a cycle instead of sitting dark until the daily digest."""
    body = (
        "You are a drainer diagnostic worker. Read `~/.claude/CLAUDE.md` first.\n\n"
        f"The drainer poller's `{name}` provider has failed to enumerate with a deploy/config error "
        "(kind=config) - a broken install that will NOT self-heal and fails every cycle, so that "
        "whole source is dark until it's fixed. The most common cause is a missing npm dependency in "
        "the skill's shared per-user dependency store (`~/.claude/<skill>/node_modules`, seeded by "
        "that skill's `scripts/setup.js`): a script `require()`s a package that isn't installed "
        "there, e.g. after a version bump added a new dependency, or another copy of the skill "
        "re-seeded that shared store to a different dependency set.\n\n"
        f"The recorded error was:\n{(error or '').strip()[:600]}\n\n"
        "Diagnose and fix it: identify the skill behind this provider, run its `setup.js` (or "
        "`npm install` in `~/.claude/<skill>`) to restore the shared node_modules, then re-run the "
        "provider's own check (e.g. `node <skill>/scripts/<helper>.js --check` or `--list-inbox "
        "--json --top=1`) to confirm it enumerates. If the cause is something other than a missing "
        "dependency, find and fix it. Either way, tell Russell plainly what was wrong and whether "
        "it's fixed.\n"
    )
    _spawn_diagnostic(f"provider-config-failure-{slug(name)}", f"drainer: {name} deploy error - fix",
                      f"Fix: drainer {name} provider deploy error", body, repo, runtime_dir, worker_model)


# A provider's OWN transport can attempt its own self-heal on an auth failure (e.g. slack.js's `call()`
# re-deriving its token from an already-authenticated browser session - see slack-adapter.py) and, when
# that attempt itself fails, raise a distinguishable `kind="auth-unrecoverable"` instead of the ordinary
# `kind="auth"`. That is a strictly stronger signal than a plain auth failure: an active fix was already
# tried and didn't work, so this earns the same immediate-diagnostic treatment a config failure gets,
# instead of sitting dark until the once-a-day digest notices. Gated the same way - a small
# consecutive-failure threshold (a single blip self-clears) and an hourly per-provider cooldown - so a
# persistently broken provider gets one diagnostic session, not a fresh one every 5-minute cycle. Most
# providers never raise this kind at all, so this whole path is dormant for them.
AUTH_FAILURE_ALERT_THRESHOLD = 2
AUTH_FAILURE_ALERT_COOLDOWN_SECONDS = 3600


def auth_alert_due(health, name):
    """Whether enough time has passed since this provider's last auth-unrecoverable diagnostic session to
    spawn another. Keyed per provider, mirroring `config_alert_due`."""
    return _alert_due(health, name, "last_auth_alert_ts", AUTH_FAILURE_ALERT_COOLDOWN_SECONDS)


def spawn_provider_auth_diagnostic(name, error, repo, runtime_dir, worker_model):
    """Launch a single diagnostic worker session because a provider's own transport already tried to
    self-heal an auth failure (kind="auth-unrecoverable") and it didn't work - so this needs Russell, not
    another silent retry next cycle."""
    body = (
        "You are a drainer diagnostic worker. Read `~/.claude/CLAUDE.md` first.\n\n"
        f"The drainer poller's `{name}` provider raised kind=\"auth-unrecoverable\" - its own transport "
        "already attempted an internal self-heal on an auth failure and it still didn't clear, so this is "
        "not a transient blip that will clear on its own next cycle.\n\n"
        f"The recorded error was:\n{(error or '').strip()[:600]}\n\n"
        f"Read `{name}-adapter.py` (in this plugin's `providers/` directory) and its transport's own retry "
        "logic to see exactly what was tried and why it failed - for the `slack` provider specifically, "
        "the self-heal lives in the `slack` skill's `slack.js` (`call()`, and the sibling "
        "`slack-token-refresh.js` it shells out to), and this failure means the persistent "
        "browser-chauffeur browser's OWN Slack session has logged out (not just the derived xoxc "
        "token/cookie rotating, which that retry already handles on its own), so there is no session left "
        "to re-derive fresh credentials from.\n\n"
        "Confirm the diagnosis: use the browser-chauffeur skill to check the persistent browser's current "
        "state on the relevant site (for slack, `https://app.slack.com` - take a screenshot). If it's "
        "sitting on a login wall, tell Russell plainly that he needs to sign back in there himself (never "
        "attempt to log in on his behalf) - once he does, the next failing cycle's self-heal will pick the "
        "fresh session up automatically, no further action needed. If the real cause is something else "
        "entirely, diagnose and fix it, or tell Russell plainly what you found and what's still needed "
        "from him.\n"
    )
    _spawn_diagnostic(f"provider-auth-recovery-failed-{slug(name)}",
                      f"drainer: {name} auth self-heal failed - needs you",
                      f"Needs you: drainer {name} auth self-heal failed", body, repo, runtime_dir,
                      worker_model)
