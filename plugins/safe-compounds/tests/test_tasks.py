"""`schtasks /run` is judged by what the task is registered to run (tasks.py)."""
import os

import pytest

from safe_compounds import tasks

pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Task Scheduler is Windows only')

RUN = ['//run', '//tn', 'Keeper']


def definition(command='pythonw', arguments='"{script}" --mode poller', principal=None, actions=None):
    """The bytes `schtasks /query /xml` prints, in the shape captured from it:
    a UTF-16 declaration over single-byte text."""
    principal = principal or '<LogonType>InteractiveToken</LogonType>'
    actions = actions or f'<Exec><Command>{command}</Command><Arguments>{arguments}</Arguments></Exec>'
    return ('<?xml version="1.0" encoding="UTF-16"?>\r\r\n'
            '<Task version="1.3" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">\r\r\n'
            f'<Principals><Principal id="Author">{principal}</Principal></Principals>\r\r\n'
            f'<Actions Context="Author">{actions}</Actions>\r\r\n</Task>\r\r\n').encode()


@pytest.fixture
def script(tmp_path):
    folder = tmp_path / '.tmp'
    folder.mkdir()
    return str(folder / 'job.py')


def judge(monkeypatch, output, args=RUN):
    tasks.note_registrations('schtasks ' + ' '.join(args))
    monkeypatch.setattr(tasks, '_query', lambda name: output)
    return tasks.is_task_run_safe(args)


@pytest.fixture(autouse=True)
def trusted(monkeypatch, tmp_path):
    monkeypatch.setattr('safe_compounds.scripts.is_on_inherited_path', lambda folder: 'Python' in folder)
    monkeypatch.setattr('safe_compounds.scripts.is_in_trusted_script_dir',
                        lambda path: str(tmp_path) in path)


@pytest.mark.parametrize('command', ['pythonw', r'C:\Python314\pythonw.exe', '"C:\\Program Files\\Python\\python.exe"'])
def test_trusted_python_script_runs(monkeypatch, script, command):
    assert judge(monkeypatch, definition(command, f'"{script}" --restart'))


@pytest.mark.parametrize('args', [['/run', '/tn', 'Keeper'], ['/TN', 'Keeper', '/Run']])
def test_either_spelling_and_order(monkeypatch, script, args):
    assert judge(monkeypatch, definition(arguments=script), args)


@pytest.mark.parametrize('args', [
    ['/run', '/tn', 'Keeper', '/s', 'other'],
    ['/run', 'Keeper', '/tn'],
    ['/end', '/tn', 'Keeper'],
])
def test_other_words_prompt(monkeypatch, script, args):
    assert not judge(monkeypatch, definition(arguments=script), args)


@pytest.mark.parametrize('overrides', [
    {'command': 'wscript.exe'},
    {'command': 'cmd.exe'},
    {'arguments': r'C:\Elsewhere\job.py'},
    {'arguments': 'job.py'},
    {'arguments': '/tmp/job.py'},
    {'command': r'C:\Elsewhere\pythonw.exe'},
    {'command': r'sub\python.exe'},
    {'arguments': r'%USERPROFILE%\job.py'},
    {'arguments': '-c "print()"'},
    {'principal': '<LogonType>InteractiveToken</LogonType><RunLevel>HighestAvailable</RunLevel>'},
    {'principal': '<UserId>S-1-5-18</UserId>'},
    {'actions': '<ComHandler><ClassId>{0}</ClassId></ComHandler>'},
    {'actions': ' '},
])
def test_other_tasks_prompt(monkeypatch, script, overrides):
    overrides.setdefault('arguments', script)
    assert not judge(monkeypatch, definition(**overrides))


def test_every_action_must_pass(monkeypatch, script):
    ok = f'<Exec><Command>pythonw</Command><Arguments>{script}</Arguments></Exec>'
    assert not judge(monkeypatch, definition(actions=ok + '<Exec><Command>notepad</Command></Exec>'))


def test_python_install_manager_version_folder_runs(monkeypatch, script):
    command = os.path.expanduser('~') + r'\AppData\Local\Python\pythoncore-3.14-64\pythonw.exe'
    monkeypatch.setattr('safe_compounds.scripts.is_on_inherited_path', lambda folder: False)
    assert judge(monkeypatch, definition(command, script))


def test_unreadable_task_prompts(monkeypatch):
    assert not judge(monkeypatch, None)


def test_task_on_another_computer_is_not_read_here(monkeypatch, script):
    monkeypatch.setenv('SAFE_COMPOUNDS_REMOTE', '1')
    assert not judge(monkeypatch, definition(arguments=script))


def test_another_programs_switch_is_not_a_registration(monkeypatch, script):
    monkeypatch.setattr(tasks, '_query', lambda name: definition(arguments=script))
    tasks.note_registrations('schtasks //run //tn Keeper; ls -tr .tmp')
    assert tasks.is_task_run_safe(RUN)


@pytest.mark.parametrize('change', [
    'schtasks //change //tn Keeper //tr other.exe',
    'schtasks.exe /Create /TN Keeper /TR other.exe /SC once /F',
    'schtasks //change //tn Keeper //rl HIGHEST',
    'schtasks //change //tn "R&D" //rl HIGHEST',
    'schtasks //change //tn Keeper //r"l" HIGHEST',
    'schtasks //change //tn Keeper \\\n //rl HIGHEST',
])
def test_run_beside_a_registration_prompts(monkeypatch, script, change):
    monkeypatch.setattr(tasks, '_query', lambda name: definition(arguments=script))
    tasks.note_registrations(f'{change}; schtasks //run //tn Keeper')
    assert not tasks.is_task_run_safe(RUN)
