"""Finds a sibling plugin's scripts, above all session-mgr's, which start this plugin's background work.

safe-compounds works without session-mgr; the work that needs it (an
investigation session for a call that prompted, the rule proposer's background
run and its review sessions) is skipped when it is missing. The repo sibling wins, so a checkout uses
its own copy; otherwise the highest installed version.
"""
import glob
import importlib.util
import os
import re
import subprocess
import sys

from .log import log_debug

PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SCRIPTS = os.path.join("skills", "resume-sessions", "scripts")


def script_path(name):
    """The path of session-mgr's `<name>`, or None when no session-mgr has it."""
    return plugin_file("session-mgr", os.path.join(_SCRIPTS, name))


def plugin_file(plugin, tail):
    """The path of `<tail>` in the sibling plugin `plugin`, or None when no copy has it."""
    root = glob.escape(PLUGIN_DIR)
    found = (glob.glob(os.path.join(root, "..", plugin, tail))
             or glob.glob(os.path.join(root, "..", "..", plugin, "*", tail)))
    if not found:
        return None
    return max(found, key=lambda p: [int(n) for n in re.findall(r"\d+", p[:-len(tail)])])


def load_module(name):
    """session-mgr's `<name>.py` loaded as a module, or None when it is missing."""
    path = script_path(f"{name}.py")
    if path is None:
        return None
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Handed(str):
    """start_session's result when session-mgr handed the brief to a live session
    already on the same work instead of starting one: that session's id."""


def start_session(title, repo, brief, work, note):
    """Start a Sonnet session in `repo` on the `brief` file; return its full session id
    (empty when it can't be read), or None when the launch failed. `work` names
    what the session is for, so session-mgr hands `note` to a running session
    already on that work instead (ensure-session.py --work); then this returns
    that session's id as Handed."""
    title = title[:80]
    script = script_path('ensure-session.py')
    if script is None:
        log_debug(f'session_mgr: session-mgr is missing, so no session started for {title}')
        return None
    args = [sys.executable, script, '--title', title,
            '--cwd', repo, '--prompt-file', brief, '--model', 'sonnet', '--keep-open']
    with open(f'{brief}.note', 'w', encoding='utf-8') as f:
        # Forward slashes, so the relay that sends the note has no backslash to mangle.
        f.write(note.replace('\\', '/'))
    args += ['--work', work, '--note', f'{brief}.note']
    # Without the calling session's id, ensure-session's duplicate check lists that session as a live
    # peer rather than as the parent that handed the work over.
    env = {k: v for k, v in os.environ.items() if k != 'CLAUDE_CODE_SESSION_ID'}
    try:
        result = subprocess.run(args, env=env, capture_output=True, text=True, timeout=300)
        if result.returncode == 2:
            # An installed session-mgr older than --work rejects the flag, so the brief gets a session of its own.
            result = subprocess.run(args[:args.index('--work')], env=env, capture_output=True, text=True,
                                    timeout=300)
    finally:
        if os.path.exists(f'{brief}.note'):
            os.remove(f'{brief}.note')
    if result.returncode not in (0, 3):
        log_debug(f'session_mgr: launch failed for {title}: {(result.stderr or result.stdout)[-300:]}')
        return None
    try:
        with open(f'{brief}.session', encoding='utf-8') as f:
            session = f.read().strip()
    except OSError:
        session = ''
    return Handed(session) if result.returncode == 3 else session
