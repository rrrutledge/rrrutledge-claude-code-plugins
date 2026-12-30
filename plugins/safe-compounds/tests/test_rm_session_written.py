"""`rm` of a file that still holds what this session's Write put there."""
import json

import pytest

import hook
from _runner import make_folder_link
from test_unsafe_prompts import set_config

TEXT = '{"acme-trial": "somewhere"}\n'


@pytest.fixture
def session(tmp_path, monkeypatch, trusted_json):
    """A file outside every trusted location, and a transcript to fill."""
    set_config()
    monkeypatch.setenv('SAFE_COMPOUNDS_TRUSTED_JSON', trusted_json)
    work = tmp_path / 'work'
    work.mkdir()
    monkeypatch.setenv('CLAUDE_CWD', str(work))
    monkeypatch.chdir(work)
    target = tmp_path / 'outside' / 'names.json'
    target.parent.mkdir()
    target.write_bytes(TEXT.encode())
    return {'target': target, 'transcript': tmp_path / 'session.jsonl', 'cwd': str(work)}


def record(transcript, path, content=TEXT, tool='Write', error=False, answered=True):
    """Append a tool call, and its result, to a transcript."""
    use = {'type': 'tool_use', 'id': f'toolu_{tool}', 'name': tool,
           'input': {'file_path': str(path), 'content': content}}
    rows = [{'type': 'assistant', 'message': {'content': [use]}}]
    if answered:
        result = {'type': 'tool_result', 'tool_use_id': use['id'], 'content': 'done', 'is_error': error}
        rows.append({'type': 'user', 'message': {'content': [result]}})
    transcript.parent.mkdir(parents=True, exist_ok=True)
    with open(transcript, 'a', encoding='utf-8') as f:
        f.writelines(json.dumps(row) + '\n' for row in rows)


def decide(session, command, capsys):
    """'allow', 'deny' or None (a prompt) for `command`, `{f}` naming the file."""
    with pytest.raises(SystemExit):
        hook.dispatch({'tool_name': 'Bash', 'cwd': session['cwd'], 'session_id': 's1',
                       'transcript_path': str(session['transcript']),
                       'tool_input': {'command': command.format(f=session['target'].as_posix())}})
    out = capsys.readouterr().out.strip()
    return json.loads(out)['hookSpecificOutput'].get('permissionDecision') if out else None


@pytest.mark.parametrize('command', [
    'rm "{f}"',
    'rm -f -v "{f}"',
    'cat "{f}"; rm "{f}"',
    'grep acme "{f}" | head; rm "{f}"; ls',
    'rm -f other.txt; rm "{f}"',
    'timeout 5 cat "{f}"; timeout 5 rm "{f}"',
])
def test_written_file_may_go(session, command, capsys):
    record(session['transcript'], session['target'])
    assert decide(session, command, capsys) == 'allow'


def test_written_file_on_another_computer_prompts(session, monkeypatch, capsys):
    monkeypatch.setenv('SAFE_COMPOUNDS_REMOTE', '1')
    record(session['transcript'], session['target'])
    assert decide(session, 'rm "{f}"', capsys) is None


@pytest.mark.parametrize('command', [
    'rm -r "{f}"',
    'rm "{f}"*',
    'rm "{f}" unwritten.txt ~/unwritten.txt',
    'cp other.txt "{f}"; rm "{f}"',
    'rm "{f}"; cp other.txt "{f}"; rm "{f}"',
    'rm "{f}"; cp other.txt "{f}"; timeout 5 rm "{f}"',
    './timeout 5 cat "{f}"; rm "{f}"',
    'cat <(python .tmp/regen.py); rm "{f}"',
    'rm "{f}" | python .tmp/regen.py',
    'git commit -m x; rm "{f}"',
])
def test_other_forms_are_not_approved(session, command, capsys):
    record(session['transcript'], session['target'])
    assert decide(session, command, capsys) != 'allow'


def test_a_script_ahead_asks_for_two_calls(session, capsys):
    record(session['transcript'], session['target'])
    script = session['target'].parent.parent / 'work' / '.tmp' / 'stop.py'
    script.parent.mkdir()
    script.write_text('print(1)\n')
    assert decide(session, 'python .tmp/stop.py; cat "{f}"; rm "{f}"; ls', capsys) == 'deny'


@pytest.mark.parametrize('written', [
    {'content': 'other'},
    {'tool': 'Edit'},
    {'error': True},
    {'answered': False},
], ids=['changed-since', 'not-a-write', 'failed', 'unanswered'])
def test_without_a_matching_write_it_prompts(session, written, capsys):
    record(session['transcript'], session['target'], **written)
    assert decide(session, 'rm "{f}"', capsys) is None


def test_a_write_of_another_file_does_not_count(session, capsys):
    record(session['transcript'], session['target'].with_name('else.json'))
    assert decide(session, 'rm "{f}"', capsys) is None


def test_a_subagent_write_counts(session, capsys):
    record(session['transcript'].with_suffix('') / 'subagents' / 'agent-a1.jsonl', session['target'])
    assert decide(session, 'rm "{f}"', capsys) == 'allow'


def test_a_written_file_named_through_a_folder_link_may_go(session, capsys):
    record(session['transcript'], session['target'])
    link = session['target'].parent.with_name('link')
    make_folder_link(session['target'].parent, link)
    session['target'] = link / 'names.json'
    assert decide(session, 'rm "{f}"', capsys) == 'allow'


def test_a_link_to_a_written_file_prompts(session, capsys):
    record(session['transcript'], session['target'])
    link = session['target'].with_name('link.json')
    try:
        link.symlink_to(session['target'])
    except OSError:
        pytest.skip('this account cannot make a file link')
    record(session['transcript'], link)
    session['target'] = link
    assert decide(session, 'rm "{f}"', capsys) is None
