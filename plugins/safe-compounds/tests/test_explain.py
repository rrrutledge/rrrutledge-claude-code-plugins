"""The deferred-call files (prompts.py) and its launcher (tools/explain.py), with launches faked."""
import importlib.util
import json
import os
import sys
import time

import pytest

PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PLUGIN_DIR)

from safe_compounds import config, journal, prompts  # noqa: E402

_spec = importlib.util.spec_from_file_location('explain', os.path.join(PLUGIN_DIR, 'tools', 'explain.py'))
explain = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(explain)


@pytest.fixture
def env(tmp_path, monkeypatch):
    repo = tmp_path / 'repo'
    repo.mkdir()
    cfg = tmp_path / 'config.json'
    cfg.write_text(json.dumps({'auto_explain_repo': str(repo)}), encoding='utf-8')
    monkeypatch.setenv('SAFE_COMPOUNDS_CONFIG_JSON', str(cfg))
    monkeypatch.setenv('SAFE_COMPOUNDS_PROMPTS', str(tmp_path / 'calls'))
    monkeypatch.setenv('SAFE_COMPOUNDS_LEDGER', str(tmp_path / 'ledger.jsonl'))
    monkeypatch.delenv('SAFE_COMPOUNDS_NO_LAUNCH')
    monkeypatch.setattr(journal, '_last', None)
    started = []
    monkeypatch.setattr(prompts.session_mgr, 'load_module',
                        lambda name: type('L', (), {'spawn_background': staticmethod(started.append)}))
    config.reset()
    yield started
    config.reset()


def bash_entry(command, segment=None):
    return {'time': int(time.time()), 'tool': 'Bash', 'cwd': 'C:/work',
            'input': {'command': command}, 'segment': segment or command,
            'reason': 'segment not trusted', 'judge': None}


@pytest.mark.parametrize('entry, shape', [
    (bash_entry('glab api -X POST projects/1/merge_requests -f a=b'), 'glab api POST -X -f'),
    (bash_entry('glab api -XPOST projects/1/merge_requests'), 'glab api POST -X'),
    (bash_entry('http --method=put example.com'), 'http example.com PUT --method'),
    (bash_entry('DEBUG=1 sudo timeout 5 foo run --x'), 'foo run --x'),
    (bash_entry('sudo -u root foo run'), 'foo run'),
    (bash_entry('sudo -E foo deploy'), 'foo deploy'),
    (bash_entry('curl --request DELETE https://api.example.com/x'), 'curl DELETE --request'),
    (bash_entry('curl -d a=b https://api.example.com/x'), 'curl POST -d'),
    ({'tool': 'mcp__gmail__create_label', 'input': {'name': 'Receipts'}}, 'mcp__gmail__create_label'),
    (bash_entry('git -C some/repo log --oneline'), 'git log --oneline -C'),
    ({'tool': 'Workflow', 'input': {'name': 'code-review'}}, 'Workflow code-review'),
    (bash_entry('"C:/Program Files/Tool/tool.exe" export --out x'), 'tool export --out'),
    (bash_entry('foo --verbose'), 'foo --verbose'),
    (bash_entry('python -m pytest C:/me/repo/tests -q -p no:cacheprovider --ignore=C:/me/repo/t.py'),
     'python pytest --ignore -m -p -q'),
    (bash_entry('python -m pytest C:/me/repo/tests -q'), 'python pytest -m -q'),
    (bash_entry('python C:/Users/me/.tmp/send-report.py --to x -- --not-an-option'), 'python send-report.py --to'),
    (bash_entry('node ../other/.tmp/run.js'), 'node run.js'),
    (bash_entry('foo -C/c/me/repo --token=s3cret run'), 'foo run --token -C'),
    (bash_entry('ls -la'), 'ls -a -l'),
    (bash_entry('ls -l -a'), 'ls -a -l'),
    (bash_entry('rm -rfv /tmp/x'), 'rm -f -r -v'),
    (bash_entry('git commit -m "--force push to a client repo"'), 'git commit --force -m'),
    (bash_entry('mysql -pHunter2 db'), 'mysql db -p'),
    (bash_entry('mvn -Dpassword=hunter2 deploy'), 'mvn deploy -D'),
    (bash_entry('git push -u --force origin main'), 'git push --force -u'),
    (bash_entry('git clean -dfx'), 'git clean -d -f -x'),
    (bash_entry('git clean -fdx'), 'git clean -d -f -x'),
    (bash_entry('python -u .tmp/a.py'), 'python a.py -u'),
    (bash_entry('python -X utf8 .tmp/a.py DELETE'), 'python a.py -X'),
    (bash_entry('python send.py --to x -- -dfoo'), 'python send.py --to'),
    (bash_entry('cat /c/Users/me/secret-folder/notes.txt'), 'cat'),
    (bash_entry('cat /c/Users/me/clients/payroll.sh'), 'cat'),
    ({'tool': 'Edit', 'input': {'file_path': 'C:\\Users\\x\\Notes\\a.md'}}, 'Edit c:/users/x/notes'),
    ({'tool': 'mcp__srv__delete_thing', 'input': {}}, 'mcp__srv__delete_thing'),
])
def test_shape_key(entry, shape):
    assert explain.shape_key(entry) == shape


