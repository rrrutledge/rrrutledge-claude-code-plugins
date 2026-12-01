"""The deferred-call queue (prompts.py) and its launcher (tools/explain.py), with launches faked."""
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
    monkeypatch.setenv('SAFE_COMPOUNDS_PROMPTS', str(tmp_path / 'prompts.jsonl'))
    monkeypatch.setenv('SAFE_COMPOUNDS_LEDGER', str(tmp_path / 'ledger.jsonl'))
    monkeypatch.delenv('SAFE_COMPOUNDS_NO_LAUNCH')
    monkeypatch.setattr(explain, 'LOCK_FILE', str(tmp_path / 'explain.lock'))
    config.reset()
    journal.reset()
    yield repo
    config.reset()


def bash_entry(command, segment=None):
    return {'time': int(time.time()), 'tool': 'Bash', 'cwd': 'C:/work',
            'input': json.dumps({'command': command}), 'segment': segment or command,
            'reason': 'segment not trusted', 'judge': None}


@pytest.mark.parametrize('entry, shape', [
    (bash_entry('glab api -X POST projects/1/merge_requests -f a=b'), 'glab api POST'),
    (bash_entry('"C:/Program Files/Tool/tool.exe" export --out x'), 'tool export'),
    (bash_entry('foo --verbose'), 'foo'),
    ({'tool': 'Edit', 'input': json.dumps({'file_path': 'C:\\Users\\x\\Notes\\a.md'})}, 'Edit c:/users/x/notes'),
    ({'tool': 'mcp__srv__delete_thing', 'input': '{}'}, 'mcp__srv__delete_thing'),
])
def test_shape_key(entry, shape):
    assert explain.shape_key(entry) == shape


def test_record_defer_queues_the_call_and_starts_the_launcher(env, monkeypatch):
    started = []
    monkeypatch.setattr(prompts.session_mgr, 'load_module',
                        lambda name: type('L', (), {'spawn_background': staticmethod(started.append)}))
    prompts.set_call({'tool_name': 'Bash', 'tool_input': {'command': 'foo bar'}, 'session_id': 's1', 'cwd': 'C:/w'})
    prompts.record_defer('segment not trusted: foo bar', 'foo bar')
    entry = explain.read_lines(prompts.queue_path())[0]
    assert (entry['tool'], entry['segment'], entry['session_id']) == ('Bash', 'foo bar', 's1')
    assert started and started[0][-1] == 'launch'


def test_record_defer_does_nothing_without_the_config(env, monkeypatch, tmp_path):
    monkeypatch.setenv('SAFE_COMPOUNDS_CONFIG_JSON', str(tmp_path / 'missing.json'))
    config.reset()
    prompts.set_call({'tool_name': 'Bash', 'tool_input': {'command': 'foo'}})
    prompts.record_defer('segment not trusted: foo', 'foo')
    assert not os.path.exists(prompts.queue_path())


def test_launch_starts_one_session_per_new_shape(env, monkeypatch):
    launched = []
    monkeypatch.setattr(explain, 'spawn', lambda repo, shape, brief: launched.append((shape, brief)) or True)
    for command in ('foo bar 1', 'foo bar 2', 'baz list'):
        explain.append(prompts.queue_path(), bash_entry(command))
    explain.append(explain.ledger_path(), {'time': 0, 'shape': 'baz list', 'status': 'stays-prompt'})
    explain.launch()
    assert [shape for shape, _ in launched] == ['foo bar']
    with open(launched[0][1], encoding='utf-8') as f:
        assert '## Calls (2)' in f.read()
    assert not os.path.exists(prompts.queue_path())
    explain.append(prompts.queue_path(), bash_entry('foo bar 3'))
    explain.launch()
    assert len(launched) == 1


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
