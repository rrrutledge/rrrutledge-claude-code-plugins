"""The deferred-call files (prompts.py) and its launcher (tools/explain.py), with launches faked."""
import importlib.util
import json
import os
import subprocess
import sys
import time

import pytest

PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PLUGIN_DIR)

from safe_compounds import config, journal, prompts  # noqa: E402

_spec = importlib.util.spec_from_file_location('explain', os.path.join(PLUGIN_DIR, 'tools', 'explain.py'))
explain = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(explain)


@pytest.fixture
def env(tmp_path, monkeypatch):
    repo = tmp_path / 'repo'
    repo.mkdir()
    cfg = tmp_path / 'config.json'
    cfg.write_text(json.dumps({'auto_explain_repo': str(repo)}), encoding='utf-8')
    monkeypatch.setenv('SAFE_COMPOUNDS_CONFIG_JSON', str(cfg))
    monkeypatch.setenv('SAFE_COMPOUNDS_PROMPTS', str(tmp_path / 'calls'))
    monkeypatch.setenv('SAFE_COMPOUNDS_LEDGER', str(tmp_path / 'ledger.jsonl'))
    monkeypatch.delenv('SAFE_COMPOUNDS_NO_LAUNCH')
    monkeypatch.setattr(journal, '_last', None)
    started = []
    monkeypatch.setattr(prompts.session_mgr, 'load_module',
                        lambda name: type('L', (), {'spawn_background': staticmethod(started.append)}))
    config.reset()
    yield started
    config.reset()


def bash_entry(command, segment=None):
    return {'time': int(time.time()), 'tool': 'Bash', 'cwd': 'C:/work',
            'input': {'command': command}, 'segment': segment or command,
            'reason': 'segment not trusted', 'judge': None}


@pytest.mark.parametrize('entry, shape', [
    (bash_entry('glab api -X POST projects/1/merge_requests -f a=b'), 'glab api POST -X -f'),
    (bash_entry('glab api -XPOST projects/1/merge_requests'), 'glab api POST -X'),
    (bash_entry('http --method=put example.com'), 'http example.com PUT --method'),
    (bash_entry('DEBUG=1 sudo timeout 5 foo run --x'), 'foo run --x'),
    (bash_entry('sudo -u root foo run'), 'foo run'),
    (bash_entry('sudo -E foo deploy'), 'foo deploy'),
    (bash_entry('curl --request DELETE https://api.example.com/x'), 'curl DELETE --request'),
    (bash_entry('curl -d a=b https://api.example.com/x'), 'curl POST -d'),
    ({'tool': 'mcp__gmail__create_label', 'input': {'name': 'Receipts'}}, 'mcp__gmail__create_label'),
    (bash_entry('git -C some/repo log --oneline'), 'git log --oneline -C'),
    ({'tool': 'Workflow', 'input': {'name': 'code-review'}}, 'Workflow code-review'),
    (bash_entry('"C:/Program Files/Tool/tool.exe" export --out x'), 'tool export --out'),
    (bash_entry('foo --verbose'), 'foo --verbose'),
    (bash_entry('python -m pytest C:/me/repo/tests -q -p no:cacheprovider --ignore=C:/me/repo/t.py'),
     'python pytest --ignore -m -p -q'),
    (bash_entry('python -m pytest C:/me/repo/tests -q'), 'python pytest -m -q'),
    (bash_entry('python C:/Users/me/.tmp/send-report.py --to x -- --not-an-option'), 'python send-report.py --to'),
    (bash_entry('node ../other/.tmp/run.js'), 'node run.js'),
    (bash_entry('foo -C/c/me/repo --token=s3cret run'), 'foo run --token -C'),
    (bash_entry('ls -la'), 'ls -a -l'),
    (bash_entry('ls -l -a'), 'ls -a -l'),
    (bash_entry('rm -rfv /tmp/x'), 'rm -f -r -v'),
    (bash_entry('git commit -m "--force push to a client repo"'), 'git commit --force -m'),
    (bash_entry('mysql -pHunter2 db'), 'mysql db -p'),
    (bash_entry('mvn -Dpassword=hunter2 deploy'), 'mvn deploy -D'),
    (bash_entry('git push -u --force origin main'), 'git push --force -u'),
    (bash_entry('git clean -dfx'), 'git clean -d -f -x'),
    (bash_entry('git clean -fdx'), 'git clean -d -f -x'),
    (bash_entry('python -u .tmp/a.py'), 'python a.py -u'),
    (bash_entry('python -X utf8 .tmp/a.py DELETE'), 'python a.py -X'),
    (bash_entry('python send.py --to x -- -dfoo'), 'python send.py --to'),
    (bash_entry('cat /c/Users/me/secret-folder/notes.txt'), 'cat'),
    (bash_entry('cat /c/Users/me/clients/payroll.sh'), 'cat'),
    ({'tool': 'Edit', 'input': {'file_path': 'C:\\Users\\x\\Notes\\a.md'}}, 'Edit c:/users/x/notes'),
    ({'tool': 'mcp__srv__delete_thing', 'input': {}}, 'mcp__srv__delete_thing'),
])
def test_shape_key(entry, shape):
    assert explain.shape_key(entry) == shape


def test_slugs_of_similar_shapes_differ():
    assert explain.slug('Edit c:/a/b-c') != explain.slug('Edit c:/a-b/c')


def call(command, session='s1', transcript=''):
    prompts.set_call({'tool_name': 'Bash', 'tool_input': {'command': command},
                      'session_id': session, 'cwd': 'C:/w', 'transcript_path': transcript})


def prompt_for(command, session='s1'):
    """Claude Code's PermissionRequest for the Bash call, as the hook receives it."""
    prompts.on_prompt({'hook_event_name': 'PermissionRequest', 'tool_name': 'Bash',
                       'tool_input': {'command': command}, 'session_id': session})


def entries(folder):
    files = os.listdir(folder) if os.path.isdir(folder) else []
    return [prompts.read_lines(os.path.join(folder, f))[0] for f in files]