def test_slugs_of_similar_shapes_differ():
    assert explain.slug('Edit c:/a/b-c') != explain.slug('Edit c:/a-b/c')


def call(command, session='s1'):
    prompts.set_call({'tool_name': 'Bash', 'tool_input': {'command': command},
                      'session_id': session, 'cwd': 'C:/w'})


def queued():
    """The entry in each call file the hook wrote."""
    files = os.listdir(prompts.calls_dir()) if os.path.isdir(prompts.calls_dir()) else []
    return [prompts.read_lines(os.path.join(prompts.calls_dir(), f))[0] for f in files]


def write_call(entry):
    os.makedirs(prompts.calls_dir(), exist_ok=True)
    path = os.path.join(prompts.calls_dir(), f'{time.time_ns()}.json')
    explain.append(path, entry)
    return path


def test_record_defer_writes_the_call_and_starts_the_launcher_on_it(env):
    call('foo bar')
    prompts.record_defer('segment not trusted: foo bar', 'foo bar')
    [entry] = queued()
    assert (entry['tool'], entry['segment'], entry['session_id']) == ('Bash', 'foo bar', 's1')
    assert env and env[0][-2] == 'launch' and os.path.isfile(env[0][-1])


def test_record_defer_keeps_a_long_input_as_valid_json(env):
    call('foo ' + 'x' * 10000)
    prompts.record_defer('segment not trusted', 'foo')
    [entry] = queued()
    assert len(entry['input']['command']) == 4000 and entry['input']['truncated']


def test_record_defer_skips_an_investigation_sessions_own_calls(env):
    explain.append(prompts.ledger_path(), {'shape': 'x', 'status': 'launched', 'session_id': 'inv-1'})
    call('git push -u origin lesson', session='inv-1')
    prompts.record_defer('segment not trusted', 'git push -u origin lesson')
    assert queued() == []


def test_record_defer_does_nothing_without_the_config(env, monkeypatch, tmp_path):
    monkeypatch.setenv('SAFE_COMPOUNDS_CONFIG_JSON', str(tmp_path / 'missing.json'))
    config.reset()
    call('foo')
    prompts.record_defer('segment not trusted: foo', 'foo')
    assert queued() == []


def test_launch_starts_a_session_for_a_new_shape_once(env, monkeypatch):
    launched = []
    monkeypatch.setattr(explain, 'spawn', lambda repo, shape, brief: launched.append((shape, brief)) or 'sid')
    first, second, settled = (write_call(bash_entry(c)) for c in ('foo bar 1', 'foo bar 2', 'baz list'))
    explain.append(prompts.ledger_path(), {'time': 0, 'shape': 'baz list', 'status': 'stays-prompt'})
    for path in (first, second, settled):
        explain.launch(path)
    assert [shape for shape, _ in launched] == ['foo bar']
    with open(launched[0][1], encoding='utf-8') as f:
        assert '## Call: ' in f.read()
    assert prompts.read_lines(prompts.ledger_path())[-1]['session_id'] == 'sid'
    assert queued() == []


