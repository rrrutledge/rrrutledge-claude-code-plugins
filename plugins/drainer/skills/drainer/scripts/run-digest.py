"""Drainer EOD digest launcher - launches ONE interactive digest session per account, once a day.

The general account's digest always launches, and carries provider health and the backlog. An account
registered under a name gets its own digest, and its own ack review, on a day it has something for one, and
not while it is out of usage: its queue then carries over.

While a session mode that judges the work is on (opening.py), neither the digest nor the ack review launches:
the queue carries over, and the next sweep finds the same people.

The fast-loop poller (`run-poller.py`) is headless and silent; the digest is the OPPOSITE - it must
be an interactive session Russell works in, because it empties the fyi/junk queue only AFTER he reviews
and approves. So this launcher is deliberately thin: it launches one background Claude session per
account (reachable from claude.ai/code and the phone) seeded to follow `engine/digest-core.md`. All the judgment (summarize fyi, group junk
with source-stop proposals, and clearing on Russell's OK) happens inside that interactive session.

The daily Scheduled Task (see `install-digest-schedule.ps1`) runs this once a day. The same run then does
the once-a-day acknowledgement sweep (`ack_sweep.daily_sweep`), and on a day it finds a real person waiting
48 business hours it launches the separate ack review sessions (`engine/ack-review.md`).

Usage:
    python run-digest.py --repo C:/Users/russe/Dev/personal-ai-pod              # launch the digest sessions
    python run-digest.py --repo C:/Users/russe/Dev/personal-ai-pod --dry-run    # print the brief only
"""
import argparse
import datetime
import json
import os
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(SCRIPT_DIR)
PROVIDERS_DIR = os.path.join(SKILL_DIR, "providers")
sys.path.insert(0, SCRIPT_DIR)
from drainer_config import read_config, provider_search_dirs, ensure_main_worktree  # noqa: E402  (shared reader + provider resolution + main-pinned config worktree)
from provider_base import (run_node, ensure_session, load_providers,  # noqa: E402
                           ProviderError, load_seen, slug, GENERAL, account_names, launch_on)  # shared subprocess + background-session launch + adapter loader + seen-state reader
import ack_sweep  # noqa: E402  (the once-a-day acknowledgement sweep)
import headless  # noqa: E402  (whether a named account can take work now)
import opening  # noqa: E402  (which session modes that judge the work are on)
import auto_sent  # noqa: E402  (the digest's fixed "Sent without you" section)
import reaction  # noqa: E402  (the send-confidence loader and the reaction undo command)

SEEN_STATE = os.path.join(SCRIPT_DIR, "seen-state.js")
# Page-size ceiling for each provider's own list call when the backlog barometer counts pending items -
# the same generous bound the poller enumerates with, so the count reflects the whole current listing.
ENUMERATE_PAGE_SIZE = 500


def account_suffix(account, form):
    """`form` filled with the account's name, or nothing for the general account."""
    return form.format(account) if account else ""


def queue_command(runtime_dir, account):
    """The queue-list arguments that print `account`'s share of the digest queue."""
    names = sorted(account_names())
    only = ["--account", account] if account else ["--except", *names] if names else []
    return [SEEN_STATE, "queue-list", runtime_dir, *only]


def measure_auto_sent(queue, account=GENERAL):
    """The rendered "Sent without you" block for `account` and the draft ids it lists. A failure renders as an
    unavailable line listing nothing, so the next digest lists these sends."""
    try:
        return auto_sent.section(reaction.send_confidence(), queue, reaction.undo_command, account=account)
    except Exception as e:
        return f"Sent without you since the last digest: unavailable this run ({e}).", []


def stopped_accounts(runtime_dir):
    """A line for the general digest's seed on each named account that can take no work now."""
    lines = ""
    for name in sorted(account_names()):
        breaker = headless.UsageBreaker(runtime_dir, persist=False, account=name)
        if until := breaker.check(datetime.datetime.now(datetime.timezone.utc)):
            lines += (f"- Stopped account (digest-core step 0): '{name}', until {headless.local_time_str(until)} at the "
                      f"earliest, reason `{breaker.kind}`.\n")
    return lines


