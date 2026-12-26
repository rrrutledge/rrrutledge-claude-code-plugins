"""The nonexistent-flag block for git, asked of the installed git itself."""
import os
import re
import shutil

import pytest

from safe_compounds import engine, unknown_flags
from safe_compounds.shell import split_segments

pytestmark = pytest.mark.skipif(not shutil.which('git'), reason='git is not installed')


@pytest.fixture(autouse=True)
def real_lookup(monkeypatch):
    monkeypatch.delenv('SAFE_COMPOUNDS_NO_FLAG_LOOKUP', raising=False)


def block(command):
    return unknown_flags.find_unknown_flag_block(split_segments(command))


@pytest.mark.parametrize('command, flag', [
    ('git show HEAD:notes.md -o .tmp/notes.md', '-o'),
    ('git -C ../other show origin/main:notes.md -o .tmp/notes.md 2>/dev/null', '-o'),
    ('git --no-pager show --stat HEAD --nosuchflag', '--nosuchflag'),
    ('git log --oneline -5 --nosuchflag=3', '--nosuchflag'),
    ('git log -o x', '-o'),
    ('git diff HEAD -o out.txt', '-o'),
    ('git status --short --nosuchflag', '--nosuchflag'),
    ('git commit -m "a message" --nosuchflag', '--nosuchflag'),
    ('git commit -aQ -m x', '-Q'),
    ('git -C ../other branch -a --sort=-committerdate --format="%(refname:short)" --count=8', '--count'),
    ('git tag --nosuchflag', '--nosuchflag'),
    ('git remote -v --nosuchflag', '--nosuchflag'),
    ('git remote add --nosuchflag origin url', '--nosuchflag'),
    ('git stash push --nosuchflag', '--nosuchflag'),
])
def test_blocks_a_flag_git_lacks(command, flag):
    reason = block(command)
    assert reason and f'no `{flag}` flag' in reason and '-h`' in reason


@pytest.mark.parametrize('command', [
    'git show --stat --format=%H HEAD',
    'git show --pretty="format:%h %s" -s HEAD',
    'git log --oneline -n 5 -- --nosuchflag',
    'git log -n5 -S"a=b" -G -x --grep --nosuchflag --author=me',
    'git log --end-of-options --nosuchflag',
    'git log --no-walk=unsorted --output=/etc/x HEAD',
    'git show --no-walk=sorted HEAD',
    'git diff --stat --cached -U3 -M50% --output=out.txt',
    'git status -sb --porcelain=v2 -uno',
    'git commit -am "-x is broken"',
    'git commit -m "--nosuchflag" --amend --no-edit',
    'git commit -F message.txt',
    'git show --help',
    'git log -h',
    'git rev-parse --nosuchflag',
    'git stash list --oneline',
    'git reflog -p -1',
    'git reflog --all --date=iso -1',
    'git config --global --list --show-origin',
    'git stash -k -m x',
    'git stash -u',
    'git config --get user.name',
    'git config --global --unset-all user.name',
    'git config core.compression -1',
    'git config set core.compression -1',
    'git config --type int core.compression -1',
    'git archive -oout.tar HEAD',
    'git worktree list --porcelain',
    'git stash -m list',
    'git remote -v show origin',
    'git branch -a --sort=-committerdate --format="%(refname:short)"',
    'git --nosuchflag log',
])
def test_leaves_other_git_calls_alone(command):
    assert block(command) is None


# Flags the spec lists for a subcommand through a set it shares with others, and
# git rejects for this one.
_SHARED_ONLY = {
    'pull': {'--atomic', '--negotiate-only', '--porcelain', '--prefetch', '-e'},
    'shortlog': {'--single-worktree', '--stdin'},
}


def _spec_flags(subcommand):
    """Each flag the git spec lists for `subcommand`, written with a value when
    it requires one. A subcommand in a nested family is left out, since the
    family shares its option lists, except `reflog show`, whose `-h` lists no flags."""
    spec = engine.load('git')
    entry = spec['subcommands'].get(subcommand)
    if subcommand == 'reflog show':
        entry = spec['subcommands']['reflog']['subcommands']['show']
    elif entry is None or entry.get('subcommands'):
        return
    options = engine._Table(spec, entry).options
    for name, option in options.items():
        if not re.fullmatch(r'--?[A-Za-z0-9][\w-]*', name) or name in _SHARED_ONLY.get(subcommand, ()):
            continue
        if option.get('value') == 'required':
            yield f'{name}=1' if name.startswith('--') else f'{name}1'
        else:
            yield name


