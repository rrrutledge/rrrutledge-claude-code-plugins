"""auto_bump_version.py against a scratch bare repo, with merges landing while it runs."""
import json
import subprocess

import pytest

import auto_bump_version as bump


def run(cwd, *args):
    return subprocess.run(['git', *args], cwd=cwd, capture_output=True, text=True, check=True).stdout


def clone(tmp_path, name):
    run(tmp_path, 'clone', '-q', 'origin.git', name)
    repo = tmp_path / name
    run(repo, 'config', 'user.name', 'tester')
    run(repo, 'config', 'user.email', 'tester@example.com')
    return repo


def merge(repo, files):
    """Land one commit on origin's main, the way a merged PR does."""
    run(repo, 'fetch', '-q', 'origin')
    run(repo, 'checkout', '-q', '-B', 'main', 'origin/main')
    for path, text in files.items():
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding='utf-8')
    run(repo, 'add', '-A')
    run(repo, 'commit', '-qm', 'merge')
    run(repo, 'push', '-q', 'origin', 'main')


def manifest(version, description='x'):
    return json.dumps({'version': version, 'description': description}, indent=2) + '\n'


def manifest_path(plugin):
    return f'plugins/{plugin}/.claude-plugin/plugin.json'


def versions(repo):
    run(repo, 'fetch', '-q', 'origin')
    return {p: json.loads(run(repo, 'show', f'origin/main:{manifest_path(p)}'))['version'] for p in ('a', 'b')}


@pytest.fixture
def reported(tmp_path, monkeypatch):
    """Stands in for GitHub: main requires one check, and this collects the commits it is reported on."""
    commits = set()

    def fake_gh(*args):
        path = args[1]
        if path.endswith('/rules/branches/main'):
            return 'tests\n'
        sha = path.rsplit('/', 1)[1]
        run(tmp_path / 'origin.git', 'cat-file', '-e', sha)
        assert 'context=tests' in args
        commits.add(sha)
        return ''

    monkeypatch.setattr(bump, 'gh', fake_gh)
    return commits


@pytest.fixture
def other(tmp_path, monkeypatch, reported):
    """The clone that merges PRs; the test runs inside a second one, as the job does."""
    run(tmp_path, 'init', '-q', '--bare', '-b', 'main', 'origin.git')
    other = clone(tmp_path, 'other')
    run(other, 'checkout', '-q', '-b', 'main')
    for plugin in ('a', 'b'):
        path = other / manifest_path(plugin)
        path.parent.mkdir(parents=True)
        path.write_text(manifest('1.0.0'), encoding='utf-8')
    run(other, 'add', '-A')
    run(other, 'commit', '-qm', 'seed')
    run(other, 'push', '-q', 'origin', 'main')
    merge(other, {'plugins/a/skill.md': 'one'})
    monkeypatch.chdir(clone(tmp_path, 'runner'))
    return other


def merge_before_first_push(monkeypatch, other, files):
    real_git = bump.git
    pending = [files]

    def racing_git(*args, **kwargs):
        if args[0] == 'push' and pending:
            merge(other, pending.pop())
        return real_git(*args, **kwargs)

    monkeypatch.setattr(bump, 'git', racing_git)


@pytest.mark.parametrize('competing, expected', [
    ({'plugins/b/skill.md': 'two'}, {'a': '1.0.1', 'b': '1.0.1'}),
    ({'plugins/a/skill.md': 'two'}, {'a': '1.0.1', 'b': '1.0.0'}),
    ({'plugins/a/skill.md': 'two', manifest_path('a'): manifest('1.1.0')}, {'a': '1.1.0', 'b': '1.0.0'}),
])
def test_merge_landing_mid_run(other, monkeypatch, competing, expected):
    merge_before_first_push(monkeypatch, other, competing)
    assert bump.main(['--push']) == 0
    assert versions(other) == expected


def test_next_run_makes_up_a_missed_one(other):
    merge(other, {'plugins/b/skill.md': 'two'})
    assert bump.main(['--push']) == 0
    assert versions(other) == {'a': '1.0.1', 'b': '1.0.1'}


def test_second_run_finds_nothing(other):
    bump.main(['--push'])
    merge(other, {'plugins/a/README.md': 'r', 'plugins/a/docs/d.md': 'd'})
    merge(other, {manifest_path('b'): manifest('1.0.0', 'new words')})
    assert bump.main(['--push']) == 0
    assert versions(other) == {'a': '1.0.1', 'b': '1.0.1'}
    assert bump.main(['--push']) == 0
    assert versions(other) == {'a': '1.0.1', 'b': '1.0.1'}


def refuse_unreported(monkeypatch, reported):
    real_git = bump.git

    def ruled_git(*args, **kwargs):
        if args[-1] == 'HEAD:main' and real_git('rev-parse', 'HEAD').strip() not in reported:
            raise subprocess.CalledProcessError(1, 'git push')
        return real_git(*args, **kwargs)

    monkeypatch.setattr(bump, 'git', ruled_git)


def test_bump_lands_when_main_requires_a_check(other, reported, monkeypatch):
    refuse_unreported(monkeypatch, reported)
    assert bump.main(['--push']) == 0
    assert versions(other) == {'a': '1.0.1', 'b': '1.0.0'}


def test_bump_is_refused_when_the_check_goes_unreported(other, reported, monkeypatch):
    refuse_unreported(monkeypatch, reported)
    monkeypatch.setattr(bump, 'report_required_checks', lambda sha: None)
    assert bump.main(['--push']) == 1
    assert versions(other) == {'a': '1.0.0', 'b': '1.0.0'}


def test_no_required_check_reports_nothing(other, monkeypatch):
    monkeypatch.setattr(bump, 'gh', lambda *args: '')
    assert bump.main(['--push']) == 0
    assert versions(other) == {'a': '1.0.1', 'b': '1.0.0'}
    assert not run(other, 'ls-remote', 'origin', bump.PENDING_REF)


def test_every_push_rejected_fails(other, monkeypatch):
    real_git = bump.git

    def rejecting_git(*args, **kwargs):
        if args[0] == 'push':
            raise subprocess.CalledProcessError(1, 'git push')
        return real_git(*args, **kwargs)

    monkeypatch.setattr(bump, 'git', rejecting_git)
    assert bump.main(['--push']) == 1
    assert versions(other) == {'a': '1.0.0', 'b': '1.0.0'}
