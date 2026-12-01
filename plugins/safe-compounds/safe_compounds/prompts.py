"""The calls the hook handed to the user, queued so each one gets investigated.

When the hook defers a call to the normal permission prompt, it records the call
here: the tool, its input, the session, the working directory, why the hook
deferred it, and the AI judge's verdict when the judge ruled on the segment that
was refused. It then starts `tools/explain.py launch` as a background process
and exits, so the prompt appears without waiting on the investigation. That
script starts one investigation session per new command shape; its docstring
says how.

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

QUEUE_FILE = os.path.expanduser('~/.claude/safe-compounds-prompts.jsonl')
LEDGER_FILE = os.path.expanduser('~/.claude/safe-compounds-explained.jsonl')
_MAX_INPUT_CHARS = 4000
_EXPLAIN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'tools', 'explain.py')

_call = None


def queue_path():
    return os.environ.get('SAFE_COMPOUNDS_PROMPTS', QUEUE_FILE)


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
    """Queue the current call with why it deferred (and, for Bash, the segment
    that wasn't trusted), and start the launcher."""
    try:
        if _call is None or os.environ.get('SAFE_COMPOUNDS_NO_LAUNCH') == '1':
            return
        if not config.get_config().get('auto_explain_repo'):
            return
        session_id = _call.get('session_id', '')
        if _is_investigation(session_id):
            return
        tool_input = _call.get('tool_input', {})
        text = json.dumps(tool_input)
        if len(text) > _MAX_INPUT_CHARS:
            command = tool_input.get('command') if isinstance(tool_input, dict) else None
            tool_input = ({'command': command[:_MAX_INPUT_CHARS], 'truncated': True} if isinstance(command, str)
                          else {'truncated': text[:_MAX_INPUT_CHARS]})
        judge = journal.last()
        if judge and segment is not None and judge.get('command') != segment[:len(judge.get('command', ''))]:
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
        with open(queue_path(), 'a', encoding='utf-8') as f:
            f.write(json.dumps(entry) + '\n')
        launcher = session_mgr.load_module('background_process')
        if launcher is None:
            log_debug('prompts: session-mgr is missing, so no investigation started')
            return
        launcher.spawn_background([sys.executable, _EXPLAIN, 'launch'])
    except Exception as e:
        log_debug(f'prompts: could not queue the deferred call: {type(e).__name__}: {e}')
