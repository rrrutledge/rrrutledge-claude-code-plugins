"""find-orphans.py - the confirmed half of crash-recovery detection.

The rule it enforces: a session that closed for good (session-mgr:close, end-session.py, an executed
`claude stop`) stays closed; one that ended any other way gets resumed, and so does one that closed paused to
wait on another session, once nothing it waits on can resume it. It finds those sessions in three places:
  - The live-session registry: entries still listed as open that aren't running.
  - The background service's own job records (bg_session.job_records), for the retired background
    sessions the registry no longer lists. The service retires an idle background session after 8
    hours (sooner when memory is low) and labels its last turn done or blocked; either way its
    process is gone, whether or not `claude agents` still lists it. Only a stopped job (an executed
    `claude stop`) ended cleanly, so every job that isn't live, wasn't stopped, and wasn't continued
    under a new id is an orphan, bounded by JOBS_SINCE. A job whose transcript is gone is skipped, since
    there is nothing to resume. A registry entry that has a job record is judged by the job record alone.
  - The paused sessions with a recorded wait (bg_session.waiting_sessions) - see stranded_waits.
It also repairs live blocked or done background sessions whose job record has lost its
bridgeSessionId - see bridgeless_orphans; one still bridge-less after
BRIDGE_REPAIR_ATTEMPTS cycles comes back as an orphan. And it keeps live blocked or done sessions from
being retired for idling - see keep_alive.
Each run also starts the delivery of any resume that a session on another computer asked for - see
resume_requests.py.
This does NOT run the resume-sessions skill's fallback scan (every session transcript's tail) -
that stays exclusive to the interactive skill, which calls it as a separate step. This script is
deliberately fast enough to run every drainer poll cycle (a few seconds' work, mostly the
`claude agents` listing per account and the psutil process scan).

Run directly, prints JSON to stdout:
    python find-orphans.py
    [{"session_id": "...", "cwd": "...", "started_at": "2026-07-20T13:04:11.123456-05:00"}, ...]
A session found through its job record also carries "ended_at", when the service last touched it,
and "waiting", whether it ended on a message saying what it needs from Russell.
One whose wait got no answer carries "no_answer_from", the titles of the sessions it waited on, for its
wake note (bg_session.orphan_wake_note), and its "ended_at" is when it paused.
When `claude agents` can't be read, it prints no list and exits 1 with the reason on stderr.

Shared by two callers:
  - the resume-sessions skill, from its Step 1
  - the drainer's orphan-sessions-adapter.py, via subprocess, resolved to the newest
    installed copy of this plugin (see that adapter's _find_orphans_script())
"""
import getpass
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import psutil

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bg_session  # noqa: E402
import resume_requests  # noqa: E402

REGISTRY_PATH = os.path.expanduser("~/.claude/session-mgr/live-sessions.json")
SESSION_RE = re.compile(r"--(?:resume|session-id)\s+([0-9a-fA-F-]{36})")
SELF_CLOSE_RE = re.compile(
    r"taskkill\s+/PID\s+\S+\s+/T\s+/F|close-session\.py|end-session\.py|claude\s+stop\b")

# The `claude agents` statuses that mean a listed session is over even though it is still listed.
ENDED_STATES = {"stopped", "done"}

