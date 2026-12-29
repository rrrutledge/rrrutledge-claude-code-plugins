"""The drainer's side of the headless worker path: how it finds session-mgr's bg_session launcher, the
diagnostic launch, the `claude agents --json` reads (live_session_ids / worker_counts), and the
dynamic-concurrency dispatch rule (worker_room). The launcher's own command, env, and id parsing are
session-mgr's and tested there.

Run directly:
    python plugins/drainer/tests/test_headless_workers.py
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT = os.path.abspath(os.path.join(HERE, ".."))
PLUGINS = os.path.dirname(PLUGIN_ROOT)
SCRIPTS = os.path.join(PLUGIN_ROOT, "skills", "drainer", "scripts")

sys.path.insert(0, SCRIPTS)  # run-poller and provider_base import their siblings by bare name
import provider_base  # noqa: E402
from load_script import load_poller  # noqa: E402
poller = load_poller()
import sessions  # noqa: E402

failures = []


def check(name, got, want):
    if got == want:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}\n         got:  {got!r}\n         want: {want!r}")
        failures.append(name)


# ------------------------------------------------------------- resolving session-mgr's bg_session
print("\nprovider_base loads session-mgr's bg_session from the dev-repo sibling")
bg = sys.modules.get("bg_session")
want_path = os.path.join(PLUGINS, "session-mgr", "skills", "resume-sessions", "scripts", "bg_session.py")
check("registered as sys.modules['bg_session']", bg is provider_base.bg_session, True)
check("loaded from the session-mgr sibling", os.path.normcase(bg.__file__), os.path.normcase(want_path))
for name in ("spawn_bg", "ensure_session", "write_receipt", "prompt_seed", "session_name", "claude_agents"):
    check(f"provider_base.{name} is bg_session's", getattr(provider_base, name) is getattr(bg, name), True)
check("no module that launches binds a launcher of its own, so both go through provider_base",
      [n for m in (poller.launching, poller.provider_health) for n in ("ensure_session", "spawn_bg") if hasattr(m, n)], [])
check("session_mgr_script finds ensure-session.py",
      os.path.normcase(provider_base.session_mgr_script("ensure-session.py") or ""),
      os.path.normcase(os.path.join(os.path.dirname(want_path), "ensure-session.py")))

print("\nfind_skill_script takes a skill name that differs from the plugin name (installed-cache layout)")
with tempfile.TemporaryDirectory() as tmp:
    plugins = os.path.join(tmp, "plugins")
    start = os.path.join(plugins, "cache", "mkt", "drainer", "1.0.0", "skills", "drainer", "scripts", "x.py")
    for ver in ("1.9.0", "1.10.1"):
        d = os.path.join(plugins, "cache", "mkt", "session-mgr", ver, "skills", "resume-sessions", "scripts")
        os.makedirs(d)
        open(os.path.join(d, "bg_session.py"), "w").close()
    found = provider_base.find_skill_script(start, "session-mgr", os.path.join("scripts", "bg_session.py"),
                                            skill="resume-sessions")
    check("highest installed version wins (1.10.1 over 1.9.0)",
          found and found.split(os.sep)[-5], "1.10.1")
    check("no match when the skill name is left to default to the plugin name",
          provider_base.find_skill_script(start, "session-mgr", os.path.join("scripts", "bg_session.py")), None)


# ---------------------------------------------------------------------------- diagnostic launch
print("\n_spawn_diagnostic launches a background session and writes its receipt")
calls, receipts = [], []
real_spawn, real_receipt, real_agents = bg.spawn_bg, bg.write_receipt, bg.claude_agents
bg.spawn_bg = lambda seed, model, cwd, name, resume=None, scratch_only=False, **_: calls.append((seed, model, cwd, name)) or "d1a90000"
bg.write_receipt = lambda anchor, sid: receipts.append((anchor, sid)) or sid
bg.claude_agents = lambda: []
try:
    with tempfile.TemporaryDirectory() as tmp:
        poller.provider_health._spawn_diagnostic("scan-failure-diagnostic", "drainer: scan; failed", "Diagnose: scan failed",
                                 "BODY", "C:/repo", tmp, "opus")
        prompt_file = receipts[0][0] if receipts else ""
        body = open(prompt_file, encoding="utf-8").read() if os.path.exists(prompt_file) else None
finally:
    bg.spawn_bg, bg.write_receipt, bg.claude_agents = real_spawn, real_receipt, real_agents
check("one launch", len(calls), 1)
if calls:
    seed, model, cwd, name = calls[0]
    check("seed leads with the summary", seed.startswith("Diagnose: scan failed "), True)
    check("seed points at the prompt file", f"'{prompt_file}'" in seed, True)
    check("model passed", model, "opus")
    check("cwd is the repo", cwd, "C:/repo")
    check("name is sanitized", name, "drainer: scan failed")
check("receipt written for the returned id", receipts and receipts[0][1], "d1a90000")
check("prompt file holds the body, then the before-you-start section",
      body and body.startswith("BODY\n") and bg.DUPLICATE_CHECK_HEADING in body, True)


# --------------------------------------------------------- agents-json reads: live_session_ids, worker_counts
AGENTS = [
    {"kind": "background", "id": "aaa", "sessionId": "aaa-1111-2222", "pid": 111, "status": "busy",
     "state": "working"},                                                                  # working -> not waiting
    {"kind": "background", "id": "bbb", "sessionId": "bbb-1111-2222", "pid": 222, "status": "idle",
     "state": "idle", "configDir": "C:/Users/me/.claude-backup"},                         # parked, other account
    {"kind": "background", "id": "ccc", "pid": 333, "status": "idle", "state": "blocked"},  # no guid listed
    {"kind": "interactive", "sessionId": "iii", "pid": 444, "status": "idle"},            # his own idle session
    # a stopped/self-closed worker: registry record survives with no pid and no status - a stale
    # "last known state", not a session still competing for Russell's attention.
    {"kind": "background", "id": "ddd", "sessionId": "ddd-1111-2222", "state": "blocked"},
]

print("\nlive_session_ids holds both the short id and the full guid of each live background session")
check("short ids and guids of aaa/bbb/ccc, not the stopped ddd or the interactive session",
      sessions.live_session_ids(AGENTS), {"aaa", "aaa-1111-2222", "bbb", "bbb-1111-2222", "ccc"})

print("\nlive_session_ids fails safe to None when the scan fails")
check("None when the scan returns None", sessions.live_session_ids(None), None)

print("\nworker_counts: waiting = any LIVE session not busy (bg OR interactive, any account); total = live only")
check("(waiting=3, total=4) - the pid-less ddd counts toward neither", sessions.worker_counts(AGENTS), (3, 4))

print("\nworker_counts fails safe to None")
check("None when the scan fails", sessions.worker_counts(None), None)


# ---------------------------------------------------------------------------- dispatch rule: worker_room
cfg = {"target_reviewable": 5, "max_concurrent": 18}

print("\nworker_room: what is left of target_reviewable, and of max_concurrent")
check("nothing open -> all of both", sessions.worker_room(0, 0, cfg), (5, 18))
check("2 waiting of 4 -> 3 more may wait, 14 more fit", sessions.worker_room(2, 4, cfg), (3, 14))
check("at target, with slots free", sessions.worker_room(5, 8, cfg), (0, 10))
check("over target reads below 0", sessions.worker_room(7, 9, cfg), (-2, 9))
check("at the cap, with nothing waiting", sessions.worker_room(0, 18, cfg), (5, 0))

print("\nworker_room fails closed on an unreadable count")
check("None -> no room (fail closed)", sessions.worker_room(None, None, cfg), (0, 0))

print(f"\n{'FAILED: ' + ', '.join(failures) if failures else 'all checks passed'}")
sys.exit(1 if failures else 0)
