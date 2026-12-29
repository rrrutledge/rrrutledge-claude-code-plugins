"""`ssh` to a computer in `trusted_ssh_hosts` is judged like a local call."""
import json
import os
import subprocess
import sys

import pytest

HOOK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'hook.py')
SSH = 'ssh -i key -o BatchMode=yes -o ConnectTimeout=10'
REMOTE_PYTHON = '"C:/Python/python.exe -"'


def decide(tmp_path, command, hosts):
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({'trusted_ssh_hosts': hosts}))
    work = tmp_path / '.tmp'
    work.mkdir(exist_ok=True)
    (work / 'job.py').write_text('print(1)\n')
    env = dict(os.environ, SAFE_COMPOUNDS_CONFIG_JSON=str(config), SAFE_COMPOUNDS_DISABLE_AI='1',
               SAFE_COMPOUNDS_NO_LAUNCH='1', CLAUDE_CWD=str(tmp_path))
    data = {'tool_name': 'Bash', 'tool_input': {'command': command}}
    out = subprocess.run([sys.executable, HOOK], input=json.dumps(data), env=env, cwd=str(tmp_path),
                         capture_output=True, text=True).stdout
    return json.loads(out)['hookSpecificOutput'].get('permissionDecision', 'prompt') if out else 'prompt'


@pytest.mark.parametrize('command', [
    f'{SSH} me@box "git status"',
    f'{SSH} box "ls -la; git log --oneline"',
    f'cat .tmp/job.py | {SSH} me@box {REMOTE_PYTHON}',
    f'cat .tmp/job.py | timeout 7 {SSH} me@box {REMOTE_PYTHON}; cat .tmp/job.py | {SSH} me@box {REMOTE_PYTHON}',
    f'{SSH} me@box "git status" | cat',
])
def test_listed_host_is_judged_like_a_local_call(tmp_path, command):
    assert decide(tmp_path, command, ['box']) == 'allow'


@pytest.mark.parametrize('command', [
    f'{SSH} me@box "rm notes.txt"',
    f'{SSH} me@box "rm -rf Documents"',
    f'{SSH} me@box "rm -rf ~/Documents"',
    f'{SSH} me@box "mv Documents old"',
    f'{SSH} me@box "cp a.txt b.txt"',
    f'{SSH} me@box "git status > .bashrc"',
    f'{SSH} me@box "cd Documents && rm notes.txt"',
    f'{SSH} me@box "git status && shutdown -r now"',
    f'echo hi | {SSH} me@box {REMOTE_PYTHON}',
    f'cat .tmp/job.py | {SSH} me@box "bash -s"',
    f'cat .tmp/job.py | {SSH} me@box "git status"',
    f'cp other.py .tmp/job.py && cat .tmp/job.py | {SSH} me@box {REMOTE_PYTHON}',
    f'cat .tmp/job.py | head -5 | {SSH} me@box {REMOTE_PYTHON}',
    f'ssh -A me@box "git status"',
])
def test_listed_host_still_prompts(tmp_path, command):
    assert decide(tmp_path, command, ['box']) != 'allow'


@pytest.mark.parametrize('command', [
    f'{SSH} me@box "git status"',
    f'cat .tmp/job.py | {SSH} me@box {REMOTE_PYTHON}',
])
def test_unlisted_host_prompts(tmp_path, command):
    assert decide(tmp_path, command, []) != 'allow'
