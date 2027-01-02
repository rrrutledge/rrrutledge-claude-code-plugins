"""A program run by a full path its bare name would also reach is BLOCKed
(`detect_full_path_program` in enforce.py). The python `py` runs by default is
asked for as `py`."""
import os
import stat
import sys
import types

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from safe_compounds import enforce  # noqa: E402
from safe_compounds.approve import runs_unvetted_copy  # noqa: E402
from safe_compounds.enforce import detect_drive_letter_path, detect_full_path_program, enforce_bash  # noqa: E402


def _py_lists(tmp_path, monkeypatch):
    """A python outside PATH that `py -0p` lists as its default."""
    python = _tool(tmp_path / 'install', 'python')
    monkeypatch.setenv('PATH', str(tmp_path / 'empty'))
    monkeypatch.delenv('VIRTUAL_ENV', raising=False)
    listing = f' -V:3.13          C:\\other\\python.exe\n -V:3.14 *        {python}\n'
    monkeypatch.setattr(enforce, '_find', lambda name: 'py')
    monkeypatch.setattr(enforce, '_run', lambda *args: types.SimpleNamespace(stdout=listing))
    return python.as_posix()


@pytest.mark.parametrize('command', [
    '{} -m pytest', 'timeout 60 {} -m pytest', 'env X=1 {} -m pytest', '2>&1 {} -m pytest'])
def test_the_python_py_runs_is_blocked_naming_py(tmp_path, monkeypatch, command):
    python = _py_lists(tmp_path, monkeypatch)
    command = command.format(python)
    assert detect_full_path_program(command) == (python, 'py')
    assert '`py`' in enforce_bash(command)


def test_the_pythonw_beside_it_is_blocked_naming_pyw(tmp_path, monkeypatch):
    _py_lists(tmp_path, monkeypatch)
    pythonw = _tool(tmp_path / 'install', 'pythonw').as_posix()
    command = f'{pythonw} -m pytest'
    assert detect_full_path_program(command) == (pythonw, 'pyw')
    assert '`pyw`' in enforce_bash(command)


def test_a_pythonw_that_is_not_the_default_builds_twin_is_not_blocked(tmp_path, monkeypatch):
    python = _tool(tmp_path / 'install', 'python3.14t')
    monkeypatch.setenv('PATH', str(tmp_path / 'empty'))
    monkeypatch.delenv('VIRTUAL_ENV', raising=False)
    monkeypatch.setattr(enforce, '_default_py', lambda: str(python))
    pythonw = _tool(tmp_path / 'install', 'pythonw').as_posix()
    assert detect_full_path_program(f'{pythonw} -m pytest') is None


def test_a_command_for_another_computer_is_left_alone(tmp_path, monkeypatch):
    python = _py_lists(tmp_path, monkeypatch)
    monkeypatch.setenv('SAFE_COMPOUNDS_REMOTE', '1')
    assert detect_full_path_program(f'{python} -m pytest') is None


@pytest.mark.parametrize('first_line, blocked', [
    ('import os', True), ('#!/usr/bin/env python3', True), ('#!/usr/bin/python', True),
    ('#!/usr/bin/env python', False), ('#!/usr/bin/env python3.9', False), ('#!C:/tools/other.exe', False)])
def test_a_shebang_that_may_pick_another_python_is_left_alone(tmp_path, monkeypatch, first_line, blocked):
    python = _py_lists(tmp_path, monkeypatch)
    script = tmp_path / 'run.py'
    script.write_text(first_line + '\n')
    assert bool(detect_full_path_program(f'{python} {script.as_posix()}')) == blocked


def test_a_python_given_its_script_by_xargs_is_left_alone(tmp_path, monkeypatch):
    python = _py_lists(tmp_path, monkeypatch)
    assert detect_full_path_program(f'ls *.py | xargs -n1 {python}') is None


def test_an_active_virtual_environment_is_left_alone(tmp_path, monkeypatch):
    python = _py_lists(tmp_path, monkeypatch)
    monkeypatch.setenv('VIRTUAL_ENV', str(tmp_path / 'venv'))
    assert detect_full_path_program(f'{python} -m pytest') is None


def test_a_python_py_does_not_run_is_not_blocked(tmp_path, monkeypatch):
    _py_lists(tmp_path, monkeypatch)
    other = _tool(tmp_path / 'other', 'python')
    assert detect_full_path_program(f'{other.as_posix()} -m pytest') is None


def test_py_in_the_working_directory_is_never_run(tmp_path, monkeypatch):
    _tool(tmp_path, 'py')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('PATH', os.pathsep.join(['.', str(tmp_path)]))
    monkeypatch.setattr(enforce, '_run', lambda *args: pytest.fail('ran a planted py'))
    assert enforce._default_py() is None


def test_full_path_wrapper_is_blocked(tmp_path, monkeypatch):
    path = _tool(tmp_path / 'bin', 'timeout')
    monkeypatch.setenv('PATH', str(path.parent))
    assert detect_full_path_program(f'{path.as_posix()} 5 ls') == (path.as_posix(), 'timeout')


