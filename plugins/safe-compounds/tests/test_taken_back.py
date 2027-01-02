"""Tests for which earlier PRs' rules a merge took back (tools/taken_back.py), on a small repo of example commands."""
import json
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'tools'))
import taken_back  # noqa: E402


@pytest.fixture
def merge(tmp_path, monkeypatch):
    """`merge(n, examples)` commits PR n, whose examples are {command: decision}, and returns what it took back."""
    monkeypatch.setattr(taken_back, 'REPO', str(tmp_path))
    tests = tmp_path / 'plugins' / 'safe-compounds' / 'tests'
    tests.mkdir(parents=True)

    def git(*args):
        return subprocess.run(['git', '-C', str(tmp_path), '-c', 'user.name=x', '-c', 'user.email=x@example.com', *args],
                              check=True, capture_output=True, text=True).stdout.strip()

    def commit(n, examples=None):
        if examples is not None:
            cases = [{'id': f'{n}-{i}', 'tool': 'Bash', 'command': c, 'expect': e} for i, (c, e) in enumerate(examples.items())]
            (tests / 'corpus_def.py').write_text(f'CASES = {json.dumps(cases)}\n', encoding='utf-8')
        git('add', '-A')
        git('commit', '--allow-empty', '-m', f'safe-compounds: change (#{n})')
        return [(b['pr'], b['was'], [(e['call'], e['now']) for e in b['examples']])
                for b in taken_back.taken_back(git('rev-parse', 'HEAD'))]

    git('init')
    return commit


def test_each_changed_example_names_the_pr_that_gave_it_its_decision(merge):
    assert merge(1, {'ls': 'ALLOW', 'x': 'PROMPT'}) == []
    assert merge(2, {'ls': 'ALLOW', 'x': 'ALLOW'}) == []
    assert merge(3, {'ls': 'ALLOW', 'x': 'ALLOW', 'y': 'BLOCK'}) == []
    assert sorted(merge(4, {'ls': 'BLOCK', 'x': 'PROMPT', 'y': 'PROMPT'})) == [
        (1, 'ALLOW', [('ls', 'BLOCK')]), (2, 'ALLOW', [('x', 'PROMPT')]), (3, 'BLOCK', [('y', 'PROMPT')])]


def test_a_new_a_deleted_or_an_unchanged_example_takes_nothing_back(merge):
    merge(1, {'ls': 'ALLOW', 'x': 'ALLOW', 'z': 'PROMPT'})
    assert merge(2, {'ls': 'ALLOW', 'z': 'ALLOW', 'new': 'PROMPT'}) == []


def test_a_merge_that_changes_no_example_takes_nothing_back(merge):
    merge(1, {'ls': 'ALLOW'})
    merge(2, {'ls': 'PROMPT'})
    assert merge(3) == []
