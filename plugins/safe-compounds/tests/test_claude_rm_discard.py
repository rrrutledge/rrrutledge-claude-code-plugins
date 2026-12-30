"""`claude rm <id> --discard-unpushed` passes only when the job's worktree can
lose nothing but commits (program_forms._discards_only_commits)."""
import json
import subprocess
from pathlib import Path

import pytest

from safe_compounds import program_forms
from safe_compounds.program_forms import is_program_form_safe, note_lead_segment

JOB = '6d173417'
WORKTREE_ID = 'f' * 32


def _git(folder, *args):
    return subprocess.run(['git', '-C', str(folder), '-c', 'user.name=t', '-c', 'user.email=t@t', *args],
                          check=True, capture_output=True, text=True).stdout.strip()


def _record(tmp_path, folder, branch='topic'):
    job = tmp_path / 'cfg' / 'jobs' / JOB
    job.mkdir(parents=True, exist_ok=True)
    (job / 'state.json').write_text(json.dumps({'worktreePath': str(folder), 'worktreeBranch': branch}))


@pytest.fixture
def worktree(tmp_path, monkeypatch):
    monkeypatch.setenv('CLAUDE_CONFIG_DIR', str(tmp_path / 'cfg'))
    repo, folder = tmp_path / 'repo', tmp_path / 'wt'
    repo.mkdir()
    _git(repo, 'init', '-q')
    (repo / '.gitignore').write_text('ignored\n')
    (repo / 'file').write_text('one\n')
    _git(repo, 'add', '.')
    _git(repo, 'commit', '-qm', 'base')
    _git(repo, 'worktree', 'add', '-q', '-b', 'topic', str(folder))
    _git(folder, 'commit', '-qm', 'unpushed', '--allow-empty')
    _record(tmp_path, folder)
    return folder


def _safe(folder, commit=None, job=JOB, before=None):
    commit = commit or _git(folder, 'rev-parse', 'HEAD')
    seg = f'claude rm {job} --discard-unpushed {commit}@{WORKTREE_ID}'
    note_lead_segment([*(before or []), seg])
    return is_program_form_safe('claude', seg)


def test_discard_under_timeout_may_go(worktree):
    head = _git(worktree, 'rev-parse', 'HEAD')
    seg = f'claude rm {JOB} --discard-unpushed {head}@{WORKTREE_ID}'
    note_lead_segment([f'timeout 60 {seg}'])
    assert is_program_form_safe('claude', seg)


def test_after_another_command_prompts(worktree):
    assert not _safe(worktree, before=['mv notes.txt wt/'])


def test_second_discard_prompts(worktree):
    head = _git(worktree, 'rev-parse', 'HEAD')
    assert not _safe(worktree, before=[f'claude rm {JOB} --discard-unpushed {head}@{WORKTREE_ID}'])


def test_lead_redirect_with_no_target_holds_no_words():
    note_lead_segment(['ls >'])


@pytest.mark.parametrize('name', ['rebase-merge', 'rebase-apply', 'MERGE_AUTOSTASH'])
def test_operation_under_way_prompts(worktree, name):
    Path(_git(worktree, 'rev-parse', '--absolute-git-dir'), name).mkdir()
    assert not _safe(worktree)


def test_untrusted_folder_prompts(worktree, monkeypatch):
    monkeypatch.setattr(program_forms, 'is_path_within_cwd', lambda path: False)
    monkeypatch.setattr(program_forms, 'is_in_trusted_location', lambda path: False)
    assert not _safe(worktree)


def test_private_ref_prompts(worktree):
    _git(worktree, 'update-ref', 'refs/worktree/backup', 'HEAD')
    assert not _safe(worktree)


def test_clean_worktree_passes(worktree):
    (worktree / 'ignored').write_text('scratch\n')
    assert _safe(worktree)


def test_branch_behind_a_detached_head_passes(worktree):
    _git(worktree, 'checkout', '-q', '--detach')
    _git(worktree, 'commit', '-qm', 'later', '--allow-empty')
    assert _safe(worktree)


@pytest.mark.parametrize('name, text', [('file', 'two\n'), ('new', 'x\n')])
def test_uncommitted_or_untracked_file_prompts(worktree, name, text):
    (worktree / name).write_text(text)
    assert not _safe(worktree)


@pytest.mark.parametrize('mark', ['--assume-unchanged', '--skip-worktree'])
def test_hidden_edit_prompts(worktree, mark):
    _git(worktree, 'update-index', mark, 'file')
    (worktree / 'file').write_text('two\n')
    assert not _safe(worktree)


def test_submodule_prompts(worktree):
    head = _git(worktree, 'rev-parse', 'HEAD')
    _git(worktree, 'update-index', '--add', '--cacheinfo', f'160000,{head},sub')
    (worktree / 'sub').mkdir()
    _git(worktree, 'commit', '-qm', 'submodule')
    assert not _safe(worktree)


def test_other_commit_prompts(worktree):
    assert not _safe(worktree, commit='0' * 40)


def test_branch_ahead_of_head_prompts(worktree):
    _git(worktree, 'checkout', '-q', '--detach', 'HEAD~1')
    assert not _safe(worktree)


def test_main_checkout_prompts(worktree, tmp_path):
    repo = tmp_path / 'repo'
    _record(tmp_path, repo, branch='gone')
    assert not _safe(repo)


def test_unknown_job_prompts(worktree):
    assert not _safe(worktree, job='00000000')
