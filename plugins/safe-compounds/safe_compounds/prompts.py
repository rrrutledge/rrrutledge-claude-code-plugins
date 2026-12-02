"""The calls the hook handed to the user, recorded so each one gets investigated.

When the hook defers a call to the normal permission prompt, it records the call
in a file of its own: the tool, its input, the session, the working directory,
why the hook deferred it, and the AI judge's verdict when the judge ruled on the
segment that was refused. It then starts `tools/explain.py launch` on that file
as a background process and exits, so the prompt appears without waiting on the
investigation. That script starts an investigation session when the call's
command shape is new; its docstring says how.

Off until the config names the local checkout of this repo in
`auto_explain_repo`, which is where investigations write their fixes. It is also
off under the test suite (`SAFE_COMPOUNDS_NO_LAUNCH=1`), and for a call from an
investigation session itself, which the ledger names, so an investigation's own
prompts start no further investigations.

Recording never changes the decision: any failure here is logged, and the call
still defers.
"""
import json
import os
import sys
import time

from . import config, journal, session_mgr
from .log import log_debug

QUEUE_DIR = os.path.expanduser('~/.claude/safe-compounds-prompts')
LEDGER_FILE = os.path.expanduser('~/.claude/safe-compounds-explained.jsonl')
_MAX_INPUT_CHARS = 4000
_EXPLAIN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'tools', 'explain.py')

_call = None


def queue_path():
    """The folder holding one JSON file per deferred call, until its launcher has handled it."""
    return os.environ.get('SAFE_COMPOUNDS_PROMPTS', QUEUE_DIR)


def ledger_path():
    return os.environ.get('SAFE_COMPOUNDS_LEDGER', LEDGER_FILE)


def read_lines(path):
    """The JSON lines in `path`, skipping any a concurrent append left torn."""
    entries = []
    try:
        with open(path, encoding='utf-8') as f:
            for line in f:
                try:
                    entries.append(json.loads(line))
                except ValueError:
                    pass
    except OSError:
        pass
    return entries


def set_call(data):
    """Remember the hook's input for this run, so a defer can record it."""
    global _call
    _call = data


def _is_investigation(session_id):
    return bool(session_id) and any(e.get('session_id') == session_id for e in read_lines(ledger_path()))


def record_defer(reason, segment=None):
    """Record the current call with why it deferred (and, for Bash, the segment
    that wasn't trusted), and start the launcher on it."""
    try:
        if _call is None or os.environ.get('SAFE_COMPOUNDS_NO_LAUNCH') == '1':
            return
        if not config.get_config().get('auto_explain_repo'):
            return
        session_id = _call.get('session_id', '')
        if _is_investigation(session_id):
            return
        tool_input = _call.get('tool_input', {})
        if len(json.dumps(tool_input)) > _MAX_INPUT_CHARS:
            tool_input = dict({k: v[:_MAX_INPUT_CHARS] if isinstance(v, str) else v
                               for k, v in tool_input.items()}, truncated=True)
        judge = journal.last()
        if judge and judge.get('command') != (segment or '')[:journal._MAX_COMMAND_CHARS]:
            judge = None
        entry = {
            'time': int(time.time()),
            'session_id': session_id,
            'cwd': _call.get('cwd') or os.environ.get('CLAUDE_CWD', os.getcwd()),
            'tool': _call.get('tool_name', ''),
            'input': tool_input,
            'reason': reason,
            'segment': segment or '',
            'judge': judge,
        }
        launcher = session_mgr.load_module('background_process')
        if launcher is None:
            log_debug('prompts: session-mgr is missing, so no investigation started')
            return
        os.makedirs(queue_path(), exist_ok=True)
        call_file = os.path.join(queue_path(), f'{time.time_ns()}-{os.getpid()}.json')
        with open(call_file, 'w', encoding='utf-8') as f:
            f.write(json.dumps(entry) + '\n')
        launcher.spawn_background([sys.executable, _EXPLAIN, 'launch', call_file])
    except Exception as e:
        log_debug(f'prompts: could not queue the deferred call: {type(e).__name__}: {e}')
