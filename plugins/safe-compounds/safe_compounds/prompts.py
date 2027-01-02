"""The calls that prompted the user, recorded so each one gets investigated.

When the hook defers a call to the normal permission flow, it records the call
in a pending file of its own: the tool, its input, the session, the working
directory, why the hook deferred it, and the AI judge's verdict when the judge
ruled on the segment that was refused. A deferred call may still run with no
prompt, when a settings allow rule or Claude Code's own checks pass it, so
nothing starts yet. When Claude Code is about to show the prompt, it sends the
hook a `PermissionRequest` event for the call, and `on_prompt` moves the
call's pending file into the calls folder and starts `tools/explain.py launch`
on it as a background process, so the prompt appears without waiting on the
investigation. That script starts an investigation session for the call. A
pending file no prompt claims is swept by `launch` after an hour.

Off until the config names the local checkout of this repo in
`auto_explain_repo`, which is where investigations write their fixes. It is also
off under the test suite and a trace (`SAFE_COMPOUNDS_NO_LAUNCH=1`), for a
hook input with no `session_id` (Claude Code sends one with every call, so an
input without it is `hook.py` run by hand on a made-up command), and for a call
from one of safe-compounds' own investigation sessions (`from_own_session`).

Recording never changes the decision: any failure here is logged, and the call
still defers.
"""
import hashlib
import itertools
import json
import os
import re
import sys
import time

from . import config, journal, session_mgr
from .log import log_debug
from .transcript_approval import _text

CALLS_DIR = os.path.expanduser('~/.claude/safe-compounds-prompts')
# Where tools/explain.py writes the brief each investigation session starts from.
BRIEF_DIR = os.path.join('.tmp', 'safe-compounds-investigations')
_MAX_INPUT_CHARS = 4000
_EXPLAIN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'tools', 'explain.py')
# The pointer session-mgr's `prompt_seed` (bg_session.py) seeds a session with, after an optional lead.
_SEED = re.compile(r"Your task instructions are in '([^']+)'")
SEED_LINES = 200

_call = None


def calls_dir():
    """The folder holding one JSON file per call that prompted, until its launcher has handled it."""
    return os.environ.get('SAFE_COMPOUNDS_PROMPTS', CALLS_DIR)


def pending_dir():
    """The folder holding one JSON file per deferred call, until a prompt for it moves it to calls_dir()."""
    return calls_dir().rstrip('/\\') + '-pending'


def call_key(session_id, tool_name, tool_input):
    """The name of a deferred call's pending file: a hash of its session, tool, and untruncated
    input, so the PermissionRequest for the same call computes the same name."""
    raw = json.dumps([session_id, tool_name, tool_input], sort_keys=True)
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()[:32]


def from_own_session(transcript_path):
    """Whether the transcript is one of safe-compounds' own sessions: the text of a user message
    (a tool result has none) among its first SEED_LINES lines is session-mgr's seed pointing at a brief in
    BRIEF_DIR. The seed exists before the session's first call, and stays in the transcript when the
    session is resumed."""
    folder = '/' + BRIEF_DIR.replace(os.sep, '/') + '/'
    try:
        with open(transcript_path, encoding='utf-8', errors='replace') as f:
            for line in itertools.islice(f, SEED_LINES):
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(entry, dict) or entry.get('type') != 'user' or not isinstance(entry.get('message'), dict):
                    continue
                for path in _SEED.findall(_text(entry['message'].get('content'))):
                    if folder in path.replace('\\', '/'):
                        return True
    except (OSError, TypeError):
        pass
    return False


def _session_records():
    records = session_mgr.load_module('session_records')
    if records is None:
        raise RuntimeError("session-mgr's session_records.py, which says where the ledger is, was not found")
    return records


def ledger_path():
    """The investigation ledger this computer writes."""
    return _session_records().own('investigation-ledger')


def read_ledger():
    return [e for path in _session_records().find('investigation-ledger') for e in read_lines(path)]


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


def current_call():
    """The hook input set_call remembered for this run, or {}."""
    return _call or {}


def record_defer(reason, segment=None):
    """Record the current call with why it deferred (and, for Bash, the segment
    that wasn't trusted) as a pending file, for a prompt to launch (on_prompt)."""
    try:
        if not current_call().get('session_id') or os.environ.get('SAFE_COMPOUNDS_NO_LAUNCH') == '1':
            return
        if not config.get_config().get('auto_explain_repo'):
            return
        if from_own_session(_call.get('transcript_path')):
            log_debug("prompts: a call from safe-compounds' own session starts no investigation")
            return
        tool_input = _call.get('tool_input', {})
        key = call_key(_call['session_id'], _call.get('tool_name', ''), tool_input)
        if len(json.dumps(tool_input)) > _MAX_INPUT_CHARS:
            tool_input = dict({k: v[:_MAX_INPUT_CHARS] if isinstance(v, str) else v
                               for k, v in tool_input.items()}, truncated=True)
        judge = journal.last()
        if judge and judge.get('command') != (segment or '')[:journal._MAX_COMMAND_CHARS]:
            judge = None
        entry = {
            'time': int(time.time()),
            'session_id': _call.get('session_id', ''),
            'cwd': _call.get('cwd') or os.environ.get('CLAUDE_CWD', os.getcwd()),
            'tool': _call.get('tool_name', ''),
            'input': tool_input,
            'reason': reason,
            'segment': segment or '',
            'judge': judge,
        }
        os.makedirs(pending_dir(), exist_ok=True)
        with open(os.path.join(pending_dir(), f'{key}.json'), 'w', encoding='utf-8') as f:
            f.write(json.dumps(entry) + '\n')
    except Exception as e:
        log_debug(f'prompts: could not record the deferred call: {type(e).__name__}: {e}')


def on_prompt(data):
    """Claude Code is about to prompt for the call in `data` (a PermissionRequest hook input):
    move its pending file, when record_defer wrote one, into calls_dir() and start the
    launcher on it. Decides nothing, so the prompt shows as usual."""
    try:
        if os.environ.get('SAFE_COMPOUNDS_NO_LAUNCH') == '1':
            return
        pending = os.path.join(pending_dir(), call_key(data.get('session_id'), data.get('tool_name', ''),
                                                       data.get('tool_input', {})) + '.json')
        if not os.path.isfile(pending):
            return
        launcher = session_mgr.load_module('background_process')
        if launcher is None:
            log_debug('prompts: session-mgr is missing, so no investigation started')
            return
        os.makedirs(calls_dir(), exist_ok=True)
        call_file = os.path.join(calls_dir(), f'{time.time_ns()}-{os.getpid()}.json')
        os.replace(pending, call_file)
        launcher.spawn_background([sys.executable, _EXPLAIN, 'launch', call_file])
    except Exception as e:
        log_debug(f'prompts: could not start the investigation for a prompt: {type(e).__name__}: {e}')
