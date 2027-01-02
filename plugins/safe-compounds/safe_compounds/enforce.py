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
import importlib.machinery
import importlib.metadata
import importlib.util
import itertools
import json
import os
import pathlib
import pkgutil
import re
import shlex
import string
import subprocess
import tempfile

from .approve import (BATCH_SUFFIXES, fixed_script_index, per_user_paths,
                      runs_unvetted_copy)
from .blocks import block_message
from .cloud import _program, cloud_tool_name
from .evaluated import DECLARERS, traces_with_ps4
from . import engine, rules, session_mgr, ssh_hosts, terminal_tab
from .commands import (CWD_FILE_COMMAND_CONFIG, HEADLESS_BROWSER_NAMES, IMAGE_EXTENSIONS,
                       SUBCOMMAND_SPECS, _dest_allowed, _extract_subcommand, _gh_find_group, file_operands,
                       gh_clone_as_git, is_launch_target_safe, sed_has_inplace_flag, start_positionals)
from .log import log_debug
from .paths import (
    _expand_vars,
    LOOSE_PROJECT_FILE_REMEDY, PLUGIN_CACHE_PATTERN, SAVED_FILE_PATTERN, first_name_under_home, git_work_tree_top, is_folder,
    is_file_name_runs, is_in_trusted_location, is_new_loose_project_file, is_null_device, is_same_folder, is_within_alt_job_tmp_dir,
    is_within_claude_jobs_dir, live_config_checkout, local_script_path, mode_switch_block, normalize_path_cross_platform, on_another_computer, over_ssh, path_under,
    read_script_file, record_assigned_vars, reset_allowed_edit_rules, resolve_against_cwd, stray_root_entry,
    stray_root_reason,
)
from .program_forms import (WRITER_SPECS, _npx_ok, is_slash_folder_path, plugin_marketplace_call,
                            writer_outputs)
from .unknown_flags import _find, _git_root, _run, _which
from .writes import looks_like_temp_file_by_name
from .wrappers import SCRIPT_SHELLS, WRAPPERS, Run, join, unwrap, wrapper_options
from .scripts import (INTERPRETERS, LANGUAGES, PY_LAUNCHERS, PYTHONS, SCRIPT_FILE_SUFFIXES,
                      classify_interpreter_call, language_of, env_chdir_script,
                      extract_script_filename, first_operand_index, has_parent_part, is_unread_script_call,
                      split_chdir_option)
from .shell import (
    ASSIGNMENT_ONLY, CD_WORDS, SHELL_BODY_KEYWORDS, ShellTokenizer, bash_words, command_segments, command_token,
    find_redirections, first_word,
    has_unquoted_windows_drive_path, process_substitution_bodies, shell_tokenize, split_leading_assignments,
    split_segments, strip_command_prefixes, strip_redirections, strip_var_assignment,
)

_POWERSHELL_PROGRAMS = ('powershell', 'pwsh')
_POWERSHELL_REASON = (
    'BLOCKED: PowerShell (pwsh / powershell) run from Bash. The hook can\'t check what a '
    'PowerShell command does, while it has approval rules for bash commands. Rewrite this '
    'as bash commands, or as a Python script in .tmp/ for anything Windows-specific.')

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


# .tmp/ scripts may not use subprocess, so program launches go in Bash calls.
PROGRAMS_REMEDY = ('Run each program as its own Bash call, with one call for each pass of a loop (on another of '
                   'your computers: ssh <host> "<command>"), where the hook can judge it. A .tmp/ Python script is '
                   'for logic that launches no program.')
SHELL_SCRIPT_REMEDY = (f'{PROGRAMS_REMEDY} For a parallel run, make each job its own Bash call with '
                       'run_in_background: true. For tests, run: python -m pytest <files or folder>')


def detect_inline_script(command):
    """The inline-code flag a python, node, perl or shell segment uses, with its
    rewrite. A shell's script string is code the hook doesn't read, and any
    single-dash flag holding a `c` (`-c`, `-lc`) counts, wherever it follows
    the shell.
    An interpreter's inline code is found by its language record's `inline_flag`
    (scripts.py).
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
            elif word in INTERPRETERS:
                start = next((i for i, w in enumerate(words) if _program(w) == word), 0)
                args = words[start + 1:]
                record = language_of(word)
                if flag := record['inline_flag'](args):
                    return f"{record['commands'][0]} {flag}", record['rewrite']
    return None, None


def detect_wrapper_picks_script(command):
    """True if `xargs` or `find -exec` supplies the script or `-m` module a
    python, node or perl interpreter runs: the call names no script
    (`xargs -n1 python`), or names the script or module with the `-I` replace
    string (`{}` for find). The hook never sees those names, while the same
    scripts named on the command line are each judged. A fixed script or module
    that the wrapper only feeds arguments to is left to the trust check, as are
    the help, version and syntax-check flags.

    The interpreter is also found behind a second wrapper under `xargs -I` that
    `unwrap` can't read (`xargs -I{} timeout 100 python {}`)."""
    for seg in command_segments(command):
        seg = seg.replace('\\\n', '')  # bash drops a line continuation
        words = strip_command_prefixes(shell_tokenize(seg.strip()))
        if not words or _program(words[0]) not in ('xargs', 'find'):
            continue
        if _program(words[0]) == 'find':
            replace = '{}'
        else:
            options = wrapper_options('xargs', words)
            replace = options[2] if options else None
        runs = unwrap(words)
        if runs is False and _program(words[0]) == 'xargs':
            behind = _words_past_wrappers(words)
            runs = [Run(behind, True, ())] if behind else []
        for run in runs or []:
            if not run.appended or _program(run.tokens[0]) not in INTERPRETERS:
                continue
            args = run.tokens[1:]
            language = LANGUAGES[_program(run.tokens[0])]
            skipped, prefixes = language_of(_program(run.tokens[0]))['skips_script']
            at = first_operand_index(args, language)
            script = args[at] if at < len(args) else None
            flags = args[:at]
            module = next((f[2:] or script or '' for f in flags if f.startswith('-m')), '')
            if replace and replace in module:
                return True
            if any(f in skipped or f.startswith(prefixes) for f in flags):
                continue
            # A script the call certainly names is checked with the words ahead of it. A script file
            # right after the interpreter is certainly the script even when its name can't be read (a
            # wildcard). Otherwise the placeholder anywhere in the arguments counts: an option no table lists
            # (`--cpu-prof-dir x`) or a word with no script suffix (`node inspect`) can hide the script.
            index = fixed_script_index(run.tokens)
            if index is not None:
                chosen = run.tokens[1:index + 1]
            elif not flags and script is not None and script.endswith(SCRIPT_FILE_SUFFIXES):
                chosen = [script]
            else:
                chosen = args
            if script is None or (replace and any(replace in arg for arg in chosen)):
                return True
    return False


def detect_fed_file_names(command):
    """The program, else None, that `xargs` or `find -exec` runs with arguments
    the hook never sees, when approving it depends on reading them. Typed out,
    the same call can be checked.

    - A program whose tool_rules.json rule has `paths_inside_repo`: the file
      names decide where it writes (`pdftotext` puts a text file beside each
      PDF).
    - A program with a spec (`git`): its spec judges the whole call, the folder
      `-C` names included.

    Both are also found behind a second wrapper under `xargs` that `unwrap`
    can't read (`xargs -I{} timeout 30 git -C {} status`)."""
    fed = [_program(run.tokens[0]) for run in _program_runs(command) if run.appended]
    for seg in command_segments(command):
        tokens = strip_command_prefixes(shell_tokenize(seg.strip()))
        if unwrap(tokens) is False and any(_program(token) == 'xargs' for token in tokens):
            fed.append(_program(next(iter(_words_past_wrappers(tokens)), '')))
    return next((program for program in fed
                 if program in engine.PROGRAMS or rules.load_rules().get(program, {}).get('paths_inside_repo')),
                None)


def _words_past_wrappers(tokens):
    """The words after `tokens`' leading wrappers and their options; empty when
    there are none or a wrapper has an option that can't be read."""
    i = 0
    while i < len(tokens) and _program(tokens[i]) in WRAPPERS:
        options = wrapper_options(_program(tokens[i]), tokens[i:])
        if options is None:
            return []
        i += options[0]
    return tokens[i:]


# The git subcommands `xargs` commonly feeds revisions to, each with the
# `git log` words that print the same thing while reading those revisions from
# stdin, where git refuses options.
_STDIN_REVISION_FORMS = {
    'log': '`git log --stdin` for the history from those revisions, or `git log --no-walk=unsorted --stdin` for '
           'just those commits (in place of `-1`)',
    'show': '`git log --no-walk=unsorted --stdin --cc` (`--cc` covers merge commits; add `-p` unless a flag such '
            'as `--stat` or `-s` already picks the output)',
}


