import os

import pytest

from safe_compounds import ai, enforce, writes
from safe_compounds.approve import has_own_checker, is_segment_trusted
from safe_compounds.commands import is_output_redirection_safe, is_start_safe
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


def test_env_chdir_blocks_are_judged_from_that_folder(cwd, monkeypatch):
    (cwd / 'sub').mkdir()
    monkeypatch.setattr(enforce, 'enforce_bash', lambda command: os.environ['CLAUDE_CWD'])
    message = enforce._block_from_folder('ls', 'sub')
    assert str(cwd / 'sub').replace('\\', '/') in message.replace('\\', '/')
    assert os.environ['CLAUDE_CWD'] == str(cwd)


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
    'env FOO=1 ls -la',
    'env GIT_SSH_COMMAND=evil git fetch',
    'timeout 5 env PATH=.tmp git status',
    'nice env PATH=.tmp git status',
    'env -u {X,./evil.cmd} ls',
    'env -u -u /c/Users/someone/Downloads/evil.exe git status',
    'ENV.EXE git reset --hard',
])
def test_wrapper_judges_what_it_runs(command):
    assert is_segment_trusted(command, TRUSTED) is False


@pytest.mark.parametrize('command', [
    'env', 'env -i ls', 'timeout 60 git status', 'timeout .5 git status',
    'timeout --signal=KILL 5 ls', 'timeout -vs KILL 60 git status', 'command -v git',
    'exec ls', 'time git log -1', 'nice -n 5 git status', 'then timeout 5 git status',
])
def test_wrapper_around_a_safe_command_is_approved(command):
    assert is_segment_trusted(command, TRUSTED) is True


@pytest.mark.parametrize('command', [
    'ls -la', 'git status', 'git log -1', 'git push --force origin main', 'git push origin --delete feat',
    'cp a.txt /etc/a.txt', 'rm -rf /etc', 'pwsh -c "Remove-Item x"', 'python -c "print(1)"', 'bash',
    'tofu fmt -check', 'tofu apply', 'tofu show -json plan.out', 'gh repo delete owner/repo --yes',
    'env -C .tmp git status', 'xargs rm', 'find . -exec cp {} /etc ;', './x.cmd', 'cmd //c dir',
])
def test_mise_exec_is_judged_like_any_wrapper(command):
    wrapped = f'timeout 5 {command}'
    for mise in (f'mise x -- {command}', f'mise exec -- {command}'):
        assert is_segment_trusted(mise, TRUSTED) is is_segment_trusted(wrapped, TRUSTED)
        assert enforce_bash(mise) == enforce_bash(wrapped)


@pytest.mark.parametrize('command', [
    'mise x -c "ls"', 'mise x -C /etc -- ls', 'mise x node@20 -- ls', 'mise x ls', 'mise exec --raw -- ls',
    'mise -C /etc x -- ls', 'mise -y exec -- ls',
])
def test_other_mise_exec_forms_prompt(command):
    assert is_segment_trusted(command, TRUSTED) is False


@pytest.mark.parametrize('command', ['mise x -- ls', 'mise exec -- git status', 'timeout 5 mise x -- ls'])
def test_mise_exec_around_a_safe_command_is_approved(command):
    assert is_segment_trusted(command, TRUSTED) is True


def test_mise_keeps_rules_for_its_other_subcommands():
    assert has_own_checker('mise') is False


@pytest.mark.parametrize('command', [
    'env -C .tmp node step.js --port=9222',
    'env --chdir=.tmp python step.py a b',
    'env --chdir .tmp python3 -u sub/step.py',
    'env -C C:/Windows node {cwd}/.tmp/step.js',
    'then env -C .tmp node step.js',
])
def test_env_chdir_running_a_trusted_script_is_approved(command, cwd):
    assert is_segment_trusted(command.format(cwd=cwd.as_posix()), TRUSTED) is True