def test_py_may_run_a_plugin_cache_script():
    assert enforce_bash('py ~/.claude/plugins/cache/market/plugin/1.0.0/run.py') is None


@pytest.mark.parametrize('name', ['python', 'python3', 'py'])
def test_a_python_in_a_folder_on_path_is_judged_by_name(tmp_path, monkeypatch, name):
    python = _tool(tmp_path / 'bin', name)
    monkeypatch.setenv('PATH', str(python.parent))
    assert not runs_unvetted_copy(f'{python.as_posix()} run.py')


def test_a_python_off_path_or_named_relatively_is_an_unvetted_copy(tmp_path, monkeypatch):
    python = _tool(tmp_path / 'bin', 'python')
    monkeypatch.setenv('PATH', str(tmp_path / 'empty'))
    assert runs_unvetted_copy(f'{python.as_posix()} run.py')
    monkeypatch.setenv('PATH', str(python.parent))
    monkeypatch.chdir(tmp_path)
    assert runs_unvetted_copy(f'bin/{python.name} run.py')


def test_another_program_in_a_folder_on_path_is_an_unvetted_copy(tmp_path, monkeypatch):
    tool = _tool(tmp_path / 'bin', 'node')
    monkeypatch.setenv('PATH', str(tool.parent))
    assert runs_unvetted_copy(f'{tool.as_posix()} run.js')


@pytest.mark.parametrize('command', [
    'env "PATH=C:\\Program Files\\Git\\cmd;C:\\Windows\\System32" python run.py',
    'env PATH=C:/Windows/System32 python run.py',
    'env "PATH=/usr/bin:C:\\Windows" python run.py',
    'timeout 5 env "PATH=C:\\Windows" python run.py',
    '/usr/bin/env "PATH=C:\\Windows" python run.py',
    'PATH="C:\\Windows" python run.py',
    'LANG=C PATH="C:\\Windows" python run.py',
    'export PATH="C:\\tools:$PATH"; python run.py',
    'export PATH+=":C:\\tools"',
    'for f in a b; do PATH="C:\\Windows" python run.py; done',
    'if true; then export PATH="C:/tools:$PATH"; fi',
    '(export PATH="C:/x"; python run.py)',
    '(PATH="C:\\Windows" python run.py)',
    '{ export PATH=C:/x; }',
    'env -C sub "PATH=C:\\Windows" python run.py'])
def test_a_drive_letter_path_is_blocked_naming_the_git_bash_form(command):
    assert detect_drive_letter_path(command)
    assert 'env "PATH=/c/' in enforce_bash(command)


@pytest.mark.parametrize('command', [
    'env "PATH=/c/Program Files/Git/cmd:/c/Windows/System32" python run.py',
    'env PATH=/usr/bin:$PATH python run.py',
    'env NODE_PATH=C:/work/.tmp node run.js',
    'echo PATH=C:/Windows',
    'env LC_ALL=C grep "PATH=C:/" build.log',
    'git commit -m "set PATH=C:/x"'])
def test_other_values_are_not_blocked_for_a_drive_letter(command):
    assert not detect_drive_letter_path(command)


def _tool(folder, name='mytool'):
    folder.mkdir(exist_ok=True)
    suffix = '.exe' if os.name == 'nt' else ''
    path = folder / (name + suffix)
    path.write_text('x')
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path


def test_full_path_to_program_on_path_is_blocked(tmp_path, monkeypatch):
    path = _tool(tmp_path / 'bin')
    monkeypatch.setenv('PATH', str(path.parent))
    found = detect_full_path_program(f'{path.as_posix()} --version | cat')
    assert found == (path.as_posix(), 'mytool')
    message = enforce_bash(f'{path.as_posix()} --version')
    assert message.startswith('BLOCKED') and '`mytool`' in message


def test_bare_name_is_not_blocked(tmp_path, monkeypatch):
    path = _tool(tmp_path / 'bin')
    monkeypatch.setenv('PATH', str(path.parent))
    assert detect_full_path_program('mytool --version') is None


def test_path_to_a_different_file_than_the_bare_name_is_not_blocked(tmp_path, monkeypatch):
    on_path = _tool(tmp_path / 'bin')
    other = _tool(tmp_path / 'other')
    monkeypatch.setenv('PATH', str(on_path.parent))
    assert detect_full_path_program(f'{other.as_posix()} --version') is None


def test_program_not_on_path_is_not_blocked(tmp_path, monkeypatch):
    path = _tool(tmp_path / 'bin')
    monkeypatch.setenv('PATH', str(tmp_path / 'empty'))
    assert detect_full_path_program(f'{path.as_posix()} --version') is None


def test_script_path_is_not_blocked(tmp_path, monkeypatch):
    path = _tool(tmp_path / 'bin', 'mytool.py')
    monkeypatch.setenv('PATH', str(path.parent))
    assert detect_full_path_program(f'{path.as_posix()} --version') is None
