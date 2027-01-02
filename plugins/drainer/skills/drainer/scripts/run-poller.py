"""Drainer continuous-keeper poller - the feed cycle and the dispatch pass, orchestrated in code.

This script is the command line, the feed cycle, the keeper's start and the answers to another computer's
requests. The dispatch pass is in dispatch.py.

Its scheduled form runs the keeper (keeper.py): a long-running process whose feed thread runs this script's
--feed cycle (enumerate -> drop seen -> judge -> file fyi/junk -> write needs-you and auto-handle items to the
pending list, pending.py) and whose dispatch loop runs dispatch_pass over that list about once a minute
(room -> dispatch -> record). Both are deterministic algorithms, so they live here in Python - cheaper and
more reliable than asking an AI to follow it each cycle. Where AI is used (triage into the four buckets,
the security screen, the worker, the routed-item delivery call, plus the Teams mark-read batch worker and
the diagnostic sessions), and when this script clears a source item, are in engine/poller-core.md, the
contract this script implements.

The orchestration below is **provider-agnostic**: it reads which providers are enabled from
`drainer-local/config.md` and drives each through a small adapter (provider_base.ProviderBase).
All source-specific mechanics - mail.js, the Outlook id scheme, the Graph message body - live inside an
adapter class, never in the loop. A new source plugs in by adding an adapter.

Fail-safe: a message-id is recorded as seen only AFTER its dispatch succeeds; losing seen-state
re-processes items (safe), never drops one. Every clear this script runs comes after the item is captured
and recorded (and, for fyi/junk, queued for the daily digest), so a failed clear leaves the item in its
source, never lost.

Usage:
    python run-poller.py --repo C:/Users/russe/Dev/rrrutledge/personal-ai-pod            # the keeper (the scheduled form)
    python run-poller.py --repo C:/Users/russe/Dev/rrrutledge/personal-ai-pod --feed     # one feed cycle, no workers
    python run-poller.py --repo C:/Users/russe/Dev/rrrutledge/personal-ai-pod --once     # one feed cycle, one dispatch pass
    python run-poller.py --repo C:/Users/russe/Dev/rrrutledge/personal-ai-pod --dry-run  # triage report only
    python run-poller.py --repo C:/Users/russe/Dev/rrrutledge/personal-ai-pod --channel=<C> [--now] [--resume-me]
    python run-poller.py --repo C:/Users/russe/Dev/rrrutledge/personal-ai-pod --once --source <name> [--max-launches N]

The forms another computer asks for over SSH, each reading a JSON request on stdin and printing one answer
(computers.py): --status, --open and --stop, from its poller (engine/poller-core.md, "Workers on another computer"),
and --search, from its search_around.py.

On demand, --channel=<C> runs a cycle's enumerate, triage, screen, and dispatch on one Slack DM or
group DM's top-level items: only the Slack provider enumerates, and the conversation's top-level item goes on
through the same conversation routing the keeper uses. A thread is its own conversation: the keeper's
next cycle drains its replies, and a worker on a thread holds that thread alone. Only the keeper's feed cycle runs reconcile and saves
provider health and the heartbeat, and only its dispatch passes save scan health. Two flags change how that
conversation dispatches:
    --now        dispatch its item even when enough sessions wait for Russell or no computer has room (a
                 failed session scan still holds).
    --resume-me  the launching Claude session's next step waits on this drain: a launched worker's seed
                 gets session-mgr's resume-the-launcher instruction and the launcher's Stop hook gets the
                 launch marker, as ensure-session.py --resume-me gives them.
The run ends with `on-demand:` lines, one per outcome:
    nothing to drain in <C>.
    launched worker for <id> [with <n> more in its batch] / launched auto-handle worker for <id>
    filed <id> as fyi|junk (nothing waits on Russell)
    held behind open worker <session id> on <C>.        (a live worker, or a session it handed off to, holds the conversation)
    held behind paused worker <session id> on <C>.      (a worker closed paused holds it)
    held - the session scan failed, ...                 (a holder can't be ruled out)
    held - another drainer dispatch pass is running, ... (the keeper's pass holds the dispatch lock)
    held <id> - <reason>                                (triage, screen, session scan, no room, same correspondent,
                                                         a worker launched in the last few minutes, a
                                                         worker still launching, a worker already
                                                         holding BATCH_MAX items)
    drain failed - <reason>
    warning - no launch marker for session <id>, ...    (with --resume-me: close paused by hand)
"""
import argparse
import base64
import glob
import importlib.util
import json
import os
import sys
import threading
import time
from datetime import datetime, timezone

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(SCRIPT_DIR)
PLUGIN_ROOT = os.path.dirname(os.path.dirname(SKILL_DIR))
sys.path.insert(0, SCRIPT_DIR)
from provider_base import (ProviderError, ListingSkipped, ProviderBase, HANDED,  # noqa: E402
                           named_account, write_json_atomic, remove_older_than,
                           load_providers as base_load_providers, _load_session_mgr, modes as session_modes)  # typed provider failure + self-addressed predicate + shared adapter loader + session-mgr's launcher and session modes
import drainer_config  # noqa: E402  (the shipped providers folder)
from drainer_config import read_config, provider_search_dirs, ensure_main_worktree  # noqa: E402  (shared reader + provider resolution + main-pinned config worktree)
import capacity  # noqa: E402  (how many workers a computer has room for)
import computers  # noqa: E402  (asking another computer to run this script, and what each last answered)
import dispatch  # noqa: E402  (the dispatch pass)
import headless  # noqa: E402  (the per-item headless AI calls and the background account's usage breaker)
import judging  # noqa: E402  (triage, the security screen, and the verdict cache)
import opening  # noqa: E402  (the gate a session's work passes while a session mode is on)
import pending  # noqa: E402  (the on-disk list of judged items waiting for a worker)
import keeper  # noqa: E402  (the long-running dispatch loop and feed thread the scheduled task starts)
import launch_holds  # noqa: E402  (the launches a pass left running)
import launching  # noqa: E402  (opening a worker, resuming a session, and the wake note)
import provider_base  # noqa: E402  (load_seen and live_agent, which several modules call)
import provider_health  # noqa: E402  (provider health records and the diagnostic sessions they open)
import reconcile  # noqa: E402  (re-queueing unfinished items and closing finished workers)
import remote_workers  # noqa: E402  (the other computers' status, and launching there)
import search_around  # noqa: E402  (searching this computer's past sessions for another one)
import sessions  # noqa: E402  (what is open, what each session holds, and the seen records)
# A page-size ceiling for each provider's own API list call - not a per-cycle work throttle. There is
# no such throttle: every cycle enumerates everything currently eligible from every source, and the
# room for another worker (target_reviewable, and openings) is the only thing that gates how much of it
# actually gets dispatched (held items wait on the pending list). This constant only bounds how many rows
# one API call asks for, generous enough that a real inbox/board/channel backlog fits in a single page; if
# a source's backlog ever exceeds it, that source's overflow carries to the next cycle.
ENUMERATE_PAGE_SIZE = 500


