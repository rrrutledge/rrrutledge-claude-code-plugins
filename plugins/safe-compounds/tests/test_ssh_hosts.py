"""`ssh` to a computer in `trusted_ssh_hosts` gets the decision the same command
gets here. Each test runs hook.py as Claude Code does; none opens a connection."""
import json
import os
import subprocess
import sys

import pytest

from _runner import canonical

HOOK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'hook.py')
SSH = 'ssh -i key -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=10'
BOX = f'{SSH} me@box'
FED = f'cat .tmp/job.py | {BOX}'


@pytest.fixture
def run(tmp_path, monkeypatch, trusted_json):
    home, work = tmp_path / 'home', tmp_path / 'work'
    for folder in (home / 'Documents', work / '.tmp', work / '.git', tmp_path / 'plain'):
        folder.mkdir(parents=True)
    (work / '.git' / 'HEAD').write_text('ref: refs/heads/main\n')
    (work / '.tmp' / 'job.py').write_text('print(1)\n')
    (work / '.tmp' / 'old.txt').write_text('x\n')
    (work / '.tmp' / 'note.md').write_text('Body\n')
    (tmp_path / 'plain' / 'job.py').write_text('print(1)\n')
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({'trusted_ssh_hosts': ['box']}))
    for name, value in {'HOME': home, 'USERPROFILE': home, 'CLAUDE_CWD': work, 'SAFE_COMPOUNDS_CONFIG_JSON': config,
                        'SAFE_COMPOUNDS_TRUSTED_JSON': trusted_json}.items():
        monkeypatch.setenv(name, str(value))

    def decide(command):
        command = command.replace('{PLAIN}', (tmp_path / 'plain').as_posix()).replace('{WORK}', work.as_posix())
        command = command.replace('{HOME}', home.as_posix())
        data = {'tool_name': 'Bash', 'tool_input': {'command': command}}
        out = subprocess.run([sys.executable, HOOK], input=json.dumps(data), cwd=str(work),
                             capture_output=True, text=True).stdout
        return canonical(out), out

    return decide


@pytest.mark.parametrize('command', [
    f'{BOX} "git status"',
    f'{SSH} box "ls -la; git log --oneline | head -5"',
    f'{BOX} "git status" 2>&1 | head -20',
    f'{BOX} "rm {{WORK}}/.tmp/old.txt"',
    f'{BOX} "timeout 5 git status"',
    f'{FED} "python -"',
    f'{FED} "py -u - --count 3"',
    f'cat .tmp/job.py | timeout 7 {BOX} "python -"; cat .tmp/job.py | {BOX} "python -"',
    f'cat .tmp/job.py | timeout -k 2 7s {BOX} "python -" 2>&1 | head -20',
    f'{BOX} "git status" && {FED} "python -"',
    f'# run the job\n{FED} "python -"',
    f'{BOX} "~/.local/bin/claude.exe agents --json"',
    f'{BOX} "{{HOME}}/.local/bin/claude.exe agents --json"',
])
def test_what_runs_unasked_here_runs_unasked_there(run, command):
    assert run(command)[0] == 'ALLOW'


@pytest.mark.parametrize('command', [
    f'{BOX}',
    f'{BOX} "shutdown -r now"',
    f'{BOX} "echo hi & shutdown -r now"',
    f'{BOX} "rm notes.txt"',
    f'{BOX} "rm -rf Documents"',
    f'{BOX} "echo hi & rm -rf Documents"',
    f'{BOX} "mv Documents old"',
    # These would be proved from this computer's own state.
    f'{BOX} "rm -rf {{WORK}}/.tmp/clone"',
    f'{BOX} "taskkill //F //PID 999999"',
    f"{BOX} 'ssh-keygen -N \"\" -f {{WORK}}/.tmp/new_key'",
    f'{BOX} "python -m venv {{WORK}}/.tmp/env"',
    f'{BOX} "python {{PLAIN}}/job.py"',
    f'{BOX} "glab issue update 42 --description-file {{WORK}}/.tmp/note.md"',
    f'{BOX} "node --test"',
    f'{BOX} "rm -f {{WORK}}/.t*/old.txt"',
    f'{BOX} "python -m platform"',
    f'{BOX} "tofu -chdir={{WORK}} test"',
    f'cat {{PLAIN}}/job.py | {BOX} "python -"',
    # The connection's own options stay limited.
    'ssh -A me@box "git status"',
    'ssh -o ProxyCommand=calc me@box "git status"',
    # A python that isn't known here.
    f'{FED} "C:/Users/me/Downloads/python.exe -"',
])
def test_what_prompts_here_prompts_there(run, command):
    assert run(command)[0] == 'PROMPT'