def queued():
    """The entry in each call file a prompt handed to the launcher."""
    return entries(prompts.calls_dir())


def pending():
    """The entry in each pending file the hook wrote for a deferred call."""
    return entries(prompts.pending_dir())


def transcript(tmp_path, *contents):
    """A transcript whose user messages hold `contents`, in order."""
    path = tmp_path / 'session.jsonl'
    path.write_text(''.join(json.dumps({'type': 'user', 'message': {'role': 'user', 'content': c}}) + '\n'
                            for c in contents), encoding='utf-8')
    return str(path)


def write_call(entry):
    os.makedirs(prompts.calls_dir(), exist_ok=True)
    path = os.path.join(prompts.calls_dir(), f'{time.time_ns()}.json')
    explain.append(path, entry)
    return path


def test_record_defer_writes_a_pending_call_and_starts_nothing(env):
    call('foo bar')
    prompts.record_defer('segment not trusted: foo bar', 'foo bar')
    [entry] = pending()
    assert (entry['tool'], entry['segment'], entry['session_id']) == ('Bash', 'foo bar', 's1')
    assert queued() == [] and env == []


def test_a_prompt_for_the_call_starts_the_launcher_on_it(env):
    call('foo bar')
    prompts.record_defer('segment not trusted: foo bar', 'foo bar')
    prompt_for('foo bar')
    [entry] = queued()
    assert entry['segment'] == 'foo bar' and pending() == []
    assert env and env[0][-2] == 'launch' and os.path.isfile(env[0][-1])


@pytest.mark.parametrize('command, session', [('other', 's1'), ('foo bar', 's2')])
def test_a_prompt_for_another_call_starts_nothing(env, command, session):
    call('foo bar')
    prompts.record_defer('segment not trusted: foo bar', 'foo bar')
    prompt_for(command, session)
    assert queued() == [] and env == [] and len(pending()) == 1


def test_the_hook_decides_nothing_on_a_permission_request():
    data = {'hook_event_name': 'PermissionRequest', 'tool_name': 'Bash', 'session_id': 's1',
            'tool_input': {'command': 'rm -rf /'}}
    result = subprocess.run([sys.executable, os.path.join(PLUGIN_DIR, 'hook.py')], input=json.dumps(data),
                            capture_output=True, text=True, timeout=60)
    assert (result.returncode, result.stdout) == (0, '')


def test_a_prompt_with_no_deferred_call_starts_nothing(env):
    prompt_for('foo bar')
    assert queued() == [] and env == []


def test_record_defer_keeps_a_long_input_as_valid_json_and_its_prompt_still_matches(env):
    call('foo ' + 'x' * 10000)
    prompts.record_defer('segment not trusted', 'foo')
    prompt_for('foo ' + 'x' * 10000)
    [entry] = queued()
    assert len(entry['input']['command']) == 4000 and entry['input']['truncated']


@pytest.mark.parametrize('folder', ['safe-compounds-investigations', 'safe-compounds-daily',
                                    'safe-compounds-to-main'])
@pytest.mark.parametrize('lead', ['', 'Daily digest for today '])
def test_record_defer_skips_a_call_from_safe_compounds_own_session(env, tmp_path, folder, lead):
    seed = f"{lead}Your task instructions are in 'C:\\repo\\.tmp\\{folder}\\x-1.md' - open it and begin"
    call('git show -o', transcript=transcript(tmp_path, seed))
    prompts.record_defer('segment not trusted', 'git show -o')
    assert pending() == []


@pytest.mark.parametrize('contents', [
    ["Your task instructions are in 'C:/repo/.tmp/drainer/seeds/wake.md' - open it"],
    ['Please look at .tmp/safe-compounds-investigations/x-1.md and tell me what it says'],
    ['fix the bug', [{'type': 'tool_result', 'tool_use_id': 't',
                      'content': "Your task instructions are in 'C:/r/.tmp/safe-compounds-investigations/a.md'"}]],
])
def test_record_defer_keeps_a_call_from_any_other_session(env, tmp_path, contents):
    call('git show -o', transcript=transcript(tmp_path, *contents))
    prompts.record_defer('segment not trusted', 'git show -o')
    assert len(pending()) == 1


def test_record_defer_does_nothing_for_a_call_with_no_session_id(env):
    call('foo', session='')
    prompts.record_defer('segment not trusted: foo', 'foo')
    assert pending() == [] and queued() == [] and env == []


def test_record_defer_does_nothing_without_the_config(env, monkeypatch, tmp_path):
    monkeypatch.setenv('SAFE_COMPOUNDS_CONFIG_JSON', str(tmp_path / 'missing.json'))
    config.reset()
    call('foo')
    prompts.record_defer('segment not trusted: foo', 'foo')
    assert pending() == []


def test_launch_starts_a_session_for_every_call_with_its_own_brief_and_branch(env, monkeypatch):
    launched = []
    monkeypatch.setattr(explain, 'spawn', lambda repo, shape, brief: launched.append((shape, brief)) or 'sid')
    monkeypatch.setattr(explain, 'branches_on_origin', lambda repo, shape: set())
    explain.append(prompts.ledger_path(), {'time': 0, 'shape': 'baz list', 'status': 'stays-prompt',
                                           'reason': 'writes a file'})
    for command in ('foo bar 1', 'foo bar 2', 'baz list'):
        explain.launch(write_call(bash_entry(command)))
    assert [shape for shape, _ in launched] == ['foo bar', 'foo bar', 'baz list']
    assert len({brief for _, brief in launched}) == 3
    ledger = prompts.read_lines(prompts.ledger_path())
    foo_branches = [e['branch'] for e in ledger if e.get('shape') == 'foo bar']
    assert len(set(foo_branches)) == 2
    assert all(b.startswith('safe-compounds-lesson/' + explain.branch_id('foo bar')) for b in foo_branches)
    assert ledger[-1]['session_id'] == 'sid'
    with open(launched[0][1], encoding='utf-8') as f:
        first = f.read()
    assert '## Call: ' in first and 'This is the first prompt of this shape.' in first
    with open(launched[1][1], encoding='utf-8') as f:
        second = f.read()
    assert 'investigation launched (session `sid`)' in second and 'not yet gathered' not in second
    with open(launched[2][1], encoding='utf-8') as f:
        assert 'verdict `stays-prompt` - writes a file' in f.read()
    assert queued() == []