# read_config / parse_provider_names live in drainer_config.py - shared with the digest launcher so
# the two entry points never drift on knob names or defaults (imported at the top of the file).


# ---------------------------------------------------------------------------- provider adapters

def load_providers(cfg, health):
    """Dynamically load each enabled provider's adapter from providers/<name>-adapter.py.

    The poller holds no provider mechanics; an adapter lives beside its prose provider doc and
    implements provider_base.ProviderBase. A provider enabled in config without an adapter is skipped.

    Adapter construction (`__init__` locates its helper .js/util) can raise ProviderError(kind=config)
    when a deploy is broken. That failure is isolated (recorded to health and skipped) so one mislocated
    helper never aborts the cycle for the other providers. The load/construct/configure mechanics are the
    shared `provider_base.load_providers`; this wrapper adds the poller's health accounting: a
    ProviderError or import failure records a health failure so the digest can surface a stuck provider,
    while a plain missing adapter (never enabled a matching adapter file) is only logged, not recorded.
    """
    def on_error(name, message, kind):
        if kind == "missing":
            print(f"(skipping provider '{name}': no poller adapter at providers/{name}-adapter.py "
                  f"or {cfg['local_dir']}/providers/{name}-adapter.py)")
        else:
            provider_health.record_health_failure(health, name, message, kind)
            print(f"(provider '{name}' failed to load [{kind}]: {message})")

    return base_load_providers(
        cfg["providers"], provider_search_dirs(drainer_config.PROVIDERS_DIR, cfg["local_dir"]), cfg=cfg, on_error=on_error)


# A `claude` command that exits partway through a token refresh leaves a temporary lock-owner file in its
# account's config dir. Every live session on the account slows down as these files pile up into the
# thousands. The age limit protects a refresh still running, whose own file is recent. The pattern matches only the leftovers: the lock itself,
# `.oauth_refresh.lock`, and its `.owner` file coordinate live refreshes.
LOCK_LEFTOVERS = ".oauth_refresh.lock.owner.tmp.*"
LOCK_LEFTOVER_MAX_AGE = 600


def sweep_lock_leftovers(home=None):
    """Clear old lock leftovers from every account's config dir (`~/.claude*`), printing the count."""
    home = glob.escape(home or os.path.expanduser("~"))
    removed = remove_older_than(os.path.join(home, ".claude*", LOCK_LEFTOVERS), LOCK_LEFTOVER_MAX_AGE)
    if removed:
        print(f"lock leftovers: removed {removed}.")


# ---------------------------------------------------------------------------- answering another computer
#
# The rules are in engine/poller-core.md, "Workers on another computer". This computer answers with the functions
# a local pass uses (answer_request).

def _crashed_here(runtime_dir, serving):
    """The sessions that crashed here and may resume now: the ones on the pending list, less any a session mode on here
    holds, any on a named account that isn't in `serving` (headless.account_states), and any already recorded seen,
    since a listing that overlaps a resume can put its session back on the list."""
    resumed, modes = provider_base.load_seen(runtime_dir, "orphan-sessions"), opening.modes_on()

    def serves(it):
        try:
            return (account := named_account(it)) is None or account in serving
        except ValueError:  # a mistake in the account names file, which holds every item that names an account
            return False
    return [it for it in pending.load_all(runtime_dir) if it["_source"] == "orphan-sessions"
            and it["_id"] not in resumed and not opening.held_by(it, modes) and serves(it)]


def own_status(runtime_dir):
    """What another computer's poller needs to know about this one, or None when the session scan failed."""
    agents = sessions.all_agents(runtime_dir)
    load = capacity.own_load(runtime_dir, agents)
    computers.add_reading(runtime_dir)
    if agents is None:
        return None
    serving, stopped = headless.account_states(runtime_dir)
    return {"at": datetime.now(timezone.utc).isoformat(), "runtime_dir": runtime_dir, "agents": agents,
            "accounts": serving, "stopped_accounts": stopped,
            "conversations": sessions.open_conversations(runtime_dir, agents),
            "items": list(sessions.worker_items(runtime_dir, sessions.live_session_ids(agents))),
            "queue": json.loads(sessions.seen_state("queue-list", runtime_dir).stdout),
            "crashed": _crashed_here(runtime_dir, serving), **load}


