"""A working folder that holds everything (paths.is_broad_folder) grants nothing."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from safe_compounds import paths, program_forms  # noqa: E402
from safe_compounds.approve import is_segment_trusted  # noqa: E402


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / 'users' / 'me'
    for folder in (home / 'Documents', home / '.ssh', home / 'proj' / '.git'):
        folder.mkdir(parents=True)
    (home / 'proj' / '.git' / 'HEAD').write_text('ref: refs/heads/main\n')
    for file in (home / 'notes.txt', home / 'Documents' / 'thesis.docx', home / 'proj' / 'old.txt'):
        file.write_text('x\n')
    for name in ('HOME', 'USERPROFILE'):
        monkeypatch.setenv(name, str(home))
    # The fixture sits in system temp, which grants by itself.
    for module in (paths, program_forms):
        monkeypatch.setattr(module, 'is_in_temp_location', lambda path, keep_last=False: False)
    return home


@pytest.mark.parametrize('command', [
    'rm -rf Documents',
    'rm -rf .ssh',
    'cp notes.txt Documents/thesis.docx',
    'node --test',
])
@pytest.mark.parametrize('above', ['.', '..', '../..'])
def test_home_or_above_grants_nothing(home, monkeypatch, command, above):
    monkeypatch.setenv('CLAUDE_CWD', os.path.normpath(home / above))
    monkeypatch.chdir(home / above)
    assert is_segment_trusted(command, set()) is not True


def test_a_work_tree_under_home_still_grants(home, monkeypatch):
    monkeypatch.setenv('CLAUDE_CWD', str(home))
    monkeypatch.chdir(home)
    assert is_segment_trusted('rm proj/old.txt', set()) is True


@pytest.mark.parametrize('folder', ['D:/', 'D:\\', '/d'])
def test_another_drive_root_is_broad(home, folder):
    assert paths.is_broad_folder(paths.convert_msys_path_to_windows(folder))
