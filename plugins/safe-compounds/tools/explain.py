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
    new session's id in the ledger.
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

daily
    Runs once a day (a scheduled task, see install-daily). Runs sync_learned
    onto the day branch `safe-compounds-lessons/<date>` with no PR, then, in a
    fresh worktree on that branch, merges every origin lesson branch not on main
    (and the rolling `safe-compounds-learned` branch when it is unmerged), lists
    any that conflict, and pushes. Writes the lessons session's brief under
    `<repo>/.tmp/safe-compounds-daily/`, starts that session, and only then
    deletes the merged lesson branches from origin and appends a `daily` marker
    holding the session's id to the ledger, so a failed launch leaves the work
    to retry. The next run reports the ledger's verdicts and questions after the
    last marker. Starts nothing when there is no lesson branch, proposal,
    verdict, or question.

install-daily [--at HH:MM]
    Registers the Windows scheduled task SafeCompoundsDailyLessons that runs
    `daily` with pythonw, so no console window opens.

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
import shutil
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
DAILY_BRIEF_DIR = os.path.join('.tmp', 'safe-compounds-daily')
WORKTREE_DIR = os.path.join('.claude', 'worktrees', 'safe-compounds-daily')
LEARNED_BRANCH = 'safe-compounds-learned'
NO_BRANCH_VERDICTS = ('stays-prompt', 'timing', 'fixed-on-main')
TASK_NAME = 'SafeCompoundsDailyLessons'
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


