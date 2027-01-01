"""A command the hook here can't settle is put to the hook on the computer `ssh`
would send it to (ssh_hosts.py). A second home folder on this machine stands in
for that computer: the fake ssh runs the real answer.py in it, so no test opens
a connection."""
import json
import os
import re
import subprocess
import sys

import pytest

import hook
from safe_compounds import enforce, ssh_hosts, unknown_flags

PLUGIN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ANSWER = os.path.join(PLUGIN, 'answer.py')
ANSWERS = {'allow': {'permissionDecision': 'allow'}, 'deny': {'permissionDecision': 'deny', 'permissionDecisionReason': 'use X.'}}
real_run = subprocess.run


@pytest.fixture
def box(tmp_path, monkeypatch, trusted_json, capsys):
    """`decide(command)`, with `box.home` as the home folder on the other
    computer, `box.asked` the ssh calls made, and `box.reply`, when set, what
    that computer does in place of answer.py."""
    here, there, work = tmp_path / 'here', tmp_path / 'there', tmp_path / 'work'
    for folder in (here, there, work):
        folder.mkdir()
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({'trusted_ssh_hosts': ['box'], 'recoverable_delete_dirs': ['~/keep']}))
    for name, value in {'HOME': here, 'USERPROFILE': here, 'CLAUDE_CWD': work, 'SAFE_COMPOUNDS_CONFIG_JSON': config,
                        'SAFE_COMPOUNDS_TRUSTED_JSON': trusted_json}.items():
        monkeypatch.setenv(name, str(value))
    monkeypatch.delenv('SAFE_COMPOUNDS_NO_ASK')
    monkeypatch.setattr(unknown_flags, '_find', lambda program: 'fake-ssh')

    def run(argv, **options):
        if argv[0] != 'fake-ssh':
            return real_run(argv, **options)
        decide.asked.append(argv[1:])
        if decide.reply:
            return decide.reply(argv)
        env = {**os.environ, 'HOME': str(there), 'USERPROFILE': str(there)}
        env.pop('SAFE_COMPOUNDS_CONFIG_JSON')
        return real_run([sys.executable, ANSWER], **{**options, 'env': env, 'cwd': str(there)})

    monkeypatch.setattr(ssh_hosts.subprocess, 'run', run)
    hook.passes_in_calls.cache_clear()
    ssh_hosts._judge.cache_clear()
    ssh_hosts._ask.cache_clear()

    def decide(command):
        with pytest.raises(SystemExit):
            hook.decide({'tool_name': 'Bash', 'tool_input': {'command': command}})
        out = capsys.readouterr().out.strip()
        answer = json.loads(out)['hookSpecificOutput'] if out else {}
        return answer.get('permissionDecision'), answer.get('permissionDecisionReason', '')

    decide.home, decide.asked, decide.reply = there, [], None
    return decide


def printed(text):
    return lambda argv: subprocess.CompletedProcess(argv, 0, text, '')


def test_the_other_computers_disk_decides(box):
    (box.home / 'proj' / '.tmp' / 'old').mkdir(parents=True)
    assert box('ssh box "rm -r proj/.tmp/old"')[0] == 'allow'
    (box.home / 'Documents').mkdir()
    assert box('ssh box "rm -r Documents"')[0] is None
    assert len(box.asked) == 2


def test_a_module_there_is_judged_by_the_folder_there(box):
    assert box('ssh box "python -m pip list"')[0] == 'allow'
    (box.home / 'pip.py').write_text('')
    ssh_hosts._ask.cache_clear()
    assert box('ssh box "python -m pip list"')[0] is None


@pytest.mark.skipif(os.name != 'nt', reason='PATH names a program by its .exe')
def test_a_full_path_counts_as_the_program_path_finds(box, tmp_path, monkeypatch):
    tools, other = tmp_path / 'tools', tmp_path / 'other'
    for folder in (tools, other):
        folder.mkdir()
        (folder / 'pip.exe').write_bytes(folder.name.encode())
    monkeypatch.setenv('PATH', os.pathsep.join([str(tools), str(other), os.environ['PATH']]))
    assert box(f'ssh box "{tools.as_posix()}/pip.exe list"')[0] == 'allow'
    assert box(f'ssh box "{other.as_posix()}/pip.exe list"')[0] is None
    # Windows looks in the home folder, where ssh starts, before PATH.
    (box.home / 'npm.exe').write_bytes(b'npm')
    assert box(f'ssh box "{box.home.as_posix()}/npm.exe ls"')[0] is None