@pytest.mark.parametrize('command', [
    'env -C .tmp pytest',
    'env -C .tmp python -m pytest -q',
    'env -C .tmp python -m pytest -q -n 8',
    'env --chdir=.tmp python3 -B -m pytest suite/test_a.py::test_b -k name',
    'env --chdir .tmp py -m pytest suite --junitxml=report.xml',
    'env -C {cwd}/.tmp pytest --rootdir . -c pytest.ini',
    'env -C .tmp pytest --basetemp=x',
])
def test_env_chdir_running_pytest_in_a_trusted_location_is_approved(command, cwd):
    assert is_segment_trusted(command.format(cwd=cwd.as_posix()), TRUSTED) is True


@pytest.mark.parametrize('command', [
    'env -C /etc pytest',
    'env -C /etc python -m pytest {cwd}/.tmp',
    'env -C ~ pytest',
    'env -C .tmp/.. pytest',
    'env -C .tmp pytest /etc/suite',
    'env -C .tmp pytest ../../../../../../../../etc/suite',
    'env -C .tmp pytest "~/suite"',
    'env -C .tmp pytest --rootdir=/etc',
    'env -C .tmp pytest --junitxml=/etc/report.xml',
    'env -C .tmp pytest --junitxml ../../../../../../../../etc/report.xml',
    'env -C .tmp pytest --basetemp=.',
    'env -C .tmp pytest -p someplugin',
    'env -C .tmp pytest ../.tmp/suite',
    'env -C .tmp pytest --junitxml=../notes.xml',
    'env -C .tmp pytest -c../pytest.ini',
    'env -C .tmp pytest ..::test_a',
    'env -C .tmp pytest suite/..::test_a',
    'env -C .tmp pytest "..[x]"',
    'env -C .tmp pytest @args.txt',
    'env -C .tmp python -m pytest_other',
    'env -C .tmp python -c "import pytest"',
    'env -C .tmp PYTEST_ADDOPTS=--pdb pytest',
    'env -C .tmp /etc/pytest',
])
def test_env_chdir_any_other_pytest_run_prompts(command, cwd):
    assert is_segment_trusted(command.format(cwd=cwd.as_posix()), TRUSTED) is False


def test_env_chdir_program_path_is_read_from_the_folder(cwd, monkeypatch):
    # From this session folder the program would be trusted. From C:/Windows it isn't.
    monkeypatch.setenv('CLAUDE_CWD', str(cwd / '.tmp'))
    command = f'env -C C:/Windows venv/bin/python {cwd.as_posix()}/.tmp/step.py'
    assert is_segment_trusted(command, TRUSTED) is False


@pytest.mark.parametrize('command', [
    'env -C /etc node step.js',
    'env -C .tmp node /etc/step.js',
    'env -C .tmp node ../../step.js',
    'env -C .tmp/.. node step.js',
    'env -C /etc python /tmp-not-mapped/../step.py',
    'env -C .tmp git status',
    'env -C .tmp ./step.py',
    'env -C .tmp python -m http.server',
    'env -C .tmp python -c "print(1)"',
    'env -C .tmp node --test',
    'env -C .tmp -C /etc node step.js',
    'env -i -C .tmp node step.js',
    'env -C .tmp FOO=1 node step.js',
    'FOO=1 env -C .tmp node step.js',
    'env -C node step.js',
    'timeout 5 env -C .tmp node step.js',
])
def test_env_chdir_anything_else_prompts(command):
    assert is_segment_trusted(command, TRUSTED) is False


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
    ('xargs env', False),
    ('xargs timeout 5', False),
    ('xargs nice', False),
    ('xargs xargs', False),
    ('xargs -a cmds.txt env', False),
    ('xargs -I -n env -n', False),
    ('xargs - cat', False),
    ('xargs winpty rm -rf ~', False),
    ('xargs gcloud projects list', False),
])
def test_xargs_runs_only_read_only_commands(command, approved):
    assert is_segment_trusted(command, TRUSTED) is approved


