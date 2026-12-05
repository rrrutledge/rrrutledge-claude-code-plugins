"""Start an investigation for every call the hook handed to the user, and keep their verdicts.

The hook writes each deferred call to a file of its own
(safe_compounds/prompts.py) and starts `launch` on it in the background. The
other subcommands are what an investigation session runs
(plugins/safe-compounds/investigate-prompt.md says when).

launch CALL_FILE
    Writes a brief, and the call as a JSON file, under
    `<repo>/.tmp/safe-compounds-investigations/`, starts a Sonnet session on
    the brief through session-mgr's spawn-session.py, and records the launch,
    its lesson branch, and the new session's id in the ledger. The brief lists
    the earlier launches and verdicts on the call's command shape
    (`shape_key`), and which of their lesson branches origin still holds or are
    waiting lessons (see `daily`). Removes CALL_FILE either way.

record --shape S --verdict V --reason R [--branch B] [--question Q]
    Appends an investigation's verdict to the ledger. V is one of VERDICTS.

trace CALL_FILE
    Runs one call (a JSON file holding tool_name, tool_input, and cwd) through
    this checkout's hook.py and prints its decision with the hook's debug log
    for that call, so a session sees which check refused it, and whether the
    code it is on already allows it. The replay's AI verdicts go to a throwaway
    journal, so a trace proposes no rules.

daily
    Runs once a day, from a scheduled task the machine's owner registers. Runs sync_learned
    onto the fixed branch `safe-compounds-lessons` with no PR (sync_learned starts
    it again from main once its PR has merged), then, in a fresh worktree on
    that branch, merges every origin lesson branch not on main, every waiting
    lesson (below), and the rolling `safe-compounds-learned` branch when it is
    unmerged, lists any that conflict, and pushes. Each conflicting lesson
    branch is kept as a waiting lesson: a local ref
    `refs/safe-compounds-pending/<branch name>/<commit>`. Writes the lessons
    session's brief under `<repo>/.tmp/safe-compounds-daily/`, starts that
    session, and only then deletes every collected lesson branch from origin,
    conflicting ones included (one that gained a commit meanwhile stays for the
    next run), and appends a `daily` marker holding the session's id to the
    ledger, so a failed launch leaves the work to retry. A waiting lesson's ref
    is removed by a later run once its commit is on main or in the head of one
    of the lessons branch's PRs, which still holds it after a squash merge;
    until then each run collects it again, even when the lessons branch already
    holds it, since a failed launch leaves it there with nobody reviewing it. The next run
    reports the ledger's verdicts and questions after the last marker. Starts
    nothing when there is no lesson branch, waiting lesson, proposal, verdict,
    or question.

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
import secrets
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
from safe_compounds.prompts import calls_dir, ledger_path, read_lines  # noqa: E402

STALE_CALL_SECONDS = 3600
HISTORY_LINES = 15
LESSON_PREFIX = 'safe-compounds-lesson/'
VERDICTS = ('allow-rule', 'block-rule', 'stays-prompt', 'timing', 'fixed-on-main')
BRIEF_DIR = os.path.join('.tmp', 'safe-compounds-investigations')
DAILY_BRIEF_DIR = os.path.join('.tmp', 'safe-compounds-daily')
WORKTREE_DIR = os.path.join('.claude', 'worktrees', 'safe-compounds-daily')
LESSONS_BRANCH = 'safe-compounds-lessons'
LEARNED_BRANCH = 'safe-compounds-learned'
# Local refs holding the collected lessons that no lessons PR or main holds yet.
PENDING_REFS = 'refs/safe-compounds-pending/'
NO_BRANCH_VERDICTS = ('stays-prompt', 'timing', 'fixed-on-main')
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


HTTP_CLIENTS = {'curl', 'wget', 'http', 'https', 'xh', 'httpie', 'glab', 'gh'}
HTTP_METHODS = {'GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS'}
DATA_FLAGS = ('-d', '--data', '-F', '--form', '--json')
# Options that take a separate value, for the wrappers and the global options shape_key skips.
VALUE_OPTIONS = {'-C', '-c', '-u', '-g', '-s', '-k', '-R', '-X', '--request', '--method', '-d', '-H', '-F'}


def _method(words):
    """The HTTP method a command names: -X / --method / --request, a bare method
    word (httpie), or POST implied by a data flag, up to a `--`."""
    words = _before_separator(words)
    for i, word in enumerate(words):
        m = re.match(r'^(?:-X|--method=?|--request=?)(.*)$', word)
        if m:
            value = m.group(1) or (words[i + 1] if i + 1 < len(words) else '')
            return value.upper()
        if word.upper() in HTTP_METHODS and word.isupper():
            return word
    return 'POST' if any(w.startswith(DATA_FLAGS) for w in words) else None


def _skip_options(words, i, value_options=VALUE_OPTIONS):
    """The index of the first word from `i` that is not an option, nor the value
    of an option in `value_options` written apart from it (`-C repo`, `-u root`)."""
    while i < len(words) and words[i].startswith('-'):
        i += 2 if words[i] in value_options else 1
    return i


INTERPRETERS = {'python', 'python3', 'py', 'pythonw', 'node', 'deno', 'bun', 'tsx', 'ts-node',
                'bash', 'sh', 'pwsh', 'powershell', 'ruby', 'perl'}
# An interpreter's own options that take a separate value, skipped to reach the script.
INTERPRETER_VALUE_OPTIONS = {'-X', '-W', '-r', '--require', '--import', '--loader'}
SCRIPT_NAME = re.compile(r'^[\w.-]+\.(py|pyw|js|mjs|cjs|ts|sh|ps1|rb|pl)$', re.IGNORECASE)
# Letters whose short option `_option_names` treats as taking a value (`-m msg`, `-pSECRET`, `-XPOST`),
# for any program. VALUE_OPTIONS finds the subcommand, so it lists only the options safe to step
# over there; this list is wider, since dropping a word wrongly here costs only a coarser shape.
VALUE_LETTERS = set('CcugXdDHFmpeoWtPk')


def _before_separator(words):
    return words[:words.index('--')] if '--' in words else words


def _option_names(words):
    """The sorted option names in `words`, up to a `--`, with no values. A long
    option keeps its name alone (`--name` for `--name=value`). A single-dash word
    gives one name per letter, so `-la`, `-al` and `-l -a` match and `-dfx`
    shows its `-f` and `-x`. The exception is an attached value, read as one when
    the first letter is in VALUE_LETTERS and anything after it is not a
    lowercase letter (`-pHunter2`, `-XPOST`, `-C/path`, `-Dkey=v`): that word
    keeps its first letter alone, so no private value reaches a shape. A bare
    VALUE_LETTERS option skips the next word, its value, unless that word is an
    option itself (`git push -u --force` keeps `--force`).
    A lowercase value attached to a letter (`-uroot`) still gives its letters,
    which shows the value's letter set and nothing else."""
    names = set()
    i = 0
    while i < len(words) and words[i] != '--':
        word = words[i]
        i += 1
        long_name = re.match(r'^--[A-Za-z][\w-]*', word)
        short = re.match(r'^-([A-Za-z])(.*)$', word)
        if long_name:
            names.add(long_name.group(0))
        elif short and short.group(1) in VALUE_LETTERS and re.search(r'[^a-z]', short.group(2)):
            names.add(word[:2])
        elif short:
            names.update(f'-{letter}' for letter in re.match(r'^-([A-Za-z]+)', word).group(1))
            if (word[1:] in VALUE_LETTERS and i < len(words)
                    and not words[i].startswith('-')):
                i += 1
    return sorted(names)