def write_seed(runtime_dir, repo, cfg, backlog_block, auto_sent_block, auto_sent_ids, account=GENERAL):
    """Write the digest session's prompt file: a pointer to digest-core.md plus the few runtime
    facts it can't infer (where the queue/state live, the providers dir), the pre-computed
    backlog-depth barometer the launcher measured for this run (so the session presents real numbers
    rather than recomputing them), and the "Sent without you" block built from send-confidence's log,
    with the command that records it as seen when it lists any send.
    A None `backlog_block` means the barometer is toggled off, and the seed says so instead. A named
    `account`'s digest leaves provider health and the barometer to the general one."""
    seeds = os.path.join(runtime_dir, "seeds")
    os.makedirs(seeds, exist_ok=True)
    prompt_file = os.path.join(seeds, f"digest{account_suffix(slug(account, 40), '-{}')}.prompt.txt")
    digest_core = os.path.join(SKILL_DIR, "engine", "digest-core.md")
    if account:
        health_fact = f"- This digest covers the '{account}' account (digest-core, opening section).\n"
        backlog_fact = ""
    else:
        health_fact = (f"- provider-health file: `{os.path.join(runtime_dir, 'provider-health.json')}` - read it "
                       "FIRST (digest-core step 0) and surface any stuck provider; missing/empty means all "
                       "healthy.\n" + stopped_accounts(runtime_dir))
        backlog_fact = ("- Backlog depth: turned off on this machine (`show_backlog_depth: false`) - skip "
                        "digest-core step 1b and leave the section out of the digest.\n\n"
                        if backlog_block is None else
                        "- Backlog depth measured by the launcher for this run (digest-core step 1b - present "
                        f"it verbatim as the read-only barometer, do not recompute):\n{backlog_block}\n\n")
    reported_fact = ""
    if auto_sent_ids:
        reported_fact = (f"- Sent without you reported command (digest-core step 1c): `python "
                         f"\"{os.path.join(SCRIPT_DIR, 'auto_sent.py')}\" reported "
                         f"{' '.join(auto_sent_ids)}`\n\n")
    with open(prompt_file, "w", encoding="utf-8") as f:
        f.write(
            "You are the drainer EOD digest session. Read `~/.claude/CLAUDE.md`, then follow the "
            f"drainer digest procedure at\n`{digest_core}`.\n\n"
            "Runtime facts for this run:\n"
            f"- runtime_dir: `{runtime_dir}` (holds digest-queue.json, seen.json, and items/).\n"
            f"- repo: `{repo}`.\n"
            f"- seen-state helper: `{SEEN_STATE}` (run with node).\n"
            f"- queue command (digest-core step 1): "
            "`node " + " ".join(f'"{arg}"' for arg in queue_command(runtime_dir, account)) + "`\n"
            f"- providers dirs: `{PROVIDERS_DIR}` and `{os.path.join(cfg['local_dir'], 'providers')}` "
            "(machine-local providers) - each item's `source` names its `<source>-provider.md` in one of "
            "these (read it for CLEAR and JUNK-LEARNING).\n"
            + health_fact + backlog_fact +
            "- Sent without you, built from send-confidence's log (digest-core step 1c):\n"
            f"{auto_sent_block}\n\n"
            + reported_fact +
            "Present the digest to Russell and clear NOTHING until he approves. Never send or post from "
            "this session: a reply goes to the session the work is handed off to (digest-core's Hard "
            "rules). When the queue is emptied (or Russell defers) and you are done, stop.\n"
        )
    return prompt_file


def _fmt_local(ts):
    """An ISO-8601 UTC timestamp rendered in the machine's local zone, or the raw string on any error."""
    if not ts:
        return "never"
    try:
        return datetime.datetime.fromisoformat(ts).astimezone().strftime("%Y-%m-%d %I:%M %p %Z")
    except ValueError:
        return ts


def _load_queue(runtime_dir, account=GENERAL):
    """`account`'s digest queue as a list of `{id, source, item}` entries (empty on any read/parse failure)."""
    out = run_node(queue_command(runtime_dir, account)).stdout
    try:
        return json.loads(out or "[]")
    except ValueError:
        return []


def _age_days(iso):
    """Whole days from an ISO-8601 timestamp until now, or None when it can't be parsed."""
    try:
        dt = datetime.datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return None
    return (datetime.datetime.now(datetime.timezone.utc) - dt.astimezone(datetime.timezone.utc)).days