def _saved_result(runtime_dir, launch_id):
    """What open_here saved for a launch: when it `began`, and its `result` once it ended. {} when it never began."""
    try:
        with open(remote_workers.open_file(runtime_dir, launch_id, "result"), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


class CannotResume(Exception):
    """Why one crashed session can't resume, on a computer that can still open others."""


def open_here(request, cfg, repo, config_repo):
    """Open the worker, or resume the crashed session, that another computer's poller asked for, once per launch id,
    and return the answer: `result` ("launched", "handed" or "failed"), the `session`'s id, a fresh `status`, and
    `itemOnly` when what failed is that session alone (CannotResume). A launch that failed because its account can't
    take work here has `account_stopped`. A request sent again waits for the first to finish and gets its answer."""
    runtime_dir = cfg["runtime_dir"]
    result_file = remote_workers.open_file(runtime_dir, request["launch"], "result")
    remove_older_than(os.path.join(glob.escape(os.path.dirname(result_file)), "*.json"), 60 * 24 * 3600)
    lead = request["items"][0]["_id"]
    lock = keeper.InstanceLock(remote_workers.open_file(runtime_dir, request["launch"], "lock"))
    if not lock.acquire(timeout=remote_workers.OPEN_TIMEOUT):
        raise RuntimeError("an earlier try at this launch is still running")

    def receipt(since):
        """The session a launch since then left a receipt for."""
        ident, written = sessions.session_guid(runtime_dir, lead)
        return ident if ident and written >= since else None

    def left_by(since):
        """What the launch behind that receipt did, as spawn_worker returns it."""
        ident = receipt(since)
        return HANDED if ident and ident == request["items"][0].get("_handTo") else bool(ident)

    try:
        done = _saved_result(runtime_dir, request["launch"])
        if not done:
            done = {"began": time.time()}
            write_json_atomic(result_file, done)
        if "result" not in done:
            # A receipt already there is from a try that ended before it saved its result.
            spawned, error, item_only = left_by(done["began"]), None, False
            if not spawned and (account := request.get("account")) and not _serves_here(account, runtime_dir):
                error = f"the {account} account isn't registered here, is out of usage, or is signed out"
                done["account_stopped"] = True
            elif not spawned:
                try:
                    spawned = _spawn_requested(request, cfg, repo, config_repo)
                except Exception as e:
                    spawned, error = left_by(done["began"]), f"{type(e).__name__}: {e}"
                    item_only = isinstance(e, CannotResume)
            done.update(result="handed" if spawned == HANDED else "launched" if spawned else "failed",
                        session=receipt(done["began"]), error=error, itemOnly=item_only)
            write_json_atomic(result_file, done)
            if done["result"] != "handed" and not (item_only or done.get("account_stopped")):  # those started nothing
                computers.measure_afresh(runtime_dir)
    finally:
        lock.release()
    return {**done, "status": own_status(runtime_dir)}


def _serves_here(account, runtime_dir):
    """Whether another computer's item on `account` can run here. A name nobody registered here can't: session-mgr
    would run it on the general account."""
    try:
        return named_account({"account": account}) is not None and headless.can_serve(account, runtime_dir)
    except ValueError:  # a mistake in the names file, which the status reports
        return False


def _spawn_requested(request, cfg, repo, config_repo):
    """Write a request's item files and acknowledgement entries here, and run spawn_worker on them, or resume the
    crashed session it names."""
    runtime_dir = cfg["runtime_dir"]
    if request["items"][0]["_source"] == "orphan-sessions":
        return _resume_requested(request["items"][0], request["spawn"], runtime_dir, repo)
    for name, data in request["files"].items():
        path = os.path.join(runtime_dir, "items", name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(remote_workers.moved(base64.b64decode(data), request["runtime_dir"], runtime_dir))
    for key, entry in request["acks"].items():
        entry_file = remote_workers.open_file(runtime_dir, request["launch"], "ack")
        write_json_atomic(entry_file, entry)
        sessions.seen_state("ack-set", runtime_dir, key, entry_file)
    (iid, json_file, item), *batch = [(it["_id"], os.path.join(runtime_dir, "items", f"{it['_id']}.json"), it)
                                      for it in request["items"]]
    spawned = launching.spawn_worker(iid, json_file, repo, runtime_dir, request["model"], cfg["local_dir"], config_repo, item,
                           batch=batch, **request["spawn"])
    if spawned == HANDED:  # as DispatchPass.handed stamps the asking computer's copy
        launching.stamp_item_fields(json_file, conversationKey=request["spawn"]["work"])
    return spawned


def _resume_requested(it, spawn, runtime_dir, repo):
    """Resume a session that crashed here. True when it was resumed, by this request or since it was listed."""
    agents = sessions.all_agents(runtime_dir)
    if agents is None:
        raise RuntimeError("the session scan failed, so whether it is running is unknown")
    baseline = launching.wake_baseline(it["session_id"])
    if launching.resumed_since(it, baseline, agents):
        pending.remove(runtime_dir, it["_source"], it["_id"])
        return True
    if (account := named_account(it)) and not headless.can_serve(account, runtime_dir):
        raise CannotResume(f"the {account} account is out of usage or signed out")
    if it["cwd"] and not os.path.isdir(it["cwd"]):
        raise CannotResume(f"its folder {it['cwd']} is gone")
    short_id = launching.resume_orphan(runtime_dir, it, spawn["peers"], spawn["mode_note"], repo)
    if short_id:
        try:
            launching.record_resumed(runtime_dir, short_id, it, spawn["peers"], baseline, spawn["mode_note"])
        except Exception as e:  # the session is awake either way
            print(f"{it['_id']}: resumed, and recording it failed - {type(e).__name__}: {e}")
    return bool(short_id)


def _desktop():
    """session-mgr's desktop_launch when this process is outside the signed-in desktop, as an SSH login is,
    else None. A session started out there couldn't open its browser."""
    module = _load_session_mgr("desktop_launch")
    return module if module._outside_desktop(os.getpid()) else None


def answer_request(args, repo):
    """Answer --search, --status, --stop or --open. --search needs no config, and ends the process, since a scan that
    ran out of time is still running. --status and --stop read the config as the checkout holds it, since only
    `runtime_dir` matters to them and --status runs every minute. --open's worker reads merged main's config."""
    if args.search:
        computers.answer(search_around.answer_search(computers.read_request()))
        search_around.leave()
    runtime_dir = read_config(repo)["runtime_dir"]
    request = computers.read_request(args.open or "-")
    if args.open not in (None, "-"):
        os.remove(args.open)
    if args.status:
        for iid in request.get("taken") or []:
            sessions.seen_state("queue-clear", runtime_dir, iid)
        errors = computers.update_plugins(runtime_dir, request.get("update"))
        computers.answer({"status": own_status(runtime_dir), "update_errors": errors})
    elif args.stop:
        agent = provider_base.live_agent(request["session"], sessions.all_agents(runtime_dir))
        computers.answer({"stopped": bool(agent) and reconcile.stop_finished_worker(
            agent, datetime.fromisoformat(request["finished_at"]))})
    elif "result" not in _saved_result(runtime_dir, request["launch"]) and (desktop := _desktop()):
        path = remote_workers.open_file(runtime_dir, request["launch"])
        write_json_atomic(path, request)
        code, output = desktop.submit(["--repo", repo, "--open", path], os.path.abspath(__file__))
        print(output)
        # Nothing ran, now or at an earlier try, so this launch has failed; anything else unanswered may have
        # opened a session.
        if (code == desktop.NOTHING_LAUNCHED and output.startswith("desktop_launch:")
                and not _saved_result(runtime_dir, request["launch"])):
            computers.answer({"result": "failed", "error": output})
    else:
        lock = keeper.InstanceLock(os.path.join(runtime_dir, "config.lock"))
        lock.acquire(timeout=remote_workers.OPEN_TIMEOUT)  # launches come several at once, and each updates the one main worktree
        try:
            config_repo = ensure_main_worktree(repo)
            cfg = read_config(config_repo, runtime_root=repo)
        finally:
            lock.release()
        computers.answer(open_here(request, cfg, repo, config_repo))


def collect_new(provider, cfg):
    """Enumerate a provider, stamp ids/source, drop already-seen (under its id or a legacy id); return
    (new_items, total, seen)."""
    raw = provider.enumerate(ENUMERATE_PAGE_SIZE)
    seen = provider_base.load_seen(cfg["runtime_dir"], provider.name)
    new = []
    for it in raw:
        it["_id"] = provider.stable_id(it)
        it["_source"] = provider.name
        if account := provider.account_for(it):
            it["account"] = account
        if not provider.recorded(it, seen):
            new.append(it)
    return new, len(raw), seen


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--channel", help="drain only this Slack DM or group DM id, on demand")
    ap.add_argument("--now", action="store_true", help="with --channel: open its worker whether or not there is room")
    ap.add_argument("--resume-me", action="store_true",
                    help="with --channel: a launched worker resumes the calling Claude session when done")
    ap.add_argument("--feed", action="store_true",
                    help="one discovery cycle that fills the pending list and opens no workers (the keeper's feed)")
    ap.add_argument("--once", action="store_true", help="one discovery cycle, then one dispatch pass")
    ap.add_argument("--source", help="with --once: run this source alone, on this computer alone")
    ap.add_argument("--max-launches", type=int, metavar="N",
                    help="with --once: open at most N workers, here, whether or not there is room")
    ap.add_argument("--all-wake-notes", action="store_true",
                    help="with --once: send every wake note owed here")
    ap.add_argument("--status", action="store_true", help="answer with this computer's sessions, held items and load")
    ap.add_argument("--open", nargs="?", const="-", metavar="REQUEST",
                    help="open the worker, or resume the crashed session, that the request describes")
    ap.add_argument("--stop", action="store_true", help="stop the worker the request names, if its work is done")
    ap.add_argument("--search", action="store_true", help="search this computer's past sessions for the request's terms")
    args = ap.parse_args()
    if (args.now or args.resume_me) and not args.channel:
        ap.error("--now and --resume-me apply to an on-demand --channel run")
    if (args.source or args.max_launches is not None or args.all_wake_notes) and not args.once:
        ap.error("--source, --max-launches and --all-wake-notes apply to a --once run")
    asked = args.status or args.open or args.stop or args.search
    if asked or args.source:  # an SSH login's output is in the Windows code page, which can't hold every title
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if sum(map(bool, (args.dry_run, args.channel, args.feed, args.once, args.status, args.open, args.stop, args.search))) > 1:
        ap.error("--dry-run, --channel, --feed, --once, --status, --open, --stop and --search are separate modes; "
                 "pass at most one")
    if asked:
        answer_request(args, os.path.abspath(args.repo))
        return
    if args.source and (desktop := _desktop()):  # it may start sessions
        code, output = desktop.submit(sys.argv[1:], os.path.abspath(__file__))
        print(output)
        computers.answer({"code": code})
        return
    if not (args.dry_run or args.channel or args.feed or args.once):
        serve(os.path.abspath(args.repo))
        return
    launcher_id = os.environ.get("CLAUDE_CODE_SESSION_ID") if args.resume_me else None
    if args.resume_me and not launcher_id:
        ap.error("--resume-me runs from inside the launching session via the Bash tool, so "
                 "$CLAUDE_CODE_SESSION_ID names the session to resume; it is not set here.")
    # source_repo is the real repo: runtime state, worker/triage cwd, and the git origin main is
    # fetched from live there. config_repo is the drainer-owned worktree pinned to origin/main that all
    # CONFIG is read from, so a feature branch left checked out at the real repo root can't make the
    # poller act on stale config. On any git failure ensure_main_worktree returns source_repo (fail-safe).
    source_repo = os.path.abspath(args.repo)
    if not (args.dry_run or args.channel):
        sweep_lock_leftovers()  # first, so a cycle that fails later has still swept
    config_repo = ensure_main_worktree(source_repo)
    repo = source_repo  # worker/triage/resume cwd stays the real repo (keeps machine-local settings)
    cfg = read_config(config_repo, runtime_root=source_repo)
    enabled = set(cfg["providers"])
    if args.source:
        cfg["providers"] = [name for name in cfg["providers"] if name == args.source]
        cfg.pop("computers")  # the poller that asked for this run is the one that asks the others
    if args.max_launches is not None:
        cfg["max_launches"] = args.max_launches
    if args.all_wake_notes:
        cfg["wake_note_sends"] = float("inf")

    health = provider_health.load_health(cfg["runtime_dir"])

    providers = load_providers(cfg, health)
    if args.channel:
        providers = [p for p in providers if p.name == "slack"]
        if not providers:
            print(f"on-demand: drain failed - the slack provider is not enabled, so {args.channel} was not checked.")
            return
    if not providers:
        print("No providers with a poller adapter are enabled; nothing to do.")
        if not args.dry_run:
            provider_health.record_heartbeat(health)  # ran a full live cycle (just nothing to drain)
            provider_health.save_feed_health(cfg["runtime_dir"], health)  # persist any config-load failures recorded above
        return

    # One live-session scan for the whole cycle: reconcile reads it to spot workers that never finished,
    # and the dry-run report and an on-demand run's nothing-new check read it too (every dispatch pass
    # takes its own scan). Runs BEFORE the enumerate,
    # so anything reconcile re-queues is picked up in this same cycle.
    agents = sessions.all_agents(cfg["runtime_dir"])
    live = sessions.live_session_ids(agents)
    if not args.channel:
        unhandled = reconcile.reconcile_unhandled(cfg["runtime_dir"], cfg, providers, dry_run=args.dry_run, live=live)
        try:
            finished = reconcile.close_finished_workers(cfg["runtime_dir"], providers, agents, dry_run=args.dry_run,
                                              others=cfg.get("computers"))
        except Exception as e:  # closing stale workers is housekeeping; it never costs the cycle its drain
            print(f"finished-worker check FAILED - {e}. Skipped this cycle.")
            finished = 0
        if args.dry_run:
            print(f"DRY-RUN - reconcile would re-queue {unhandled} unhandled item(s) "
                  f"and stop {finished} finished worker(s).")
        elif cfg.get("computers"):
            # Beside the cycle, since it can take minutes; the process stays until it ends.
            threading.Thread(target=remote_workers.list_crashed, args=(cfg,), name="drainer-crashed").start()

    # --- enumerate ALL providers first, accumulate into one global list ---
    # Each provider's enumerate is isolated: a failure (expired creds, network/API blip) is caught,
    # recorded to provider-health.json, and the loop continues so the OTHER providers still drain this
    # cycle. A transient auth failure waits for the daily digest to surface it; a config-kind failure (a
    # broken deploy that won't self-heal, e.g. a missing dependency), or an auth failure a provider's OWN
    # transport already tried and failed to self-heal (kind="auth-unrecoverable" - see slack-adapter.py),
    # gets an immediate diagnostic session instead.
    # offered: per source that listed cleanly, the ids it offered as new, which is what keeps that source's
    # items on the pending list (see feed_pending).
    all_new, seen_by_source, totals, offered = [], {}, {}, {}
    for provider in providers:
        try:
            provider.maintain(args.dry_run)
            new, total, seen = collect_new(provider, cfg)
        except ListingSkipped as e:
            # A self-throttled source didn't list: it stays out of `offered`, so its pending entries are kept
            # as they are (see feed_pending), and nothing failed, so its health is left alone.
            print(f"{e}.")
            continue
        except ProviderError as e:
            if args.channel:  # the scheduled cycle owns health records and diagnostics
                print(f"on-demand: drain failed - {provider.name} enumerate: {e}")
                return
            provider_health.record_health_failure(health, provider.name, str(e), e.kind)
            print(f"{provider.name}: enumerate FAILED [{e.kind}] - {e}. Skipping; other providers continue.")
            # A config-kind failure (broken deploy, e.g. a missing npm dependency) will fail every cycle
            # until a human fixes it, so surface it with an immediate diagnostic session rather than leaving a
            # dark source for the once-a-day digest to notice. Gated by a small consecutive-failure
            # threshold (a single blip mid-update self-clears) and an hourly per-provider cooldown.
            if (e.kind == "config" and not args.dry_run
                    and health[provider.name]["consecutive_failures"] >= provider_health.CONFIG_FAILURE_ALERT_THRESHOLD
                    and provider_health.config_alert_due(health, provider.name)):
                provider_health.spawn_provider_config_diagnostic(provider.name, str(e), repo,
                                                  cfg["runtime_dir"], cfg["worker_model"])
                health[provider.name]["last_config_alert_ts"] = datetime.now(timezone.utc).isoformat()
            # kind="auth-unrecoverable" means the PROVIDER'S OWN transport already attempted its own
            # self-heal (e.g. slack.js re-deriving its token from an authenticated browser session) and it
            # still didn't clear the failure - a stronger signal than an ordinary auth blip, since an
            # active fix was already tried. Most providers never raise this kind at all (their auth
            # failures behave exactly as before this existed); same threshold/cooldown shape as config.
            elif (e.kind == "auth-unrecoverable" and not args.dry_run
                    and health[provider.name]["consecutive_failures"] >= provider_health.AUTH_FAILURE_ALERT_THRESHOLD
                    and provider_health.auth_alert_due(health, provider.name)):
                provider_health.spawn_provider_auth_diagnostic(provider.name, str(e), repo,
                                                cfg["runtime_dir"], cfg["worker_model"])
                health[provider.name]["last_auth_alert_ts"] = datetime.now(timezone.utc).isoformat()
            continue
        except Exception as e:  # unexpected adapter fault - still isolate it, never abort the cycle
            if args.channel:
                print(f"on-demand: drain failed - {provider.name} enumerate: {e}")
                return
            provider_health.record_health_failure(health, provider.name, str(e), "unknown")
            print(f"{provider.name}: enumerate FAILED [unknown] - {e}. Skipping; other providers continue.")
            continue
        provider_health.record_health_ok(health, provider.name)
        if not args.dry_run:
            for it in provider.skipped():  # never judged or queued; a failed clear lists again next cycle
                provider.clear(it)
        if args.channel:
            # A thread item's channelType is "thread", so this keeps the DM's top level alone (the header
            # says where thread replies go).
            new = [it for it in new
                   if it.get("channel") == args.channel and it.get("channelType") in ("im", "mpim")]
        seen_by_source[provider.name] = seen
        totals[provider.name] = total
        offered[provider.name] = {it["_id"] for it in new}
        all_new.extend(new)
        if not new:
            print(f"{provider.name}: {total} enumerated, 0 new.")
    # Only a scheduled live cycle saves provider health and the heartbeat; a dry-run, often run from a
    # shell without the User-scope creds, would log false failures.
    if not args.dry_run and not args.channel:
        provider_health.record_heartbeat(health)  # a full live cycle ran
        provider_health.save_feed_health(cfg["runtime_dir"], health)  # persist this cycle's per-provider outcomes

    if args.channel and not all_new:
        # Nothing new to pick up, but a worker an earlier cycle launched may still hold the conversation's
        # waiting messages: the drain finishes only when that worker's reply goes out.
        if live is None:
            print(f"on-demand: held - the session scan failed, so a worker on {args.channel} can't be ruled out; "
                  "retry shortly.")
            return
        # The DM's top level is this conversation (the header says what a thread worker holds).
        key = providers[0].conversation_key({"channel": args.channel})
        holder = sessions.open_conversations(cfg["runtime_dir"], agents).get(key)
        if holder:
            print(f"on-demand: held behind {dispatch.held_word(holder[1])} worker {holder[0]} "
                  f"on {args.channel}.")
        else:
            print(f"on-demand: nothing to drain in {args.channel}.")
        return

    prov = {p.name: p for p in providers}  # name -> adapter

    def finish_feed(keep, drop):
        """The end of a live feed cycle: update the pending list, have the modes that are on judge what it
        now holds, and with --once dispatch it."""
        feed_pending(cfg["runtime_dir"], offered, enabled, keep, drop)
        opening.judge_pending(dispatch.order_needs(pending.load_all(cfg["runtime_dir"])), prov, cfg, repo)
        if args.once:
            dispatch.run_dispatch(cfg, prov, repo, config_repo)

    if not all_new:
        print("0 new items across all sources. Nothing to dispatch.")
        if not args.dry_run and not args.channel:
            finish_feed([], [])
        return

    # --- deterministic pre-triage rules ---
    # (1) every active Trello card is always needs-you - see comments below for why
    # (2) junk-bucket items from outlook-graph-junk silently record as seen (already correctly filed)
    pre_triaged = []
    correctly_junked = []
    ai_triage = []
    for it in all_new:
        if it["_source"] == "trello":
            # The adapter only enumerates cards in play - Start now-or-earlier, or no Start at all.
            # A started card's moment has arrived ("the Start date IS the queue"); a Start-less card is on
            # the board precisely because it needs a look - at minimum to give it a Start - so it must not
            # be sidelined to the digest. Either way the answer is needs-you, so skip the AI call: it's a
            # tautology the model sometimes gets wrong (it mis-filed Start-less cards to fyi).
            it["_bucket"], it["_kind"] = "needs-you", "work"
            it["_complexity"] = "simple"
            pre_triaged.append(it)
        elif it["_source"] == "orphan-sessions":
            # An orphaned session unconditionally needs resuming - no judgment to make, so
            # this skips the AI call the same way trello's started cards do.
            it["_bucket"], it["_kind"] = "needs-you", "resume"
            it["_complexity"] = "simple"
            pre_triaged.append(it)
        elif it["_source"] == "physical-task":
            # enumerate() only returns a task that's both due and has a real free gap in front of it
            # right now - by construction that's always "go do this," so there's nothing for the AI
            # triage call to judge (same tautology as trello/orphan-sessions above).
            it["_bucket"], it["_kind"] = "needs-you", "work"
            it["_complexity"] = "simple"
            pre_triaged.append(it)
        elif judging.reuse_pending_verdicts(cfg["runtime_dir"], it, drop_changed=not args.dry_run):
            pre_triaged.append(it)  # judged in an earlier cycle and still waiting for a worker
        else:
            ai_triage.append(it)

    # --- one combined triage call over all sources (remaining items) ---
    if ai_triage:
        # Dry-run reads the verdict cache and the backoff but never writes either, like every other state file.
        cache = judging.VerdictCache(cfg["runtime_dir"], persist=not args.dry_run)
        breaker = headless.UsageBreaker(cfg["runtime_dir"], persist=not args.dry_run)
        now = datetime.now(timezone.utc)
        cache.prune(seen_by_source, now)
        breaker.check(now)
        verdicts, triage_unavailable_ids, screen_verdicts, screen_unavailable_ids = judging.judge_items(
            ai_triage, repo, cfg, prov, cache, breaker)
        cache.save()
    else:
        verdicts, triage_unavailable_ids = {}, set()
        screen_verdicts, screen_unavailable_ids = {}, set()
    # Held this cycle: no triage verdict, OR unscreened. Unscreened is fail-closed - an item the screen
    # couldn't judge waits rather than being dispatched, so nothing acts on content that wasn't screened.
    unjudged = triage_unavailable_ids | screen_unavailable_ids
    for it in ai_triage:
        if it["_id"] in unjudged:
            continue  # excluded from all_new below, retried next cycle
        judging.apply_triage(it, verdicts.get(it["_id"], {"bucket": "needs-you", "kind": "reply"}))  # unjudged triage -> act (fail-safe)
        judging.apply_screen(it, screen_verdicts.get(it["_id"]))  # a flag forces needs-you (strips autonomy)
        judging.apply_slack_overrides(it)  # known-contact junk -> needs-you; phishing kind cleared (Slack-only)
    if unjudged:
        all_new = [it for it in all_new if it["_id"] not in unjudged]
        n_screen_only = len(screen_unavailable_ids - triage_unavailable_ids)
        print(f"  {len(unjudged)} item(s) held this cycle (triage unavailable: {len(triage_unavailable_ids)}, "
              f"unscreened: {n_screen_only}); will retry next cycle.")
    if pre_triaged:
        print(f"  {len(pre_triaged)} item(s) judged without an AI call (Trello, orphan sessions, physical tasks "
              "by rule; anything already on the pending list by its stored verdicts)")

    # Split off the Junk-folder items AFTER triage and screening: they never dispatch. Genuine junk (and
    # anything the screen flagged) stays put, recorded seen with zero noise (no capture, no queue-add);
    # misfiled mail is un-junked below and the inbox provider works it from there.
    correctly_junked, to_rescue, needs_and_others = judging.split_junk_items(all_new)

    # --- split: needs-you (globally ordered), auto-handle (own worker), others (digest) ---
    # needs-you and auto-handle items go to the pending list for the dispatch loop (dispatch_pass), which
    # orders them; others are queued for the digest right here, since they open no worker.
    needs = dispatch.order_needs([it for it in needs_and_others if it["_bucket"] == "needs-you"])
    auto = [it for it in needs_and_others if it["_bucket"] == "auto-handle"]
    others = [it for it in needs_and_others if it["_bucket"] not in ("needs-you", "auto-handle")]

    if args.dry_run:
        waiting = sessions.waiting_count(agents)
        load = capacity.own_load(cfg["runtime_dir"], agents)
        room = capacity.openings(load)
        active_correspondents = sessions.open_correspondents(cfg["runtime_dir"], live)
        open_convs = sessions.open_conversations(cfg["runtime_dir"], agents)
        claimed_convs = set()

        def print_route(it, key):
            """Print the conversation-routing action for an item, True when it takes one."""
            route = sessions.conversation_route(key, open_convs, claimed_convs, bool(it.get("_screen")))
            if route:
                holder = open_convs.get(key, ("",))[0]
                action = {"hold": "HOLD (same conversation)",
                          "paused": f"HOLD (paused worker {holder} holds the conversation)",
                          "handoff": f"HOLD (handed-off session {holder} holds the conversation)",
                          "forward": f"FORWARD to the live worker {holder}"}[route]
                print(f"    [{it['_source']:20}] {it['_id']}  ->  {action}\n"
                      f"        {it.get('received')} | {it.get('from')} | {it.get('subject')}")
            return bool(route)

        counts = {b: sum(1 for it in all_new if it["_bucket"] == b)
                  for b in ("needs-you", "auto-handle", "fyi", "junk")}
        total_all = sum(totals.values())
        buf = "session scan failed" if waiting is None else f"{waiting}/{cfg['target_reviewable']} waiting"
        print(f"DRY-RUN - {len(all_new)} new of {total_all} across {len(providers)} source(s) | "
              f"{counts['needs-you']} needs-you, {counts['auto-handle']} auto-handle, "
              f"{counts['fyi']} fyi, {counts['junk']} junk ({len(correctly_junked)} correctly-filed junk) | "
              f"{buf}; this computer: {capacity.load_text(load)}")
        work_modes, held_by_mode = opening.modes_on(), {}
        for it in auto + needs:
            it["_modeVerdicts"] = pending.mode_verdicts(cfg["runtime_dir"], it)
            if why := opening.held_by(it, work_modes):
                held_by_mode[it["_source"], it["_id"]] = (it, why)
        if held_by_mode:
            print("  held by a session mode until it ends:")
            for it, why in held_by_mode.values():
                print(f"    [{it['_source']:20}] {it['_id']}  ->  HOLD "
                      f"({'; '.join(f'{name} mode: {reason}' for name, reason in why.items())})\n"
                      f"        {it.get('received')} | {it.get('from')} | {it.get('subject')}")
        auto, needs = ([it for it in group if (it["_source"], it["_id"]) not in held_by_mode]
                       for group in (auto, needs))
        if auto:
            print("  auto-handle (autonomous worker):")
            kept = min(len(needs), sessions.waiting_room(waiting, cfg)) if waiting == 0 else 0  # for needs-you, first then
            for it in auto:
                c = sessions.hold_identity(prov[it["_source"]], it)
                if c:
                    active_correspondents.add(c)  # a same-cycle needs-you item sharing it waits behind it
                model = cfg["worker_model_complex"] if it["_complexity"] == "complex" else cfg["worker_model"]
                opens = room > kept
                room -= opens
                action = f"spawn auto-worker [{it['_complexity']} -> {model}]" if opens else "HOLD (no room)"
                print(f"    [{it['_source']:20}] {it['_id']}  ->  {action}\n"
                      f"        {it.get('received')} | {it.get('from')} | {it.get('subject')}")
        if to_rescue:
            print("  misfiled in Junk -> un-junk to the Inbox (no worker; the inbox provider takes it from there):")
            for it in to_rescue:
                print(f"    [{it['_bucket']:9}] {it['_id']}\n"
                      f"        {it.get('from')} | {it.get('subject')}")
        print("  needs-you (recent orphan-sessions first, then priority band, then level band, then referral band, "
              "then newest-first, then older orphan-sessions):")
        slots = min(sessions.waiting_room(waiting, cfg), room)
        for it in needs:
            key = prov[it["_source"]].conversation_key(it)
            if print_route(it, key):
                continue
            corr = sessions.hold_identity(prov[it["_source"]], it)
            corr_held = sessions.held_for_correspondent(corr, active_correspondents)
            held = corr_held or slots <= 0
            if not held:
                slots -= 1
                if corr:
                    active_correspondents.add(corr)
                if key and not it.get("_screen"):  # as in a real cycle, a flagged item's worker claims nothing
                    claimed_convs.add(key)
            hold_label = ("HOLD (same correspondent)" if corr_held else
                          "HOLD (session scan failed)" if waiting is None else
                          "HOLD (no room)" if sessions.waiting_room(waiting, cfg) > 0 else
                          "HOLD (enough waiting for Russell)")
            if it["_source"] == "orphan-sessions":
                action = hold_label if held else "resume in background, then send any wake note it is owed"
                print(f"    [{it['_source']:20}] {it['_id']}  ->  {action}\n"
                      f"        {it.get('received')} | cwd={it.get('cwd')} | session={it.get('session_id')}")
                continue
            model = cfg["worker_model_complex"] if it["_complexity"] == "complex" else cfg["worker_model"]
            action = hold_label if held else f"spawn worker [{it['_complexity']} -> {model}]"
            flag = f"  ⚠ SCREEN-FLAGGED: {it['_screen'].get('reason')}" if it.get("_screen") else ""
            print(f"    [{it['_source']:20}] {it['_id']}  ->  {action}{flag}\n"
                  f"        {it.get('received')} | {it.get('from')} | {it.get('subject')}")
        if others:
            print("  others -> digest (fyi/junk archived at triage where the provider supports it):")
            for it in others:
                # A provider that overrides clear() archives its fyi/junk at triage; the default returns
                # None. Introspect the override (never CALL clear here, since dry-run touches nothing) so
                # the report shows which items would leave the inbox.
                archive = " +archive" if type(prov[it["_source"]]).clear is not ProviderBase.clear else ""
                print(f"    [{it['_bucket']:9}] [{it['_source']:20}] {it['_id']}{archive}\n"
                      f"        {it.get('from')} | {it.get('subject')}")
        teams_others = [it for it in others if it["_source"] == "teams"]
        if teams_others:
            print(f"  teams mark-read batch (dry-run): {len(teams_others)} conv(s): "
                  + ", ".join(it.get("convId") or it["_id"] for it in teams_others))
        return

    queued, poll_cleared = 0, 0
    # An on-demand --channel run's outcome lines, printed at the end (see the header).
    on_demand = [f"filed {it['_id']} as {it['_bucket']} (nothing waits on Russell)" for it in others]
    on_demand += [f"held {iid} - triage or screen unavailable, retry shortly" for iid in unjudged]
    for it in others:
        provider = prov[it["_source"]]
        iid = it["_id"]
        json_file = launching.capture_item(provider, it, cfg["runtime_dir"])
        sessions.seen_state("queue-add", cfg["runtime_dir"], it["_source"], iid, json_file)
        sessions.seen_state("record", cfg["runtime_dir"], it["_source"], iid, it["_bucket"])
        queued += 1
        # Archive the source NOW, once it's an fyi/junk item safely in the digest queue and recorded seen,
        # so mail Russell has effectively already dispositioned leaves his inbox at triage instead of
        # sitting there as noise until the digest. Done last, so a failed/absent clear never loses the
        # item (it's already queued). A provider without a safe poll-time archive returns None and leaves
        # the item in the inbox for the digest to clear on approval. The digest re-runs the provider CLEAR
        # on approval regardless: an already-archived message re-archives to a harmless no-op, and a
        # provider that couldn't archive here gets its real clear then. The archived message is gone from
        # the inbox, so reconcile reads it as handled too: the queue-guard and the archive both keep it
        # from re-queuing.
        if provider.clear(it):
            poll_cleared += 1

    # Correctly-junked items from outlook-graph-junk (already in the right place) are recorded as
    # seen with NO capture and NO queue-add - they generate zero noise and never surface to the user.
    correctly_junked_count = 0
    for it in correctly_junked:
        iid = it["_id"]
        sessions.seen_state("record", cfg["runtime_dir"], it["_source"], iid, "junk")
        correctly_junked_count += 1

    # Misfiled Junk items: un-junk into the Inbox, where the outlook-graph provider enumerates them as
    # ordinary new messages. Recorded seen only once the un-junk succeeded, so a failure leaves the item
    # in Junk and unrecorded, and the next cycle retries it (its verdicts read back from the cache).
    rescued_count = 0
    for it in to_rescue:
        if prov[it["_source"]].rescue(it):
            sessions.seen_state("record", cfg["runtime_dir"], it["_source"], it["_id"], "rescued")
            rescued_count += 1
        else:
            print(f"{it['_id']}: un-junk FAILED; left in Junk, retrying next cycle.")

    teams_others = [it for it in others if it["_source"] == "teams"]
    if teams_others and prov.get("teams"):
        launching.spawn_teams_mark_read(teams_others, prov["teams"], repo, cfg["runtime_dir"], cfg["worker_model"])

    print(f"queued {queued} for digest ({poll_cleared} archived at triage), "
          f"{correctly_junked_count} correctly-filed junk (no action), {rescued_count} un-junked to the Inbox.")

    if args.channel:
        # On demand, this run dispatches its own conversation's items, under the dispatch lock so it never
        # opens workers at the same time as the keeper's dispatch loop.
        with dispatch.dispatch_lock(cfg["runtime_dir"]) as locked:
            if locked:
                dispatch.dispatch_pass(cfg, prov, repo, config_repo, auto + needs, channel=args.channel, now=args.now,
                              launcher_id=launcher_id, on_demand=on_demand)
            else:
                on_demand.append("held - another drainer dispatch pass is running, retry shortly")
        for line in on_demand or [f"nothing to drain in {args.channel}."]:
            print(f"on-demand: {line}")
        return

    # An item whose triage or screen was unavailable this cycle leaves the list too: one already on it
    # came back to judging only because its listing changed, so its stored verdicts no longer cover what
    # it says, and it waits off the list (fail-closed) until a cycle can judge it.
    held_unjudged = [it for it in ai_triage if it["_id"] in unjudged]
    finish_feed(auto + needs, others + correctly_junked + to_rescue + held_unjudged)


# ---------------------------------------------------------------------------- pending list

def feed_pending(runtime_dir, offered, enabled, keep, drop):
    """Bring the pending list in line with this cycle: store every needs-you and auto-handle item, and drop
    the ones this cycle judged as needing no worker.

    A source that listed cleanly (a key of `offered`) keeps an entry only while it still offers the item
    as new, or the item was sent back from another computer, since its first worker may have cleared it from its source.
    So any other entry goes once its item is dispatched, archived, or handled by hand. A source missing from
    `enabled` loses all its entries. A source still enabled that failed or skipped (ListingSkipped, a
    self-throttle) its listing this cycle keeps its entries as they were, verdicts and `_pendingSince`
    included, and they keep dispatching in rank order: a failed listing stops only the discovery of new items."""
    added = sum(pending.put(runtime_dir, it) for it in keep)
    removed = sum(pending.remove(runtime_dir, it["_source"], it["_id"]) for it in drop)
    entries = pending.load_all(runtime_dir)
    sent_back = {e["_id"] for e in entries if e.get("_sentBack")}
    for source in {e["_source"] for e in entries}:
        if source in offered or source not in enabled:
            still = offered[source] | sent_back if source in offered else set()
            removed += pending.prune(runtime_dir, source, still, entries)
    print(f"pending list: {len(keep)} item(s) waiting for a worker ({added} new or changed), "
          f"{removed} entr(ies) removed.")


# ---------------------------------------------------------------------------- the keeper

_LOGGED_MODE_PROBLEMS = []  # the mode problems last logged, so an unchanged one isn't logged every pass


def announce_modes(log):
    """Tell the open sessions about a scheduled mode that has just started, and log any mode definition that
    can't be used. A failure is logged."""
    if not session_modes:
        return
    try:
        problems = session_modes.load()[1]
        if problems != _LOGGED_MODE_PROBLEMS:
            _LOGGED_MODE_PROBLEMS[:] = problems
            for problem in problems:
                log(f"modes: {problem}")
        session_modes.announce(log)
    except Exception as e:
        log(f"modes: telling the open sessions failed: {type(e).__name__}: {e}")


def _newer_version_check():
    """A should_recycle() for the keeper: True once the installed drainer is no longer the version this process
    runs from, so the keeper exits and the task starts the new version. A keeper run from a checkout outside
    the plugin cache never recycles for this."""
    spec = importlib.util.spec_from_file_location("launch_drainer", os.path.join(SCRIPT_DIR, "launch-drainer.py"))
    launcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(launcher)
    here = os.path.normcase(os.path.abspath(PLUGIN_ROOT))
    if not here.startswith(os.path.normcase(os.path.abspath(launcher.CACHE_DIR))):
        return lambda: False

    def check():
        installed = launcher.resolve_install_path()
        return bool(installed) and os.path.normcase(os.path.abspath(installed)) != here
    return check


def serve(source_repo):
    """The scheduled form: run the keeper (keeper.py) until it recycles. Config is re-read each pass, so a
    change to it applies within a minute. The providers load once per keeper, and load once more
    when the pending list first holds an item from a source that isn't loaded (one whose adapter failed
    to load when the keeper started)."""
    config_repo = ensure_main_worktree(source_repo)
    cfg = read_config(config_repo, runtime_root=source_repo)
    runtime_dir = cfg["runtime_dir"]
    prov = {p.name: p for p in load_providers(cfg, {})}
    retried = set()
    log = keeper.Log(os.path.join(runtime_dir, keeper.LOG_FILE))

    telling = []

    def dispatch_round():
        if errors := computers.update_plugins(runtime_dir):
            log(f"plugin update: {errors}")
        # On its own thread, since telling a machine full of sessions can take minutes.
        if not any(t.is_alive() for t in telling):
            telling[:] = [threading.Thread(target=announce_modes, args=(log,), name="drainer-modes", daemon=True)]
            telling[0].start()
        cfg = read_config(config_repo, runtime_root=source_repo)
        missing = {e["_source"] for e in pending.load_all(runtime_dir)} - set(prov) - retried
        if missing:
            retried.update(missing)
            prov.update({p.name: p for p in load_providers(cfg, {})})
        dispatch.run_dispatch(cfg, prov, source_repo, config_repo, log=log, leave_running=True)

    feed_cmd = [sys.executable, os.path.abspath(__file__), "--repo", source_repo, "--feed"]

    def cut_off(code):
        """A launch a pass left running would keep this process alive until it returned, since Python waits
        for the launch threads at exit, and the scheduled task starts no new keeper while it lives. So the
        process ends now, cutting the launch off: its `claude --bg`, if started, runs on, and its in-flight
        record holds its items, correspondents, conversation and slot until the record lapses (INFLIGHT_MAX).
        A launch on another computer is held until that computer answers the next keeper. Any other launch's
        items dispatch again once its record lapses; a new worker's duplicate check finds the first one's session under
        its title in the scan, but a launch with no title (a resume, a flagged item) can get a second one."""
        if left := launch_holds.leftovers():
            log(f"keeper: exiting with {len(left)} launch(es) still running, left to their in-flight "
                f"records: {', '.join(left)}")
            sys.stdout.flush()
            os._exit(code)

    try:
        reason = keeper.run(runtime_dir, dispatch_round, feed_cmd, should_recycle=_newer_version_check(), log=log)
        print(f"keeper: {reason}")
        if launch_holds.leftovers():  # one more pass over no new items finishes the leftovers that have returned since
            dispatch.run_dispatch(cfg, prov, source_repo, config_repo, [], log=log, leave_running=True)
    except BaseException as e:
        log(f"keeper: stopped by {type(e).__name__}: {e}")
        cut_off(1)
        raise
    cut_off(0)


if __name__ == "__main__":
    main()