# Job states that are never resumed from the job record. "stopped" is an executed `claude stop`: a
# deliberate close by the session itself or by Russell, or bg_session.spawn_bg stopping a job whose
# session it continued on another account.
JOB_STATES_LEFT_ALONE = {"stopped"}
# Live background sessions in these states are respawned: by bridgeless_orphans to repair the Remote
# Control bridge when the job record has no bridgeSessionId, and by keep_alive to hold off idle retirement
# otherwise. A working one is left for a later cycle. A session still bridge-less after
# BRIDGE_REPAIR_ATTEMPTS cycles of failed repair is raised as an orphan.
BRIDGE_REPAIR_STATES = {"blocked", "done"}
BRIDGE_REPAIR_ATTEMPTS = 2
BRIDGE_REPAIRS_PATH = os.path.expanduser("~/.claude/session-mgr/bridge-repairs.json")
# The service retires a session after 8 idle hours, and no setting changes that. A live blocked or done
# session is respawned this long after its job was last touched, which starts the idle clock over
# (bg_session.respawn_session), so it stays reachable from Russell's phone until he answers or it closes.
KEEP_ALIVE_AFTER = timedelta(hours=7)
# Respawns run side by side, so one that hangs doesn't push the scan past the drainer adapter's time limit.
RESPAWNS_AT_ONCE = 8
# Job records last touched before this are never resumed. The service's mislabelled retirements
# began losing sessions on 2026-09-28; everything older predates that and is left where it lies, so
# older job records aren't mass-resurrected.
JOBS_SINCE = datetime(2026, 9, 28, tzinfo=timezone.utc)
# A job touched within this window is left for the next run when its session has been active since the
# Windows sign-in: a session launched just after `claude agents` was read isn't listed yet, and a
# retirement may still be settling. A session quiet since before the sign-in ended with the previous
# sign-in, so it is listed at once, even though the background service stamps its job afresh on starting.
# That also lists a quiet session respawned during the scan.
JOB_SETTLE_GRACE = timedelta(minutes=5)
# Per retired job, whether it is free of a self-close, keyed by the job's updatedAt - so the transcript
# tails are read once per updatedAt, not on every drainer cycle.
RETIRED_VERDICTS_PATH = os.path.expanduser("~/.claude/session-mgr/retired-verdicts.json")


def agent_session_ids(agents):
    """Session guids `claude agents` reports as live in any account: running (a pid), or listed
    with a status other than stopped or done. An entry with only a `state` (no pid, no status) is a
    session the service retired - `claude agents` can keep listing one long after its process is
    gone - so it is not live."""
    ids = set()
    for agent in agents:
        sid = agent.get("sessionId")
        if not sid:
            continue
        status = agent.get("status")
        if agent.get("pid") or (status and status not in ENDED_STATES):
            ids.add(sid)
    return ids


def active_session_ids():
    """Session IDs of every currently-running `claude.exe` process, read from its command
    line (--resume/--session-id). Falls back to the process's own CLAUDE_CODE_SESSION_ID
    environment variable for a bare launch with neither flag, but that fallback has been
    confirmed dead in practice: Claude Code only sets CLAUDE_CODE_SESSION_ID for the child
    processes it spawns (hooks, the Bash tool), never on its own process, so a bare `claude`
    launch never matches here by either signal. `find_confirmed_orphans()` covers that case
    separately via `pid_still_claude()`, which doesn't depend on either signal."""
    ids = set()
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        if (proc.info["name"] or "").lower() != "claude.exe":
            continue
        cmdline_str = " ".join(proc.info["cmdline"] or [])
        m = SESSION_RE.search(cmdline_str)
        if m:
            ids.add(m.group(1))
            continue
        try:
            env = proc.environ()
            sid = env.get("CLAUDE_CODE_SESSION_ID")
            if sid:
                ids.add(sid)
        except (psutil.AccessDenied, psutil.NoSuchProcess):
            pass
    return ids


def pid_still_claude(pid):
    """True if `pid` is still a live claude.exe process. This is the liveness check for a
    bare `claude` launch (no --resume/--session-id): such a session's id appears neither on
    its command line nor in its own process environment (see active_session_ids), so
    session_registry.py's SessionStart hook instead records the launching claude.exe PID
    directly (by walking its own ancestry). Checking that PID's liveness sidesteps the
    session-id-matching gap entirely. Missing/non-numeric pid, or a PID now reused by some
    other process, both return False."""
    if not pid:
        return False
    try:
        proc = psutil.Process(int(pid))
        return (proc.name() or "").lower() == "claude.exe"
    except (psutil.Error, ValueError, TypeError):
        return False


