"""Runs real git on every subcommand path where the spec says its usage flag
only prints usage, so a subcommand that acts on the flag fails here."""
import hashlib
import os
import subprocess

import pytest

from safe_compounds import engine

SPEC = engine.load('git')


def _paths(entry, prefix):
    for name, sub in entry.get('subcommands', {}).items():
        yield prefix + [name]
        yield from _paths(sub, prefix + [name])


APPROVED = [path for path in _paths(SPEC, []) if engine.asks_usage(SPEC, ['git', *path, SPEC['usage_flag']])]


def _git(repo, *args):
    # An inherited GIT_DIR or GIT_WORK_TREE would point these calls at a real repo.
    env = {name: value for name, value in os.environ.items() if not name.startswith('GIT_')}
    env.update(GIT_PAGER='cat', GIT_EDITOR='true', GIT_TERMINAL_PROMPT='0')
    return subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@t', *args], cwd=repo, env=env,
                          capture_output=True, text=True, errors='replace', timeout=60, stdin=subprocess.DEVNULL)


def _snapshot(folder):
    found = {}
    for root, _, files in os.walk(folder):
        for name in files:
            path = os.path.join(root, name)
            with open(path, 'rb') as f:
                found[os.path.relpath(path, folder)] = hashlib.sha1(f.read()).hexdigest()
    return found


@pytest.fixture(scope='module')
def repo(tmp_path_factory):
    """A repo with a commit, a stash entry and uncommitted work to lose."""
    folder = tmp_path_factory.mktemp('usage')
    tracked = folder / 'tracked'
    _git(folder, 'init', '-q')
    tracked.write_text('1')
    _git(folder, 'add', 'tracked')
    _git(folder, 'commit', '-qm', 'one')
    tracked.write_text('2')
    _git(folder, 'stash')
    tracked.write_text('3')
    (folder / 'untracked').write_text('u')
    return folder


@pytest.mark.parametrize('path', APPROVED, ids=' '.join)
def test_usage_flag_only_prints_usage(repo, path):
    before = _snapshot(repo)
    done = _git(repo, *path, SPEC['usage_flag'])
    assert (done.stdout + done.stderr).lstrip().lower().startswith('usage'), done.stdout + done.stderr
    assert _snapshot(repo) == before