def detect_xargs_git_revisions(command):
    """The subcommand in `_STDIN_REVISION_FORMS`, else None, of a `git` call
    that `xargs` hands revisions to: appended at the end, or put where the `-I`
    replace string is a word of its own. An input line such as `--output=<file>`
    would then write a file. A written `--` before those words makes them paths,
    and a replace string inside a longer word (`{}..main`) has no stdin form, so
    both are left to prompt."""
    for seg in command_segments(command):
        words = strip_command_prefixes(shell_tokenize(seg.strip()))
        for run in unwrap(words) or []:
            tokens = list(run.tokens)
            wrapping = words[:len(words) - len(tokens)]
            xargs = next((i for i, word in enumerate(wrapping) if _program(word) == 'xargs'), None)
            if xargs is None or words[len(wrapping):] != tokens or _program(tokens[0]) != 'git':
                continue
            index = engine.read_global_options(engine.load('git'), tokens)
            if index >= len(tokens) or tokens[index] not in _STDIN_REVISION_FORMS:
                continue
            args = tokens[index + 1:]
            options = wrapper_options('xargs', words[xargs:])
            replace = options[2] if options else None
            written = args[:args.index('--')] if '--' in args else args
            if (replace in written) if replace else ('--' not in args):
                return tokens[index]
    return None


def detect_stdin_script(command):
    """Return the interpreter a segment runs on code read from stdin (`python -`,
    `cat x.py | python`, a bare `node`), wrappers removed, else None. A run that
    xargs or find -exec adds arguments to isn't one: those can name the script."""
    for run in _program_runs(command):
        program = _program(run.tokens[0])
        if not run.appended and program in INTERPRETERS:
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


_LOCAL_STATUS = '__SAFE_COMPOUNDS_LOCAL_STATUS__'


def detect_ssh_local_status(command):
    """True when an `ssh` call to one of your own computers, a wrapper around it
    included, has a `$?` this shell fills in after an earlier command of the
    remote command: it reads as that command's status, and the other computer
    is sent this shell's instead. A `$?` in single quotes or written `\\$?`
    reaches the other computer as written."""
    tok = ShellTokenizer(command)
    marked, copied = [], 0
    while not tok.at_end():
        if tok.consume_escape():
            continue
        if tok.update_quote_state():
            tok.advance()
            continue
        if not tok.in_single and command.startswith('$$', tok.pos):  # the shell's PID; a `?` after it is literal
            tok.advance(2)
            continue
        if not tok.in_single and command.startswith('$?', tok.pos):
            marked += [command[copied:tok.pos], _LOCAL_STATUS]
            copied = tok.pos + 2
            tok.advance(2)
            continue
        tok.advance()
    if not marked:
        return False
    for words in _runs_of(''.join(marked) + command[copied:], 'ssh'):
        operands = ssh_hosts.split_ssh_args(words[1:])[1]
        if len(operands) < 2 or not ssh_hosts.is_own(operands[0]):
            continue
        parts = list(ssh_hosts.command_parts(' '.join(operands[1:])))
        if any(_LOCAL_STATUS in part for part in parts[1:]):
            return True
    return False


def detect_misspelled_own_host(command):
    """(written, listed) when an `ssh` or `scp` call, a wrapper around it
    included, names one of your own computers in a spelling `trusted_ssh_hosts`
    doesn't list (ssh_hosts.listed_spelling), else None."""
    destinations = []
    for words in _runs_of(command, 'ssh'):
        destinations += ssh_hosts.split_ssh_args(words[1:])[1][:1]
    for words in _runs_of(command, 'scp'):
        # An option's value with a `:` is checked too: it won't match another spelling of a listed host.
        destinations += [word.partition(':')[0] for word in words[1:] if ':' in word]
    for written in destinations:
        listed = ssh_hosts.listed_spelling(written)
        if listed:
            return written, listed
    return None


_STDIN_SHELL_PROMPTS = re.compile(r'\b(curl|wget|case)\b')


def detect_stdin_shell(command):
    """Return the shell that takes its commands from stdin (`jq ... | bash`),
    wrappers removed, else None. Those commands aren't in the call, so nothing
    can be checked. A command that mentions curl or wget is left to prompt, so
    an installer from the internet reaches the user. So is one with a `case`,
    whose patterns (`sh|bash)`) look like piped shells, and a shell closed by
    `)` isn't read."""
    if _STDIN_SHELL_PROMPTS.search(command):
        return None
    for segment in command_segments(command):
        # Cut the `&` of `|&` and the `(` or `{` that opens a group.
        text = segment.replace('\\\n', '').lstrip(' \t\r\n&({')
        for run in _program_runs(text):
            program = _program(run.tokens[0])
            if not run.appended and program in SCRIPT_SHELLS and _reads_commands_from_stdin(run.tokens[1:]):
                return program
    return None


def _reads_commands_from_stdin(args):
    """True when a shell given `args` runs what arrives on stdin: `-s`, or no
    script operand. `-c` takes its script as text, `-n` only checks syntax."""
    i = 0
    while i < len(args):
        word = args[i]
        if word in ('-', '--'):
            i += 1
            break
        if word in ('--version', '--help'):
            return False
        if word.startswith('--'):
            i += 2 if word in ('--rcfile', '--init-file') else 1
            continue
        if len(word) < 2 or word[0] not in '-+':
            break
        if word[0] == '-':
            if 'c' in word or 'n' in word:
                return False
            if 's' in word:
                return True
        # Each `o` or `O` in a bundle takes a following word (`-euo pipefail`).
        i += 1 + word.count('o') + word.count('O')
    return i >= len(args) or args[i] == '/dev/stdin'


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
    downloaded tool, a repo) and goes to the script check like any other
    (scripts.check_batch_segment). A bare name is looked up on PATH, so it is
    never scratch."""
    for words in _launched_runs(command):
        path = words[0]
        if not path.lower().endswith(BATCH_SUFFIXES):
            continue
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

    A batch file named for one of these tools prompts, while the bare name (`gcloud`) finds
    the same wrapper on PATH and is judged by the tool's subcommand rules.
    Asking for the bare name lets a read-only call pass, and a call the rules
    refuse still prompts there. A wrapper's command (`timeout 5 gcloud.cmd ...`) is read
    the same way. A relative path (`./scripts/az.cmd`) is the
    project's own file, so this check leaves it alone; approve.py prompts
    for it, since it is named for a cloud CLI. One directly in `.tmp` gets
    the own-batch-file block."""
    for words in _launched_runs(command):
        word = words[0]
        if word.lower().endswith(BATCH_SUFFIXES) and not _is_relative_path(word):
            name = cloud_tool_name(word)
            if name:
                return name
    return None


