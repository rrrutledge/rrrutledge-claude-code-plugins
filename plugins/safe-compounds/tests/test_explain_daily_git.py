"""`explain.py daily` against real git: a local bare repo stands in for origin, and launches are faked."""
import importlib.util
import json
import os
import subprocess
import sys

import pytest

PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PLUGIN_DIR)

_spec = importlib.util.spec_from_file_location('explain_git', os.path.join(PLUGIN_DIR, 'tools', 'explain.py'))
explain = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(explain)


def run(repo, *args):
    return subprocess.run(['git', '-C', str(repo), *args], capture_output=True, text=True, check=True).stdout.strip()


def commit(repo, branch, text):
    run(repo, 'checkout', '-q', '-B', branch, 'main')
    (repo / 'rules.txt').write_text(text, encoding='utf-8')
    run(repo, 'commit', '-qam', text)
    run(repo, 'push', '-q', 'origin', branch)
    run(repo, 'checkout', '-q', 'main')
    run(repo, 'branch', '-qD', branch)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for key in ('AUTHOR', 'COMMITTER'):
        monkeypatch.setenv(f'GIT_{key}_NAME', 't')
        monkeypatch.setenv(f'GIT_{key}_EMAIL', 't@example.com')
    origin, clone = tmp_path / 'origin.git', tmp_path / 'repo'
    subprocess.run(['git', 'init', '-q', '--bare', '-b', 'main', str(origin)], check=True)
    subprocess.run(['git', 'clone', '-q', str(origin), str(clone)], check=True, capture_output=True)
    run(clone, 'checkout', '-q', '-B', 'main')
    (clone / 'rules.txt').write_text('base\n', encoding='utf-8')
    run(clone, 'add', 'rules.txt')
    run(clone, 'commit', '-qm', 'base')
    run(clone, 'push', '-q', 'origin', 'main')
    cfg = tmp_path / 'config.json'
    cfg.write_text(json.dumps({'auto_explain_repo': str(clone)}), encoding='utf-8')
    monkeypatch.setenv('SAFE_COMPOUNDS_CONFIG_JSON', str(cfg))
    monkeypatch.setenv('SAFE_COMPOUNDS_LEDGER', str(tmp_path / 'ledger.jsonl'))
    monkeypatch.setattr(explain, 'run_sync', lambda branch: '')
    monkeypatch.setattr(explain, 'lessons_pr_heads', lambda repo: [])
    monkeypatch.setattr(explain, 'start_session', lambda repo, title, brief: 'sid')
    return clone


def lesson_refs(repo, prefix):
    return run(repo, 'for-each-ref', '--format=%(refname)', prefix).split()


def test_daily_empties_origin_and_holds_a_conflict_until_a_lessons_pr_has_it(repo, monkeypatch):
    commit(repo, 'safe-compounds-lesson/aaa', 'one\n')
    commit(repo, 'safe-compounds-lesson/bbb', 'two\n')
    explain.daily()
    assert run(repo, 'ls-remote', '--heads', 'origin', 'safe-compounds-lesson/*') == ''
    [kept] = lesson_refs(repo, 'refs/safe-compounds-pending')
    assert kept.startswith('refs/safe-compounds-pending/bbb/')

    explain.daily()
    assert lesson_refs(repo, 'refs/safe-compounds-pending') == [kept]

    # The lessons session merges it, its PR squash-merges, and the lessons branch is deleted.
    work = repo / '.tmp-session'
    run(repo, 'fetch', '-q', 'origin')
    run(repo, 'worktree', 'add', '-q', '--detach', str(work), 'origin/safe-compounds-lessons')
    subprocess.run(['git', '-C', str(work), 'merge', '-q', kept], capture_output=True)
    (work / 'rules.txt').write_text('one\ntwo\n', encoding='utf-8')
    run(work, 'commit', '-qam', 'merge both lessons')
    head = run(work, 'rev-parse', 'HEAD')
    run(repo, 'push', '-q', 'origin', '--delete', 'safe-compounds-lessons')
    monkeypatch.setattr(explain, 'lessons_pr_heads', lambda repo: [head])
    explain.daily()
    assert lesson_refs(repo, 'refs/safe-compounds-pending') == []


def test_a_failed_launch_keeps_a_waiting_lesson_it_already_pushed(repo, monkeypatch):
    commit(repo, 'safe-compounds-lesson/aaa', 'one\n')
    run(repo, 'fetch', '-q', 'origin')
    kept = 'refs/safe-compounds-pending/aaa/abc'
    run(repo, 'update-ref', kept, 'origin/safe-compounds-lesson/aaa')
    run(repo, 'push', '-q', 'origin', '--delete', 'safe-compounds-lesson/aaa')
    monkeypatch.setattr(explain, 'start_session', lambda repo, title, brief: None)
    explain.daily()
    explain.daily()
    assert lesson_refs(repo, 'refs/safe-compounds-pending') == [kept]


def test_daily_keeps_a_branch_that_gained_a_commit_after_the_fetch(repo, monkeypatch):
    commit(repo, 'safe-compounds-lesson/aaa', 'one\n')

    def push_more(repo_path, title, brief):
        commit(repo, 'safe-compounds-lesson/aaa-next', 'later\n')
        run(repo, 'push', '-qf', 'origin', 'origin/safe-compounds-lesson/aaa-next:refs/heads/safe-compounds-lesson/aaa')
        return 'sid'
    monkeypatch.setattr(explain, 'start_session', push_more)
    explain.daily()
    assert 'refs/heads/safe-compounds-lesson/aaa' in run(repo, 'ls-remote', '--heads', 'origin').split()
