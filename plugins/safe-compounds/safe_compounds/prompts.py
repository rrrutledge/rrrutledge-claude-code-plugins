"""The calls the hook handed to the user, queued so each one gets investigated.

When the hook defers a call to the normal permission prompt, it records the call
here: the tool, its input, the session, the working directory, why the hook
deferred it, and the AI judge's verdict and reason when the judge ran. It then
starts `tools/explain.py launch` as a background process and exits, so the prompt
appears as fast as before. That script starts one investigation session per new
command shape; its docstring says how.

Off until the config names the local checkout of this repo in
`auto_explain_repo`, which is where investigations write their fixes. It is also
off under the test suite (`SAFE_COMPOUNDS_NO_LAUNCH=1`).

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
_MAX_INPUT_CHARS = 4000
_EXPLAIN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'tools', 'explain.py')

_call = None


def queue_path():
    return os.environ.get('SAFE_COMPOUNDS_PROMPTS', QUEUE_FILE)


def set_call(data):
    """Remember the hook's input for this run, so a defer can record it."""
    global _call
    _call = data if isinstance(data, dict) else None


def record_defer(reason, segment=None):
    """Queue the current call with why it deferred (and, for Bash, the segment
    that wasn't trusted), and start the launcher."""
    try:
        if _call is None or os.environ.get('SAFE_COMPOUNDS_NO_LAUNCH') == '1':
            return
        if not config.get_config().get('auto_explain_repo'):
            return
        tool_input = json.dumps(_call.get('tool_input', {}))[:_MAX_INPUT_CHARS]
        entry = {
            'time': int(time.time()),
            'session_id': _call.get('session_id', ''),
            'cwd': _call.get('cwd') or os.environ.get('CLAUDE_CWD', os.getcwd()),
            'tool': _call.get('tool_name', ''),
            'input': tool_input,
            'reason': reason,
            'segment': segment or '',
            'judge': journal.last(),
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
