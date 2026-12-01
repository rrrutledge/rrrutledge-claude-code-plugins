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


def spawn_background(args, **kwargs):
    """Start `args` and return its Popen. Standard streams go to nowhere unless `kwargs` names them,
    so the process holds no handle on the caller's pipes; other keywords go to Popen."""
    for stream in ("stdin", "stdout", "stderr"):
        kwargs.setdefault(stream, subprocess.DEVNULL)
    if os.name != "nt":
        return subprocess.Popen(args, start_new_session=True, **kwargs)
    flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        # Leaving the caller's job object keeps the harness closing that job from taking the process too.
        return subprocess.Popen(args, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **kwargs)
    except OSError:  # the job doesn't permit breakaway
        return subprocess.Popen(args, creationflags=flags, **kwargs)