def shape_key(entry):
    """The command shape a call belongs to. For a Bash segment: the program, its
    subcommand, or for an interpreter the file name of the script it runs
    (`python x.py` for `python .tmp/x.py`), the HTTP method for an HTTP client (HTTP_CLIENTS), then every option
    name (`_option_names`), without values
    (`git log --oneline` for `git -C repo log --oneline`), past any leading
    NAME=value words and wrappers such as `sudo -u root` or `timeout 5`. A new
    option makes a new shape, so a brief lists only the verdicts on the exact
    form its investigation sees.
    The shape reaches the public lessons PR (through the daily brief) and the
    lesson branch's hash, so it carries option names and a script's file name,
    and leaves out folders and option values.
    For Write/Edit: the tool and folder. Any other tool: its name, with a
    Workflow's name or an ExitWorktree action."""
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
        interpreter = program in INTERPRETERS
        sub = _skip_options(words, i + 1, INTERPRETER_VALUE_OPTIONS if interpreter else VALUE_OPTIONS)
        if sub < len(words):
            script = os.path.basename(words[sub].replace('\\', '/'))
            if re.match(r'^[A-Za-z][\w:.-]*$', words[sub]):
                parts.append(words[sub])
            elif interpreter and SCRIPT_NAME.match(script):
                parts.append(script)
        method = _method(words[i + 1:]) if program in HTTP_CLIENTS else None
        if method:
            parts.append(method)
        return ' '.join(parts + _option_names(words[i + 1:]))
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


