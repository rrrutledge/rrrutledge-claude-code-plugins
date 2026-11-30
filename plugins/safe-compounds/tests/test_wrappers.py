import os

import pytest

from safe_compounds import ai, writes
from safe_compounds.approve import is_segment_trusted
from safe_compounds.commands import is_output_redirection_safe, is_start_safe, is_unknown_command_safe
from safe_compounds.enforce import enforce_bash
from safe_compounds.trust import SHELL_BUILTINS, TRUSTED_COMMANDS

# Names a machine's learned store or settings can add, which must not let a
# wrapper or keyword through.
TRUSTED = SHELL_BUILTINS | TRUSTED_COMMANDS | {'bash', 'sh', 'time', 'pwsh', 'npx', 'tar', 'zip'}


@pytest.fixture(autouse=True)
def cwd(tmp_path, monkeypatch):
    (tmp_path / '.git').mkdir()
    monkeypatch.setenv('CLAUDE_CWD', str(tmp_path))
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.mark.parametrize('command', [
    'timeout 5 gh repo delete owner/repo --yes',
    'timeout 60 git push --force origin main',
    'env git reset --hard',
    'env cp a.txt /etc/a.txt',
    'exec cp a.txt /etc/a.txt',
    'command cp a.txt /etc/a.txt',
    'nohup cp a.txt /etc/a.txt',
    'nice -n 5 cp a.txt /etc/a.txt',
    'time cp a.txt /etc/a.txt',
    'timeout -vs KILL 60 cp a.txt /etc/a.txt',
    'env pwsh -c "Remove-Item x"',
    'timeout 10 pwsh -c "Remove-Item x"',
    'env python -c "print(1)"',
    'env ./x.cmd',
    'ENV ./x.cmd',
    'env -S"git push --force" x',
    "env -iS'git push --force origin main'",
    'env --split-string=x ls',
    'env -C /tmp ls',
    'env -iC /tmp ls',
    'timeout /t 5',
    'env timeout 5 git reset --hard',
    'env /usr/bin/timeout 5 git reset --hard',
    'then timeout 5 git reset --hard',
    'env a.b=1 gcloud projects list',
])
def test_wrapper_judges_what_it_runs(command):
    assert is_segment_trusted(command, TRUSTED) is False


@pytest.mark.parametrize('command', [
    'env', 'env -i ls', 'env FOO=1 ls -la', 'timeout 60 git status', 'timeout .5 git status',
    'timeout --signal=KILL 5 ls', 'timeout -vs KILL 60 git status', 'command -v git',
    'exec ls', 'time git log -1', 'nice -n 5 git status', 'then timeout 5 git status',
])
def test_wrapper_around_a_safe_command_is_approved(command):
    assert is_segment_trusted(command, TRUSTED) is True


@pytest.mark.parametrize('command, approved', [
    ('xargs', True),
    ('xargs grep foo', True),
    ('xargs -rn 1 grep foo', True),
    ('xargs -I{} grep foo {}', True),
    ('xargs -I {} grep foo {}', True),
    ('xargs -0 wc -l', True),
    ('xargs rm', False),
    ('xargs git status', False),
    ('xargs tar -xf a.tar -C /etc', False),
    ('xargs -I {} cp {} .tmp/', False),
    ('xargs pwsh -c "Remove-Item x"', False),
    ('xargs env rm', False),
    ('xargs timeout 5 rm', False),
    ('xargs -I cat cat', False),
    ('xargs -I{} {} x', False),
    ('xargs sort -o /etc/passwd', False),
    ('xargs gcloud projects list', False),
])
def test_xargs_runs_only_read_only_commands(command, approved):
    assert is_segment_trusted(command, TRUSTED) is approved


@pytest.mark.parametrize('command, approved', [
    ('find . -name x', True),
    ('find . -name "*.py" -exec grep -l foo {} +', True),
    ('find . -exec grep foo {} ;', True),
    ('find . -name x -exec cp {} /etc/', False),
    ('find . -exec rm {} ;', False),
    ('find . -execdir rm {} ;', False),
    ('find . -ok rm {} ;', False),
    ('find . -exec env rm {} ;', False),
    ('find . -exec grep foo {} ; -exec rm {} ;', False),
    ('find . -exec', False),
    ('env find . -exec rm {} ;', False),
    ('find . -exec gcloud projects list ;', False),
])
def test_find_judges_what_it_runs(command, approved):
    assert is_segment_trusted(command, TRUSTED) is approved


@pytest.mark.parametrize('command', [
    'bash -c "rm -rf ~/Documents"', 'sh -c ls', 'bash', 'bash -lc ls', 'zsh -c ls', 'bash.exe -c ls',
    'env bash -c ls', 'timeout 5 sh -c ls',
])
def test_shell_prompts_even_when_learned(command):
    assert is_segment_trusted(command, TRUSTED) is False


