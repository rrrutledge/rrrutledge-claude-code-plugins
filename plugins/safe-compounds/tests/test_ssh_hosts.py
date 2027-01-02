"""`ssh` to a computer in `trusted_ssh_hosts`, by the rule in the `ssh_hosts.py`
docstring. Each test runs hook.py as Claude Code does; none opens a connection."""
import json
import os
import re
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
    for folder in (home / 'Documents', home / '.claude-alt', work / '.tmp', work / '.git', tmp_path / 'plain'):
        folder.mkdir(parents=True)
    (work / '.git' / 'HEAD').write_text('ref: refs/heads/main\n')
    (work / '.tmp' / 'job.py').write_text('print(1)\n')
    (work / '.tmp' / 'old.txt').write_text('x\n')
    (work / '.tmp' / 'note.md').write_text('Body\n')
    (tmp_path / 'plain' / 'job.py').write_text('print(1)\n')
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({'trusted_ssh_hosts': ['box', 'localhost'],
                                  'trusted_marketplaces': ['rrrutledge-claude-code-plugins']}))
    for name, value in {'HOME': home, 'USERPROFILE': home, 'CLAUDE_CWD': work, 'SAFE_COMPOUNDS_CONFIG_JSON': config,
                        'SAFE_COMPOUNDS_TRUSTED_JSON': trusted_json}.items():
        monkeypatch.setenv(name, str(value))

    def decide(command, event=None):
        command = command.replace('{PLAIN}', (tmp_path / 'plain').as_posix()).replace('{WORK}', work.as_posix())
        command = command.replace('{HOME}', home.as_posix())
        command = command.replace('{NATIVE_HOME}', str(home))
        # Git Bash's spelling of a drive path, which holds no `:`.
        command = command.replace('{SLASH_HOME}', re.sub(r'^([A-Za-z]):', r'/\1', home.as_posix()))
        data = {'tool_name': 'Bash', 'tool_input': {'command': command}}
        if event:
            data['hook_event_name'] = event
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
    f"timeout 30 {BOX} ls '*.log'",
    f'{FED} "python -"',
    f'{FED} "py -u - --count 3"',
    f'cat .tmp/job.py | timeout 7 {BOX} "python -"; cat .tmp/job.py | {BOX} "python -"',
    f'cat .tmp/job.py | timeout -k 2 7s {BOX} "python -" 2>&1 | head -20',
    f'{BOX} "git status" && {FED} "python -"',
    f'# run the job\n{FED} "python -"',
    f'{BOX} "~/.local/bin/claude.exe agents --json"',
    f'{BOX} "{{HOME}}/.local/bin/claude.exe agents --json"',
    f'{BOX} "env CLAUDE_CONFIG_DIR={{HOME}}/.claude-alt {{HOME}}/.local/bin/claude.exe auth status"',
    f'{BOX} "env CLAUDE_CONFIG_DIR={{HOME}}/.claude-alt {{HOME}}/.local/bin/claude.exe stop 1a2b3c4d"',
    # ssh starts in the home folder, so a relative path starts there.
    f'{BOX} ".local/bin/claude.exe agents --json"',
    f'{BOX} "rm .claude/session-mgr/resume-requests/1-0a.json.lock"',
])
def test_what_runs_unasked_here_runs_unasked_there(run, command):
    assert run(command)[0] == 'ALLOW'


SCP = 'scp -q -o BatchMode=yes'


@pytest.mark.parametrize('command, listed', [
    (f'{SSH} My_Box "git status"', 'my-box'),
    (f'{SSH} MY-BOX hostname', 'my-box'),
    (f'timeout 30 {SSH} me@my_box "git status" 2>&1 | head -5', 'me@my-box'),
    (f'{SSH} -t my_box', 'my-box'),
    (f'{SSH} -l me -J jump my_box ls', 'my-box'),
    (f'{SSH} My_User@BOX ls', 'My_User@box'),
    (f'{SCP} .tmp/job.py MY_BOX:.tmp/', 'my-box'),
])
def test_another_spelling_of_your_own_computer_is_blocked(run, command, listed, tmp_path):
    (tmp_path / 'config.json').write_text(json.dumps({'trusted_ssh_hosts': ['box', 'my-box']}))
    decision, out = run(command)
    assert decision == 'BLOCK'
    assert f'Write it as `{listed}`' in out