# ------------------------------------------------------------------ launch ---
def _local_time(ts):
    when = datetime.datetime.fromtimestamp(ts).astimezone()
    return when.strftime('%b %d, %I:%M %p ') + (when.tzname() or 'local')


def lesson_branch(shape, launch_id):
    """The launch's own lesson branch, so two investigations of one shape never share one."""
    return f'{LESSON_PREFIX}{branch_id(shape)}-{launch_id}'


def branches_on_origin(repo, shape):
    """The shape's lesson branches origin still holds, or None when origin can't be read."""
    try:
        listed = git(repo, 'ls-remote', '--heads', 'origin', f'{LESSON_PREFIX}{branch_id(shape)}*', timeout=30)
    except Exception:
        return None
    if listed.returncode != 0:
        return None
    return {line.split('refs/heads/', 1)[1] for line in listed.stdout.splitlines() if 'refs/heads/' in line}


def history_lines(repo, shape, history):
    """The brief's account of the shape's last HISTORY_LINES launches and
    verdicts, with whether each verdict's lesson branch is still on origin (not
    yet collected) or is a waiting lesson. A launch's planned branch shows only
    while origin or a waiting lesson holds it, since an investigation pushes one
    only for a rule."""
    if not history:
        return ['This is the first prompt of this shape.']
    on_origin = branches_on_origin(repo, shape)
    waiting = {lesson_name(ref): ref for ref in pending_lessons(repo)}
    lines = ['Earlier launches and verdicts, oldest first:', '']
    if len(history) > HISTORY_LINES:
        lines.append(f'- {len(history) - HISTORY_LINES} older entries left out')
    for e in history[-HISTORY_LINES:]:
        when = _local_time(e['time']) if e.get('time') else 'At an unrecorded time'
        branch = e.get('branch') or ''
        if e.get('status') == 'launched':
            line = f'- {when}: investigation launched (session `{e.get("session_id") or "unknown"}`)'
            branch = branch if branch in (on_origin or ()) or branch in waiting else ''
        else:
            line = f'- {when}: verdict `{e.get("status")}` - {e.get("reason") or "no reason recorded"}'
        if branch:
            where = ('still on origin, not yet gathered by the daily job' if branch in (on_origin or ()) else
                     f'collected, waiting at `{waiting[branch]}` for a lessons PR' if branch in waiting else
                     'origin unread' if on_origin is None else
                     'gone from origin: gathered into the `safe-compounds-lessons` PR, or merged')
            line += f'; branch `{branch}` ({where})'
        if e.get('question'):
            line += f'; open question: {e["question"]}'
        lines.append(line)
    return lines