def _launched_runs(command):
    """The words of each program `command` runs: each segment past its
    assignments and shell keywords, or what its wrapper launches. A call under
    `env -C` starts at its `env`."""
    return (run.tokens for _, run in _env_folder_runs(command, read_env_folder=False))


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
            if redirection.writes_file() and not is_null_device(redirection.word()):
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
    (`name () body` or `function name body`), else None. Function definitions
    can't be statically validated - a function can shadow any command, trusted
    ones included, so the hook can't confirm what actually runs.

    The name may be any word (`:`, `a-b`) and the body any compound command
    (`{ ...; }`, `( ... )`, `if ... fi`), so without the `function` keyword,
    what marks a definition is an unquoted empty `()` after a word. `$()` and
    an empty array `a=()` are not."""
    keywords = '|'.join(SHELL_BODY_KEYWORDS)
    for seg in split_segments(command):
        stripped = seg.strip()
        m = re.match(rf'^(?:(?:{keywords})\s+|[!{{(]\s*)*function\s+([^\s;&|()<>{{]+)', stripped)
        if m:
            return m.group(1)
        syntax = _blank_quoted_text(stripped)
        # A comment defines nothing. A `#` inside `${...}` starts no comment,
        # so a segment holding `${` is read whole, comments included.
        if '${' not in syntax:
            syntax = re.sub(r'(?<!\S)#.*', '', syntax)
        for m in re.finditer(r'([^\s;&|()<>]+)[ \t]*\(\s*\)', syntax):
            # `${name%()}` only trims a value.
            if not m.group(1).endswith(('=', '$')) and '${' not in m.group(1):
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
    return is_same_folder(target, cwd)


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
        if not is_same_folder(target, cwd):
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
    filenames = []
    for run in _program_runs(command):
        words = [_expand_variables(word) for word in run.tokens]
        program = _program(words[0])
        if words[0].lower().endswith('.py'):
            filenames.append(words[0])
        elif program in PYTHONS:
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
        if found and found[0] in PYTHONS:
            filenames.append(found[1].replace('\\', '/'))
    for filename in filenames:
        if filename and ('.tmp/' in filename or '\\.tmp\\' in filename):
            content = read_script_file(filename)
            if content and re.search(r'(?<!\w)subprocess[.\s]', content):
                return filename
    return None


def detect_plugin_cache_reference(command):
    """True if a command segment references a path under the installed
    plugin cache (~/.claude/plugins/cache/...) other than running a plugin's
    own script through its interpreter (scripts.INTERPRETERS) -- that's the normal,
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
        if word and word not in INTERPRETERS and PLUGIN_CACHE_PATTERN.search(seg):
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
    writes: the destinations file_operands reads for cp/mv/ln/link (the only
    programs with sources) and mkdir/touch/chmod, and the output files of the
    programs in WRITER_SPECS (tee, sort -o, ...). Redirections are blocked on
    their own."""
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
        if word not in CWD_FILE_COMMAND_CONFIG:
            continue
        dests, sources = file_operands(word, tokens[1:])
        sources = [_expand_home_spelling(s) for s in sources]
        for dest in dests:
            yield word, _expand_home_spelling(dest), sources


def detect_claude_jobs_write(command):
    """True if a segment creates or writes a path under the jobs folder of a
    `.claude` config folder (~/.claude/jobs, ~/.claude-backup/jobs; the
    paths _written_paths lists). Claude Code always shows its own confirmation
    for its config folder's paths, so the hook can't suppress it; scratch
    belongs in `.tmp/` instead. is_within_alt_job_tmp_dir paths are exempt."""
    return any(is_within_claude_jobs_dir(dest) and not is_within_alt_job_tmp_dir(dest)
               for _, dest, _ in _written_paths(command))


def _in_folder(folder, sources):
    """The path each of `sources` takes when copied, moved or linked into `folder`."""
    return [os.path.join(folder, os.path.basename(s.rstrip('/\\'))) for s in sources]


def detect_mode_switch_write(command):
    """paths.mode_switch_block's reason for the first session mode switch a segment writes (the paths
    _written_paths lists, and what each source becomes in a folder destination), or None. A folder at a
    switch's path turns the mode on too, so mkdir counts; chmod creates nothing."""
    targets = (target for word, dest, sources in _written_paths(command) if word != 'chmod'
               for target in [dest, *(_in_folder(dest, sources) if is_folder(dest) else [])])
    return next(filter(None, map(mode_switch_block, targets)), None)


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
    its parents included, counts as existing. What exists on another computer
    can't be seen from here, so its own hook makes this block."""
    if on_another_computer():
        return False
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
            targets = _in_folder(dest, files)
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
    same words. A `gh repo clone` is read as the git call it runs
    (commands.gh_clone_as_git). A call counts as alone only when it is the
    whole command, unwrapped. A segment whose words turn on a substitution or variable is
    split as written, for engine.spelling_block."""
    segments = command_segments(command)
    record_assigned_vars(segments)   # gh_clone_as_git asks which server they name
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
            runs, alone = [run.tokens for run in unwrap(words) or []] or [words], False
        for run in runs:
            if run and _program(run[0]) == 'gh':
                run = gh_clone_as_git(run)
            if run and _program(run[0]) in engine.PROGRAMS:
                message = engine.spelling_block(run, alone, readable)
                if message:
                    return message
    return None


def _env_folder_runs(command, read_env_folder=True):
    """(the folder an `env -C` names, or '', the wrappers.Run) for each
    program `command` runs, past assignments, shell keywords and wrappers."""
    for seg in command_segments(command):
        text = split_leading_assignments(seg.strip().lstrip('({'))[1]
        folder, tokens = '', strip_command_prefixes(shell_tokenize(text))
        if read_env_folder:
            tokens, _, folder = _peel_wrappers(tokens)
        for run in unwrap(tokens) or [Run(tokens, False, ())]:
            if run.tokens:
                yield folder, run


def detect_env_chdir_pr_create(command):
    """True if a segment runs `gh pr create` through `env -C DIR`. The hook
    reads relative paths from the working directory, so it doesn't approve gh
    in another folder, and `gh pr create` needs no folder change: `--head`
    names the branch and `--repo` the repository."""
    for folder, run in _env_folder_runs(command):
        words = run.tokens
        if not folder or _program(words[0]) != 'gh':
            continue
        start = _gh_find_group(words)[0]
        if words[start:start + 2] in (['pr', 'create'], ['pr', 'new']):
            return True
    return False


# The options of `git checkout` and `git switch` that leave the current branch whatever else the call names.
_LEAVES_BRANCH = {'-b', '-B', '-c', '-C', '--create', '--force-create', '--orphan', '-d', '--detach'}
# The options that make a `git checkout` restore files.
_RESTORES_FILES = {'-p', '--patch', '--pathspec-from-file', *_STAGE_FLAGS}


def _git_leaves_main(words):
    """The folder a `git` call acts in when the call switches it to something
    other than `main`, else None. A lone `git checkout` word is read
    as a branch, as git reads it when a branch and a file share the name."""
    spec = engine.load('git')
    call = engine.read_call(spec, words)
    if call is None or not call.entries:
        return None
    subcommand = words[engine.read_global_options(spec, words)]
    options = {use.name for use, owner in call.uses if owner is call.entries[0]}
    named = call.positional_words()
    restores = subcommand == 'checkout' and (options & _RESTORES_FILES or len(named) > 1 or any(
        after for _, _, after in call.positionals))
    leaves = subcommand in ('checkout', 'switch') and (
        options & _LEAVES_BRANCH or not restores and named not in ([], ['main']))
    return call.folder() if leaves else None


def _gh_leaves_main(words):
    """The working directory when a `gh` call checks out a pull request in it, else None."""
    args = words[_gh_find_group(words)[0]:]
    checks_out = args[:1] == ['co'] or args[:2] in (['pr', 'checkout'], ['pr', 'co'])
    if not checks_out or any(word.partition('=')[0] in ('--worktree', '--help') for word in args):
        return None
    return os.environ.get('CLAUDE_CWD', os.getcwd())


def detect_live_config_switch(command):
    """The live config checkout (paths.live_config_checkout) when a segment
    switches it off `main`, else None. A linked worktree below it is a work tree
    of its own, so a switch there passes, including one that `git -C` runs in a
    worktree the same command is about to make. detect_wrapped_block judges a
    call under `env -C` from that folder. A program that runs git itself isn't
    read."""
    for folder, run in _env_folder_runs(command):
        reader = {'git': _git_leaves_main, 'gh': _gh_leaves_main}.get(_program(run.tokens[0]))
        if folder or not reader:
            continue
        acts_in = reader([_expand_home_spelling(word) for word in run.tokens])
        top = git_work_tree_top(acts_in) if acts_in and os.path.isdir(acts_in) else None
        live = top and live_config_checkout()
        if live and is_same_folder(top, live):
            return live.replace('\\', '/')
    return None


_NODE_REPORT_FLAG = '--test-reporter-destination'


def detect_node_report_outside(command):
    """Return the path if a segment gives `node` a test report destination
    outside the places a command may write (commands._dest_allowed), else None.
    Node overwrites that file. A relative path under `env -C DIR` is judged
    from DIR."""
    for folder, run in _env_folder_runs(command):
        words = run.tokens
        if _program(words[0]) != 'node':
            continue
        for i, word in enumerate(words[1:], 1):
            flag, has_value, value = word.partition('=')
            if flag != _NODE_REPORT_FLAG:
                continue
            if not has_value:
                value = words[i + 1] if i + 1 < len(words) else ''
            value = _expand_home_spelling(value)
            if value in ('', 'stdout', 'stderr', '/dev/stdout', '/dev/stderr') or is_null_device(value):
                continue
            if not _dest_allowed(os.path.join(os.path.expanduser(folder), os.path.expanduser(value))):
                return value
    return None


# The option each program takes for the folder to work in.
_FOLDER_OPTIONS = {'git': '-C', 'npm': '--prefix', 'yarn': '--cwd'}


def _is_own_npm_root(folder, subcommand):
    """True when npm started in `folder` works on that folder's own package, as
    `--prefix` always does. npm looks above a folder with no package.json. In a
    workspace member, it runs the member's own scripts, and does everything
    else from the workspace root."""
    folder = local_script_path(os.path.expanduser(folder))
    if not folder or not os.path.isfile(os.path.join(folder, 'package.json')):
        return False
    return subcommand in ('run', 'start', 'test') or not any(
        '"workspaces"' in (read_script_file(str(parent / 'package.json')) or '')
        for parent in pathlib.Path(folder).parents)


def _own_folder_option(folder, run):
    """The option that replaces `env -C <folder>` for `run`, the words of a
    call, or None. npm's and yarn's options apply only when the hook approves
    the subcommand (`npm exec` runs its tool in the starting folder whatever
    `--prefix` names) and the call names no folder already. A global npm call
    is out too, since `--prefix` then names where global packages go."""
    program = run[0].removesuffix('.exe') if run else ''
    option = _FOLDER_OPTIONS.get(program)
    if option and program in SUBCOMMAND_SPECS:
        spec = SUBCOMMAND_SPECS[program]
        subcommand = _extract_subcommand(run, spec.get('global_opts', set()), spec.get('flag_style', 'simple'))[0]
        if subcommand not in spec['trusted'] or not {option, '-C', '-g', '--global', '--location'}.isdisjoint(
                word.partition('=')[0] for word in run):
            return None
        if program == 'npm' and not _is_own_npm_root(folder, subcommand):
            return None
    return option


def detect_env_chdir_rewrite(command):
    """Return a block message for the first `env -C DIR` call, behind other
    wrappers too, that does the same job in a form the hook approves, else None:
    a program in `_FOLDER_OPTIONS` takes the folder as its own option, and a
    `python`, `node` or `perl` script runs under `env -C` only when neither DIR nor the
    script path has a `..` (`is_env_chdir_safe` in `scripts.py`). Any other call
    is left to the approval check."""
    for seg in command_segments(command):
        words = strip_command_prefixes(shell_tokenize(split_leading_assignments(seg)[1]))
        while words and (program := _program(words[0])) in WRAPPERS:
            found = split_chdir_option(words[1:]) if program == 'env' else None
            if found:
                folder, run = found
                target = run[0] if run else ''
                option = _own_folder_option(folder, run)
                if option:
                    program = target.removesuffix('.exe')
                    return (f'BLOCKED: `env -C {folder} {program} ...` runs {program} in another folder, which '
                            f'{program} does itself. Re-send it as `{program} {option} <folder> ...`, with the '
                            'folder quoted as you had it.')
                if target in INTERPRETERS:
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


# npm's options that say nothing about which tool `npx` or `npm exec` runs.
_NPM_EXEC_BARE_FLAGS = {'--yes', '-y', '--no', '--no-install'}


def _npm_exec_call(words):
    """(the folder `--prefix` or `-C` names, or '', the words of the tool run)
    for an `npx`, `npm exec` or `npm x` call, else None. An option not listed
    here can change what runs, so it gives None. So does a later option in an
    `npm exec` call with no `--`, since npm may read that one as its own."""
    program = _program(words[0])
    if program not in ('npx', 'npm'):
        return None
    folder, in_exec, i = '', program == 'npx', 1
    while i < len(words):
        word = words[i]
        name, joined, value = word.partition('=')
        if name in ('--prefix', '-C'):
            folder = value if joined else ''.join(words[i + 1:i + 2])
            i += 1 if joined else 2
        elif word == '--' and in_exec:
            return folder, words[i + 1:]
        elif word in _NPM_EXEC_BARE_FLAGS:
            i += 1
        elif word.startswith('-'):
            return None
        elif not in_exec:
            if word not in ('exec', 'x'):
                return None
            in_exec = True
            i += 1
        elif program == 'npm' and any(later.startswith('-') for later in words[i:]):
            return None
        else:
            return folder, words[i:]
    return None


# Tools that only test or check code, whatever words follow, so a call may add
# its own words to a script that runs one.
_CHECK_TOOLS = {'eslint', 'jest', 'mocha', 'tsc', 'vitest'}


def _script_run_by(tool, folder):
    """(name, word count) of the script in `folder`'s package.json that `tool`,
    the words of a call, starts with, the longest when several fit, else None.

    The call may add words only for a tool in _CHECK_TOOLS. For any other tool
    they could name a subcommand, a file to run or a folder to delete, and
    naming the script would send that call past the prompt. A script with a
    `pre` or `post` script is out, since `npm run` runs those as well."""
    try:
        scripts = dict(json.loads(read_script_file(os.path.join(folder, 'package.json')) or '{}')['scripts'])
    except (ValueError, KeyError, TypeError):
        return None
    found = []
    for name, text in scripts.items():
        try:
            script = shlex.split(text)
        except (ValueError, AttributeError):
            continue
        if (script and tool[:len(script)] == script and not scripts.keys() & {f'pre{name}', f'post{name}'}
                and (len(tool) == len(script) or tool[0] in _CHECK_TOOLS)):
            found.append((name, len(script)))
    return max(found, key=lambda match: match[1], default=None)


def detect_exec_of_script(command):
    """Return a block message for the first `npx` or `npm exec` call that runs
    what a script in the package already runs, else None. The hook approves
    `npm run <script>`, and prompts for a package runner, which can download
    and run anything.

    The package is the folder `--prefix` or `env -C` names, else the working
    directory. An `npx` call the hook approves as written (`_npx_ok`) is left
    alone, and so is one a wrapper adds words to, which nothing here can read.
    The message names the words to swap and leaves the rest of the call to the
    session, whose quotes and variables these words no longer show."""
    for env_folder, run in _env_folder_runs(command):
        call = None if run.appended else _npm_exec_call(run.tokens)
        if not call or (not env_folder and _program(run.tokens[0]) == 'npx' and _npx_ok(run.tokens[1:])):
            continue
        prefix, tool = call
        folder = os.path.join(env_folder, prefix) if prefix else env_folder
        script = _script_run_by(tool, os.path.expanduser(folder))
        if not script:
            continue
        name, length = script
        # The runner's own `--prefix` leaves the tool in the starting folder, so
        # a file the script names would become the package's file of that name.
        if prefix and any(os.path.exists(os.path.join(resolve_against_cwd(os.path.expanduser(base)), word))
                          for word in tool[1:length] for base in (env_folder or '.', folder)):
            continue
        ran = join(tool[:length])
        start = f'env -C {env_folder} ' if env_folder else ''
        form = join(['npm', 'run', '--silent', name, *(['--prefix', folder] if folder else []), '--'])
        return (f'BLOCKED: `{ran}` is what the "{name}" script runs in the package.json of '
                f'{folder or "the working directory"}, and the hook approves the script, not a package runner. '
                f'Re-send the call with `{form}` in place of `{start}{run.tokens[0]} ... {ran}`, and the rest as '
                "you had it. The script runs in the package's folder, so give file paths relative to that "
                'folder, and drop any flag that only pointed the tool there.')
    return None


def _runs_of(command, program):
    """The words of each run of `program` in `command`, wrappers removed."""
    return (words for words in _launched_runs(command) if _program(words[0]) == program)


_GIT_DIR_OF_A_CHECKOUT = re.compile(r'GIT_DIR=(?:.*[/\\])?\.git(?:[/\\]worktrees[/\\][^/\\]+)?[/\\]?$')


def detect_git_dir_script(command):
    """True if a python, node or perl script that runs unread is given `GIT_DIR`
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