def write_brief(repo, shape, calls):
    folder = os.path.join(repo, BRIEF_DIR)
    os.makedirs(folder, exist_ok=True)
    name = slug(shape)
    lines = [
        f'# Why the safe-compounds hook prompted: `{shape}`',
        '',
        'Follow `plugins/safe-compounds/investigate-prompt.md` in this repo for the calls below.',
        f'Shape (pass it exactly to `explain.py record --shape`): `{shape}`',
        f'Branch: `safe-compounds-lesson/{branch_id(shape)}`',
        '',
        f'## Calls ({len(calls)})',
    ]
    for i, call in enumerate(calls, 1):
        call_file = os.path.join(folder, f'{name}.call{i}.json')
        tool_input = call.get('input') or {}
        with open(call_file, 'w', encoding='utf-8') as f:
            json.dump({'tool_name': call.get('tool'), 'cwd': call.get('cwd'),
                       'tool_input': tool_input}, f, indent=2)
        judge = call.get('judge')
        verdict = f"{judge['verdict']} - {judge.get('reason') or 'no reason recorded'}" if judge else 'not asked'
        lines += [
            '',
            f'### {i}. {_local_time(call.get("time", 0))} - {call.get("tool")}',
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
    return start_session(repo, f'safe-compounds: why `{shape}` prompted'[:80], brief)


def start_session(repo, title, brief):
    """Start a Sonnet session in `repo` on the brief; return its full session id
    (empty when it can't be read), or None when the launch failed."""
    script = session_mgr.script_path('spawn-session.py')
    if script is None:
        log_debug(f'explain: session-mgr is missing, so no session started for {title}')
        return None
    env = {k: v for k, v in os.environ.items() if k != 'CLAUDE_CODE_SESSION_ID'}
    result = subprocess.run(
        [sys.executable, script, '--title', title,
         '--cwd', repo, '--prompt-file', brief, '--model', 'sonnet', '--keep-open'],
        env=env, capture_output=True, text=True, timeout=180)
    if result.returncode != 0:
        log_debug(f'explain: launch failed for {title}: {(result.stderr or result.stdout)[-300:]}')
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
    """A claimed queue file to work on: a leftover claim older than a live lock
    could leave first, else the queue, renamed."""
    leftover = sorted(p for p in glob.glob(f'{glob.escape(queue_path())}.claim-*')
                      if time.time() - os.path.getmtime(p) > STALE_LOCK_SECONDS)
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


def launch_claim(repo, claimed):
    """Launch the new shapes in one claimed file, then remove it, even after a failure."""
    try:
        ledger = read_lines(ledger_path())
        investigations = {e.get('session_id') for e in ledger if e.get('session_id')}
        by_shape = {}
        for entry in read_lines(claimed):
            if entry.get('session_id') not in investigations:
                by_shape.setdefault(shape_key(entry), []).append(entry)
        now = time.time()
        for shape, calls in by_shape.items():
            if not is_settled(shape, ledger, now):
                launch_shape(repo, shape, calls)
    except Exception as e:
        log_debug(f'explain: dropped a claimed queue after {type(e).__name__}: {e}')
    finally:
        os.remove(claimed)


def launch():
    """Work the queue until it is empty, checking once more after releasing the
    lock, so a call queued while the lock was held isn't left waiting."""
    repo = config.get_config().get('auto_explain_repo')
    if not repo:
        return
    repo = os.path.abspath(os.path.expanduser(repo))
    while take_lock():
        try:
            while (claimed := claim_queue()) is not None:
                launch_claim(repo, claimed)
        finally:
            release_lock()
        if not os.path.exists(queue_path()):
            return


# ------------------------------------------------------------------- daily ---
def git(repo, *args):
    return subprocess.run(['git', '-C', repo, *args], capture_output=True, text=True,
                          encoding='utf-8', timeout=300)


def run_sync(day_branch):
    """Run sync_learned for the day branch, with no PR; return what it printed."""
    result = subprocess.run(
        [sys.executable, os.path.join(PLUGIN_DIR, 'tools', 'sync_learned.py'),
         '--branch', day_branch, '--no-pr'],
        capture_output=True, text=True, encoding='utf-8', timeout=600)
    return (result.stdout or '').strip()


def fresh_worktree(repo, day_branch):
    """Re-create the day's worktree on the day branch (from origin's copy when
    it exists, else from origin/main); return its path. Each day has its own
    path, so the lessons session still open on yesterday's keeps its folder."""
    path = os.path.join(repo, f'{WORKTREE_DIR}-{day_branch.rsplit("/", 1)[-1]}')
    git(repo, 'worktree', 'remove', '--force', path)
    shutil.rmtree(path, ignore_errors=True)
    git(repo, 'worktree', 'prune')
    start = f'origin/{day_branch}' if git(repo, 'rev-parse', '--verify', '--quiet',
                                          f'origin/{day_branch}').returncode == 0 else 'origin/main'
    added = git(repo, 'worktree', 'add', '-f', '-B', day_branch, path, start)
    if added.returncode != 0:
        raise RuntimeError(f'worktree add failed: {added.stderr.strip()}')
    return path


def unmerged_branches(repo):
    """The origin lesson branches not yet on main, and whether the rolling
    learned branch is one of the unmerged."""
    listed = git(repo, 'for-each-ref', '--format=%(refname:short)',
                 'refs/remotes/origin/safe-compounds-lesson').stdout.split()
    lessons = [b for b in listed if git(repo, 'merge-base', '--is-ancestor', b, 'origin/main').returncode != 0]
    learned = 'origin/' + LEARNED_BRANCH
    carried = (git(repo, 'rev-parse', '--verify', '--quiet', learned).returncode == 0
               and git(repo, 'merge-base', '--is-ancestor', learned, 'origin/main').returncode != 0)
    return sorted(lessons), carried


def merge_all(path, branches):
    """Merge each branch into the worktree's branch; return (merged, conflicting)."""
    merged, conflicting = [], []
    for branch in branches:
        result = git(path, 'merge', '--no-ff', '--no-edit', branch)
        if result.returncode == 0:
            merged.append(branch)
        else:
            git(path, 'merge', '--abort')
            conflicting.append(branch)
    return merged, conflicting


def since_last_marker(ledger):
    last = max((i for i, e in enumerate(ledger) if e.get('status') == 'daily'), default=-1)
    return ledger[last + 1:]


def write_daily_brief(repo, date, day_branch, path, merged, conflicting, carried, sync_output, new_entries):
    by_branch = {e['branch']: e for e in new_entries if e.get('branch')}
    lines = [
        f'# safe-compounds lessons from {date}',
        '',
        'Follow `plugins/safe-compounds/daily-lessons-prompt.md` in this repo.',
        '',
        f'Day branch: `{day_branch}` (pushed to origin)',
        f'Worktree: `{path}`',
        f'Rolling `safe-compounds-learned` branch (find its open PR with `gh pr list --head safe-compounds-learned`) carried onto the day branch: {"yes" if carried else "no"}',
        '',
        f'## Lessons merged ({len(merged)})',
    ]
    for branch in merged:
        name = branch.removeprefix('origin/')
        e = by_branch.get(name, {})
        lines.append(f'- `{name}`: {e.get("status", "no verdict recorded")} - {e.get("reason") or "no reason recorded"}')
    lines += ['', f'## Branches that conflict, for you to merge ({len(conflicting)})']
    lines += [f'- `{b.removeprefix("origin/")}`' for b in conflicting]
    lines += ['', '## Rule proposals from the judged commands', sync_output or 'Nothing new to propose.']
    lines += ['', '## Verdicts with no branch']
    shapes = [e for e in new_entries if e.get('status') in NO_BRANCH_VERDICTS]
    lines += [f'- `{e.get("shape")}`: {e["status"]} - {e.get("reason") or "no reason recorded"}' for e in shapes]
    lines += ['', '## Questions for Russell']
    asked = [e for e in new_entries if e.get('question')]
    lines += [f'- `{e.get("shape")}`: {e["question"]}' for e in asked]
    folder = os.path.join(repo, DAILY_BRIEF_DIR)
    os.makedirs(folder, exist_ok=True)
    brief = os.path.join(folder, f'{date}.md')
    with open(brief, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    return brief


def daily():
    """Gather the day's lessons onto one branch and start the session that opens its PR."""
    repo = config.get_config().get('auto_explain_repo')
    if not repo:
        return
    repo = os.path.abspath(os.path.expanduser(repo))
    date = datetime.date.today().isoformat()
    day_branch = f'safe-compounds-lessons/{date}'
    sync_output = run_sync(day_branch)
    fetched = git(repo, 'fetch', 'origin', '--prune')
    if fetched.returncode != 0:
        raise RuntimeError(f'fetch failed: {fetched.stderr.strip()}')
    ledger = read_lines(ledger_path())
    new_entries = since_last_marker(ledger)
    lessons, carried = unmerged_branches(repo)
    proposed = sync_output.startswith('Proposed:')
    verdicts = [e for e in new_entries if e.get('status') in NO_BRANCH_VERDICTS or e.get('question')]
    if not (lessons or carried or proposed or verdicts):
        return
    path = fresh_worktree(repo, day_branch)
    merged, conflicting = merge_all(path, lessons + (['origin/' + LEARNED_BRANCH] if carried else []))
    carried = 'origin/' + LEARNED_BRANCH in merged
    pushed = git(path, 'push', '-u', 'origin', day_branch)
    if pushed.returncode != 0:
        raise RuntimeError(f'push failed: {pushed.stderr.strip()}')
    brief = write_daily_brief(repo, date, day_branch, path, [b for b in merged if b in lessons],
                              conflicting, carried, sync_output, new_entries)
    session = start_session(repo, f'safe-compounds: lessons from {date}', brief)
    if session is None:
        return
    for branch in merged:
        if branch in lessons:
            git(repo, 'push', 'origin', '--delete', branch.removeprefix('origin/'))
    marker = {'status': 'daily', 'time': int(time.time()), 'branch': day_branch}
    if session:
        marker['session_id'] = session
    append(ledger_path(), marker)


def install_daily(at):
    """Register the Windows scheduled task that runs `daily`, with pythonw so no console window opens."""
    pythonw = os.path.join(os.path.dirname(sys.executable), 'pythonw.exe')
    if not os.path.exists(pythonw):
        pythonw = 'pythonw.exe'
    command = f'"{pythonw}" "{os.path.abspath(__file__)}" daily'
    result = subprocess.run(['schtasks', '/create', '/f', '/sc', 'daily', '/tn', TASK_NAME,
                             '/st', at, '/tr', command], capture_output=True, text=True)
    print((result.stdout or result.stderr).strip())
    return result.returncode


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
    sub.add_parser('daily')
    inst = sub.add_parser('install-daily')
    inst.add_argument('--at', default='18:00')
    args = parser.parse_args()
    if args.command == 'launch':
        try:
            launch()
        except Exception as e:
            log_debug(f'explain: launch failed: {type(e).__name__}: {e}')
    elif args.command == 'daily':
        try:
            daily()
        except Exception as e:
            log_debug(f'explain: daily failed: {type(e).__name__}: {e}')
    elif args.command == 'install-daily':
        sys.exit(install_daily(args.at))
    elif args.command == 'record':
        record(args)
    else:
        trace(args)


if __name__ == '__main__':
    main()
