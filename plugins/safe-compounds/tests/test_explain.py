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
    monkeypatch.setattr(explain, 'LOCK_FILE', str(tmp_path / 'explain.lock'))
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
    (bash_entry('glab api -X POST projects/1/merge_requests -f a=b'), 'glab api POST'),
    (bash_entry('glab api -XPOST projects/1/merge_requests'), 'glab api POST'),
    (bash_entry('http --method=put example.com'), 'http example.com PUT'),
    (bash_entry('DEBUG=1 sudo timeout 5 foo run --x'), 'foo run'),
    (bash_entry('sudo -u root foo run'), 'foo run'),
    (bash_entry('sudo -E foo deploy'), 'foo deploy'),
    (bash_entry('curl --request DELETE https://api.example.com/x'), 'curl DELETE'),
    (bash_entry('curl -d a=b https://api.example.com/x'), 'curl POST'),
    ({'tool': 'mcp__gmail__create_label', 'input': {'name': 'Receipts'}}, 'mcp__gmail__create_label'),
    (bash_entry('git -C some/repo log --oneline'), 'git log'),
    ({'tool': 'Workflow', 'input': {'name': 'code-review'}}, 'Workflow code-review'),
    (bash_entry('"C:/Program Files/Tool/tool.exe" export --out x'), 'tool export'),
    (bash_entry('foo --verbose'), 'foo'),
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
    assert not os.path.exists(explain.LOCK_FILE)


def test_a_failed_launch_is_recorded_and_the_call_file_removed(env, monkeypatch):
    def spawn(repo, shape, brief):
        raise TimeoutError
    monkeypatch.setattr(explain, 'spawn', spawn)
    explain.launch(write_call(bash_entry('foo')))
    assert [e['status'] for e in prompts.read_lines(prompts.ledger_path())] == ['launch-failed']
    assert queued() == [] and not os.path.exists(explain.LOCK_FILE)


def test_launch_waits_for_a_held_lock(env, monkeypatch):
    launched = []
    monkeypatch.setattr(explain, 'spawn', lambda repo, shape, brief: launched.append(shape) or 'sid')
    real_take, busy = explain.take_lock, iter([True, True, False])
    monkeypatch.setattr(explain, 'take_lock', lambda: not next(busy) and real_take())
    monkeypatch.setattr(explain.time, 'sleep', lambda s: None)
    explain.launch(write_call(bash_entry('foo')))
    assert launched == ['foo']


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
def test_is_settled(last, settled):
    now = time.time()
    entry = dict(last, shape='s', time=now if last['time'] == 'now' else 0)
    assert explain.is_settled('s', [entry], now) is settled