# Programs run as `python -m <module>` by mistake, as {module: program}.
_PROGRAMS_RUN_AS_MODULES = {
    'py_spy': 'py-spy',
    **{name: name for name in (
        'awk', 'cat', 'cut', 'find', 'grep', 'head', 'sed', 'sort', 'tail', 'tee', 'tr', 'uniq', 'wc', 'xargs')},
}


def _cwd_has_module(name):
    """True when the working directory holds a module or folder called `name`,
    which `python -m name` could find."""
    cwd = os.environ.get('CLAUDE_CWD', os.getcwd())
    return (os.path.isdir(os.path.join(cwd, name))
            or any(module.name == name for module in pkgutil.iter_modules([cwd])))


def _has_module(name):
    """True when `python -m name` could find code: a module this Python has
    installed, or one _cwd_has_module finds."""
    return importlib.util.find_spec(name) is not None or _cwd_has_module(name)


def _python_module(words, program):
    """The module `<program> -m` runs in `words`, else None. Read only up to the
    module name: a redirect or wildcard after it would leave the call unread."""
    if '-m' not in words:
        return None
    kind, value = classify_interpreter_call(join(words[:words.index('-m') + 2]), program)
    return value[0] if kind == 'module' else None


def detect_program_run_as_module(command):
    """Return `(module, program)` when a python (PYTHONS) runs `-m <module>` for a
    program in _PROGRAMS_RUN_AS_MODULES and no module of that name exists
    (_has_module), else None. The call then fails as written, with any
    arguments, ones xargs adds included. A launcher's version word
    (`py -3`) is dropped first, whichever version it names, since
    `classify_interpreter_call` reads only `-3`. A command for another computer gives None, since this computer's
    modules say nothing about what is installed there."""
    if on_another_computer():
        return None
    for run in _program_runs(command):
        program, words = _program(run.tokens[0]), list(run.tokens)
        if program not in PYTHONS:
            continue
        if program in PY_LAUNCHERS and re.fullmatch(r'-(\d[\d.-]*|V:.+)', ''.join(words[1:2])):
            words = [words[0], *words[2:]]
        module = _python_module(words, program)
        if module in _PROGRAMS_RUN_AS_MODULES and not _has_module(module):
            return module, _PROGRAMS_RUN_AS_MODULES[module]
    return None


