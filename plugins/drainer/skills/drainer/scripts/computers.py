"""The other computers named in the config's `computers:` block: ask one to run the drainer and read its
answer, keep what each last answered, measure this computer's load, and keep this computer's plugins current.

A request runs `run-poller.py` there over SSH, through the marketplace checkout's launch-drainer.py, at the
drainer and session-mgr versions running here or newer ones. The request goes in as JSON on stdin and the answer comes back as
the last line starting with ANSWER_MARK. What a request or an answer holds is the caller's.
"""
import contextlib
import ctypes
import json
import os
import sys
from datetime import datetime, timedelta, timezone

from provider_base import _load_session_mgr, bg_session, write_json_atomic

other_computer = _load_session_mgr("other_computer")
ANSWER_MARK = "drainer-answer: "
MARKETPLACE = "rrrutledge-claude-code-plugins"
# Relative, as run_there reads it (session-mgr's other_computer.py).
LAUNCHER = f".claude/plugins/marketplaces/{MARKETPLACE}/plugins/drainer/skills/drainer/scripts/launch-drainer.py"
DRAINER_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
SESSION_MGR_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(bg_session.__file__)), "..", "..", ".."))
PLUGINS_HOME = os.path.join(os.path.expanduser("~"), ".claude", "plugins")
SHIP = os.path.join(PLUGINS_HOME, "marketplaces", MARKETPLACE, "plugins", "ship-plugin", "skills", "ship-plugin", "scripts", "ship.py")
UPDATE_ERRORS = os.path.join(os.path.expanduser("~"), ".claude", "plugin-update-errors.log")  # ship.py writes it
UPDATE_FILE = "plugin-update.json"
UPDATE_EVERY = timedelta(minutes=15)
STATE_DIR = "computers"
READINGS_FILE = "cpu-readings.json"
MEASURED_OVER = timedelta(minutes=3)    # a CPU average covers at least this long, since one moment misleads
READINGS_KEPT = timedelta(minutes=10)   # and at most this long
# A computer that hasn't answered for this long is out of reach: its sessions no longer count as waiting for Russell.
OUT_OF_REACH = timedelta(minutes=30)


