"""find-orphans.py - the confirmed half of crash-recovery detection.

The rule it enforces: a session that closed itself on purpose (session-mgr:close, end-session.py,
an executed `claude stop`) stays closed; a session that ended any other way gets resumed. It finds
those sessions in two places:
  - The live-session registry: entries still listed as open that aren't running.
  - The background service's own job records (bg_session.job_records), for the retired background
    sessions the registry no longer lists. The service retires an idle background session after 8
    hours (sooner when memory is low) and labels its last turn done or blocked; either way its
    process is gone, whether or not `claude agents` still lists it. Only a stopped job (an executed
    `claude stop`) ended cleanly, so every job that isn't live and wasn't stopped is an orphan,
    bounded by JOBS_SINCE. A job labeled done is reported with an excerpt of its transcript, for
    the caller to judge whether it finished or is waiting on Russell; any other label is held back
    by the wake backoff for a session Russell keeps leaving untouched (wake_backoff). A session the
    drainer already re-announced is left alone until Russell types into it. A job whose transcript
    is gone is skipped, since there is nothing to resume or judge. A registry entry that has a job
    record is judged by the job record alone.
It also repairs live blocked or done background sessions whose job record has lost its
bridgeSessionId - see bridgeless_orphans; one still bridge-less after
BRIDGE_REPAIR_ATTEMPTS cycles comes back as an orphan. A bridge can also drop while the job record
keeps its bridgeSessionId, so a live blocked or done session with no turn for STALE_BRIDGE_AFTER is
respawned once for that turn too - see stale_bridge_respawns.
This does NOT run the resume-sessions skill's fallback scan (every session transcript's tail) -
that stays exclusive to the interactive skill, which calls it as a separate step. This script is
deliberately fast enough to run every drainer poll cycle (a few seconds' work, mostly the
`claude agents` listing per account and the psutil process scan).

Run directly, prints JSON to stdout:
    python find-orphans.py
    [{"session_id": "...", "cwd": "...", "started_at": "2026-07-20T13:04:11.123456"}, ...]
A session found through its job record also carries "ended_at", when the service last touched it -
its retirement - and "state", the service's label for its last turn. One labeled done also carries
"name", "request" (the first message it received) and "recent" (its last few messages, each
{"from": "user" | "session", "text"}), what a judge needs to tell finished from waiting.

Shared by two callers:
  - the resume-sessions skill, from its Step 1
  - the drainer's orphan-sessions-adapter.py, via subprocess, resolved to the newest
    installed copy of this plugin (see that adapter's _find_orphans_script())
"""
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone

import psutil

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bg_session  # noqa: E402

REGISTRY_PATH = os.path.expanduser("~/.claude/session-mgr/live-sessions.json")
SESSION_RE = re.compile(r"--(?:resume|session-id)\s+([0-9a-fA-F-]{36})")
SELF_CLOSE_RE = re.compile(
    r"taskkill\s+/PID\s+\S+\s+/T\s+/F|close-session\.py|end-session\.py|claude\s+stop\b")

# The `claude agents` statuses that mean a listed session is over even though it is still listed.
ENDED_STATES = {"stopped", "done"}

# Job states that are never resumed from the job record. "stopped" is an executed `claude stop` - by
# the session closing itself or by Russell - so a deliberate close.
JOB_STATES_LEFT_ALONE = {"stopped"}
# Live background sessions in these states get their Remote Control bridge repaired - by
# bridgeless_orphans when the job record has no bridgeSessionId, by stale_bridge_respawns when the
# bridge is stale; a working one is left for a later cycle. A session still bridge-less after
# BRIDGE_REPAIR_ATTEMPTS cycles of failed repair is raised as an orphan.
BRIDGE_REPAIR_STATES = {"blocked", "done"}
BRIDGE_REPAIR_ATTEMPTS = 2
BRIDGE_REPAIRS_PATH = os.path.expanduser("~/.claude/session-mgr/bridge-repairs.json")
# Russell works every session on Remote Control through the day, so a live blocked or done session left
# this long since its last turn is treated as having a bridge he can't reach, even when its job record
# still holds a bridgeSessionId. It is respawned once per turn; STALE_RESPAWNS_PATH keeps the turn (the job's
# updatedAt) each session was last respawned for.
STALE_BRIDGE_AFTER = timedelta(hours=8)
STALE_RESPAWNS_PATH = os.path.expanduser("~/.claude/session-mgr/stale-respawns.json")
# Job records last touched before this are never resumed. The service's mislabelled retirements
# began losing sessions on 2026-09-28; everything older predates that and is left where it lies, so
# older job records aren't mass-resurrected.
JOBS_SINCE = datetime(2026, 9, 28, tzinfo=timezone.utc)
# A job touched within this window is left for the next run: a session launched or woken just after
# `claude agents` was read isn't listed yet, and a retirement may still be settling.
JOB_SETTLE_GRACE = timedelta(minutes=5)
# Re-waking a session Russell left untouched since its last wake waits this long after it is retired
# again, doubling for every further untouched wake up to WAKE_BACKOFF_CAP. Without it, a session
# nobody answers would be woken, retired after 8 idle hours, and woken again, forever.
WAKE_BACKOFF_BASE = timedelta(hours=12)
WAKE_BACKOFF_CAP = timedelta(days=4)
# The service labels a turn done from the tail of its last message alone, so a session that ended on
# a status line while still waiting on Russell reads done too. A retired job with this label is
# reported with a transcript excerpt for the caller to judge, instead of being woken by rule.
JUDGED_STATES = {"done"}
# How much of the transcript a judged job carries: the first message, and the last RECENT_MESSAGES
# messages, each cut to EXCERPT_CHARS.
RECENT_MESSAGES = 6
EXCERPT_CHARS = 1500
# Per retired job, whether it is free of a self-close (and, for a judged job, its excerpt), keyed by
# the job's updatedAt - so the transcript tails are read once per turn, not on every drainer cycle.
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