def test_the_brief_carries_the_whole_command_in_a_fence_the_command_cannot_close(env, monkeypatch):
    launched = []
    monkeypatch.setattr(explain, 'spawn', lambda repo, shape, brief: launched.append(brief) or 'sid')
    monkeypatch.setattr(explain, 'branches_on_origin', lambda repo, shape: set())
    command = 'foo --opt="a&$top=50" ' + 'x' * 900 + ' "```inner```"'
    explain.launch(write_call(bash_entry(command)))
    with open(launched[0], encoding='utf-8') as f:
        text = f.read()
    assert f'### Command\n````\n{command}\n````\n' in text


def test_the_brief_says_which_earlier_lesson_branches_origin_still_holds(env, monkeypatch):
    launched = []
    monkeypatch.setattr(explain, 'spawn', lambda repo, shape, brief: launched.append(brief) or 'sid')
    monkeypatch.setattr(explain, 'branches_on_origin', lambda repo, shape: {'safe-compounds-lesson/open'})
    for branch in ('open', 'gone'):
        explain.append(prompts.ledger_path(), {'time': 0, 'shape': 'foo', 'status': 'block-rule',
                                               'reason': 'r', 'branch': f'safe-compounds-lesson/{branch}'})
    explain.append(prompts.ledger_path(), {'time': 0, 'shape': 'foo', 'status': 'launched',
                                           'branch': 'safe-compounds-lesson/unpushed'})
    explain.launch(write_call(bash_entry('foo')))
    with open(launched[0], encoding='utf-8') as f:
        text = f.read()
    assert '`safe-compounds-lesson/open` (still on origin, not yet gathered by the daily job)' in text
    assert '`safe-compounds-lesson/gone` (gone from origin' in text
    assert 'unpushed' not in text


def test_the_brief_keeps_only_the_latest_history(env, monkeypatch):
    launched = []
    monkeypatch.setattr(explain, 'spawn', lambda repo, shape, brief: launched.append(brief) or 'sid')
    monkeypatch.setattr(explain, 'branches_on_origin', lambda repo, shape: set())
    for n in range(explain.HISTORY_LINES + 3):
        explain.append(prompts.ledger_path(), {'time': 0, 'shape': 'foo', 'status': 'stays-prompt',
                                               'reason': f'reason {n}'})
    explain.launch(write_call(bash_entry('foo')))
    with open(launched[0], encoding='utf-8') as f:
        text = f.read()
    assert '3 older entries left out' in text and 'reason 2\n' not in text and 'reason 3\n' in text


def test_a_failed_launch_is_recorded_and_the_call_file_removed(env, monkeypatch):
    def spawn(repo, shape, brief):
        raise TimeoutError
    monkeypatch.setattr(explain, 'spawn', spawn)
    explain.launch(write_call(bash_entry('foo')))
    assert [e['status'] for e in prompts.read_lines(prompts.ledger_path())] == ['launch-failed']
    assert queued() == []


def stays(covers='', question='', shape='taskkill', time_=0):
    explain.append(prompts.ledger_path(), {'time': time_, 'shape': shape, 'status': 'stays-prompt',
                                           'reason': 'r', 'covers': covers, 'question': question})


def test_a_repeat_its_settled_pattern_matches_starts_nothing_and_is_recorded(env, monkeypatch):
    launched = []
    monkeypatch.setattr(explain, 'spawn', lambda repo, shape, brief: launched.append(shape) or 'sid')
    stays(covers=r'taskkill //PID \d+ //T //F', time_=5)
    explain.append(prompts.ledger_path(), {'time': 6, 'shape': 'taskkill', 'status': 'launched', 'session_id': 'a'})
    stays()
    explain.launch(write_call(bash_entry('taskkill //PID 22952 //T //F; python x.py', 'taskkill //PID 22952 //T //F')))
    explain.launch(write_call(bash_entry('taskkill //PID 3 //T //F')))
    assert launched == [] and queued() == []
    entries = prompts.read_lines(prompts.ledger_path())[-2:]
    assert [(e['status'], e['covers'], e['verdict_time'], 'segment' in e) for e in entries] == [
        ('settled-repeat', r'taskkill //PID \d+ //T //F', 5, False)] * 2


PATTERN = r'taskkill //PID \d+ //T //F'


@pytest.mark.parametrize('ledger, segment', [
    ([], 'taskkill //PID 1 //T //F'),
    ([('stays-prompt', PATTERN, '')], 'taskkill //PID 1 //T //F //IM x'),
    ([('stays-prompt', PATTERN, 'any PID?')], 'taskkill //PID 1 //T //F'),
    ([('stays-prompt', PATTERN, ''), ('stays-prompt', '', 'any PID?')], 'taskkill //PID 1 //T //F'),
    ([('stays-prompt', PATTERN, ''), ('covered', '', '')], 'taskkill //PID 1 //T //F'),
    ([('stays-prompt', PATTERN, ''), ('allow-rule', '', '')], 'taskkill //PID 1 //T //F'),
    ([('stays-prompt', PATTERN, ''), ('launched', '', '')], 'taskkill //PID 1 //T //F'),
    ([('stays-prompt', PATTERN, ''), ('handed-over', '', '')], 'taskkill //PID 1 //T //F'),
    ([('stays-prompt', '', '')], 'taskkill //PID 1 //T //F'),
    ([('stays-prompt', '[', '')], 'taskkill //PID 1 //T //F'),
])
def test_a_repeat_launches_unless_a_settled_pattern_matches_it(env, monkeypatch, ledger, segment):
    launched = []
    monkeypatch.setattr(explain, 'spawn', lambda repo, shape, brief: launched.append(shape) or 'sid')
    monkeypatch.setattr(explain, 'branches_on_origin', lambda repo, shape: set())
    for status, covers, question in ledger:
        explain.append(prompts.ledger_path(), {'time': 0, 'shape': 'taskkill', 'status': status,
                                               'reason': 'r', 'covers': covers, 'question': question})
    explain.launch(write_call(bash_entry(segment)))
    assert launched == ['taskkill']