def write_brief(repo, shape, call, launch_id, history):
    """Write the call file and the brief, both named for this launch."""
    folder = os.path.join(repo, BRIEF_DIR)
    os.makedirs(folder, exist_ok=True)
    name = f'{slug(shape)}-{launch_id}'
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
        f'Branch: `{lesson_branch(shape, launch_id)}`',
        '',
        f'## Call: {_local_time(call.get("time", 0))} - {call.get("tool")}',
        f'- Call file (for `explain.py trace`): `{call_file}`'
        + (' (input cut short, so a trace replays only its start)' if tool_input.get('truncated') else ''),
        f'- Working directory: `{call.get("cwd")}`',
        f'- Why the hook deferred: {call.get("reason") or "not recorded"}',
        f'- AI judge on the refused segment: {verdict}',
        '',
        '## Earlier investigations of this shape',
        *history_lines(repo, shape, history),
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
    # Without the prompting session's id, spawn-session's duplicate check lists that session as a live
    # peer rather than as the parent that handed the work over.
    env = {k: v for k, v in os.environ.items() if k != 'CLAUDE_CODE_SESSION_ID'}
    result = subprocess.run(
        [sys.executable, script, '--title', title,
         '--cwd', repo, '--prompt-file', brief, '--model', 'sonnet', '--keep-open'],
        env=env, capture_output=True, text=True, timeout=300)
    if result.returncode != 0:
        log_debug(f'explain: launch failed for {title}: {(result.stderr or result.stdout)[-300:]}')
        return None
    try:
        with open(f'{brief}.session', encoding='utf-8') as f:
            return f.read().strip()
    except OSError:
        return ''


def launch_shape(repo, shape, call, history):
    launch_id = secrets.token_hex(3)
    try:
        session = spawn(repo, shape, write_brief(repo, shape, call, launch_id, history))
    except Exception as e:
        log_debug(f'explain: launch failed for {shape}: {type(e).__name__}: {e}')
        session = None
    entry = {'time': int(time.time()), 'shape': shape,
             'status': 'launch-failed' if session is None else 'launched',
             'branch': lesson_branch(shape, launch_id)}
    if session:
        entry['session_id'] = session
    append(ledger_path(), entry)


def launch(call_file):
    """Start an investigation for the call in `call_file`, then remove the file,
    even after a failure. Every prompt starts one, whatever verdicts or running
    investigations its shape already has: a repeat prompt means the earlier
    outcome did not stop it, so the brief lists them for the new session.
    Each launch gets its own brief and lesson branch, so investigations of one
    shape never write over each other.
    A repeat that arrives while an investigation of its shape is still live is
    settled by session-mgr's duplicate check (duplicate-sessions.md), which
    lists the session whose call prompted as a live peer. Also removes call files an earlier launcher left
    behind when it was killed."""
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
        if not repo:
            return
        shape = shape_key(entry)
        history = [e for e in read_lines(ledger_path())
                   if e.get('shape') == shape and e.get('status') != 'launch-failed']
        launch_shape(os.path.abspath(os.path.expanduser(repo)), shape, entry, history)
    except Exception as e:
        log_debug(f'explain: dropped a call after {type(e).__name__}: {e}')
    finally:
        os.remove(call_file)


# ------------------------------------------------------------------- daily ---
def git(repo, *args, timeout=300):
    """Run git with no credential prompt, since nobody watches the background launcher or the daily job."""
    return subprocess.run(['git', '-C', repo, *args], capture_output=True, text=True, encoding='utf-8',
                          env=dict(os.environ, GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='never'),
                          timeout=timeout)


def run_sync(branch):
    """Run sync_learned for the lessons branch, with no PR; return what it printed."""
    result = subprocess.run(
        [sys.executable, os.path.join(PLUGIN_DIR, 'tools', 'sync_learned.py'),
         '--branch', branch, '--no-pr'],
        capture_output=True, text=True, encoding='utf-8', timeout=600)
    return (result.stdout or '').strip()


def fresh_worktree(repo, branch, date):
    """Re-create the day's worktree on the lessons branch (from origin's copy when
    it exists, else from origin/main); return its path. Each day has its own
    path, so the lessons session still open on yesterday's keeps its folder."""
    path = os.path.join(repo, f'{WORKTREE_DIR}-{date}')
    git(repo, 'worktree', 'remove', '--force', path)
    shutil.rmtree(path, ignore_errors=True)
    git(repo, 'worktree', 'prune')
    start = f'origin/{branch}' if git(repo, 'rev-parse', '--verify', '--quiet',
                                      f'origin/{branch}').returncode == 0 else 'origin/main'
    added = git(repo, 'worktree', 'add', '-f', '--detach', path, start)
    if added.returncode != 0:
        raise RuntimeError(f'worktree add failed: {added.stderr.strip()}')
    return path