def test_a_failed_launch_is_recorded_and_the_call_file_removed(env, monkeypatch):
    def spawn(repo, shape, brief):
        raise TimeoutError
    monkeypatch.setattr(explain, 'spawn', spawn)
    explain.launch(write_call(bash_entry('foo')))
    assert [e['status'] for e in prompts.read_lines(prompts.ledger_path())] == ['launch-failed']
    assert queued() == []


def test_launch_removes_call_files_an_earlier_launcher_left_behind(env, monkeypatch):
    monkeypatch.setattr(explain, 'spawn', lambda repo, shape, brief: 'sid')
    orphan = write_call(bash_entry('old'))
    long_ago = time.time() - explain.STALE_CALL_SECONDS - 60
    os.utime(orphan, (long_ago, long_ago))
    explain.launch(write_call(bash_entry('foo')))
    assert not os.path.exists(orphan)


def test_launch_skips_an_investigation_sessions_call(env, monkeypatch):
    launched = []
    monkeypatch.setattr(explain, 'spawn', lambda repo, shape, brief: launched.append(shape) or 'sid')
    explain.append(prompts.ledger_path(), {'shape': 'x', 'status': 'launched', 'session_id': 'inv-1'})
    explain.launch(write_call(dict(bash_entry('foo'), session_id='inv-1')))
    assert launched == []


@pytest.mark.parametrize('last, settled', [
    ({'status': 'launched', 'time': 0}, False),
    ({'status': 'launched', 'time': 'now'}, True),
    ({'status': 'launch-failed', 'time': 'now'}, False),
    ({'status': 'allow-rule', 'time': 0}, True),
])
def test_settled_by(last, settled):
    now = time.time()
    entry = dict(last, shape='s', time=now if last['time'] == 'now' else 0)
    assert explain.settled_by('s', [entry], now) == (entry if settled else None)


def test_a_skipped_call_logs_the_verdict_that_settled_it(env, monkeypatch, tmp_path):
    log = tmp_path / 'hook.log'
    monkeypatch.setenv('SAFE_COMPOUNDS_LOG', str(log))
    monkeypatch.setattr(explain, 'spawn', lambda repo, shape, brief: 'sid')
    explain.append(prompts.ledger_path(), {'time': 0, 'shape': 'baz list', 'status': 'allow-rule',
                                           'reason': 'read-only'})
    explain.launch(write_call(bash_entry('baz list')))
    assert 'skipped `baz list`, settled by allow-rule at ' in log.read_text(encoding='utf-8')
    assert 'read-only' in log.read_text(encoding='utf-8')


# ------------------------------------------------------------------- daily ---
class FakeGit:
    """Stands in for `explain.git`: remote branches, which are on main, which merges conflict."""

    def __init__(self, lessons=(), learned=False, merged=(), conflicts=()):
        self.remote = [f'origin/safe-compounds-lesson/{n}' for n in lessons]
        self.learned = learned
        self.merged = {f'origin/safe-compounds-lesson/{n}' for n in merged}
        self.conflicts = {f'origin/safe-compounds-lesson/{n}' for n in conflicts}
        self.calls = []

    def __call__(self, repo, *args):
        self.calls.append(args)
        out, code = '', 0
        if args[0] == 'for-each-ref':
            out = '\n'.join(self.remote)
        elif args[:2] == ('merge-base', '--is-ancestor'):
            code = 0 if args[2] in self.merged else 1
        elif args[0] == 'rev-parse':
            code = 0 if args[-1] == 'origin/safe-compounds-learned' and self.learned else 1
        elif args[0] == 'merge' and args[-1] in self.conflicts:
            code = 1
        return type('R', (), {'returncode': code, 'stdout': out, 'stderr': ''})()