def test_a_variable_the_ssh_shell_may_lack_prompts(box):
    (box.home / 'proj' / '.tmp' / 'old').mkdir(parents=True)
    assert box("ssh box 'rm -r \"$HOME/proj/.tmp/old\"'")[0] == 'allow'
    assert box("ssh box 'rm -r \"$CLAUDE_CWD/proj/.tmp/old\"'")[0] is None


def test_a_block_there_comes_through(box):
    box.reply = printed(json.dumps({'hookSpecificOutput': ANSWERS['deny']}))
    decision, reason = box('ssh box "rm -r Documents"')
    assert decision == 'deny'
    assert 'is blocked there: use X.' in reason


@pytest.mark.parametrize('output', ['', 'Welcome', '{"a": 1}', '[]', '{"hookSpecificOutput": {}}'])
def test_no_decision_prompts(box, output):
    box.reply = printed(output)
    assert box('ssh box "rm -r Documents"')[0] is None


def test_a_login_message_before_the_answer_is_skipped(box):
    box.reply = printed('Welcome\n' + json.dumps({'hookSpecificOutput': ANSWERS['allow']}) + '\n')
    assert box('ssh box "rm -r Documents"')[0] == 'allow'


@pytest.mark.parametrize('error', [OSError(), subprocess.TimeoutExpired('ssh', 1)])
def test_an_unreachable_computer_prompts(box, error):
    def fail(argv):
        raise error
    box.reply = fail
    assert box('ssh box "rm -r Documents"')[0] is None


def test_the_split_trial_reuses_the_answer(box, monkeypatch):
    monkeypatch.setattr(ssh_hosts.ai, 'enabled', lambda: not ssh_hosts.ai._held)
    monkeypatch.setattr(ssh_hosts, '_judge', lambda command: (None, None))
    box.reply = printed('')
    assert box('ssh box "rm -r Documents"; echo done')[0] is None
    assert len(box.asked) == 1


@pytest.mark.parametrize('ahead, expected', [(1, None), (0, 'allow')])
def test_an_older_plugin_there_gives_no_answer(box, monkeypatch, ahead, expected):
    (box.home / 'proj' / '.tmp' / 'old').mkdir(parents=True)
    major, *rest = ssh_hosts.plugin_version()
    monkeypatch.setattr(ssh_hosts, 'plugin_version', lambda: [major + ahead, *rest])
    assert box('ssh box "rm -r proj/.tmp/old"')[0] == expected


def test_the_config_here_is_the_one_used_there(box):
    (box.home / 'proj' / '.tmp' / 'old').mkdir(parents=True)
    assert box('ssh box "rm -r proj/.tmp/old; rm ~/keep/a.txt"')[0] == 'allow'
    assert box('ssh box "rm -r proj/.tmp/old; rm ~/other/a.txt"')[0] is None


@pytest.mark.parametrize('command', [
    'ssh box "git status"',
    'ssh box "git status > .bashrc"',
    'ssh other "rm -r proj/.tmp/old"',
    'for i in 1 2; do ssh box "rm -r proj/.tmp/old"; done',
])
def test_nothing_is_asked(box, command):
    box(command)
    assert box.asked == []


@pytest.mark.parametrize('command', [
    'timeout 30 ssh box "rm -r proj/.tmp/old" 2>&1 | tail -5',
    'sleep 1; ssh box "rm -r proj/.tmp/old"; echo done',
])
def test_reads_beside_the_call_are_fine(box, command):
    (box.home / 'proj' / '.tmp' / 'old').mkdir(parents=True)
    assert box(command)[0] == 'allow'


@pytest.mark.parametrize('first', ['ssh box "rm -r proj/.tmp/a"', 'mkdir -p .tmp/a'])
def test_a_call_that_may_change_the_disk_first_is_split_off(box, first):
    (box.home / 'proj' / '.tmp' / 'old').mkdir(parents=True)
    decision, reason = box(f'{first} && ssh box "rm -r proj/.tmp/old"')
    assert decision == 'deny'
    assert 'as two calls' in reason


@pytest.mark.parametrize('command', ['unheard-of --go', "curl -d '{}' https://example.com/api"])
@pytest.mark.parametrize('verdict, decision', [('DANGEROUS: wipes', 'unsafe'), (None, None)])
def test_step_one_reports_an_unsafe_verdict(monkeypatch, tmp_path, trusted_json, capsys, command, verdict, decision):
    monkeypatch.setenv('SAFE_COMPOUNDS_TRUSTED_JSON', trusted_json)
    monkeypatch.setenv('SAFE_COMPOUNDS_JOURNAL', str(tmp_path / 'journal.jsonl'))
    monkeypatch.setenv('SAFE_COMPOUNDS_REMOTE', '1')
    monkeypatch.setattr(hook.ai, 'enabled', lambda: True)
    monkeypatch.setattr(hook.ai, 'ask', lambda *args, **options: verdict)
    with pytest.raises(SystemExit):
        hook.decide({'tool_name': 'Bash', 'tool_input': {'command': command}})
    assert ssh_hosts._read_decision(capsys.readouterr().out)[0] == decision


