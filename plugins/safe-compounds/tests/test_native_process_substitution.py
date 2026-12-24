import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from safe_compounds import enforce  # noqa: E402

pytestmark = pytest.mark.skipif(os.name != 'nt', reason='the /proc path gap exists only in Git Bash')

GIT = 'C:\\Git'
FOUND = {name: f'{GIT}\\usr\\bin\\{name}.exe' for name in ('cat', 'diff', 'grep', 'sed', 'xargs', 'tee')}
FOUND.update({'jq': 'C:\\tools\\jq.exe', 'git': f'{GIT}\\mingw64\\bin\\git.exe',
              'python': 'C:\\Python\\python.exe', 'gh': 'C:\\tools\\gh.exe'})


@pytest.fixture(autouse=True)
def pinned_programs(monkeypatch):
    monkeypatch.setattr(enforce, '_git_root', lambda: GIT)
    monkeypatch.setattr(enforce, '_find', FOUND.get)
    monkeypatch.setattr(enforce, '_which', {'npx': 'C:\\node\\npx.cmd'}.get)


@pytest.mark.parametrize('command, program', [
    ("jq -r '.a' <(grep -o x f.html | sed 's/a//')", 'jq'),
    ('jq -n --slurpfile a <(cat x.json) .', 'jq'),
    ('git diff --no-index <(cat a) <(cat b)', 'git'),
    ('gh pr create --body-file=<(cat body.md)', 'gh'),
    ('timeout 5 jq . <(cat x.json)', 'jq'),
    ('cat <(jq . <(cat x.json))', 'jq'),
    ('python s.py >(tee log.txt)', 'python'),
    ('npx prettier --check <(cat a.js)', 'npx'),
])
def test_native_program_given_a_substitution_is_blocked(command, program):
    assert enforce.detect_native_process_substitution(command) == program
    assert f'`{program}` is a native Windows program' in enforce.enforce_bash(command)


@pytest.mark.parametrize('command', [
    'diff <(jq -S . a.json) <(jq -S . b.json)',
    'cat <(git log --oneline)',
    'diff <(cat a.json | jq -S .) <(cat b.json | jq -S .)',
    'diff <(cat a; git log) <(cat b)',
    'jq . < <(cat x.json)',
    'jq . < <(grep x f | sed s/a/b/)',
    "git log -S '<(' --oneline",
    'grep x f | jq .',
    'xargs -a <(cat list) python s.py',
    'unknowntool <(cat x)',
    './jq <(cat x)',
])
def test_calls_that_can_work_are_left_alone(command):
    assert enforce.detect_native_process_substitution(command) is None
