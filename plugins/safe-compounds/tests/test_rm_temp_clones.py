"""Which temp folders holding repos `rm` may delete: those whose repos can be cloned again."""
import subprocess

import pytest

from safe_compounds import checks
from safe_compounds.program_forms import is_program_form_safe, note_lead_segment
from safe_compounds.scripts import _is_pytest_basetemp
from _runner import make_folder_link
from test_units import set_config

URL = 'https://example.invalid/project.git'


def _git(folder, *args):
    subprocess.run(['git', '-c', 'user.name=a', '-c', 'user.email=a@example.invalid', *args], cwd=folder,
                   check=True, capture_output=True)


@pytest.fixture
def clone(tmp_path, monkeypatch):
    """A clean, pushed clone at .tmp/scratch/home/clone, with an https remote."""
    set_config()
    work = tmp_path / 'work'
    work.mkdir()
    monkeypatch.setenv('CLAUDE_CWD', str(work))
    monkeypatch.chdir(work)
    origin = tmp_path / 'origin.git'
    _git(tmp_path, 'init', '--bare', '-b', 'main', str(origin))
    folder = tmp_path / '.tmp' / 'scratch' / 'home' / 'clone'
    _git(tmp_path, 'clone', str(origin), str(folder))
    (folder / 'file.txt').write_text('x')
    _git(folder, 'add', 'file.txt')
    _git(folder, 'commit', '-m', 'one')
    _git(folder, 'push', 'origin', 'HEAD:main')
    _git(folder, 'remote', 'set-url', 'origin', URL)
    return folder


def _approved(folder, before=(), after=()):
    command = f'rm -rf "{folder.parent.as_posix()}"'
    note_lead_segment([*before, command, *after])
    return is_program_form_safe('rm', command)


def test_pushed_clone_may_go(clone):
    assert _approved(clone) is True


def test_pushed_clone_may_go_under_timeout(clone):
    command = f'rm -rf "{clone.parent.as_posix()}"'
    note_lead_segment([f'timeout 60 {command}'])
    assert is_program_form_safe('rm', command) is True


@pytest.mark.parametrize('before, after, approved', [
    ([], [], True),
    ([], ['tail -5'], True),
    (['test -d .'], [], True),
    (['mkdir made'], [], False),
    ([], ['pytest --basetemp=again'], False),
])
def test_pytest_basetemp_takes_a_pushed_clone_as_rm_does(clone, before, after, approved):
    folder = clone.parent.as_posix()
    note_lead_segment([*before, f'pytest --basetemp={folder}', *after])
    assert _is_pytest_basetemp(folder, None) is approved


@pytest.mark.parametrize('change', [
    lambda c: (c / 'file.txt').write_text('changed'),
    lambda c: (c / 'new.txt').write_text('x'),
    lambda c: _git(c, 'commit', '--allow-empty', '-m', 'local'),
    lambda c: ((c / 'file.txt').write_text('y'), _git(c, 'stash')),
    lambda c: _git(c, 'remote', 'set-url', 'origin', '../../../../origin.git'),
    lambda c: _git(c, 'remote', 'remove', 'origin'),
    lambda c: _git(c, 'config', 'core.fsmonitor', 'false'),
    lambda c: _git(c, 'worktree', 'add', str(c.parents[2] / 'outside')),
    lambda c: _git(c, 'worktree', 'add', '--detach', str(c / '.git' / 'hidden')),
], ids=['edit', 'untracked', 'unpushed', 'stash', 'local-remote', 'no-remote', 'config', 'worktree-outside',
        'worktree-under-git'])
def test_clone_holding_its_own_work_prompts(clone, change):
    change(clone)
    assert _approved(clone) is False


def test_worktree_inside_the_delete_may_go(clone):
    _git(clone, 'worktree', 'add', '--detach', str(clone.parent / 'linked'))
    assert _approved(clone) is True
    (clone.parent / 'linked' / 'new.txt').write_text('x')
    assert _approved(clone) is False


@pytest.mark.parametrize('listed, approved', [(True, True), (False, False)])
def test_tag_must_be_on_the_remote(clone, monkeypatch, listed, approved):
    _git(clone, 'tag', 'v1')
    commit = subprocess.run(['git', 'rev-parse', 'v1'], cwd=clone, capture_output=True, text=True).stdout.strip()
    refs = {'refs/tags/v1': commit} if listed else {}
    monkeypatch.setattr(checks, '_remote_refs', lambda folder, remote: ('refs/heads/main', refs))
    assert _approved(clone) is approved


def test_remote_tag_off_every_branch_may_go(clone, monkeypatch):
    _git(clone, 'commit', '--allow-empty', '-m', 'release')
    _git(clone, 'tag', 'v1')
    _git(clone, 'reset', '--hard', 'HEAD~1')
    commit = subprocess.run(['git', 'rev-parse', 'v1'], cwd=clone, capture_output=True, text=True).stdout.strip()
    monkeypatch.setattr(checks, '_remote_refs', lambda folder, remote: ('refs/heads/main', {'refs/tags/v1': commit}))
    assert _approved(clone, after=['docker run --rm alpine true']) is True


@pytest.mark.parametrize('before, after', [
    (['git commit -m w'], []),
    ([], ['rm -rf other']),
    ([], ['do r"m" -rf other']),
    ([], ['RM -rf other']),
])
def test_delete_of_a_repo_must_be_the_first_and_only_rm(clone, before, after):
    assert _approved(clone, before, after) is False


def test_nested_repo_config_never_runs(clone):
    nested = clone / 'sub'
    _git(clone, 'init', '-b', 'main', str(nested))
    _git(nested, 'commit', '--allow-empty', '-m', 'nested')
    _git(clone, 'add', 'sub')
    marker = clone.parents[2] / 'ran'
    _git(nested, 'config', 'core.fsmonitor', f'touch "{marker.as_posix()}" #')
    assert _approved(clone) is False
    assert not marker.exists()


def test_link_out_of_temp_prompts(clone, tmp_path, monkeypatch):
    outside = tmp_path / 'outside'
    clone.rename(outside)
    link = clone.parent / 'link'
    make_folder_link(tmp_path, link)
    # pytest's own folder can sit under a temp root, so name what counts as temp here.
    monkeypatch.setattr(checks, 'is_in_temp_location', lambda path: '.tmp' in path)
    command = f'rm -rf "{(link / "outside").as_posix()}"'
    note_lead_segment([command])
    assert is_program_form_safe('rm', command) is False