@pytest.mark.parametrize('decision, asked', [('unsafe', 0), ('ask', 1), (None, 1)])
def test_an_unsafe_verdict_here_is_not_asked_again(box, monkeypatch, decision, asked):
    monkeypatch.setattr(ssh_hosts, '_judge', lambda command: (decision, None))
    assert box('ssh box "rm -r Documents"')[0] is None
    assert len(box.asked) == asked


def test_an_ssh_call_inside_another_is_asked_about_where_it_starts(box):
    box('ssh box "ssh me@box \'rm -r Documents\'"')
    assert [argv[-2] for argv in box.asked] == ['box']


def test_the_question_takes_the_calls_own_connection(box):
    box('ssh -n -i key -p 22 -o ConnectTimeout=3 me@box "rm -r Documents"')
    *connection, _ = box.asked[0]
    assert connection == ['-o', 'BatchMode=yes', '-i', 'key', '-p', '22', '-o', 'ConnectTimeout=3', '-o', 'ConnectTimeout=10', 'me@box']


def test_an_scp_is_asked_about_as_the_cp_there(box):
    (box.home / 'proj' / '.git').mkdir(parents=True)
    (box.home / 'proj' / '.git' / 'HEAD').write_text('ref: refs/heads/main\n')
    assert box('scp -q -P 22 -l 9 -i key .tmp/a.py box:proj/')[0] == 'allow'
    *connection, _ = box.asked[0]
    assert connection == ['-o', 'BatchMode=yes', '-p', '22', '-i', 'key', '-o', 'ConnectTimeout=10', 'box']
    assert box('scp .tmp/a.py box:Documents/')[0] is None
    assert len(box.asked) == 2


def test_an_scp_back_is_asked_about_by_each_source_host(box):
    box.reply = printed(json.dumps({'hookSpecificOutput': ANSWERS['allow']}))
    assert box('scp -P 22 box:/no .tmp/')[0] is None
    assert box.asked == []
    assert box('scp -P 22 box:C:/sc-nowhere/a.py me@box:C:/sc-nowhere/b.py .tmp/')[0] == 'allow'
    assert [argv[-2] for argv in box.asked] == ['box', 'me@box']


def test_the_other_computer_says_which_project_folders_it_has(box):
    (box.home / '.claude' / 'projects' / 'p' / 'memory').mkdir(parents=True)
    assert box('scp .tmp/note.md box:.claude/projects/p/memory')[0] != 'deny'
    assert box('scp .tmp/note.md box:.claude/projects/p/new.md')[0] == 'deny'
    assert len(box.asked) == 2


def test_a_block_of_the_cp_blocks_the_scp(box):
    box.reply = printed(json.dumps({'hookSpecificOutput': ANSWERS['deny']}))
    decision, reason = box('scp .tmp/a.py box:Documents/')
    assert decision == 'deny'
    assert 'is blocked there: use X.' in reason


def test_a_file_an_scp_may_rewrite_is_no_known_feed():
    ssh_hosts.note_feeds('scp box:a.py .tmp/a.py; cat .tmp/a.py | ssh box "python -"')
    assert ssh_hosts._fed_files is None
    assert not ssh_hosts._ssh_alone


def ship_source():
    with open(os.path.join(PLUGIN, '..', 'ship-plugin', 'skills', 'ship-plugin', 'scripts', 'ship.py'), encoding='utf-8') as f:
        return f.read()


def test_python_is_found_there_as_the_ship_script_finds_it():
    parts = re.search(r"^REMOTE_PYTHON = \((.*?)\)\nMERGE", ship_source(), re.M | re.S)[1]
    assert ''.join(re.findall(r"'(.*)'", parts)) == ssh_hosts._PYTHON_THERE + ' -'


def test_the_marketplaces_sent_to_the_ship_script_are_the_ones_it_updates():
    first = re.search(r"^MARKETPLACE = '(.*)'", ship_source(), re.M)[1]
    table = re.search(r"^MARKETPLACES = \{(.*)\}", ship_source(), re.M)[1]
    keys = [pair.split(':')[0].strip(" '") for pair in table.split(',')]
    assert tuple(first if key == 'MARKETPLACE' else key for key in keys) == enforce._OWN_MARKETPLACES