def load_registry():
    if not os.path.exists(REGISTRY_PATH):
        return {}
    try:
        with open(REGISTRY_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def transcript_path(session_id):
    """The session's own .jsonl transcript, in whichever Claude account's projects folder holds it
    (one subfolder per project). None if no account has it."""
    return bg_session.transcript_file(session_id)


def _tail_lines(path, count, chunk=512 * 1024):
    """The last `count` lines of the file at `path`, reading only its final `chunk` bytes - a
    transcript can run to many MB, and this runs for every candidate on every drainer cycle."""
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        f.seek(max(0, size - chunk))
        data = f.read().decode("utf-8", errors="replace")
    lines = data.splitlines()
    if size > chunk:
        lines = lines[1:]  # the first line is cut mid-record
    return lines[-count:]


def _executed_self_close(record):
    """True if one transcript record is an assistant message that actually RAN a self-close: a
    Bash tool_use whose command is a taskkill /T /F, a `claude stop`, or a close-session.py /
    end-session.py invocation, or a Skill tool_use invoking session-mgr:close. A plain-text mention of those
    names - reading a doc that references them, discussing the drainer - is not a match, because
    only a command that actually executed closed the tab on purpose. Keying on the mention alone
    would wrongly prune a real tab that merely had that text in its recent context (e.g. a session
    editing the drainer), so it would never resume after an abrupt close."""
    message = record.get("message") or {}
    if message.get("role") != "assistant":
        return False
    for block in (message.get("content") or []):
        if not isinstance(block, dict) or block.get("type") != "tool_use":
            continue
        if SELF_CLOSE_RE.search(json.dumps(block.get("input") or {})):
            return True
        if block.get("name") == "Skill" and "close" in (block.get("input") or {}).get("skill", ""):
            return True
    return False


def closed_itself_on_purpose(session_id):
    """True if the session's last ~30 transcript records show it deliberately closing its own tab
    (an executed taskkill /T /F, a close-session.py / end-session.py run, or a session-mgr:close
    skill call) - such a session dies before SessionEnd can fire, so its registry entry survives
    even though the close was intentional, and it must not be resumed. Only an actually-executed
    self-close counts (see _executed_self_close). Missing/unreadable transcript -> False: fail
    toward including a session as an orphan, never toward silently dropping a real one."""
    path = transcript_path(session_id)
    if not path:
        return False
    try:
        lines = _tail_lines(path, 30)
    except OSError:
        return False
    for line in lines:
        try:
            record = json.loads(line)
        except (ValueError, TypeError):
            continue
        if _executed_self_close(record):
            return True
    return False


def _parse_time(value):
    """An ISO timestamp from a job record as an aware UTC datetime, or None."""
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _waiting(job):
    """True when the session's last turn ended on a message saying what it needs from Russell. A job's
    `block` holds the question or approval dialog a session is paused on, which dies with its process."""
    return job.get("state") == "blocked" and not job.get("block")


def signed_in_at():
    """When this account's Windows sign-in began, as a Unix time, or 0 when Windows reports none. Every
    session runs inside the sign-in, so all of them end with it. A shut down and power on ends it too,
    even when Fast Startup carries the uptime clock across."""
    return min((u.started for u in psutil.users() if u.name == getpass.getuser()), default=0)


def retired_job_orphans(jobs, active, signed_in, now=None):
    """Background sessions the service has stopped running without anyone closing them: every job
    record in `jobs` (bg_session.job_records) whose session isn't live, whose state isn't one left
    alone (JOB_STATES_LEFT_ALONE), and that the service last touched since JOBS_SINCE and outside the
    settle grace, which a session quiet since before `signed_in` (signed_in_at) skips - minus any a
    resume continued under a new id, which has its own job, and any whose transcript shows an executed
    self-close or is missing (nothing to resume)."""
    now = now or datetime.now(timezone.utc)
    # The retention cleanup can delete a transcript after its verdict was cached, so presence is
    # checked every run, from one listing.
    transcripts = bg_session.transcript_files()
    cached = _load_json(RETIRED_VERDICTS_PATH)
    job_ids = {job["sessionId"] for _, job in jobs}
    verdicts = {sid: v for sid, v in cached.items() if sid in job_ids and isinstance(v, dict)}
    orphans, seen, latest = [], set(), bg_session.session_resolver()
    for _, job in jobs:
        sid = job["sessionId"]
        if (sid in active or sid in seen or sid not in transcripts or latest(sid) != sid
                or job.get("state") in JOB_STATES_LEFT_ALONE):
            continue
        ended = _parse_time(job.get("updatedAt") or job.get("lastTerminalAt") or job.get("createdAt"))
        if ended is None or ended < JOBS_SINCE:
            continue
        if now - ended < JOB_SETTLE_GRACE and os.path.getmtime(transcripts[sid]) >= signed_in:
            continue
        # The transcript can only change when the session runs again, and every run bumps the job's
        # updatedAt - so read it once per updatedAt.
        stamp = job.get("updatedAt")
        verdict = verdicts.get(sid)
        if not (stamp and isinstance(verdict, dict) and verdict.get("updatedAt") == stamp):
            verdict = {"updatedAt": stamp, "resumable": not closed_itself_on_purpose(sid)}
            if stamp:
                verdicts[sid] = verdict
        if not verdict.get("resumable"):
            continue
        seen.add(sid)
        orphans.append({
            "session_id": sid,
            "cwd": job.get("cwd"),
            "started_at": job.get("createdAt"),
            "ended_at": job.get("updatedAt") or ended.isoformat(),
            "waiting": _waiting(job),
        })
    if verdicts != cached:
        _save_json(RETIRED_VERDICTS_PATH, verdicts)
    return orphans


def _last_turn(session_id, transcripts):
    """When the session last took a turn, or None. The transcript's modified time won't do: a respawn
    (keep_alive) writes to the file, a synthetic assistant record included."""
    try:
        lines = _tail_lines(transcripts[session_id], 400)
    except (KeyError, OSError):
        return None
    for line in reversed(lines):
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if (isinstance(record, dict) and record.get("type") in ("user", "assistant") and not record.get("isMeta")
                and (record.get("message") or {}).get("model") != "<synthetic>"):
            return _parse_time(record.get("timestamp"))
    return None


def stranded_waits(jobs, active, orphans, now=None):
    """Paused sessions whose every awaited session is past resuming them, as orphans carrying
    "no_answer_from". An awaited session is followed through its resumes and handoffs, and can still act when any
    session on that path:
      - runs, and took a turn within PAUSE_HOLD. An open one silent that long has most likely forgotten;
      - is one of `orphans`, or a job inside JOB_SETTLE_GRACE that nobody stopped: it is about to be resumed;
      - is on another computer, for PAUSE_HOLD after the wait was recorded, since what it does can't be seen here,
        or while its answer is still to be delivered (resume_requests.answered);
      - is paused on a wait of its own. That one is resumed or woken in turn, so of a chain only the last link
        is woken. Sessions that wait on each other in a loop, with nothing else able to act, are each woken.
    A paused session is left asleep when its job record or transcript is gone (it was removed), or when it
    took a turn after it paused (someone reopened it). The pause and waits of one whose job record is gone are
    dropped once the pause is past PAUSE_HOLD."""
    now = now or datetime.now(timezone.utc)
    transcripts, holders = bg_session.transcript_files(), bg_session.holder_resolver()
    records = {job["sessionId"]: job for _, job in jobs}

    def reopened(sid, paused_at):
        turn = _last_turn(sid, transcripts)
        return turn and paused_at and turn - paused_at > JOB_SETTLE_GRACE

    recorded = bg_session.waiting_sessions()
    for sid, (entry, _) in recorded.items():
        if sid not in records and now - (_parse_time(entry.get("pausedAt")) or now) > bg_session.PAUSE_HOLD:
            bg_session.record_resume(sid)
    waiting = {sid: (entry, waits) for sid, (entry, waits) in recorded.items()
               if sid not in active and sid in records and sid in transcripts
               and not reopened(sid, _parse_time(entry.get("pausedAt")))}

    def by_either_id(ids):
        return {key: sid for sid in ids for key in (sid, sid.split("-", 1)[0])}

    coming_back = {o["session_id"] for o in orphans}
    for sid, job in records.items():
        touched = _parse_time(job.get("updatedAt"))
        if job.get("state") not in JOB_STATES_LEFT_ALONE and touched and now - touched < JOB_SETTLE_GRACE:
            coming_back.add(sid)
    running, coming_back, paused = by_either_id(active), by_either_id(coming_back), by_either_id(waiting)

    def acts(ident):
        if ident in running:
            turn = _last_turn(running[ident], transcripts)
            return turn is None or now - turn < bg_session.PAUSE_HOLD
        return ident in coming_back

    awaits, stuck, answered = {}, set(), resume_requests.answered()
    for sid, (_, waits) in waiting.items():
        path = [ident for wait in waits for ident, _ in holders(wait["on"])]
        awaits[sid] = {paused[ident] for ident in path if ident in paused}
        too_soon = any(now - (_parse_time(wait.get("at")) or now)
                       < (bg_session.PAUSE_HOLD if wait.get("elsewhere") else JOB_SETTLE_GRACE) for wait in waits)
        if not too_soon and sid not in answered and not any(acts(ident) for ident in path):
            stuck.add(sid)

    def in_dead_loop(sid):
        seen, queue = set(), list(awaits[sid])
        while queue:
            other = queue.pop()
            if other not in stuck or not awaits[other]:
                return False
            if other not in seen:
                seen.add(other)
                queue.extend(awaits[other])
        return sid in seen

    return [{"session_id": sid, "cwd": entry.get("cwd"), "started_at": records[sid].get("createdAt"),
             "ended_at": entry.get("pausedAt"),
             "no_answer_from": [wait.get("title") or wait["on"] for wait in waits]}
            for sid, (entry, waits) in waiting.items() if sid in stuck and (not awaits[sid] or in_dead_loop(sid))]


def _load_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_json(path, data):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp_path = path + f".tmp.{os.getpid()}"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp_path, path)
    except OSError:
        pass


