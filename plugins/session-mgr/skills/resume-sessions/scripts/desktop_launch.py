"""Run ensure-session.py, or the script --script names, in this Windows computer's signed-in desktop, for a caller
outside it, such as an SSH login.

A process started over SSH runs outside the desktop, where a session's browser can't open, and with
administrator rights when the account has them. An on-demand scheduled task runs in the desktop without
those rights, so `submit` starts the task, and the task's `run` runs the script: by default ensure-session.py,
the same launcher every other session goes through.

The whole launch runs there because the `claude daemon` that owns background sessions is started by
whichever launch finds none running, and passes its own desktop, rights and priority to every session.

Usage:
    python desktop_launch.py install [--cpu-list 6-11]    register the task (once per computer)
    python desktop_launch.py submit -- <ensure-session.py flags>
    python desktop_launch.py submit --script <path> -- <its flags>    run that Python script in place of ensure-session.py
    python desktop_launch.py uninstall

`submit` prints the script's output and exits with its code, or with 4 when the script started and its
outcome never came back. After a 4 or a dropped connection, look for the session's title in `claude agents`
on this computer before trying again.
Relative paths in the flags are read from submit's own folder. The launch runs without $CLAUDE_CODE_SESSION_ID, so
--resume-me fails, and --keep-open and handoff links have no effect. --work, --worker-of and the before-you-start
session list cover this computer alone.

--cpu-list keeps every session, and all it starts, on those logical processors, which leaves the rest to whoever
is using the computer. Give a computer with low-power cores a range of its fast ones: Windows moves programs that
have no window onto the low-power cores, and sessions run very slowly there once those cores are full.
hold_self_back() puts another program's background work on the same processors.

The task's action names this file, so install from a path that survives plugin updates: the marketplace
checkout under ~/.claude/plugins/marketplaces/.
"""
import argparse
import ctypes
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from ctypes import wintypes
from multiprocessing.connection import Client, Listener
from xml.sax.saxutils import escape

import psutil

ENSURE_SESSION = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ensure-session.py")
TASK = "ClaudeDesktopLaunch"
PIPES = "\\\\.\\pipe\\"
PIPE_PREFIX = "claude-desktop-launch-"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MEET_WAIT = 90  # seconds submit and the task's run wait for each other: run starts slowly on a busy computer, and never when nobody is signed in
NOTHING_LAUNCHED, UNKNOWN = 1, 4

# Priority 7 is below-normal CPU with low disk and memory priority, so the programs of whoever is using the
# computer run ahead of sessions.
# Parallel, because a start that arrives while another launch runs would otherwise be dropped.
# LeastPrivilege and InteractiveToken are what put the session in the desktop without administrator rights.
TASK_XML = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Opens a Claude session in the signed-in desktop when desktop_launch.py submit asks.</Description></RegistrationInfo>
  <Principals><Principal id="Author">
    <UserId>{user}</UserId><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel>
  </Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>Parallel</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author"><Exec><Command>{pythonw}</Command><Arguments>"{script}" run{cpu_list}</Arguments></Exec></Actions>