def detect_package_run_as_module(command):
    """Return `(module, distributions)` when `command` runs `python -m <module>`
    with the hook's own `python` (_hooks_python_modules) on an installed package
    that has no `__main__`, so the call fails as written, else None.

    Left alone: a dotted name, since finding it would import its parent; a name
    the working directory holds; a folder no installed distribution claims; and
    a distribution with a console or GUI
    entry point, a command that may be what the call was after.
    packages_distributions needs Python 3.10, and before 3.12 lists only
    distributions that record their top-level names."""
    owners = getattr(importlib.metadata, 'packages_distributions', None)
    for module in _hooks_python_modules(command):
        if not owners or not module.isidentifier() or module.startswith('__') or _cwd_has_module(module):
            continue
        spec = importlib.util.find_spec(module)
        if spec is None or spec.submodule_search_locations is None:
            continue
        if importlib.machinery.PathFinder.find_spec('__main__', list(spec.submodule_search_locations)):
            continue
        names = list(dict.fromkeys(filter(None, owners().get(module, ()))))
        if names and not any(entry.group in ('console_scripts', 'gui_scripts')
                             for name in names for entry in importlib.metadata.distribution(name).entry_points):
            return module, names
    return None


def detect_icacls_second_name(command):
    """True when an `icacls` run is given two file names. It takes one name and
    then `/` switches, so the call fails as written with `Invalid parameter`.
    Only a word that starts like a path counts as a name, so a switch, an empty
    or unreadable variable, a comment or a `&` is left alone."""
    for words in _runs_of(command, 'icacls'):
        args = [_expand_variables(word) for word in words[1:3]]
        if len(args) == 2 and all(re.match(r'[\w.~\\]', word) or is_slash_folder_path(word) for word in args):
            return True
    return False


def _hooks_python_modules(command):
    """The modules `command` runs as `python -m <module>` with the `python` the
    hook itself runs as, so a module that Python can't import is missing for the
    command too. Empty when the command may find its modules elsewhere: it is for
    another computer, or it activates an environment, sets where Python looks,
    installs something, or runs a tool that can do any of these. Modules run by
    an interpreter under another name or a path are not listed."""
    if on_another_computer() or re.search(r'activate|install|PATH=|PYTHONHOME=', command):
        return []
    runs = list(_program_runs(command))
    if any(run.tokens[0] in ('source', '.', 'workon', 'pyenv', 'conda', 'uv', 'poetry') for run in runs):
        return []
    return list(filter(None, (_python_module(list(run.tokens), 'python')
                              for run in runs if run.tokens[0] == 'python')))


def detect_missing_flake8(command):
    """True when `command` runs `python -m flake8` with the hook's own `python`
    (_hooks_python_modules), flake8 isn't there to run (_has_module) and
    pyflakes, which the hook approves, is."""
    return ('flake8' in _hooks_python_modules(command)
            and not _has_module('flake8') and _has_module('pyflakes'))


def detect_native_process_substitution(command):
    """Return the name of a native Windows program `command` hands a `<(...)`
    or `>(...)` path as an argument, else None.

    Git Bash writes such a group as `/proc/<pid>/fd/<n>`, which only its own
    MSYS programs (`<git>/usr/bin`) can open, so the call fails as written.
    A program counts as native when `_find` or `_which` locates it anywhere
    else. A builtin, a function, a name that isn't found or a program given by
    relative path is left alone, and so is a substitution fed to stdin
    (`jq . < <(...)`), which any program reads, or one that belongs to a
    wrapper (`xargs -a <(...)`)."""
    if os.name != 'nt':
        return None
    for body in process_substitution_bodies(command):
        inner = detect_native_process_substitution(body)
        if inner:
            return inner
        # Emptied, so what is inside neither splits the command around it
        # nor reads as the outer program's own argument.
        command = command.replace(f'({body})', '()', 1)
    for seg in command_segments(command):
        if not process_substitution_bodies(seg):
            continue
        root = _git_root()
        if not root:
            return None
        msys = os.path.normcase(os.path.join(root, 'usr', 'bin'))
        for words in _launched_runs(seg):
            if not any('<(' in word or '>(' in word for word in words[1:]):
                continue
            if _is_relative_path(words[0]):
                continue
            name = _program(words[0])
            # `_which` also finds a `.cmd` or `.bat` shim, which is as native as an `.exe`.
            found = _find(name) or _which(name)
            if found and os.path.normcase(os.path.dirname(found)) != msys:
                return name
    return None


_BARE_PROGRAM_NAME = re.compile(r'^[\w.+-]+$')
# The `#!` lines treated as running `py`'s default python. `env python3` is one,
# though `py` searches PATH for `python3` on it, so a different `python3` first
# on PATH would run. Other lines can pick another python (`env python` takes the
# first `python` on PATH).
_DEFAULT_PY_SHEBANG = re.compile(r'#!\s*/usr/(?:bin/env\s+python3|(?:bin|local/bin)/python3?)\s*')
# The starred line of `py -0p`, which lists the installed pythons.
_PY_DEFAULT_LINE = re.compile(r'^\s*(?:-\S+)?\s+\*\s+(.+?)\s*$', re.MULTILINE)


def _default_py():
    """The python `py` runs by default, as `py -0p` lists it, else None. Listing
    starts no interpreter, and `py` is found as `unknown_flags.py` finds a
    program, never in the working directory."""
    py = _find('py')
    if not py:
        return None
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            result = _run([py, '-0p'], folder, dict(os.environ))
    except (OSError, subprocess.SubprocessError):
        return None
    found = _PY_DEFAULT_LINE.search(result.stdout)
    return found[1] if found else None


def _keeps_default_python(words, name):
    """True when `py` given this python call's arguments would run its default
    python: no virtual environment is active, and the script the call runs has
    no `#!` line, or one in _DEFAULT_PY_SHEBANG. A call that names no code
    fails, since `xargs` may append a script the hook can't see."""
    kind, script = classify_interpreter_call(join(words), name)
    if os.environ.get('VIRTUAL_ENV') or kind in ('unknown', 'stdin'):
        return False
    if kind != 'file':
        return True
    try:
        with open(local_script_path(script) or '', encoding='utf-8-sig', errors='replace') as handle:
            first = handle.readline(200).rstrip('\r\n')
    except OSError:
        return False
    return not first.startswith('#!') or bool(_DEFAULT_PY_SHEBANG.fullmatch(first))


def _program_words(command):
    """The words of each program `command` names: every segment's own command,
    a wrapper included, and what a wrapper launches. Redirections are left out."""
    for seg in command_segments(command):
        text = (strip_redirections(seg) or seg).strip()
        if text:
            yield [command_token(text), *shell_tokenize(split_leading_assignments(text)[1])[1:]]
            yield from _launched_runs(text)


def detect_full_path_program(command):
    """Return `(path, name)` for the first program `command` runs by a path,
    wrapped or not, when `name` runs that same file, else None. `name` is the
    path's bare name looked up on PATH, or `py` for a python that is `py`'s
    default and that `py` would run for this call (`pyw` for the `pythonw`
    beside that default).

    The bare name is judged by its own rules, while a path into a folder any
    program running as the user can write can't be told from a planted file
    (`is_admin_only_program` in `paths.py`), so the path prompts, or runs
    unjudged where the rules trust the folder; the exceptions, judged by name,
    are the PER_USER_PROGRAMS files and the programs approve._is_path_program
    names. Asking for the name sends the
    same program through the rules built for it, with nothing lost.
    Only a program with no extension or `.exe` counts (a script or batch file
    has its own rules), and PATH is searched without the working directory,
    as bash does. A command that arrives over ssh
    gives None, since the bare name may not be found there;
    approve._is_path_program covers it."""
    if over_ssh():
        return None
    for words in _program_words(command):
        token = words[0]
        if token == ASSIGNMENT_ONLY or not re.search(r'[/\\]', token):
            continue
        base = re.split(r'[/\\]', token)[-1]
        name = base[:-4] if base.lower().endswith('.exe') else base
        if '.' in name or not _BARE_PROGRAM_NAME.match(name):
            continue
        local = local_script_path(token)
        if not local or not os.path.isfile(local):
            continue
        if is_file_name_runs(name, local):
            return token, name
        try:
            if name in ('python', 'python3', 'pythonw') and _keeps_default_python(words, name):
                default, launcher = _default_py(), 'py'
                if default and name == 'pythonw':
                    # `python3.14t.exe`'s windowless twin is `pythonw3.14t.exe`, not `pythonw.exe`.
                    windowless = os.path.basename(default).replace('python', 'pythonw', 1)
                    default, launcher = os.path.join(os.path.dirname(default), windowless), 'pyw'
                if default and os.path.samefile(default, local):
                    return token, launcher
        except OSError:
            continue
    return None


