"""`ssh` to a listed host is decided by the hook there; the home folder grants
nothing by being the working directory."""
import json
import subprocess

import pytest

import hook
from safe_compounds import config, paths, remote

HOST = 'user@192.0.2.10'
HOOK = 'python ~/plugins/safe-compounds/hook.py'


@pytest.fixture(autouse=True)
def repo(tmp_path, monkeypatch):
    root = tmp_path / 'repo'
    (root / '.git').mkdir(parents=True)
    monkeypatch.setenv('CLAUDE_CWD', str(root))
    monkeypatch.setenv('SAFE_COMPOUNDS_DISABLE_AI', '1')
    monkeypatch.chdir(root)
    settings = tmp_path / 'config.json'
    settings.write_text(json.dumps({'ssh_hosts': {HOST: HOOK}}))
    monkeypatch.setenv('SAFE_COMPOUNDS_CONFIG_JSON', str(settings))
    config.reset()
    yield root
    config.reset()


@pytest.fixture
def there(monkeypatch):
    """The other computer: set `answer` to its hook's verdict; `calls` records each connection."""
    class There:
        answer = 'allow'
        reason = ''
        returncode = 0
        error = None
        calls = []

    There.calls = []
    real = subprocess.run

    def run(argv, **kwargs):
        if argv[0] != 'ssh':
            return real(argv, **kwargs)
        There.calls.append((argv, json.loads(kwargs['input'])))
        if There.error:
            raise There.error
        output = '' if There.answer is None else json.dumps({'hookSpecificOutput': {
            'permissionDecision': There.answer, 'permissionDecisionReason': There.reason}})
        return subprocess.CompletedProcess(argv, There.returncode, output, '')

    monkeypatch.setattr(remote.subprocess, 'run', run)
    return There


def decide(command, capsys):
    with pytest.raises(SystemExit):
        hook.dispatch({'tool_name': 'Bash', 'tool_input': {'command': command}})
    out = capsys.readouterr().out
    output = json.loads(out)['hookSpecificOutput'] if out else {}
    return output.get('permissionDecision', 'prompt'), output.get('permissionDecisionReason', '')


def test_the_hosts_hook_judges_the_command(there, capsys):
    assert decide(f'ssh -n -i ~/.ssh/key {HOST} "cd ~/Dev && git status"', capsys)[0] == 'allow'
    argv, payload = there.calls[0]
    assert list(argv[-2:]) == [HOST, f'SAFE_COMPOUNDS_NO_LAUNCH=1 {HOOK}']
    assert '-n' not in argv and '-i' in argv
    assert payload['tool_input'] == {'command': 'cd ~/Dev && git status'}
    assert len(there.calls) == 1


def test_escaped_quotes_reach_the_host_unescaped(there, capsys):
    decide(f'ssh {HOST} "grep -h \'a[^\\"]*\' notes.txt"', capsys)
    assert there.calls[0][1]['tool_input']['command'] == 'grep -h \'a[^"]*\' notes.txt'


# Each pair is the word as typed in the call, and the text bash hands ssh for it.
@pytest.mark.parametrize('typed, sent', [
    (r""" "echo '\"' ; rm -rf Documents" """, r""" echo '"' ; rm -rf Documents """),
    (r""" "echo '\"' {} x" """, r""" echo '"' {} x """),
    (r""" "printf 'a\n' ; ls x" """, r""" printf 'a\n' ; ls x """),
    (r""" "ls a\\b && ls c" """, r""" ls a\b && ls c """),
    (r""" "ls x 2>/dev/null; ls y | head -1" """, r""" ls x 2>/dev/null; ls y | head -1 """),
    (""" "ls x # y\nrm -r z" """, """ ls x # y\nrm -r z """),
    (r""" 'echo "a b" ; ls x' """, r""" echo "a b" ; ls x """),
])
def test_the_host_is_asked_about_the_text_that_will_run(there, capsys, typed, sent):
    decide(f'ssh {HOST} {typed.strip()}', capsys)
    assert [payload['tool_input']['command'] for _, payload in there.calls] in ([], [sent[1:-1]])


def test_an_escaped_quote_cannot_hide_a_second_command(there, capsys):
    decide(f'ssh {HOST} ' + r""" "echo '\"' ; rm -rf Documents" """.strip(), capsys)
    assert there.calls[0][1]['tool_input']['command'] == r"""echo '"' ; rm -rf Documents"""


def test_a_block_there_blocks_here(there, capsys):
    there.answer, there.reason = 'deny', 'BLOCKED: use the Write tool.'
    decision, reason = decide(f'ssh {HOST} "echo hi > notes.txt"', capsys)
    assert decision == 'deny'
    assert reason == f'BLOCKED by the hook on {HOST}, so apply this there, through ssh: use the Write tool.'


def test_a_block_there_is_seen_by_the_permission_request_path(there):
    there.answer, there.reason = 'deny', 'no'
    hook.reset_state({})
    assert hook.bash_refused(f'ssh {HOST} "git push --force"') is None


@pytest.mark.parametrize('change', [
    {'answer': None},
    {'answer': 'ask'},
    {'returncode': 255},
    {'error': subprocess.TimeoutExpired('ssh', 20)},
    {'error': OSError('no ssh')},
])
def test_no_verdict_prompts(there, capsys, change):
    for name, value in change.items():
        setattr(there, name, value)
    assert decide(f'ssh {HOST} "rm -r x"', capsys)[0] == 'prompt'


@pytest.mark.parametrize('command', [
    'ssh user@192.0.2.11 "git status"',
    f'ssh {HOST} git status',
    f'ssh {HOST} ~/bin/tool',
    f'ssh {HOST} /usr/bin/tool',
    f'ssh {HOST} *.txt',
    f'ssh -A {HOST} "git status"',
    f'cat notes.txt | ssh {HOST} "git apply"',
])
def test_calls_the_host_is_never_asked_about(there, capsys, command):
    assert decide(command, capsys)[0] == 'prompt'
    assert there.calls == []


def test_reports_need_no_connection(there, capsys):
    assert decide(f'ssh {HOST} "hostname; uptime"', capsys)[0] == 'allow'
    assert there.calls == []


@pytest.mark.parametrize('command', [
    'rm -rf Documents', 'rm -rf .ssh', 'cp notes.txt Documents/thesis.docx',
])
def test_home_as_the_working_directory_grants_nothing(tmp_path, monkeypatch, capsys, command):
    home = tmp_path / 'home'
    (home / 'Documents').mkdir(parents=True)
    (home / '.ssh').mkdir()
    (home / 'notes.txt').write_text('')
    (home / 'Documents' / 'thesis.docx').write_text('')
    for name in ('HOME', 'USERPROFILE'):
        monkeypatch.setenv(name, str(home))
    monkeypatch.setenv('CLAUDE_CWD', str(home))
    monkeypatch.chdir(home)
    # The fixtures sit in system temp, which would approve the deletes by itself.
    monkeypatch.setattr(paths, 'is_in_temp_location', lambda *a, **k: False)
    monkeypatch.setattr('safe_compounds.program_forms.is_in_temp_location', lambda *a, **k: False)
    assert not paths.is_path_within_cwd('Documents')
    assert decide(command, capsys)[0] != 'allow'