@pytest.mark.parametrize('host', ['my_box', 'other_box'])
def test_a_listed_or_unrelated_underscore_host_is_not_blocked(run, host, tmp_path):
    (tmp_path / 'config.json').write_text(json.dumps({'trusted_ssh_hosts': ['my-box', 'my_box']}))
    assert run(f'{SSH} {host} "git status"')[0] != 'BLOCK'


@pytest.mark.parametrize('command', [
    f'{SCP} .tmp/job.py me@box:Dev/repo/.tmp/job.py',
    'scp -p -P 22 -i key .tmp/job.py .tmp/note.md box:~/.tmp/',
    f'{SCP} .tmp/job.py box:.tmp',
    f'{SCP} -O .tmp/job.py box:.tmp/',
    f'{SCP} {{SLASH_HOME}}/Documents/a.txt box:.tmp/',
    f'{SCP} box:Documents/a.txt .tmp/a.txt',
    f'{SCP} ~/Documents/a.txt box:.tmp/',
    f'{SCP} box:Documents/a.txt ~/Downloads/',
    f'{SCP} box:{{HOME}}/Documents/a.txt .tmp/a.txt',
    f'{SCP} .tmp/job.py box:{{HOME}}/work/.tmp/job.py',
    f'{SCP} .tmp/job.py box:Downloads/',
    f'{SCP} box:work/.tmp/log.txt .tmp/log.txt',
    f"{SCP} 'box:~/work/.tmp/a.txt' box:work/.tmp/b.txt .tmp/",
    f'{SCP} -r .tmp box:.tmp/',
    f'{SCP} -O -r .tmp/ box:Downloads/trial',
    f'{SCP} -r box:work/.tmp/out/ .tmp/',
])
def test_scp_with_your_own_computer(run, command, tmp_path):
    # A remote source is judged as that path under this computer's home.
    (tmp_path / 'home' / 'work' / '.tmp').mkdir(parents=True)
    assert run(command)[0] == 'ALLOW'


@pytest.mark.parametrize('path', [
    '.tmp/a.md', 'a.md', '~/Downloads/a.md', '~/Documents/a.md', '~/a.md', '~/.bashrc', '~/.ssh/a', '~/tmp/a.md',
    '~/.claude/projects/p/a.md', '~/.claude/jobs/x/a.md', '~/.claude/settings.json', '/c/sc-nowhere/a.md',
])
def test_scp_gets_the_decision_cp_gets(run, path):
    assert run(f'scp box:.tmp/x.md {path}')[0] == run(f'cp .tmp/x.md {path}')[0]
    assert run(f'scp {path} box:.tmp/x.md')[0] == run(f'cp {path} .tmp/x.md')[0]
    assert run(f'scp -r box:.tmp/x.md {path}')[0] == run(f'cp -rL .tmp/x.md {path}')[0]
    assert run(f'scp -r {path} box:.tmp/x.md')[0] == run(f'cp -rL {path} .tmp/x.md')[0]


@pytest.mark.parametrize('command', ['scp -r box:work/.tmp/out/ .tmp/dest/', 'scp -r .tmp/out/ box:{WORK}/.tmp/dest/',
                                     "scp -r '.tmp\\out\\' box:{WORK}/.tmp/dest/"])
def test_a_trailing_slash_keeps_the_name_of_the_folder(run, command, tmp_path):
    # A link of that name in the destination leads outside every allowed place.
    dest = tmp_path / 'work' / '.tmp' / 'dest'
    dest.mkdir()
    try:
        os.symlink('/sc-nowhere', dest / 'out', target_is_directory=True)
    except OSError:
        pytest.skip('this account may not create links')
    assert run(command)[0] != 'ALLOW'


@pytest.mark.parametrize('dest', ['box:{HOME}/.claude/safe-compounds-config.json', 'box:.claude/safe-compounds-config.json',
                                  'box:.claude/'])
def test_scp_of_the_hooks_config(run, dest, tmp_path):
    (tmp_path / 'home' / '.claude').mkdir()
    (tmp_path / 'work' / '.tmp' / 'safe-compounds-config.json').write_text('{}\n')
    assert run(f'{SCP} .tmp/safe-compounds-config.json {dest}')[0] == 'ALLOW'


