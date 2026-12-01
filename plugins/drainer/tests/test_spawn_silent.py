"""Test for provider_base.spawn_silent: the worker it starts has one hidden console that the console
programs the worker runs share, so none of them opens a window.

Windows only. Run directly:
    python plugins/drainer/tests/test_spawn_silent.py
"""
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.abspath(os.path.join(HERE, "..", "skills", "drainer", "scripts"))

sys.path.insert(0, SCRIPTS)
import provider_base  # noqa: E402

# Stands in for `claude`: starts a console program of its own, and writes whether that program joined
# this process's console and whether that console has a visible window.
CHILD = """
import ctypes, os, subprocess, sys
minimized = subprocess.STARTUPINFO(dwFlags=subprocess.STARTF_USESHOWWINDOW, wShowWindow=7)
pids = "import ctypes; b = (ctypes.c_ulong * 64)(); n = ctypes.windll.kernel32.GetConsoleProcessList(b, 64); print(*b[:n])"
out = subprocess.run([sys.executable, "-c", pids], capture_output=True, text=True, startupinfo=minimized).stdout
window = ctypes.windll.kernel32.GetConsoleWindow()
with open(sys.argv[0] + ".out", "w") as f:
    f.write(f"{str(os.getpid()) in out.split()} {bool(ctypes.windll.user32.IsWindowVisible(window))}")
"""

if os.name != "nt":
    print("skipped: console windows are a Windows behavior")
    sys.exit(0)

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    child = os.path.join(tmp, "child.py")
    with open(child, "w", encoding="utf-8") as f:
        f.write(CHILD)
    real_popen = subprocess.Popen
    spawned = []

    def stand_in(args, **kw):
        subprocess.Popen = real_popen
        spawned.append(real_popen([sys.executable, child], **kw))
        return spawned[0]

    subprocess.Popen = stand_in
    try:
        provider_base.spawn_silent(os.path.join(tmp, "seed.prompt.txt"), None, tmp)
    finally:
        subprocess.Popen = real_popen
    spawned[0].wait(timeout=30)
    result = ""
    if os.path.exists(child + ".out"):
        with open(child + ".out", encoding="utf-8") as f:
            result = f.read()

want = "True False"
if result == want:
    print("  ok   the worker's own console programs share its one hidden console")
    print("\nall checks passed")
else:
    print(f"  FAIL the worker's own console programs share its one hidden console\n"
          f"         got:  {result!r}\n         want: {want!r}")
    sys.exit(1)