def test_a_non_bash_call_matches_against_its_input_unless_cut_short():
    ledger = [{'shape': 'mcp__cal__delete_event', 'status': 'stays-prompt', 'covers': r'\{"event_id": "\w+"\}'}]
    call_ = {'tool': 'mcp__cal__delete_event', 'input': {'event_id': 'abc'}}
    assert explain.settled_cover(ledger, 'mcp__cal__delete_event', call_) is ledger[0]
    call_['input']['truncated'] = True
    assert explain.settled_cover(ledger, 'mcp__cal__delete_event', call_) is None


def test_record_keeps_the_covers_pattern_and_refuses_a_bad_one(env, monkeypatch, capsys):
    monkeypatch.setattr(sys, 'argv', ['explain.py', 'record', '--shape', 'taskkill', '--verdict', 'stays-prompt',
                                      '--reason', 'r', '--covers', r'taskkill //PID \d+'])
    explain.main()
    assert prompts.read_lines(prompts.ledger_path())[-1]['covers'] == r'taskkill //PID \d+'
    monkeypatch.setattr(sys, 'argv', ['explain.py', 'record', '--shape', 'taskkill', '--verdict', 'stays-prompt',
                                      '--reason', 'r', '--covers', '['])
    with pytest.raises(SystemExit):
        explain.main()


def test_the_brief_shows_a_verdicts_covers_pattern(env, monkeypatch):
    launched = []
    monkeypatch.setattr(explain, 'spawn', lambda repo, shape, brief: launched.append(brief) or 'sid')
    monkeypatch.setattr(explain, 'branches_on_origin', lambda repo, shape: set())
    stays(covers=PATTERN)
    explain.launch(write_call(bash_entry('cd x && taskkill //IM x', 'taskkill //IM x')))
    with open(launched[0], encoding='utf-8') as f:
        text = f.read()
    assert f'; covers pattern: `{PATTERN}`' in text
    assert '### Covers match text (a covers pattern must match all of it)\n```\ntaskkill //IM x\n```' in text


def test_launch_removes_stale_call_and_pending_files(env, monkeypatch):
    monkeypatch.setattr(explain, 'spawn', lambda repo, shape, brief: 'sid')
    long_ago = time.time() - explain.STALE_CALL_SECONDS - 60
    call('never prompted')
    prompts.record_defer('segment not trusted', 'never prompted')
    [unclaimed] = [os.path.join(prompts.pending_dir(), f) for f in os.listdir(prompts.pending_dir())]
    orphan = write_call(bash_entry('old'))
    for path in (orphan, unclaimed):
        os.utime(path, (long_ago, long_ago))
    explain.launch(write_call(bash_entry('foo')))
    assert not os.path.exists(orphan) and not os.path.exists(unclaimed)


def test_launch_starts_a_session_for_each_call_whatever_session_it_came_from(env, monkeypatch):
    briefs = []
    monkeypatch.setattr(explain, 'spawn', lambda repo, shape, brief: briefs.append(brief) or 'sid')
    monkeypatch.setattr(explain, 'branches_on_origin', lambda repo, shape: set())
    for session in ('user', 'inv-1', 'inv-2'):
        explain.launch(write_call(dict(bash_entry('git push'), session_id=session)))
    assert len(briefs) == 3 and len(set(briefs)) == 3


def test_start_session_leaves_the_prompting_session_out_as_parent(env, monkeypatch, tmp_path):
    """ensure-session names $CLAUDE_CODE_SESSION_ID as the parent its duplicate check skips; an
    investigation must list the prompting session as a peer instead, so a repeat can hand back to it."""
    seen = {}
    brief = tmp_path / 'b.md'
    brief.write_text('# b\n', encoding='utf-8')
    monkeypatch.setattr(explain.session_mgr, 'script_path', lambda name: 'ensure-session.py')
    monkeypatch.setenv('CLAUDE_CODE_SESSION_ID', 'prompting-session')

    def run(args, env=None, **kw):
        seen['env'] = env
        (tmp_path / 'b.md.session').write_text('new-guid', encoding='utf-8')
        return type('R', (), {'returncode': 0, 'stdout': '', 'stderr': ''})

    monkeypatch.setattr(explain.subprocess, 'run', run)
    assert explain.start_session(str(tmp_path), 't', str(brief)) == 'new-guid'
    assert 'CLAUDE_CODE_SESSION_ID' not in seen['env']


def test_start_session_names_the_work_and_reads_a_hand_over(env, monkeypatch, tmp_path):
    seen = {}
    brief = tmp_path / 'b.md'
    brief.write_text('# b\n', encoding='utf-8')
    monkeypatch.setattr(explain.session_mgr, 'script_path', lambda name: 'ensure-session.py')

    def run(args, env=None, **kw):
        seen['args'] = args
        seen['note'] = (tmp_path / 'b.md.note').read_text(encoding='utf-8')
        (tmp_path / 'b.md.session').write_text('holder-guid', encoding='utf-8')
        return type('R', (), {'returncode': 3, 'stdout': '', 'stderr': ''})

    monkeypatch.setattr(explain.subprocess, 'run', run)
    got = explain.start_session(str(tmp_path), 't', str(brief), 'safe-compounds:foo', 'the note')
    assert isinstance(got, explain.Handed) and got == 'holder-guid'
    args = seen['args']
    assert args[args.index('--work') + 1] == 'safe-compounds:foo'
    assert seen['note'] == 'the note' and not (tmp_path / 'b.md.note').exists()


