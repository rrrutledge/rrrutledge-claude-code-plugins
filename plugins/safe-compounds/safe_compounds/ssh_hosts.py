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

- another part of the command may change a file the other computer reads
  (note_feeds), since step 2 sees that computer's disk as it is now
- the AI judged the command, or a script or request in it, unsafe in step 1, since asking again
  could draw a different answer
- the command is a piped script judged from the file here

A `tar` extraction that names no folder (_unpacks_into_home) is BLOCKed wherever
it would otherwise prompt, in each case above too.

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
- what a scheduled task is registered to run, so a `schtasks /run` fails
  (tasks.py)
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

`cat <file> | ssh <host> "python - <args>"` is judged as `python <file> <args>` (perl the same),
the file named by its full path here.

In step 1 this computer's PATH also stands for the other computer's. So step 1
passes one call that prompts when run on this computer: a python in a folder on
PATH, named by a path from the home folder, or in the per-user Python folder,
named by its full path or one from the home folder, is judged as `python` (approve._is_path_program).
An exported PATH is checked against PATH here too (shell.is_checked_export), and
an account's config folder is looked for in the home folder here
(paths.is_home_config_dir).
"""
import functools
import json
import os
import posixpath
import re
import shlex
import subprocess
import sys

from . import ai, scripts, wrappers
from .archives import unpacks_into_current_folder
from .cloud import _program
from .config import get_config
from .log import log_debug
from .paths import PER_USER_PYTHON_FOLDER, is_full_local_path, local_script_path
from .session_mgr import PLUGIN_DIR
from .shell import bash_words, first_word, split_options, split_segments, strip_redirections
from .wrappers import without_wrappers

_NAME = r'[A-Za-z0-9_][A-Za-z0-9_.-]*'
# `[user@]host`
_DESTINATION = f'(?:{_NAME}@)?{_NAME}'


def _pipe_language(program):
    """The record of `program`'s language when its scripts can be piped over ssh, else Python's."""
    return scripts.language_of(program if program in scripts.SSH_PIPE_INTERPRETERS else 'python')


def _pipe_form(program):
    """How to run a script of `program`'s language here on another computer,
    named by each block that asks for it."""
    language = _pipe_language(program)
    return (f'`cat .tmp/<name>.{language["temp_suffix"]} | ssh <options> <host> "{language["commands"][0]} -"`, '
            'as a call of its own')
_CHILD_TIMEOUT = 50
# How ship-plugin's ship.py finds python on another computer (its REMOTE_PYTHON).
_PYTHON_THERE = f'PATH="$HOME/{PER_USER_PYTHON_FOLDER}:$PATH"; "$(command -v python || command -v python3)"'
# In the marketplace checkout, whose path has no version in it; relative, since ssh starts in the home folder.
_ANSWER_THERE = '.claude/plugins/marketplaces/rrrutledge-claude-code-plugins/plugins/safe-compounds/answer.py'

# The files the command's ssh calls are fed, or None when a feed can't be named.
_fed_files = None
# True when the command's one ssh or scp call is all in it that may change a file
# the other computer reads (note_feeds).
_ssh_alone = False


def _unwrapped(words):
    """The words of the program a segment runs, a `timeout` around it dropped."""
    runs = wrappers.unwrap(words) if words[0] == 'timeout' else None
    return runs[0].tokens if runs else words


def _runs(program, words):
    return _program(_unwrapped(words)[0]) == program


def command_parts(command):
    """The text of each pipeline of `command` in order, comments and blank
    parts left out."""
    boundaries = []
    split_segments(command, boundaries=boundaries)
    starts = [0] + [end for _, end, _ in boundaries]
    ends = [start for start, _, _ in boundaries] + [len(command)]
    for start, end in zip(starts, ends):
        part = command[start:end].strip()
        if part and not part.startswith('#'):
            yield part


def _pipelines(command):
    """The pipelines of `command` (command_parts), each a list of the words of
    its segments, redirections and a leading `time` dropped. A segment
    bash_words can't read is None or empty."""
    for part in command_parts(command):
        stages = [bash_words((strip_redirections(s) or '').strip()) for s in split_segments(part)]
        yield [without_wrappers(stages[0], ('time',)), *stages[1:]] if stages else stages


def is_destination(word):
    return re.fullmatch(_DESTINATION, word) is not None


def split_ssh_args(args):
    """([(option, value)], [destination, remote command words...]) of `ssh`'s arguments."""
    # Every ssh option that takes a value, so none is read as the destination.
    return split_options(args, {f'-{letter}' for letter in 'BbcDEeFIiJLlmOoPpQRSWw'}, options_first=True)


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