def test_cp_into_the_folder_of_the_hooks_config(run, tmp_path):
    (tmp_path / 'home' / '.claude').mkdir()
    assert run('cp -p .tmp/safe-compounds-config.json ~/.claude/')[0] == 'ALLOW'


def test_cp_onto_a_linked_config(run, tmp_path):
    (tmp_path / 'home' / '.claude').mkdir()
    real = tmp_path / 'plain' / 'synced.json'
    real.write_text('{}\n')
    try:
        os.symlink(real, tmp_path / 'home' / '.claude' / 'safe-compounds-config.json')
    except OSError:
        pytest.skip('this account may not create links')
    assert run('cp .tmp/note.md ~/.claude/safe-compounds-config.json')[0] == 'ALLOW'


def test_an_scp_of_a_drive_letter_file_names_the_form_that_works(run):
    decision, out = run(f"{SCP} 'C:\\work\\a.txt' box:.tmp/")
    assert decision == 'BLOCK' and '/c/work/a.txt' in out


@pytest.mark.parametrize('command', [
    f'{SCP} -r .tmp box:linktest',
    f'{SCP} -r .tmp box:~/linktest',
    f'{SCP} -r .tmp box:{{HOME}}/linktest',
    f'{SCP} .tmp/job.py box:job.py',
    f'{SCP} .tmp/job.py box:',
    f'{SCP} .tmp/job.py .tmp/note.md box:~/',
])
def test_a_scratch_copy_to_a_new_name_in_the_home_folder_names_tmp(run, command):
    decision, out = run(command)
    assert decision == 'BLOCK' and 'box:.tmp/' in out


@pytest.mark.parametrize('command', [
    f'{SCP} .tmp/job.py box:Documents',
    f'{SCP} .tmp/job.py box:.newrc',
    f'{SCP} .tmp/job.py box:newdir/job.py',
    f'{SCP} .tmp/job.py box:newdir/',
    f'{SCP} {{SLASH_HOME}}/Documents/a.txt box:a.txt',
    f'{SCP} .tmp/job.py {{SLASH_HOME}}/Documents/a.txt box:',
])
def test_other_copies_into_the_home_folder_there_prompt(run, command):
    assert run(command)[0] not in ('ALLOW', 'BLOCK')


def test_a_copy_to_the_folder_the_session_is_in_prompts(run, monkeypatch, tmp_path):
    (tmp_path / 'home' / '.tmp').mkdir()
    (tmp_path / 'home' / '.tmp' / 'job.py').write_text('print(1)\n')
    monkeypatch.setenv('CLAUDE_CWD', str(tmp_path / 'home' / 'Documents'))
    assert run(f'{SCP} {{SLASH_HOME}}/.tmp/job.py box:Documents')[0] not in ('ALLOW', 'BLOCK')


def test_a_block_of_the_cp_here_gives_its_reason(run):
    assert 'temp folder in the home folder' in run('scp box:.tmp/x.md ~/tmp/a.md')[1]


PACK = 'tar -C .tmp -cf - job.py'
THEN_RUN = f'{BOX} python -B job.py 2>&1 | tail -30'


@pytest.mark.parametrize('command', [
    f'{PACK} | {BOX} tar -xf - && {THEN_RUN}',
    f'{PACK} | {BOX} tar xzf -',
    f'{BOX} "tar -xf a.tar"',
    f"{PACK} | {BOX} 'rm -f .tmp/*.pyc && tar -xf -'",
    f'{PACK} | {BOX} "mkdir -p .tmp/job && timeout 60 tar -xf -"',
])
def test_unpacking_into_the_home_folder_there_is_blocked(run, command):
    decision, out = run(command)
    assert decision == 'BLOCK' and 'tar -C .tmp -xf -' in out


@pytest.mark.parametrize('command', [
    f'{PACK} | {BOX} tar -C .tmp -xf -',
    f'{PACK} | {BOX} tar -xf - -C .tmp',
    f'{PACK} | {BOX} tar -tf -',
])
def test_a_named_folder_or_a_listing_there_runs_unasked(run, command):
    assert run(command)[0] == 'ALLOW'


@pytest.mark.parametrize('command', [
    f'{PACK} | {BOX} tar -C Documents -xf -',
    f'{PACK} | {BOX} tar -xOf -',
    f'{PACK} | {BOX} "cd Documents && tar -xf -"',
    f"{PACK} | {BOX} 'cd .tmp/job-* && tar -xf -'",
    f"{PACK} | {BOX} '(cd .tmp/job-* && tar -xf -)'",
])
def test_other_unpacking_there_gets_no_folder_block(run, command):
    decision, out = run(command)
    assert decision != 'ALLOW' and 'unpacks into the home folder' not in out