def compute_backlog(runtime_dir, cfg):
    """The read-only backlog-depth barometer: for each enabled provider, how many items are waiting and
    NOT yet started, the oldest such item's arrival time, and a grand total across sources.

    "Not yet started" is the source's live listing minus the ids the poller has already recorded in
    seen.json - the items it dispatched a worker for (needs-you / auto-handle) or queued for the digest
    (fyi / junk). The poller leaves an item it merely held (a correspondent still being worked, or the
    open-worker budget full) UNrecorded, so exactly the items with no worker yet launched are what remains.
    This is the poller's own `collect_new` measure read from persisted state, so it needs no live-process
    scan: an item Russell already has a worker on is recorded and drops out. Zero AI and no body capture -
    each provider's `pending_summary` reads its envelope-only listing. A provider that can't list this run
    is reported as unavailable rather than aborting the whole report.

    Returns `{"sources": [{name, count, capped, oldest_received, error}], "total": int, "capped": bool}`
    (a source's own listing is skipped entirely when it opts out via count_in_backlog)."""
    load_errors = {}
    providers = load_providers(
        cfg["providers"], provider_search_dirs(PROVIDERS_DIR, cfg["local_dir"]), cfg=cfg,
        on_error=lambda name, msg, kind: load_errors.__setitem__(name, (msg, kind)))
    sources, total, capped_total = [], 0, False
    for prov in providers:
        if not getattr(prov, "count_in_backlog", True):
            continue  # a standing-noise scanner (e.g. the Junk-folder net), not a work queue to drain
        seen_ids = set(load_seen(runtime_dir, prov.name))  # the ids the poller has already started/queued
        try:
            s = prov.pending_summary(exclude_ids=seen_ids, limit=ENUMERATE_PAGE_SIZE)
            sources.append({"name": prov.name, "count": s["count"], "capped": s.get("capped", False),
                            "oldest_received": s.get("oldest_received"), "error": None})
            total += s["count"]
            capped_total = capped_total or s.get("capped", False)
        except Exception as e:  # ProviderError or anything a listing raises - isolate this one source
            sources.append({"name": prov.name, "count": None, "capped": False, "oldest_received": None,
                            "error": str(e)})
    # A provider that failed to even load (a broken deploy or an expired credential at construction) still
    # belongs in the barometer as unavailable; a plain missing adapter is just not enabled here, so skip it.
    for name, (msg, kind) in load_errors.items():
        if kind != "missing":
            sources.append({"name": name, "count": None, "capped": False, "oldest_received": None,
                            "error": msg})
    return {"sources": sources, "total": total, "capped": capped_total}


def format_backlog(backlog):
    """Render the backlog barometer as a terse block: one line per source, a grand-total line, and the
    how-far-back barometer (the oldest still-waiting item across every source - the queue-depth proxy)."""
    lines = ["Backlog depth (items not yet started, read-only barometer):"]
    for s in backlog["sources"]:
        if s["error"]:
            lines.append(f"    {s['name']}: unavailable this run ({s['error'][:80]})")
            continue
        oldest = ""
        if s["oldest_received"]:
            oldest = f", oldest {_fmt_local(s['oldest_received'])}"
            age = _age_days(s["oldest_received"])
            if age is not None:
                oldest += f" ({age} days back)"
        count = f"{s['count']}+" if s.get("capped") else str(s["count"])
        lines.append(f"    {s['name']}: {count} pending{oldest}")
    counted = [s for s in backlog["sources"] if s["count"] is not None]
    total = f"{backlog['total']}+" if backlog.get("capped") else str(backlog["total"])
    lines.append(f"    Grand total: {total} pending across {len(counted)} source(s).")
    # The how-far-back barometer: the single oldest still-waiting item across every source, the proxy for
    # how deep the whole queue runs. Sources with no dated pending item (an undated Trello card, an empty
    # source) simply don't contribute a candidate.
    dated = [s for s in counted if s["oldest_received"]]
    if dated:
        oldest_src = min(dated, key=lambda s: s["oldest_received"])
        age = _age_days(oldest_src["oldest_received"])
        back = f", {age} days back" if age is not None else ""
        lines.append(f"    Oldest still waiting: {_fmt_local(oldest_src['oldest_received'])}{back} "
                     f"(on {oldest_src['name']}) - how far back the backlog reaches.")
    return "\n".join(lines)


def measure_backlog(runtime_dir, cfg):
    """The one place the `show_backlog_depth` toggle is read: the rendered barometer when it's on, None
    (with no measurement at all) when it's off. A measurement failure renders as an unavailable line,
    since a backlog problem must never keep the digest from launching."""
    if not cfg.get("show_backlog_depth", True):
        return None
    try:
        return format_backlog(compute_backlog(runtime_dir, cfg))
    except Exception as e:
        return f"Backlog depth: unavailable this run ({e})."


