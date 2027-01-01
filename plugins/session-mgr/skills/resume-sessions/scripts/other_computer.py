"""Run a command on another of Russell's computers over SSH. Any plugin loads this from session-mgr the way it loads any
sibling plugin's script. Stdlib only."""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bounded_process import NO_WINDOW, run_subprocess_bounded  # noqa: E402

SSH = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "OpenSSH", "ssh.exe")
# What ssh prints when the server closes the connection before the login, as OpenSSH's does to some of the
# connections past the first ten logging in at once (its MaxStartups setting). Nothing has run there.
TURNED_AWAY = "kex_exchange_identification"
# accept-new trusts a computer on the first connection and refuses one whose key has changed since. ServerAliveInterval
# ends a connection within a minute of the other computer going to sleep.
OPTIONS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "StrictHostKeyChecking=accept-new",
           "-o", "ServerAliveInterval=15"]


def run_there(host, command, input, timeout):
    """Run `command`, a list of arguments, on `host` with the text `input` on its stdin, and return the
    CompletedProcess. A relative path in it is read from the user's home folder, where an SSH login starts whichever
    shell it gets. The command may go on there after a dropped connection or a timeout, so a failure never means
    nothing happened. A connection the server turned away (TURNED_AWAY) is made again each second, until `timeout`
    seconds have passed in all."""
    deadline = time.monotonic() + timeout
    while True:
        res = run_subprocess_bounded(
            [SSH, *OPTIONS, host, " ".join(f'"{part}"' for part in command)],
            timeout=deadline - time.monotonic(), input=input, creationflags=NO_WINDOW)
        if TURNED_AWAY not in (res.stderr or "") or time.monotonic() + 1 >= deadline:
            return res
        time.sleep(1)