def test_an_outgoing_scp_writes_nothing_here(run, monkeypatch, tmp_path):
    monkeypatch.setenv('CLAUDE_CWD', str(tmp_path / 'home' / '.claude' / 'jobs' / 'x'))
    assert run('scp report.md box:.tmp/')[0] != 'BLOCK'


@pytest.mark.parametrize('command', [
    f'{SCP} .tmp/job.py other:.tmp/job.py',
    f'{SCP} .tmp/job.py box:Documents/job.py',
    f'{SCP} .tmp/job.py box:.ssh/config',
    f'{SCP} .tmp/job.py box:/c/work/.tmp/job.py',
    f'{SCP} .tmp/job.py box:.tmp/../.bashrc',
    f'{SCP} .tmp/job.py /c/sc-nowhere/job.py box:.tmp/',
    f"{SCP} '~/.tmp/a' box:.tmp/a",
    f"{SCP} .tmp/job.py 'box:.tmp/$TOKEN'",
    f'{SCP} .tmp/job.py box:.tmp/$TOKEN',
    f"{SCP} '.tmp/*' box:.tmp/",
    # Outside every temp folder and work tree.
    f'{SCP} /c/sc-nowhere/job.py box:.tmp/job.py',
    f'{SCP} .tmp/../../plain/job.py box:.tmp/job.py',
    f'{SCP} {{SLASH_HOME}}/.ssh/id_rsa box:.tmp/key',
    f'{SCP} ~/.ssh/id_rsa box:.tmp/key',
    f'{SCP} {{SLASH_HOME}}/.ssh/.tmp/key box:.tmp/key',
    # A folder that is, or holds, a credential store.
    f'{SCP} -r {{SLASH_HOME}}/.ssh box:.tmp/',
    f'{SCP} -r ~ box:.tmp/',
    f'{SCP} -r box:.ssh .tmp/',
    f'{SCP} -r box:. .tmp/',
    f'{SCP} -r box: .tmp/',
    'scp -o ProxyCommand=calc .tmp/job.py box:.tmp/job.py',
    'scp -S calc .tmp/job.py box:.tmp/job.py',
    'scp -F my.conf .tmp/job.py box:.tmp/job.py',
    f'{SCP} box:.ssh/id_rsa .tmp/key',
    # A credential store, though a `.tmp` folder is a trusted location.
    f'{SCP} box:.ssh/.tmp/key .tmp/key',
    f'{SCP} box:work/.tmp/log.txt /c/sc-nowhere/log.txt',
    f'{SCP} box:.tmp/a box:.tmp/b',
    f'{SCP} .tmp/job.py .tmp/copy.py',
    # scp reads an option after the first file as one more file.
    f'{SCP} .tmp/job.py -i key box:.tmp/',
    f'{SCP} box:work/.tmp/.bashrc .tmp/ -i {{SLASH_HOME}}',
    'scp .tmp/job.py -q box:.tmp/',
    # Git's scp reads a drive letter as a host name.
    f"{SCP} '{{NATIVE_HOME}}/Documents/a.txt' box:.tmp/",
    f"{SCP} box:Documents/a.txt '{{NATIVE_HOME}}/Downloads/'",
    f'{SCP} C:/sc/.tmp/job.py box:.tmp/',
])
def test_scp_that_prompts(run, command, tmp_path):
    (tmp_path / 'home' / 'work' / '.tmp').mkdir(parents=True)
    assert run(command)[0] != 'ALLOW'


NO_HOST_CHECK = '-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null'


@pytest.mark.parametrize('command, decision', [
    (f'scp {NO_HOST_CHECK} .tmp/job.py localhost:.tmp/', 'ALLOW'),
    (f'scp {NO_HOST_CHECK} localhost:work/.tmp/log.txt .tmp/log.txt', 'ALLOW'),
    (f'scp {NO_HOST_CHECK} .tmp/job.py box:.tmp/', 'PROMPT'),
    (f'scp {NO_HOST_CHECK} box:.tmp/a localhost:.tmp/b .tmp/', 'PROMPT'),
])
def test_scp_skips_the_host_key_check_only_to_this_computer(run, command, decision, tmp_path):
    (tmp_path / 'home' / 'work' / '.tmp').mkdir(parents=True)
    assert run(command)[0] == decision