def _load_repairs():
    return _load_json(BRIDGE_REPAIRS_PATH)


def _save_repairs(repairs):
    _save_json(BRIDGE_REPAIRS_PATH, repairs)


def keep_alive(jobs, active):
    """Respawn, in place, every live blocked or done background session whose job was last touched at least
    KEEP_ALIVE_AFTER ago, except one a resume continued under a new id. The respawn touches the job, so each
    session comes due again KEEP_ALIVE_AFTER later. One paused on a dialog (`block`) is left alone,
    since the dialog lives in the process a respawn replaces. A session with no bridge id is
    bridgeless_orphans' to respawn."""
    now, latest, due = datetime.now(timezone.utc), bg_session.session_resolver(), []
    for config_dir, job in jobs:
        sid, short = job["sessionId"], job.get("daemonShort") or job["sessionId"].split("-", 1)[0]
        touched = _parse_time(job.get("updatedAt"))
        if (sid in active and latest(sid) == sid and job.get("state") in BRIDGE_REPAIR_STATES
                and not job.get("block") and job.get("bridgeSessionId") and job.get("backend") == "daemon"
                and touched and now - touched >= KEEP_ALIVE_AFTER):
            due.append((short, config_dir))
    with ThreadPoolExecutor(RESPAWNS_AT_ONCE) as pool:
        list(pool.map(lambda args: bg_session.respawn_session(*args), due))