def refs_under(repo, prefix, name_format='refname'):
    """{ref name: commit} for the refs under `prefix`."""
    listed = git(repo, 'for-each-ref', f'--format=%({name_format}) %(objectname)', prefix).stdout
    return dict(line.split() for line in listed.splitlines())


def unmerged_branches(repo):
    """{branch: commit} for the origin lesson branches not yet on main, and
    whether the rolling learned branch is one of the unmerged."""
    listed = refs_under(repo, 'refs/remotes/origin/safe-compounds-lesson', 'refname:short')
    lessons = {b: commit for b, commit in listed.items()
               if git(repo, 'merge-base', '--is-ancestor', b, 'origin/main').returncode != 0}
    learned = 'origin/' + LEARNED_BRANCH
    carried = (git(repo, 'rev-parse', '--verify', '--quiet', learned).returncode == 0
               and git(repo, 'merge-base', '--is-ancestor', learned, 'origin/main').returncode != 0)
    return lessons, carried


def pending_lessons(repo):
    """{ref: commit} for the waiting lessons; empty when git can't be run."""
    try:
        return refs_under(repo, PENDING_REFS.rstrip('/'))
    except (OSError, subprocess.SubprocessError):
        return {}


def lesson_name(ref):
    """The lesson branch name behind an origin ref or a waiting lesson's ref."""
    if ref.startswith(PENDING_REFS):
        return LESSON_PREFIX + ref.removeprefix(PENDING_REFS).split('/')[0]
    return ref.removeprefix('origin/')


def keep_pending(repo, ref, commit):
    """Hold a lesson branch's commit in a local ref of its own; return the ref."""
    kept = f'{PENDING_REFS}{ref.rsplit("/", 1)[1]}/{commit[:12]}'
    result = git(repo, 'update-ref', kept, commit)
    if result.returncode != 0:
        raise RuntimeError(f'keeping {ref} failed: {result.stderr.strip()}')
    return kept


def lessons_pr_heads(repo):
    """The head commits of the lessons branch's PRs, fetched when missing here;
    empty when gh can't list them, so a lesson held only by a PR head waits
    another run."""
    try:
        result = subprocess.run(['gh', 'pr', 'list', '--head', LESSONS_BRANCH, '--state', 'all', '--limit', '30',
                                 '--json', 'number,headRefOid'],
                                cwd=repo, capture_output=True, text=True, encoding='utf-8', timeout=120)
        if result.returncode != 0:
            log_debug(f'explain: lessons PRs unlisted: {result.stderr.strip()[-300:]}')
            return []
        prs = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        log_debug(f'explain: lessons PRs unlisted: {type(e).__name__}: {e}')
        return []
    for pr in prs:
        if git(repo, 'cat-file', '-e', pr['headRefOid']).returncode != 0:
            fetched = git(repo, 'fetch', 'origin', f'refs/pull/{pr["number"]}/head')
            if fetched.returncode != 0:
                log_debug(f'explain: head of PR {pr["number"]} unfetched: {fetched.stderr.strip()[-300:]}')
    return [pr['headRefOid'] for pr in prs]


def settle_pending(repo):
    """Remove the ref of each waiting lesson that has reached main or one of the
    lessons branch's PRs; return {ref: commit} for the rest."""
    pending = pending_lessons(repo)
    if not pending:
        return {}
    holders = ['origin/main', *lessons_pr_heads(repo)]
    waiting = {}
    for ref, commit in pending.items():
        if any(git(repo, 'merge-base', '--is-ancestor', commit, h).returncode == 0 for h in holders):
            git(repo, 'update-ref', '-d', ref)
        else:
            waiting[ref] = commit
    return waiting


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