@pytest.mark.parametrize('host, decision', [('localhost', 'ALLOW'), ('box', 'PROMPT')])
def test_a_scratch_known_hosts_file_is_only_for_this_computer(run, host, decision):
    command = f'ssh -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile=.tmp/known_hosts {host} "git status"'
    assert run(command)[0] == decision


# Neither copy lands where the hook can settle the run.
TEE = f"cat .tmp/job.py | {BOX} 'tee work/job.py'"
RUN = f"{BOX} 'python work/job.py'"


@pytest.mark.parametrize('command', [
    f'{TEE}; {RUN}',
    f'{TEE} | wc -c && timeout 60 {SSH} box "AppData/Local/Python/bin/python.exe work/job.py; cat notes*"',
    f"cat .tmp/job.py | timeout 20 {BOX} 'tee ~/work/job.py'; {BOX} 'python -u ./work/job.py --count 3'",
    f"cat .tmp/job.py | {BOX} 'tee $HOME/work/job.py >/dev/null; python work/job.py'",
    f'{SCP} .tmp/job.py me@box:work/a.py; {BOX} "python work/a.py"',
    f'{SCP} .tmp/job.py box:work; {BOX} "python work/job.py"',
    f'{SCP} .tmp/job.py box:work/; {BOX} "py work/job.py"',
    f'{SCP} .tmp/job.py box:~/; {BOX} "python job.py"',
])
def test_a_copy_then_run_that_would_prompt_is_blocked(run, command, tmp_path):
    # Places already in the home folder, so no block for creating one comes first.
    (tmp_path / 'home' / 'work').mkdir()
    (tmp_path / 'home' / 'job.py').write_text('print(1)\n')
    # An allow rule may still run it before any prompt.
    assert run(command)[0] not in ('ALLOW', 'BLOCK')
    decision = json.loads(run(command, 'PermissionRequest')[1])['hookSpecificOutput']['decision']
    assert decision['behavior'] == 'deny'
    assert 'python -' in decision['message'] and 'run it in the next' in decision['message']


@pytest.mark.parametrize('command', [
    TEE,
    RUN,
    f"{TEE}; {BOX} 'python work/other.py'",
    f"{TEE}; {SSH} other 'python work/job.py'",
    f"{RUN}; {TEE}",
])
def test_no_copy_then_run_block(run, command):
    assert 'runs it there' not in run(command, 'PermissionRequest')[1]


def test_a_copy_then_run_the_hook_approves_stays_approved(run):
    command = f"cat .tmp/job.py | {BOX} 'tee {{WORK}}/.tmp/job.py'; {BOX} 'python {{WORK}}/.tmp/job.py'"
    assert run(command)[0] == 'ALLOW'
    # An unrelated part that prompts leaves the approved copy and run unblocked.
    assert 'runs it there' not in run(f'{command}; {BOX} "shutdown -r now"', 'PermissionRequest')[1]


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
    f'{BOX} "python -m py_spy dump --pid 1"',
    f'{BOX} "tofu -chdir={{WORK}} test"',
    # `-execdir` would run the name from another folder.
    f'{BOX} "find . -execdir .local/bin/claude.exe agents --json \';\'"',
    # A home-relative name passes only in the forms the full path passes in.
    f'{BOX} ".local/bin/claude.exe purge --all --yes"',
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


@pytest.mark.parametrize('command', [
    f'{BOX} "claude plugin marketplace update rrrutledge-claude-code-plugins"',
    f'{BOX} "claude plugin update mytool@rrrutledge-claude-code-plugins --scope user"',
])
def test_an_own_marketplace_update_is_sent_to_the_ship_script(run, command):
    decision, out = run(command)
    assert decision == 'BLOCK'
    assert '--sync-only --host <host>' in out


@pytest.mark.parametrize('command', [
    f'{BOX} "powershell -NoProfile -Command \\"\\$o=1; \\$o\\""',
    f"{BOX} 'powershell -NoProfile -Command \"$o=1\"'",
    f'timeout 30 {BOX} "powershell -NoProfile -Command \\"\\$o=1\\""',
])
def test_a_dollar_sent_as_text_is_judged_there(run, command):
    decision, out = run(command)
    assert decision == 'BLOCK'
    assert 'python -' in out