</Task>
"""


def _python(name):
    return os.path.join(os.path.dirname(sys.executable), name)


def _schtasks(*args):
    """None on success, else what schtasks said."""
    res = subprocess.run(["schtasks", *args], capture_output=True, text=True, errors="replace",
                         creationflags=NO_WINDOW)
    return ((res.stderr or res.stdout).strip() or f"exit {res.returncode}") if res.returncode else None


def _daemons():
    """Every running `claude daemon`."""
    return [p for p in psutil.process_iter(["name", "cmdline"])
            if (p.info["name"] or "").lower() == "claude.exe" and (p.info["cmdline"] or [])[1:3] == ["daemon", "run"]]


def _outside_desktop(pid):
    """Whether the process is in Windows session 0, which holds services and SSH logins and never a desktop."""
    session = ctypes.c_ulong()
    return bool(ctypes.windll.kernel32.ProcessIdToSessionId(pid, ctypes.byref(session))) and session.value == 0


def _administrator(pid):
    """Whether the process has administrator rights. One this process may not look into counts as having them."""
    kernel32, advapi32 = ctypes.WinDLL("kernel32"), ctypes.WinDLL("advapi32")
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi32.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                             ctypes.POINTER(wintypes.DWORD)]
    process = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    token, elevated, size = wintypes.HANDLE(), wintypes.DWORD(1), wintypes.DWORD()
    if process and advapi32.OpenProcessToken(process, 8, ctypes.byref(token)):  # TOKEN_QUERY
        advapi32.GetTokenInformation(token, 20, ctypes.byref(elevated), 4, ctypes.byref(size))  # TokenElevation
        kernel32.CloseHandle(token)
    if process:
        kernel32.CloseHandle(process)
    return bool(elevated.value)


def _meet():
    """A connection to a `run` waiting in the desktop, or None after MEET_WAIT. Each `run` serves one caller, so
    a caller that reaches one already taken is dropped before it hears "ready", and tries the next."""
    deadline = time.monotonic() + MEET_WAIT
    while time.monotonic() < deadline:
        for name in os.listdir(PIPES):
            # Client() waits about 20 seconds on a pipe that is already taken, so one that isn't free is passed over.
            if name.startswith(PIPE_PREFIX) and ctypes.windll.kernel32.WaitNamedPipeW(PIPES + name, 1):
                try:
                    conn = Client(PIPES + name, family="AF_PIPE")
                    if conn.recv_bytes() == b"ready":
                        return conn
                except (OSError, EOFError):
                    continue
        time.sleep(0.2)
    return None


def submit(args, script=None):
    """Hand one run of `script`, ensure-session.py when omitted, to the desktop. Returns `(exit code, output)`."""
    if any(_outside_desktop(p.pid) or _administrator(p.pid) for p in _daemons()):
        return NOTHING_LAUNCHED, ("desktop_launch: nothing was launched. A running claude daemon is outside the desktop "
                                  "or has administrator rights, and a new session could join it. "
                                  "`claude daemon stop --any`, run on this computer under that daemon's Claude account, "
                                  "ends it, and its running sessions with it.")
    error = _schtasks("/run", "/tn", TASK)
    conn = None if error else _meet()
    if not conn:
        return NOTHING_LAUNCHED, ("desktop_launch: nothing was launched. "
                                  + (error or "The task never answered: check that someone is signed in, and that the file it runs is still there."))
    with conn:
        try:
            conn.send_bytes(json.dumps({"script": script and os.path.abspath(script), "args": args, "cwd": os.getcwd()}).encode())
            answer = json.loads(conn.recv_bytes())
        except (OSError, EOFError):
            return UNKNOWN, "desktop_launch: the launch started and its outcome never came back."
    return answer["code"], answer["output"]


def run(cpu_list=None):
    """Serve one submit: run its script, on the processors in `cpu_list` when given, and answer it."""
    if cpu_list:
        psutil.Process().cpu_affinity(cpu_list)  # everything the launch starts inherits it
    with Listener(PIPES + PIPE_PREFIX + uuid.uuid4().hex, family="AF_PIPE") as listener:
        give_up = threading.Timer(MEET_WAIT, os._exit, [0])  # accept() has no timeout of its own
        give_up.start()
        conn = listener.accept()
        give_up.cancel()
    with conn:
        try:
            conn.send_bytes(b"ready")
            request = json.loads(conn.recv_bytes())
        except (OSError, EOFError):  # submit ended before asking for anything
            return
        try:
            answer = _launch(request)
        except (OSError, ValueError) as e:  # raised before the script starts
            answer = {"code": NOTHING_LAUNCHED, "output": f"desktop_launch: could not run the script: {e}"}
        try:
            conn.send_bytes(json.dumps(answer).encode())
        except OSError:  # submit ended during the launch; the launched session keeps running
            pass
    hold_back()


def _launch(request):
    res = subprocess.run([_python("python.exe"), request.get("script") or ENSURE_SESSION, *request["args"]], cwd=request["cwd"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         encoding="utf-8", errors="replace", creationflags=NO_WINDOW,
                         env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    return {"code": res.returncode, "output": res.stdout.strip()}


def hold_back():
    """Give every `claude daemon` and the sessions under it this process's own CPU priority, disk priority and
    processors, which are the task's. A daemon started by hand has none of them, and nor would its sessions."""
    me = psutil.Process()
    for daemon in _daemons():
        try:
            family = [daemon, *daemon.children(recursive=True)]
        except psutil.Error:
            continue
        for member in family:
            try:
                member.nice(me.nice())
                member.ionice(me.ionice())
                member.cpu_affinity(me.cpu_affinity())
            except (psutil.Error, OSError):  # it ended, or isn't ours to change
                continue


def hold_self_back():
    """Give this process, and all it starts from here on, below-normal CPU priority and the processors the
    registered task keeps sessions on. With no task, or none named in it, every processor stays open."""
    # Asked before the priority drops, since a below-normal query can wait many seconds on full low-power cores.
    task = subprocess.run(["schtasks", "/query", "/tn", TASK, "/xml"], capture_output=True, text=True, errors="replace",
                          stdin=subprocess.DEVNULL, creationflags=NO_WINDOW).stdout  # the caller's stdin may hold its input
    me = psutil.Process()
    cpu_list = re.search(r"--cpu-list ([\d-]+)", task)
    if cpu_list:
        me.cpu_affinity(_cpu_list(cpu_list[1]))
    me.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)


def _cpu_list(text):
    """`6-11` as [6, 7, 8, 9, 10, 11]."""
    first, _, last = text.partition("-")
    cpus = list(range(int(first), int(last or first) + 1))
    if not cpus or cpus[-1] >= os.cpu_count():
        raise argparse.ArgumentTypeError(f"this computer's processors are 0-{os.cpu_count() - 1}")
    return cpus


def _task_xml(user, cpu_list):
    return TASK_XML.format(user=escape(user), pythonw=escape(_python("pythonw.exe")),
                           script=escape(os.path.abspath(__file__)),
                           cpu_list=f" --cpu-list {cpu_list[0]}-{cpu_list[-1]}" if cpu_list else "")


def install(cpu_list=None):
    user = subprocess.run(["whoami"], capture_output=True, encoding="oem", creationflags=NO_WINDOW).stdout.strip()
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "task.xml")
        with open(path, "w", encoding="utf-16") as f:
            f.write(_task_xml(user, cpu_list))
        return _schtasks("/create", "/tn", TASK, "/xml", path, "/f")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("uninstall")
    for name in ("install", "run"):
        sub.add_parser(name).add_argument("--cpu-list", type=_cpu_list, help="logical processors sessions may use, as 6-11")
    p = sub.add_parser("submit")
    p.add_argument("--script", help="a Python script to run in place of ensure-session.py")
    p.add_argument("args", nargs=argparse.REMAINDER)
    a = ap.parse_args(argv)
    if a.command == "run":
        run(a.cpu_list)
        return 0
    if a.command == "submit":
        code, output = submit(a.args[1:] if a.args[:1] == ["--"] else a.args, a.script)
        print(output)
        return code
    error = install(a.cpu_list) if a.command == "install" else _schtasks("/delete", "/tn", TASK, "/f")
    print(f"desktop_launch: {error}" if error else f"{a.command}ed the {TASK} task.")
    return 1 if error else 0


if __name__ == "__main__":
    if sys.stdout:  # None under pythonw
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
