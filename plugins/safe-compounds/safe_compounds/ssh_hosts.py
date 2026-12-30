"""`ssh` to the user's own computers, the ones `trusted_ssh_hosts` in the config
names: the remote command gets the decision this hook gives the same command
here, except that a rule may skip a block that rests on what this computer has
installed.

The whole hook runs again on the remote command, as a child process with the
home folder, where ssh starts, as its working folder. An allow approves the ssh
call, a block blocks it with the child's reason, and anything else prompts.

SAFE_COMPOUNDS_REMOTE=1 tells the child that the command runs on another
computer (paths.on_another_computer). The folder rules still read this
computer's disk (the `config.py` docstring says which computers that suits).
Each proof below would read state only the other computer has, so it fails:

- a path being inside the working folder, since ssh starts in the home folder,
  so a bare `node --test` prompts
- a git repository's state, and which processes this session started
- what a file says or whether it is there: a script passes only by the folder it
  sits in, and a new ssh key, an `icacls` lock, a `tofu test` and a sent
  file whose text is judged prompt
- which files a wildcard matches, so no wildcard is written out as its matches
- what the working folder holds, so `python -m` prompts
- a folder holding no repo, so an `rm` that takes folders prompts
- what a variable other than HOME and PWD holds, so a command judged by one
  prompts (paths.unknown_variable)

A `$` reaches the other computer only as this shell keeps it
(program_forms.is_program_form_safe).

`cat <file> | ssh <host> "python - <args>"` is judged as `python <file> <args>`,
the file named by its full path here.

This computer's PATH also stands for the other computer's. So one call passes
there that prompts here: a python named by a full path in a folder on PATH is
judged as `python` (approve._is_python_on_path_elsewhere), and an exported PATH
is checked against PATH here (shell.is_checked_export). An account's config
folder is likewise looked for in the home folder here (paths.is_home_config_dir).
"""
import functools
import json
import os
import shlex
import subprocess
import sys

from . import ai, scripts, wrappers
from .cloud import _program
from .config import get_config
from .paths import local_script_path
from .shell import bash_words, split_segments, strip_redirections

_PYTHONS = ('python', 'python3', 'py')
_CHILD_TIMEOUT = 50

# The files the command's ssh calls are fed, or None when a feed can't be named.
_fed_files = None


def _runs_ssh(words):
    runs = wrappers.unwrap(words) if words[0] == 'timeout' else None
    return _program(runs[0].tokens[0] if runs else words[0]) == 'ssh'


def note_feeds(command):
    """Note what feeds the ssh calls in `command`, read as it was written, since
    the hook's rewrite opens groups. A feed has a name only when `cat <file>`
    alone is piped into ssh, or into `timeout` running it, and every other
    part of the command is a `sleep` or a read (approve._writes_no_file) in
    plain words: neither changes folder nor opens a compound construct, which
    would hide a feed."""
    from .approve import _writes_no_file
    global _fed_files
    _fed_files = None
    boundaries, files = [], set()
    split_segments(command, boundaries=boundaries)
    starts = [0] + [end for _, end, _ in boundaries]
    ends = [start for start, _, _ in boundaries] + [len(command)]
    for start, end in zip(starts, ends):
        if command[start:end].strip().startswith('#') or not command[start:end].strip():
            continue
        pipeline = [bash_words((strip_redirections(s) or '').strip()) for s in split_segments(command[start:end])]
        if not all(words and (words[0] == 'sleep' or _writes_no_file(words) or _runs_ssh(words)) for words in pipeline):
            return
        for position, words in enumerate(pipeline):
            if position and _runs_ssh(words):
                source = pipeline[0]
                if position > 1 or len(source) != 2 or source[0] != 'cat' or source[1].startswith('-'):
                    return
                files.add(local_script_path(source[1]))
    _fed_files = None if None in files else files


def is_own(destination):
    hosts = get_config().get('trusted_ssh_hosts')
    return isinstance(hosts, list) and (destination in hosts or destination.rpartition('@')[2] in hosts)


def is_remote_command_ok(remote):
    """True when the hook would approve `remote`, the command an ssh call sends
    to one of the user's own computers, as a local call. A block is recorded
    for hook.py to deny with."""
    calls = _as_local_calls(remote)
    if calls is None:
        return False
    for command in calls:
        decision, reason = _judge(command)
        if decision == 'deny':
            scripts.record_block_reason(
                f'BLOCKED: ssh to your own computer is judged like the same command run here, and `{command[:200]}` '
                f'is blocked here: {reason} To run code there, including a script the reason above asks you to write, '
                'put it in a .tmp/<name>.py file and pipe it in: '
                '`cat .tmp/<name>.py | ssh <options> <host> "python -"`, as a call of its own.')
        if decision != 'allow':
            return False
    return True


def _as_local_calls(remote):
    """The local calls `remote` is judged as: itself, or, when it is a python
    reading its code from a named feed, that python run on each fed file. None
    when a fed call reads a variable, whose value the other computer holds."""
    single = len(split_segments(remote)) == 1
    words = bash_words(remote) if single else None
    if not _fed_files or not words or '-' not in words or _program(words[0]) not in _PYTHONS:
        return [remote]
    if scripts.classify_interpreter_call(remote, _program(words[0]))[0] != 'stdin':
        return [remote]
    words = bash_words(remote, expand_variables=False)
    if words is None:
        return None
    at = words.index('-')
    return [shlex.join([_python_name(words[0]), *words[1:at], file.replace('\\', '/'), *words[at + 1:]])
            for file in sorted(_fed_files)]


def _python_name(program):
    """The bare name that runs `program` here, when it is a full path to a
    python this computer has too; else `program`, which the hook judges as any
    program given by a path."""
    from .enforce import detect_full_path_program
    found = detect_full_path_program(f'{shlex.quote(program)} --version')
    return found[1] if found else program


@functools.cache
def _judge(command):
    """(decision, reason) from this hook run on `command`, or (None, None)."""
    home = os.path.expanduser('~')
    env = {**os.environ, 'CLAUDE_CWD': home, 'SAFE_COMPOUNDS_REMOTE': '1', 'SAFE_COMPOUNDS_NO_LAUNCH': '1',
           'SAFE_COMPOUNDS_NO_FLAG_LOOKUP': '1'}  # the programs there may have other flags
    if not ai.enabled():
        env['SAFE_COMPOUNDS_DISABLE_AI'] = '1'
    hook = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'hook.py')
    call = {'tool_name': 'Bash', 'tool_input': {'command': command}}
    try:
        result = subprocess.run([sys.executable, hook], input=json.dumps(call), env=env, cwd=home,
                                capture_output=True, text=True, encoding='utf-8', timeout=_CHILD_TIMEOUT)
        output = json.loads(result.stdout)['hookSpecificOutput']
    except (OSError, subprocess.SubprocessError, ValueError, KeyError):
        return None, None
    return output.get('permissionDecision'), output.get('permissionDecisionReason')