@pytest.mark.parametrize('command', [
    'case x in x) tar -xf a.tar -C /etc', 'case x in x) cp a.txt /etc/a.txt',
])
def test_case_prompts(command):
    assert is_segment_trusted(command, TRUSTED) is False


@pytest.mark.parametrize('command', [
    'echo hi; cd ~; tar -xf a.tar',
    'echo hi; cd ~; cp a.txt b.txt',
    'echo hi && cd /c/Windows && mv a.txt b.txt',
    'git status || cd ~; cp a b',
    'cd ~ || true; cp a b',
    'ls; pushd /etc; cp a b',
    'ls; (cd /etc && cp a b)',
])
def test_cd_anywhere_before_more_commands_is_blocked(command):
    assert 'BLOCKED: "' in (enforce_bash(command) or '')


@pytest.mark.parametrize('command', ['ls; cd /etc', 'git status && cd ~'])
def test_trailing_cd_is_not_blocked(command):
    assert enforce_bash(command) is None


def test_cd_to_the_working_directory_is_not_blocked(cwd):
    assert enforce_bash(f'ls; cd {cwd.as_posix()}; ls') is None


@pytest.mark.parametrize('command', [
    'tar -czf .tmp/k.tgz -C ~ .',
    'zip -r .tmp/k.zip ~/.ss*',
    'zip -r .tmp/k.zip ~',
    'cp -r ~ .tmp/home',
    'cp -r ~/.ss* .tmp/',
    'cp -r ~/.* .tmp/',
    'cp ~/.ssh/id_rsa .tmp/',
    'cp -r ~/Documents .tmp/docs',
    'cp ~/D*/PowerShell/profile.ps1 .tmp/',
])
def test_source_that_takes_in_a_credential_folder_prompts(command):
    assert is_segment_trusted(command, TRUSTED) is False


@pytest.mark.parametrize('command', [
    'cp ~/Documents/report.pdf .tmp/', 'cp ~/Downloads/*.pdf .tmp/', 'zip -r .tmp/k.zip src',
])
def test_ordinary_source_is_approved(command):
    assert is_segment_trusted(command, TRUSTED) is True


def test_write_climbing_out_of_tmp_is_judged_where_it_lands():
    home = os.path.expanduser('~')
    assert writes.decide_write_edit(os.path.join(home, '.tmp', '..', '.bashrc'))[0] == 'prompt'
    assert writes.decide_write_edit('C:/Windows/.tmp/../evil.txt')[0] == 'prompt'


def test_write_inside_tmp_is_approved(cwd):
    assert writes.decide_write_edit('.tmp/a/../b.txt') == ('allow', None)
    assert writes.decide_write_edit(os.path.join(os.path.expanduser('~'), 'x', '.tmp', 'y.txt')) == ('allow', None)


def test_redirect_climbing_out_of_tmp_is_judged_where_it_lands():
    assert is_output_redirection_safe('echo hi > /c/Windows/.tmp/../evil.txt') is False
    assert is_output_redirection_safe('echo hi > ../../evil.txt') is False
    assert is_output_redirection_safe('echo hi > .tmp/out.txt') is True
    assert is_output_redirection_safe('echo hi > /dev/null') is True


@pytest.mark.parametrize('word', ['if', 'then', 'case', 'while', 'function', 'time'])
def test_shell_keyword_is_never_asked_about_or_learned(word, monkeypatch):
    monkeypatch.setattr(ai, 'call_ai', lambda prompt: pytest.fail('AI asked about a keyword'))
    assert is_unknown_command_safe(word, f'{word} rm -rf ~') is False


@pytest.mark.parametrize('command, approved', [
    ('start ./build.bat a.txt', False),
    ('start evil.exe report.docx', False),
    ('start //b evil.exe report.pdf', False),
    ('start page.html //node evil.exe', False),
    ('start //min report.docx', True),
    ('start "" report.docx', True),
])
def test_start_judges_what_it_launches(command, approved):
    assert is_start_safe(command) is approved


@pytest.mark.parametrize('command, approved', [
    ('explorer', True), ('explorer .', True), ('explorer report.pdf', True),
    ('explorer /select,C:\\x\\report.pdf', True), ('explorer /select,C:\\x\\evil.bat', False),
    ('explorer evil.exe', False), ('explorer a.txt b.txt', False),
    ('explorer evil.exe,report.pdf', False), ('Explorer evil.exe', False),
])
def test_explorer_judges_what_it_opens(command, approved):
    assert is_segment_trusted(command, TRUSTED) is approved