@pytest.mark.parametrize('command', [
    f'{BOX} "git log \\$HOME"',
    f"{BOX} 'git log $HOME'",
    f"timeout 30 {BOX} 'git log $HOME'",
])
def test_a_dollar_sent_as_text_passes_what_passes_here(run, command):
    assert run(command)[0] == 'ALLOW'


@pytest.mark.parametrize('command', [
    # This shell fills these in.
    f'{BOX} "git log $HOME"',
    f'{BOX} "git log ${{ANTHROPIC_API_KEY}}"',
    f'timeout 30 {BOX} "git log $HOME"',
    f'timeout 30 {BOX} "echo ${{ANTHROPIC_API_KEY}}"',
    # ssh fills this one in itself.
    "ssh -i '${KEYDIR}/id' me@box \"git status\"",
    # The other computer's value is unknown.
    f"{BOX} 'python ${{SCRIPTS}}/job.py'",
])
def test_a_filled_in_variable_prompts(run, monkeypatch, tmp_path, command):
    monkeypatch.setenv('SCRIPTS', (tmp_path / 'work' / '.tmp').as_posix())
    assert run(command)[0] == 'PROMPT'


@pytest.mark.parametrize('command', [
    # The other computer runs or fills in what the written text only names.
    f'timeout 30 {BOX} "echo \\"\\$(rm -rf Documents)\\""',
    f'timeout 30 {BOX} "echo \\$ANTHROPIC_API_KEY"',
    f'timeout 30 {BOX} "echo \\`shutdown /s\\`"',
    f"timeout 30 {BOX} echo $' hi\\nshutdown /s'",
    f"{FED} 'python - $HOME'",
    f"timeout 30 {BOX} rm '.tmp/*'",
])
def test_judged_text_is_the_text_sent(run, command):
    assert run(command)[0] != 'ALLOW'


def test_a_feed_leaves_another_call_judged_as_usual(run):
    assert run(f'{FED} "python -" && {BOX} "git log \\$HOME"')[0] == 'ALLOW'


def test_a_configured_folder_variable_expands_for_a_remote_call(monkeypatch):
    from safe_compounds import paths
    monkeypatch.setenv('SAFE_COMPOUNDS_REMOTE', '1')
    monkeypatch.setenv('DEV', '/dev-root')
    assert paths._expand_vars('$DEV/x', from_config=True) == '/dev-root/x'
    assert paths._expand_vars('$DEV/x') == '$$DEV/x'


@pytest.mark.parametrize('command', [f'{SSH} me@other "git status"', f'cat .tmp/job.py | {SSH} me@other "python -"'])
def test_an_unlisted_host_prompts(run, command):
    assert run(command)[0] == 'PROMPT'


@pytest.mark.parametrize('command', [
    f'{BOX} "git status; echo rc=$?"',
    f'{BOX} "git status && echo $?"',
    f'timeout 30 {BOX} "git status; echo $?"',
    f'git status; {BOX} "git status; echo $?" | head -5',
    f'{BOX} "ls $HOME; echo $?"',
    f'MSYS_NO_PATHCONV=1 {BOX} "git status; echo $?"',
    f'{{ {BOX} "git status; echo $?"; }}',
])
def test_a_status_this_shell_fills_in_is_blocked(run, command):
    decision, out = run(command)
    assert decision == 'BLOCK'
    assert 'fills in the `$?`' in out


@pytest.mark.parametrize('command', [
    f'{BOX} "git status; echo rc=\\$?"',
    f"{BOX} 'git status; echo rc=$?'",
])
def test_a_status_sent_as_written_runs_unasked(run, command):
    assert run(command)[0] == 'ALLOW'


@pytest.mark.parametrize('command', [
    f'{BOX} "echo $?"',
    f'{BOX} "echo $? | cat"',
    f'{BOX} "git status"; echo $?',
    f'{SSH} me@other "git status; echo $?"',
    f'{BOX} "git status; echo $$?"',
    f'{BOX} "\necho $?\n"',
    f'{BOX} "# check\necho $?"',
])
def test_other_statuses_are_not_blocked(run, command):
    assert 'fills in the `$?`' not in run(command)[1]


