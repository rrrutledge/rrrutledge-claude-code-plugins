"""Start an investigation for every call the hook handed to the user, and keep their verdicts.

The hook queues each deferred call (safe_compounds/prompts.py) and starts
`launch` in the background. The other subcommands are what an investigation
session runs (plugins/safe-compounds/investigate-prompt.md says when).

launch
    Takes the lock, then claims the queue by renaming it, so calls queued
    meanwhile wait for the next pass, and repeats until the queue is empty.
    Groups the claimed calls by command shape (`shape_key`): a burst of one
    command starts one session. Skips a shape the ledger already holds, unless
    its last entry is a launch older than STALE_LAUNCH_SECONDS or a failed
    launch. For each other shape it writes a brief, and each call's input as a
    JSON file, under `<repo>/.tmp/safe-compounds-investigations/`, starts a
    Sonnet session on the brief through session-mgr's spawn-session.py, and
    records the launch in the ledger. There is no cap: every new shape gets its
    session at once.

record --shape S --verdict V --reason R [--branch B] [--question Q]
    Appends an investigation's verdict to the ledger. V is one of VERDICTS.

trace CALL_FILE [--no-ai]
    Runs one call (a JSON file holding tool_name, tool_input, and cwd) through
    this checkout's hook.py and prints its decision with the hook's debug log
    for that call, so a session sees which check refused it, and whether the
    code it is on already allows it.

The ledger (~/.claude/safe-compounds-explained.jsonl, or SAFE_COMPOUNDS_LEDGER)
holds one JSON line per launch or verdict. The queue and the briefs hold the
full calls, private paths included, so they stay on this machine: the queue in
~/.claude and the briefs in the repo's gitignored `.tmp/`.
"""
import argparse
import datetime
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
from safe_compounds.prompts import queue_path  # noqa: E402

LEDGER_FILE = os.path.expanduser('~/.claude/safe-compounds-explained.jsonl')
LOCK_FILE = os.path.expanduser('~/.claude/safe-compounds-explain.lock')
STALE_LOCK_SECONDS = 600
STALE_LAUNCH_SECONDS = 6 * 3600
VERDICTS = ('allow-rule', 'block-rule', 'stays-prompt', 'timing', 'fixed-on-main')
BRIEF_DIR = os.path.join('.tmp', 'safe-compounds-investigations')
METHOD_FLAGS = ('-X', '--method')


def ledger_path():
    return os.environ.get('SAFE_COMPOUNDS_LEDGER', LEDGER_FILE)


def read_lines(path):
    try:
        with open(path, encoding='utf-8') as f:
            return [json.loads(line) for line in f if line.strip()]
    except OSError:
        return []


def append(path, entry):
    with open(path, 'a', encoding='utf-8') as f:
        f.write(json.dumps(entry) + '\n')


# ------------------------------------------------------------------ shapes ---
def _words(text):
    try:
        return shlex.split(text, posix=True)
    except ValueError:
        return text.split()


def shape_key(entry):
    """The command shape a call belongs to: program, subcommand, and HTTP method
    for a Bash segment (`glab api POST`); the tool and folder for Write/Edit;
    the tool name for any other tool."""
    tool = entry.get('tool', '')
    try:
        tool_input = json.loads(entry.get('input') or '{}')
    except ValueError:
        tool_input = {}
    if tool == 'Bash':
        words = _words(entry.get('segment') or tool_input.get('command', ''))
        if not words:
            return 'Bash'
        program = re.sub(r'\.(exe|cmd|bat)$', '', os.path.basename(words[0].replace('\\', '/')).lower())
        parts = [program]
        rest = words[1:]
        if rest and re.match(r'^[A-Za-z][\w:.-]*$', rest[0]):
            parts.append(rest[0])
        for i, word in enumerate(rest[:-1]):
            if word in METHOD_FLAGS:
                parts.append(rest[i + 1].upper())
                break
        return ' '.join(parts)
    if tool in ('Write', 'Edit'):
        folder = os.path.dirname(tool_input.get('file_path', '').replace('\\', '/')).lower()
        return f'{tool} {folder}'
    return tool


