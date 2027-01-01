"""blocks.json: every entry reads, and every entry has a BLOCK case in the corpus that fires it."""
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

from corpus_def import CASES  # noqa: E402
from safe_compounds.blocks import KNOWN_KEYS, block_message, find_block, load_blocks  # noqa: E402
from safe_compounds.enforce import _launched_runs, enforce_bash  # noqa: E402
from safe_compounds.scripts import check_interpreter_segment  # noqa: E402

ENTRIES = load_blocks()


def _fired(command):
    found = find_block(_launched_runs(command))
    return found and found[0]


def test_entries_exist():
    """A missing or malformed blocks.json raises on load rather than turning every block off."""
    assert len(ENTRIES) >= 11


@pytest.mark.parametrize('entry', ENTRIES, ids=lambda e: e['message'][:50])
def test_entry_keys_are_known_and_complete(entry):
    assert {key for key in entry if not key.startswith('_')} <= KNOWN_KEYS
    assert entry['program'] and entry['why'] and entry['message']
    assert not ('api' in entry and {'words', 'flags', 'rewritten_switches'} & set(entry))
    assert not ('flags' in entry and 'rewritten_switches' in entry)
    assert 'flag_value' not in entry or entry.get('flags')


@pytest.mark.parametrize('entry', ENTRIES, ids=lambda e: e['message'][:50])
def test_entry_has_a_block_case_in_the_corpus(entry):
    cases = [c for c in CASES if c['tool'] == 'Bash' and c['expect'] == 'BLOCK'
             and _fired(c['command']) is entry]
    assert cases, 'no BLOCK case in corpus_def.py fires this entry'


@pytest.mark.parametrize('command', ['tofu show -json p', 'terraform state show -json'])
def test_the_viewer_the_message_names_is_approved(command):
    message = block_message(list(_launched_runs(command)))
    suggested = re.search(r'`(python [^`]*)`', message).group(1)
    assert os.path.isfile(re.search(r'"([^"]+)"', suggested).group(1))
    assert check_interpreter_segment(suggested.replace(' [-chdir=<dir>] <planfile>', ' p.tfplan'), 'python')


@pytest.mark.parametrize('command, text', [
    ('glab mr note 42 -Rteam/repo', None),
    ('glab mr note 42 -m x', 'glab mr note create'),
    ('glab --repo=g/p mr note 5 -m x', 'glab mr note create'),
    ('timeout 60 gh api -X PUT repos/o/r/contents/a%20b.md --input p.json', 'Contents API'),
    ('timeout 60 glab api -X PUT --input body.json projects/1/merge_requests/5', 'glab mr update'),
    ('glab api projects/1/issues/7/notes -fbody=hi', 'glab mr note create'),
    ('glab api projects/1/merge_requests/3/draft_notes -fnote=x', 'draft note'),
    ('glab api --field=note=x projects/1/merge_requests/3/draft_notes', 'draft note'),
    ('glab api -H "Accept: x" -f body=x projects/1/merge_requests/3/notes', 'glab mr note create'),
    ('glab mr update 10 -yd -', 'description'),
    ('glab mr update 10 -Rteam/repo', None),
    ('tofu state show -json', 'tofu show -json'),
    ('timeout 60 tofu show -json p', 'tofu show -json'),
    ('timeout 60 tofu plan -state-out=x', 'state-out'),
    ('claude --help agents', None),
    ('claude agents -- --json', 'claude agents'),
    ('claude agents --json', None),
    ('gh api repos/o/r/issues/3/comments -f body=x', 'gh pr comment'),
    ('gh api repos/o/r/issues/1/./comments -f body=x', None),
])
def test_reader_cases(command, text):
    reason = _fired(command)
    if text is None:
        assert not reason
    else:
        assert reason and text in reason['message']
        assert 'BLOCKED' in enforce_bash(command)