def bridgeless_orphans(jobs, active):
    """Live background sessions whose Remote Control bridge is down - the job record has no
    bridgeSessionId - so claude.ai/code and the phone can't reach them. Only a blocked or done
    session is touched (never a working one; it is rechecked next cycle). Each is repaired in place
    with `claude respawn`: the service restarts the same job (same id and name, saved launch flags)
    and its bridge reconnects. The next cycle finds the bridge id and clears the count; one still
    bridge-less after BRIDGE_REPAIR_ATTEMPTS cycles is stopped and returned as an orphan, which the
    drainer then raises as a resume item (resumed through the launcher). `BRIDGE_REPAIRS_PATH` keeps
    the per-session cycle count."""
    repairs, orphans, touched = _load_repairs(), [], False
    for _, job in jobs:
        sid, short = job["sessionId"], job.get("daemonShort") or job["sessionId"].split("-", 1)[0]
        if (sid not in active or job.get("state") not in BRIDGE_REPAIR_STATES or job.get("bridgeSessionId")
                or job.get("backend") != "daemon"):
            if sid in repairs and (job.get("bridgeSessionId") or sid not in active):
                repairs.pop(sid)
                touched = True
            continue
        failed = repairs.get(sid, 0)
        owner = bg_session.find_job(short)[0] or None
        touched = True
        if failed >= BRIDGE_REPAIR_ATTEMPTS:
            bg_session.stop_session(short, owner)
            repairs.pop(sid, None)
            orphans.append({"session_id": sid, "cwd": job.get("cwd"), "started_at": job.get("createdAt"),
                            "ended_at": job.get("updatedAt"), "waiting": _waiting(job)})
            continue
        bg_session.respawn_session(short, owner)
        repairs[sid] = failed + 1
    if touched:
        _save_repairs(repairs)
    return orphans


