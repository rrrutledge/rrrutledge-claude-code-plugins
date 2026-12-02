"""Start an investigation for every call the hook handed to the user, and keep their verdicts.

The hook writes each deferred call to a file of its own
(safe_compounds/prompts.py) and starts `launch` on it in the background. The
other subcommands are what an investigation session runs
(plugins/safe-compounds/investigate-prompt.md says when).

launch CALL_FILE
    Waits for the lock, so a burst of calls is checked one at a time. Skips a
    call whose command shape (`shape_key`) the ledger already holds, unless its
    last entry is a launch older than STALE_LAUNCH_SECONDS or a failed launch,
    and a call from an investigation session. Otherwise writes a brief, and
    the call as a JSON file, under `<repo>/.tmp/safe-compounds-investigations/`,
    starts a Sonnet session on the brief through session-mgr's spawn-session.py,
    and records the launch and the new session's id in the ledger. Removes
    CALL_FILE either way.
    The lock holds the launcher's pid and is refreshed before the launch, so
    only a launcher that has stopped is treated as stale.

record --shape S --verdict V --reason R [--branch B] [--question Q]
    Appends an investigation's verdict to the ledger. V is one of VERDICTS.

trace CALL_FILE
    Runs one call (a JSON file holding tool_name, tool_input, and cwd) through
    this checkout's hook.py and prints its decision with the hook's debug log
    for that call, so a session sees which check refused it, and whether the
    code it is on already allows it. The replay's AI verdicts go to a throwaway
    journal, so a trace proposes no rules.

The ledger (prompts.ledger_path) holds one JSON line per launch or verdict. The
call files and the briefs hold the full calls, private paths included, so they
stay on this machine: the call files in ~/.claude and the briefs in the repo's
gitignored `.tmp/`.
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time

PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PLUGIN_DIR)

from safe_compounds import config, session_mgr  # noqa: E402
from safe_compounds.log import log_debug  # noqa: E402
from safe_compounds.prompts import calls_dir, ledger_path, read_lines  # noqa: E402

LOCK_FILE = os.path.expanduser('~/.claude/safe-compounds-explain.lock')
STALE_LOCK_SECONDS = 900
LOCK_WAIT_SECONDS = 240
STALE_CALL_SECONDS = LOCK_WAIT_SECONDS + STALE_LOCK_SECONDS
STALE_LAUNCH_SECONDS = 6 * 3600
VERDICTS = ('allow-rule', 'block-rule', 'stays-prompt', 'timing', 'fixed-on-main')
BRIEF_DIR = os.path.join('.tmp', 'safe-compounds-investigations')
WRAPPERS = {'sudo', 'env', 'nohup', 'time', 'command', 'exec', 'timeout'}


def append(path, entry):
    with open(path, 'a', encoding='utf-8') as f:
        f.write(json.dumps(entry) + '\n')


# ------------------------------------------------------------------ shapes ---
def _words(text):
    try:
        return shlex.split(text, posix=True)
    except ValueError:
        return text.split()


HTTP_METHODS = {'GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS'}
DATA_FLAGS = ('-d', '--data', '-F', '--form', '--json')
# Short options that take a separate value, for the wrappers and the global options shape_key skips.
VALUE_OPTIONS = {'-C', '-c', '-u', '-g', '-s', '-k', '-R', '-X', '--request', '--method', '-d', '-H', '-F'}


def _method(words):
    """The HTTP method a command names: -X / --method / --request, a bare method
    word (httpie), or POST implied by a data flag."""
    for i, word in enumerate(words):
        m = re.match(r'^(?:-X|--method=?|--request=?)(.*)$', word)
        if m:
            value = m.group(1) or (words[i + 1] if i + 1 < len(words) else '')
            return value.upper()
        if word.upper() in HTTP_METHODS and word.isupper():
            return word
    return 'POST' if any(w.startswith(DATA_FLAGS) for w in words) else None


def _skip_options(words, i):
    """The index of the first word from `i` that is not an option, nor the value
    of an option in VALUE_OPTIONS written apart from it (`-C repo`, `-u root`)."""
    while i < len(words) and words[i].startswith('-'):
        i += 2 if words[i] in VALUE_OPTIONS else 1
    return i


def shape_key(entry):
    """The command shape a call belongs to: program, subcommand, and HTTP method
    for a Bash segment (`glab api POST`, `git log` for `git -C repo log`), past
    any leading NAME=value words and wrappers such as `sudo -u root` or
    `timeout 5`; the tool and folder for Write/Edit; the tool name, with a
    Workflow's name or an ExitWorktree action, for any other tool."""
    tool = entry.get('tool', '')
    tool_input = entry.get('input') or {}
    if tool == 'Bash':
        words = _words(entry.get('segment') or tool_input.get('command', ''))
        i = 0
        while i < len(words) and (re.match(r'^[A-Za-z_]\w*=', words[i]) or words[i] in WRAPPERS
                                  or re.match(r'^\d+[smhd]?$', words[i])):
            i = _skip_options(words, i + 1) if words[i] in WRAPPERS else i + 1
        if i >= len(words):
            return 'Bash'
        program = re.sub(r'\.(exe|cmd|bat)$', '', os.path.basename(words[i].replace('\\', '/')).lower())
        parts = [program]
        sub = _skip_options(words, i + 1)
        if sub < len(words) and re.match(r'^[A-Za-z][\w:.-]*$', words[sub]):
            parts.append(words[sub])
        method = _method(words[i + 1:])
        if method:
            parts.append(method)
        return ' '.join(parts)
    if tool in ('Write', 'Edit'):
        folder = os.path.dirname(tool_input.get('file_path', '').replace('\\', '/')).lower()
        return f'{tool} {folder}'
    detail = {'Workflow': 'name', 'ExitWorktree': 'action'}.get(tool)
    detail = tool_input.get(detail) if detail else None
    return f'{tool} {detail}' if isinstance(detail, str) else tool