@pytest.mark.parametrize('command', [
    f'{BOX} "powershell -NoProfile -Command -"',
    f'{FED} "bash -s"',
    f'{FED} "python -\nrm -rf Documents"',
    f'{FED} "python -; rm -rf Documents"',
    f'{BOX} "git status > .bashrc"',
    f'{BOX} "python -"',
    f'echo hi | {BOX} "python -"',
    f'cat .tmp/job.py {{PLAIN}}/job.py | {BOX} "python -"',
    f'cat {{PLAIN}}/job.py | cat .tmp/job.py - | {BOX} "python -"',
    f'(cat {{PLAIN}}/job.py; cat .tmp/job.py) | {BOX} "python -"',
    f'{FED} "python -"; cat {{PLAIN}}/job.py |\n{BOX} "python -"',
    f'{FED} "python -"; echo hi | {BOX} "python -"',
    f'{FED} "python -"; cat {{PLAIN}}/job.py | if true; then {BOX} "python -"; fi',
    f'cat {{PLAIN}}/job.py | if {BOX} "python -"; then true; fi; {FED} "python -"',
])
def test_a_block_names_the_form_that_passes(run, command):
    decision, out = run(command)
    assert decision == 'BLOCK'
    assert 'python -' in out and '.tmp/' in out


@pytest.mark.parametrize('command', [f'{SSH} me@other "git status"', f'cat .tmp/job.py | {SSH} me@other "python -"'])
def test_an_unlisted_host_prompts(run, command):
    assert run(command)[0] == 'PROMPT'


def test_a_full_python_path_passes_when_it_is_the_python_here(tmp_path, monkeypatch):
    from safe_compounds import enforce, ssh_hosts
    monkeypatch.setattr(ssh_hosts, '_judge', lambda command: ('allow', None) if command.startswith('py C:/w/job.py') else (None, None))
    monkeypatch.setattr(ssh_hosts, '_fed_files', {'C:/w/job.py'})
    monkeypatch.setattr(enforce, 'detect_full_path_program', lambda command: (command.split()[0], 'py'))
    assert ssh_hosts.is_remote_command_ok('C:/here/python.exe - --count 3')
    monkeypatch.setattr(enforce, 'detect_full_path_program', lambda command: None)
    assert not ssh_hosts.is_remote_command_ok('C:/here/python.exe - --count 3')


@pytest.mark.parametrize('command, files', [
    ('cat a.py | ssh box "python -"', {'a.py'}),
    ('cat a.py | ssh box "python -"; cat b.py | ssh box "python -"', {'a.py', 'b.py'}),
    ('ssh box "git status"', set()),
    ('cat a.py | timeout -k 2 7s ssh box "python -" | head -5', {'a.py'}),
    ('time cd x && cat a.py | ssh box "python -"', None),
    ('cat b.py | xargs ssh box "python -"', None),
    ('{ cat b.py; cat a.py; } | ssh box "python -"', None),
    ('cat a.py | ssh box "python -" | ssh box "python -"', None),
    ('cat b.py & ssh box "python -"', None),
    ('cat - | ssh box "python -"', None),
    ('cat *.py | ssh box "python -"', None),
])
def test_only_one_plain_cat_names_a_feed(tmp_path, monkeypatch, command, files):
    from safe_compounds import ssh_hosts
    monkeypatch.setenv('CLAUDE_CWD', str(tmp_path))
    ssh_hosts.note_feeds(command)
    assert ssh_hosts._fed_files == (files if files is None else {str(tmp_path / name) for name in files})