PATH_SETTERS = DECLARERS | {'env'}
# A `PATH` assignment with a drive letter opening one of its folders.
_DRIVE_LETTER_PATH = re.compile(r'PATH\+?=(.*[;:])?[A-Za-z]:[\\/]', re.DOTALL)


def detect_drive_letter_path(command):
    """True when `command` sets `PATH`, ahead of a command or through one of
    PATH_SETTERS, to a value holding a drive-letter folder. Git Bash splits `PATH`
    at every `:`, so `C:\\Windows` arrives as a folder `C`, taken from the working
    directory, and a folder `\\Windows`. Some such values still find their
    program, but the `/c/...` form always does and the hook can check it."""
    # The second walk keeps an `env` whose options the first can't read.
    for run in (*(run for seg in command_segments(command) for run in _program_runs(seg.strip().lstrip('({ '))),
                *(run for _, run in _env_folder_runs(command, read_env_folder=False))):
        given = [*run.env_set, *itertools.takewhile(lambda word: re.match(r'\w+\+?=', word), run.tokens)]
        if _program(run.tokens[0]) in PATH_SETTERS:
            given += run.tokens[1:]
        if any(map(_DRIVE_LETTER_PATH.match, given)):
            return True
    return False


# Programs with their own argument rules, which `start` or `explorer` may be handed: script
# interpreters, Notepad, the OneDrive client, and the browsers. The interpreters ending in `w` are
# windowless and drop the output a session needs, so the direct form leaves off the `w`.
_DIRECT_ONLY_PROGRAMS = ({*INTERPRETERS, 'notepad', 'onedrive'}
                         | HEADLESS_BROWSER_NAMES)


def _start_targets(args):
    """What `start` launches, then that target's arguments. A first word holding
    a space, unless it names one of _DIRECT_ONLY_PROGRAMS, is a window title, so
    the program follows it."""
    targets = start_positionals(args)
    if len(targets) > 1 and re.search(r'\s', targets[0]) and _program(targets[0]) not in _DIRECT_ONLY_PROGRAMS:
        return targets[1:]
    return targets


def _app_path(name):
    """The file Windows' `App Paths` registry key names for `name`, or None. The
    machine-wide entry comes first, since an install in an admin-only folder
    runs unprompted by its path (runs_unvetted_copy in approve.py says what
    else does)."""
    try:
        import winreg
    except ImportError:
        return None
    key = rf'SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{name}.exe'
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            return winreg.QueryValue(hive, key).strip('"') or None
        except OSError:
            continue
    return None


def _per_user_path(name):
    """The installed PER_USER_PROGRAMS file for `name`, or None."""
    return next((path for path in per_user_paths() if _program(path) == name and os.path.isfile(path)), None)


def _opened(words):
    """`(opener, targets)` when `words` run `start` or `explorer`, else
    `(None, [])`: what it opens, then that target's arguments. `explorer` takes
    one word, and its `/select,` only shows a file in its folder."""
    opener = words[0].lower().removesuffix('.exe')
    if opener == 'start':
        return opener, _start_targets(words[1:])
    if opener == 'explorer' and len(words) == 2 and not re.match(r'(?i)//?select,', words[1]):
        return opener, words[1:]
    return None, []


def detect_opened_direct_only(command):
    """`(opener, program, direct, arguments)` for the first of
    _DIRECT_ONLY_PROGRAMS `command` hands to `start` or `explorer`, else None:
    the word as written, what to run instead, and what to put after it. With no
    arguments to carry over, `arguments` names ones the direct call accepts,
    since a bare OneDrive or Notepad call prompts.
    A browser's folder and OneDrive's are usually off Git Bash's PATH, so for a
    browser or OneDrive named bare, the message names the installed file. It
    replaces a `%VAR%` with its value, since Git Bash leaves it unexpanded.
    Either opener hides the program from the checks a direct call gets, and
    `start` looks in the launch folder for it before PATH. `&` is the form that
    stands in for them: the process outlives the call, and it is not a
    background task, which the harness can stop when memory runs low.
    A URL, or a word bash would resolve to a folder, with nothing after it,
    only opens, so it passes. So does a word handed to `explorer` that doesn't
    end in `.exe`, which may name a folder the hook can't see yet."""
    for words in _program_words(command):
        opener, targets = _opened(words)
        if not targets or (len(targets) == 1 and (is_launch_target_safe(targets[0]) or is_folder(_expand_vars(targets[0])))):
            continue
        if opener == 'explorer' and not targets[0].lower().endswith('.exe'):
            continue
        if _program(targets[0]) in _DIRECT_ONLY_PROGRAMS:
            written = re.sub(r'%([^%]+)%', lambda m: os.environ.get(m[1], m[0]), targets[0])
            direct = re.sub(r'(?i)w(?=(\.exe)?$)', '', written.replace('\\', '/'))
            name = _program(direct)
            if name in HEADLESS_BROWSER_NAMES | {'onedrive'} and '/' not in direct:
                path = _app_path(name) or _per_user_path(name)
                direct = path.replace('\\', '/') if path else f'<full path of {name}>'
            arguments = '<the same arguments>' if len(targets) > 1 else {
                'onedrive': '//background', 'notepad': '<a file>'}.get(name, '<the arguments it needs>')
            return opener, targets[0], f'"{direct}"' if '/' in direct else direct, arguments
    return None


def detect_start_image(command):
    """`(opener, image)` for the first image `command` opens with `start` or
    `explorer`, else None. Each one leaves a Photos window running until
    someone closes it. Only the thing opened counts, not a program's arguments.
    A web URL opens in the browser, and `explorer /select,<image>` only shows
    the file in its folder. The extension is read from the whole word, so
    `shot#1.png` counts."""
    for words in _program_words(command):
        opener, targets = _opened(words)
        for target in targets[:1]:
            if (not re.match(r'(?i)https?://', target)
                    and os.path.splitext(target)[1].lower() in IMAGE_EXTENSIONS):
                return opener, target
    return None


# Russell's own marketplaces, whose updates go through ship-plugin's sync: the MARKETPLACES in its ship.py.
_OWN_MARKETPLACES = ('rrrutledge-claude-code-plugins', 'personal-ai-pod')