def slug(shape):
    return re.sub(r'[^a-z0-9]+', '-', shape.lower()).strip('-')[:60] or 'call'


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
def _central(ts):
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
                       'tool_input': json.loads(call.get('input') or '{}')}, f, indent=2)
        judge = call.get('judge')
        lines += [
            '',
            f'### {i}. {_central(call.get("time", 0))} - {call.get("tool")}',
            f'- Call file (for `explain.py trace`): `{call_file}`',
            f'- Working directory: `{call.get("cwd")}`',
            f'- Why the hook deferred: {call.get("reason") or "not recorded"}',
            f'- AI judge: {judge["verdict"] + " - " + judge.get("reason", "") if judge else "not asked"}',
        ]
    brief = os.path.join(folder, f'{name}.md')
    with open(brief, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    return brief


def spawn_session_path(repo):
    sibling = os.path.join(repo, 'plugins', 'session-mgr', 'skills', 'resume-sessions',
                           'scripts', 'spawn-session.py')
    return sibling if os.path.exists(sibling) else session_mgr.script_path('spawn-session.py')


def spawn(repo, shape, brief):
    script = spawn_session_path(repo)
    if script is None:
        log_debug('explain: session-mgr is missing, so no investigation started')
        return False
    env = {k: v for k, v in os.environ.items() if k != 'CLAUDE_CODE_SESSION_ID'}
    result = subprocess.run(
        [sys.executable, script, '--title', f'safe-compounds: why `{shape}` prompted'[:80],
         '--cwd', repo, '--prompt-file', brief, '--model', 'sonnet', '--keep-open'],
        env=env, capture_output=True, text=True, timeout=180)
    if result.returncode != 0:
        log_debug(f'explain: launch failed for {shape}: {(result.stderr or result.stdout)[-300:]}')
    return result.returncode == 0


def take_lock():
    try:
        if time.time() - os.path.getmtime(LOCK_FILE) > STALE_LOCK_SECONDS:
            os.remove(LOCK_FILE)
    except OSError:
        pass
    try:
        os.close(os.open(LOCK_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        return True
    except OSError:
        return False


def claim_queue():
    claimed = f'{queue_path()}.claim-{os.getpid()}'
    try:
        os.replace(queue_path(), claimed)
    except OSError:
        return None
    return claimed


def launch():
    repo = config.get_config().get('auto_explain_repo')
    if not repo or not take_lock():
        return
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
                if is_settled(shape, ledger, now):
                    continue
                ok = spawn(repo, shape, write_brief(repo, shape, calls))
                append(ledger_path(), {'time': int(time.time()), 'shape': shape,
                                       'status': 'launched' if ok else 'launch-failed'})
            os.remove(claimed)
    finally:
        os.remove(LOCK_FILE)


# ------------------------------------------------------------ record/trace ---
def record(args):
    append(ledger_path(), {'time': int(time.time()), 'shape': args.shape, 'status': args.verdict,
                           'reason': args.reason, 'branch': args.branch or '',
                           'question': args.question or ''})
    print(f'Recorded {args.verdict} for {args.shape}.')


def trace(args):
    with open(args.call_file, encoding='utf-8') as f:
        call = json.load(f)
    log = tempfile.NamedTemporaryFile(suffix='.log', delete=False)
    log.close()
    env = dict(os.environ, SAFE_COMPOUNDS_LOG=log.name, SAFE_COMPOUNDS_NO_LAUNCH='1',
               CLAUDE_CWD=call.get('cwd') or os.getcwd())
    if args.no_ai:
        env['SAFE_COMPOUNDS_DISABLE_AI'] = '1'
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
    with open(log.name, encoding='utf-8') as f:
        print('Hook log:\n' + f.read())
    os.remove(log.name)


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
    tr.add_argument('--no-ai', action='store_true')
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
