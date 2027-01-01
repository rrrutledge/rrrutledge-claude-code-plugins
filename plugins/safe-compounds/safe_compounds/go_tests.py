"""`go test` and `go vet` on a repo's own code, held to the standard python, node and perl scripts meet.

Both compile the package and, for `test`, run it, so they are approved by where the code sits, as a script in a trusted location is (`is_in_trusted_script_dir` in `paths.py`), not by reading it.
A call passes when all of these hold:

- The folder it works in (the working directory, or `-C <dir>` as the first option) sits inside a git work tree, under the session's working directory or in a trusted location.
- The whole repo holds no build input git doesn't track (Go, cgo and assembly sources, `go.mod`, `go.work`), so scratch code written moments ago does not pass.
  A nested repo or submodule, whose files git doesn't list, and a `go.work` above the repo fail too.
- Every option only picks tests, shapes output, sets a limit, or turns on a build tag or built-in check (`-tags`, `-race`, `-vet`, `-cover`).
  `-exec`, `-toolexec`, `-overlay`, `-modfile`, `-C` past the first place, and `-args` all fail.
  `-o`, `-coverprofile` and `-trace` write a file, so they pass only with /dev/null.
  `-cpuprofile`, `-memprofile`, `-blockprofile` and `-mutexprofile` fail even with /dev/null, since they also leave the test binary in the folder.
- Every package argument is `.` or a `./`-relative pattern with no `..`, so no import path is fetched and no package outside the folder runs.
  A bare `...` fails, since it matches every package in the module graph.

A module a tracked `go.mod` pulls in through `replace` or a dependency runs too, as a package a tracked script imports does.
Any other `go` form is not judged here and goes on to the AI judge.
"""

import os
import re
import subprocess
from pathlib import Path

from .log import log_debug
from .paths import is_in_trusted_location, is_null_device, is_path_within_cwd, local_script_path, on_another_computer
from .scripts import command_words

_GO_BARE_FLAGS = {'-race', '-v', '-short', '-json', '-failfast', '-cover'}
_GO_VALUED_FLAGS = {
    '-run': None, '-skip': None, '-tags': None, '-vet': None,
    '-count': r'\d+', '-parallel': r'\d+', '-p': r'\d+', '-shuffle': r'on|off|\d+',
    '-timeout': r'\d+(\.\d+)?(ns|us|ms|s|m|h)?', '-covermode': r'set|count|atomic',
}
_GO_OUTPUT_FLAGS = {'-o', '-coverprofile', '-trace'}
_GO_PACKAGE = re.compile(r'(\.|\./[^\s]*)')


# What `go test` compiles or reads to decide what to compile.
_GO_BUILD_SUFFIXES = ('.go', '.c', '.cc', '.cpp', '.cxx', '.m', '.h', '.hh', '.hpp', '.hxx',
                      '.s', '.sx', '.f', '.f90', '.swig', '.swigcxx', '.syso')
_GO_BUILD_NAMES = {'go.mod', 'go.work'}


def _git(directory, *args):
    """The stdout of a git command in `directory`; raises when it fails."""
    return subprocess.run(['git', '-C', directory, *args], capture_output=True, text=True,
                          encoding='utf-8', errors='replace', timeout=10, check=True).stdout


def _stays_in_repo_code(directory):
    """True when `directory` is in a git work tree, under the working directory or in a
    trusted location (paths.is_in_trusted_location), and that whole repo holds only build
    inputs git tracks."""
    path = local_script_path(directory)
    if path is None or on_another_computer() or not os.path.isdir(path):
        return False
    if not (is_path_within_cwd(path) or is_in_trusted_location(path)):
        return False
    try:
        root = _git(path, 'rev-parse', '--show-toplevel').strip()
        untracked = _git(root, 'ls-files', '--others', '-z')
        staged = _git(root, 'ls-files', '--stage', '-z')
        # A nested repo is listed as `dir/`, and neither it nor a submodule shows its files.
        for name in filter(None, untracked.split('\0')):
            if (name.endswith('/') or name.lower().endswith(_GO_BUILD_SUFFIXES)
                    or os.path.basename(name) in _GO_BUILD_NAMES):
                return False
        if any(entry.startswith('160000 ') for entry in staged.split('\0')):
            return False
        # A go.work above the repo can add any folder to the build.
        return not any((parent / 'go.work').exists() for parent in Path(root).parents)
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
    if args[:1] == ['-C'] and len(args) > 1:
        directory, args = args[1], args[2:]
    elif args and args[0].startswith('-C='):
        directory, args = args[0][3:], args[1:]
    if not args or args[0] not in ('test', 'vet'):
        return False
    i = 1
    while i < len(args):
        arg = args[i]
        i += 1
        if not arg.startswith('-'):
            if not _GO_PACKAGE.fullmatch(arg) or '..' in arg.replace('...', ''):
                return False
            continue
        name, has_value, value = ('-' + arg.lstrip('-')).partition('=')
        if name in _GO_BARE_FLAGS and not has_value:
            continue
        if name not in _GO_VALUED_FLAGS.keys() | _GO_OUTPUT_FLAGS or (not has_value and i >= len(args)):
            return False
        if not has_value:
            value = args[i]
            i += 1
        if name in _GO_OUTPUT_FLAGS:
            if not is_null_device(value):
                return False
            continue
        check = _GO_VALUED_FLAGS[name]
        if check and not re.fullmatch(check, value):
            return False
    return _stays_in_repo_code(directory)
