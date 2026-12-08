"""A program run by a full path its bare name would also reach is BLOCKed
(`detect_full_path_program` in enforce.py)."""
import os
import stat
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from safe_compounds.enforce import detect_full_path_program, enforce_bash  # noqa: E402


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