def detect_own_marketplace_update(command):
    """The path of ship-plugin's ship.py when `command` updates one of Russell's own marketplaces or a plugin
    from one by hand, else None. None too where ship-plugin isn't installed."""
    updates = [(call, name) for call in ('marketplace update', 'update') for name in _OWN_MARKETPLACES]
    if not any(_program(words[0]) == 'claude' and plugin_marketplace_call(words[1:]) in updates
               for words in _launched_runs(command)):
        return None
    path = session_mgr.plugin_file('ship-plugin', os.path.join('skills', 'ship-plugin', 'scripts', 'ship.py'))
    return path and os.path.normpath(path).replace('\\', '/')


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
                'cleanup. Rewrite the path with forward slashes, in quotes if it holds spaces: C:/Users/..., '
                'or /c/Users/... for a program that reads `C:` as a host name. Then re-run.')

    html_escape = detect_html_escape(command if written is None else written)
    if html_escape:
        return (f'BLOCKED: The command you wrote contains the HTML escape "{html_escape}" outside '
                'quotes. Bash does not decode it. Re-send the command with the plain characters: '
                '& for &amp;, < for &lt;, > for &gt;. If you meant the literal text, put it in quotes.')

    if detect_env_chdir_pr_create(command):
        return ('BLOCKED: `gh pr create` is run through `env -C`. Drop `env -C <folder>` and run '
                '`gh pr create --head <branch> ...` from your working directory. Add '
                '`--repo <owner>/<name>` if the folder is a different repo, and point `--body-file` '
                'at the file from your working directory.')

    if detect_checkout_stage_whole_tree(command):
        return ('BLOCKED: `git checkout --ours/--theirs -- .` overwrites every conflicted file with one '
                'side at once, discarding the text you resolved by hand, and nothing committed brings '
                'it back. Name each file instead: list them with `git diff --name-only --diff-filter=U`, '
                'then run `git checkout --ours -- <file> <file>` (or `--theirs`). Add `-C <dir>` '
                'in front for another repo.')

    live_config = detect_live_config_switch(command)
    if live_config:
        return (f'BLOCKED: {live_config} holds the Claude config every session on this computer is running, so it '
                'stays on `main`. Do branch work in a linked worktree of it:\n'
                f'- new branch: `git -C "{live_config}" worktree add .claude/worktrees/<name> -b <branch> main`\n'
                f'- existing branch: `git -C "{live_config}" worktree add .claude/worktrees/<name> <branch>`\n'
                f'- pull request: `gh pr checkout <n> --worktree "{live_config}/.claude/worktrees/<name>"`\n'
                'Edits you already made here stay live until you move them: make them again in the worktree, then '
                'restore just your own files here. To restore a file, put it after `--`: `git checkout -- <file>`. '
                'If this checkout is off `main` now, `git switch main` puts it back.')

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
        return (f'BLOCKED: `{cloud_batch}` is run through its batch file, which the tool\'s own rules don\'t cover. '
                f'Run the same call as plain `{cloud_batch}` (no path, no .cmd): PATH finds the '
                'same tool, and the hook judges it by the tool\'s own rules.')

    if detect_tofu_by_path(command):
        return ('BLOCKED: `tofu`/`terraform` is run by a path into a folder that is not admin-only. '
                'Call the bare name instead (`tofu -chdir=<dir> init ...`), which resolves through '
                'PATH to the installed program and which the hook can judge.')

    table_block = block_message(list(_launched_runs(command)))
    if table_block:
        return table_block

    sync_script = detect_own_marketplace_update(command)
    if sync_script:
        host, where = ((' --host <host>', 'here, with the host your ssh call names (a key or port it '
                        'needs goes in `~/.ssh/config`),') if on_another_computer()
                       else ('', 'exactly'))
        return (f'BLOCKED: This updates plugins from one of Russell\'s own marketplaces by hand. Run {where} '
                f'`python "{sync_script}" --sync-only{host}` as its own command: it '
                'updates every Claude account on the machine and runs each plugin\'s post-update steps.')

    opened = detect_opened_direct_only(command)
    if opened:
        opener, written, direct, arguments = opened
        folder = ' (give full paths if `start //d` set the folder)' if opener == 'start' else ''
        page = (' Write a local page as a `file:///` URL.'
                if _program(written) in HEADLESS_BROWSER_NAMES else '')
        return (f'BLOCKED: `{opener}` runs `{written}` where the hook can\'t check it. Run it directly: '
                f'`{direct} {arguments} &` keeps it running after the call returns{folder}. '
                'To be notified when it finishes, drop the `&` and set `run_in_background: true`; '
                'the harness can stop such a task when '
                f'memory runs low, so use `&` for a server that has to stay up.{page}')

    image = detect_start_image(command)
    if image:
        opener, target = image
        return (f'BLOCKED: `{opener}` would open the image "{target}" in a Photos window that stays open and '
                'keeps using CPU. Send it with the SendUserFile tool (display `render`) instead, with its path '
                'beside it. In a session without SendUserFile, give the path alone.')

    as_module = detect_program_run_as_module(command)
    if as_module:
        module, program = as_module
        hint = (' If it is not on PATH, `pip show -f py-spy` lists where it was installed.'
                if module == 'py_spy' else '')
        return (f'BLOCKED: `python -m {module}` fails: `{program}` is a program and no Python module. '
                f'Run the program with the same arguments: `{program} <args>`.' + hint)

    if detect_icacls_second_name(command):
        return ('BLOCKED: `icacls` takes one name per call, so a second name fails with `Invalid parameter`. '
                'Run one `icacls` call per name, keeping the switches on each: `icacls A; icacls B` to read '
                'permissions. Send each permission change as its own Bash call.')

    if detect_missing_flake8(command):
        return ('BLOCKED: `python -m flake8` fails: flake8 isn\'t installed. Run `python -m pyflakes <files>`, '
                'naming the files or using a plain `*` wildcard. It takes no flake8 options and does not '
                'check line length.')

    native = detect_native_process_substitution(command)
    if native:
        return (f'BLOCKED: `{native}` is a native Windows program, and it cannot open the `/proc/...` path Git '
                'Bash makes for `<(...)` or `>(...)`, so this call fails. Pipe the data instead: '
                f'`producer | {native} ...` (with `-` where {native} needs it to read stdin), or '
                f'`{native} ... | consumer` in place of `>(...)`. To compare two outputs, `diff <(a) <(b)` '
                'works. Where one pipe cannot carry the data, have the producing program write a file in .tmp/ with '
                'its own output option, or do both steps in a .tmp/ Python script.')

    spec_block = detect_spec_block(command)
    if spec_block:
        return spec_block

    misspelled = detect_misspelled_own_host(command)
    if misspelled:
        written, listed = misspelled
        return (f'BLOCKED: `{written}` is not how `trusted_ssh_hosts` spells that computer, and ssh matches its '
                f'`Host` settings by exact spelling. Write it as `{listed}`. If `{written}` is a different computer, '
                'ask the user how to reach it.')

    if detect_ssh_local_status(command):
        return ('BLOCKED: this shell fills in the `$?` in your `ssh` command before sending it, so the other '
                'computer would print the status of this shell, not of the command ahead of it there. Write it '
                'as `\\$?`, or single-quote the remote command when it holds no `\'` and no other `$`.')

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

    if detect_drive_letter_path(command):
        return ('BLOCKED: this `PATH` names a folder by drive letter, and Git Bash splits `PATH` at every `:`, '
                'the one after a drive letter included. Write each folder the Git Bash way, joined by `:`, and '
                'give the list through `env`: `env "PATH=/c/Windows/System32:/c/Program Files/Git/cmd" '
                '<command>`. A Windows program still receives the Windows form.')

    full_path = detect_full_path_program(command)
    if full_path:
        return (f'BLOCKED: `{full_path[0]}` is a program given by its full path, and `{full_path[1]}` on '
                f'PATH runs that same file. Re-send the command with `{full_path[1]}` in place of the path: '
                'the hook judges that name by its own rules, and cannot tell a program at a path in a '
                'user-writable folder from a planted file.')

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

    mode_switch = detect_mode_switch_write(command)
    if mode_switch:
        return mode_switch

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
        if word.lower().removesuffix('.exe') in _POWERSHELL_PROGRAMS:
            from .commands import is_powershell_safe
            if not is_powershell_safe(seg):
                return _POWERSHELL_REASON
        if terminal_tab.is_terminal_program(word) and terminal_tab.is_refused_powershell(seg):
            return ('BLOCKED: PowerShell run in a Windows Terminal tab (wt). The hook can\'t check what a '
                    f'PowerShell command does. Use {terminal_tab.ALLOWED_FORMS}.')
        if sed_has_inplace_flag(seg):
            return ('BLOCKED: sed in-place edit (-i, -i<suffix>, --in-place) rewrites the file with no '
                    'undo, and on Windows/MSYS it mangles files and symlinks. Use the Edit tool for a '
                    'single-file change, or write a Python script in .tmp/ for a bulk edit.')

    filename = _subprocess_in_tmp_python(command)
    if filename:
        return (f'BLOCKED: Script "{filename}" uses subprocess, which .tmp/ scripts must not, per CLAUDE.md. '
                f'{PROGRAMS_REMEDY} For API calls, use a client library (urllib.request, requests, etc.).')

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
                'first word and no variable set: `env -C <checkout> python <script> ...` (or `node` or `perl`). Give the '
                'checkout, the script and any file argument as full paths with no `..`. <checkout> is the '
                'folder holding `.git`; for `.git/worktrees/<name>`, the `gitdir` file there names '
                '`<checkout>/.git`.')

    inline_flag, inline_alternative = detect_inline_script(command)
    if inline_flag:
        return (f'BLOCKED: Inline script flag "{inline_flag}" can\'t be validated inline. '
                f'{inline_alternative}')

    if detect_wrapper_picks_script(command):
        return ('BLOCKED: `xargs` or `find -exec` is choosing which script Python, node or perl runs, and the hook '
                'never sees those file names. Name each script as its own command instead, listing the files '
                'first if needed: `python tests/test_a.py 2>&1; python tests/test_b.py 2>&1`. For a pytest '
                'suite, run `python -m pytest <files or folder>`.')

    fed = detect_fed_file_names(command)
    if fed:
        return (f'BLOCKED: `xargs` or `find -exec` is handing "{fed}" arguments the hook never sees, so it can\'t '
                f'check what "{fed}" would do. Run `{fed}` directly with every argument written out, one command '
                'per line, listing the files or folders first in a separate call if needed. The output comes '
                'back to you, so no script or pipe is needed to collect it.')

    subcommand = detect_xargs_git_revisions(command)
    if subcommand:
        return (f'BLOCKED: `xargs` is handing `git {subcommand}` words the hook never sees, and one such as '
                '`--output=<file>` would write a file. Pipe the revisions, one per line, to '
                f'{_STDIN_REVISION_FORMS[subcommand]}, keeping your other flags. That runs unprompted. It reads '
                'every line in one walk, so when each line needs its own run (a `git log -n` above 1, a `-1` filtered by a '
                'path,`--grep` or `--author`, a range, a file or blob to show), run one call per line with the value '
                'written out. If the input is file paths, keep `xargs` and put `--` before them. If it is a '
                'flag\'s value, attach it to the flag (`-S{}`, `--grep={}`).')

    # Before the redirection rules, whose `cat file | command` advice would lead here.
    interpreter = detect_stdin_script(command)
    if interpreter:
        suffix = language_of(interpreter)['temp_suffix']
        return (f'BLOCKED: "{interpreter}" is reading its code from stdin, which can\'t be safety-checked. '
                f'Don\'t feed code through stdin: write it to .tmp/<name>.{suffix} with the Write tool and run '
                f'that file directly: {interpreter} .tmp/<name>.{suffix}. To check the version, run: '
                f'{interpreter} --version')

    stdin_shell = detect_stdin_shell(command)
    if stdin_shell:
        return (f'BLOCKED: "{stdin_shell}" is reading its commands from stdin, which can\'t be '
                f'safety-checked. {SHELL_SCRIPT_REMEDY}')

    shell_script = detect_shell_script(command)
    if shell_script:
        return (f'BLOCKED: "{shell_script}" is a shell script, and shell scripts cannot be '
                f'safety-checked (quoting, globbing and eval hide what they run). {PROGRAMS_REMEDY} '
                f'If {shell_script} has such logic, port that part to .tmp/<name>.py, without subprocess, and '
                'run: python .tmp/<name>.py')

    batch_file = detect_own_batch_file(command)
    if batch_file:
        return (f'BLOCKED: "{batch_file}" is a batch file in a scratch folder. Write your own scripts '
                f'in Python. {PROGRAMS_REMEDY} '
                f'If {batch_file} has such logic, port that part to .tmp/<name>.py, without subprocess, and '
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
                '  • For npm: Use --prefix to specify the package folder:\n'
                f'      npm --prefix {cd_target} test\n\n'
                '  • For file operations: Use paths relative to the current directory.\n\n'
                'The Bash tool\'s working directory is already set correctly. Just run commands directly.')

    # This check reads the working directory, so it runs after the `cd` blocks.
    package = detect_package_run_as_module(command)
    if package:
        module, names = package
        return (f'BLOCKED: `python -m {module}` fails: the package `{module}` has no `__main__`, so Python cannot '
                f'run it. `python -m pip show {" ".join(names)}` gives the version and summary of each installed '
                f'distribution that provides `{module}`; add `-f` to list the installed files.')

    script_exec = detect_exec_of_script(command)
    if script_exec:
        return script_exec

    assigned = detect_variable_assignment(command)
    if assigned:
        return (f'BLOCKED: Variable assignment "{assigned}=..." followed by more commands. Per CLAUDE.md rules, '
                'commands with variable assignments must be written as Python scripts to .tmp/ instead. This '
                'makes them analyzable by the hook and easier to debug. Write a Python script that sets the '
                'variable and runs the commands, then run: python .tmp/script_name.py')

    # A variable doesn't carry to the next Bash call, so a PS4 set in one call never reaches tracing in another.
    if traces_with_ps4(command_segments(command)):
        return ('BLOCKED: This call sets PS4 and turns tracing on, and bash runs any command written in PS4 as it '
                'traces. Drop the PS4 setting and run `set -x; <commands>`. If PS4 ran a command, run that command as its own Bash '
                'call first.')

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

    # After every block on the call as written, so those messages come first.
    return detect_wrapped_block(command)