def _help_flags(subcommand):
    """Each flag in the option table of `git <subcommand> -h`, for one the spec
    takes whole. The usage lines above the table also name flags of nested
    subcommands, so only lines that start with a flag are read."""
    text = unknown_flags._ask('git', [*subcommand.split(), '-h'])
    for line in re.findall(r'^ {4}(-.*?)(?:  |$)', text, re.M):
        for name in re.findall(r'(?<![\w-])(--(?:\[no-\])?[A-Za-z][\w-]*|-[A-Za-z])(?![\w-])', line):
            yield from {name.replace('[no-]', ''), name.replace('[no-]', 'no-')}


# Subcommands for which `_spec_flags` and `_help_flags` yield nothing, so only
# a made-up flag is asked.
_NO_FLAGS = {
    'bisect', 'config', 'reflog', 'reflog exists', 'reflog list', 'reflog write', 'remote remove',
    'sparse-checkout', 'sparse-checkout disable', 'stash', 'stash branch', 'stash clear', 'stash import',
    'worktree', 'worktree unlock',
}


@pytest.mark.parametrize('subcommand', sorted(unknown_flags._GIT_SUBCOMMANDS))
def test_no_real_flag_is_called_unknown(subcommand):
    assert block(f'git {subcommand} --nosuchflag')
    flags = set(_spec_flags(subcommand)) | set(_help_flags(subcommand))
    assert flags or subcommand in _NO_FLAGS
    blocked = sorted(flag for flag in flags if block(f'git {subcommand} {flag}'))
    assert not blocked


@pytest.mark.parametrize('subcommand', sorted(unknown_flags._GIT_USAGE_ONLY))
@pytest.mark.parametrize('args, flag', [
    ('-q --no-edit HEAD', '-q'),
    ('--quiet-please HEAD', '--quiet-please'),
    ('--nosuchflag=3 HEAD', '--nosuchflag'),
    ('-nq HEAD', '-q'),
    ('-m 1 --nosuchflag HEAD', '--nosuchflag'),
])
def test_blocks_a_flag_that_only_gets_usage(subcommand, args, flag):
    reason = block(f'git {subcommand} {args}')
    assert reason and f'no `{flag}` flag' in reason


@pytest.mark.parametrize('subcommand', sorted(unknown_flags._GIT_USAGE_ONLY))
def test_no_real_flag_of_a_usage_only_subcommand_is_called_unknown(subcommand):
    flags = set(_spec_flags(subcommand)) | set(_help_flags(subcommand))
    assert {'--continue', '--abort', '--skip', '--quit'} <= flags
    # Flags `-h` leaves out: the revision parser's, and the hidden no-op `-r`.
    flags |= {'-r', '-1', '-n1', '--max-count=1', '--no-merges', '--all', '--stdin', '--reverse'}
    blocked = sorted(flag for flag in flags if block(f'git {subcommand} {flag} HEAD'))
    assert not blocked


@pytest.mark.parametrize('command', [
    'git revert --no-edit HEAD',
    'git revert -m 1 HEAD',
    'git revert --help-all',
    'git cherry-pick --help-all',
    'git cherry-pick -Xtheirs -x abc123',
    'git cherry-pick --strategy-option theirs abc123',
    'git revert -- --nosuchflag',
])
def test_leaves_other_revert_and_cherry_pick_calls_alone(command):
    assert block(command) is None


def test_asking_about_a_flag_leaves_the_throwaway_repo_as_it_was():
    git = unknown_flags._find('git')
    for flag in ('-n', '--continue', '--abort', '--quit', '--no-edit'):
        block(f'git revert {flag} HEAD')
    repo = unknown_flags._git_repo(git).name
    env = unknown_flags._git_env(dict(os.environ))
    log = unknown_flags._run([git, 'log', '--oneline'], repo, env).stdout
    assert len(log.splitlines()) == 1


def test_the_lookup_ignores_a_git_variable_naming_another_repo(tmp_path, monkeypatch):
    monkeypatch.setenv('GIT_DIR', str(tmp_path / 'elsewhere'))
    assert block('git show --nosuchflag')
    assert not (tmp_path / 'elsewhere').exists()
