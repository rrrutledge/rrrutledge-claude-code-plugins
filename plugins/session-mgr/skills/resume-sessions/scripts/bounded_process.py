"""Run a program with a time limit that holds on Windows. Any plugin loads this from session-mgr the way it loads any
sibling plugin's script. Stdlib only.

`subprocess.run(..., timeout=X, capture_output=True)` on Windows has a hang buried in its own stdlib
implementation: when the timeout fires, `subprocess.run` kills the process and then calls
`communicate()` a SECOND time with NO timeout at all, to drain whatever output is left, before
re-raising TimeoutExpired. If the killed child doesn't release its stdout/stderr pipes promptly, that
second call blocks forever - and every caller that passes `timeout=` to `subprocess.run` is exposed to it.

`run_subprocess_bounded` runs the child via `Popen` directly instead, so the post-kill drain gets its own short,
separately-bounded timeout.
"""
import subprocess

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Seconds to wait, after killing a timed-out child, for its stdout/stderr pipes to drain.
DRAIN_TIMEOUT_SECONDS = 10


def run_subprocess_bounded(args, timeout, drain_timeout=DRAIN_TIMEOUT_SECONDS, check=False, **kw):
    """Run `args` bounded end-to-end at `timeout + drain_timeout`, no matter what the child does.

    Kills the whole process tree (`taskkill /F /T`), not just the immediate child, in case the child (or
    a library it uses) spawns its own child process - a lone `proc.kill()` would only terminate the
    immediate process and could leave a grandchild alive, still holding the pipe open and reproducing the
    same hang one level down.

    `input=` (stdin text) is supported like `subprocess.run`. `check=True` raises
    `subprocess.CalledProcessError` on a nonzero exit, mirroring `subprocess.run(check=True)`.

    Never raises `subprocess.TimeoutExpired` itself (a real timeout instead comes back as an ordinary
    failed CompletedProcess) - a caller that needs to tell a
    timeout apart from any other nonzero exit reads the `timed_out` attribute this stamps onto the
    returned CompletedProcess (absent, i.e. falsy via getattr, on the non-timeout path).
    """
    input_data = kw.pop("input", None)
    stdin = subprocess.PIPE if input_data is not None else kw.pop("stdin", None)
    proc = subprocess.Popen(args, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, encoding="utf-8", errors="replace", **kw)
    try:
        stdout, stderr = proc.communicate(input=input_data, timeout=timeout)
        result = subprocess.CompletedProcess(args, proc.returncode, stdout, stderr)
    except subprocess.TimeoutExpired:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                        capture_output=True, creationflags=NO_WINDOW)
        try:
            stdout, stderr = proc.communicate(timeout=drain_timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            stdout, stderr = "", ""
        result = subprocess.CompletedProcess(
            args, 1, stdout=stdout or "",
            stderr=(f"timed out after {timeout}s: {' '.join(str(a) for a in args)}"[:250] + "\n" + (stderr or ""))[:500])
        result.timed_out = True
    if check and result.returncode != 0:
        raise subprocess.CalledProcessError(result.returncode, args, result.stdout, result.stderr)
    return result