def _version(plugin_root):
    with open(os.path.join(plugin_root, ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
        return json.load(f)["version"]


def ask(computer, flags, request=None, timeout=90):
    """The answer (a dict) `computer`, a `computers:` entry, gives to the drainer run with `flags`, or None when
    none came back: it can't be reached, it couldn't run these versions, or the connection dropped. A run that
    started there goes on after a dropped connection, so None never means nothing happened. session-mgr's
    other_computer.py carries the request, within `timeout` seconds in all."""
    if not (computer["host"] and computer["python"] and computer["repo"]):
        print("a computers: entry has no host, python or repo, so it can't be asked.")
        return None
    try:
        remote = [computer["python"], LAUNCHER, "--mode", "poller", "--repo", computer["repo"],
                  "--at-version", f"drainer@{_version(DRAINER_ROOT)}",
                  "--at-version", f"session-mgr@{_version(SESSION_MGR_ROOT)}", *map(str, flags)]
        res = other_computer.run_there(computer["host"], remote, json.dumps(request or {}, default=str), timeout)
    except (OSError, ValueError, KeyError) as e:
        print(f"{computer.get('host')}: could not be asked - {e}")
        return None
    answer = read_answer(res.stdout)
    if answer is None:
        print(f"{computer['host']}: no answer to {flags[0]} - {(res.stderr or res.stdout).strip()[-300:]}")
    return answer


def answer(data):
    """Print `data` as this run's answer."""
    print(ANSWER_MARK + json.dumps(data, default=str), flush=True)


def read_answer(output):
    """The answer in a run's output, or None."""
    for line in reversed((output or "").splitlines()):
        if line.startswith(ANSWER_MARK):
            try:
                data = json.loads(line[len(ANSWER_MARK):])
            except ValueError:
                return None
            return data if isinstance(data, dict) else None
    return None


def read_request(path="-"):
    """The request this run was given: the JSON file at `path`, or stdin for "-"."""
    if path == "-":
        return json.loads(sys.stdin.buffer.read().decode("utf-8") or "{}")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------------------- what each last answered

def _path(runtime_dir, name):
    return os.path.join(runtime_dir, STATE_DIR, f"{name}.json")


def load_all(runtime_dir):
    """`{name: record}` for every computer with a saved record. A record holds `asked`, when its `status` came."""
    try:
        names = [n[:-5] for n in os.listdir(os.path.join(runtime_dir, STATE_DIR)) if n.endswith(".json")]
    except OSError:
        return {}
    records = {}
    for name in names:
        try:
            with open(_path(runtime_dir, name), encoding="utf-8") as f:
                records[name] = json.load(f)
        except (OSError, ValueError):
            continue
    return records


def save(runtime_dir, name, **fields):
    """Set `fields` on the computer's record. Called under the dispatch lock alone."""
    write_json_atomic(_path(runtime_dir, name), {**load_all(runtime_dir).get(name, {}), **fields})


def forget(runtime_dir, name):
    os.remove(_path(runtime_dir, name))


def age(record):
    """How long ago the record's status came."""
    try:
        return datetime.now(timezone.utc) - datetime.fromisoformat(record["asked"])
    except (KeyError, TypeError, ValueError):
        return timedelta.max


def out_of_reach(record):
    return age(record) >= OUT_OF_REACH


# ---------------------------------------------------------------------------- this computer's plugins

def _last_update(runtime_dir):
    """The record of this computer's last update start, or {} when none has started."""
    try:
        with open(os.path.join(runtime_dir, UPDATE_FILE), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def update_mark(runtime_dir):
    """What the other computers are sent so that they update when this one does: when its last update started, and
    when each Claude account's installed plugins last changed, whatever changed them."""
    changed = []
    for config_dir in bg_session.account_config_dirs():
        with contextlib.suppress(OSError):
            changed.append(os.path.getmtime(os.path.expanduser(
                f"{config_dir or bg_session.DEFAULT_CONFIG_DIR}/plugins/installed_plugins.json")))
    return [_last_update(runtime_dir).get("at"), changed]


def update_plugins(runtime_dir, mark=None):
    """Start this computer's plugin update in the background when one is due: on a computer sent another's
    update_mark, when that differs from the one the last start was for, and otherwise when UPDATE_EVERY has passed
    since the last start. Returns what went wrong, starting this one or in the last one, or None when it starts none."""
    last, now = _last_update(runtime_dir), datetime.now(timezone.utc)
    if mark is not None and mark == last.get("mark"):
        return None
    if mark is None and last and now - datetime.fromisoformat(last["at"]) < UPDATE_EVERY:
        return None
    try:
        write_json_atomic(os.path.join(runtime_dir, UPDATE_FILE), {"at": now.isoformat(), "mark": mark})
        # python.exe, since each console program a pythonw process starts opens a window of its own.
        python = os.path.join(os.path.dirname(sys.executable), "python.exe")
        _load_session_mgr("background_process").spawn_background([python, SHIP, "--sync-only"])
    except Exception as e:  # the caller has a request to answer or a pass to run
        return f"it failed to start: {type(e).__name__}: {e}"
    try:
        with open(UPDATE_ERRORS, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


# ---------------------------------------------------------------------------- this computer's load

class _MemoryStatus(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                *((name, ctypes.c_ulonglong) for name in (
                    "ullTotalPhys", "ullAvailPhys", "ullTotalPageFile", "ullAvailPageFile", "ullTotalVirtual",
                    "ullAvailVirtual", "ullAvailExtendedVirtual"))]


def _cpu_times():
    """How much processor time this computer has spent idle, and in all, since it started."""
    idle, kernel, user = ctypes.c_ulonglong(), ctypes.c_ulonglong(), ctypes.c_ulonglong()
    if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
        raise OSError("GetSystemTimes failed")
    return idle.value, kernel.value + user.value  # the kernel time includes the idle time


def _readings(runtime_dir, now):
    """The saved `(when, idle, total)` readings that are recent enough to use, oldest first."""
    try:
        with open(os.path.join(runtime_dir, READINGS_FILE), encoding="utf-8") as f:
            saved = [(datetime.fromisoformat(when), idle, total) for when, idle, total in json.load(f)]
    except (OSError, ValueError, TypeError):
        return []
    return [reading for reading in saved if timedelta(0) <= now - reading[0] < READINGS_KEPT]


def _save_readings(runtime_dir, readings):
    write_json_atomic(os.path.join(runtime_dir, READINGS_FILE),
                      [(when.isoformat(), idle, total) for when, idle, total in readings])


def add_reading(runtime_dir):
    """Save a CPU reading now, for a later load() to average from."""
    now = datetime.now(timezone.utc)
    _save_readings(runtime_dir, [*_readings(runtime_dir, now), (now, *_cpu_times())])


def measure_afresh(runtime_dir):
    """Start this computer's CPU average over from now, so load() has none until MEASURED_OVER has passed."""
    _save_readings(runtime_dir, [(datetime.now(timezone.utc), *_cpu_times())])


def _cpu_average(runtime_dir):
    """This computer's CPU use in percent since the newest reading at least MEASURED_OVER old, or None when
    there is none: nothing was saved lately, or the average started over."""
    now = datetime.now(timezone.utc)
    then = next((r for r in reversed(_readings(runtime_dir, now)) if now - r[0] >= MEASURED_OVER), None)
    if not then:
        return None
    idle, total = _cpu_times()
    if total <= then[2] or idle < then[1]:  # the computer restarted since, which starts its counters over
        return None
    return 100 * (1 - (idle - then[1]) / (total - then[2]))


def load(runtime_dir):
    """This computer's average CPU use (_cpu_average), and its free physical and commit memory in GB. Commit
    memory is what runs out first when sessions reserve more than they touch."""
    memory = _MemoryStatus(dwLength=ctypes.sizeof(_MemoryStatus))
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory)):
        raise OSError("GlobalMemoryStatusEx failed")
    return {"cpu": _cpu_average(runtime_dir), "free_physical_gb": memory.ullAvailPhys / 2**30,
            "free_commit_gb": memory.ullAvailPageFile / 2**30}