def test_start_session_launches_plainly_when_session_mgr_predates_work_keys(env, monkeypatch, tmp_path):
    runs = []
    brief = tmp_path / 'b.md'
    brief.write_text('# b\n', encoding='utf-8')
    monkeypatch.setattr(explain.session_mgr, 'script_path', lambda name: 'ensure-session.py')

    def run(args, env=None, **kw):
        runs.append(args)
        (tmp_path / 'b.md.session').write_text('new-guid', encoding='utf-8')
        return type('R', (), {'returncode': 2 if '--work' in args else 0, 'stdout': '', 'stderr': ''})

    monkeypatch.setattr(explain.subprocess, 'run', run)
    got = explain.start_session(str(tmp_path), 't', str(brief), 'safe-compounds:foo', 'the note')
    assert got == 'new-guid' and not isinstance(got, explain.Handed)
    assert len(runs) == 2 and '--work' not in runs[1] and '--keep-open' in runs[1]


def test_spawn_names_the_shape_as_the_work(env, monkeypatch):
    seen = []
    monkeypatch.setattr(explain, 'start_session',
                        lambda repo, title, brief, work=None, note=None: seen.append((work, note)) or 'sid')
    explain.spawn('repo', 'git push', os.path.join('a', 'b.md'))
    [(work, note)] = seen
    assert work == 'safe-compounds:git push' and '`a/b.md`' in note


def test_a_hand_over_is_recorded_in_place_of_a_launch(env, monkeypatch):
    briefs = []
    monkeypatch.setattr(explain, 'spawn', lambda repo, shape, brief: briefs.append(brief) or explain.Handed('running'))
    monkeypatch.setattr(explain, 'branches_on_origin', lambda repo, shape: set())
    explain.launch(write_call(bash_entry('foo')))
    [entry] = prompts.read_lines(prompts.ledger_path())
    assert (entry['status'], entry['session_id'], entry['brief']) == ('handed-over', 'running', briefs[0])


def test_a_hand_over_stays_out_of_the_next_brief(env, monkeypatch):
    briefs = []
    monkeypatch.setattr(explain, 'spawn', lambda repo, shape, brief: briefs.append(brief) or 'sid')
    monkeypatch.setattr(explain, 'branches_on_origin', lambda repo, shape: set())
    explain.append(prompts.ledger_path(), {'time': 0, 'shape': 'foo', 'status': 'handed-over',
                                           'session_id': 'running', 'brief': 'x'})
    explain.launch(write_call(bash_entry('foo')))
    with open(briefs[0], encoding='utf-8') as f:
        assert 'handed-over' not in f.read()


# ------------------------------------------------------------------- daily ---
class FakeGit:
    """Stands in for `explain.git`: remote branches, which are on main, which merges conflict."""

    def __init__(self, lessons=(), learned=False, merged=(), conflicts=()):
        self.remote = [f'origin/safe-compounds-lesson/{n}' for n in lessons]
        self.learned = learned
        self.merged = {f'origin/safe-compounds-lesson/{n}' for n in merged}
        self.conflicts = {f'origin/safe-compounds-lesson/{n}' for n in conflicts}
        self.calls = []

    def __call__(self, repo, *args):
        self.calls.append(args)
        out, code = '', 0
        if args[0] == 'for-each-ref':
            out = '\n'.join(self.remote)
        elif args[:2] == ('merge-base', '--is-ancestor'):
            code = 0 if args[2] in self.merged else 1
        elif args[0] == 'rev-parse':
            code = 0 if args[-1] == 'origin/safe-compounds-learned' and self.learned else 1
        elif args[0] == 'merge' and args[-1] in self.conflicts:
            code = 1
        return type('R', (), {'returncode': code, 'stdout': out, 'stderr': ''})()


@pytest.fixture
def daily_env(env, monkeypatch, tmp_path):
    state = type('S', (), {})()
    state.sync = 'Nothing new to propose.'
    state.sessions = []
    state.git = FakeGit()
    state.heads = set()
    state.live = set()
    monkeypatch.setattr(explain, 'open_pr_heads', lambda repo: state.heads)
    monkeypatch.setattr(explain, 'live_session_ids', lambda: state.live)
    monkeypatch.setattr(explain, 'run_sync', lambda branch: state.sync)
    monkeypatch.setattr(explain, 'git', lambda repo, *a: state.git(repo, *a))
    monkeypatch.setattr(explain, 'fresh_worktree', lambda repo, branch, date: str(tmp_path / 'wt'))
    monkeypatch.setattr(explain, 'start_session',
                        lambda repo, title, brief: state.sessions.append((title, brief)) or 'daily-sid')
    return state


def brief_text(state):
    with open(state.sessions[0][1], encoding='utf-8') as f:
        return f.read()


def test_daily_launches_nothing_when_nothing_is_new(daily_env):
    explain.daily()
    assert daily_env.sessions == []
    assert prompts.read_lines(prompts.ledger_path()) == []


def test_daily_merges_only_branches_not_on_main(daily_env):
    daily_env.git = FakeGit(lessons=('aaa', 'bbb'), merged=('bbb',))
    explain.daily()
    merges = [c[-1] for c in daily_env.git.calls if c[0] == 'merge' and c[1] == '--no-ff']
    assert merges == ['origin/safe-compounds-lesson/aaa']
    assert ('push', 'origin', '--delete', 'safe-compounds-lesson/aaa') in daily_env.git.calls
    assert len(daily_env.sessions) == 1


def test_daily_lists_a_conflict_and_keeps_its_branch(daily_env):
    daily_env.git = FakeGit(lessons=('aaa', 'ccc'), conflicts=('ccc',))
    explain.daily()
    assert ('merge', '--abort') in daily_env.git.calls
    assert ('push', 'origin', '--delete', 'safe-compounds-lesson/ccc') not in daily_env.git.calls
    text = brief_text(daily_env)
    assert 'Branches that conflict, for you to merge (1)' in text and '`safe-compounds-lesson/ccc`' in text
    assert 'Lessons merged (1)' in text