def slug(shape):
    """A local file name for a shape: readable words plus a short hash, so two shapes never share one."""
    words = re.sub(r'[^a-z0-9]+', '-', shape.lower()).strip('-')[:48] or 'call'
    return f'{words}-{branch_id(shape)[:6]}'


def branch_id(shape):
    """The lesson branch's name part: a hash alone, since the branch is pushed to a
    public repo and a shape can hold a private folder or tool name."""
    return hashlib.sha1(shape.encode('utf-8')).hexdigest()[:10]


def is_settled(shape, ledger, now):
    """True when the ledger has a verdict for the shape, or a launch still in flight.
    A `timing` verdict describes one call, so it settles nothing."""
    entries = [e for e in ledger if e.get('shape') == shape]
    if not entries:
        return False
    last = entries[-1]
    if last.get('status') == 'launched':
        return now - last.get('time', 0) < STALE_LAUNCH_SECONDS
    return last.get('status') not in ('launch-failed', 'timing')


# ------------------------------------------------------------------ launch ---
def _local_time(ts):
    when = datetime.datetime.fromtimestamp(ts).astimezone()
    return when.strftime('%b %d, %I:%M %p ') + (when.tzname() or 'local')


def write_brief(repo, shape, call):
    folder = os.path.join(repo, BRIEF_DIR)
    os.makedirs(folder, exist_ok=True)
    name = slug(shape)
    call_file = os.path.join(folder, f'{name}.call.json')
    tool_input = call.get('input') or {}
    with open(call_file, 'w', encoding='utf-8') as f:
        json.dump({'tool_name': call.get('tool'), 'cwd': call.get('cwd'), 'tool_input': tool_input}, f, indent=2)
    judge = call.get('judge')
    verdict = f"{judge['verdict']} - {judge.get('reason') or 'no reason recorded'}" if judge else 'not asked'
    lines = [
        f'# Why the safe-compounds hook prompted: `{shape}`',
        '',
        'Follow `plugins/safe-compounds/investigate-prompt.md` in this repo for the call below.',
        f'Shape (pass it exactly to `explain.py record --shape`): `{shape}`',
        f'Branch: `safe-compounds-lesson/{branch_id(shape)}`',
        '',
        f'## Call: {_local_time(call.get("time", 0))} - {call.get("tool")}',
        f'- Call file (for `explain.py trace`): `{call_file}`'
        + (' (input cut short, so a trace replays only its start)' if tool_input.get('truncated') else ''),
        f'- Working directory: `{call.get("cwd")}`',
        f'- Why the hook deferred: {call.get("reason") or "not recorded"}',
        f'- AI judge on the refused segment: {verdict}',
    ]
    brief = os.path.join(folder, f'{name}.md')
    with open(brief, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    return brief


def spawn(repo, shape, brief):
    """Start the session; return its full session id, or None when the launch failed."""
    script = session_mgr.script_path('spawn-session.py')
    if script is None:
        log_debug('explain: session-mgr is missing, so no investigation started')
        return None
    env = {k: v for k, v in os.environ.items() if k != 'CLAUDE_CODE_SESSION_ID'}
    result = subprocess.run(
        [sys.executable, script, '--title', f'safe-compounds: why `{shape}` prompted'[:80],
         '--cwd', repo, '--prompt-file', brief, '--model', 'sonnet', '--keep-open'],
        env=env, capture_output=True, text=True, timeout=180)
    if result.returncode != 0:
        log_debug(f'explain: launch failed for {shape}: {(result.stderr or result.stdout)[-300:]}')
        return None
    try:
        with open(f'{brief}.session', encoding='utf-8') as f:
            return f.read().strip()
    except OSError:
        return ''


def take_lock():
    try:
        if time.time() - os.path.getmtime(LOCK_FILE) > STALE_LOCK_SECONDS:
            # Renaming is atomic, so only one waiting launcher clears a stale lock.
            aside = f'{LOCK_FILE}.stale-{os.getpid()}'
            os.replace(LOCK_FILE, aside)
            os.remove(aside)
    except OSError:
        pass
    try:
        fd = os.open(LOCK_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except OSError:
        return False
    os.write(fd, str(os.getpid()).encode())
    os.close(fd)
    return True


def release_lock():
    try:
        with open(LOCK_FILE, encoding='utf-8') as f:
            mine = f.read().strip() == str(os.getpid())
        if mine:
            os.remove(LOCK_FILE)
    except OSError:
        pass


def wait_for_lock():
    """Take the lock, polling for up to LOCK_WAIT_SECONDS while another launcher holds it."""
    deadline = time.time() + LOCK_WAIT_SECONDS
    while not take_lock():
        if time.time() > deadline:
            return False
        time.sleep(0.5)
    return True


def launch_shape(repo, shape, call):
    try:
        os.utime(LOCK_FILE)
        session = spawn(repo, shape, write_brief(repo, shape, call))
    except Exception as e:
        log_debug(f'explain: launch failed for {shape}: {type(e).__name__}: {e}')
        session = None
    entry = {'time': int(time.time()), 'shape': shape,
             'status': 'launch-failed' if session is None else 'launched'}
    if session:
        entry['session_id'] = session
    append(ledger_path(), entry)


def launch(call_file):
    """Start an investigation for the call in `call_file`, unless its shape is
    settled or the call came from an investigation, then remove the file, even
    after a failure. The lock makes the ledger check and the launch one step, so
    two calls of one shape never start two sessions. Also removes call files an
    earlier launcher left behind when it was killed."""
    try:
        for name in os.listdir(calls_dir()):
            old = os.path.join(calls_dir(), name)
            if time.time() - os.path.getmtime(old) > STALE_CALL_SECONDS:
                os.remove(old)
    except OSError:
        pass
    try:
        repo = config.get_config().get('auto_explain_repo')
        entry = read_lines(call_file)[0]
        if not repo or not wait_for_lock():
            return
        try:
            ledger = read_lines(ledger_path())
            shape = shape_key(entry)
            if (entry.get('session_id') not in {e.get('session_id') for e in ledger if e.get('session_id')}
                    and not is_settled(shape, ledger, time.time())):
                launch_shape(os.path.abspath(os.path.expanduser(repo)), shape, entry)
        finally:
            release_lock()
    except Exception as e:
        log_debug(f'explain: dropped a call after {type(e).__name__}: {e}')
    finally:
        os.remove(call_file)


# ------------------------------------------------------------ record/trace ---
def record(args):
    append(ledger_path(), {'time': int(time.time()), 'shape': args.shape, 'status': args.verdict,
                           'reason': args.reason, 'branch': args.branch or '',
                           'question': args.question or ''})
    print(f'Recorded {args.verdict} for {args.shape}.')


def trace(args):
    with open(args.call_file, encoding='utf-8') as f:
        call = json.load(f)
    scratch = tempfile.mkdtemp()
    log = os.path.join(scratch, 'hook.log')
    env = dict(os.environ, SAFE_COMPOUNDS_LOG=log, SAFE_COMPOUNDS_NO_LAUNCH='1',
               SAFE_COMPOUNDS_JOURNAL=os.path.join(scratch, 'journal.jsonl'),
               SAFE_COMPOUNDS_LEARNED_JSON=os.path.join(scratch, 'learned.json'),
               CLAUDE_CWD=call.get('cwd') or os.getcwd())
    result = subprocess.run([sys.executable, os.path.join(PLUGIN_DIR, 'hook.py')],
                            input=json.dumps(call), env=env, capture_output=True, text=True,
                            timeout=120)
    try:
        decision = json.loads(result.stdout)['hookSpecificOutput']
        print(f"Decision: {decision['permissionDecision']}")
        if decision.get('permissionDecisionReason'):
            print(f"Reason: {decision['permissionDecisionReason']}")
    except (ValueError, KeyError):
        print('Decision: prompt (the hook gave no verdict)')
    try:
        with open(log, encoding='utf-8') as f:
            print('Hook log:\n' + f.read())
    except OSError:
        print('Hook log: empty')


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest='command', required=True)
    launch_parser = sub.add_parser('launch')
    launch_parser.add_argument('call_file')
    rec = sub.add_parser('record')
    rec.add_argument('--shape', required=True)
    rec.add_argument('--verdict', required=True, choices=VERDICTS)
    rec.add_argument('--reason', required=True)
    rec.add_argument('--branch')
    rec.add_argument('--question')
    tr = sub.add_parser('trace')
    tr.add_argument('call_file')
    args = parser.parse_args()
    if args.command == 'launch':
        try:
            launch(args.call_file)
        except Exception as e:
            log_debug(f'explain: launch failed: {type(e).__name__}: {e}')
    elif args.command == 'record':
        record(args)
    else:
        trace(args)


if __name__ == '__main__':
    main()