def find_confirmed_orphans():
    """Registry entries and retired background jobs whose session isn't currently running, minus
    any that closed themselves on purpose, plus the paused sessions stranded_waits finds. A session is running when `claude agents` lists it as
    live in any account, when a claude.exe command line names it, or when its recorded pid is still
    a claude.exe - any one of those is enough. Returns None when `claude agents` can't be read at
    all: a background session has no process of its own to find, so missing data would
    otherwise resurrect every live one.
    Self-closed entries are pruned from the registry in place (not
    just excluded from the return value) so a later run doesn't re-litigate them - same
    behavior the resume-sessions skill has always documented for this check. Pruning isn't
    wrapped in the retry-on-write-race loop session_registry.py's hook uses: a missed prune
    just means the same (harmless) exclusion happens again next run, never a lost orphan."""
    agents = bg_session.claude_agents()
    if agents is None:
        return None
    active = agent_session_ids(agents) | active_session_ids()
    jobs = list(bg_session.job_records())
    job_ids = {job["sessionId"] for _, job in jobs}
    registry = load_registry()
    orphans = []
    to_prune = []
    for session_id, info in registry.items():
        # A background session with a job record is judged from that record below, which knows
        # whether the service stopped it and when it was retired.
        if session_id in active or session_id in job_ids:
            continue
        if pid_still_claude(info.get("pid")):
            active.add(session_id)
            continue
        if closed_itself_on_purpose(session_id):
            to_prune.append(session_id)
            continue
        orphans.append({
            "session_id": session_id,
            "cwd": info.get("cwd"),
            "started_at": info.get("started_at"),
        })
    if to_prune:
        def prune(registry):
            for sid in to_prune:
                registry.pop(sid, None)
        bg_session.update_record(REGISTRY_PATH, prune)
    keep_alive(jobs, active)
    orphans += retired_job_orphans(jobs, active, signed_in_at()) + bridgeless_orphans(jobs, active)
    # Read again: the respawns above can take minutes, and a session started since would look gone. The first
    # read still counts, since a listing can come back without one account's sessions.
    agents = bg_session.claude_agents() if bg_session.waiting_sessions() else None
    if agents is None:
        return orphans
    active |= agent_session_ids(agents) | active_session_ids()
    return orphans + stranded_waits(list(bg_session.job_records()), active, orphans)


def main():
    try:
        resume_requests.start_delivery()
    except OSError as e:  # the scan goes on, and the next one tries again
        print(f"find-orphans: a resume from another computer could not be delivered: {e}", file=sys.stderr)
    orphans = find_confirmed_orphans()
    if orphans is None:
        sys.exit("`claude agents` could not be read, so which sessions are running is unknown")
    print(json.dumps(orphans))


if __name__ == "__main__":
    main()