def test_daily_writes_a_marker_with_the_sessions_id(daily_env):
    daily_env.git = FakeGit(lessons=('aaa',))
    explain.daily()
    marker = prompts.read_lines(prompts.ledger_path())[-1]
    assert marker['status'] == 'daily' and marker['session_id'] == 'daily-sid'
    assert daily_env.sessions[0][0].startswith('safe-compounds: lessons from ')


def test_daily_brief_carries_verdicts_questions_and_the_rolling_branch(daily_env):
    explain.append(prompts.ledger_path(), {'shape': 'old', 'status': 'stays-prompt', 'reason': 'before'})
    explain.append(prompts.ledger_path(), {'status': 'daily', 'time': 1})
    explain.append(prompts.ledger_path(), {'shape': 'foo', 'status': 'allow-rule', 'reason': 'read-only',
                                           'branch': 'safe-compounds-lesson/aaa', 'question': 'Allow foo?'})
    explain.append(prompts.ledger_path(), {'shape': 'bar', 'status': 'stays-prompt', 'reason': 'deletes'})
    daily_env.git = FakeGit(lessons=('aaa',), learned=True)
    daily_env.sync = 'Proposed:\n- `baz`: whole program - reason'
    explain.daily()
    text = brief_text(daily_env)
    assert 'carried onto the lessons branch: yes' in text
    assert '`safe-compounds-lesson/aaa`: allow-rule - read-only' in text
    assert '`bar`: stays-prompt - deletes' in text
    assert 'Allow foo?' in text and '`baz`: whole program' in text
    assert '`old`' not in text
    assert ('push', 'origin', '--delete', 'safe-compounds-learned') not in daily_env.git.calls


def test_daily_leaves_everything_for_a_retry_when_the_launch_fails(daily_env, monkeypatch):
    monkeypatch.setattr(explain, 'start_session', lambda repo, title, brief: None)
    daily_env.git = FakeGit(lessons=('aaa',))
    explain.daily()
    assert ('push', 'origin', '--delete', 'safe-compounds-lesson/aaa') not in daily_env.git.calls
    assert prompts.read_lines(prompts.ledger_path()) == []


def test_daily_stays_quiet_about_covered_calls(daily_env):
    explain.append(prompts.ledger_path(), {'shape': 'foo', 'status': 'covered', 'reason': 'main'})
    explain.daily()
    assert daily_env.sessions == []


def test_delete_merged_deletes_only_what_the_lessons_branch_holds(env, monkeypatch, tmp_path):
    origin, repo = str(tmp_path / 'origin.git'), str(tmp_path / 'clone')

    def run(*args):
        subprocess.run(['git', '-C', repo, '-c', 'user.name=t', '-c', 'user.email=t@t', *args],
                       check=True, capture_output=True)

    subprocess.run(['git', 'init', '--bare', origin], check=True, capture_output=True)
    subprocess.run(['git', 'clone', origin, repo], check=True, capture_output=True)
    run('commit', '--allow-empty', '-m', 'held')
    for name in ('safe-compounds-lessons', 'safe-compounds-lesson/held', 'safe-compounds-lesson/own'):
        run('push', 'origin', f'HEAD:refs/heads/{name}')
    run('commit', '--allow-empty', '-m', 'new')
    run('push', 'origin', 'HEAD:refs/heads/safe-compounds-lesson/new')
    monkeypatch.setattr(explain, 'PLUGIN_DIR', os.path.join(repo, 'plugins', 'safe-compounds'))
    monkeypatch.setattr(explain, 'open_pr_heads', lambda repo: {'safe-compounds-lesson/own'})
    monkeypatch.setattr(explain, 'live_session_ids', lambda: set())
    explain.delete_merged()
    left = subprocess.run(['git', '-C', origin, 'for-each-ref', '--format=%(refname:lstrip=2)', 'refs/heads/safe-compounds-lesson'],
                          check=True, capture_output=True, text=True).stdout.split()
    assert left == ['safe-compounds-lesson/new', 'safe-compounds-lesson/own']


# ----------------------------------------------------------- trace-waiting ---
def test_waiting_branches_are_the_unmerged_ones_with_a_chosen_rule(monkeypatch):
    on_origin = {'origin/safe-compounds-lesson/rule', 'origin/safe-compounds-lesson/merged',
                 'origin/safe-compounds-lesson/prompt', 'origin/safe-compounds-lesson/gathered',
                 'origin/safe-compounds-lessons'}

    def git(repo, *args):
        if args[0] == 'rev-parse':
            code = 0 if args[-1] in on_origin else 1
        else:
            held = '/merged' if args[3] == 'origin/main' else '/gathered'
            code = 0 if args[2].endswith(held) else 1
        return type('R', (), {'returncode': code})()
    monkeypatch.setattr(explain, 'git', git)
    ledger = [{'status': status, 'branch': f'safe-compounds-lesson/{name}'}
              for name, status in (('rule', 'allow-rule'), ('merged', 'block-rule'),
                                   ('prompt', 'stays-prompt'), ('gone', 'allow-rule'),
                                   ('gathered', 'allow-rule'))]
    before_daily = [{'status': 'allow-rule', 'branch': 'safe-compounds-lesson/prompt'}, {'status': 'daily'}]
    assert explain.waiting_branches('repo', before_daily + ledger, set(), set()) == [
        'safe-compounds-lesson/rule', 'safe-compounds-lessons']