def save_registry(registry):
    tmp = REGISTRY_PATH + f".tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(registry, f, indent=2)
    os.replace(tmp, REGISTRY_PATH)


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


def wake_backoff(session_id, wakes, turns=None):
    """How long after its latest retirement `session_id` waits before it is woken again. Zero unless
    an earlier automated wake (bg_session.record_wake) found it and Russell has typed nothing into it
    since: then WAKE_BACKOFF_BASE, doubled for each earlier wake he also left untouched, up to
    WAKE_BACKOFF_CAP. Any message from him resets it to zero. `turns` is the session's human_turns
    when the caller already has it."""
    entry = wakes.get(session_id)
    if not isinstance(entry, dict):
        return timedelta(0)
    if (bg_session.human_turns(session_id) if turns is None else turns) > entry.get("turns", 0):
        return timedelta(0)
    return min(WAKE_BACKOFF_BASE * (2 ** min(int(entry.get("untouched", 0)), 16)), WAKE_BACKOFF_CAP)


# Text Claude Code itself writes into user records (slash-command echoes and output, background-task
# notices, interrupt markers), which no one typed.
INJECTED_PREFIXES = ("<command-", "<local-command-", "<task-notification>", "[Request interrupted")


def _typed_text(record):
    """The text a person or another session typed in a transcript record, or None for anything else
    (a tool result, a meta record, text Claude Code injected, the assistant's own output)."""
    if record.get("type") != "user" or record.get("isMeta"):
        return None
    content = (record.get("message") or {}).get("content")
    if isinstance(content, str):
        texts = [content]
    else:
        texts = [b.get("text", "") for b in content or [] if isinstance(b, dict) and b.get("type") == "text"]
    texts = [t.strip() for t in texts if t.strip() and not t.strip().startswith(INJECTED_PREFIXES)]
    return "\n\n".join(texts) or None


def judge_context(path):
    """`(request, recent)` from the transcript at `path`: the first message the session received, and
    its last RECENT_MESSAGES messages as {"from": "user" | "session", "text"} in order, each cut to
    EXCERPT_CHARS (a message's opening for a typed one, its ending for the session's own, where its
    conclusion sits). A transcript writes each block of an assistant message as its own record, so the
    text blocks sharing a message id are joined."""
    request = ""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for _, line in zip(range(500), f):
                try:
                    request = _typed_text(json.loads(line)) or ""
                except (ValueError, TypeError, AttributeError):
                    continue
                if request:
                    break
        lines = _tail_lines(path, 2000)
    except OSError:
        return request[:EXCERPT_CHARS], []
    recent = []  # [from, text, assistant message id]
    for line in lines:
        try:
            record = json.loads(line)
        except (ValueError, TypeError):
            continue
        if not isinstance(record, dict):
            continue
        typed = _typed_text(record)
        if typed:
            recent.append(["user", typed, None])
            continue
        message = record.get("message") or {}
        if record.get("type") != "assistant" or not isinstance(message.get("content"), list):
            continue
        text = "\n\n".join(b["text"].strip() for b in message["content"]
                           if isinstance(b, dict) and b.get("type") == "text" and (b.get("text") or "").strip())
        if not text:
            continue
        mid = message.get("id")
        if recent and mid and recent[-1][2] == mid:
            recent[-1][1] += "\n\n" + text
        else:
            recent.append(["session", text, mid])
    return request[:EXCERPT_CHARS], [
        {"from": who, "text": text[:EXCERPT_CHARS] if who == "user" else text[-EXCERPT_CHARS:]}
        for who, text, _ in recent[-RECENT_MESSAGES:]]


