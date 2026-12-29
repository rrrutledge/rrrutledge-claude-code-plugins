"""The one way a plugin starts a background process: it outlives whatever started it, and neither it
nor the programs it runs open a window.

Any plugin calls spawn_background, loading this module from session-mgr the way it loads any sibling
plugin's script.

On Windows the process gets a hidden console, which the console programs it starts share. A process
with no console (DETACHED_PROCESS) has each of them open a visible window, and Windows ignores
CREATE_NO_WINDOW when DETACHED_PROCESS is set too.

Stdlib only.
"""
import os
import subprocess


def spawn_background(args, cwd=None, env=None):
    """Start `args` in `cwd` and return its Popen, with this process's environment unless `env` is given. Standard streams go to nowhere, so the process
    holds no handle on the caller's pipes."""
    kwargs = {"cwd": cwd, "env": env, "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
              "stderr": subprocess.DEVNULL}
    if os.name != "nt":
        return subprocess.Popen(args, start_new_session=True, **kwargs)
    flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        # Leaving the caller's job object keeps the harness closing that job from taking the process too.
        return subprocess.Popen(args, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **kwargs)
    except OSError:  # the job doesn't permit breakaway
        return subprocess.Popen(args, creationflags=flags, **kwargs)
