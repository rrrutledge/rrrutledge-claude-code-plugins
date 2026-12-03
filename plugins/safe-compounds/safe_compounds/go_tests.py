"""`go test` and `go vet` on a repo's own code, held to the standard python and node scripts meet.

Both compile the package and, for `test`, run it, so they are approved by where the code sits, as a tracked script is (`is_tracked_in_dev_repo` in `paths.py`), not by reading it.
A call passes when all of these hold:

- The folder it works in (the working directory, or `-C <dir>` as the first option) sits under the session's working directory or `~/Dev`, inside a git work tree.
- That folder's tree holds no `.go` file git doesn't track, so scratch code written moments ago still gets a prompt.
- Every option only picks tests, shapes output, or sets a limit.
  `-exec`, `-toolexec`, `-o`, `-overlay`, `-modfile`, `-C` past the first place, the profile and trace options (they write files), and `-args` all prompt.
- Every package argument is `.` or a `./`-relative pattern with no `..`, so no import path is fetched and no package outside the folder runs.
  A bare `...` prompts, since it matches every package in the module graph.

A module a tracked `go.mod` pulls in through `replace` or a dependency runs too, as a package a tracked script imports does.
Any other `go` form is not judged here and goes on to the AI judge.
"""

import os
import re
import subprocess

from .log import log_debug
from .paths import is_path_within_cwd, local_script_path, path_under
from .scripts import command_words

_GO_BARE_FLAGS = {'-race', '-v', '-short', '-json', '-failfast', '-cover'}
_GO_VALUED_FLAGS = {
    '-run': None, '-skip': None, '-tags': None, '-vet': None,
    '-count': r'\d+', '-parallel': r'\d+', '-p': r'\d+', '-shuffle': r'on|off|\d+',
    '-timeout': r'\d+(\.\d+)?(ns|us|ms|s|m|h)?', '-covermode': r'set|count|atomic',
}
_GO_PACKAGE = re.compile(r'(\.|\./[^\s]*)')


def _go_flag(arg):
    """The option name `arg` carries, in single-dash form, or None for a non-option."""
    if not arg.startswith('-') or arg == '-':
        return None
    return '-' + arg.lstrip('-')


def _stays_in_repo_code(directory):
    """True when `directory` is in a git work tree under the working directory or ~/Dev
    and its tree holds no untracked .go file."""
    path = local_script_path(directory)
    if path is None or not os.path.isdir(path):
        return False
    if not (is_path_within_cwd(path) or path_under(path, os.path.expanduser('~/Dev'))):
        return False
    try:
        inside = subprocess.run(
            ['git', '-C', path, 'rev-parse', '--is-inside-work-tree'],
            capture_output=True, text=True, timeout=10,
        )
        if inside.returncode != 0:
            return False
        untracked = subprocess.run(
            ['git', '-C', path, 'ls-files', '--others', '--', ':(glob)**/*.go'],
            capture_output=True, text=True, timeout=10,
        )
        return untracked.returncode == 0 and not untracked.stdout.strip()
    except Exception as e:
        log_debug(f"go tests check failed for {directory!r}: {type(e).__name__}: {e}")
        return False


def is_go_test_safe(segment):
    """True when `segment` is `go [-C dir] test|vet` in the form the module docstring approves."""
    words = command_words(segment)
    if not words or words[0] != 'go':
        return False
    args = words[1:]
    directory = os.environ.get('CLAUDE_CWD', os.getcwd())
    if args and args[0].startswith('-C'):
        if args[0] == '-C' and len(args) > 1:
            directory, args = args[1], args[2:]
        elif args[0].startswith('-C='):
            directory, args = args[0][3:], args[1:]
        else:
            return False
    if not args or args[0] not in ('test', 'vet'):
        return False
    i = 1
    while i < len(args):
        arg = args[i]
        i += 1
        name = _go_flag(arg)
        if name is None:
            if not _GO_PACKAGE.fullmatch(arg) or '..' in arg.replace('...', ''):
                return False
            continue
        name, has_value, value = name.partition('=')
        if name in _GO_BARE_FLAGS and not has_value:
            continue
        if name not in _GO_VALUED_FLAGS or (not has_value and i >= len(args)):
            return False
        if not has_value:
            value = args[i]
            i += 1
        check = _GO_VALUED_FLAGS[name]
        if check and not re.fullmatch(check, value):
            return False
    return _stays_in_repo_code(directory)