def _may_connect(words):
    """True when a segment runs ssh or scp, itself or through a wrapper, or
    runs something the wrapper's options hide."""
    runs = wrappers.unwrap(words)
    if runs is False:
        return True
    return any(_program(run[0]) in ('ssh', 'scp') for run in [words, *(run.tokens for run in runs or ())] if run)


def note_feeds(command):
    """Note what feeds the ssh calls in `command`, read as it was written, since
    the hook's rewrite opens groups. A `time` ahead of a pipeline is looked
    past (_pipelines).

    Feeds are named, and an ssh call can count as alone, only when every part of
    the command is a `sleep`, an ssh or scp call, or a read
    (approve._writes_no_file) in plain words, so none changes folder or opens a
    compound construct, which would hide a feed. The exception is a stage that
    ssh's output is piped to, which may be any program that runs no ssh or scp
    (_may_connect). A script in such a stage that opens its own ssh connection
    isn't detected; the hook judges the script like any other segment.

    A feed has a name only when `cat <file>` alone is piped into ssh, or into
    `timeout` running it. Other input leaves the feeds unnamed. So does an scp,
    or a stage after ssh that may write a file (approve.files_written_by), since
    that write may change what a feed sends.

    The same reading tells whether an ssh or scp call is the only part that may
    change a file the other computer reads (_ssh_alone)."""
    from .approve import _writes_no_file, files_written_by
    global _fed_files, _ssh_alone
    _fed_files, _ssh_alone = None, False
    files, after_ssh, ssh_calls, scp_calls = set(), [], 0, 0
    for pipeline in _pipelines(command):
        reading_ssh = False
        for position, words in enumerate(pipeline):
            if not words:
                return
            if _runs('ssh', words):
                ssh_calls += 1
                reading_ssh = True
                if position:
                    source = pipeline[0]
                    named = position == 1 and len(source) == 2 and source[0] == 'cat' and not source[1].startswith('-')
                    files.add(local_script_path(source[1]) if named else None)
            elif reading_ssh:
                if _may_connect(words):
                    return
                after_ssh.append(shlex.join(words))
            elif _runs('scp', words):
                scp_calls += 1
            elif not (words[0] == 'sleep' or _writes_no_file(words)):
                return
    _fed_files = None if scp_calls or None in files or files_written_by(after_ssh) != [] else files
    _ssh_alone = ssh_calls + scp_calls == 1


def is_own(destination):
    hosts = get_config().get('trusted_ssh_hosts')
    return isinstance(hosts, list) and (destination in hosts or destination.rpartition('@')[2] in hosts)


def _normalized(destination):
    user, at, host = destination.rpartition('@')
    return user + at + host.lower().replace('_', '-')


def listed_spelling(destination):
    """How `trusted_ssh_hosts` spells `destination`, when it lists that computer
    only in another spelling, else None. Host names are compared in lower case
    with `_` read as `-`; a user name is compared as written. ssh matches the
    `Host` lines of its config by exact spelling, so another spelling misses the
    settings that reach the computer."""
    hosts = get_config().get('trusted_ssh_hosts')
    if not isinstance(hosts, list) or is_own(destination):
        return None
    user, at, host = destination.rpartition('@')
    for listed in (entry for entry in hosts if isinstance(entry, str)):
        if _normalized(listed) == _normalized(destination):
            return listed
        if _normalized(listed) == _normalized(host):
            return user + at + listed
    return None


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
            program = _program(first_word(command))
            suffix = _pipe_language(program)['temp_suffix']
            scripts.record_block_reason(
                f'BLOCKED: ssh to your own computer is judged like the same command run {where}, and scp like the same '
                f'copy made with cp {where}, and `{command[:200]}` is blocked {where}: {reason} To run code there, including a script the reason above asks you to write, '
                f'put it in a .tmp/<name>.{suffix} file and pipe it in: {_pipe_form(program)}.')
        elif decision != 'allow' and _unpacks_into_home(command):
            host = connection[-1]
            scripts.record_block_reason(
                f'BLOCKED: this `tar` call unpacks into the home folder on {host}, where it can add or overwrite any '
                f'file, and the command doesn\'t show which files. Name the folder, as in `tar -C .tmp -xf -`, or copy with '
                f'`scp -r .tmp/<folder> {host}:.tmp/`, and run the files from where they land under `.tmp/`.')
        if decision != 'allow':
            return False
    return True