def _print_heartbeat(hb):
    """Show the poller's own liveness (`_poller` heartbeat) so a run of empty cycles is legible: the
    poller stamps this every live cycle, so a stale `last_drained_ts` reads as 'not running' instead of
    a silent death."""
    if not hb:
        print("  Poller heartbeat: none recorded yet (no live cycle has run since this was added).")
        return
    print(f"  Poller heartbeat: last drained {_fmt_local(hb.get('last_drained_ts'))}.")


def print_brief(runtime_dir, cfg, repo):
    """Deterministic preview (no AI, no session): provider health + queue counts + backlog depth. For the
    dry-run ramp."""
    q = _load_queue(runtime_dir)
    counts = {"fyi": 0, "junk": 0, "other": 0}
    for e in q:
        t = (e.get("item") or {}).get("triage")
        counts[t if t in ("fyi", "junk") else "other"] += 1
    print(f"DRY-RUN digest brief for {runtime_dir}")
    print(f"  Model for the digest and ack review sessions: {cfg['digest_model']}")
    try:
        with open(os.path.join(runtime_dir, "provider-health.json"), encoding="utf-8") as f:
            health = json.load(f) or {}
    except (OSError, ValueError):
        health = {}
    stuck = {n: h for n, h in health.items()
             if not n.startswith("_") and (h or {}).get("consecutive_failures", 0) >= 2}
    if stuck:
        print(f"  Provider health: {len(stuck)} stuck (>=2 consecutive failures):")
        for n, h in stuck.items():
            print(f"    [{h.get('last_error_kind', '?'):6}] {n}: {h.get('consecutive_failures')} cycles "
                  f"failing since last OK {h.get('last_ok_ts')}\n        {h.get('last_error')}")
    else:
        print("  Provider health: all healthy (no provider with >=2 consecutive failures).")
    _print_heartbeat(health.get("_poller") or {})
    for account in sorted(account_names()):
        mine = _load_queue(runtime_dir, account)
        sent = measure_auto_sent(mine, account)
        print(f"  Digest for the '{account}' account: {len(mine)} item(s), {len(sent[1])} sent without you"
              + (" -> its own digest session would launch." if mine or sent[1] else "."))
    print(f"  Digest queue: {len(q)} item(s) -> {counts['fyi']} fyi, {counts['junk']} junk, "
          f"{counts['other']} other")
    for e in q:
        it = e.get("item") or {}
        print(f"    [{(it.get('triage') or '?'):4}] {e.get('id')}\n"
              f"        {it.get('from')} | {it.get('subject')}")
    print(measure_backlog(runtime_dir, cfg) or "Backlog depth: turned off (show_backlog_depth: false).")
    print(measure_auto_sent(q)[0])
    try:
        due = ack_sweep.daily_sweep(ack_sweep.Review(repo), dry_run=True)
        print(f"  Acknowledgements due: {len(due)} conversation(s)"
              + (f" -> {len({ack_sweep.due_account(e) for e in due})} ack review session(s) would launch."
                 if due else "."))
    except Exception as e:
        print(f"  Acknowledgements due: unavailable this run ({e}).")
    print("Nothing cleared (dry-run).")


def launch_digest(runtime_dir, repo, cfg, account=GENERAL):
    """Launch `account`'s digest. False when the launch failed; a named account with nothing to digest
    launches none."""
    queue = _load_queue(runtime_dir, account)
    auto_sent_block, auto_sent_ids = measure_auto_sent(queue, account)
    if account and not queue and not auto_sent_ids:
        print(f"Nothing to digest for the '{account}' account.")
        return True
    prompt_file = write_seed(runtime_dir, repo, cfg, None if account else measure_backlog(runtime_dir, cfg),
                             auto_sent_block, auto_sent_ids, account)
    # The digest is a background session named "Drainer EOD digest", so it reads recognizably in the
    # /resume picker and the Claude app's session list on the phone. The same text leads the seed and is
    # kept in a sibling summary file, the way a worker's is.
    summary = "Drainer EOD digest" + account_suffix(account, " ({})")
    with open(prompt_file[:-len("prompt.txt")] + "summary.txt", "w", encoding="utf-8") as f:
        f.write(summary)
    # Like a worker, the digest writes only runtime state under `.tmp/` and hands real work to a fresh
    # session, so it launches scratch_only (no worktree needed).
    bg_id, receipt = ensure_session(cwd=repo, model=cfg["digest_model"], name=summary, prompt_file=prompt_file,
                            lead=summary, scratch_only=True, **launch_on(account))
    if not bg_id:
        print(f"run-digest: headless `claude --bg` launch returned no id; {summary} did not start.")
        return False
    print(f"Launched {summary} as background session {receipt} (model {cfg['digest_model']}) "
          f"for {runtime_dir}.")
    return True


