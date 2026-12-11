"""Start an investigation for every call that prompted the user, and keep their verdicts.

The hook writes each deferred call to a file of its own
(safe_compounds/prompts.py) and starts `launch` on it in the background once
Claude Code is about to show the call's prompt.
Each other subcommand's entry below, or the prompt of the session that runs it
(`investigate-prompt.md`, `daily-lessons-prompt.md`, `to-main-prompt.md` in
plugins/safe-compounds), says when it runs.

launch CALL_FILE
    Writes a brief, and the call as a JSON file, under
    `<repo>/.tmp/safe-compounds-investigations/`, starts a Sonnet session on
    the brief through session-mgr's ensure-session.py, and records the launch,
    its lesson branch, and the new session's id in the ledger. The brief lists
    the earlier launches and verdicts on the call's command shape
    (`shape_key`), and which of their lesson branches origin still holds.
    A repeat of a shape whose investigation is still running goes to that
    session instead of a new one, and a repeat Russell already settled as a
    prompt starts nothing (the `launch` docstring says how).
    Removes CALL_FILE either way.

record --shape S --verdict V --reason R [--branch B] [--question Q] [--covers C]
    Appends an investigation's verdict to the ledger. V is one of VERDICTS,
    `fixed-on-main` as a synonym for `covered`, or `to-main-declined` from a
    to-main session that opened no PR. C, given with a `stays-prompt`
    verdict, is the regex Russell agreed covers the calls that verdict
    settles (`settled_cover`).

trace CALL_FILE
    Runs one call (a JSON file holding tool_name, tool_input, and cwd) through
    this checkout's hook.py and prints its decision with the hook's debug log
    for that call, so a session sees which check refused it, and whether the
    code it is on already allows it. The replay's AI verdicts go to a throwaway
    journal, so a trace proposes no rules.

trace-waiting CALL_FILE
    Traces the call through the rules waiting to reach main: on each branch
    `waiting_branches` picks, it runs this plugin as origin/main would hold it
    with that branch merged, with the AI off, so only code can decide. Prints
    each branch's decision, and for a branch that decides, its hook log and the
    rule verdicts that could stand behind the decision. With `--shape S`, also
    traces each earlier launch of shape S whose lesson branch origin holds
    unmerged with no verdict recorded (`earlier_branches`), and prints whether
    that launch's session is live, gone, or unknown.

to-main --branch B --shape S
    Gets the rule on waiting branch B to main now: a second call it handles
    prompted before the daily run gathered it, so it goes to main now, in a
    PR of its own. Prints who is already taking
    it there and starts nothing when main holds B, when the lessons branch
    holds it (the daily lessons session's PR takes it), when an open PR holds
    it, or when a session started to open its PR is still starting or live
    (`to_main_session_live`). Otherwise records the launch in the ledger as
    `to-main`, readies a worktree on the branch with main merged in
    (`to_main_worktree`), then starts a session on `to-main-prompt.md` to open
    that PR, recording `to-main-failed` when none starts.

daily
    Runs once a day, from a scheduled task the machine's owner registers. Runs sync_learned
    onto the fixed branch `safe-compounds-lessons` with no PR (sync_learned starts
    it again from main once its PR has merged), then, in a fresh worktree on
    that branch, merges every origin lesson branch that is neither on main nor
    on its way there in a PR of its own (`to-main`), and the rolling
    `safe-compounds-learned` branch when it is unmerged, lists
    any that conflict, and pushes. Writes the lessons session's brief under
    `<repo>/.tmp/safe-compounds-daily/`, starts that session, and only then
    deletes the merged lesson branches from origin and appends a `daily` marker
    holding the session's id to the ledger, so a failed launch leaves the work
    to retry. The next run reports the ledger's questions and its verdicts
    other than `covered` after the last marker. Starts nothing when there is no
    lesson branch, proposal, question, or verdict other than `covered`.

delete-merged
    Deletes from origin every lesson branch origin's lessons branch holds,
    leaving out those going to main in a PR of their own (`to-main`).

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
import tarfile
import tempfile
import time

PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PLUGIN_DIR)

from safe_compounds import config, session_mgr  # noqa: E402
from safe_compounds.log import log_debug  # noqa: E402
from safe_compounds.prompts import (  # noqa: E402
    BRIEF_DIR, DAILY_BRIEF_DIR, TO_MAIN_BRIEF_DIR, calls_dir, ledger_path, pending_dir, read_lines,
)

STALE_CALL_SECONDS = 3600
HISTORY_LINES = 15
LESSON_PREFIX = 'safe-compounds-lesson/'
# `transcript-rule`: the shape joins transcript_approvable.json, approved when Russell asks for the call.
RULE_VERDICTS = ('allow-rule', 'block-rule', 'transcript-rule')
# `covered`: main or a waiting branch already handles the call, so the daily brief leaves it out.
VERDICTS = RULE_VERDICTS + ('stays-prompt', 'timing', 'covered')
TO_MAIN = 'to-main'
# A repeat call that session-mgr handed to the investigation of its shape still running, in place of a
# launch. The ledger keeps it as the record of each duplicate absorbed, for whoever audits the ledger.
HANDED_OVER = 'handed-over'
# A repeat call `settled_cover` found already settled as a prompt, so nothing started for it.
SETTLED_REPEAT = 'settled-repeat'
# A launch that started no session, or a session that opened no PR, ends its branch's `to-main` launches.
TO_MAIN_ENDED = ('to-main-failed', 'to-main-declined')
# How long a `to-main` launch still waiting on ensure-session (start_session's timeout, with margin) blocks another.
PENDING_SECONDS = 420
WORKTREE_DIR = os.path.join('.claude', 'worktrees', 'safe-compounds-daily')
LESSONS_BRANCH = 'safe-compounds-lessons'
LEARNED_BRANCH = 'safe-compounds-learned'
NO_BRANCH_VERDICTS = ('stays-prompt', 'timing')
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
    verdicts, with whether each verdict's lesson branch is still on origin,
    waiting for the daily job. A launch's planned branch shows only while
    origin holds it, since an investigation pushes one only for a rule."""
    if not history:
        return ['This is the first prompt of this shape.']
    on_origin = branches_on_origin(repo, shape)
    lines = ['Earlier launches and verdicts, oldest first:', '']
    if len(history) > HISTORY_LINES:
        lines.append(f'- {len(history) - HISTORY_LINES} older entries left out')
    for e in history[-HISTORY_LINES:]:
        when = _local_time(e['time']) if e.get('time') else 'At an unrecorded time'
        branch = e.get('branch') or ''
        if e.get('status') == 'launched':
            line = f'- {when}: investigation launched (session `{e.get("session_id") or "unknown"}`)'
            branch = branch if on_origin and branch in on_origin else ''
        else:
            line = f'- {when}: verdict `{e.get("status")}` - {e.get("reason") or "no reason recorded"}'
        if branch:
            where = ('origin unread' if on_origin is None else
                     'still on origin, not yet gathered by the daily job' if branch in on_origin else
                     'gone from origin: gathered into the `safe-compounds-lessons` PR, or merged')
            line += f'; branch `{branch}` ({where})'
        if e.get('question'):
            line += f'; open question: {e["question"]}'
        if e.get('covers'):
            line += f'; covers pattern: `{e["covers"]}`'
        lines.append(line)
    return lines


