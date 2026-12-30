"""Tests for desktop_launch.py: each submit launches exactly once and gets the launcher's own output and exit code,
and a submit or a run that ends early leaves nothing to launch later. A stand-in replaces ensure-session.py, and a
`run` process replaces the scheduled task.

Run directly: python plugins/session-mgr/tests/test_desktop_launch.py
"""
import contextlib
import io
import os
import subprocess
import sys
import tempfile
import threading
import time
import ctypes
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.abspath(os.path.join(HERE, "..", "skills", "resume-sessions", "scripts"))
sys.path.insert(0, SCRIPTS)

if os.name != "nt":
    print("skipped: the desktop launch is a Windows behavior")
    sys.exit(0)

import psutil  # noqa: E402

import desktop_launch as dl  # noqa: E402

failures = []


def check(name, got, want):
    if got == want:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}\n         got:  {got!r}\n         want: {want!r}")
        failures.append(name)


STAND_IN = """import os, sys, time
with open(os.path.join(os.path.dirname(__file__), sys.argv[1] + ".launched"), "a") as f:
    f.write("x")
time.sleep(6 if sys.argv[1].startswith("slow") else 0.3)
print("launched \\u00b7", sys.argv[1], "in", os.path.basename(os.getcwd()))
sys.exit(int(sys.argv[2]))
"""
# The task's action, with the stand-in, a pipe name of this test's own, and no change to this computer's live sessions.
RUN = """import sys
sys.path.insert(0, sys.argv[1])
import desktop_launch as dl
dl.ENSURE_SESSION, dl.PIPE_PREFIX, dl.MEET_WAIT = sys.argv[2], sys.argv[3], float(sys.argv[4])
dl.hold_back = lambda: None
dl.run()
"""
runs = []


def start_run(wait=20):
    runs.append(subprocess.Popen([sys.executable, "-c", RUN, SCRIPTS, dl.ENSURE_SESSION, dl.PIPE_PREFIX, str(wait)]))
    return runs[-1]


def _until(condition):
    deadline = time.monotonic() + 20
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.02)


def launches(tmp):
    return {n.split(".")[0]: os.path.getsize(os.path.join(tmp, n)) for n in os.listdir(tmp) if n.endswith(".launched")}


dl._daemons = lambda: []
dl.PIPE_PREFIX = f"claude-desktop-launch-test-{os.getpid()}-"
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    tmp = os.path.realpath(tmp)
    dl.ENSURE_SESSION = os.path.join(tmp, "stand-in.py")
    dl.MEET_WAIT = 20
    with open(dl.ENSURE_SESSION, "w", encoding="utf-8") as f:
        f.write(STAND_IN)
    home = os.getcwd()
    os.chdir(tmp)
    try:
        dl._schtasks = lambda *args: start_run() and None
        print("\na launch")
        check("submit returns the launcher's output and code, run from submit's folder",
              dl.submit(["one", "3"]), (3, f"launched \u00b7 one in {os.path.basename(tmp)}"))

        print("\na named script")
        with open("other.py", "w", encoding="utf-8") as f:
            f.write("import sys; print('other', *sys.argv[1:]); sys.exit(5)")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = dl.main(["submit", "--script", "other.py", "--", "--open", "r.json"])
        check("runs in place of the launcher, with its own flags, output and code",
              (code, out.getvalue().strip()), (5, "other --open r.json"))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = dl.main(["submit", "--", "plain", "0"])
        check("with none named, the launcher runs", (code, launches(tmp).get("plain")), (0, 1))

        print("\nlaunches that overlap")
        names, answers = [f"n{i}" for i in range(8)], {}
        submits = [threading.Thread(target=lambda n=n: answers.__setitem__(n, dl.submit([n, "0"]))) for n in names]
        for t in submits:
            t.start()
        for t in submits:
            t.join()
        check("each submit gets its own answer", {n: (code, out.split()[2]) for n, (code, out) in answers.items()},
              {n: (0, n) for n in names})
        check("each launched once", launches(tmp), {n: 1 for n in ["one", "plain", *names]})

        print("\na launch beside slow ones")
        slow = [threading.Thread(target=dl.submit, args=([f"slow{i}", "0"],)) for i in range(3)]
        for t in slow:
            t.start()
        _until(lambda: sum(n.startswith("slow") for n in launches(tmp)) == 3)
        began = time.monotonic()
        answer = dl.submit(["quick", "0"])[0]
        check("answers without waiting for them", (answer, time.monotonic() - began < 5), (0, True))
        for t in slow:
            t.join()

        print("\na launch that can't happen")
        dl._schtasks = lambda *args: "no such task"
        check("a task that can't start says why", dl.submit(["x", "0"]),
              (1, "desktop_launch: nothing was launched. no such task"))
        dl._schtasks, dl.MEET_WAIT = (lambda *args: None), 1
        check("a task that never answers is nothing launched", dl.submit(["x", "0"])[0], 1)
        started = []
        dl._schtasks = lambda *args: started.append(args)
        dl._daemons = lambda: [psutil.Process()]
        real = dl._outside_desktop, dl._administrator
        for name, outside, administrator in (("outside the desktop", True, False), ("with administrator rights", False, True)):
            dl._outside_desktop, dl._administrator = (lambda pid, v=outside: v), (lambda pid, v=administrator: v)
            check(f"a daemon {name} is refused before anything starts", (dl.submit(["x", "0"])[0], started), (1, []))
        dl._outside_desktop, dl._administrator = real
        check("administrator rights are read from the process", dl._administrator(os.getpid()),
              bool(ctypes.windll.shell32.IsUserAnAdmin()))
        dl._daemons = lambda: []
        dl._schtasks, dl.MEET_WAIT = (lambda *args: start_run() and None), 20
        os.mkdir("gone")
        os.chdir("gone")
        cwd, real_getcwd = os.getcwd(), os.getcwd
        os.chdir(tmp)
        os.rmdir("gone")
        os.getcwd = lambda: cwd
        try:
            check("a launcher that can't start returns a failure code", dl.submit(["x", "0"])[0], 1)
        finally:
            os.getcwd = real_getcwd

        print("\na side that ends early")
        run = start_run()
        conn = dl._meet()
        conn.close()
        check("a submit that ends before asking launches nothing", (run.wait(timeout=20), "x" in launches(tmp)), (0, False))
        check("a run nobody comes to ends by itself", start_run(wait=0.5).wait(timeout=20), 0)

        def kill_run(*args):
            run = start_run()
            threading.Thread(target=lambda: (_until(lambda: "slow" in launches(tmp)), run.kill())).start()

        dl._schtasks = kill_run
        check("a run that dies mid-launch is an unknown outcome", dl.submit(["slow", "0"])[0], dl.UNKNOWN)
    finally:
        os.chdir(home)
        for r in runs:
            r.wait(timeout=20)