def test_a_branch_taken_to_main_keeps_waiting_past_the_daily_run(monkeypatch):
    names = ('own-pr', 'opening', 'still-open', 'ended')
    on_origin = {f'origin/safe-compounds-lesson/{n}' for n in names} | {'origin/safe-compounds-lessons'}

    def git(repo, *args):
        code = (0 if args[-1] in on_origin else 1) if args[0] == 'rev-parse' else 1
        return type('R', (), {'returncode': code})()
    monkeypatch.setattr(explain, 'git', git)
    ledger = [{'status': 'allow-rule', 'branch': 'safe-compounds-lesson/own-pr'},
              {'status': 'to-main', 'branch': 'safe-compounds-lesson/still-open', 'session_id': 'live-sid'},
              {'status': 'to-main', 'branch': 'safe-compounds-lesson/ended', 'session_id': 'gone-sid'},
              {'status': 'daily'},
              {'status': 'to-main', 'branch': 'safe-compounds-lesson/opening'}]
    heads = {'safe-compounds-lesson/own-pr', 'some-feature'}
    assert explain.waiting_branches('repo', ledger, heads, {'live-sid'}) == [
        'safe-compounds-lesson/opening', 'safe-compounds-lesson/own-pr',
        'safe-compounds-lesson/still-open', 'safe-compounds-lessons']


def test_earlier_branches_are_same_shape_launches_with_no_verdict(monkeypatch):
    held = {'origin/safe-compounds-lesson/live', 'origin/safe-compounds-lesson/dead',
            'origin/safe-compounds-lesson/judged', 'origin/safe-compounds-lesson/other',
            'origin/safe-compounds-lesson/noid'}

    def git(repo, *args):
        code = (0 if args[-1] in held else 1) if args[0] == 'rev-parse' else 1
        return type('R', (), {'returncode': code})()
    monkeypatch.setattr(explain, 'git', git)
    ledger = [{'status': 'launched', 'shape': 'S', 'branch': 'safe-compounds-lesson/live', 'session_id': 'aaaa'},
              {'status': 'launched', 'shape': 'S', 'branch': 'safe-compounds-lesson/dead', 'session_id': 'bbbb'},
              {'status': 'launched', 'shape': 'S', 'branch': 'safe-compounds-lesson/judged', 'session_id': 'cccc'},
              {'status': 'allow-rule', 'shape': 'S', 'branch': 'safe-compounds-lesson/judged'},
              {'status': 'launched', 'shape': 'T', 'branch': 'safe-compounds-lesson/other', 'session_id': 'dddd'},
              {'status': 'launched', 'shape': 'S', 'branch': 'safe-compounds-lesson/noid'},
              {'status': 'launched', 'shape': 'S', 'branch': 'safe-compounds-lesson/pushed-never', 'session_id': 'eeee'}]
    assert explain.earlier_branches('repo', ledger, 'S', {'aaaa-full-id'}) == [
        ('safe-compounds-lesson/dead', 'bbbb', 'gone'),
        ('safe-compounds-lesson/live', 'aaaa', 'live'),
        ('safe-compounds-lesson/noid', '', 'unknown')]
    assert explain.earlier_branches('repo', ledger, 'S', None)[0] == ('safe-compounds-lesson/dead', 'bbbb', 'unknown')


def test_unreadable_open_prs_count_every_branch_ever_taken_to_main():
    ledger = [{'status': 'to-main', 'branch': 'safe-compounds-lesson/old', 'session_id': 'gone-sid'},
              {'status': 'daily'}]
    assert explain.taken_to_main(ledger, None, set()) == {'safe-compounds-lesson/old'}


def test_daily_leaves_out_and_keeps_a_branch_taken_to_main(daily_env):
    daily_env.git = FakeGit(lessons=('aaa', 'own', 'opening'))
    daily_env.heads = {'safe-compounds-lesson/own'}
    explain.append(prompts.ledger_path(), {'status': 'to-main', 'branch': 'safe-compounds-lesson/opening'})
    explain.daily()
    merges = [c[-1] for c in daily_env.git.calls if c[0] == 'merge' and c[1] == '--no-ff']
    assert merges == ['origin/safe-compounds-lesson/aaa']
    deleted = [c[-1] for c in daily_env.git.calls if c[:3] == ('push', 'origin', '--delete')]
    assert deleted == ['safe-compounds-lesson/aaa']


# ----------------------------------------------------------------- to-main ---
BRANCH = 'safe-compounds-lesson/abc-123456'


@pytest.fixture
def to_main_env(env, monkeypatch, tmp_path):
    state = type('S', (), {})()
    state.on_origin = {f'origin/{BRANCH}'}
    state.holders = set()
    state.heads = set()
    state.live = set()
    state.sessions = []
    state.session_id = 'new-sid'

    def git(repo, *args):
        if args[0] == 'rev-parse':
            code = 0 if args[-1] in state.on_origin else 1
        elif args[:2] == ('merge-base', '--is-ancestor'):
            code = 0 if args[3] in state.holders else 1
        else:
            code = 0
        return type('R', (), {'returncode': code, 'stdout': '', 'stderr': ''})()
    monkeypatch.setattr(explain, 'git', git)
    monkeypatch.setattr(explain, 'open_pr_heads', lambda repo: state.heads)
    monkeypatch.setattr(explain, 'live_session_ids', lambda: state.live)
    monkeypatch.setattr(explain, 'to_main_worktree', lambda repo, branch: ('wt-path', True))
    monkeypatch.setattr(explain, 'start_session',
                        lambda repo, title, brief: state.sessions.append((title, brief)) or state.session_id)
    monkeypatch.setattr(explain, 'PLUGIN_DIR', str(tmp_path / 'repo' / 'plugins' / 'safe-compounds'))
    return state


def run_to_main(branch=BRANCH):
    explain.to_main(type('A', (), {'branch': branch, 'shape': 'node --test'})())


