"""The prompt for a refused `taskkill /PID` names what it would stop."""
import json

import pytest

import hook
from safe_compounds import commands, process_prompt, procs

# 100 is this session's claude.exe; 300 is an unrelated process with one child.
SNAP = {100: (1, 'claude.exe'), 300: (7, 'python.exe'), 301: (300, 'node.exe')}
COMMANDS = {300: 'python -m http.server', 301: 'node server.js'}


@pytest.fixture
def processes(monkeypatch):
    monkeypatch.setattr(procs, '_snapshot', lambda: SNAP)
    monkeypatch.setattr(procs, '_process_creation_time', lambda pid: None)
    monkeypatch.setattr(procs, 'self_tab_host_pid', lambda: 1)
    monkeypatch.setattr(procs, 'ownership_gap', lambda pid, *a, **k: 'the parent has exited')
    monkeypatch.setattr(process_prompt, '_command_line', COMMANDS.get)
    monkeypatch.setattr(process_prompt, '_running_sessions', lambda snap: {})
    monkeypatch.setattr(process_prompt, '_session_id_of', lambda pid: None)


SESSION_ID = 'abcdef12-0000-0000-0000-000000000000'


@pytest.mark.parametrize('running, line', [
    ({100: {'sessionId': SESSION_ID, 'name': 'Fix the report'}},
     'Started by the session "Fix the report", still running'),
    ({}, 'Started by the session "Old work", no longer running'),
])
def test_prompt_names_the_session_that_started_it(processes, monkeypatch, tmp_path, capsys, running, line):
    monkeypatch.setenv('CLAUDE_CONFIG_DIR', str(tmp_path))
    transcript = tmp_path / 'projects' / 'repo' / f'{SESSION_ID}.jsonl'
    transcript.parent.mkdir(parents=True)
    transcript.write_text('{"type":"custom-title","customTitle":"Old work"}\n', encoding='utf-8')
    monkeypatch.setattr(process_prompt, '_running_sessions', lambda snap: running)
    monkeypatch.setattr(process_prompt, '_session_id_of', lambda pid: SESSION_ID)
    assert line in run_hook('taskkill //F //PID 300', capsys)['permissionDecisionReason']


def test_killing_a_session_says_so(processes, monkeypatch, capsys):
    monkeypatch.setattr(process_prompt, '_running_sessions', lambda snap: {301: {'name': 'Nightly digest'}})
    text = run_hook('taskkill //F //T //PID 300', capsys)['permissionDecisionReason']
    assert '301 node.exe: IS the Claude session "Nightly digest" - killing it ends that session' in text


def run_hook(command, capsys):
    with pytest.raises(SystemExit):
        hook.dispatch({'tool_name': 'Bash', 'tool_input': {'command': command}})
    out = capsys.readouterr().out.strip()
    return json.loads(out)['hookSpecificOutput'] if out else None


def test_refused_kill_asks_and_names_the_tree(processes, capsys):
    hso = run_hook('taskkill //F //T //PID 300', capsys)
    assert hso['permissionDecision'] == 'ask'
    text = hso['permissionDecisionReason']
    assert 'PID 300: python.exe' in text
    assert "NOT proven to be this session's own (the parent has exited)" in text
    assert 'Command: python -m http.server' in text
    assert '301 node.exe: node server.js' in text


def test_children_left_out_without_tree_flag(processes, capsys):
    assert 'node.exe' not in run_hook('taskkill //F //PID 300', capsys)['permissionDecisionReason']


def test_kill_by_image_name_prompts_without_a_decision(processes, capsys):
    assert run_hook('taskkill //F //IM chrome.exe', capsys) is None


def test_unreadable_processes_prompt_without_a_decision(monkeypatch, capsys):
    monkeypatch.setattr(procs, '_snapshot', lambda: {})
    assert run_hook('taskkill //F //PID 300', capsys) is None


def test_exit_during_check_is_approved(monkeypatch):
    answers = iter([False, True])
    monkeypatch.setattr(procs, 'self_tab_host_pid', lambda: 1)
    monkeypatch.setattr(procs, 'is_absent', lambda pid: next(answers))
    monkeypatch.setattr(procs, 'is_own_descendant', lambda pid: False)
    assert commands.is_taskkill_safe('taskkill /PID 300 /F') is True


def test_tool_shell_command_is_extracted():
    line = ('"C:\\Program Files\\Git\\bin\\bash.exe" -c "source /c/x/shell-snapshots/s.sh 2>/dev/null || true '
            "&& eval 'python -m http.server 8000' < /dev/null && pwd -P >| /tmp/cwd\"")
    assert process_prompt.readable_command(line) == 'Claude Code shell running: python -m http.server 8000'


def test_secret_values_are_masked():
    shown = process_prompt.readable_command('tool --token abc123 API_KEY=xyz -H "Authorization: Bearer q9"')
    assert 'abc123' not in shown and 'xyz' not in shown and 'q9' not in shown


@pytest.mark.parametrize('snapshot, times, reason', [
    ({100: (1, 'claude.exe'), 200: (100, 'py.exe'), 300: (999, 'bash.exe')},
     {100: 1, 200: 2, 300: 3}, 'the parent of bash.exe 300 has exited'),
    ({100: (1, 'claude.exe'), 200: (100, 'py.exe'), 300: (100, 'bash.exe')},
     {100: 5, 200: 6, 300: 3}, 'the parent PID of bash.exe 300 was reused by a newer process'),
])
def test_ownership_gap_names_the_failed_step(snapshot, times, reason):
    assert procs.ownership_gap(300, start_pid=200, snapshot=snapshot, creation_times=times) == reason