def fenced(text):
    """`text` as a fenced code block whose fence is longer than any backtick run inside it, so
    the text cannot close it early."""
    longest = max((len(run) for run in re.findall(r'`+', text)), default=0)
    fence = '`' * max(3, longest + 1)
    return [fence, text, fence]


def command_block(call):
    """The call's full command text as a fenced code block, for the brief to carry verbatim.

    A Bash call shows its `command`; any other tool shows its input as the JSON `match_text`
    gives, so the session quotes Russell the same text a covers pattern is written against.
    """
    tool_input = call.get('input') or {}
    command = tool_input.get('command')
    return fenced(command if isinstance(command, str) else json.dumps(tool_input, sort_keys=True))


def match_text(call):
    """The text a covers pattern must match in full (`settled_cover`): the refused segment for
    Bash, the input as sorted one-line JSON for any other tool, and empty for an input cut short
    at the length the hook records, since its text is not all there."""
    tool_input = call.get('input') or {}
    if call.get('tool') == 'Bash':
        return call.get('segment') or ''
    return '' if tool_input.get('truncated') else json.dumps(tool_input, sort_keys=True)


def write_brief(repo, shape, call, launch_id, history):
    """Write the call file and the brief, both named for this launch.

    The brief carries the call's whole command text under "Command" so the investigation session
    can quote it to Russell in its first reply (`investigate-prompt.md`), not only the shape.
    """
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
        '### Command' + (' (cut short at the length the hook records)' if tool_input.get('truncated') else ''),
        *command_block(call),
        '',
        '### Covers match text (a covers pattern must match all of it)',
        *(fenced(match_text(call)) if match_text(call) else ['None: a pattern cannot settle this call.']),
        '',
        '## Earlier investigations of this shape',
        *history_lines(repo, shape, history),
    ]
    brief = os.path.join(folder, f'{name}.md')
    with open(brief, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    return brief


HANDOVER_NOTE = ('Another `{shape}` call prompted while your investigation of that shape is still running, '
                 'so it comes to you. Its brief is `{brief}`. '
                 'Take its call into your investigation as `plugins/safe-compounds/investigate-prompt.md` '
                 'says under "A call handed to you".')


class Handed(str):
    """start_session's result when session-mgr handed the brief to a live
    session already on the same work instead of starting one: that session's id."""


def spawn(repo, shape, brief):
    """Start the session on the shape's work, or hand the brief to the running
    session already on it; return start_session's result."""
    # Forward slashes, so the relay that sends the note has no backslash to mangle.
    note = HANDOVER_NOTE.format(shape=shape, brief=brief.replace(os.sep, '/'))
    return start_session(repo, f'safe-compounds: why `{shape}` prompted'[:80], brief,
                         f'safe-compounds:{shape}', note)


def start_session(repo, title, brief, work=None, note=None):
    """Start a Sonnet session in `repo` on the brief; return its full session id
    (empty when it can't be read), or None when the launch failed. Given the
    `work` it is for and a `note`, session-mgr hands the note to a running
    session already on that work instead (ensure-session.py --work); then this
    returns that session's id as Handed."""
    script = session_mgr.script_path('ensure-session.py')
    if script is None:
        log_debug(f'explain: session-mgr is missing, so no session started for {title}')
        return None
    args = [sys.executable, script, '--title', title,
            '--cwd', repo, '--prompt-file', brief, '--model', 'sonnet', '--keep-open']
    if work:
        with open(f'{brief}.note', 'w', encoding='utf-8') as f:
            f.write(note)
        args += ['--work', work, '--note', f'{brief}.note']
    # Without the prompting session's id, ensure-session's duplicate check lists that session as a live
    # peer rather than as the parent that handed the work over.
    env = {k: v for k, v in os.environ.items() if k != 'CLAUDE_CODE_SESSION_ID'}
    try:
        result = subprocess.run(args, env=env, capture_output=True, text=True, timeout=300)
        if work and result.returncode == 2:
            # An installed session-mgr older than --work rejects the flag, so the call gets a session of its own.
            result = subprocess.run(args[:args.index('--work')], env=env, capture_output=True, text=True,
                                    timeout=300)
    finally:
        if work and os.path.exists(f'{brief}.note'):
            os.remove(f'{brief}.note')
    if result.returncode not in (0, 3):
        log_debug(f'explain: launch failed for {title}: {(result.stderr or result.stdout)[-300:]}')
        return None
    try:
        with open(f'{brief}.session', encoding='utf-8') as f:
            session = f.read().strip()
    except OSError:
        session = ''
    return Handed(session) if result.returncode == 3 else session


def launch_shape(repo, shape, call, history):
    launch_id = secrets.token_hex(3)
    try:
        brief = write_brief(repo, shape, call, launch_id, history)
        session = spawn(repo, shape, brief)
    except Exception as e:
        log_debug(f'explain: launch failed for {shape}: {type(e).__name__}: {e}')
        session = None
    if isinstance(session, Handed):
        append(ledger_path(), {'time': int(time.time()), 'shape': shape, 'status': HANDED_OVER,
                               'session_id': str(session), 'brief': brief})
        return
    entry = {'time': int(time.time()), 'shape': shape,
             'status': 'launch-failed' if session is None else 'launched',
             'branch': lesson_branch(shape, launch_id)}
    if session:
        entry['session_id'] = session
    append(ledger_path(), entry)


def settled_cover(ledger, shape, call):
    """The `stays-prompt` verdict that settles `call` already, or None.

    Walks the shape's ledger entries from the newest. A launch or hand-over
    with no verdict newer than it means an investigation may still be open,
    so the call launches and session-mgr hands it over. A `stays-prompt`
    verdict with an open question ends the walk, as does any other verdict
    or entry: a `covered` one in particular, since a repeat after it is what
    sends a waiting rule to main. The call is settled when, before the walk
    ends, a `stays-prompt` verdict carries a `covers` regex Russell agreed to
    that matches the whole of the call's `match_text`. The match only
    settles that the call prompts: another refused segment in the same Bash
    call goes uninvestigated this time."""
    text = match_text(call)
    answered = False
    for e in reversed([e for e in ledger if e.get('shape') == shape]):
        status = e.get('status')
        if status in ('launch-failed', SETTLED_REPEAT):
            continue
        if status in ('launched', HANDED_OVER):
            if not answered:
                return None
            continue
        if status != 'stays-prompt' or e.get('question'):
            return None
        answered = True
        try:
            if text and e.get('covers') and re.fullmatch(e['covers'], text):
                return e
        except re.error:
            pass
    return None


def launch(call_file):
    """Start an investigation for the call in `call_file`, then remove the file,
    even after a failure. A repeat Russell already settled as a prompt
    (`settled_cover`) starts nothing, and the ledger records `settled-repeat`
    with the pattern that settled it and that verdict's time. Every
    other prompt gets an investigation, a new one or the running one of its
    shape, whatever verdicts its shape already has, and the brief lists them
    for the session (investigate-prompt.md says what it does with them).
    Each call gets its own brief, and each launch its own lesson branch, so
    investigations of one shape never write over each other.
    The launch names its work, the shape (`safe-compounds:<shape>`), to
    session-mgr, which knows the sessions launched on it: when one is running
    (or one it resumed or handed off as), that session gets a note pointing at
    the brief and nothing starts, and the ledger records `handed-over` in place
    of a launch. That includes an investigation that already recorded its
    verdict but is still open, which folds the call into what it has. When none is running, or the note
    can't be delivered, a new session starts on the brief as usual. A repeat
    that arrives within session-mgr's WORK_STARTING of the first launch, before
    that session can take a note, starts a session of its own, and
    session-mgr's duplicate check in its brief settles the pair. Also removes
    call files an earlier launcher left behind when it was killed, and pending
    files of deferred calls that never prompted (prompts.py)."""
    for folder in (calls_dir(), pending_dir()):
        try:
            for name in os.listdir(folder):
                old = os.path.join(folder, name)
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
        ledger = read_lines(ledger_path())
        settled = settled_cover(ledger, shape, entry)
        if settled:
            append(ledger_path(), {'time': int(time.time()), 'shape': shape, 'status': SETTLED_REPEAT,
                                   'covers': settled['covers'],
                                   'verdict_time': settled.get('time')})
            return
        history = [e for e in ledger
                   if e.get('shape') == shape
                   and e.get('status') not in ('launch-failed', HANDED_OVER, SETTLED_REPEAT)]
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


def unmerged_branches(repo, own_prs):
    """The origin lesson branches not yet on main, leaving out the `own_prs`
    on their way to main in a PR of their own, and whether the rolling learned
    branch is one of the unmerged."""
    listed = git(repo, 'for-each-ref', '--format=%(refname:short)',
                 'refs/remotes/origin/safe-compounds-lesson').stdout.split()
    lessons = [b for b in listed if b.removeprefix('origin/') not in own_prs
               and git(repo, 'merge-base', '--is-ancestor', b, 'origin/main').returncode != 0]
    return sorted(lessons), unmerged(repo, 'origin/' + LEARNED_BRANCH)


def open_pr_heads(repo):
    """The head branches of the repo's open PRs, or None when gh can't list them."""
    try:
        result = subprocess.run(['gh', 'pr', 'list', '--state', 'open', '--limit', '500',
                                 '--json', 'headRefName', '--jq', '.[].headRefName'],
                                cwd=repo, capture_output=True, text=True, encoding='utf-8', timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    return set(result.stdout.split()) if result.returncode == 0 else None


def live_session_ids():
    """The full ids of the sessions running on this machine, across every
    account, or None when no session list can be read."""
    bg_session = session_mgr.load_module('bg_session')
    agents = bg_session.claude_agents() if bg_session else None
    if agents is None:
        return None
    return {a['sessionId'] for a in agents if a.get('pid') and a.get('sessionId')}


def to_main_session_live(entry, live):
    """Whether the session a `to-main` entry started may still be opening its PR.
    An entry written before its launch returned has no id and counts for
    PENDING_SECONDS; an unreadable session list counts every session as live."""
    session = entry.get('session_id')
    if not session:
        return time.time() - entry.get('time', 0) < PENDING_SECONDS
    return live is None or session in live


def active_to_main(ledger):
    """The ledger's `to-main` launches, with their index, leaving out a launch
    a later `to-main-failed` or `to-main-declined` entry on its branch ends."""
    ended = {e.get('branch'): i for i, e in enumerate(ledger) if e.get('status') in TO_MAIN_ENDED}
    return [(i, e) for i, e in enumerate(ledger)
            if e.get('status') == TO_MAIN and i > ended.get(e.get('branch'), -1)]


def taken_to_main(ledger, heads, live):
    """The lesson branches on their way to main on their own: each has an open
    PR, or an active `to-main` launch (`active_to_main`) since the last daily
    run or whose session is still live. When the open PRs can't be read
    (`heads` None), every branch with an active launch counts, so the daily run
    never gathers, and deletes, a branch whose own PR is open."""
    launches = active_to_main(ledger)
    if heads is None:
        return {e['branch'] for _, e in launches}
    return {h for h in heads if h.startswith(LESSON_PREFIX)} | launched_to_main(ledger, live)


def launched_to_main(ledger, live):
    """The branches with an active `to-main` launch since the last daily run,
    or whose session is still live (`to_main_session_live`)."""
    launches = active_to_main(ledger)
    start = len(ledger) - len(since_last_marker(ledger))
    recent = {e['branch'] for i, e in launches if i >= start}
    live_ones = {e['branch'] for _, e in launches if to_main_session_live(e, live)}
    return recent | live_ones


def declined_to_main(ledger):
    """The branches whose latest `to-main` record is a `to-main-declined`."""
    latest = {e.get('branch'): e['status'] for e in ledger
              if e.get('status') in (TO_MAIN,) + TO_MAIN_ENDED}
    return {b for b, status in latest.items() if status == 'to-main-declined'}


def unmerged(repo, ref):
    """Whether `ref` exists and holds work that main lacks."""
    return (git(repo, 'rev-parse', '--verify', '--quiet', ref).returncode == 0
            and git(repo, 'merge-base', '--is-ancestor', ref, 'origin/main').returncode != 0)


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


def write_daily_brief(repo, date, branch, path, merged, conflicting, carried, sync_output, new_entries):
    by_branch = {e['branch']: e for e in new_entries
                 if e.get('branch') and e.get('status') in VERDICTS and e['status'] != 'covered'}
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
    lines += ['', '## Rules a to-main session declined to take to main']
    lines += [f'- `{e.get("branch")}`: {e.get("reason") or "no reason recorded"}'
              for e in new_entries if e.get('status') == 'to-main-declined']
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
    lessons, carried = unmerged_branches(repo, taken_to_main(ledger, open_pr_heads(repo), live_session_ids()))
    proposed = sync_output.startswith('Proposed:')
    verdicts = [e for e in new_entries if e.get('status') in NO_BRANCH_VERDICTS or e.get('question')]
    if not (lessons or carried or proposed or verdicts):
        return
    path = fresh_worktree(repo, LESSONS_BRANCH, date)
    merged, conflicting = merge_all(path, lessons + (['origin/' + LEARNED_BRANCH] if carried else []))
    carried = 'origin/' + LEARNED_BRANCH in merged
    pushed = git(path, 'push', 'origin', f'HEAD:refs/heads/{LESSONS_BRANCH}')
    if pushed.returncode != 0:
        raise RuntimeError(f'push failed: {pushed.stderr.strip()}')
    brief = write_daily_brief(repo, date, LESSONS_BRANCH, path, [b for b in merged if b in lessons],
                              conflicting, carried, sync_output, new_entries)
    session = start_session(repo, f'safe-compounds: lessons from {date}', brief)
    if session is None:
        return
    # A to-main launched since the ledger was read keeps its branch, which the lessons PR now also holds.
    taken = {e.get('branch') for e in read_lines(ledger_path())[len(ledger):] if e.get('status') == TO_MAIN}
    for branch in merged:
        if branch in lessons and branch.removeprefix('origin/') not in taken:
            git(repo, 'push', 'origin', '--delete', branch.removeprefix('origin/'))
    marker = {'status': 'daily', 'time': int(time.time()), 'branch': LESSONS_BRANCH}
    if session:
        marker['session_id'] = session
    append(ledger_path(), marker)


def delete_merged():
    repo = os.path.dirname(os.path.dirname(PLUGIN_DIR))
    fetched = git(repo, 'fetch', 'origin', '--prune')
    if fetched.returncode != 0:
        raise RuntimeError(f'fetch failed: {fetched.stderr.strip()}')
    taken = taken_to_main(read_lines(ledger_path()), open_pr_heads(repo), live_session_ids())
    listed = git(repo, 'for-each-ref', f'--merged=origin/{LESSONS_BRANCH}',
                 '--format=%(objectname) %(refname:lstrip=3)', 'refs/remotes/origin/safe-compounds-lesson')
    for sha, name in (line.split() for line in listed.stdout.splitlines()):
        if name not in taken:
            pushed = git(repo, 'push', f'--force-with-lease=refs/heads/{name}:{sha}',
                         'origin', f':refs/heads/{name}')
            print(f'Deleted {name}.' if pushed.returncode == 0 else f'Kept {name}: {pushed.stderr.strip()}')


# ------------------------------------------------------------ record/trace ---
def record(args):
    append(ledger_path(), {'time': int(time.time()), 'shape': args.shape, 'status': args.verdict,
                           'reason': args.reason, 'branch': args.branch or '',
                           'question': args.question or '', 'covers': args.covers or ''})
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
        if decision['permissionDecision'] == 'ask':
            # Its reason describes live processes for the user's prompt alone.
            print('Decision: prompt (the hook asks)')
        else:
            print(f"Decision: {decision['permissionDecision']}")
        if decision['permissionDecision'] != 'ask' and decision.get('permissionDecisionReason'):
            print(f"Reason: {decision['permissionDecisionReason']}")
    except (ValueError, KeyError):
        print('Decision: prompt (the hook gave no verdict)')
    try:
        with open(log, encoding='utf-8') as f:
            print('Hook log:\n' + f.read())
    except OSError:
        print('Hook log: empty')


def waiting_branches(repo, ledger, heads, live):
    """The unmerged origin branches that can hold a rule on its way to main.
    A branch the daily run has had its turn at, or the lessons branch already
    holds, is left to the lessons branch, since review may have changed or
    dropped its rule: so only verdicts after the last daily marker count.
    A branch taken to main on its own (`taken_to_main`) waits too, since the
    daily run leaves it out; with the open PRs unreadable (`heads` None), only
    its launch counts, so a doubtful branch leaves the call to Russell. A
    branch a to-main session declined (`declined_to_main`) waits for nothing."""
    names = {e['branch'] for e in since_last_marker(ledger)
             if e.get('status') in RULE_VERDICTS and e.get('branch')}
    names |= taken_to_main(ledger, set() if heads is None else heads, live)
    names -= declined_to_main(ledger)
    lessons = f'origin/{LESSONS_BRANCH}'
    return [name for name in sorted(names | {LESSONS_BRANCH})
            if unmerged(repo, f'origin/{name}')
            and (name == LESSONS_BRANCH
                 or git(repo, 'merge-base', '--is-ancestor', f'origin/{name}', lessons).returncode != 0)]


def earlier_branches(repo, ledger, shape, live):
    """The shape's earlier launches whose lesson branch origin still holds unmerged with no verdict
    recorded for it, as (branch, session id, state) with state `live`, `gone`, or `unknown`
    (no session list). Such a launch pushed a rule and ended, or is still running, before recording."""
    judged = {e.get('branch') for e in ledger if e.get('status') in VERDICTS and e.get('branch')}
    found = {}
    for e in ledger:
        branch = e.get('branch') or ''
        if e.get('shape') == shape and e.get('status') == 'launched' and branch.startswith(LESSON_PREFIX):
            found[branch] = e.get('session_id') or ''
    result = []
    for branch, session in sorted(found.items()):
        if branch in judged or not unmerged(repo, f'origin/{branch}'):
            continue
        if live is None or not session:
            state = 'unknown'
        else:
            state = 'live' if any(s.startswith(session) for s in live) else 'gone'
        result.append((branch, session, state))
    return result


def trace_branch(repo, name, call_file):
    """What `trace` prints for the call when run from this plugin as origin/main
    would hold it with origin/`name` merged."""
    merged = git(repo, 'merge-tree', '--write-tree', 'origin/main', f'origin/{name}')
    if merged.returncode == 1:
        return 'Trace failed: the branch does not merge cleanly onto main.'
    if merged.returncode != 0:
        return f'Trace failed: {merged.stderr.strip()}'
    if not merged.stdout.split():
        return 'Trace failed: git merge-tree printed no tree.'
    tree = merged.stdout.split()[0]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as scratch:
        archive = os.path.join(scratch, 'plugin.tar')
        packed = git(repo, 'archive', '--format=tar', '-o', archive, tree, 'plugins/safe-compounds')
        if packed.returncode != 0:
            return f'Trace failed: {packed.stderr.strip()}'
        with tarfile.open(archive) as tar:
            tar.extractall(scratch, filter='data')
        result = subprocess.run(
            [sys.executable, os.path.join(scratch, 'plugins', 'safe-compounds', 'tools', 'explain.py'),
             'trace', call_file],
            env=dict(os.environ, SAFE_COMPOUNDS_DISABLE_AI='1', PYTHONIOENCODING='utf-8'),
            capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=180)
        if result.returncode != 0:
            return f'Trace failed: {(result.stderr.strip().splitlines() or ["no error output"])[-1]}'
        return result.stdout.strip()


def trace_waiting(args):
    repo = os.path.dirname(os.path.dirname(PLUGIN_DIR))
    fetched = git(repo, 'fetch', 'origin', '--prune')
    if fetched.returncode != 0:
        raise RuntimeError(f'fetch failed: {fetched.stderr.strip()}')
    ledger = read_lines(ledger_path())
    live = live_session_ids()
    names = waiting_branches(repo, ledger, open_pr_heads(repo), live)
    earlier = {}
    if getattr(args, 'shape', None):
        earlier = {b: (s, st) for b, s, st in earlier_branches(repo, ledger, args.shape, live) if b not in names}
    if not names and not earlier:
        print('No branch is waiting to reach main.')
    for name in names + sorted(earlier):
        try:
            output = trace_branch(repo, name, os.path.abspath(args.call_file))
        except Exception as e:  # one branch's failure leaves the others to trace
            output = f'Trace failed: {type(e).__name__}'
        print(f'## {name}')
        if name in earlier:
            session, state = earlier[name]
            print(f'Earlier investigation of this shape, no verdict recorded: session `{session or "unknown"}` is {state}.')
        if not output.startswith(('Decision: allow', 'Decision: deny')):
            print(output.split('\n', 1)[0])
            continue
        print(output)
        if name in earlier:
            continue
        print('Recorded rule verdicts:')
        # The lessons branch's merge commits name the lesson branches it gathered, which then leave origin.
        gathered = (git(repo, 'log', '--format=%B', f'origin/main..origin/{name}').stdout
                    if name == LESSONS_BRANCH else '')
        for e in ledger:
            branch = e.get('branch')
            if e.get('status') in RULE_VERDICTS and branch and (
                    branch == name or f"origin/{branch}'" in gathered):
                print(f'- `{e.get("shape")}`: {e["status"]} - {e.get("reason") or "no reason recorded"}')


# ----------------------------------------------------------------- to-main ---
def heading_to_main(repo, branch, ledger):
    """Who already takes `branch` to main, or None when nobody does. When gh
    can't list the open PRs, the PR check is skipped, so a session still
    starts: it surfaces the gh failure to Russell when it opens the PR."""
    ref = f'origin/{branch}'
    if git(repo, 'rev-parse', '--verify', '--quiet', ref).returncode != 0:
        return 'nobody needs to: it is gone from origin, merged or gathered into the lessons branch'
    if git(repo, 'merge-base', '--is-ancestor', ref, 'origin/main').returncode == 0:
        return 'nobody needs to: main holds it'
    if git(repo, 'merge-base', '--is-ancestor', ref, f'origin/{LESSONS_BRANCH}').returncode == 0:
        return 'the daily lessons session, in its PR, since the lessons branch holds it'
    for head in sorted(open_pr_heads(repo) or ()):
        if git(repo, 'merge-base', '--is-ancestor', ref, f'origin/{head}').returncode == 0:
            return f'the open PR from `{head}`'
    if branch in launched_to_main(ledger, live_session_ids()):
        return 'the to-main session started for it, which is opening its PR'
    return None


def to_main_worktree(repo, branch):
    """Check out origin/`branch` detached in a fresh worktree and merge
    origin/main into it; return the path and whether that merge conflicted.
    A conflicting merge is aborted, for the session to redo and resolve."""
    path = os.path.join(repo, '.claude', 'worktrees', f'safe-compounds-to-main-{branch.rsplit("/", 1)[-1]}')
    git(repo, 'worktree', 'remove', '--force', path)
    shutil.rmtree(path, ignore_errors=True)
    git(repo, 'worktree', 'prune')
    added = git(repo, 'worktree', 'add', '-f', '--detach', path, f'origin/{branch}')
    if added.returncode != 0:
        raise RuntimeError(f'worktree add failed: {added.stderr.strip()}')
    if git(path, 'merge', '--no-edit', 'origin/main').returncode != 0:
        git(path, 'merge', '--abort')
        return path, True
    return path, False


def write_to_main_brief(repo, branch, shape, ledger, worktree, conflicts):
    lines = [
        f'# Take `{branch}` to main now',
        '',
        'Follow `plugins/safe-compounds/to-main-prompt.md` in this repo.',
        '',
        f'Branch: `{branch}`',
        f'Worktree: `{worktree}`',
        f'Merging origin/main conflicts: {"yes" if conflicts else "no, it is merged"}',
        f'Shape that prompted again: `{shape}`',
        '',
        '## Rule verdicts recorded on the branch',
    ]
    lines += [f'- `{e.get("shape")}`: {e["status"]} - {e.get("reason") or "no reason recorded"}'
              for e in ledger if e.get('status') in RULE_VERDICTS and e.get('branch') == branch]
    folder = os.path.join(repo, TO_MAIN_BRIEF_DIR)
    os.makedirs(folder, exist_ok=True)
    brief = os.path.join(folder, f'{slug(shape)}-{secrets.token_hex(3)}.md')
    with open(brief, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    return brief


def to_main(args):
    repo = os.path.dirname(os.path.dirname(PLUGIN_DIR))
    fetched = git(repo, 'fetch', 'origin', '--prune')
    if fetched.returncode != 0:
        raise RuntimeError(f'fetch failed: {fetched.stderr.strip()}')
    if not args.branch.startswith(LESSON_PREFIX) and args.branch != LESSONS_BRANCH:
        print(f'`{args.branch}` is no lesson branch; copy the `## <branch>` name trace-waiting printed.')
        return
    ledger = read_lines(ledger_path())
    taker = heading_to_main(repo, args.branch, ledger)
    if taker:
        print(f'`{args.branch}` is on its way to main: {taker}.')
        return
    # Recorded before the launch, so a second investigation, or the daily run, reading the ledger
    # while ensure-session runs counts the branch as taken.
    entry = {'time': int(time.time()), 'shape': args.shape, 'status': TO_MAIN, 'branch': args.branch}
    append(ledger_path(), entry)
    try:
        worktree, conflicts = to_main_worktree(repo, args.branch)
        brief = write_to_main_brief(repo, args.branch, args.shape, ledger, worktree, conflicts)
        session = start_session(repo, f'safe-compounds: `{args.shape}` rule to main'[:80], brief)
    except subprocess.TimeoutExpired:
        # ensure-session may still have started the session, so the pending entry stays until the next daily run.
        print(f'The launch for `{args.branch}` timed out; its session may still start.')
        return
    except Exception as e:
        log_debug(f'explain: to-main launch failed for {args.branch}: {type(e).__name__}: {e}')
        session = None
    if session is None:
        append(ledger_path(), {'time': int(time.time()), 'shape': args.shape,
                               'status': 'to-main-failed', 'branch': args.branch})
        print(f'Launch failed, so nobody is taking `{args.branch}` to main yet; the hook debug log says why.')
        return
    if session:
        append(ledger_path(), dict(entry, time=int(time.time()), session_id=session))
    print(f'Started session {session or "(id unread)"} to open the PR that takes `{args.branch}` to main.')


def _regex(pattern):
    try:
        re.compile(pattern)
    except re.error as e:
        raise argparse.ArgumentTypeError(f'not a valid regex: {e}')
    return pattern


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest='command', required=True)
    launch_parser = sub.add_parser('launch')
    launch_parser.add_argument('call_file')
    rec = sub.add_parser('record')
    rec.add_argument('--shape', required=True)
    rec.add_argument('--verdict', required=True, choices=VERDICTS + ('fixed-on-main', 'to-main-declined'))
    rec.add_argument('--reason', required=True)
    rec.add_argument('--branch')
    rec.add_argument('--question')
    rec.add_argument('--covers', type=_regex)
    tr = sub.add_parser('trace')
    tr.add_argument('call_file')
    tw = sub.add_parser('trace-waiting')
    tw.add_argument('call_file')
    tw.add_argument('--shape')
    tm = sub.add_parser('to-main')
    tm.add_argument('--branch', required=True)
    tm.add_argument('--shape', required=True)
    sub.add_parser('daily')
    sub.add_parser('delete-merged')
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
    elif args.command == 'delete-merged':
        delete_merged()
    elif args.command == 'record':
        record(args)
    elif args.command == 'trace-waiting':
        trace_waiting(args)
    elif args.command == 'to-main':
        to_main(args)
    else:
        trace(args)


if __name__ == '__main__':
    main()