@pytest.fixture
def on_path(run, tmp_path, monkeypatch):
    """`run`, with two folders in the home folder added to PATH."""
    home = tmp_path / 'home'
    added = [str(home / '.local' / 'bin'), str(home / 'py' / 'bin')]
    monkeypatch.setenv('PATH', os.pathsep.join([*added, os.environ['PATH']]))
    return run


@pytest.mark.parametrize('command', [
    f"{BOX} 'export PATH=\"$HOME/.local/bin:$HOME/py/bin:$PATH\"; python --version; command -v claude'",
    f"{BOX} 'export PATH=\"$HOME/py/bin:$PATH\"; python {{WORK}}/.tmp/job.py'",
    f'{BOX} "{{HOME}}/py/bin/python.exe {{WORK}}/.tmp/job.py"',
    f'{BOX} "~/py/bin/python3 {{WORK}}/.tmp/job.py --count 3"',
    f'{FED} "{{HOME}}/py/bin/python.exe - .claude-backup"',
    # ssh starts in the home folder, so a relative path starts there.
    f'{BOX} "py/bin/python.exe {{WORK}}/.tmp/job.py"',
    f'{BOX} "./py/bin/python3 {{WORK}}/.tmp/job.py"',
    f'{FED} "py/bin/python.exe - .claude-backup"',
])
def test_a_folder_on_path_here_counts_there(on_path, command):
    assert on_path(command)[0] == 'ALLOW'


@pytest.mark.parametrize('command', [
    f"{BOX} 'export PATH=\"$HOME/new/bin:$PATH\"; python --version'",
    f'{BOX} "{{HOME}}/new/bin/python.exe {{WORK}}/.tmp/job.py"',
    f'{BOX} "new/bin/python.exe {{WORK}}/.tmp/job.py"',
    f'{BOX} "py/bin/../bin/python.exe {{WORK}}/.tmp/job.py"',
    # Another folder than home would hold another file.
    f'{BOX} "env -C Downloads py/bin/python.exe {{WORK}}/.tmp/job.py"',
    f'{BOX} "find . -execdir py/bin/python.exe {{WORK}}/.tmp/job.py \';\'"',
    f'{BOX} "{{HOME}}/py/bin/other.exe {{WORK}}/.tmp/job.py"',
    f'{BOX} "{{HOME}}/py/bin/python.exe {{PLAIN}}/job.py"',
])
def test_a_folder_off_path_over_ssh_prompts(on_path, command):
    assert on_path(command)[0] == 'PROMPT'


@pytest.mark.parametrize('command', [
    f'{BOX} "{{HOME}}/AppData/Local/Python/bin/python.exe {{WORK}}/.tmp/job.py"',
    f'{BOX} "AppData/Local/Python/bin/python.exe {{WORK}}/.tmp/job.py"',
    f'{FED} "{{HOME}}/AppData/Local/Python/bin/python.exe -"',
    f'{FED} "AppData/Local/Python/bin/python.exe -"',
])
def test_the_per_user_python_counts_there_off_path(on_path, command):
    assert on_path(command)[0] == 'ALLOW'


@pytest.mark.parametrize('command', [
    f'{BOX} "{{HOME}}/AppData/Local/Python/bin/pip.exe list"',
    f'{BOX} "{{HOME}}/AppData/Local/Python/bin/../bin/python.exe {{WORK}}/.tmp/job.py"',
    f'{BOX} "{{HOME}}/AppData/Local/Python/python.exe {{WORK}}/.tmp/job.py"',
    f'{BOX} "{{HOME}}/AppData/Local/Python/bin/python.exe {{PLAIN}}/job.py"',
    # On this computer the folder has to be on PATH.
    '{HOME}/AppData/Local/Python/bin/python.exe .tmp/job.py',
])
def test_only_the_per_user_python_itself_counts_off_path(on_path, command):
    assert on_path(command)[0] == 'PROMPT'


def test_a_local_python_on_path_by_full_path_is_judged_as_python(on_path):
    assert on_path('{HOME}/py/bin/python.exe .tmp/job.py')[0] == 'ALLOW'


def test_a_relative_python_after_a_folder_change_is_refused(on_path):
    assert on_path(f'{BOX} "pushd Downloads && py/bin/python.exe {{WORK}}/.tmp/job.py"')[0] == 'BLOCK'


