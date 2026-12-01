"""Test for background_process.spawn_background: the process outlives its parent, and it and the
console programs it runs share one console that has no visible window.

Run directly: python plugins/session-mgr/tests/test_background_process.py
"""
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.abspath(os.path.join(HERE, "..", "skills", "resume-sessions", "scripts"))

# Waits for its parent to exit, starts a console program of its own, and writes whether that program
# joined this process's console and whether that console has a visible window.
CHILD = """
import ctypes, os, subprocess, sys, time
time.sleep(1)
minimized = subprocess.STARTUPINFO(dwFlags=subprocess.STARTF_USESHOWWINDOW, wShowWindow=7)
pids = "import ctypes; b = (ctypes.c_ulong * 64)(); n = ctypes.windll.kernel32.GetConsoleProcessList(b, 64); print(*b[:n])"
out = subprocess.run([sys.executable, "-c", pids], capture_output=True, text=True, startupinfo=minimized).stdout
window = ctypes.windll.kernel32.GetConsoleWindow()
with open(sys.argv[1], "w") as f:
    f.write(f"{str(os.getpid()) in out.split()} {bool(ctypes.windll.user32.IsWindowVisible(window))}")
"""

PARENT = ("import sys; sys.path.insert(0, sys.argv[1]); from background_process import spawn_background; "
          "spawn_background([sys.executable, sys.argv[2], sys.argv[3]])")

if os.name != "nt":
    print("skipped: console windows are a Windows behavior")
    sys.exit(0)

failures = []


def check(name, got, want):
    if got == want:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}\n         got:  {got!r}\n         want: {want!r}")
        failures.append(name)


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    child = os.path.join(tmp, "child.py")
    marker = os.path.join(tmp, "marker.txt")
    with open(child, "w", encoding="utf-8") as f:
        f.write(CHILD)
    subprocess.run([sys.executable, "-c", PARENT, SCRIPTS, child, marker], check=True, timeout=10)
    check("the parent exits before the process finishes", os.path.exists(marker), False)
    result = ""
    deadline = time.time() + 15
    while not result and time.time() < deadline:
        time.sleep(0.2)
        if os.path.exists(marker):
            with open(marker, encoding="utf-8") as f:
                result = f.read()
    check("its console programs share its one hidden console", result, "True False")

print(f"\n{'FAILED: ' + ', '.join(failures) if failures else 'all checks passed'}")
sys.exit(1 if failures else 0)