@pytest.mark.parametrize('command, approved', [
    ('find . -name x', True),
    ('find . -name "*.py" -exec grep -l foo {} +', True),
    ('find . -exec grep foo {} \\;', True),
    ('find . -exec grep foo {}', False),
    ('find . -maxdepth 0 -exec env -u + rm -rf ~ ;', False),
    ('find . -exec xargs -I + rm -rf + ;', False),
    ('find . -exec grep x {} ; -fprint /etc/x', False),
    ('find . -fprintf /etc/x %p', False),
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
    'env bash -c ls', 'timeout 5 sh -c ls', 'bash.EXE -c ls', 'source ./x', '. ./x',
    'winpty rm -rf ~', 'stdbuf -oL git push --force', 'sudo ls',
    'find.EXE . -exec cat {} ; -fprint /c/Windows/x',
    'xargs -rIca cat', 'xargs -I at nice cat x',
    'cp -r ~/.{x,{ssh,y}} .tmp/', 'cp ~/.claude/.credentials.json .tmp/', 'cp -r ~/.config/gh .tmp/',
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
    'ls; cd -P ~; cp a b',
    'ls; cd -; cp a b',
    'ls; popd; cp a b',
    'if true; then cd /etc; fi; cp a b',
    'ls; command cd /etc; cp a b',
    '"cd" /etc\nls',
    '\\cd /etc && ls',
    'time -p cd /c/Windows && rm -rf build',
    'command -p cd /c/Windows && rm -rf build',
    'command -- cd /c/Windows && rm -rf build',
    '\\command cd /c/Windows && rm -rf build',
    'pushd /etc; popd; rm -rf build',
])
def test_cd_anywhere_before_more_commands_is_blocked(command):
    assert 'BLOCKED: "' in (enforce_bash(command) or '')


@pytest.mark.parametrize('command', ['ls; cd /etc', 'git status && cd ~'])
def test_trailing_cd_is_not_blocked(command):
    assert enforce_bash(command) is None


def test_cd_to_the_working_directory_is_not_blocked(cwd):
    assert enforce_bash(f'ls; cd {cwd.as_posix()}; ls') is None
    assert enforce_bash('ls; cd .; ls') is None
    drive, rest = cwd.as_posix().split(':', 1)
    assert enforce_bash(f'ls; cd /{drive.lower()}{rest}; ls') is None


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
    'cp -r ~/.{ssh,aws} .tmp/',
    'cp ~/.ss{h,}/id_rsa .tmp/',
    'zip -r .tmp/k.zip {~/.ssh,x}',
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
    assert writes.decide_write_edit(os.path.join(os.path.expanduser('~'), '.x', '.tmp', 'y.txt')) == ('allow', None)


def test_redirect_climbing_out_of_tmp_is_judged_where_it_lands():
    assert is_output_redirection_safe('echo hi > /c/Windows/.tmp/../evil.txt') is False
    assert is_output_redirection_safe('echo hi > ../../evil.txt') is False
    assert is_output_redirection_safe('echo hi > .tmp/out.txt') is True
    assert is_output_redirection_safe('echo hi > /dev/null') is True


@pytest.mark.parametrize('word', ['case', 'coproc', 'function'])
def test_shell_keyword_is_never_asked_about_or_learned(word, monkeypatch):
    monkeypatch.setattr(ai, 'call_ai', lambda prompt, **_: pytest.fail('AI asked about a keyword'))
    assert is_segment_trusted(f'{word} rm -rf ~', TRUSTED) is False


@pytest.mark.parametrize('command', ['coproc rm -rf ~', 'function rm -rf ~', 'case x in x) rm -rf ~'])
def test_reserved_word_already_learned_still_prompts(command):
    assert is_segment_trusted(command, TRUSTED | {'coproc', 'function', 'case'}) is False


def test_xargs_file_prompts():
    assert is_segment_trusted('xargs file', TRUSTED) is False


@pytest.mark.parametrize('command, approved', [
    ('start ./build.bat a.txt', False),
    ('start evil.exe report.docx', False),
    ('start //b evil.exe report.pdf', False),
    ('start page.html //node evil.exe', False),
    ('start //min report.docx', True),
    ('start "" report.docx', True),
    ('start "report.pdf|calc"', False),
    ('start "a.pdf^&calc"', False),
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