@pytest.fixture
def daily_env(env, monkeypatch, tmp_path):
    state = type('S', (), {})()
    state.sync = 'Nothing new to propose.'
    state.sessions = []
    state.git = FakeGit()
    monkeypatch.setattr(explain, 'run_sync', lambda branch: state.sync)
    monkeypatch.setattr(explain, 'git', lambda repo, *a: state.git(repo, *a))
    monkeypatch.setattr(explain, 'fresh_worktree', lambda repo, branch, date: str(tmp_path / 'wt'))
    monkeypatch.setattr(explain, 'start_session',
                        lambda repo, title, brief: state.sessions.append((title, brief)) or 'daily-sid')
    return state


def brief_text(state):
    with open(state.sessions[0][1], encoding='utf-8') as f:
        return f.read()


def test_daily_launches_nothing_when_nothing_is_new(daily_env):
    explain.daily()
    assert daily_env.sessions == []
    assert prompts.read_lines(prompts.ledger_path()) == []


def test_daily_merges_only_branches_not_on_main(daily_env):
    daily_env.git = FakeGit(lessons=('aaa', 'bbb'), merged=('bbb',))
    explain.daily()
    merges = [c[-1] for c in daily_env.git.calls if c[0] == 'merge' and c[1] == '--no-ff']
    assert merges == ['origin/safe-compounds-lesson/aaa']
    assert ('push', 'origin', '--delete', 'safe-compounds-lesson/aaa') in daily_env.git.calls
    assert len(daily_env.sessions) == 1


def test_daily_lists_a_conflict_and_keeps_its_branch(daily_env):
    daily_env.git = FakeGit(lessons=('aaa', 'ccc'), conflicts=('ccc',))
    explain.daily()
    assert ('merge', '--abort') in daily_env.git.calls
    assert ('push', 'origin', '--delete', 'safe-compounds-lesson/ccc') not in daily_env.git.calls
    text = brief_text(daily_env)
    assert 'Branches that conflict, for you to merge (1)' in text and '`safe-compounds-lesson/ccc`' in text
    assert 'Lessons merged (1)' in text


def test_daily_writes_a_marker_with_the_sessions_id_that_hides_its_calls(daily_env):
    daily_env.git = FakeGit(lessons=('aaa',))
    explain.daily()
    marker = prompts.read_lines(prompts.ledger_path())[-1]
    assert marker['status'] == 'daily' and marker['session_id'] == 'daily-sid'
    assert prompts._is_investigation('daily-sid')
    assert daily_env.sessions[0][0].startswith('safe-compounds: lessons from ')


def test_daily_brief_carries_verdicts_questions_and_the_rolling_branch(daily_env):
    explain.append(prompts.ledger_path(), {'shape': 'old', 'status': 'stays-prompt', 'reason': 'before'})
    explain.append(prompts.ledger_path(), {'status': 'daily', 'time': 1})
    explain.append(prompts.ledger_path(), {'shape': 'foo', 'status': 'allow-rule', 'reason': 'read-only',
                                           'branch': 'safe-compounds-lesson/aaa', 'question': 'Allow foo?'})
    explain.append(prompts.ledger_path(), {'shape': 'bar', 'status': 'stays-prompt', 'reason': 'deletes'})
    daily_env.git = FakeGit(lessons=('aaa',), learned=True)
    daily_env.sync = 'Proposed:\n- `baz`: whole program - reason'
    explain.daily()
    text = brief_text(daily_env)
    assert 'carried onto the lessons branch: yes' in text
    assert '`safe-compounds-lesson/aaa`: allow-rule - read-only' in text
    assert '`bar`: stays-prompt - deletes' in text
    assert 'Allow foo?' in text and '`baz`: whole program' in text
    assert '`old`' not in text
    assert ('push', 'origin', '--delete', 'safe-compounds-learned') not in daily_env.git.calls


def test_daily_leaves_everything_for_a_retry_when_the_launch_fails(daily_env, monkeypatch):
    monkeypatch.setattr(explain, 'start_session', lambda repo, title, brief: None)
    daily_env.git = FakeGit(lessons=('aaa',))
    explain.daily()
    assert ('push', 'origin', '--delete', 'safe-compounds-lesson/aaa') not in daily_env.git.calls
    assert prompts.read_lines(prompts.ledger_path()) == []
