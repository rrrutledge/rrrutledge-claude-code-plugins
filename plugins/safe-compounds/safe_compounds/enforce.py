"""Enforcement = "rewrite into a form the whole tool chain can validate".

A block here does not mean "this is forbidden". It means the command is in a
form whose safety can't be statically determined by some part of the chain
that has to approve it before it runs - either this hook itself (heredocs,
redirection, inline scripts, env-var expansion, loops/conditionals/
substitutions, ...) or Claude Code's own native permission system, which
re-prompts unconditionally for some paths (the installed plugin cache) no
matter what this hook decides. Either way the fix is the same: ask for an
equivalent form the whole chain can wave through without bugging the user -
typically a `.tmp/` Python script or the Write tool for the hook's own blind
spots, or pointing at a checked-out repo source instead of the plugin cache
for the one Claude Code itself can never let this hook pre-approve.

enforce_bash(command) returns a block-reason string, or None to let the command
proceed to approval. Individual detectors are exposed for unit testing.
"""
import fnmatch
import itertools
import os
import re
import shlex
import shutil
import string
import subprocess

from .approve import runs_unvetted_copy
from .cloud import TOFU_STATE_WRITE_FLAGS, _program, cloud_tool_name
from . import engine
from .commands import (CWD_FILE_COMMAND_CONFIG, GH_ISSUE_COMMENTS_PATTERN, GLAB_COMMANDS, _dest_allowed,
                       _gh_find_group, gh_api_path, parse_gh_api, parse_glab_api, sed_has_inplace_flag)
from .log import log_debug
from .paths import (
    LOOSE_PROJECT_FILE_REMEDY, PLUGIN_CACHE_PATTERN, SAVED_FILE_PATTERN, first_name_under_home, is_folder,
    is_in_trusted_location, is_new_loose_project_file, is_within_claude_jobs_dir,
    is_within_alt_job_tmp_dir,
    local_script_path, normalize_path_cross_platform, path_under, read_script_file, resolve_against_cwd,
    stray_root_entry, stray_root_reason,
)
from .program_forms import WRITER_SPECS, writer_outputs
from .writes import looks_like_temp_file_by_name
from .wrappers import SCRIPT_SHELLS, WRAPPERS, Run, join, unwrap, wrapper_options
from .scripts import (classify_interpreter_call, env_chdir_script, extract_script_filename, has_parent_part,
                      is_unread_script_call, split_chdir_option)
from .shell import (
    ASSIGNMENT_ONLY, CD_WORDS, SHELL_BODY_KEYWORDS, ShellTokenizer, bash_words, command_segments, command_token,
    find_redirections, first_word,
    has_unquoted_windows_drive_path, process_substitution_bodies, shell_tokenize, split_leading_assignments,
    split_options, split_segments, strip_command_prefixes, strip_redirections, strip_var_assignment,
)

POWERSHELL_CMDLETS = {
    'Get-ChildItem': 'ls (list) or find (recursive search)',
    'Set-Location': 'cd',
    'Get-Location': 'pwd',
    'Push-Location': 'pushd',
    'Pop-Location': 'popd',
    'New-Item': 'touch (file) or mkdir (directory)',
    'Remove-Item': 'rm',
    'Copy-Item': 'cp',
    'Move-Item': 'mv',
    'Rename-Item': 'mv',
    'Get-Content': 'cat',
    'Set-Content': 'use the Write tool (never redirect in bash)',
    'Add-Content': 'use the Write tool (never redirect in bash)',
    'Clear-Content': 'use the Write tool with empty content',
    'Out-File': 'use the Write tool (never redirect in bash)',
    'Test-Path': 'test -f path (file), test -d path (directory), or [ -e path ] (exists)',
    'Resolve-Path': 'realpath',
    'Get-Item': 'ls or stat',
    'Split-Path': 'dirname (parent) or basename (filename)',
    'Join-Path': 'concatenate path strings directly',
    'Select-Object': 'jq (JSON), awk, or cut (columns)',
    'Where-Object': 'grep',
    'Sort-Object': 'sort',
    'Group-Object': 'sort | uniq -c',
    'Measure-Object': 'wc (lines/words/chars)',
    'Format-Table': 'column -t',
    'Format-List': 'not needed - use raw output directly',
    'Format-Wide': 'not needed - use raw output directly',
    'Select-String': 'grep',
    'Tee-Object': 'tee',
    'Compare-Object': 'diff',
    'Out-String': 'not needed in bash',
    'Out-Null': 'redirect to /dev/null: command > /dev/null 2>&1',
    'Get-Process': 'ps',
    'Stop-Process': 'kill',
    'Start-Process': 'run the command directly',
    'Wait-Process': 'wait',
    'Invoke-Item': 'start',
    'Get-Date': 'date',
    'Write-Host': 'echo',
    'Write-Output': 'echo',
    'Write-Error': 'echo >&2',
    'Write-Warning': 'echo >&2',
    'Write-Information': 'echo',
    'Write-Verbose': 'echo',
    'Write-Debug': 'echo',
    'Clear-Host': 'clear',
    'Get-Variable': 'printenv or env',
    'Set-Variable': 'VAR=value (shell assignment)',
    'Remove-Variable': 'unset VAR',
    'Get-Alias': 'alias',
    'Get-Command': 'which or type',
    'Get-Help': 'man',
    'Get-Member': 'not applicable in bash',
    'Get-Host': 'not needed in bash',
    'Get-Module': 'not applicable in bash',
    'Import-Module': 'not applicable in bash',
    'Invoke-WebRequest': 'curl',
    'Invoke-RestMethod': 'curl (add -s for JSON)',
    'Test-NetConnection': 'ping or nc',
    'ConvertFrom-Json': 'jq',
    'ConvertTo-Json': 'jq',
    'ConvertFrom-Csv': 'awk or write a Python script to .tmp/',
    'ConvertTo-Csv': 'awk or write a Python script to .tmp/',
    'Export-Csv': 'awk or write a Python script to .tmp/',
    'Import-Csv': 'awk or write a Python script to .tmp/',
}

CMD_REWRITE_MAP = {
    'dir': 'ls (add -la for details, grep "^l" to filter symlinks)',
    'type': 'cat',
    'copy': 'cp',
    'move': 'mv',
    'del': 'rm',
    'rd': 'rmdir',
    'md': 'mkdir',
    'echo': 'echo',
    'set': 'printenv or export VAR=value',
    'where': 'which',
    'findstr': 'grep',
    'icacls': 'stat (permissions)',
}

STANDARD_BASH_VARS = {
    'HOME', 'PATH', 'USER', 'SHELL', 'TERM', 'TMPDIR', 'TMP', 'TEMP',
    'PWD', 'OLDPWD', 'EDITOR', 'VISUAL', 'PAGER', 'MANPATH', 'LANG',
    'LC_ALL', 'LC_CTYPE', 'DISPLAY', 'XDG_RUNTIME_DIR', 'XDG_SESSION_TYPE',
    'SSH_AUTH_SOCK', 'SSH_AGENT_PID', 'CLAUDE_CWD', 'PROFILE',
}
# An all-caps name of three or more characters, or a lowercase name of any length
# (`$top` in an OData URL). A lowercase name outside single quotes is still a
# shell variable, so bash swaps in its value (empty when unset) and the program
# gets different text from what is written.
SIMPLE_VAR_PATTERN = re.compile(r'^([A-Z][A-Z0-9_]{2,}|[a-z_][a-z0-9_]*)')


def strip_heredocs(command):
    """Remove heredoc bodies. Returns (cleaned, all_safe) where all_safe is
    None if no heredoc, True if every heredoc is single-quoted, else False."""
    result = command
    found_any = False
    all_safe = True
    while True:
        match = re.search(r'<<\s*(["\']?)(\w+)\1', result)
        if not match:
            break
        found_any = True
        if match.group(1) != "'":
            all_safe = False
        marker = match.group(2)
        heredoc_end = match.end()
        end_match = re.search(rf'\n{re.escape(marker)}(?:\n|$)', result[heredoc_end:])
        if not end_match:
            return command, False
        result = result[:match.start()] + result[heredoc_end + end_match.end():]
    return result, (all_safe if found_any else None)


def detect_powershell_herestring(command):
    """Detect PowerShell here-string syntax (@'...'@ or @"..."@) in a Bash
    command. This is not valid Bash syntax: Bash instead reads `@'` as `@`
    plus an ordinary single-quoted string, which closes at the *first*
    embedded quote character rather than at the matching `'@` marker. Any
    apostrophe in the body (a contraction like "letter's", for instance)
    silently truncates the argument and spills the remaining text into the
    command line as further shell input. There's no reliable way to
    statically confirm a given body is free of that character, so this is
    always blocked rather than validated."""
    for m in re.finditer(r'@([\'"])\r?\n', command):
        quote = m.group(1)
        if re.search(rf'\n{quote}@(?:\r?\n|$)', command[m.end():]):
            return True
    return False


_HTML_ESCAPE = re.compile(r'&(?:amp|lt|gt);')


def detect_html_escape(command):
    """Return the first `&amp;`, `&lt;` or `&gt;` outside quotes and comments,
    else None. Bash reads its `&` and `;` as operators, which leaves `amp`, `lt`
    or `gt` as a word of its own, so the command was written HTML-escaped by
    mistake. Quoted text is data (`grep '&amp;' page.html`) and passes."""
    tok = ShellTokenizer(command)
    while not tok.at_end():
        if tok.consume_escape():
            continue
        if tok.update_quote_state():
            tok.advance()
            continue
        if not tok.in_quotes():
            if tok.peek() == '#' and (tok.pos == 0 or command[tok.pos - 1] in ' \t\n;&|()<>'):
                while not tok.at_end() and tok.peek() != '\n':
                    tok.advance()
                continue
            match = _HTML_ESCAPE.match(command, tok.pos)
            if match:
                return match.group(0)
        tok.advance()
    return None


_BASH_SYNTAX_ERRORS = ('syntax error', 'unexpected EOF while looking for')


