"""The direct form the `start` block names for a browser is one the hook approves."""
import os
import sys

import pytest

PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PLUGIN_DIR)

from safe_compounds import enforce  # noqa: E402
from safe_compounds.commands import is_browser_open_safe  # noqa: E402

EDGE = r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'


def test_bare_name_is_given_its_installed_path(monkeypatch):
    monkeypatch.setattr(enforce, '_app_path', lambda name: EDGE)
    _, written, direct, _ = enforce.detect_opened_direct_only('start "" msedge --new-window https://example.com')
    assert written == 'msedge'
    assert direct == '"C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"'


@pytest.mark.skipif(os.name != 'nt', reason='admin-only install folders are Windows paths')
def test_named_direct_form_is_approved(monkeypatch):
    monkeypatch.setattr(enforce, '_app_path', lambda name: EDGE)
    direct = enforce.detect_opened_direct_only('start msedge https://example.com')[2]
    assert is_browser_open_safe(f'{direct} --new-window "https://example.com/a?x=1&y=2"')


def test_no_installed_path_is_invented(monkeypatch):
    monkeypatch.setattr(enforce, '_app_path', lambda name: None)
    assert enforce.detect_opened_direct_only('start chrome https://example.com')[2] == '<full path of chrome>'


@pytest.mark.parametrize('written', ['OneDrive.exe', r'"%LOCALAPPDATA%\Microsoft\OneDrive\OneDrive.exe"'])
def test_onedrive_direct_form_names_the_installed_file(monkeypatch, tmp_path, written):
    installed = tmp_path / 'AppData/Local/Microsoft/OneDrive/OneDrive.exe'
    installed.parent.mkdir(parents=True)
    installed.touch()
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setenv('USERPROFILE', str(tmp_path))
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path / 'AppData/Local'))
    monkeypatch.setattr(enforce, '_app_path', lambda name: None)
    direct = enforce.detect_opened_direct_only(f'start "" {written} //background')[2]
    assert direct == f'"{installed.as_posix()}"'


@pytest.mark.parametrize('written', ['~/OneDrive', '"$HOME/OneDrive"'])
def test_opening_the_onedrive_folder_is_not_blocked(monkeypatch, tmp_path, written):
    (tmp_path / 'OneDrive').mkdir()
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setenv('USERPROFILE', str(tmp_path))
    assert enforce.detect_opened_direct_only(f'start "" {written}') is None


@pytest.mark.parametrize('command, arguments', [
    ('explorer OneDrive.exe', '//background'),
    ('start "" OneDrive.exe', '//background'),
    ('explorer notepad.exe', '<a file>'),
    ('start "" OneDrive.exe //shutdown', '<the same arguments>'),
])
def test_direct_form_names_arguments_it_accepts(monkeypatch, command, arguments):
    monkeypatch.setattr(enforce, '_app_path', lambda name: None)
    assert enforce.detect_opened_direct_only(command)[3] == arguments