def accounts_serving(runtime_dir, repo):
    """The general account, then each named account that can take work now."""
    return [GENERAL] + [name for name, config_dir in sorted(account_names().items())
                        if headless.UsageBreaker(runtime_dir, account=name).can_serve(config_dir, repo)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    # Config is read from the drainer-owned worktree pinned to origin/main (so a feature branch left
    # checked out at the real repo root can't stale the digest's view); the digest session itself runs with
    # cwd = the real repo, keeping its machine-local settings. Runtime state stays at the real repo too.
    source_repo = os.path.abspath(args.repo)
    config_repo = ensure_main_worktree(source_repo)
    repo = source_repo
    cfg = read_config(config_repo, runtime_root=source_repo)
    runtime_dir = cfg["runtime_dir"]

    if args.dry_run:
        print_brief(runtime_dir, cfg, repo)
        return

    if on := opening.modes_on():
        print(f"The digest and the ack review wait for {' and '.join(mode.name for mode in on)} mode to end.")
        return
    accounts = accounts_serving(runtime_dir, repo)
    launched = [account for account in accounts if launch_digest(runtime_dir, repo, cfg, account)]
    if launched:
        launch_ack_review(runtime_dir, repo, cfg, accounts=launched)
    if launched != accounts:
        sys.exit(1)


def write_ack_review_seed(runtime_dir, repo, due, account=GENERAL):
    """The ack review session's prompt file: a pointer to engine/ack-review.md, the script it runs, and
    how many conversations the day's sweep found due."""
    seeds = os.path.join(runtime_dir, "seeds")
    os.makedirs(seeds, exist_ok=True)
    prompt_file = os.path.join(seeds, f"ack-review{account_suffix(slug(account, 40), '-{}')}.prompt.txt")
    with open(prompt_file, "w", encoding="utf-8") as f:
        f.write(
            "You are the drainer end-of-day acknowledgement review session. Read `~/.claude/CLAUDE.md`, "
            f"then follow `{os.path.join(SKILL_DIR, 'engine', 'ack-review.md')}`.\n\n"
            "Runtime facts for this run:\n"
            f"- Today's sweep found {len(due)} conversation(s) due an acknowledgement.\n"
            f"- ack script: `{os.path.join(SCRIPT_DIR, 'ack_sweep.py')}` (run with python, always with "
            f"`--repo {repo}`).\n"
            + account_suffix(account, "- This review covers the '{0}' account: `--account \"{0}\"`.\n") +
            f"- runtime_dir: `{runtime_dir}`.\n"
            "Nothing goes out without Russell's say-so on the batch you present.\n"
        )
    return prompt_file


def run_ack_sweep(repo):
    """Run the once-a-day acknowledgement sweep, which rewrites the due list. A failure is reported and
    leaves no review today; it never affects the digest."""
    try:
        return ack_sweep.daily_sweep(ack_sweep.Review(repo))
    except Exception as e:
        print(f"run-digest: the acknowledgement sweep failed ({e}); no ack review today.")
        return []


def launch_ack_review(runtime_dir, repo, cfg, sweep=run_ack_sweep, accounts=(GENERAL,)):
    """Run the acknowledgement sweep, then launch a review as its own background session for each of
    `accounts` that the sweep found something due for. Returns the last one's receipt, or None. It stays
    out of the digest so the digest keeps its never-send rule and its size; a failed launch is reported
    and never affects the digest."""
    due = sweep(repo)
    if not due:
        print("No conversations due an acknowledgement; no ack review today.")
        return None
    last = None
    for account in accounts:
        mine = [e for e in due if ack_sweep.due_account(e) == account]
        if not mine:
            continue
        prompt_file = write_ack_review_seed(runtime_dir, repo, mine, account)
        summary = "Drainer ack review" + account_suffix(account, " ({})")
        bg_id, receipt = ensure_session(cwd=repo, model=cfg["digest_model"], name=summary, prompt_file=prompt_file,
                                lead=summary, scratch_only=True, **launch_on(account))
        if not bg_id:
            print(f"run-digest: the launch of {summary} returned no id; it did not start.")
            continue
        print(f"Launched {summary} ({len(mine)} due) as background session {receipt}.")
        last = receipt
    return last


if __name__ == "__main__":
    main()