def _unpacks_into_home(remote):
    """True when `remote`, which starts in the home folder, unpacks a tar
    archive there: a tar extraction that names no folder, with no `cd` or
    `pushd` ahead of it."""
    for segment in (segment for part in command_parts(remote) for segment in split_segments(part)):
        # Read from the first word, which an argument bash_words can't read doesn't hide.
        if first_word(segment.lstrip('({ ')) in ('cd', 'pushd'):
            return False
        words = without_wrappers(bash_words((strip_redirections(segment) or '').strip()), ('time',))
        if words and unpacks_into_current_folder(_unwrapped(words)):
            return True
    return False


def _home_path(path):
    """`path` on another computer, relative to its home folder where it is
    written under it, so two spellings of one file compare equal."""
    path = path.replace('\\', '/')
    home = os.path.expanduser('~').replace('\\', '/') + '/'
    for prefix in ('~/', '$HOME/', '${HOME}/', home, './'):
        path = path.removeprefix(prefix)
    return path


def find_copied_run_block(command, refused):
    """A message naming the form to use when `command` writes a file on one of
    your own computers, with `tee` or `scp`, and later runs that file there
    with python or perl in an ssh call the hook refuses, else None. `refused` gives the
    segments the hook refuses, and is asked only when a copy is run. A copy and
    a run in two calls aren't matched."""
    from .program_forms import writer_outputs  # late: program_forms imports this module
    copied = set()
    for words in (words for pipeline in _pipelines(command) for words in pipeline if words):
        words = _unwrapped(words)
        if _program(words[0]) == 'scp':
            host, path = words[-1].partition(':')[0], scp_remote_path(words[-1])
            if path is not None:
                # The destination is the file itself, or a folder that takes each source's name.
                names = [os.path.basename(word.rpartition(':')[2].replace('\\', '/')) for word in words[1:-1]]
                copied |= {(host.rpartition('@')[2], _home_path(written))
                           for written in (path, *(posixpath.join(path, name) for name in names))}
        elif _program(words[0]) == 'ssh':
            operands = split_ssh_args(words[1:])[1]
            if len(operands) < 2 or not is_own(operands[0]):
                continue
            host = operands[0].rpartition('@')[2]
            for run in (run for pipeline in _pipelines(' '.join(operands[1:])) for run in pipeline if run):
                run = _unwrapped(run)
                program = _program(run[0])
                if program == 'tee':
                    copied |= {(host, _home_path(word)) for word in writer_outputs('tee', run[1:])[1]}
                elif program in scripts.SSH_PIPE_INTERPRETERS:
                    kind, script = scripts.classify_interpreter_call(shlex.join(run), program)
                    if (kind == 'file' and (host, _home_path(script)) in copied
                            and words in [_unwrapped(found) for segment in refused() or ()
                                          for stages in _pipelines(segment) for found in stages if found]):
                        return (
                            f'BLOCKED: this command writes `{script}` on {host} and runs it there, in a call that was '
                            f'about to prompt the user. Pipe the script in instead, which is judged from '
                            f'the file here: {_pipe_form(program)}. If the script has to be a file there (it imports a file '
                            'beside it, reads `__file__`, or stays installed), copy it in one call and run it in '
                            'the next.')
    return None


def _as_local_calls(remote):
    """The local calls `remote` is judged as: itself, or, when it is an interpreter
    in SSH_PIPE_INTERPRETERS reading its code from a named feed, that interpreter
    run on each fed file. None
    when a fed call reads a variable, whose value the other computer holds."""
    single = len(split_segments(remote)) == 1
    words = bash_words(remote) if single else None
    if not _fed_files or not words or '-' not in words or _program(words[0]) not in scripts.SSH_PIPE_INTERPRETERS:
        return [remote]
    if scripts.classify_interpreter_call(remote, _program(words[0]))[0] != 'stdin':
        return [remote]
    words = bash_words(remote, expand_variables=False)
    if words is None:
        return None
    at = words.index('-')
    return [shlex.join([_interpreter_name(words[0]), *words[1:at], file.replace('\\', '/'), *words[at + 1:]])
            for file in sorted(_fed_files)]


def _interpreter_name(program):
    """The bare name that runs `program` here, when it is a full path to an
    interpreter this computer has too; else `program`, which the hook judges as any
    program given by a path. A relative path stays as written: it starts from
    the home folder there, not from this session's folder."""
    from .enforce import detect_full_path_program
    if not is_full_local_path(program):
        return program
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
