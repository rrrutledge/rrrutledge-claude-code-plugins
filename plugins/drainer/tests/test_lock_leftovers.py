"""Tests for the feed cycle's sweep of leftover sign-in lock files (run-poller.py sweep_lock_leftovers).

The config dirs are fakes under a temp home, so no real account's files are touched.

Run directly:
    python plugins/drainer/tests/test_lock_leftovers.py
"""
import importlib.util
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "skills", "drainer", "scripts")
spec = importlib.util.spec_from_file_location("run_poller", os.path.join(SCRIPTS, "run-poller.py"))
rp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rp)

failures = []


def check(name, got, want):
    if got == want:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}\n         got:  {got!r}\n         want: {want!r}")
        failures.append(name)


OLD, RECENT = rp.LOCK_LEFTOVER_MAX_AGE + 60, rp.LOCK_LEFTOVER_MAX_AGE - 60
home = tempfile.mkdtemp(prefix="lock-leftovers-")


def put(account, name, age):
    path = os.path.join(home, account, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("{}")
    os.utime(path, (time.time() - age,) * 2)
    return path


print("\nsweep: old leftovers go from every account; everything else stays")
gone = [put(".claude", ".oauth_refresh.lock.owner.tmp.0e45a9ca", OLD),
        put(".claude-backup", ".oauth_refresh.lock.owner.tmp.28c850d9", OLD),
        put(".claude-background", ".oauth_refresh.lock.owner.tmp.98c015c8", OLD)]
kept = [put(".claude", ".oauth_refresh.lock.owner.tmp.da534444", RECENT),
        put(".claude", ".oauth_refresh.lock", OLD),
        put(".claude", ".oauth_refresh.lock.owner", OLD),
        put(".claude", ".credentials.json", OLD),
        put("other", ".oauth_refresh.lock.owner.tmp.11111111", OLD)]
rp.sweep_lock_leftovers(home)
check("old leftovers are gone", [p for p in gone if os.path.exists(p)], [])
check("the rest are still there", [p for p in kept if not os.path.exists(p)], [])

print("\nsweep: one file that can't be removed doesn't stop the others")
stuck = put(".claude", ".oauth_refresh.lock.owner.tmp.aaaaaaaa", OLD)
free = put(".claude", ".oauth_refresh.lock.owner.tmp.bbbbbbbb", OLD)
real_remove = os.remove


def remove(path):
    if path == stuck:
        raise PermissionError("in use")
    real_remove(path)


os.remove = remove
try:
    rp.sweep_lock_leftovers(home)
finally:
    os.remove = real_remove
check("the removable one is gone, with the stuck one left", (os.path.exists(free), os.path.exists(stuck)), (False, True))

print("\nmain: a feed cycle sweeps before anything else; a dry run and an on-demand drain don't")


class Stop(Exception):
    pass


def stop(_repo):
    raise Stop


swept = []
rp.sweep_lock_leftovers = lambda: swept.append(1)
rp.ensure_main_worktree = stop
saved_argv = sys.argv
for mode, want in ((["--feed"], 1), (["--once"], 1), (["--dry-run"], 0), (["--channel=D123"], 0)):
    swept.clear()
    sys.argv = ["run-poller.py", "--repo", home, *mode]
    try:
        rp.main()
    except Stop:
        pass
    check(f"{mode[0]} sweeps {want} time(s)", len(swept), want)
sys.argv = saved_argv

if failures:
    print(f"\n{len(failures)} check(s) FAILED")
    sys.exit(1)
print("\nall checks passed")