def detect_wrapped_block(command):
    """The block reason for a command that a wrapper or shell keyword runs
    (`timeout 5 git ...`, `then ...`), else None. A wrapper splits a call the
    way `&&` does, and the blocks, most of which read a segment's first word,
    apply to what follows it. Each wrapped segment is swapped for what it runs and judged again with the
    text around it, so the check for a shell reading stdin still sees the
    `curl` that feeds it:
    `curl ... | timeout 60 bash` prompts, as `curl ... | bash` does.

    PowerShell is refused behind any wrapper the hook can read. A segment given
    a variable is otherwise left as written, since the blocks would judge it
    without the variable. A pipeline that holds `env -C DIR` is judged on its
    own, from DIR, so relative paths are read as the command will read them,
    and the rest of the call is judged from the working directory. `xargs` and
    `find` stay in the segment, for the checks on what they feed."""
    marks = []
    split_segments(command, boundaries=marks)
    unwrapped = command
    for start, end in zip([0, *(mark[1] for mark in marks)], [*(mark[0] for mark in marks), len(command)]):
        pipeline = command[start:end]
        swapped, folder = pipeline, ''
        for seg, words in zip(split_segments(pipeline), command_segments(pipeline)):
            words = words.replace('\\\n', '')
            written = shell_tokenize(words)
            inner = words.strip().lstrip(' \t\r\n&({')
            # A `)` with no `(` left to match closes a group around the command.
            while inner.endswith(')') and inner.count(')') > inner.count('('):
                inner = inner[:-1].rstrip()
            rest, plain, changed_to = _peel_wrappers(shell_tokenize(inner))
            if not rest:
                continue
            if _program(written[0]) not in _POWERSHELL_PROGRAMS and any(
                    _program(run.tokens[0]) in _POWERSHELL_PROGRAMS for run in _program_runs(shlex.join(rest))):
                return _POWERSHELL_REASON
            if plain and rest != written:
                swapped = swapped.replace(seg.strip(), shlex.join(rest), 1)
                folder = folder or changed_to
        if folder:
            message = _block_from_folder(swapped, folder)
            if message:
                return message
        elif swapped != pipeline:
            unwrapped = unwrapped.replace(pipeline, swapped, 1)
    return enforce_bash(unwrapped) if unwrapped != command else None


def _block_from_folder(command, folder):
    """enforce_bash's reason for `command` as run in `folder`, else None. A
    folder that isn't there yet (an earlier command makes it) leaves the
    command judged from the working directory."""
    before = os.environ.get('CLAUDE_CWD')
    target = local_script_path(os.path.expanduser(folder))
    try:
        if target and os.path.isdir(target):
            os.environ['CLAUDE_CWD'] = target
        message = enforce_bash(command)
    finally:
        if before is None:
            os.environ.pop('CLAUDE_CWD', None)
        else:
            os.environ['CLAUDE_CWD'] = before
        # The allowed edit rules are read once per run from the working folder's settings, so reset them.
        reset_allowed_edit_rules()
    return message and (f'{message}\n(The blocked call runs in `{folder}` through `env -C`, so point what '
                        'you send instead at that folder.)')


def _peel_wrappers(words):
    """(`words` past leading shell keywords, group openers, assignments and
    wrappers other than `xargs`, False when one of those set a variable, the
    folder `env -C` changes to or '')."""
    plain, folder = True, ''
    while words:
        program = _program(words[0])
        if words[0][:1] in ('(', '{'):
            opened = words[0].lstrip('({')
            words = [opened, *words[1:]] if opened else words[1:]
        elif re.match(r'\w+\+?=', words[0]):
            words, plain = words[1:], False
        elif program in WRAPPERS and program != 'xargs':
            options = wrapper_options(program, words)
            if options is None:
                found = program == 'env' and _drop_env_chdir(words)
                if not found:
                    break
                folder, words = os.path.join(folder, found[0]), found[1]
            else:
                i, env_set, _ = options
                words, plain = words[i:], plain and not env_set
        elif program not in WRAPPERS and strip_command_prefixes(words) != words:
            words = words[1:]
        else:
            break
    return words, plain, folder


def _drop_env_chdir(words):
    """(DIR, `words` without its `-C DIR` or `--chdir`) for an `env` call whose
    other words before that option are env's own, else None."""
    for i in range(1, len(words)):
        found = split_chdir_option(words[i:])
        if found:
            options = wrapper_options('env', [*words[:i], 'command'])
            return (found[0], [*words[:i], *found[1]]) if options and options[0] == i else None
    return None