print("\nthe task")
task = ET.fromstring(dl._task_xml("PC\\me & co", [0]).split("?>", 1)[1])
values = {el.tag.split("}")[1]: el.text for el in task.iter()}
check("runs in the desktop, without administrator rights, below normal, several at once",
      [values[k] for k in ("LogonType", "RunLevel", "Priority", "MultipleInstancesPolicy")],
      ["InteractiveToken", "LeastPrivilege", "7", "Parallel"])
check("carries the processors sessions may use", values["Arguments"].endswith("run --cpu-list 0-0"), True)
try:
    dl._cpu_list(f"0-{os.cpu_count()}")
    refused = False
except dl.argparse.ArgumentTypeError:
    refused = True
check("refuses processors this computer lacks", refused, True)

print("\nholding sessions back")
SLEEP = ("import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); "
         "print(flush=True); time.sleep(30)")
HOLD = """import sys
sys.path.insert(0, sys.argv[1])
import psutil, desktop_launch as dl
me = psutil.Process()
me.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS); me.ionice(psutil.IOPRIO_LOW); me.cpu_affinity([0])
dl._daemons = lambda: [psutil.Process(int(sys.argv[2]))]
dl.hold_back()
"""
daemon = psutil.Popen([sys.executable, "-c", SLEEP], stdout=subprocess.PIPE)
try:
    daemon.stdout.readline()  # printed once its child is running
    family = [daemon, *daemon.children(recursive=True)]
    subprocess.run([sys.executable, "-c", HOLD, SCRIPTS, str(daemon.pid)], check=True)
    check("a daemon started by hand and its sessions get the task's priority and processors",
          [(p.nice(), p.ionice(), p.cpu_affinity()) for p in family],
          [(psutil.BELOW_NORMAL_PRIORITY_CLASS, psutil.IOPRIO_LOW, [0])] * len(family))
finally:
    for p in family:
        p.kill()

print("\nholding another program back")
HOLD_SELF = """import subprocess, sys
sys.path.insert(0, sys.argv[1])
import desktop_launch as dl
real = subprocess.run
subprocess.run = lambda *args, **kw: subprocess.CompletedProcess(args, 0, stdout=sys.argv[2])
dl.hold_self_back()
real([sys.executable, "-c", "import psutil; me = psutil.Process(); print(int(me.nice()), me.cpu_affinity())"])
"""
everywhere = psutil.Process().cpu_affinity()
for name, registered, cpus in (("the task's processors", dl._task_xml("me", [0]), [0]),
                               ("every processor when the task names none", dl._task_xml("me", None), everywhere),
                               ("every processor when there is no task", "", everywhere)):
    held = subprocess.run([sys.executable, "-c", HOLD_SELF, SCRIPTS, registered], capture_output=True, text=True)
    check(f"what it starts runs below normal, on {name}", held.stdout.strip() or held.stderr,
          f"{int(psutil.BELOW_NORMAL_PRIORITY_CLASS)} {cpus}")

print(f"\n{'FAILED: ' + ', '.join(failures) if failures else 'all checks passed'}")
sys.exit(1 if failures else 0)
