"""Judge a command that runs on another computer by asking the hook installed there.

`ssh_hosts` in the config maps an ssh destination, written as calls write it
(`user@host`), to the command that runs that computer's copy of hook.py, such as
`~/python/python.exe ~/.claude/plugins/marketplaces/<name>/plugins/safe-compounds/hook.py`.
Name hook.py by its path in a marketplace checkout, which stays the same
across plugin updates.
Update the plugin there before listing the computer: a copy older than 2.42.0
approves deletes anywhere under its home folder.

The hook there gets the PreToolUse input a local session would send it, so
trusted locations, git work trees and its own config are read from that
computer's files. It runs in the folder ssh starts in, the remote home folder.
The input has no session_id, so the hook there records and launches nothing.

Listing a destination asserts that its shell is bash, since the command is
judged as bash reads it."""
import functools
import json
import subprocess

from . import scripts
from .config import get_config
from .log import log_debug

# Long enough for a slow connection and the hook's own checks, and short of the
# time Claude Code gives this hook.
_TIMEOUT_SECONDS = 30
_CONNECT_SECONDS = 10


def forget_verdicts():
    _ask.cache_clear()


def approves(options, destination, command):
    """True when the hook on `destination` approves `command`. A block there is
    recorded as this call's block reason. False for an unlisted destination, and whenever
    no verdict comes back.

    `options` is the call's own ssh options as (name, value) pairs, already
    checked by the caller. `-n` is dropped, since the hook there reads its input
    from stdin."""
    hosts = get_config().get('ssh_hosts')
    hook = hosts.get(destination) if isinstance(hosts, dict) else None
    if not hook:
        return False
    # ssh keeps the first value given for a setting, so these two come first.
    argv = ['ssh', '-o', 'BatchMode=yes', '-o', f'ConnectTimeout={_CONNECT_SECONDS}']
    for name, value in options:
        if name != '-n':
            argv += [name] if value is None else [name, value]
    argv += [destination, f'SAFE_COMPOUNDS_NO_LAUNCH=1 {hook}']
    decision, reason = _ask(tuple(argv), command)
    if decision == 'deny':
        scripts.record_block(f'BLOCKED by the hook on {destination}, so apply this there, through ssh: {reason.removeprefix("BLOCKED: ")}')
    return decision == 'allow'


@functools.cache
def _ask(argv, command):
    """(decision, reason) from the hook `argv` runs, or (None, '')."""
    payload = json.dumps({'hook_event_name': 'PreToolUse', 'tool_name': 'Bash',
                          'tool_input': {'command': command}})
    try:
        done = subprocess.run(argv, input=payload, capture_output=True, text=True,
                              encoding='utf-8', errors='replace', timeout=_TIMEOUT_SECONDS)
        if done.returncode != 0:
            log_debug(f'remote: no verdict, exit {done.returncode}: {done.stderr.strip()[-300:]}')
            return None, ''
        if not done.stdout.strip():  # the hook there leaves the call to a prompt
            return None, ''
        output = json.loads(done.stdout)['hookSpecificOutput']
        return output.get('permissionDecision'), output.get('permissionDecisionReason', '')
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError) as e:
        log_debug(f'remote: no verdict: {e!r}'[:300])
        return None, ''
