"""A script or Workflow the AI judges unsafe prompts the user instead of
being denied, and Claude is told the judge's reason."""
import json

import pytest

import hook
from safe_compounds import ai, config, workflow


def set_config(**kwargs):
    base = {
        "trusted_commands": [], "curl_domains": [], "mcp_blanket_servers": [],
        "mcp_blanket_tools": [], "trusted_script_dirs": [], "workflow_blanket_names": [],
        "trusted_destination_dirs": [],
    }
    base.update(kwargs)
    config._CONFIG = base


@pytest.fixture
def judge(monkeypatch):
    """Replace the AI with a fixed verdict, recording each prompt it is sent."""
    state = {'verdict': (False, 'posts a comment on a card'), 'prompts': []}

    def fake_call_ai(prompt, **_):
        state['prompts'].append(prompt)
        return state['verdict']
    monkeypatch.setattr(ai, 'call_ai', fake_call_ai)
    return state


@pytest.fixture
def cwd(tmp_path, monkeypatch):
    work = tmp_path / 'work'
    work.mkdir()
    monkeypatch.setenv('CLAUDE_CWD', str(work))
    return work


def run_hook(payload, capsys):
    """The hook's stdout as parsed JSON, or None when it printed nothing."""
    with pytest.raises(SystemExit):
        hook.dispatch(payload)
    out = capsys.readouterr().out.strip()
    return json.loads(out) if out else None


def loose_script(tmp_path, text):
    """A script outside any repo and any trusted folder, so the AI judges it."""
    script = tmp_path / 'outside' / 'post.py'
    script.parent.mkdir(exist_ok=True)
    script.write_text(text, encoding='utf-8')
    return script.as_posix()


def test_unsafe_script_defers_with_reason_for_claude(tmp_path, cwd, judge, capsys, trusted_json, monkeypatch):
    monkeypatch.setenv('SAFE_COMPOUNDS_TRUSTED_JSON', trusted_json)
    set_config()
    script = loose_script(tmp_path, "print('hi')\n")
    out = run_hook({'tool_name': 'Bash', 'tool_input': {'command': f'python "{script}"'}}, capsys)
    hso = out['hookSpecificOutput']
    assert 'permissionDecision' not in hso
    assert 'posts a comment on a card' in hso['additionalContext']
    assert 'BLOCKED' not in hso['additionalContext']


def test_undecided_script_defers_silently(tmp_path, cwd, judge, capsys, trusted_json, monkeypatch):
    monkeypatch.setenv('SAFE_COMPOUNDS_TRUSTED_JSON', trusted_json)
    set_config()
    judge['verdict'] = (None, None)
    script = loose_script(tmp_path, "print('hi')\n")
    assert run_hook({'tool_name': 'Bash', 'tool_input': {'command': f'python "{script}"'}}, capsys) is None


def test_missing_script_still_denies_with_redirect(cwd, capsys, trusted_json, monkeypatch):
    monkeypatch.setenv('SAFE_COMPOUNDS_TRUSTED_JSON', trusted_json)
    set_config()
    out = run_hook({'tool_name': 'Bash', 'tool_input': {'command': 'python nowhere.py'}}, capsys)
    assert out['hookSpecificOutput']['permissionDecision'] == 'deny'


def test_unsafe_workflow_defers_with_reason(judge, capsys):
    set_config()
    workflow.reset_unsafe_reason()
    out = run_hook({'tool_name': 'Workflow', 'tool_input': {'script': "agent('push it')"}}, capsys)
    hso = out['hookSpecificOutput']
    assert 'permissionDecision' not in hso
    assert 'posts a comment on a card' in hso['additionalContext']