def detect_syntax_error(command):
    """The block message when bash itself can't parse `command`, else None.

    `bash -n` reads the command and runs none of it. The hook asks only about a
    call headed for a prompt, since a malformed call it approves just fails and
    shows the session the same error. The hook's own tokenizer can misread valid
    bash, so only bash's syntax-error output blocks: a bash that is missing,
    broken, or slow leaves the call to prompt. So does a command using `shopt`,
    whose parser options `-n` never turns on. Only Git Bash, the shell Claude
    Code runs commands in on Windows, is asked: another shell on PATH may parse
    differently from the one that will run the command. The command goes in as
    bytes on stdin, which keeps Windows from rewriting its quotes or
    newlines."""
    if re.search(r'\bshopt\b', command):
        return None
    bash = os.environ.get('CLAUDE_CODE_GIT_BASH_PATH') or r'C:\Program Files\Git\bin\bash.exe'
    if not os.path.isfile(bash):
        return None
    env = {name: value for name, value in os.environ.items() if name != 'BASH_ENV'}
    env['LC_ALL'] = 'C'  # the messages matched below are English
    try:
        result = subprocess.run([bash, '--norc', '--noprofile', '-n'], input=command.encode('utf-8', 'replace'),
                                capture_output=True, env=env, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    errors = result.stderr.decode('utf-8', 'replace').splitlines()
    error = next((line for line in errors if any(text in line for text in _BASH_SYNTAX_ERRORS)), None)
    if result.returncode == 0 or not error:
        return None
    # Drop the leading shell path, which says nothing about the command.
    error = error[max(error.find('line '), 0):]
    return f'BLOCKED: bash can\'t parse this command ({error}). Fix the quoting or syntax and run it again.'


def detect_powershell_cmdlet(command):
    for seg in command_segments(command):
        word = first_word(seg.strip())
        if word in POWERSHELL_CMDLETS:
            return word, POWERSHELL_CMDLETS[word]
    return None, None


SHELL_SCRIPT_REMEDY = ('Run the commands directly, each as its own Bash call. For a loop, write the logic in a '
                       '.tmp/ Python script with the Write tool and run it. For a parallel run, make each job its '
                       'own Bash call with run_in_background: true. For tests, run: python -m pytest <files or folder>')


def detect_inline_script(command):
    """The inline-code flag a python, node or shell segment uses, with its
    rewrite. A shell's script string is code the hook doesn't read, and any
    single-dash flag holding a `c` (`-c`, `-lc`) counts, wherever it follows
    the shell.
    Words after python's `-m <module>` belong to the module, so a `-c` there
    (pytest's config file) is not inline code.
    A wrapper segment (`timeout 100 python -c ...`) is read by the command it
    launches. When unwrap can't read what xargs runs, as with a second wrapper
    under `-I` (`xargs -I{} timeout 5 sh -c ...`), the first shell word
    decides.
    Words are split as the shell splits them, so a `-c` inside a quoted
    argument is part of that argument."""
    for seg in command_segments(command):
        seg = seg.replace('\\\n', '')  # bash drops a line continuation
        tokens = strip_command_prefixes(shell_tokenize(split_leading_assignments(seg.strip().lstrip('({'))[1]))
        runs = unwrap(tokens)
        launched = [shell_tokenize(seg.strip()), tokens]
        for run in runs or []:
            launched.append(list(run.tokens))
        if runs is False and tokens and _program(tokens[0]) == 'xargs':
            launched += [tokens[i:] for i, token in enumerate(tokens) if _program(token) in SCRIPT_SHELLS][:1]
        for words in launched:
            word = _program(first_word(shlex.join(words)))
            if word in SCRIPT_SHELLS:
                if any(re.match(r'-[^-]*c', w) for w in words[1:]):
                    return f'{word} -c', SHELL_SCRIPT_REMEDY
            elif word in ('python', 'python3', 'py'):
                if '-m' in words:
                    words = words[:words.index('-m')]
                if '-c' in words:
                    return 'python -c', 'Write a .tmp/script.py using the Write tool, then run: python .tmp/script.py'
            elif word == 'node':
                if '-e' in words:
                    return 'node -e', 'Write a .tmp/script.js using the Write tool, then run: node .tmp/script.js'
    return None, None


def detect_wrapper_picks_script(command):
    """True if `xargs` or `find -exec` supplies the script a Python or node
    interpreter runs: the call names no script (`xargs -n1 python`), or names it
    with the `-I` replace string (`{}` for find). The hook never sees those file
    names, while the same scripts named on the command line are each judged. A
    fixed script or `-m` module that the wrapper only feeds arguments to is left
    to the trust check, as are the help, version and syntax-check flags."""
    interpreters = ('python', 'python3', 'py', 'node')
    for seg in command_segments(command):
        words = strip_command_prefixes(shell_tokenize(seg.strip()))
        if not words or _program(words[0]) not in ('xargs', 'find'):
            continue
        replace = '{}' if _program(words[0]) == 'find' else None
        for i, word in enumerate(words):
            # An interpreter's own `-I` comes after it, and isn't xargs's.
            if _program(word) in interpreters:
                break
            if replace is None and word.startswith('-') and not word.startswith('--') and 'I' in word:
                replace = word.split('I', 1)[1] or ''.join(words[i + 1:i + 2])
                break
        for run in unwrap(words) or []:
            if not run.appended or _program(run.tokens[0]) not in interpreters:
                continue
            args = run.tokens[1:]
            script = next((a for a in args if not a.startswith('-')), None)
            flags = args if script is None else args[:args.index(script)]
            node_version = _program(run.tokens[0]) == 'node' and '-v' in flags
            if node_version or any(f in ('--version', '--help', '-V', '-h', '--check') or f.startswith(('-m', '-c'))
                                   for f in flags):
                continue
            # The placeholder anywhere in the arguments counts: a valued option (`-W ignore`) can hide the script.
            if script is None or (replace and any(replace in arg for arg in args)):
                return True
    return False


def detect_stdin_script(command):
    """Return the interpreter a segment runs on code read from stdin (`python -`,
    `cat x.py | python`, a bare `node`), wrappers removed, else None. A run that
    xargs or find -exec adds arguments to isn't one: those can name the script."""
    for run in _program_runs(command):
        program = _program(run.tokens[0])
        if not run.appended and program in ('python', 'python3', 'py', 'node'):
            if classify_interpreter_call(join(run.tokens), program)[0] == 'stdin':
                return program
    return None


def _program_runs(command):
    """Each program `command` runs, as a wrappers.Run: what a segment's wrapper
    launches, else the segment itself, past any shell keywords."""
    for seg in command_segments(command):
        tokens = shell_tokenize(seg.strip())
        runs = unwrap(tokens)
        if runs is None:
            tokens = strip_command_prefixes(tokens)
            runs = unwrap(tokens)
        if runs is None:
            runs = [Run(tokens, False, ())] if tokens else []
        yield from runs or []


def detect_shell_script(command):
    """Return the .sh file a segment runs directly or through bash/sh, else None."""
    for seg in command_segments(command):
        tokens = shell_tokenize(seg.strip())
        if not tokens:
            continue
        if tokens[0].lower().endswith('.sh'):
            return tokens[0]
        if tokens[0] in ('bash', 'sh'):
            operand = next((t for t in tokens[1:] if not t.startswith('-')), '')
            if operand.lower().endswith('.sh'):
                return operand
    return None


def detect_own_batch_file(command):
    """Return the scratch batch file a segment runs, else None.

    Scratch means a file directly in a `.tmp` folder, where Claude writes its
    own scripts, so it can be a Python script instead. A batch file deeper
    under `.tmp` belongs to something unpacked or cloned there (a venv, a
    downloaded tool, a repo) and prompts like any other. A bare name is looked
    up on PATH, so it is never scratch."""
    for seg in command_segments(command):
        tokens = shell_tokenize(seg.strip())
        while tokens and re.match(r'^\w+=', tokens[0]):
            tokens = tokens[1:]
        if not tokens or not tokens[0].lower().endswith(('.cmd', '.bat')):
            continue
        path = tokens[0]
        if '/' not in path and '\\' not in path:
            continue
        folder = os.path.dirname(os.path.normpath(resolve_against_cwd(path)))
        if os.path.basename(folder).lower() == '.tmp':
            return path
    return None


def detect_cloud_batch_spelling(command):
    """Return the bare tool name when a segment runs a cloud, container,
    infrastructure, or database CLI (a tool with a spec in `cloud.CLOUD_SPECS`)
    through its batch-file spelling (`gcloud.cmd`, or a full path ending in
    `az.cmd`), else None.

    A batch file always prompts, since `&` chains, `%`-expansion and `call`
    hide what it runs, while the bare name (`gcloud`) finds the same wrapper
    on PATH and is judged by the tool's subcommand rules. Asking for the bare
    name lets a read-only call pass, and a call the rules refuse still
    prompts there. A wrapper's command (`timeout 5 gcloud.cmd ...`) is read
    the same way. A relative path (`.tmp/az.cmd`, `./scripts/az.cmd`)
    is the project's own script, so it is left to the own-batch-file check
    and the normal prompt."""
    for words in _launched_runs(command):
        word = words[0]
        if word.lower().endswith(('.cmd', '.bat')) and not _is_relative_path(word):
            name = cloud_tool_name(word)
            if name:
                return name
    return None


def _launched_runs(command):
    """The words of each program `command` runs: each segment past its
    assignments and shell keywords, or what its wrapper launches."""
    for seg in command_segments(command):
        text = split_leading_assignments(seg.strip().lstrip('({'))[1]
        tokens = strip_command_prefixes(shell_tokenize(text))
        runs = unwrap(tokens)
        for words in [run.tokens for run in runs] if runs else [tokens]:
            if words:
                yield words


def _is_relative_path(word):
    return ('/' in word or '\\' in word) and ':' not in word and not word.startswith(('/', '\\', '~'))


def detect_cmd_c(command):
    """Return the first word of the command line a segment hands to `cmd /c`
    or `cmd //c` ('' when none can be read), else None.

    `cmd` counts in any case, with or without `.exe`, by bare name or full
    path, run directly or by a wrapper. A relative path (`./tools/cmd`) is the
    project's own program."""
    for words in _launched_runs(command):
        if _program(words[0]) != 'cmd' or _is_relative_path(words[0]):
            continue
        for i, word in enumerate(words[1:], 1):
            if word.lower() in ('/c', '//c'):
                line = words[i + 1].split() if i + 1 < len(words) else []
                return line[0].lower() if line else ''
    return None


def detect_output_redirection(command):
    """True if a redirection writes a file other than /dev/null
    (`Redirection.writes_file` in shell.py says which do), in the command or
    in a process substitution inside it. A redirection with no target
    leaves its segment to the trust check, which prompts on it."""
    for seg in split_segments(command):
        for redirection in find_redirections(seg) or []:
            if redirection.writes_file() and redirection.word() != '/dev/null':
                return True
        if any(detect_output_redirection(body) for body in process_substitution_bodies(seg)):
            return True
    return False


def detect_input_redirection(command):
    for seg in split_segments(command):
        tok = ShellTokenizer(seg)
        while not tok.at_end():
            if tok.consume_escape():
                continue
            if tok.update_quote_state():
                tok.advance()
                continue
            if not tok.in_quotes() and tok.peek() == '<':
                nxt = tok.peek(1)
                if nxt == '<':
                    tok.advance(3 if tok.peek(2) == '<' else 2)
                    continue
                if nxt == '(':
                    tok.advance(2)
                    continue
                prev = tok.pos - 1
                if prev >= 0 and seg[prev].isdigit():
                    tok.advance()
                    continue
                return True
            tok.advance()
    return False


def detect_function_definition(command):
    """Return the defined name if a segment defines a shell function
    (`name() { ... }` or `function name { ... }`), else None. Function
    definitions can't be statically validated - a function can shadow any
    real command, so the hook can't confirm what actually runs."""
    for seg in split_segments(command):
        stripped = seg.strip()
        m = re.match(r'^(\w+)\s*\(\)\s*\{', stripped)
        if m:
            return m.group(1)
        m = re.match(r'^function\s+(\w+)\s*(?:\(\))?\s*\{', stripped)
        if m:
            return m.group(1)
    return None


def detect_cd_cwd_prefix(command):
    """True when a command opens with a `cd` to the working directory (any
    spelling, `.` included) joined to the next command by `&&` or `;`. A
    redirection after the target (`cd . 2>/dev/null;`) doesn't hide it: the
    cd still does nothing."""
    cwd = os.environ.get('CLAUDE_CWD', os.getcwd())
    command = command.strip()
    raw = split_segments(command)[0]
    if not re.match(r'\s*(?:&&|;)', command[len(raw):]):
        return False
    m = re.fullmatch(r'cd\s+("([^"]+)"|\'([^\']+)\'|(\S+))',
                     (strip_redirections(raw) or raw).strip())
    if not m:
        return False
    target = m.group(2) or m.group(3) or m.group(4)
    return names_cwd(target, cwd)


def names_cwd(target, cwd):
    """Equal both ways, so any spelling of the working directory (`.`, /c/...) passes."""
    return (path_under(target, cwd) and
            path_under(cwd, resolve_against_cwd(target), resolve_cwd=False))


def detect_cd_compound(command):
    """Return the target of a cd, pushd or popd anywhere in a command with
    more commands after it, unless it names the current working directory:
    first, after another command, inside a group, or joined by `||` or a pipe.
    Every path check judges relative paths against the working directory, so a
    cd would make them judge the wrong folder."""
    cwd = os.environ.get('CLAUDE_CWD', os.getcwd())
    segments = [seg for seg in command_segments(command) if seg.strip()]
    for seg in segments[:-1]:
        text = seg.strip().lstrip('({').strip()
        # A keyword or `builtin` in front still runs the cd. `time` is left to
        # the wrapper check below, which also steps over its options.
        words = text.split()
        while words and (words[0] in SHELL_BODY_KEYWORDS - {'time'} or words[0] == 'builtin'):
            words = words[1:]
        text = ' '.join(words)
        # A cd run through a wrapper (`time -p cd`, `\command -- cd`) changes
        # folder too; its target isn't read.
        runs = unwrap(shell_tokenize(text))
        if runs and any(run.tokens[0] in CD_WORDS for run in runs):
            return text
        # The command word unquoted, as bash reads it: "cd" and \cd are cd too.
        word, rest = (re.split(r'\s', text, maxsplit=1) + [''])[:2]
        word = (shell_tokenize(word) or [''])[0]
        if word not in CD_WORDS:
            continue
        # pushd and popd with no folder switch to one on the directory stack.
        if word != 'cd' and not rest.strip():
            return word
        # A target read raw, so an unquoted C:\... keeps its backslashes. Any
        # option or extra word means the target can't be read, so it counts as
        # another folder.
        m = re.fullmatch(r'\s*(?:("([^"]+)"|\'([^\']+)\'|([^\s-]\S*)))?\s*', rest)
        if not m:
            return rest.strip()
        target = m.group(2) or m.group(3) or m.group(4) or '~'
        if not names_cwd(target, cwd):
            return target
    return None


def detect_variable_assignment(command):
    segments = command_segments(command)
    for i, seg in enumerate(segments):
        seg = seg.strip()
        m = re.match(r'^(\w+)=', seg)
        if m:
            if i + 1 < len(segments):
                return m.group(1)
            rest = strip_var_assignment(seg)
            if rest and rest != seg:
                return m.group(1)
    return None


def detect_simple_expansion(command):
    """Return the name of the first `$NAME` outside single quotes that isn't a
    standard bash variable, or None. A lowercase name counts (`$top` in a quoted
    URL): bash expands it to nothing when unset, so the program receives
    different text from what is written. `\\$name` or single quotes pass."""
    tok = ShellTokenizer(command)
    while not tok.at_end():
        if tok.consume_escape():
            continue
        if tok.update_quote_state():
            tok.advance()
            continue
        if not tok.in_single and tok.peek() == '$':
            nxt = tok.peek(1)
            if nxt in ('(', '{', '?', '#', '@', '*', '!', '-', '$'):
                tok.advance()
                continue
            m = SIMPLE_VAR_PATTERN.match(command[tok.pos + 1:])
            if m and m.group(1) not in STANDARD_BASH_VARS:
                return m.group(1)
        tok.advance()
    return None


_POSITIONAL = re.compile(r'\$(?:[1-9](?:[\d.,]*\d)?|0[\d.,]*\d)')


def detect_positional_expansion(command):
    """Return the first text outside single quotes that looks literal but that
    bash replaces: `$<digit>` with the rest of its number (`$195.95`), or
    `$[`, else None. A tool call starts with no positional parameters, so unless
    the command assigns them with `set --`, a literal amount arrives mangled. A
    bare `$0` passes: it names the running shell. `$[...]` is bash's old
    arithmetic, so a double-quoted regex `"$[0-9]"` reaches the program as `-9`."""
    assigns_positionals = False
    for seg in command_segments(command):
        words = strip_command_prefixes(shell_tokenize(seg.strip().lstrip('({')))
        if words[:1] == ['set'] and '--' in words:
            assigns_positionals = True
    tok = ShellTokenizer(command)
    while not tok.at_end():
        if tok.consume_escape():
            continue
        if tok.update_quote_state():
            tok.advance()
            continue
        if not tok.in_single:
            if command.startswith('$$', tok.pos):  # the shell's PID; what follows is literal
                tok.advance(2)
                continue
            if command.startswith('$[', tok.pos):
                return '$['
            match = None if assigns_positionals else _POSITIONAL.match(command, tok.pos)
            if match:
                return match.group()
        tok.advance()
    return None


def _blank_quoted_text(command):
    """`command` with every character inside single or double quotes, and every
    backslash-escaped pair, replaced by `_`, so a keyword regex sees only
    text the shell reads as syntax. `_` is a word character, so blanked text
    glued to a keyword (`"a"while`) stays one word, as in bash. Newlines stay,
    and the quote characters blank out with the text they enclose."""
    chars = list(command)
    tok = ShellTokenizer(command)
    while not tok.at_end():
        start = tok.pos
        if tok.update_quote_state():
            tok.advance()
            chars[start] = '_'
            continue
        if tok.consume_escape():
            for i in range(start, tok.pos):
                chars[i] = '_' if chars[i] != '\n' else '\n'
            continue
        if tok.in_quotes() and chars[start] != '\n':
            chars[start] = '_'
        tok.advance()
    return ''.join(chars)


# Commands that run a string argument as shell, so a keyword inside quotes is real.
_RUNS_A_STRING = re.compile(
    r'(?<![\w.-])(?:eval|sh|bash|zsh|xargs|watch|ssh|su|trap|parallel|tmux|screen|flock|script|runuser|at)(?![\w.-])')
_COMMENT_START = re.compile(r'(?:^|\s)#')


def detect_complex_bash(command):
    """Return (is_complex, reason) for patterns that belong in a Python script.

    A loop or conditional keyword inside quoted or backslash-escaped text is
    plain text, not a loop, so `note "wait until dinner"` passes. The keywords
    are still read in the raw command when it has an unclosed quote or a `#`
    comment (an apostrophe in a comment throws the quote scan off), or names
    outside quotes a command that runs a string as shell (`eval`, `sh -c`,
    `xargs`, `trap`, ...). A backtick inside double quotes counts as command
    substitution, since bash runs it, so a markdown backtick in a quoted commit
    message blocks."""
    tok = ShellTokenizer(command)
    while not tok.at_end():
        if tok.update_quote_state():
            tok.advance()
            continue
        if tok.consume_escape():
            continue
        if not tok.in_single and tok.peek() == '$' and tok.peek(1) == '(':
            return True, "command substitution $()"
        if not tok.in_single and tok.peek() == '`':
            return True, "backtick command substitution"
        tok.advance()

    unquoted = command
    if not tok.in_quotes() and not _COMMENT_START.search(command):
        blanked = _blank_quoted_text(command)
        if not _RUNS_A_STRING.search(blanked):
            unquoted = blanked
    if re.search(r'\bfor\s+\w+\s+in\b', unquoted):
        return True, "for loop"
    if re.search(r'\bwhile\s+', unquoted):
        return True, "while loop"
    if re.search(r'\buntil\s+', unquoted):
        return True, "until loop"
    if re.search(r'\bif\s+(\[|\[\[|test\b)', unquoted):
        return True, "if conditional"

    for segment in split_segments(command):
        pipes = 0
        st = ShellTokenizer(segment)
        while not st.at_end():
            if st.update_quote_state():
                st.advance()
                continue
            if st.consume_escape():
                continue
            if not st.in_quotes() and st.peek() == '|' and st.peek(1) != '|':
                pipes += 1
            st.advance()
        if pipes >= 3:
            return True, "complex pipeline with 3+ stages"

    for seg in split_segments(command):
        stripped = seg.strip()
        if stripped.startswith('{') and len(stripped) > 1 and stripped[1] in (' ', '\t', '"', "'"):
            return True, "brace command grouping { ... }"

    return False, None


def _expand_variables(word):
    """`word` with its variables expanded as bash does inside double quotes,
    or as it is when bash_words can't tell what it becomes."""
    expanded = bash_words(f'"{word}"') if '$' in word else None
    return expanded[0] if expanded and len(expanded) == 1 else word


def _first_prefix(words, read):
    """What `read` finds in the shortest leading run of `words` it finds anything
    in. `join` drops the quotes that kept a `*`, `[` or brace literal, and such
    a word after the script would leave the whole call unread."""
    return next(filter(None, (read(join(words[:i])) for i in range(2, len(words) + 1))), None)


def _subprocess_in_tmp_python(command):
    """Return the .tmp/ Python script using subprocess that `command` runs,
    however it is launched: by an interpreter or as the program itself,
    directly, through a wrapper, or through `env -C`. Else None."""
    interpreters = ('python', 'python3', 'py')
    filenames = []
    for run in _program_runs(command):
        words = [_expand_variables(word) for word in run.tokens]
        program = _program(words[0])
        if words[0].lower().endswith('.py'):
            filenames.append(words[0])
        elif program in interpreters:
            filenames.append(_first_prefix(words, lambda text: extract_script_filename(text, program)))
    # unwrap doesn't read `env -C`, so that form is found from its `env` word,
    # first in the segment or behind another wrapper.
    for seg in command_segments(command):
        words = strip_command_prefixes(shell_tokenize(seg.strip()))
        if not words or _program(words[0]) not in WRAPPERS:
            continue
        start = next((i for i, word in enumerate(words) if _program(word) == 'env'), None)
        found = None if start is None else _first_prefix(
            list(map(_expand_variables, words[start:])), env_chdir_script)
        if found and found[0] in interpreters:
            filenames.append(found[1].replace('\\', '/'))
    for filename in filenames:
        if filename and ('.tmp/' in filename or '\\.tmp\\' in filename):
            content = read_script_file(filename)
            if content and re.search(r'(?<!\w)subprocess[.\s]', content):
                return filename
    return None


# Commands that legitimately run a plugin's own script straight from the
# cache -- the normal, supported way an installed plugin invokes its tooling.
# Every other command (ls, cat, grep, find, cp, mv, ...) that merely reads or
# operates on a cache path is a case where Claude should redirect at the
# checked-out repo source instead of touching the cache at all.
_PLUGIN_CACHE_INTERPRETER_EXEMPT = {'python', 'python3', 'node'}


def detect_plugin_cache_reference(command):
    """True if a command segment references a path under the installed
    plugin cache (~/.claude/plugins/cache/...) other than running a plugin's
    own script through its interpreter (python/node) -- that's the normal,
    supported way plugins invoke their own tooling and isn't included.
    Everything else (ls, cat, grep, find, cp, mv, ln, touch, chmod, ...)
    against a cache path either hits Claude Code's own "sensitive file"
    confirmation (which this hook can't suppress) or, even where it
    wouldn't, reads stale installed content instead of the checked-out repo
    source. So route around the cache entirely instead of hitting that
    prompt -- or reading the wrong copy -- on every such command against an
    installed plugin."""
    for seg in split_segments(command):
        word = first_word(seg.strip())
        if word and word not in _PLUGIN_CACHE_INTERPRETER_EXEMPT and PLUGIN_CACHE_PATTERN.search(seg):
            return True
    return False


def detect_tool_results_reference(command):
    """True if a command segment names a saved tool-result file (the harness
    saves an oversized tool result under
    ~/.claude/projects/<project>/<session>/tool-results/) or a file the user
    attached to the chat (~/.claude/uploads/). Claude Code shows
    its own confirmation for `~/.claude` paths, so any command line naming one
    (cp, jq, cat, or a python run given it as an argument) prompts however the
    hook decides. A python script in `.tmp/` that opens the path itself never
    names it on the command line, so it runs without a prompt."""
    return any(SAVED_FILE_PATTERN.search(seg) for seg in split_segments(command))


def _expand_home_spelling(token):
    """Turn a leading `$HOME` / `${HOME}` into `~` so path helpers see it."""
    return re.sub(r'^\$\{?HOME\}?(?=/|\\|$)', '~', token)


_WRITERS_ALL_ARGS = {'mkdir', 'touch', 'chmod'}
_WRITERS_DEST_ARG = {'cp', 'mv', 'ln'}
# xxd's options that take the next word as a value, each matched as a whole
# word. The block needs them; the comment on xxd in program_forms.WRITER_SPECS
# says why the approval reads none.
_XXD_VALUED = {
    '-c', '-cols', '-g', '-groupsize', '-l', '-len', '-n', '-name', '-o', '-s', '-seek', '-R',
}


def _xxd_outputs(args):
    positionals = [a for i, a in enumerate(args)
                   if (a == '-' or not a.startswith('-')) and (i == 0 or args[i - 1] not in _XXD_VALUED)]
    return positionals[1:]


def _written_paths(command):
    """Yield (program, destination, sources) for each path a segment creates or
    writes: every argument of mkdir/touch/chmod, the destination of cp/mv/ln
    (the only programs with sources), and the output files of the programs in
    WRITER_SPECS (tee, sort -o, ...). Redirections are blocked on their own."""
    for seg in command_segments(command):
        tokens = strip_command_prefixes(shell_tokenize(split_leading_assignments(seg)[1]))
        while tokens and re.match(r'\w+\+?=', tokens[0]):  # `time VAR=value cp ...`
            tokens = tokens[1:]
        if not tokens:
            continue
        word = first_word(shlex.join(tokens))
        if word in WRITER_SPECS:
            outputs = _xxd_outputs(tokens[1:]) if word == 'xxd' else writer_outputs(word, tokens[1:])[1]
            for path in outputs:
                yield word, _expand_home_spelling(path), []
            continue
        if word not in _WRITERS_ALL_ARGS | _WRITERS_DEST_ARG:
            continue
        args = []
        dest_flag_value = None
        i = 1
        while i < len(tokens):
            t = tokens[i]
            if word == 'mkdir' and t in CWD_FILE_COMMAND_CONFIG['mkdir']['flags_with_args']:
                i += 2
                continue
            if t in ('-t', '--target-directory') and i + 1 < len(tokens):
                dest_flag_value = tokens[i + 1]
                i += 2
                continue
            if t.startswith('--target-directory='):
                dest_flag_value = t.partition('=')[2]
            elif not t.startswith('-'):
                args.append(t)
            i += 1
        args = [_expand_home_spelling(a) for a in args]
        if word in _WRITERS_DEST_ARG:
            if dest_flag_value:
                yield word, _expand_home_spelling(dest_flag_value), args
            elif args:
                yield word, args[-1], args[:-1]
        else:
            for path in args + ([_expand_home_spelling(dest_flag_value)] if dest_flag_value else []):
                yield word, path, []


def detect_claude_jobs_write(command):
    """True if a segment creates or writes a path under the jobs folder of a
    `.claude` config folder (~/.claude/jobs, ~/.claude-backup/jobs; the
    paths _written_paths lists). Claude Code always shows its own confirmation
    for its config folder's paths, so the hook can't suppress it; scratch
    belongs in `.tmp/` instead. is_within_alt_job_tmp_dir paths are exempt."""
    return any(is_within_claude_jobs_dir(dest) and not is_within_alt_job_tmp_dir(dest)
               for _, dest, _ in _written_paths(command))


def detect_stray_root_write(command):
    """The first new folder a `mkdir` would put directly in home or a drive
    root (paths.stray_root_entry), or None."""
    entries = (stray_root_entry(dest) for word, dest, _ in _written_paths(command) if word == 'mkdir')
    return next(filter(None, entries), None)


def detect_loose_project_file_write(command):
    """True if a segment would create a file directly in a Claude project
    folder (paths.is_new_loose_project_file), the Bash side of the same block
    on Write/Edit. A destination that is an existing folder is judged by the
    file each source would become in it. mkdir and copied folders make folders,
    which this leaves alone, and a folder an earlier mkdir in the command makes,
    its parents included, counts as existing."""
    made = set()
    for word, dest, sources in _written_paths(command):
        if word == 'mkdir':
            folder = dest.rstrip('/\\')
            while folder and folder not in made:
                made.add(folder)
                folder = os.path.dirname(folder)
        if word in ('mkdir', 'chmod'):
            continue
        files = [s for s in sources if s.rstrip('/\\') not in made and not is_folder(s)]
        if sources and not files:
            continue
        targets = [dest]
        if sources and (dest.rstrip('/\\') in made or is_folder(dest)):
            targets = [os.path.join(dest, os.path.basename(s.rstrip('/\\'))) for s in files]
        if any(is_new_loose_project_file(t) for t in targets):
            return True
    return False


def detect_home_temp_folder_copy(command):
    """The destination of a cp/mv that lands in a temp-named folder directly
    under home (~/sc-tmp, ~/tmp), else None. Scratch belongs in `.tmp/`, which
    needs no approval. A trusted location (~/.tmp, a git work tree) is left
    alone."""
    for word, dest, _ in _written_paths(command):
        if word not in ('cp', 'mv'):
            continue
        name = first_name_under_home(dest)
        if name and looks_like_temp_file_by_name(name) and not is_in_trusted_location(dest):
            return dest
    return None


_GLOBAL_CLAUDE_MD_READERS = {
    'cat', 'head', 'tail', 'less', 'more', 'grep', 'egrep', 'fgrep', 'rg', 'wc',
    'sed', 'awk', 'nl', 'tac', 'bat', 'sort', 'uniq', 'cut', 'tee', 'strings', 'xxd', 'od',
}


def detect_global_claude_md_read(command):
    """True if a reader segment's argument resolves to exactly the global
    ~/.claude/CLAUDE.md (any `~`, `$HOME`, MSYS or Windows spelling). Those
    instructions are already in context, and the path also trips Claude Code's
    own `~/.claude` confirmation. Project CLAUDE.md files and other files
    under ~/.claude are left alone."""
    target = normalize_path_cross_platform('~/.claude/CLAUDE.md')
    for seg in split_segments(command):
        word = first_word(seg.strip())
        if word not in _GLOBAL_CLAUDE_MD_READERS:
            continue
        # A file opened as input counts as an argument here: `cat 0< FILE` reads FILE too.
        targets = [w for r in find_redirections(seg) or [] if r.operator in ('<', '<>')
                   for w in shell_tokenize(r.target)]
        for t in shell_tokenize(seg.strip())[1:] + targets:
            if t.startswith('-'):
                continue
            if normalize_path_cross_platform(resolve_against_cwd(_expand_home_spelling(t))) == target:
                return True
    return False


_FIND_LEADING_OPTS = {'-H', '-L', '-P', '-D', '-O', '--'}


def _is_wide_find_root(path):
    """True for `/`, a drive root (`/c`, `C:/`), /proc, /cygdrive, or home
    (`~`, or its expanded Windows or MSYS spelling). A wildcard path is wide
    when it takes everything in one of those (`~/*`), or can match one of them
    or a folder above home (`/c*`, `/c/Users/*`)."""
    p = path.replace('\\', '/').rstrip('/').lower()
    home = os.path.expanduser('~').replace('\\', '/').rstrip('/').lower()
    homes = (home, re.sub(r'^([a-z]):', r'/\1', home))
    if '*' not in p and '?' not in p:
        return (p in ('', '~', '$home', '/proc', '/cygdrive', *homes)
                or bool(re.fullmatch(r'/[a-z]|[a-z]:', p)))
    parts = p.split('/')
    # A lone `*` is relative to the working directory, so it has no parent to judge.
    takes_all = '*' in parts[-1] and not parts[-1].lstrip('.').strip('*?')
    if len(parts) > 1 and takes_all and _is_wide_find_root('/'.join(parts[:-1])):
        return True
    if parts[0] == '~':
        parts = homes[1].split('/') + parts[1:]
    wide = ['/proc', '/cygdrive'] + [f'/{drive}' for drive in string.ascii_lowercase]
    for spelled in homes:
        above = spelled.split('/')
        wide += ['/'.join(above[:n]) for n in range(2, len(above) + 1)]
    return any(len(names) == len(parts) and all(map(fnmatch.fnmatchcase, names, parts))
               for names in (folder.split('/') for folder in wide))


def detect_unbounded_wide_find(command):
    """True if a `find` segment starts at a wide root (`_is_wide_find_root`)
    and carries no -maxdepth. In Git Bash `/` also
    holds /proc, which exposes the whole Windows registry (three times over)
    and loops back into every drive, so such a walk runs for hours -- and
    when the Bash tool times out or a downstream `head` exits, find.exe is
    orphaned rather than killed and keeps a core pinned long after the
    session ends. A bounded find (a repo path, or any -maxdepth) is left
    alone."""
    for seg in command_segments(command):
        tokens = shell_tokenize(seg.strip())
        if not tokens or _program(tokens[0]) != 'find' or '-maxdepth' in tokens:
            continue
        i = 1
        while i < len(tokens) and (tokens[i] in _FIND_LEADING_OPTS or tokens[i].startswith('-O')):
            i += 2 if tokens[i] == '-D' else 1
        roots = []
        while i < len(tokens) and not tokens[i].startswith(('-', '(', '!', '\\(')):
            roots.append(tokens[i])
            i += 1
        if any(_is_wide_find_root(r) or _is_wide_find_root(_expand_variables(r)) for r in roots):
            return True
    return False


GH_API_CONTENTS_PATTERN = re.compile(r'/?repos/[^\s/]+/[^\s/]+/contents/')


def detect_gh_api_contents_write(command):
    """True if a `gh api` call writes (PUT or DELETE) to the GitHub Contents
    API (repos/.../contents/...) -- editing a file's bytes directly through
    the API instead of cloning the repo and using normal file tools. Per
    the git-workflow skill ("Writing files to other repos"), this is
    always the wrong mechanism, so it's blocked outright rather than left to
    the approve-layer's reversibility check -- there's no version of this
    endpoint call that should go through, only a different way to make the
    same edit."""
    return any(method in ('PUT', 'DELETE') and GH_API_CONTENTS_PATTERN.search(endpoint)
               for method, endpoint in _gh_api_calls(command))


def detect_gh_api_comment_post(command):
    """True if a `gh api` call POSTs a top-level comment on an issue or pull
    request (repos/.../issues/<n>/comments). `gh pr comment` and `gh issue
    comment` post the same comment under a name that says what it does, and
    the transcript check approves them when Russell asked for the comment,
    so the hand-built call is blocked with a pointer to them."""
    return any(method == 'POST' and GH_ISSUE_COMMENTS_PATTERN.fullmatch(gh_api_path(endpoint))
               for method, endpoint in _gh_api_calls(command))


def _gh_api_calls(command):
    """Each `gh api` segment as (its method, its endpoint), read the way gh does."""
    for seg in command_segments(command):
        tokens = shell_tokenize(seg.strip())
        if len(tokens) < 3 or tokens[0] != 'gh' or tokens[1] != 'api':
            continue
        parsed = parse_gh_api(tokens[2:])
        if parsed:
            yield parsed[0], parsed[1]


GLAB_DRAFT_NOTES_PATTERN = re.compile(r'merge_requests/[^\s/]+/draft_notes\b')
# The endpoints that post a comment (POST) or edit one (PUT): a merge
# request's or an issue's notes, and a new discussion or a reply in one.
_GLAB_NOTE = r'/?projects/[^\s/]+/(?:merge_requests|issues)/\d+/(?:discussions/[^\s/]+/)?notes'
GLAB_NOTE_WRITES = {
    'POST': re.compile(rf'{_GLAB_NOTE}|/?projects/[^\s/]+/(?:merge_requests|issues)/\d+/discussions'),
    'PUT': re.compile(rf'{_GLAB_NOTE}/\d+'),
}
_GLAB_WRITE_FLAGS = {'-f', '-F', '--field', '--raw-field', '--input'}
_GLAB_MR_ENDPOINT = re.compile(r'/?projects/[\w%.:-]+/merge_requests/\d+/?')


def _glab_api_calls(command):
    """Each `glab api` segment as (its words after `glab api`, the method it names or None)."""
    for seg in command_segments(command):
        tokens = shell_tokenize(seg.strip())
        if len(tokens) < 3 or tokens[0] != 'glab' or tokens[1] != 'api':
            continue
        method = None
        for i, t in enumerate(tokens[2:], 2):
            if t in ('-X', '--method') and i + 1 < len(tokens):
                method = tokens[i + 1].upper()
            elif t.startswith('--method='):
                method = t[9:].upper()
            elif t.startswith('-X') and len(t) > 2:
                method = t[2:].upper()
        yield tokens[2:], method


def detect_glab_api_draft_note_write(command):
    """True if a `glab api` call writes to a merge request's draft_notes
    endpoint (any method but GET/HEAD, or a field flag that implies POST).
    `glab mr note draft create` adds the same pending review comment under a
    name that says what it does, so the hook approves that form and asks for
    it in place of a hand-built API call."""
    for args, method in _glab_api_calls(command):
        if not any(GLAB_DRAFT_NOTES_PATTERN.search(t) for t in args):
            continue
        writes = any(t in _GLAB_WRITE_FLAGS for t in args)
        if method not in ('GET', 'HEAD') and (method is not None or writes):
            return True
    return False


def detect_glab_api_note_write(command):
    """True if a `glab api` call posts or edits a comment on a merge request
    or an issue (GLAB_NOTE_WRITES; a field with no method is a POST). The
    transcript check approves `glab mr note create` and `glab issue note` when
    Russell asked for the comment, so the hand-built call is blocked with a
    pointer to the CLI commands (the message in `enforce_bash`). A delete, a
    thread resolve, and an emoji reaction have other endpoints, so they
    prompt."""
    for args, _ in _glab_api_calls(command):
        parsed = parse_glab_api(args)
        pattern = parsed and GLAB_NOTE_WRITES.get(parsed[0])
        if pattern and pattern.fullmatch(parsed[1].split('?')[0].rstrip('/')):
            return True
    return False


def detect_glab_api_mr_edit(command):
    """True if a `glab api` segment sends a PUT or PATCH to one merge request
    (projects/<id>/merge_requests/<iid>), the call that edits its description,
    title, assignees, or state. The request body comes from `--input` or fields
    the hook can't read as one set of changes, while `glab mr update` names
    each change as a flag, so the edit is blocked with a pointer to it. Other
    endpoints under the merge request (notes, merge, rebase) are not matched."""
    return any(method in ('PUT', 'PATCH') and any(_GLAB_MR_ENDPOINT.fullmatch(t) for t in args)
               for args, method in _glab_api_calls(command))


_GLAB_MR_NOTE_SUBCOMMANDS = {'create', 'delete', 'draft', 'list', 'reopen', 'resolve', 'update'}


def detect_glab_mr_note_bare(command):
    """True if a `glab mr note` call posts a comment with `-m`/`--message`
    and names no subcommand. glab runs that bare form as `glab mr note
    create`, but the hook's approval-on-Russell's-word check and its
    quick-action refusal cover only the spelled-out `create`, so the bare form
    would prompt unchecked; it is blocked with a pointer to `create`. A call
    with `--resolve` or `--unresolve` manages a thread and is left alone, as
    is any call that names a subcommand."""
    for words in _runs_of(command, 'glab'):
        if words[1:3] != ['mr', 'note'] or words[3:4] and words[3] in _GLAB_MR_NOTE_SUBCOMMANDS:
            continue
        rest = words[3:]
        if any(t in ('--resolve', '--unresolve') for t in rest):
            continue
        if any(t == '-m' or t.startswith('--message') or (t.startswith('-m') and not t.startswith('--'))
               for t in rest):
            return True
    return False


def detect_glab_mr_update_dash_description(command):
    """True if a `glab mr update` takes its description from `-`. `-d -` and
    `--description -` open an editor, and `--description-file -` reads stdin,
    which the hook can't check for a quick action. `--description-file` with a
    `.tmp` file sends the same text in a form the `glab mr update` entry in
    `GLAB_COMMANDS` approves, so the call is blocked with a pointer to it."""
    for words in _runs_of(command, 'glab'):
        if words[1:3] != ['mr', 'update']:
            continue
        options, _ = split_options(words[3:], GLAB_COMMANDS[('mr', 'update')].values)
        if any(name in ('-d', '--description', '--description-file') and value == '-'
               for name, value in options):
            return True
    return False


def detect_tofu_by_path(command):
    """True if a segment runs `tofu` or `terraform` by a path that is neither a
    trusted location nor an admin-only folder. The hook's rules for the tool
    apply to the bare name, and a folder that is not admin-only could hold any
    program under that name, so the path is blocked with a request for the
    bare name, which resolves through PATH."""
    for seg in command_segments(command):
        if _program(command_token(seg)) in ('tofu', 'terraform') and runs_unvetted_copy(seg):
            return True
    return False


def detect_tofu_show_json(command):
    """True if a segment runs `tofu` or `terraform` with `show` and `-json`.
    The JSON form prints every sensitive value in plaintext, so it would put
    secrets in the session's context, and a prompt asks Russell to judge a plan
    he can't read for secrets. The call is blocked with a pointer to
    tools/tofu_plan_view.py, which prints the same plan with each value the plan
    marks sensitive replaced."""
    return any('show' in words and '-json' in words for words in _tofu_calls(command))


def _tofu_calls(command):
    """The words of each segment that runs `tofu` or `terraform`."""
    for seg in command_segments(command):
        if _program(command_token(seg)) in ('tofu', 'terraform'):
            yield bash_words(seg) or seg.split()


def detect_tofu_plan_state_flags(command):
    """True if a `tofu` or `terraform` `plan` passes `-state-out` or `-backup`.
    A plan saves no state, so the same call without them shows the same plan. `-state-out` also makes the plan create and
    lock a file at that path, which an interrupted run can overwrite. A call with
    either flag is blocked with a request to drop it."""
    return any(_tofu_subcommand(words) == 'plan'
               and any(w.partition('=')[0] in TOFU_STATE_WRITE_FLAGS for w in words)
               for words in _tofu_calls(command))


def _tofu_subcommand(words):
    """The first non-flag word after `tofu` or `terraform` in `words`."""
    after = itertools.dropwhile(lambda w: _program(w) not in ('tofu', 'terraform'), words)
    next(after, None)
    return next((w for w in after if not w.startswith('-')), None)


_GIT_VALUE_GLOBALS = {'-C', '-c', '--git-dir', '--work-tree', '--namespace'}
_STAGE_FLAGS = {'--ours', '--theirs', '-2', '-3'}
_WHOLE_TREE = {'.', './', ':/'}


def detect_checkout_stage_whole_tree(command):
    """True if a `git checkout` segment, with or without `-C <dir>`, takes one
    side of a conflict (`--ours`, `--theirs`) for the whole tree (`-- .`).
    That overwrites the hand-resolved text of every conflicted file at once,
    with nothing committed to get it back. The same call naming each
    conflicted file (`git diff --name-only --diff-filter=U` lists them) is
    judged by the git spec, so this is blocked with a pointer to that form.

    A call acting in a trusted location (a temp folder or a git work tree, by
    `-C` or the working directory) is left to the git spec, which allows it
    there, as it does `git reset --hard`."""
    for seg in command_segments(command):
        tokens = shell_tokenize(seg.strip())
        if not tokens or tokens[0] != 'git':
            continue
        i = 1
        folder = os.environ.get('CLAUDE_CWD', os.getcwd())
        while i < len(tokens) and tokens[i].startswith('-'):
            if tokens[i] == '-C' and i + 1 < len(tokens):
                folder = os.path.join(folder, os.path.expanduser(tokens[i + 1]))
            i += 2 if tokens[i] in _GIT_VALUE_GLOBALS else 1
        if i >= len(tokens) or tokens[i] != 'checkout':
            continue
        rest = tokens[i + 1:]
        before = rest[:rest.index('--')] if '--' in rest else rest
        after = rest[rest.index('--') + 1:] if '--' in rest else []
        if _STAGE_FLAGS & set(before) and _WHOLE_TREE & set(after) and not is_in_trusted_location(folder):
            return True
    return False


_TRELLO_API_HOST = 'api.trello.com'
_CURL_BODY_FLAGS = {
    '-d', '--data', '--data-raw', '--data-binary', '--data-urlencode',
    '-F', '--form', '--form-string', '-T', '--upload-file', '--json',
}


def detect_raw_trello_write(command):
    """True if a curl segment writes to the Trello REST API (api.trello.com) --
    a POST/PUT/DELETE/PATCH, or any request carrying a body that defaults the
    method off GET. A raw write to Trello is always the wrong mechanism: every
    card/comment/label/checklist/list mutation goes through the `trello` skill's
    trello_utils.py, which owns the credentials, base URL, bounded timeout, and
    read-after-write verification. So it's blocked outright with a pointer to
    that path, the same way a `gh api` Contents write is. A plain GET read to
    api.trello.com is left alone -- lower stakes, and it still auto-approves."""
    for seg in command_segments(command):
        tokens = shell_tokenize(seg.strip())
        if not tokens or tokens[0] != 'curl':
            continue
        if not any(_TRELLO_API_HOST in t for t in tokens):
            continue
        method = None
        has_body = False
        for i, t in enumerate(tokens[1:], 1):
            if t in ('-X', '--request') and i + 1 < len(tokens):
                method = tokens[i + 1].upper()
            elif t.startswith('-X') and len(t) > 2:
                method = t[2:].upper()
            elif t == '-d' or t.startswith('--data') or t in _CURL_BODY_FLAGS:
                has_body = True
        if method in ('POST', 'PUT', 'DELETE', 'PATCH') or (has_body and method != 'GET'):
            return True
    return False


def detect_spec_block(command):
    """The block message the shape engine gives a call to a program with a
    spec (engine.py), or None. Each segment is read as the words bash hands
    over, and a wrapper's command (`timeout 5 git ...`) is read from those
    same words. A call counts as alone only when it is the whole command,
    unwrapped. A segment whose words turn on a substitution or variable is
    split as written, for engine.spelling_block."""
    segments = command_segments(command)
    for seg in segments:
        text = (strip_redirections(split_leading_assignments(seg)[1]) or seg).strip()
        words = engine.segment_words(text)
        readable = words is not None
        words = strip_command_prefixes(words if readable else shell_tokenize(text))
        if not words:
            continue
        if _program(words[0]) in engine.PROGRAMS:
            runs, alone = [words], len(split_segments(command, process_substitution=True)) == 1
        else:
            runs, alone = [run.tokens for run in unwrap(words) or []], False
        for run in runs:
            if run and _program(run[0]) in engine.PROGRAMS:
                message = engine.spelling_block(run, alone, readable)
                if message:
                    return message
    return None


def _split_env_chdir(tokens):
    """(DIR, the command's words) for `env -C DIR command` or `env --chdir`,
    else ('', tokens)."""
    if len(tokens) > 2 and _program(tokens[0]) == 'env':
        return split_chdir_option(tokens[1:]) or ('', tokens)
    return '', tokens


def detect_env_chdir_pr_create(command):
    """True if a segment runs `gh pr create` through `env -C DIR`. The hook
    reads relative paths from the working directory, so it doesn't approve gh
    in another folder, and `gh pr create` needs no folder change: `--head`
    names the branch and `--repo` the repository."""
    for seg in command_segments(command):
        folder, words = _split_env_chdir(
            strip_command_prefixes(shell_tokenize(split_leading_assignments(seg)[1])))
        if not folder or not words or _program(words[0]) != 'gh':
            continue
        start = _gh_find_group(words)[0]
        if words[start:start + 2] in (['pr', 'create'], ['pr', 'new']):
            return True
    return False


_NODE_REPORT_FLAG = '--test-reporter-destination'


def detect_node_report_outside(command):
    """Return the path if a segment gives `node` a test report destination
    outside the places a command may write (commands._dest_allowed), else None.
    Node overwrites that file. A relative path under `env -C DIR` is judged
    from DIR."""
    for seg in command_segments(command):
        folder, tokens = _split_env_chdir(
            strip_command_prefixes(shell_tokenize(split_leading_assignments(seg)[1])))
        runs = unwrap(tokens)
        for words in [run.tokens for run in runs] if runs else [tokens]:
            if not words or _program(words[0]) != 'node':
                continue
            for i, word in enumerate(words[1:], 1):
                flag, has_value, value = word.partition('=')
                if flag != _NODE_REPORT_FLAG:
                    continue
                if not has_value:
                    value = words[i + 1] if i + 1 < len(words) else ''
                value = _expand_home_spelling(value)
                if value in ('', 'stdout', 'stderr', '/dev/stdout', '/dev/stderr'):
                    continue
                if not _dest_allowed(os.path.join(os.path.expanduser(folder), os.path.expanduser(value))):
                    return value
    return None


def detect_env_chdir_rewrite(command):
    """Return a block message for the first `env -C DIR` call, behind other
    wrappers too, that does the same job in a form the hook approves, else None:
    `git` takes the folder as its own `-C`, and a `python` or `node` script
    runs under `env -C` only when neither DIR nor the script path has a `..`
    (`is_env_chdir_safe` in `scripts.py`). Any other call is left to the
    approval check."""
    for seg in command_segments(command):
        words = strip_command_prefixes(shell_tokenize(split_leading_assignments(seg)[1]))
        while words and (program := _program(words[0])) in WRAPPERS:
            found = split_chdir_option(words[1:]) if program == 'env' else None
            if found:
                folder, run = found
                target = run[0] if run else ''
                if target in ('git', 'git.exe'):
                    return (f'BLOCKED: `env -C {folder} git ...` runs git in another folder, which git does '
                            'itself. Re-send it as `git -C <folder> ...`, with the folder quoted as you had it.')
                if target in ('node', 'python', 'python3', 'py'):
                    script = extract_script_filename(shlex.join(run), target)
                    if script and (has_parent_part(folder) or has_parent_part(script)):
                        return (f'BLOCKED: `env -C {folder} {target} {script}` has `..` in a path, which a '
                                'link could make land elsewhere than the text says. Re-send it with `env` as '
                                'the first word, and give the full path of the script and of the folder after '
                                '`-C`, with no `..` in either.')
                break
            options = wrapper_options(program, words)
            if options is None:
                break
            words = words[options[0]:]
    return None


_CLAUDE_LAUNCH_FLAGS = {
    '-p', '--print', '--bg', '--background', '--allowedTools', '--allowed-tools',
    '--dangerously-skip-permissions', '--allow-dangerously-skip-permissions',
}


def _runs_of(command, program):
    """The words of each run of `program` in `command`, wrappers removed."""
    return (words for words in _launched_runs(command) if _program(words[0]) == program)


_GIT_DIR_OF_A_CHECKOUT = re.compile(r'GIT_DIR=(?:.*[/\\])?\.git(?:[/\\]worktrees[/\\][^/\\]+)?[/\\]?$')


def detect_git_dir_script(command):
    """True if a python or node script that runs unread is given `GIT_DIR`
    naming a checkout's git folder (`.git`, or a linked worktree's
    `.git/worktrees/<name>`): through `env` behind any wrappers, as a leading
    assignment, or by an earlier `export`. `env -C <checkout>` points the script
    at that checkout in a form the hook approves. Another variable beside it in
    `env` or before the program leaves the call to prompt, since that rewrite
    would drop it (a `GIT_WORK_TREE` would change the tree git acts on)."""
    exported = False
    for seg in command_segments(command):
        tokens = shell_tokenize(seg.strip())
        if tokens[:1] == ['export']:
            exported = exported or any(map(_GIT_DIR_OF_A_CHECKOUT.match, tokens[1:]))
            continue
        assigned = itertools.takewhile(lambda token: re.match(r'\w+=', token), tokens)
        assigned = list(assigned)
        for run in _program_runs(split_leading_assignments(seg)[1]):
            given = [*assigned, *run.env_set]
            if ((given or exported) and all(map(_GIT_DIR_OF_A_CHECKOUT.match, given))
                    and not run.appended and is_unread_script_call(join(run.tokens))):
                return True
    return False


def detect_py_spy_module(command):
    """True if python or py runs `-m py_spy`. The py-spy package installs a
    program and no Python module, so the call fails as written, with any
    arguments, ones xargs adds included. The `py` launcher's version word
    (`py -3`) is dropped first, since `classify_interpreter_call` doesn't read
    it."""
    for run in _program_runs(command):
        program, words = _program(run.tokens[0]), list(run.tokens)
        if program not in ('python', 'python3', 'py'):
            continue
        if program == 'py' and re.fullmatch(r'-(\d[\d.-]*|V:.+)', ''.join(words[1:2])):
            words = [words[0], *words[2:]]
        kind, value = classify_interpreter_call(join(words), program)
        if kind == 'module' and value[0] == 'py_spy':
            return True
    return False


_BARE_PROGRAM_NAME = re.compile(r'^[\w.+-]+$')


def detect_full_path_program(command):
    """Return `(path, name)` for the first segment that runs a program by a path
    when its bare name, looked up on PATH, runs that same file, else None.

    The bare name is judged by its own rules, while a path into a folder any
    program running as the user can write can't be told from a planted file
    (`is_admin_only_program` in `paths.py`), so the path prompts, or runs
    unjudged where the rules trust the folder. Asking for the bare name sends
    the same program through the rules built for it, with nothing lost.
    Only a program with no extension or `.exe` counts (a script or batch file
    has its own rules), and PATH is searched without the working directory,
    as bash does."""
    search = os.environ.get('PATH', '')
    for seg in command_segments(command):
        token = command_token(seg.strip())
        if not token or token == ASSIGNMENT_ONLY or not re.search(r'[/\\]', token):
            continue
        base = re.split(r'[/\\]', token)[-1]
        name = base[:-4] if base.lower().endswith('.exe') else base
        if '.' in name or not _BARE_PROGRAM_NAME.match(name):
            continue
        found = shutil.which(name, path=search)
        local = local_script_path(token)
        try:
            if found and local and os.path.samefile(found, local):
                return token, name
        except OSError:
            continue
    return None


def detect_claude_launch(command):
    """Return the flag if a segment runs `claude` with a flag in
    `_CLAUDE_LAUNCH_FLAGS` (a print or background session, or a permission
    grant), else None. A session-mgr handoff is the one way to start a session,
    a one-off question too."""
    for words in _runs_of(command, 'claude'):
        for word in words[1:]:
            if word == '--':
                break
            flag = word.partition('=')[0]
            if flag in _CLAUDE_LAUNCH_FLAGS:
                return flag
    return None


def detect_claude_agents_view(command):
    """True if a segment runs `claude agents` with neither `--json` nor a help
    or version flag. Without `--json` the command opens the interactive agent view, which
    waits for keys and can dispatch sessions, so no rule can approve it; the
    `--json` listing prints and exits, so the block names that form.
    The approved `--json` forms are `_claude_ok`'s, in `program_forms.py`."""
    for words in _runs_of(command, 'claude'):
        args = words[1:words.index('--')] if '--' in words else words[1:]
        positionals = [w for w in args if not w.startswith('-')]
        flags = {w.partition('=')[0] for w in args if w.startswith('-')}
        if positionals[:1] == ['agents'] and not flags & {'--json', '--help', '-h', '--version', '-V'}:
            return True
    return False


def enforce_bash(command, written=None):
    """Return a block-reason string for `command`, or None to allow it to
    proceed to approval. Mirrors the legacy block ordering exactly.

    `written` is the command before `rewrite_for_judging`, for the HTML escape
    check: the rewrite turns the `&` of a `&lt;` into `;`."""
    _, heredocs_found = strip_heredocs(command)
    if heredocs_found is not None:
        return ('BLOCKED: Heredoc syntax (<< EOF) detected. Per CLAUDE.md rules, never use heredocs. '
                'Use the Write tool to create the file, then run it separately.')

    if detect_powershell_herestring(command):
        return ('BLOCKED: PowerShell here-string syntax (@\'...\'@ or @"..."@) detected. This is not '
                'valid Bash syntax -- Bash reads it as an ordinary single-quoted string that '
                'terminates at the first embedded quote character (e.g. an apostrophe in a '
                'contraction), silently truncating the argument and spilling the rest of the text '
                'into the command line as further shell input. Write the multi-line text to a file '
                'with the Write tool instead, then pass it via that file (e.g. '
                '`git commit -F .tmp/commit-msg.txt`).')

    if has_unquoted_windows_drive_path(command):
        return ('BLOCKED: Command contains an unquoted Windows drive path (e.g. C:\\Users\\...). The '
                'shell strips unquoted backslashes, so the program receives "C:Users..." -- a '
                'drive-relative path that lands files in the wrong directory and prompts on later '
                'cleanup. Rewrite the path either in double quotes ("C:\\Users\\...") or with forward '
                'slashes (C:/Users/...), then re-run.')

    html_escape = detect_html_escape(command if written is None else written)
    if html_escape:
        return (f'BLOCKED: The command you wrote contains the HTML escape "{html_escape}" outside '
                'quotes. Bash does not decode it. Re-send the command with the plain characters: '
                '& for &amp;, < for &lt;, > for &gt;. If you meant the literal text, put it in quotes.')

    if detect_gh_api_contents_write(command):
        return ('BLOCKED: "gh api" is writing directly to the GitHub Contents API '
                '(repos/.../contents/...) with PUT/DELETE. Per the git-workflow skill ("Writing '
                'files to other repos"), do the edit in a session rooted in that repo\'s ~/Dev/ '
                'checkout (clone it to ~/Dev/<owner>/<repo> if there is none): branch from main '
                'there, edit the file with the Write/Edit tool, then `git commit` and `git push` '
                'that branch.')

    if detect_glab_api_draft_note_write(command):
        return ('BLOCKED: "glab api" is adding a pending review comment (draft note) by hand. '
                'Use the native command instead: `glab mr note draft create <mr-id> -m "text"`, '
                'or pipe the body from a file with `cat .tmp/body.md | glab mr note draft create '
                '<mr-id>` (no -m; it reads stdin). Add `-R group/repo` for another project. The '
                'comment stays visible only to you until `glab mr note draft publish`, which '
                'still asks for approval.')

    if detect_gh_api_comment_post(command):
        return ('BLOCKED: "gh api" is posting a comment on an issue or pull request by hand. Use '
                '`gh pr comment <n> --body "text"` or `gh issue comment <n> --body "text"` instead, or '
                'write the body to .tmp/ with the Write tool and pass `--body-file .tmp/<file>.md`. '
                'Add `-R owner/repo` for another repo. `gh pr comment` and `gh issue comment` run when '
                'Russell asked for the comment in his current message, and ask him otherwise.')

    if detect_env_chdir_pr_create(command):
        return ('BLOCKED: `gh pr create` is run through `env -C`. Drop `env -C <folder>` and run '
                '`gh pr create --head <branch> ...` from your working directory. Add '
                '`--repo <owner>/<name>` if the folder is a different repo, and point `--body-file` '
                'at the file from your working directory.')

    if detect_glab_api_note_write(command):
        return ('BLOCKED: "glab api" is writing a merge request or issue comment by hand. Use '
                '`glab mr note create <mr-id> -m "text"` instead: add `--reply <discussion-id>` to '
                'answer a thread, or `--file <path> --line <n>` for a diff comment. Edit one with '
                '`glab mr note update`, and comment on an issue with `glab issue note <id> -m "text"`. '
                'Add `-R group/project` for another project. `glab mr note create` and `glab issue note` '
                'run when Russell asked for the comment in his current message, and ask him otherwise.')

    if detect_glab_mr_note_bare(command):
        return ('BLOCKED: `glab mr note <mr-id> -m "text"` posts a comment without naming the '
                'subcommand. Spell it `glab mr note create <mr-id> -m "text"`, which runs when '
                'Russell asked for the comment in his current message and asks him otherwise. '
                'Add `-R group/project` for another project.')

    if detect_glab_api_mr_edit(command):
        return ('BLOCKED: "glab api" is sending a PUT/PATCH to a merge request. Edit it with '
                '`glab mr update <iid> -R <group/project>` instead: write a new description to '
                '.tmp/ with the Write tool and pass `--description-file .tmp/<file>.md`, or use '
                'the flag for what you are changing (--title, --assignee, --draft/--ready, ...). '
                'To close or reopen it, use `glab mr close` or `glab mr reopen`.')

    if detect_glab_mr_update_dash_description(command):
        return ('BLOCKED: `glab mr update` is taking the description from `-`. `-d -` and '
                '`--description -` open an editor, and text piped to `--description-file -` can\'t be '
                'checked. Write the description to .tmp/ with the Write tool (or use the .tmp/ file '
                'you were piping) and pass `--description-file .tmp/<file>.md`.')

    if detect_checkout_stage_whole_tree(command):
        return ('BLOCKED: `git checkout --ours/--theirs -- .` overwrites every conflicted file with one '
                'side at once, discarding the text you resolved by hand, and nothing committed brings '
                'it back. Name each file instead: list them with `git diff --name-only --diff-filter=U`, '
                'then run `git checkout --ours -- <file> <file>` (or `--theirs`). Add `-C <dir>` '
                'in front for another repo.')

    if detect_raw_trello_write(command):
        return ('BLOCKED: This curl writes to the Trello REST API (api.trello.com). Every Trello '
                'mutation -- card, comment, label, checklist, list -- goes through the `trello` '
                'skill\'s trello_utils.py, which owns the credentials, base URL, bounded timeout, '
                'and read-after-write verification. Write a .tmp/ Python script that imports '
                'trello_utils (get_trello_session plus the typed wrapper for what you\'re doing, or '
                'trello_request for anything without one -- e.g. add_comment for a card comment) and '
                'run it with `python .tmp/script.py`. See the `trello` skill\'s SKILL.md for the '
                'import pattern.')

    cloud_batch = detect_cloud_batch_spelling(command)
    if cloud_batch:
        return (f'BLOCKED: `{cloud_batch}` is run through its batch file. A batch file always '
                'prompts, since it can chain commands and expand variables the hook can\'t read. '
                f'Run the same call as plain `{cloud_batch}` (no path, no .cmd): PATH finds the '
                'same tool, and the hook judges it by the tool\'s own rules.')

    if detect_tofu_by_path(command):
        return ('BLOCKED: `tofu`/`terraform` is run by a path into a folder that is not admin-only. '
                'Call the bare name instead (`tofu -chdir=<dir> init ...`), which resolves through '
                'PATH to the installed program and which the hook can judge.')

    if detect_tofu_show_json(command):
        return ('BLOCKED: `tofu show -json` prints sensitive values in plaintext into the session. '
                'Read the plan through the redacting viewer instead, which prints the same plan '
                'with every value the plan marks sensitive replaced by "(sensitive)": '
                '`python ~/.claude/plugins/cache/*/safe-compounds/*/tools/tofu_plan_view.py '
                '[-chdir=<dir>] <planfile>` (in a checkout of this repo, '
                '`python plugins/safe-compounds/tools/tofu_plan_view.py ...`).')

    if detect_tofu_plan_state_flags(command):
        return ('BLOCKED: `-state-out` and `-backup` add nothing to a `plan`, and `-state-out` makes '
                'it create and lock a state file at that path. Re-run the same `plan` without them.')

    if detect_py_spy_module(command):
        return ('BLOCKED: `python -m py_spy` fails: the py-spy package installs a program and no Python '
                'module. Run the program with the same arguments: `py-spy <args>`. If it is not on PATH, '
                '`pip show -f py-spy` lists where it was installed.')

    spec_block = detect_spec_block(command)
    if spec_block:
        return spec_block

    # Ahead of the full-path block, which would only ask for the bare name `cmd`.
    inner = detect_cmd_c(command)
    if inner is not None:
        rewrite = CMD_REWRITE_MAP.get(inner, '')
        hint = (f' Use "{rewrite}" instead.' if rewrite
                else (' Call the Windows utility (e.g. fsutil, icacls) directly in Git Bash without cmd //c.'
                      if inner else ''))
        return ('BLOCKED: cmd /c or cmd //c detected. Windows utilities run directly in Git Bash - '
                'no cmd wrapper needed.' + hint +
                ' To see the Windows form of a PATH list, run: cygpath -w -p \'<list>\'.'
                ' For bash equivalents of Windows commands see the PowerShell cmdlet map in the hook.')

    full_path = detect_full_path_program(command)
    if full_path:
        return (f'BLOCKED: `{full_path[0]}` runs `{full_path[1]}` by its full path, and `{full_path[1]}` on '
                f'PATH is that same program. Re-send the command with the bare name `{full_path[1]}` in '
                'place of the path: the hook judges the bare name by its own rules, and cannot tell a '
                'program at a path in a user-writable folder from a planted file.')

    launch_flag = detect_claude_launch(command)
    if launch_flag:
        return (f'BLOCKED: `claude` with `{launch_flag}` starts a session by hand. Hand off instead: '
                'write a brief in .tmp/ and launch it with the session-mgr plugin\'s '
                'skills/resume-sessions/scripts/ensure-session.py (`--title`, `--cwd`, `--brief`). '
                'When you need an answer back, a one-off probe included, add `--keep-open`, have the '
                'brief ask the new session to report to you with SendMessage, and send it follow-ups '
                'the same way. The session-mgr:resume-sessions skill reopens an existing session. '
                'When the session needs Chrome turned on or a tool granted at launch, ask the user to '
                'launch it by hand.')

    if detect_claude_agents_view(command):
        return ('BLOCKED: `claude agents` without `--json` opens the interactive agent view, which '
                'waits for keys and can dispatch sessions. List sessions with `claude agents --json` '
                'instead (add `--all` to include completed background sessions, or `--cwd <path>` for '
                'sessions started under a folder), and filter the JSON with `jq`, e.g. '
                '`claude agents --json | jq -r \'.[] | .name\'`.')

    if detect_plugin_cache_reference(command):
        return ('BLOCKED: Command references a path under the installed plugin cache '
                '(~/.claude/plugins/cache/...). Claude Code always shows its own "sensitive '
                'file" confirmation for that path, no matter what this hook decides -- it '
                'can\'t be suppressed here. If the plugin\'s source repo is checked out '
                'locally, point the command at that checkout instead (e.g. '
                '~/Dev/<org>/<repo>/plugins/<name>/...) -- ordinary repo content isn\'t '
                'gated. Otherwise, read the file with the Read tool directly instead of '
                'Bash -- that triggers just the one native prompt, without also needing '
                'this Bash command approved.')

    if detect_tool_results_reference(command):
        return ('BLOCKED: Command names a file the harness saved under ~/.claude - a tool '
                'result (~/.claude/projects/.../tool-results/) or a chat attachment '
                '(~/.claude/uploads/). Claude Code always shows its own '
                'confirmation for any ~/.claude path, no matter what this hook decides -- it '
                'can\'t be suppressed here. Write a Python script in .tmp/ that opens that '
                'path itself and does the copying or filtering (json.load it, write the part '
                'you need to .tmp/), then run it with `python .tmp/script.py`. The path stays '
                'inside the script, so the run needs no approval. To glance at a few lines first, use '
                'the Read tool with a small limit.')

    if detect_claude_jobs_write(command):
        return ('BLOCKED: Command creates or writes a path under ~/.claude/jobs (or the '
                'jobs folder of another .claude-* config folder). Claude Code always shows its own '
                'confirmation for any path in its config folder, no matter what this hook decides '
                '-- it can\'t be suppressed here. Put scratch files in .tmp/ in the current '
                'directory (or the session scratchpad dir) instead. The one exception is a background '
                'job\'s jobs/<id>/tmp under a .claude-* config folder.')

    stray = detect_stray_root_write(command)
    if stray:
        return stray_root_reason(stray)

    if detect_loose_project_file_write(command):
        return ('BLOCKED: Command creates a new file directly in a Claude project folder '
                '(~/.claude/projects/<project>/), ' + LOOSE_PROJECT_FILE_REMEDY)

    home_temp = detect_home_temp_folder_copy(command)
    if home_temp:
        return (f'BLOCKED: "{home_temp}" is a temp folder in the home folder. Put scratch files in .tmp/ in '
                'the current directory (or the session scratchpad dir) instead.')

    if detect_global_claude_md_read(command):
        return ('BLOCKED: Command reads the global ~/.claude/CLAUDE.md through Bash. Those '
                'instructions are already loaded in your context, so don\'t re-read them. If you '
                'truly need the file\'s exact bytes, use the Read tool -- Claude Code shows its own '
                'confirmation for ~/.claude paths that this hook can\'t suppress.')

    if detect_unbounded_wide_find(command):
        return ('BLOCKED: This find has no -maxdepth and starts at /, a drive root, home, or a wildcard '
                'that can take in one of them or a folder above home. Such a walk in Git Bash can run for '
                'hours and outlive the session. To locate a plugin '
                'script, take its path from the resolved skill-directory list in your drainer seed '
                'prompt, or from the plugin\'s checked-out source under ~/Dev. Otherwise use the '
                'Glob tool on a specific directory, or point find at that directory (or add '
                '-maxdepth).')

    cmdlet, alternative = detect_powershell_cmdlet(command)
    if cmdlet:
        return (f'BLOCKED: PowerShell cmdlet "{cmdlet}" used in Bash command. '
                f'Use bash equivalent instead: {alternative}. '
                'Always use bash commands in the Bash tool, never PowerShell cmdlets.')

    func_name = detect_function_definition(command)
    if func_name:
        if func_name == 'cd':
            return ('BLOCKED: Shell function definition "cd() { ... }" detected. This is usually added to '
                     'stop an embedded cd from changing the working directory, but the Bash tool already runs '
                     'every command in the correct working directory - there is no cd to guard against. Drop '
                     'the "cd() { ... };" prefix entirely and run the rest of the command directly.')
        return (f'BLOCKED: Shell function definition ("{func_name}() {{ ... }}") detected. Function definitions '
                'can\'t be statically validated - a function can silently shadow a real command, so the hook '
                'can\'t confirm what actually runs. Remove the function definition and call the command '
                'directly, or move the logic into a .tmp/ script (Python/Node) if it\'s genuinely needed.')

    for seg in command_segments(command):
        word = first_word(seg.strip())
        if word.lower().removesuffix('.exe') in ('powershell', 'pwsh'):
            from .commands import is_powershell_safe
            if not is_powershell_safe(seg):
                return ('BLOCKED: PowerShell (pwsh / powershell) run from Bash. The hook can\'t check what a '
                        'PowerShell command does, while it has approval rules for bash commands. Rewrite this '
                        'as bash commands, or as a Python script in .tmp/ for anything Windows-specific.')
        if sed_has_inplace_flag(seg):
            return ('BLOCKED: sed in-place edit (-i, -i<suffix>, --in-place) rewrites the file with no '
                    'undo, and on Windows/MSYS it mangles files and symlinks. Use the Edit tool for a '
                    'single-file change, or write a Python script in .tmp/ for a bulk edit.')

    filename = _subprocess_in_tmp_python(command)
    if filename:
        return (f'BLOCKED: Script "{filename}" uses subprocess. Per CLAUDE.md, .tmp/ scripts must use '
                'client libraries (urllib.request, requests, etc.) instead of subprocess. Rewrite the '
                'script to make API calls directly with urllib.request or requests, then re-run it.')

    report = detect_node_report_outside(command)
    if report:
        return (f'BLOCKED: node would write its test report to "{report}", outside the folders a command may '
                'write. Write the report to a file in the working directory or .tmp/ instead.')

    env_chdir = detect_env_chdir_rewrite(command)
    if env_chdir:
        return env_chdir

    if detect_git_dir_script(command):
        return ('BLOCKED: `GIT_DIR` points this script at another checkout, and the hook approves that as a '
                'folder, not as a variable. Run the script from that checkout instead, with `env` as the '
                'first word and no variable set: `env -C <checkout> python <script> ...` (or `node`). Give the '
                'checkout, the script and any file argument as full paths with no `..`. <checkout> is the '
                'folder holding `.git`; for `.git/worktrees/<name>`, the `gitdir` file there names '
                '`<checkout>/.git`.')

    inline_flag, inline_alternative = detect_inline_script(command)
    if inline_flag:
        return (f'BLOCKED: Inline script flag "{inline_flag}" can\'t be validated inline. '
                f'{inline_alternative}')

    if detect_wrapper_picks_script(command):
        return ('BLOCKED: `xargs` or `find -exec` is choosing which script Python or node runs, and the hook '
                'never sees those file names. Name each script as its own command instead, listing the files '
                'first if needed: `python tests/test_a.py 2>&1; python tests/test_b.py 2>&1`. For a pytest '
                'suite, run `python -m pytest <files or folder>`.')

    # Before the redirection rules, whose `cat file | command` advice would lead here.
    interpreter = detect_stdin_script(command)
    if interpreter:
        suffix = 'js' if interpreter == 'node' else 'py'
        return (f'BLOCKED: "{interpreter}" is reading its code from stdin, which can\'t be safety-checked. '
                f'Don\'t feed code through stdin: write it to .tmp/<name>.{suffix} with the Write tool and run '
                f'that file directly: {interpreter} .tmp/<name>.{suffix}. To check the version, run: '
                f'{interpreter} --version')

    shell_script = detect_shell_script(command)
    if shell_script:
        return (f'BLOCKED: "{shell_script}" is a shell script, and shell scripts cannot be '
                'safety-checked (quoting, globbing and eval hide what they run). Rewrite it as a '
                f'Python script at .tmp/<name>.py (for {shell_script}, port what it does), using '
                'client libraries (urllib/requests) rather than subprocess where possible, then '
                'run: python .tmp/<name>.py')

    batch_file = detect_own_batch_file(command)
    if batch_file:
        return (f'BLOCKED: "{batch_file}" is a batch file, and batch files cannot be '
                'safety-checked (& chains, %-expansion and call hide what they run). Rewrite it as a '
                f'Python script at .tmp/<name>.py (for {batch_file}, port what it does), using '
                'client libraries (urllib/requests) rather than subprocess where possible, then '
                'run: python .tmp/<name>.py')

    if detect_output_redirection(command):
        return ('BLOCKED: Output redirection (a redirection that writes a file) detected. Per CLAUDE.md rules, never use output '
                'redirection. Use the Write tool to create files instead.')

    if detect_input_redirection(command):
        return ('BLOCKED: Input redirection (<) detected. Per CLAUDE.md rules, do not use input redirection. '
                'Use "cat file | command" instead of "command < file".')

    if detect_cd_cwd_prefix(command):
        return ('BLOCKED: Redundant "cd <cwd> &&" prefix detected. The Bash tool already sets the working '
                'directory to the project root. Remove the cd prefix and run the command directly.')

    cd_target = detect_cd_compound(command)
    if cd_target:
        return (f'BLOCKED: "cd {cd_target}" followed by more commands. The hook cannot validate scripts or '
                'file operations in another directory - it needs to inspect files relative to the current '
                'working directory.\n\n'
                'NEVER prepend "cd <dir>" to Bash commands (with &&, ;, or newlines).\n\n'
                'Instead:\n\n'
                '  • For scripts: Use absolute or relative paths from the current directory:\n'
                f'      python {cd_target}/script.py\n\n'
                '  • For git: Use -C to specify the repository:\n'
                f'      git -C {cd_target} status\n'
                f'      git -C {cd_target} checkout origin/main -- path/to/file\n\n'
                '  • For file operations: Use paths relative to the current directory.\n\n'
                'The Bash tool\'s working directory is already set correctly. Just run commands directly.')

    assigned = detect_variable_assignment(command)
    if assigned:
        return (f'BLOCKED: Variable assignment "{assigned}=..." followed by more commands. Per CLAUDE.md rules, '
                'commands with variable assignments must be written as Python scripts to .tmp/ instead. This '
                'makes them analyzable by the hook and easier to debug. Write a Python script that sets the '
                'variable and runs the commands, then run: python .tmp/script_name.py')

    var_name = detect_simple_expansion(command)
    if var_name:
        return (f'BLOCKED: Simple environment variable expansion "${var_name}" detected. Per CLAUDE.md rules, '
                'commands that depend on env vars should be written as Python scripts so they read variables '
                f'via os.environ. Write a Python script to .tmp/ that uses os.environ.get("{var_name}") and '
                'makes the call directly, then run: python .tmp/script_name.py')

    is_complex, reason = detect_complex_bash(command)
    if is_complex:
        return (f'BLOCKED: Command contains {reason}, whose safety cannot be statically validated. Rewrite the '
                'logic as a Python script in .tmp/ (which the hook can read and check) and run it with: '
                'python .tmp/script_name.py')

    # Last, so a loop, a function, or `$(awk ...)` gets its own message above.
    positional = detect_positional_expansion(command)
    if positional == '$[':
        return ('BLOCKED: "$[" is outside single quotes, so bash reads "$[...]" as arithmetic and the '
                'program would receive different text from what is written. Single-quote the argument '
                '(a regex dollar sign is then written \\$).')
    if positional:
        return (f'BLOCKED: "{positional}" is outside single quotes, so bash reads it as a positional '
                'parameter. This command has no `set --`, so the program would receive different text '
                f'from what is written. For a literal dollar sign, write \\{positional} or single-quote '
                'the argument.')

    return None
