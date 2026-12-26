"""Unit tests for tools/spec_skeleton.py's reading of help text."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'tools'))
import spec_skeleton  # noqa: E402


@pytest.mark.parametrize('text, names, kind', [
    ('-o, --[no-]push-option <server-specific>', ['-o', '--[no-]push-option'], 'required'),
    ('--[no-]force-with-lease[=<refname>:<expect>]', ['--[no-]force-with-lease'], 'optional'),
    ('--[no-]recurse-submodules (check|on-demand|no)', ['--[no-]recurse-submodules'], 'required'),
    ('--since=<date>', ['--since'], 'required'),
    ('--[no-]fixup [(amend|reword):]commit', ['--[no-]fixup'], 'required'),
    ('-U<n>', ['-U'], 'optional'),
    ('--full-history with parent rewriting', ['--full-history'], 'none'),
    ('-<number>', ['-<number>'], 'none'),
    ('-v, --[no-]verbose', ['-v', '--[no-]verbose'], 'none'),
])
def test_option_text(text, names, kind):
    assert spec_skeleton.parse_option_text(text) == (names, kind)


def test_negations_fold_into_a_valueless_option_and_split_from_a_valued_one():
    entries = spec_skeleton._entries([(['-v', '--[no-]verbose'], 'none'), (['--[no-]repo'], 'required')])
    assert entries == {'-v --verbose --no-verbose': {'value': 'none'}, '--repo': {'value': 'required'},
                       '--no-repo': {'value': 'none'}}


def test_usage_lines_name_nested_subcommands():
    text = ('usage: git remote [-v | --verbose]\n'
            '   or: git remote add [-t <branch>] <name> <url>\n'
            '   or: git remote [-v | --verbose] show [-n] <name>\n'
            'usage: git sparse-checkout (init | list | set) [<options>]\n'
            'usage: git revert [--[no-]edit] <commit>\n')
    assert spec_skeleton.nested_subcommands(text, ['git', 'remote']) == ['add', 'show']
    assert spec_skeleton.nested_subcommands(text, ['git', 'sparse-checkout']) == ['init', 'list', 'set']
    assert spec_skeleton.nested_subcommands(text, ['git', 'revert']) == []