def write_daily_brief(repo, date, branch, path, merged, conflicting, carried, sync_output, ledger):
    new_entries = since_last_marker(ledger)
    # A waiting lesson's verdict predates the last marker, and each branch name belongs to one launch.
    by_branch = {e['branch']: e for e in ledger if e.get('branch') and e.get('status') in VERDICTS}

    def lesson_line(ref):
        name = lesson_name(ref)
        e = by_branch.get(name, {})
        if ref.startswith(PENDING_REFS):
            source = f'`{ref}` (from `{name}`)'
        else:
            # A merged lesson branch is listed by its bare name, for looking up; any other ref stays whole.
            source = f'`{name}`' if name.startswith(LESSON_PREFIX) else f'`{ref}`'
        return f'- {source}: {e.get("status", "no verdict recorded")} - {e.get("reason") or "no reason recorded"}'

    lines = [
        f'# safe-compounds lessons from {date}',
        '',
        'Follow `plugins/safe-compounds/daily-lessons-prompt.md` in this repo.',
        '',
        f'Lessons branch: `{branch}` (pushed to origin)',
        f'Worktree: `{path}`',
        f'Rolling `safe-compounds-learned` branch (find its open PR with `gh pr list --head safe-compounds-learned`) carried onto the lessons branch: {"yes" if carried else "no"}',
        '',
        f'## Lessons merged ({len(merged)})',
    ]
    lines += [lesson_line(ref) for ref in merged]
    lines += ['', f'## Lessons that conflict, for you to merge ({len(conflicting)})']
    lines += [lesson_line(ref) for ref in conflicting]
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
    sync_output = run_sync(LESSONS_BRANCH)
    fetched = git(repo, 'fetch', 'origin', '--prune')
    if fetched.returncode != 0:
        raise RuntimeError(f'fetch failed: {fetched.stderr.strip()}')
    ledger = read_lines(ledger_path())
    new_entries = since_last_marker(ledger)
    lessons, carried = unmerged_branches(repo)
    # A waiting lesson whose branch is still on origin (a failed launch or delete) is collected once.
    waiting = [ref for ref, commit in settle_pending(repo).items() if commit not in lessons.values()]
    collected = sorted(waiting) + sorted(lessons)
    proposed = sync_output.startswith('Proposed:')
    verdicts = [e for e in new_entries if e.get('status') in NO_BRANCH_VERDICTS or e.get('question')]
    if not (collected or carried or proposed or verdicts):
        return
    path = fresh_worktree(repo, LESSONS_BRANCH, date)
    merged, conflicting = merge_all(path, collected + (['origin/' + LEARNED_BRANCH] if carried else []))
    carried = 'origin/' + LEARNED_BRANCH in merged
    pushed = git(path, 'push', 'origin', f'HEAD:refs/heads/{LESSONS_BRANCH}')
    if pushed.returncode != 0:
        raise RuntimeError(f'push failed: {pushed.stderr.strip()}')
    unresolved = [keep_pending(repo, ref, lessons[ref]) if ref in lessons else ref for ref in conflicting]
    brief = write_daily_brief(repo, date, LESSONS_BRANCH, path, [r for r in merged if r in collected],
                              unresolved, carried, sync_output, ledger)
    session = start_session(repo, f'safe-compounds: lessons from {date}', brief)
    if session is None:
        return
    for ref, commit in lessons.items():
        name = lesson_name(ref)
        # The lease refuses the delete when the branch gained a commit after the fetch.
        deleted = git(repo, 'push', f'--force-with-lease=refs/heads/{name}:{commit}', 'origin', f':refs/heads/{name}')
        if deleted.returncode != 0:
            log_debug(f'explain: {name} stays on origin: {deleted.stderr.strip()[-300:]}')
    marker = {'status': 'daily', 'time': int(time.time()), 'branch': LESSONS_BRANCH}
    if session:
        marker['session_id'] = session
    append(ledger_path(), marker)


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
    sub.add_parser('daily')
    args = parser.parse_args()
    if args.command == 'launch':
        try:
            launch(args.call_file)
        except Exception as e:
            log_debug(f'explain: launch failed: {type(e).__name__}: {e}')
    elif args.command == 'daily':
        try:
            daily()
        except Exception as e:
            log_debug(f'explain: daily failed: {type(e).__name__}: {e}')
    elif args.command == 'record':
        record(args)
    else:
        trace(args)


if __name__ == '__main__':
    main()