def retired_job_orphans(jobs, active, now=None):
    """Background sessions the service has stopped running without anyone closing them: every job
    record in `jobs` (bg_session.job_records) whose session isn't live, whose state isn't one left
    alone (JOB_STATES_LEFT_ALONE), and that the service last touched since JOBS_SINCE and outside
    the settle grace - minus any whose transcript shows an executed self-close or is missing
    (nothing to resume or judge), any the drainer re-announced that Russell hasn't typed into
    since, and any outside JUDGED_STATES still inside its wake backoff. A job in JUDGED_STATES
    carries its judge_context instead, for the caller to judge."""
    now = now or datetime.now(timezone.utc)
    wakes, notes = bg_session.load_wakes(), bg_session.load_notes()
    # The retention cleanup can delete a transcript after its verdict was cached, so presence is
    # checked every run, from one listing.
    transcripts = bg_session.transcript_files()
    cached = _load_json(RETIRED_VERDICTS_PATH)
    job_ids = {job["sessionId"] for _, job in jobs}
    # Copies, so an entry filled in below still differs from the cache and gets saved.
    verdicts = {sid: dict(v) for sid, v in cached.items() if sid in job_ids and isinstance(v, dict)}
    orphans, seen = [], set()
    for _, job in jobs:
        sid = job["sessionId"]
        if (sid in active or sid in seen or sid not in transcripts
                or job.get("state") in JOB_STATES_LEFT_ALONE):
            continue
        ended = _parse_time(job.get("updatedAt") or job.get("lastTerminalAt") or job.get("createdAt"))
        if ended is None or ended < JOBS_SINCE or now - ended < JOB_SETTLE_GRACE:
            continue
        judged = job.get("state") in JUDGED_STATES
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
        if judged and "request" not in verdict:
            verdict["request"], verdict["recent"] = judge_context(transcripts[sid])
        if sid in wakes or sid in notes:
            # human_turns reads the whole transcript; like the verdict it only moves with updatedAt.
            if "turns" not in verdict:
                verdict["turns"] = bg_session.human_turns(sid)
            turns = verdict["turns"]
            if sid in notes and turns <= notes[sid].get("turns", 0):
                continue
            if not judged and now - ended < wake_backoff(sid, wakes, turns):
                continue
        seen.add(sid)
        orphan = {
            "session_id": sid,
            "cwd": job.get("cwd"),
            "started_at": job.get("createdAt"),
            "ended_at": job.get("updatedAt") or ended.isoformat(),
            "state": job.get("state"),
        }
        if judged:
            orphan.update(name=job.get("name"), request=verdict["request"], recent=verdict["recent"])
        orphans.append(orphan)
    if verdicts != cached:
        _save_json(RETIRED_VERDICTS_PATH, verdicts)
    return orphans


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


def stale_bridge_respawns(jobs, active, now=None):
    """Respawn, in place, every live blocked or done background session whose job record still
    holds a bridgeSessionId but whose last turn is at least STALE_BRIDGE_AFTER old - once per turn,
    keyed by the job's updatedAt in STALE_RESPAWNS_PATH. A session with no bridge id at all is
    bridgeless_orphans' to repair. Returns the short ids respawned."""
    now = now or datetime.now(timezone.utc)
    done, respawned = _load_json(STALE_RESPAWNS_PATH), []
    kept = {sid: turn for sid, turn in done.items() if sid in active}
    for _, job in jobs:
        sid, short = job["sessionId"], job.get("daemonShort") or job["sessionId"].split("-", 1)[0]
        turn = job.get("updatedAt")
        if (sid not in active or job.get("state") not in BRIDGE_REPAIR_STATES or not job.get("bridgeSessionId")
                or job.get("backend") != "daemon" or kept.get(sid) == turn):
            continue
        ended = _parse_time(turn)
        if ended is None or now - ended < STALE_BRIDGE_AFTER:
            continue
        bg_session.respawn_session(short, bg_session.find_job(short)[0] or None)
        kept[sid] = turn
        respawned.append(short)
    if kept != done:
        _save_json(STALE_RESPAWNS_PATH, kept)
    return respawned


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
            orphans.append({"session_id": sid, "cwd": job.get("cwd"), "started_at": job.get("createdAt")})
            continue
        bg_session.respawn_session(short, owner)
        repairs[sid] = failed + 1
    if touched:
        _save_repairs(repairs)
    return orphans


def find_confirmed_orphans():
    """Registry entries and retired background jobs whose session isn't currently running, minus
    any that closed themselves on purpose. A session is running when `claude agents` lists it as
    live in any account, when a claude.exe command line names it, or when its recorded pid is still
    a claude.exe - any one of those is enough. When `claude agents` can't be read at all, nothing
    is reported: a background session has no process of its own to find, so missing data would
    otherwise resurrect every live one.
    Self-closed entries are pruned from the registry in place (not
    just excluded from the return value) so a later run doesn't re-litigate them - same
    behavior the resume-sessions skill has always documented for this check. Pruning isn't
    wrapped in the retry-on-write-race loop session_registry.py's hook uses: a missed prune
    just means the same (harmless) exclusion happens again next run, never a lost orphan."""
    agents = bg_session.claude_agents()
    if agents is None:
        return []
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
        registry = load_registry()
        for sid in to_prune:
            registry.pop(sid, None)
        save_registry(registry)
    stale_bridge_respawns(jobs, active)
    return orphans + retired_job_orphans(jobs, active) + bridgeless_orphans(jobs, active)


def main():
    print(json.dumps(find_confirmed_orphans()))


if __name__ == "__main__":
    main()
