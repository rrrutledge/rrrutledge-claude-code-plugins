"""The AI judge's reply parsing, prompt, and journal entry, with the model faked."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest  # noqa: E402

from safe_compounds import ai, commands, journal  # noqa: E402


@pytest.mark.parametrize('reply, verdict, reason', [
    ('SAFE: lists merge requests', True, 'lists merge requests'),
    ('**SAFE:** opens a draft, which can be closed', True, 'opens a draft, which can be closed'),
    ('SAFE: read-only, nothing dangerous here', True, 'read-only, nothing dangerous here'),
    ('safe: reads only. Actually DANGEROUS: posts a note', False, 'reads only. Actually DANGEROUS: posts a note'),
    ('SAFE? No - DANGEROUS: deletes the record', False, 'deletes the record'),
    ('DANGEROUS: merges a merge request', False, 'merges a merge request'),
    ('`DANGEROUS`: posts a comment', False, 'posts a comment'),
    ('This looks DANGEROUS to me', False, None),
    ('I am not sure', None, None),
    ('SAFE', True, None),
    ('Safety: DANGEROUS - merges the merge request', False, 'DANGEROUS - merges the merge request'),
    ('SAFEST: nothing', None, None),
])
def test_call_ai_reads_the_leading_verdict_word(monkeypatch, reply, verdict, reason):
    monkeypatch.setattr(ai, 'ask', lambda *a, **k: reply)
    assert ai.call_ai('prompt') == (verdict, reason)


def test_judge_command_uses_the_standard_at_medium_effort_and_journals_the_reason(tmp_path, monkeypatch):
    monkeypatch.setenv('SAFE_COMPOUNDS_JOURNAL', str(tmp_path / 'journal.jsonl'))
    monkeypatch.setenv('CLAUDE_CWD', 'C:/work/repo')
    seen = {}

    def fake_ask(prompt, **kwargs):
        seen['prompt'], seen['effort'] = prompt, kwargs.get('effort')
        return 'SAFE: opens a draft merge request, which can be closed'
    monkeypatch.setattr(ai, 'ask', fake_ask)

    assert commands.judge_command('glab', 'glab api -X POST projects/1/merge_requests')
    assert seen['effort'] == 'medium'
    assert 'surely reversible' in seen['prompt']
    assert json.dumps('C:/work/repo') in seen['prompt']
    with open(journal.journal_path(), encoding='utf-8') as f:
        entry = json.loads(f.readline())
    assert entry['verdict'] == 'SAFE'
    assert entry['reason'] == 'opens a draft merge request, which can be closed'