def test_to_main_starts_a_session_and_records_it(to_main_env, capsys):
    explain.append(prompts.ledger_path(), {'status': 'allow-rule', 'branch': BRANCH, 'shape': 'node --test',
                                           'reason': 'runs tests only'})
    run_to_main()
    title, brief = to_main_env.sessions[0]
    assert title == 'safe-compounds: `node --test` rule to main'
    with open(brief, encoding='utf-8') as f:
        text = f.read()
    assert f'Branch: `{BRANCH}`' in text and 'runs tests only' in text and 'to-main-prompt.md' in text
    assert 'Worktree: `wt-path`' in text and 'Merging origin/main conflicts: yes' in text
    entries = [{k: v for k, v in e.items() if k != 'time'} for e in prompts.read_lines(prompts.ledger_path())]
    pending = {'shape': 'node --test', 'status': 'to-main', 'branch': BRANCH}
    assert entries[1:] == [pending, dict(pending, session_id='new-sid')]
    assert 'Started session new-sid' in capsys.readouterr().out


def test_a_launch_still_starting_blocks_a_second_one(to_main_env, capsys):
    explain.append(prompts.ledger_path(), {'time': int(time.time()), 'status': 'to-main', 'branch': BRANCH})
    run_to_main()
    assert to_main_env.sessions == []
    assert 'to-main session started for it' in capsys.readouterr().out


def test_a_launch_that_never_returned_stops_blocking_after_the_daily_run(to_main_env):
    explain.append(prompts.ledger_path(), {'time': int(time.time()) - explain.PENDING_SECONDS - 1,
                                           'status': 'to-main', 'branch': BRANCH})
    explain.append(prompts.ledger_path(), {'status': 'daily'})
    run_to_main()
    assert len(to_main_env.sessions) == 1


def test_unreadable_open_prs_still_start_a_session(to_main_env):
    to_main_env.heads = None
    run_to_main()
    assert len(to_main_env.sessions) == 1


@pytest.mark.parametrize('setup, who', [
    (lambda s: s.holders.add('origin/main'), 'main holds it'),
    (lambda s: s.holders.add('origin/safe-compounds-lessons'), 'daily lessons session'),
    (lambda s: (s.heads.add('other-pr'), s.holders.add('origin/other-pr')), 'open PR from `other-pr`'),
    (lambda s: s.on_origin.clear(), 'gone from origin'),
    (lambda s: s.live.add('old-sid'), 'to-main session started for it'),
])
def test_to_main_starts_nothing_when_someone_already_takes_it(to_main_env, capsys, setup, who):
    explain.append(prompts.ledger_path(), {'status': 'to-main', 'branch': BRANCH, 'session_id': 'old-sid'})
    explain.append(prompts.ledger_path(), {'status': 'daily'})
    setup(to_main_env)
    run_to_main()
    assert to_main_env.sessions == []
    assert who in capsys.readouterr().out


def test_to_main_relaunches_when_the_earlier_session_has_ended(to_main_env):
    explain.append(prompts.ledger_path(), {'status': 'to-main', 'branch': BRANCH, 'session_id': 'old-sid'})
    explain.append(prompts.ledger_path(), {'status': 'daily'})
    run_to_main()
    assert len(to_main_env.sessions) == 1


def test_a_declined_branch_stops_counting_as_waiting(monkeypatch):
    monkeypatch.setattr(explain, 'git', lambda repo, *a: type('R', (), {
        'returncode': 0 if a[0] == 'rev-parse' else 1})())
    ledger = [{'status': 'allow-rule', 'branch': BRANCH},
              {'status': 'to-main', 'branch': BRANCH, 'session_id': 'live-sid'},
              {'status': 'to-main-declined', 'branch': BRANCH}]
    assert explain.waiting_branches('repo', ledger, set(), {'live-sid'}) == ['safe-compounds-lessons']


def test_to_main_turns_away_a_branch_that_is_no_lesson(to_main_env, capsys):
    run_to_main('safe-compounds-learned')
    assert to_main_env.sessions == []
    assert 'no lesson branch' in capsys.readouterr().out


def test_a_timed_out_launch_keeps_its_pending_entry(to_main_env, monkeypatch):
    def timeout(repo, title, brief):
        raise explain.subprocess.TimeoutExpired('spawn', 180)
    monkeypatch.setattr(explain, 'start_session', timeout)
    run_to_main()
    assert [e['status'] for e in prompts.read_lines(prompts.ledger_path())] == ['to-main']


def test_to_main_leaves_the_lessons_branch_to_its_session(to_main_env, capsys):
    to_main_env.on_origin.add('origin/safe-compounds-lessons')
    to_main_env.holders.add('origin/safe-compounds-lessons')
    run_to_main('safe-compounds-lessons')
    assert to_main_env.sessions == []
    assert 'daily lessons session' in capsys.readouterr().out


def test_a_failed_launch_ends_its_entry_so_a_retry_starts_one(to_main_env):
    to_main_env.session_id = None
    run_to_main()
    ledger = prompts.read_lines(prompts.ledger_path())
    assert [e['status'] for e in ledger] == ['to-main', 'to-main-failed']
    assert explain.taken_to_main(ledger, set(), set()) == set()
    to_main_env.session_id = 'new-sid'
    run_to_main()
    assert len(to_main_env.sessions) == 2


def test_a_declined_branch_no_longer_counts_as_taken_while_its_session_stays_open():
    ledger = [{'status': 'to-main', 'branch': 'safe-compounds-lesson/x', 'session_id': 'live-sid'},
              {'status': 'to-main-declined', 'branch': 'safe-compounds-lesson/x'}]
    assert explain.taken_to_main(ledger, set(), {'live-sid'}) == set()
    assert explain.taken_to_main(ledger, None, {'live-sid'}) == set()


def test_daily_keeps_a_branch_taken_to_main_while_it_ran(daily_env, monkeypatch):
    daily_env.git = FakeGit(lessons=('aaa',))
    real_start = explain.start_session

    def start(repo, title, brief):
        explain.append(prompts.ledger_path(), {'status': 'to-main', 'branch': 'safe-compounds-lesson/aaa'})
        return real_start(repo, title, brief)
    monkeypatch.setattr(explain, 'start_session', start)
    explain.daily()
    assert ('push', 'origin', '--delete', 'safe-compounds-lesson/aaa') not in daily_env.git.calls
