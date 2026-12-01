"""Start an investigation for every call the hook handed to the user, and keep their verdicts.

The hook queues each deferred call (safe_compounds/prompts.py) and starts
`launch` in the background. The other subcommands are what an investigation
session runs (plugins/safe-compounds/investigate-prompt.md says when).

launch
    Takes the lock, then claims the queue by renaming it, so calls queued
    meanwhile wait for the next pass, and repeats until the queue is empty. A
    claim a crashed pass left behind is picked up too. Groups the claimed calls
    by command shape (`shape_key`): a burst of one command starts one session.
    Skips a shape the ledger already holds, unless its last entry is a launch
    older than STALE_LAUNCH_SECONDS or a failed launch. For each other shape it
    writes a brief, and each call as a JSON file, under
    `<repo>/.tmp/safe-compounds-investigations/`, starts a Sonnet session on the
    brief through session-mgr's spawn-session.py, and records the launch and the
    new session's id in the ledger. Every new shape gets its session at once.
    The lock holds the launcher's pid and is refreshed per shape, so only a
    launcher that has stopped is treated as stale.

record --shape S --verdict V --reason R [--branch B] [--question Q]
    Appends an investigation's verdict to the ledger. V is one of VERDICTS.

trace CALL_FILE
    Runs one call (a JSON file holding tool_name, tool_input, and cwd) through
    this checkout's hook.py and prints its decision with the hook's debug log
    for that call, so a session sees which check refused it, and whether the
    code it is on already allows it. The replay's AI verdicts go to a throwaway
    journal, so a trace proposes no rules.

The ledger (prompts.ledger_path) holds one JSON line per launch or verdict. The
queue and the briefs hold the full calls, private paths included, so they stay
on this machine: the queue in ~/.claude and the briefs in the repo's gitignored
`.tmp/`.
"""
import argparse
import datetime
import glob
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
from safe_compounds.prompts import ledger_path, queue_path, read_lines  # noqa: E402

LOCK_FILE = os.path.expanduser('~/.claude/safe-compounds-explain.lock')
STALE_LOCK_SECONDS = 900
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


def _method(words):
    for i, word in enumerate(words):
        m = re.match(r'^(?:-X|--method=?)(.*)$', word)
        if m:
            value = m.group(1) or (words[i + 1] if i + 1 < len(words) else '')
            return value.upper()
    return None


def shape_key(entry):
    """The command shape a call belongs to: program, subcommand, and HTTP method
    for a Bash segment (`glab api POST`), past any leading NAME=value words and
    wrappers such as `sudo` or `timeout 5`; the tool and folder for Write/Edit;
    the tool name for any other tool."""
    tool = entry.get('tool', '')
    tool_input = entry.get('input') or {}
    if tool == 'Bash':
        words = _words(entry.get('segment') or tool_input.get('command', ''))
        while words and (re.match(r'^[A-Za-z_]\w*=', words[0]) or words[0] in WRAPPERS
                         or re.match(r'^\d+[smhd]?$', words[0])):
            words = words[1:]
        if not words:
            return 'Bash'
        program = re.sub(r'\.(exe|cmd|bat)$', '', os.path.basename(words[0].replace('\\', '/')).lower())
        parts = [program]
        if len(words) > 1 and re.match(r'^[A-Za-z][\w:.-]*$', words[1]):
            parts.append(words[1])
        method = _method(words[1:])
        if method:
            parts.append(method)
        return ' '.join(parts)
    if tool in ('Write', 'Edit'):
        folder = os.path.dirname(str(tool_input.get('file_path', '')).replace('\\', '/')).lower()
        return f'{tool} {folder}'
    return tool


def slug(shape):
    """A file and branch name for a shape: readable words plus a short hash, so two shapes never share one."""
    words = re.sub(r'[^a-z0-9]+', '-', shape.lower()).strip('-')[:48] or 'call'
    return f"{words}-{hashlib.sha1(shape.encode('utf-8')).hexdigest()[:6]}"


def is_settled(shape, ledger, now):
    """True when the ledger has a verdict for the shape, or a launch still in flight."""
    entries = [e for e in ledger if e.get('shape') == shape]
    if not entries:
        return False
    last = entries[-1]
    if last.get('status') == 'launched':
        return now - last.get('time', 0) < STALE_LAUNCH_SECONDS
    return last.get('status') != 'launch-failed'


# ------------------------------------------------------------------ launch ---
def _local_time(ts):
    when = datetime.datetime.fromtimestamp(ts).astimezone()
    return when.strftime('%b %d, %I:%M %p ') + (when.tzname() or 'local')


def write_brief(repo, shape, calls):
    folder = os.path.join(repo, BRIEF_DIR)
    os.makedirs(folder, exist_ok=True)
    name = slug(shape)
    lines = [
        f'# Why the safe-compounds hook prompted: `{shape}`',
        '',
        'Follow `plugins/safe-compounds/investigate-prompt.md` in this repo for the calls below.',
        f'Shape (pass it exactly to `explain.py record --shape`): `{shape}`',
        f'Slug (for the branch name): `{name}`',
        '',
        f'## Calls ({len(calls)})',
    ]
    for i, call in enumerate(calls, 1):
        call_file = os.path.join(folder, f'{name}.call{i}.json')
        with open(call_file, 'w', encoding='utf-8') as f:
            json.dump({'tool_name': call.get('tool'), 'cwd': call.get('cwd'),
                       'tool_input': call.get('input') or {}}, f, indent=2)
        judge = call.get('judge')
        verdict = f"{judge['verdict']} - {judge.get('reason') or 'no reason recorded'}" if judge else 'not asked'
        lines += [
            '',
            f'### {i}. {_local_time(call.get("time", 0))} - {call.get("tool")}',
            f'- Call file (for `explain.py trace`): `{call_file}`',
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
            os.remove(LOCK_FILE)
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


def claim_queue():
    """A claimed queue file to work on: a leftover claim first, else the queue, renamed."""
    leftover = sorted(glob.glob(f'{glob.escape(queue_path())}.claim-*'))
    if leftover:
        return leftover[0]
    claimed = f'{queue_path()}.claim-{os.getpid()}'
    try:
        os.replace(queue_path(), claimed)
    except OSError:
        return None
    return claimed


def launch_shape(repo, shape, calls):
    try:
        os.utime(LOCK_FILE)
        session = spawn(repo, shape, write_brief(repo, shape, calls))
    except Exception as e:
        log_debug(f'explain: launch failed for {shape}: {type(e).__name__}: {e}')
        session = None
    entry = {'time': int(time.time()), 'shape': shape,
             'status': 'launch-failed' if session is None else 'launched'}
    if session:
        entry['session_id'] = session
    append(ledger_path(), entry)


def launch():
    repo = config.get_config().get('auto_explain_repo')
    if not repo or not take_lock():
        return
    repo = os.path.abspath(os.path.expanduser(repo))
    try:
        while True:
            claimed = claim_queue()
            if claimed is None:
                return
            by_shape = {}
            for entry in read_lines(claimed):
                by_shape.setdefault(shape_key(entry), []).append(entry)
            ledger = read_lines(ledger_path())
            now = time.time()
            for shape, calls in by_shape.items():
                if not is_settled(shape, ledger, now):
                    launch_shape(repo, shape, calls)
            os.remove(claimed)
    finally:
        release_lock()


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
    sub.add_parser('launch')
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
            launch()
        except Exception as e:
            log_debug(f'explain: launch failed: {type(e).__name__}: {e}')
    elif args.command == 'record':
        record(args)
    else:
        trace(args)


if __name__ == '__main__':
    main()
