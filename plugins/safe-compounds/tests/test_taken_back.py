"""Tests for which earlier PRs' rules a merge took back (tools/taken_back.py), on a small repo whose hook decides by a
table of commands."""
import json
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'tools'))
import taken_back  # noqa: E402

HOOK = '''import json, sys
command = json.load(sys.stdin)["tool_input"]["command"]
decision = {table}.get(command)
if decision:
    print(json.dumps({{"hookSpecificOutput": {{"permissionDecision": decision}}}}))
'''


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """`merge(n, table, examples)` commits PR n, whose hook decides `table` and whose examples are {command: decision}."""
    monkeypatch.setattr(taken_back, 'REPO', str(tmp_path))
    plugin = tmp_path / 'plugins' / 'safe-compounds'
    (plugin / 'tests').mkdir(parents=True)
    (plugin / 'safe_compounds').mkdir()

    def git(*args):
        return subprocess.run(['git', '-C', str(tmp_path), '-c', 'user.name=x', '-c', 'user.email=x@example.com', *args],
                              check=True, capture_output=True, text=True).stdout.strip()

    def merge(n, table, examples):
        (plugin / 'hook.py').write_text(HOOK.format(table=table), encoding='utf-8')
        cases = [{'id': f'{n}-{i}', 'tool': 'Bash', 'command': c, 'expect': e} for i, (c, e) in enumerate(examples.items())]
        (plugin / 'tests' / 'corpus_def.py').write_text(f'CASES = {json.dumps(cases)}\n', encoding='utf-8')
        git('add', '-A')
        git('commit', '--allow-empty', '-m', f'safe-compounds: change ({chr(35)}{n})')
        return git('rev-parse', 'HEAD')

    git('init')
    return merge


def found(commit, tmp_path_factory):
    return [(b['by'], b['pr'], b['was'], [e['call'] for e in b['examples']])
            for b in taken_back.taken_back(commit, str(tmp_path_factory.mktemp('trees')))]


def test_a_rule_narrowed_by_a_new_example_names_the_pr_that_made_it(repo, tmp_path_factory):
    repo(1, {'ls': 'allow'}, {'ls': 'ALLOW'})
    repo(2, {'ls': 'allow', 'x': 'allow', 'x -w': 'allow'}, {'ls': 'ALLOW', 'x': 'ALLOW'})
    repo(3, {'ls': 'allow', 'x': 'allow', 'x -w': 'allow', 'y': 'deny'}, {'ls': 'ALLOW', 'x': 'ALLOW', 'y': 'BLOCK'})
    later = repo(4, {'x': 'allow', 'z': 'allow'},
                 {'ls': 'PROMPT', 'x': 'ALLOW', 'x -w': 'PROMPT', 'y': 'PROMPT', 'z': 'ALLOW', 'new': 'PROMPT'})
    assert sorted(found(later, tmp_path_factory), key=str) == [
        (4, 2, 'allow', ['x -w']), (4, 3, 'block', ['y']), (4, None, 'allow', ['ls'])]


def test_an_example_the_merge_itself_does_not_decide_as_written_is_left_out(repo, tmp_path_factory):
    repo(1, {}, {})
    repo(2, {'x': 'allow'}, {'x': 'ALLOW'})
    assert found(repo(3, {'x': 'allow'}, {'x': 'PROMPT'}), tmp_path_factory) == []
