"""`ssh` to the user's own computers, the ones `trusted_ssh_hosts` in the config
names: the remote command gets the decision a session running there would get.
The end of an `scp` that sits on one is judged as a `cp` run there
(program_forms._scp_ok). The remote command, or that `cp`, is judged in two
steps, and an allow or a block from either one settles it:

1. Here (_judge). The whole hook runs again on the remote command, as a child
   process with the home folder, where ssh starts, as its working folder.
2. There (_ask), when step 1 would prompt. The hook installed on that computer
   judges the command from its own disk, repos and processes (answer.py), over
   the connection the command would take, with this computer's config.

A call that neither step settles prompts, and so does one whose computer can't
answer: it can't be reached, or its plugin is missing or older than this one.
Step 2 is skipped, so the call prompts, when:

- the ssh or scp call isn't the only part of the command that may change a file
  (note_feeds), since step 2 sees that computer's disk as it is now
- the AI judged the command, or a script or request in it, unsafe in step 1, since asking again
  could draw a different answer
- the command is a piped script judged from the file here

In step 1, a rule may skip a block that rests on what this computer has
installed. SAFE_COMPOUNDS_REMOTE=1 tells the child that the command runs on another
computer (paths.on_another_computer). The folder rules still read this
computer's disk (the `config.py` docstring says which computers that suits).
Each proof below would read state only the other computer has, so it fails
in step 1 and step 2 can make it:

- a git repository's state
- what a file says or whether it is there: a script passes only by the folder it
  sits in, and a new ssh key, an `icacls` lock, a `tofu test` and a sent
  file whose text is judged fail
- which files a wildcard matches, so no wildcard is written out as its matches
- what the working folder holds, so `python -m` fails
- a folder holding no repo, so an `rm` that takes folders fails

These proofs fail in both steps:

- a path being inside the working folder, since ssh starts in the home folder,
  so a bare `node --test` fails
- a process being one this session started
- what a variable other than HOME and PWD holds, so a command judged by one
  fails (paths.unknown_variable)

A `$` reaches the other computer only as this shell keeps it
(program_forms.is_program_form_safe).

`cat <file> | ssh <host> "python - <args>"` is judged as `python <file> <args>`,
the file named by its full path here.

In step 1 this computer's PATH also stands for the other computer's. So step 1
passes one call that prompts when run on this computer: a python named by a full
path in a folder on PATH is judged as `python` (approve._is_path_program_over_ssh).
An exported PATH is checked against PATH here too (shell.is_checked_export), and
an account's config folder is looked for in the home folder here
(paths.is_home_config_dir).
"""
import functools
import json
import os
import re
import shlex
import subprocess
import sys

from . import ai, scripts, wrappers
from .cloud import _program
from .config import get_config
from .log import log_debug
from .paths import local_script_path
from .session_mgr import PLUGIN_DIR
from .shell import bash_words, split_options, split_segments, strip_redirections

_NAME = r'[A-Za-z0-9_][A-Za-z0-9_.-]*'
# `[user@]host`
_DESTINATION = f'(?:{_NAME}@)?{_NAME}'
_PYTHONS = ('python', 'python3', 'py')
_CHILD_TIMEOUT = 50
# How ship-plugin's ship.py finds python on another computer (its REMOTE_PYTHON).
_PYTHON_THERE = 'PATH="$HOME/AppData/Local/Python/bin:$PATH"; "$(command -v python || command -v python3)"'
# In the marketplace checkout, whose path has no version in it; relative, since ssh starts in the home folder.
_ANSWER_THERE = '.claude/plugins/marketplaces/rrrutledge-claude-code-plugins/plugins/safe-compounds/answer.py'

# The files the command's ssh calls are fed, or None when a feed can't be named.
_fed_files = None
# True when the command's one ssh or scp call is all in it that may change a file.
_ssh_alone = False


def _unwrapped(words):
    """The words of the program a segment runs, a `timeout` around it dropped."""
    runs = wrappers.unwrap(words) if words[0] == 'timeout' else None
    return runs[0].tokens if runs else words


def _runs(program, words):
    return _program(_unwrapped(words)[0]) == program


def _pipelines(command):
    """The pipelines of `command` in order, comments and blank parts left out,
    each a list of the words of its segments, redirections dropped. A segment
    bash_words can't read is None or empty."""
    boundaries = []
    split_segments(command, boundaries=boundaries)
    starts = [0] + [end for _, end, _ in boundaries]
    ends = [start for start, _, _ in boundaries] + [len(command)]
    for start, end in zip(starts, ends):
        part = command[start:end].strip()
        if part and not part.startswith('#'):
            yield [bash_words((strip_redirections(s) or '').strip()) for s in split_segments(command[start:end])]


def is_destination(word):
    return re.fullmatch(_DESTINATION, word) is not None


def split_ssh_args(args):
    """([(option, value)], [destination, remote command words...]) of `ssh`'s arguments."""
    return split_options(args, {'-i', '-o', '-p'}, options_first=True)


def scp_remote_path(word):
    """The path that `[user@]host:path` names on one of your own computers,
    relative to the home folder there or absolute as `C:/...`, '' for the home
    folder itself; None for any other word. A path with a leading `/` is None:
    Git Bash reads `/c/x` as `C:/x` and a Windows scp server may not, so the
    path judged could differ from the one written."""
    host, colon, path = word.partition(':')
    if not colon or not is_destination(host) or not is_own(host):
        return None
    path = path.removeprefix('~/')
    ok = re.fullmatch(r'(?:[A-Za-z]:/)?(?!/)[A-Za-z0-9._/-]*', path) and not scripts.has_parent_part(path)
    return path if ok else None