def test_a_fed_relative_python_is_judged_from_the_home_folder(on_path, tmp_path, monkeypatch):
    """A file at the same relative path in this session's folder, on PATH here,
    says nothing about the one in the home folder there."""
    python = tmp_path / 'work' / 'venv' / 'python.exe'
    python.parent.mkdir(parents=True)
    python.write_text('', encoding='utf-8')
    python.chmod(0o755)
    monkeypatch.setenv('PATH', os.pathsep.join([str(python.parent), os.environ['PATH']]))
    assert on_path(f'{FED} "venv/python.exe -"')[0] == 'PROMPT'


def test_only_home_may_be_filled_into_an_exported_path(on_path, tmp_path, monkeypatch):
    """A variable naming a folder on PATH still isn't approved, since the
    value of a variable other than HOME can hold a `:` that bash splits."""
    monkeypatch.setenv('TOOLS', str(tmp_path / 'home' / 'py' / 'bin'))
    assert on_path('export PATH="$HOME/py/bin:$PATH"; ls')[0] == 'ALLOW'
    assert on_path('export PATH="$TOOLS:$PATH"; ls')[0] != 'ALLOW'


def test_a_full_python_path_passes_when_it_is_the_python_here(tmp_path, monkeypatch):
    from safe_compounds import enforce, ssh_hosts
    monkeypatch.setattr(ssh_hosts, '_judge', lambda command: ('allow', None) if command.startswith('py C:/w/job.py') else (None, None))
    monkeypatch.setattr(ssh_hosts, '_fed_files', {'C:/w/job.py'})
    monkeypatch.setattr(enforce, 'detect_full_path_program', lambda command: (command.split()[0], 'py'))
    assert ssh_hosts.is_remote_command_ok('C:/here/python.exe - --count 3', ('box',))
    monkeypatch.setattr(enforce, 'detect_full_path_program', lambda command: None)
    assert not ssh_hosts.is_remote_command_ok('C:/here/python.exe - --count 3', ('box',))


def test_a_file_fed_to_py_3_is_judged_as_that_file(monkeypatch):
    from safe_compounds import ssh_hosts
    monkeypatch.setattr(ssh_hosts, '_fed_files', {'C:/w/job.py'})
    assert ssh_hosts._as_local_calls('py -3 -I -') == ['py -3 -I C:/w/job.py']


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
    ('time cat a.py | ssh box "python -"', {'a.py'}),
    ('echo x | ssh box "python job.py"', None),
    ('cat a.py | ssh box "python -" | tee out.txt', None),
    ('cat a.py | ssh box "python -" | python .tmp/compare.py', {'a.py'}),
    ('cat a.py | ssh box "python -" | rm a.py', None),
])
def test_only_one_plain_cat_names_a_feed(tmp_path, monkeypatch, command, files):
    from safe_compounds import ssh_hosts
    monkeypatch.setenv('CLAUDE_CWD', str(tmp_path))
    ssh_hosts.note_feeds(command)
    assert ssh_hosts._fed_files == (files if files is None else {str(tmp_path / name) for name in files})


@pytest.mark.parametrize('command, alone', [
    ('time timeout 55 ssh box "git status" | tail -c 100', True),
    ('time -p ssh box "git status"', True),
    ("time echo '{}' | timeout 55 ssh box \"python job.py\"", True),
    ('ssh box "python job.py" | python compare.py', True),
    ("echo '{}' | jq -c . | ssh box \"python job.py\"", True),
    ('ssh box "python job.py" | timeout 5 python compare.py | tee out.txt', True),
    # Another part may change a file before the other computer reads it.
    ('python write.py; ssh box "python job.py"', False),
    ('python make.py | ssh box "python job.py"', False),
    ('ssh box "git status" | xargs ssh box rm', False),
    ('ssh box "git status" | timeout 5 ssh box "rm x"', False),
    ('ssh box "git status" | find . -exec scp {} box:x ";"', False),
    ('ssh box "git status" | tail; rm x', False),
    ('ssh box "git status"; ssh box "git log"', False),
])
def test_only_what_may_change_a_file_there_stops_the_asking(tmp_path, monkeypatch, command, alone):
    from safe_compounds import ssh_hosts
    monkeypatch.setenv('CLAUDE_CWD', str(tmp_path))
    ssh_hosts.note_feeds(command)
    assert ssh_hosts._ssh_alone is alone