def note_feeds(command):
    """Note what feeds the ssh calls in `command`, read as it was written, since
    the hook's rewrite opens groups. A feed has a name only when `cat <file>`
    alone is piped into ssh, or into `timeout` running it, and every other
    part of the command is a `sleep` or a read (approve._writes_no_file) in
    plain words: neither changes folder nor opens a compound construct, which
    would hide a feed. An scp may rewrite a file fed after it, so no feed has a
    name beside one. The same reading tells whether an ssh or scp call is the
    only part that may change a file on any computer (_ssh_alone)."""
    from .approve import _writes_no_file
    global _fed_files, _ssh_alone
    _fed_files, _ssh_alone = None, False
    files, ssh_calls, scp_calls = set(), 0, 0
    for pipeline in _pipelines(command):
        if not all(words and (words[0] == 'sleep' or _writes_no_file(words) or _runs('ssh', words) or _runs('scp', words))
                   for words in pipeline):
            return
        ssh_calls += sum(_runs('ssh', words) for words in pipeline)
        scp_calls += sum(_runs('scp', words) for words in pipeline)
        for position, words in enumerate(pipeline):
            if position and _runs('ssh', words):
                source = pipeline[0]
                if position > 1 or len(source) != 2 or source[0] != 'cat' or source[1].startswith('-'):
                    return
                files.add(local_script_path(source[1]))
    _fed_files = None if scp_calls or None in files else files
    _ssh_alone = ssh_calls + scp_calls == 1


def is_own(destination):
    hosts = get_config().get('trusted_ssh_hosts')
    return isinstance(hosts, list) and (destination in hosts or destination.rpartition('@')[2] in hosts)


def is_remote_command_ok(remote, connection):
    """True when `remote`, a command run on one of the user's own computers, is
    approved in either step the module docstring gives.
    `connection` holds the ssh options that reach that computer and then its
    host. A block is recorded for hook.py to deny with."""
    calls = _as_local_calls(remote)
    if calls is None:
        return False
    for command in calls:
        (decision, reason), where = _judge(command), 'here'
        if decision in (None, 'ask') and _ssh_alone and calls == [remote]:
            (decision, reason), where = _ask(connection, remote), 'there'
        if decision == 'deny':
            scripts.record_block_reason(
                f'BLOCKED: ssh to your own computer is judged like the same command run {where}, and scp like the same '
                f'copy made with cp {where}, and `{command[:200]}` is blocked {where}: {reason} To run code there, including a script the reason above asks you to write, '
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
    """(decision, reason) from this hook run on `command`, as _read_decision gives them."""
    home = os.path.expanduser('~')
    env = {**os.environ, 'CLAUDE_CWD': home, 'SAFE_COMPOUNDS_REMOTE': '1', 'SAFE_COMPOUNDS_NO_LAUNCH': '1',
           'SAFE_COMPOUNDS_NO_ASK': '1',  # an ssh call inside this one would start there, so step 2 asks about it
           'SAFE_COMPOUNDS_NO_FLAG_LOOKUP': '1'}  # the programs there may have other flags
    if not ai.enabled():
        env['SAFE_COMPOUNDS_DISABLE_AI'] = '1'
    call = {'tool_name': 'Bash', 'tool_input': {'command': command}}
    try:
        result = subprocess.run([sys.executable, os.path.join(PLUGIN_DIR, 'hook.py')], input=json.dumps(call),
                                env=env, cwd=home, capture_output=True, text=True, encoding='utf-8',
                                timeout=_CHILD_TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return None, None
    return _read_decision(result.stdout)


@functools.cache
def _ask(connection, command):
    """(decision, reason) from the hook on the computer `connection` reaches, run
    on `command`, as _read_decision gives them. The answer is kept for the run,
    whatever it is, so judging the call again makes no second connection."""
    from .unknown_flags import _find  # late: unknown_flags imports program_forms
    ssh = _find('ssh')
    if not ssh or os.environ.get('SAFE_COMPOUNDS_NO_ASK') == '1':
        return None, None
    request = {'version': plugin_version(), 'ai': ai.enabled(), 'config': get_config(),
               'call': {'tool_name': 'Bash', 'tool_input': {'command': command}}}
    # ssh keeps the first value it is given for a setting: it never waits on a
    # password, and the call's own ConnectTimeout stands.
    options, host = connection[:-1], connection[-1]
    try:
        result = subprocess.run([ssh, '-o', 'BatchMode=yes', *options, '-o', 'ConnectTimeout=10', host,
                                 f'{_PYTHON_THERE} {_ANSWER_THERE}'], input=json.dumps(request),
                                cwd=os.environ.get('CLAUDE_CWD') or None, capture_output=True, text=True,
                                encoding='utf-8', errors='replace', timeout=_CHILD_TIMEOUT)
    except (OSError, subprocess.SubprocessError) as e:
        log_debug(f'ssh: {host} could not be asked: {type(e).__name__}')
        return None, None
    decision, reason = _read_decision(result.stdout)
    log_debug(f'ssh: {host} answered {decision}: {(reason or result.stderr).strip()[-200:]}')
    return decision, reason


def _read_decision(output):
    """(decision, reason) from what a hook run printed, or (None, None) when it
    printed no decision. The decision is 'unsafe' for a prompt that follows an
    unsafe verdict from the AI. The answer is the last line, since a login shell
    may print something first."""
    try:
        answer = json.loads(output.strip().splitlines()[-1])['hookSpecificOutput']
        decision = answer.get('permissionDecision') or ('unsafe' if answer.get('additionalContext') else None)
        return decision, answer.get('permissionDecisionReason')
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        return None, None


def plugin_version():
    with open(os.path.join(PLUGIN_DIR, '.claude-plugin', 'plugin.json'), encoding='utf-8') as f:
        return [int(part) for part in json.load(f)['version'].split('.')]
