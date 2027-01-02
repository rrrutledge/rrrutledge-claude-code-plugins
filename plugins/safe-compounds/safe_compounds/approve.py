"""Bash segment approval: decide whether one command segment uses only trusted
operations. The orchestrator (hook.py) approves a command when every segment
passes this check."""
import os
import re
import shlex

from . import ai, archives, commands, engine, program_forms, rules, terminal_tab, wrappers
from .cloud import HELP_WORD, _program, cloud_tool_name
from .paths import (
    HOME_FOLDER_VARIABLES, is_admin_only_program, is_admin_or_inherited_folder, is_file_name_runs, is_full_local_path,
    is_home_config_dir, is_module_folder, is_null_device, MODULE_PATH_VARIABLES, is_on_inherited_path, is_one_trusted_folder,
    is_per_user_python_folder, is_trusted_location_program, local_script_path, on_another_computer, over_ssh,
)
from .evaluated import runs_text_as_code, turns_on, variables_set
from .go_tests import is_go_test_safe
from .scripts import (
    check_batch_segment, check_direct_script_segment, check_interpreter_segment, check_pytest_segment,
    check_prove_segment, CONTENT_CHECKED_SUFFIXES, INTERPRETERS, LANGUAGES, PYTHONS, SCRIPT_FILE_SUFFIXES, direct_script_language,
    classify_interpreter_call, first_operand_index, is_env_chdir_safe,
    is_unread_script_call,
)
from . import tofu_tests
from .shell import (
    BRACE_LIST, EXPANSIONS, SHELL_BODY_KEYWORDS, SHELL_RESERVED_WORDS, SHELL_STRUCTURE_ONLY, bash_words, command_token, find_url_with_unquoted_glob,
    find_redirections, first_word, is_checked_export, literal_words, raw_words, shell_tokenize, split_leading_assignments,
    strip_redirections, unmark_wildcards,
)
from .wildcards import write_out_wildcards

# Command names, and command-plus-subcommand prefixes, that only read in every
# form, whatever words follow. A wrapper may run such a command when it adds
# arguments the hook never sees (xargs input, find's file names), since no unseen
# argument can make it write, and a prefix is approved run by itself too.
# Of `glab ci`, only the subcommands that read a pipeline or job log are here.
# The rest prompt, each for its own reason:
# - `lint` and `config compile` send a file's contents to the server, so a credential file's contents could be sent.
# - `artifact` writes files.
# - `cancel`, `delete`, `retry`, `run`, `run-trig` and `trigger` change pipelines and jobs. `retry` runs
#   whatever the job does, which its name can't show, so it runs when Russell asks for it in the turn
#   (its entry in `transcript_approvable.json`).
# - `view` can run, retry and cancel.
# The `gh` entries only print or open a browser page under every flag they have.
# `ls` is gh's own alias of `list`. Unseen input can reach the server as a search
# term or a `-R` repository, an exposure accepted for these reads.
READ_ONLY_FOR_UNSEEN_ARGS = frozenset({
    ':', 'basename', 'cat', 'cmp', 'diff', 'dirname', 'du', 'echo', 'false', 'findstr',
    'grep', 'head', 'hexdump', 'jq', 'ls', 'md5sum', 'nl', 'od', 'printf', 'readlink',
    'realpath', 'rev', 'sha1sum', 'sha256sum', 'sha512sum', 'stat', 'strings', 'tac',
    'tail', 'test', 'true', 'wc',
    'glab ci trace', 'glab ci get', 'glab ci list', 'glab ci status',
    'gh pr list', 'gh pr ls', 'gh pr view', 'gh pr diff', 'gh pr checks', 'gh pr status',
    'gh issue list', 'gh issue ls', 'gh issue view', 'gh issue status',
    'gh run list', 'gh run ls', 'gh run view', 'gh run watch',
    'gh repo list', 'gh repo ls', 'gh repo view',
    'gh release list', 'gh release ls', 'gh release view',
    'gh workflow list', 'gh workflow ls', 'gh workflow view',
    'gh label list', 'gh label ls',
    'gh search code', 'gh search commits', 'gh search issues', 'gh search prs', 'gh search repos',
})


# Commands that write, yet may take unseen arguments because nothing those can say
# does anything that can't be undone: a stopped session keeps its conversation.
# One input list can stop every session at once, which is accepted for that reason.
# Each is approved only bare, with no word of its own after it but the `xargs -I`
# replace string. `respawn` and `rm` stay out: input could add `--all` or
# `--discard-unpushed`. A `stop` or `kill` that names its session id may also run
# under another of the user's account folders (is_harmless_setting).
REVERSIBLE_FOR_UNSEEN_ARGS = (('claude', 'stop'), ('claude', 'kill'))


def _stays_as_written(body, count):
    """True when bash passes the first `count` words of `body` as that many
    words. A variable in double quotes stays one word."""
    spans = list(raw_words(body))[:count]
    words = literal_words(body[:spans[-1][1]], keep_quoted=True)
    return words is not None and not any('?' in word for word in words)


def _match_read_only(seg):
    """The READ_ONLY_FOR_UNSEEN_ARGS entry the segment starts with and the words
    that choose the command it runs (the program, any global flags, the entry's
    words), else None.
    The program is read as `first_word` reads it (a path or `.exe` dropped,
    leading assignments and redirections ignored); an entry of several words
    then needs each later word to match exactly, so a quoted word holding
    spaces never stands for several. `gh` may take its global flags
    (`-R owner/repo`) ahead of them, and no word up to the entry's last may be
    one bash could split or rewrite, which would move the entry's words."""
    program = first_word(seg)
    _, body = split_leading_assignments(strip_redirections(seg) or seg)
    words = shell_tokenize(body)
    start = commands._gh_find_group(words)[0] if program == 'gh' else 1
    for entry in READ_ONLY_FOR_UNSEEN_ARGS:
        name, *rest = entry.split()
        end = start + len(rest)
        if name == program and words[start:end] == rest and (not rest or _stays_as_written(body, end)):
            return entry, [words[0], *words[1:start:2], *rest]
    return None


def _read_only_entry(seg):
    """The entry `_match_read_only` finds, else None."""
    match = _match_read_only(seg)
    return match and match[0]


def takes_unseen_args(seg):
    """True when the segment starts with an entry of READ_ONLY_FOR_UNSEEN_ARGS."""
    return _match_read_only(seg) is not None


# A file name that means the same to bash and to Python: relative, with no
# drive letter, `~`, variable or wildcard, and no `..`, which Python drops as
# text where bash first follows a link before it.
_PLAIN_RELATIVE_FILE = re.compile(r'(?!.*\.\.)[\w.][\w./-]*')


# Git subcommands that leave the files in the working tree as they are, unless
# `--output` names one to write.
_GIT_LEAVES_FILES = frozenset({
    'add', 'branch', 'commit', 'diff', 'fetch', 'log', 'push', 'rev-parse', 'show', 'status'})


def _writes_no_file(words):
    """True for a READ_ONLY_FOR_UNSEEN_ARGS or _GIT_LEAVES_FILES command named
    bare, since a path (`bin/test`) can name any script. `words` are the
    segment's `literal_words`."""
    if not words or '/' in words[0] or '\\' in words[0]:
        return False
    if words[0] == 'git':
        return words[1:2] != [] and words[1] in _GIT_LEAVES_FILES and not any(w.startswith('--out') for w in words)
    return takes_unseen_args(shlex.join(words))


def after_first_writer(segments):
    """The segments after the first one that could write a file. Those ahead of
    it (`_writes_no_file`) leave every file as the hook read it, so the one they
    lead up to is judged as if it came first."""
    for i, seg in enumerate(segments):
        if not _writes_no_file(literal_words(strip_redirections(seg) or '')):
            return segments[i + 1:]
    return []


def files_written_by(segments):
    """The files that `segments` are treated as writing, or None when what one of
    them writes is unknown. A command `_writes_no_file` passes writes none, and
    `tee` writes the files it names. Redirections aren't counted: enforce.py
    blocks every one that writes a file before any approval.

    A python, node or perl script that runs unread counts as writing none. It may
    write anything, but it is already approved to do whatever a rewritten file
    could make an earlier call do."""
    written = []
    for seg in segments:
        if is_unread_script_call(strip_redirections(seg) or ''):
            continue
        words = literal_words(strip_redirections(seg) or '')
        if not words:
            return None
        if words[0] == 'tee':
            _, outputs = program_forms.writer_outputs('tee', words[1:])
            outputs = [path for path in outputs if not is_null_device(path)]
            if not all(map(_PLAIN_RELATIVE_FILE.fullmatch, outputs)):
                return None
            written += outputs
        elif not _writes_no_file(words):
            return None
    return written


def _launched(seg):
    """The commands a segment runs: those behind its wrappers, else itself."""
    runs = wrappers.unwrap(shell_tokenize(seg))
    return [wrappers.join(run.tokens) for run in runs] if runs else [seg]


def _is_tofu(command):
    return cloud_tool_name(first_word(command)) in ('terraform', 'tofu')


def leaves_test_files_alone(seg):
    """True for a segment that only reads, or runs tofu or terraform, wrapped or
    not: neither changes what the `run` blocks do in the test files a `tofu test`
    beside it would load (`tofu_tests.py`)."""
    return all(takes_unseen_args(c) or _is_tofu(c) for c in _launched(seg))


# Batch files, whose contents are checked too. Windows runs them in any letter case.
BATCH_SUFFIXES = ('.cmd', '.bat')


# Programs that install under the home folder, which the user can write, and are
# judged by name all the same. Each needs its own checker in program_forms.py. A
# file planted at one of these paths runs unasked in the forms that checker passes
# and can do anything, a risk the user accepted for each entry.
PER_USER_PROGRAMS = (
    'AppData/Local/Microsoft/OneDrive/OneDrive.exe',
    '.local/bin/claude.exe', '.local/bin/claude',
)


def per_user_paths():
    """The full path of each PER_USER_PROGRAMS file."""
    return [os.path.join(os.path.expanduser('~'), program) for program in PER_USER_PROGRAMS]


def _program_word(seg):
    """The word `seg` runs as its program, as bash hands it over, so `~` and
    `$HOME` count where bash would read them as the home folder; else None."""
    body = split_leading_assignments(strip_redirections(seg) or '')[1]
    start, end = next(raw_words(body), (0, 0))
    program = bash_words(body[start:end])
    return program[0] if program else None


def _is_per_user_program(seg):
    """True when the program `seg` starts with (_program_word) is a
    PER_USER_PROGRAMS file, named by its full path. A command that arrives over
    ssh starts in the home folder, so there it may also be named from that
    folder. `find -execdir`, which would run such a name from another folder,
    prompts for it anyway, since none of these programs may take unseen
    arguments (is_run_trusted)."""
    word = _program_word(seg)
    named = word and (is_full_local_path(word) or (over_ssh() and re.search(r'[/\\]', word)))
    local = local_script_path(word) if named else None
    return local is not None and os.path.normcase(local) in {
        os.path.normcase(os.path.normpath(path)) for path in per_user_paths()}


def _is_path_program(seg):
    """True for a command whose program, given by a path (_program_word), is
    judged by its name:

    - a python in a folder PATH names, by its full path. The session can already
      run what is there, as sets_code_loading_variable's accepted risk has it. Over ssh
      (paths.over_ssh) one relative to the folder the command runs in, the home
      folder ssh starts in, counts too, and so does one in the per-user Python
      folder whether or not PATH names it. Elsewhere a relative one prompts,
      since `find -execdir` would run it from another folder. When the command is
      judged for another computer, this computer's PATH and home folder stand
      for the other's, just as the folder rules let this computer's disk stand
      for the other's (ssh_hosts.py).
    - over ssh, on the computer that runs it, any program that is the file its
      bare name runs there, by its full path. A relative one prompts: `find
      -execdir` would run it from another folder, and it passes the reads that
      may run there, while a python doesn't (is_run_trusted)."""
    word = _program_word(seg)
    if not word or not re.search(r'[/\\]', word):
        return False
    local = local_script_path(word)
    if local is None or not is_full_local_path(local):
        return False
    name = os.path.basename(local).removesuffix('.exe')
    folder = os.path.dirname(local)
    if name in PYTHONS:
        if (over_ssh() or is_full_local_path(word)) and is_on_inherited_path(folder):
            return True
        if over_ssh() and is_per_user_python_folder(folder):
            return True
    return over_ssh() and is_full_local_path(word) and not on_another_computer() and is_file_name_runs(name, local)


def runs_unvetted_copy(seg):
    """True when a segment runs a program by a path outside the admin-only
    folders, trusted locations (is_trusted_location_program),
    PER_USER_PROGRAMS and the programs _is_path_program names. The rest of the checks judge a program
    by its file name, and a file elsewhere the user can write could carry any
    name.

    This judges only the program a segment starts with, so a trusted command
    that runs another program named in its arguments (`env`, `exec`,
    `command`, `source`, `timeout`, `xargs`, `find -exec`) still runs that
    program unchecked, so `exec ~/Downloads/git` is approved."""
    token = command_token(seg)
    if '/' not in token and '\\' not in token:
        return False
    if token.endswith(CONTENT_CHECKED_SUFFIXES) or token.lower().endswith(BATCH_SUFFIXES):
        return False
    return not (is_admin_only_program(token) or is_trusted_location_program(seg) or _is_per_user_program(seg)
                or _is_path_program(seg))


# Built-in command groups of `gh` and `glab`. The first word after the program
# is trusted only when it is one of these: the CLI will not let an alias or an
# extension take a built-in's name, so `--help` reaches the built-in and only
# prints usage. Any other first word could name an alias or extension that
# runs. Later words go to the group's own subcommand tree.
# `gh extension` and `gh copilot` stay out, since each can hand `--help` to
# another program: `gh extension exec <name>` and the Copilot CLI.
HELP_GROUPS = {
    'gh': frozenset({
        'agent-task', 'alias', 'api', 'attestation', 'auth', 'browse', 'cache', 'codespace', 'completion',
        'config', 'discussion', 'event', 'gist', 'gpg-key', 'issue', 'label', 'licenses', 'org', 'pr', 'preview',
        'project', 'release', 'repo', 'ruleset', 'run', 'search', 'secret', 'skill', 'ssh-key', 'status',
        'variable', 'workflow',
        # gh's other names for agent-task, attestation, codespace, ruleset and skill
        'agent', 'agent-tasks', 'agents', 'at', 'cs', 'rs', 'skills'}),
    'glab': frozenset({'mr', 'issue', 'ci', 'repo', 'release', 'label', 'milestone', 'variable'}),
}


# Reviewed programs that only print text when their one argument is `--help` or
# `--version`. A program joins by name; one nobody reviewed may ignore the flag and act.
# `bash` and `sh` join for these two flags alone: what else a shell runs is in the
# comment on SHELLS in wrappers.py, and `-n`, which only checks syntax, prompts until reviewed.
# These reviewed programs stay off the list and prompt: `bzip2`, whose `--version` goes on to compress its input;
# `go`, which may download and run the toolchain a go.mod names before it reads a
# flag; and `dash`, `ffplay` and the `ssh` family, which reject one flag or both.
HELP_OR_VERSION_PROGRAMS = frozenset({
    *commands.CWD_FILE_COMMAND_CONFIG, *archives.CHECKERS, 'bash', 'sh',
    'addr2line', 'ar', 'as', 'awk', 'c++', 'cmake', 'code', 'corepack', 'cpack', 'cpp', 'ctest', 'dlltool',
    'dos2unix', 'env', 'envsubst', 'g++', 'gawk', 'gdb', 'gettext', 'gfortran', 'gh', 'glab', 'gpg', 'gpgconf',
    'gzip', 'java', 'javac', 'ld', 'mingw32-make', 'nano', 'nice', 'ninja', 'nm', 'nohup', 'npx', 'objcopy',
    'objdump', 'openssl', 'patch', 'perl', 'pip3', 'ranlib', 'readelf', 'size', 'stdbuf', 'strip', 'tig',
    'timeout', 'unix2dos', 'vim', 'windres', 'winget', 'winpty', 'wsl', 'xargs', 'xz', 'zstd'})


def is_help_request(seg):
    """True for a request that only prints text about the program. Two shapes:

    - A HELP_OR_VERSION_PROGRAMS program whose only argument is `--help` or
      `--version`. The program may be named by a path (runs_unvetted_copy has
      judged it by now) or end in `.exe`, in any case.
    - `gh` or `glab` `<group> [<sub>...] --help` with <group> in HELP_GROUPS.
      The program is exactly `gh` or `glab`, every word before `--help` is a
      plain lowercase name, so no variable, wildcard, quote or option can change
      what is asked, and `--help` is the last word, so it takes no value."""
    tokens = shell_tokenize(seg)
    if len(tokens) == 2 and tokens[1] in ('--help', '--version'):
        return first_word(seg).lower().removesuffix('.exe') in HELP_OR_VERSION_PROGRAMS
    if len(tokens) < 3 or tokens[-1] != '--help' or tokens[1] not in HELP_GROUPS.get(tokens[0], ()):
        return False
    return all(HELP_WORD.fullmatch(word) for word in tokens[1:-1])


def _is_trusted_value_folder(folder):
    """True for a full path (is_full_local_path) with no `~` to a folder in a
    trusted location (is_one_trusted_folder)."""
    if '~' in folder or not is_full_local_path(folder):
        return False
    local = local_script_path(folder)
    return local is not None and is_one_trusted_folder(local)


def _is_path_entry(folder):
    """True for a PATH entry that is admin-only or already on the session's PATH
    (is_admin_or_inherited_folder), or is a full path with no `~` or `%` that
    sits in a trusted location. An empty entry, which means the working
    directory, fails, as does a variable or a relative folder."""
    return is_admin_or_inherited_folder(folder) or ('%' not in folder and _is_trusted_value_folder(folder))


def is_checked_folder_assignment(word):
    """True for an assignment whose name is in the code-loading set but whose
    every folder passes a check, so a script that runs unread may be given it:

    - a MODULE_PATH_VARIABLES name where is_module_folder passes the folder.

    - `PATH=<folder>[:<folder>...]` where every folder passes _is_path_entry,
      so a name looked up on it finds only what an administrator installed,
      what the session could already find, or what runs unread anyway. A `;`
      fails, since a Windows program reads it as one more separator. The
      command chooses the folders' order, so a program in a folder the user
      can write to can win over a system program of the same name.
    - a HOME_FOLDER_VARIABLES name set to one folder in a trusted location
      (_is_trusted_value_folder), so a program loads its user config and
      modules from a trusted location."""
    name, _, value = word.partition('=')
    if name in MODULE_PATH_VARIABLES:
        return is_module_folder(value)
    if name == 'PATH':
        return ';' not in value and all(_is_path_entry(folder) for folder in value.split(':'))
    return name.upper() in HOME_FOLDER_VARIABLES and _is_trusted_value_folder(value)


def names_server(name, value):
    """True for a setting that can point a CLI at another server: one of
    commands.SERVER_VARIABLES, or a repo variable whose value could name a host."""
    upper = name.upper()
    if upper in commands.REPO_VARIABLES:
        return not commands.REPO_VARIABLES[upper].fullmatch(value or '')
    return upper in commands.SERVER_VARIABLES or upper.startswith(commands.SERVER_VARIABLE_PREFIXES)


def sets_code_loading_variable(seg):
    """True when a segment, as written, sets a variable that changes which code
    a later part of the command loads or which server it reaches
    (evaluated.variables_set lists what it sets): PATH, which would turn a
    trusted name into any file the command points at, BASH_ENV, and the rest
    sets_only_inert_variables refuses, one of PROGRAM_OPTION_VARIABLES, or one
    that names a server (names_server). It counts wherever it stands in the command,
    since one that nothing follows is lost when the call ends and so does
    nothing useful.

    An `export` of folders that pass a check (is_checked_export) doesn't count,
    and neither does a value known to load no code (is_inert_python_setting,
    is_switch_off_setting, INERT_SETTINGS), a repo that names no other server
    (commands.REPO_VARIABLES), or a bare `export` of a server or repo variable.
    A writable folder already on PATH is
    an accepted risk: anything that can plant a file there can already edit the
    shell profile. What `env` gives its command is judged by is_run_trusted.

    An assigned name counts in any case, since a Windows program reads it that
    way. A name the shell fills in (`read path`) counts as written, since bash
    alone sees it, unless it names a server: an earlier `export` hands it to a
    program. `set -a`, which exports such a name to programs, and `set -k`,
    which makes a variable of any later `NAME=value` argument, count themselves.
    PS4 counts when it is given text bash could run as it traces; evaluated.py
    judges the tracing of this command."""
    def loads_code(name, value):
        upper = name.upper()
        if names_server(name, value):
            return value != f'${name}'  # a bare `export NAME` leaves the server as it was
        if value is None and (name != upper or name == 'PS4') or value in INERT_SETTINGS.get(upper, ()):
            return False
        if upper == 'PS4':
            return bool(re.search(r'[$`\\]', value))
        if upper == 'FFREPORT':
            return not is_harmless_setting(f'{upper}={value}', ())
        return (upper in PROGRAM_OPTION_VARIABLES or upper.startswith(PROGRAM_OPTION_PREFIXES)
                or not _is_harmless_to_scripts(name, value or ''))

    checked = is_checked_export((strip_redirections(seg) or '').strip())
    return turns_on(seg, 'a', 'allexport') or turns_on(seg, 'k', 'keyword') or any(
        loads_code(name, value) for name, value in variables_set(seg) if value is None or not checked)


def check_shell_keyword(word, seg, trusted):
    """Judge a segment led by a shell keyword (if/then/for/...): True for a
    purely structural keyword, otherwise the full verdict on the command the
    keyword introduces, or False when the keyword isn't the segment's leading
    word. The keyword itself is never judged as a command name. A loop over the
    positional parameters (`for x do ...`) holds its first command in the same
    segment, so that command gets the verdict. None when `word` is not a
    keyword."""
    loop = re.match(r'\s*(?:for|select)\s+\w+\s+do\b(.*)', seg, re.DOTALL)
    if loop:
        return is_segment_trusted(loop[1], trusted)
    if word in SHELL_STRUCTURE_ONLY:
        return True
    if word in SHELL_BODY_KEYWORDS:
        rest = re.sub(rf'^\s*{re.escape(word)}(?=\s|$)', '', seg, count=1)
        return rest != seg and is_segment_trusted(rest, trusted)
    return None


# Programs is_segment_trusted sends to their own checker by name, ahead of the
# trusted set and tool_rules.json. Keep in step with that dispatch.
OWN_CHECKER_NAMES = {'curl', *INTERPRETERS, 'sed', 'start', 'explorer', 'powershell', 'pwsh',
                     'taskkill', 'wt', 'find', 'pytest', 'prove'}


def has_own_checker(word):
    """True when the hook judges `word`, in any spelling Windows runs, with a
    checker of its own. A rule for such a program would let a spelling the
    checker's exact-name dispatch misses (`GIT.exe`) skip that checker, so the
    hook never applies one and the rule proposer never proposes one.
    `mise` is left out: it is a wrapper only as `mise x --` (wrappers.py), which
    is judged before any rule, and its other subcommands take rules."""
    name = word.lower().removesuffix('.exe')
    return bool(
        name.endswith(CONTENT_CHECKED_SUFFIXES) or name in OWN_CHECKER_NAMES or name in commands.SUBCOMMAND_TOOLS
        or name in engine.PROGRAMS or _program(word) in wrappers.SHELLS or _program(word) in wrappers.WRAPPERS.keys() - {'mise'}
        or name in commands.CWD_FILE_COMMAND_CONFIG or name in commands.HEADLESS_BROWSER_NAMES
        or name in program_forms.CHECKERS
        or archives.tool_name(word) or cloud_tool_name(word))


CODE_LOADING_VARIABLES = frozenset({
    'PATH', 'PATHEXT', 'BASH_ENV', 'ENV', 'SHELL', 'IFS', 'PS4', 'PROMPT_COMMAND', 'COMSPEC', 'SYSTEMROOT',
    'WINDIR', 'CLASSPATH', 'EDITOR', 'VISUAL', 'PAGER', 'BROWSER', 'CC', 'CXX', 'AR', 'LD', 'CFLAGS', 'CXXFLAGS',
    'LDFLAGS', 'HOME', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'GOFLAGS', 'GOROOT', 'GOPATH', 'GOENV',
    'GOTOOLCHAIN', 'VIRTUAL_ENV',
})
CODE_LOADING_PREFIXES = (
    'NODE', 'NPM_', 'LD_', 'DYLD_', 'PYTHON', 'PYTEST_', 'OPENSSL_', 'GIT_', 'PERL', 'RUBY', 'GEM_', 'BUNDLE_', 'JAVA', '_JAVA',
    'DOTNET_', 'COR_', 'CGO_', 'UV_', 'PIP_', 'XDG_', 'CLAUDE', 'SAFE_COMPOUNDS', 'SSH_',
    'PY_', 'PYENV', '_PYTHON', '__PYVENV', 'COVERAGE_', 'TCL_', 'TK_', 'MSYS',
)


def sets_only_inert_variables(names):
    """True when no variable in `names` is one that changes which code a
    program loads or runs: the exact names in CODE_LOADING_VARIABLES
    (PATH, BASH_ENV, HOME, ...) and any name starting with a
    CODE_LOADING_PREFIXES entry (NODE_OPTIONS, LD_PRELOAD, PYTHONPATH,
    GIT_SSH_COMMAND, ...). Names compare in upper case, since Windows reads
    them that way. Any other name loads no code in a script; the ones other
    programs act on are PROGRAM_OPTION_VARIABLES."""
    return not any(
        name.upper() in CODE_LOADING_VARIABLES or name.upper().startswith(CODE_LOADING_PREFIXES) for name in names)


# Variables that hand an approved program an option, a config file or a command
# that can make it run another program or write a file. Kept apart from
# CODE_LOADING_VARIABLES, since a script loads no code by them.
PROGRAM_OPTION_VARIABLES = frozenset({
    'TAR_OPTIONS', 'UNZIP', 'UNZIPOPT', 'ZIP', 'ZIPOPT', 'LESSOPEN', 'LESSCLOSE', 'RIPGREP_CONFIG_PATH', 'CURL_HOME',
    'MAGICK_CONFIGURE_PATH', 'GH_BROWSER', 'GH_PAGER', 'GH_CONFIG_DIR', 'GLAB_CONFIG_DIR', 'KUBECONFIG',
    'KUBECTL_EXTERNAL_DIFF', 'AWS_CONFIG_FILE', 'AWS_SHARED_CREDENTIALS_FILE', 'AWS_PAGER', 'AZURE_CONFIG_DIR',
    'AZURE_EXTENSION_DIR', 'CLOUDSDK_CONFIG', 'DOCKER_CONFIG',
})
PROGRAM_OPTION_PREFIXES = ('TF_CLI_', 'CLOUDSDK_PYTHON', 'LESSKEY', 'YARN_')
# Values of these variables that load no code. only_harmless_exports doesn't read
# this table, since MSYS_NO_PATHCONV changes the paths a script is given.
INERT_SETTINGS = {
    **dict.fromkeys(('PAGER', 'GIT_PAGER', 'GH_PAGER', 'AWS_PAGER'), ('', 'cat')),
    'MSYS_NO_PATHCONV': ('1',), 'NODE_ENV': ('development', 'production', 'test'),
}

INERT_PYTHON_SETTINGS = {
    'PYTHONIOENCODING': r'[A-Za-z0-9_-]+(:[a-z]+)?',
    'PYTHONUTF8': r'[01]',
    'PYTHONUNBUFFERED': r'[01]',
    'PYTHONDONTWRITEBYTECODE': r'[01]',
    'PYTHONHASHSEED': r'random|[0-9]{1,10}',
}


def is_inert_python_setting(name, value):
    """True for setting a PYTHON* variable that only sets how the
    interpreter prints, caches or hashes (stream encoding, UTF-8 mode,
    unbuffered output, no .pyc files, the string hash seed) and cannot make it
    load code. PYTHONIOENCODING passes only as a plain
    `encoding[:errorhandler]`, so no path or dotted name reaches the codec
    lookup. Every other PYTHON* name, PYTHONWARNINGS
    (a category can import a module) among them, stays in the code-loading set."""
    pattern = INERT_PYTHON_SETTINGS.get(name.upper())
    return bool(pattern and re.fullmatch(pattern, value))


SWITCH_OFF_SETTINGS = {
    'SAFE_COMPOUNDS_DISABLE_AI': '1',
    'SAFE_COMPOUNDS_NO_LAUNCH': '1',
    'SAFE_COMPOUNDS_NO_FLAG_LOOKUP': '1',
    'SAFE_COMPOUNDS_LOG': '/dev/null',
}


def is_switch_off_setting(name, value):
    """True for one of this plugin's own settings given the one value that only
    turns something off: no AI calls, no investigation or rule-proposer launch,
    no flag lookups, no debug log. A script given one does less than the same
    script given none, and a script given no variables already runs unread. The other SAFE_COMPOUNDS_*
    names stay in the code-loading set, since they take a path that moves a
    write or swaps the config the hook trusts. Exact name and value only."""
    return SWITCH_OFF_SETTINGS.get(name.upper()) == value


def _is_harmless_to_scripts(name, value):
    """True when a variable set to `value` loads no code in a script."""
    return (sets_only_inert_variables([name]) or is_inert_python_setting(name, value)
            or is_switch_off_setting(name, value))


def only_harmless_exports(segments):
    """True when every segment of `segments` that can set a variable or change
    the folder (shell.sets_variables) is an `export NAME=value ...` that loads
    no code, so a later python, node or perl segment can still be read
    (shell.exports_are_harmless).

    A name passes when sets_only_inert_variables does, or when it is one of
    the INERT_PYTHON_SETTINGS with a value its pattern allows
    (is_inert_python_setting). A value with a `$`,
    backtick, `%`, `~`, wildcard, brace or parenthesis fails, since its words
    aren't what the text says. Any other setter (`cd`, `unset`, `source`, a
    bare assignment) fails. MODULE_PATH_VARIABLES and PATH
    exports are left to sets_variables, which doesn't count the ones
    shell.is_checked_export passes."""
    from .shell import sets_variables

    def harmless(seg):
        tokens = shell_tokenize(seg)
        if len(tokens) < 2 or tokens[0] != 'export' or re.search(r'[$`%~*?\[{(]', seg):
            return False
        for token in tokens[1:]:
            name, equals, value = token.partition('=')
            if not equals or not re.fullmatch(r'[A-Za-z_]\w*', name):
                return False
            if not _is_harmless_to_scripts(name, value):
                return False
        return True

    return all(harmless(seg) for seg in segments if sets_variables(seg))


def fixed_script_index(tokens):
    """The index in `tokens`, an interpreter call, of the script the call itself
    names, else None. Words added after it are the script's arguments.

    The script is found by the shortest start of the call that
    classify_interpreter_call reads as running a file, so any option that
    function accepts may come first. The file must end in a script suffix, so a
    word such as `node inspect` doesn't count, and each word ahead of it must be
    plain text, since bash could expand a variable, wildcard or brace into words
    that name another script."""
    for end in range(2, len(tokens) + 1):
        kind, script = classify_interpreter_call(wrappers.join(tokens[:end]), _program(tokens[0]))
        if kind != 'file':
            continue
        plain = all(re.fullmatch(r'[\w=:.,/-]+', word) for word in tokens[1:end - 1])
        return end - 1 if plain and script.endswith(SCRIPT_FILE_SUFFIXES) else None
    return None


def takes_appended_args_unread(run):
    """The words of `run`, from the interpreter through the script, when it is a
    python, node or perl script that takes the arguments a wrapper appends without the
    hook judging them, else None. The script runs unread from a trusted script
    folder (is_unread_script_call), so the hook approves it whatever arguments it
    names, and hidden ones add nothing to that.

    The call must name its script (fixed_script_index), so no appended word can
    be an interpreter option or choose it. The interpreter must be a bare name. A
    run marked `'unfixed'` (wrappers.py) doesn't count, since its script may be a
    different file than the call names, and neither does one with find's `{}` in
    the words returned. The caller checks them for the `xargs -I` replace
    string."""
    if run.appended is not True or not run.tokens or run.tokens[0] not in INTERPRETERS:
        return None
    index = fixed_script_index(run.tokens)
    if index is None:
        return None
    words = run.tokens[:index + 1]
    # Only these words go to is_unread_script_call, which can't parse a `{}` among the arguments.
    if any('{}' in word for word in words) or not is_unread_script_call(wrappers.join(words)):
        return None
    return words


def _takes_reversible_args(run):
    """The words of `run` that choose its command, when it is a
    REVERSIBLE_FOR_UNSEEN_ARGS command given nothing but unseen arguments, else
    None."""
    bare = (run.appended is True and tuple(run.tokens[:2]) in REVERSIBLE_FOR_UNSEEN_ARGS
            and run.tokens[2:] in ([], [run.replace]))
    return run.tokens[:2] if bare else None


HARMLESS_VARIABLES = frozenset({'TZ', 'LANG', 'NO_COLOR', 'FORCE_COLOR'})
# Characters bash hands over as written inside an assignment, so a value of these
# can't split into another command. `%` stays out: ffmpeg expands it in a report
# path, so the file written could differ from the one judged.
PLAIN_VALUE = re.compile(r'[\w@+=:,./-]*')


def _is_report_setting(value):
    """True for an FFREPORT value made of `level=N` and `file=<path>` parts whose
    paths the session may write, as `ffprobe -o` requires. ffmpeg and ffprobe
    replace that file with their log; with no `file=` the log lands in the
    working folder."""
    for part in value.split(':'):
        key, _, setting = part.partition('=')
        if key == 'file':
            if not program_forms._writable(setting):
                return False
        elif key != 'level' or not setting.isdigit():
            return False
    return True


def is_harmless_setting(word, tokens):
    """True for an assignment that changes neither which code runs nor what a
    program may write: a name in HARMLESS_VARIABLES, an LC_ name, an
    FFREPORT that passes _is_report_setting, or a PYTHON* setting that
    is_inert_python_setting passes. The value must be a PLAIN_VALUE.

    Also true for a CLAUDE_CONFIG_DIR given to a `claude` call that reads
    (program_forms.is_claude_read) or stops a session
    (REVERSIBLE_FOR_UNSEEN_ARGS), `tokens` being that command. A config folder
    can name commands Claude runs, so it must be one of the user's own account
    folders (paths.is_home_config_dir)."""
    name, _, value = word.partition('=')
    if name == 'CLAUDE_CONFIG_DIR':
        return (bool(tokens) and _program(tokens[0]) == 'claude'
                and (('claude', *tokens[1:2]) in REVERSIBLE_FOR_UNSEEN_ARGS
                     or program_forms.is_claude_read(tokens[1:]))
                and is_home_config_dir(value))
    if not PLAIN_VALUE.fullmatch(value):
        return False
    if name == 'FFREPORT':
        return _is_report_setting(value)
    return (name in HARMLESS_VARIABLES or bool(re.fullmatch(r'LC_[A-Z]+', name))
            or is_inert_python_setting(name, value))


def is_run_trusted(run, trusted, words):
    """Judge one command a wrapper launches as its own segment, after the
    whole-command block checks. A harmless variable (is_harmless_setting) is
    set aside and the command judged without it, unless the run takes arguments
    the hook can't see, since `xargs -I` input can rewrite an assignment. A
    command given any other variable prompts, as a variable set before a plain
    command is blocked (PATH, GIT_SSH_COMMAND and LD_PRELOAD can each run
    another program), except a python, node or perl script
    that runs unread from a trusted script folder (is_unread_script_call)
    given only variables outside the code-loading set
    (sets_only_inert_variables): that script is trusted code, and a variable
    no interpreter reads reaches only it, unless it names a server (names_server),
    which the CLIs the script runs would read. It may also be given a MODULE_PATH_VARIABLES name,
    PATH or home folder variable that passes is_checked_folder_assignment, or one of
    the switch-off settings (is_switch_off_setting).

    A command may take arguments the hook can't see when nothing they say can
    make it do anything that can't be undone: a script that takes them unread
    (takes_appended_args_unread), a read (READ_ONLY_FOR_UNSEEN_ARGS) or a
    session stop (REVERSIBLE_FOR_UNSEEN_ARGS). Any other command prompts, and so
    does any program run by its path in a trusted location, whatever its name
    says it does (`find -execdir` also resolves its path in another folder). So
    does an `xargs -I` call whose replace string sits in the words that choose
    what runs (the script and every word ahead of it, or the program, a global
    flag and the entry's words), where input would choose the command.

    A CWD_FILE_COMMAND_CONFIG command (cp, mv and the like) is judged on text
    quoted from `words`, variables read, and prompts without them.

    A `gh api` or `glab api` call prompts when bash could make several words of
    one or its words aren't known: the rebuilt text would quote such a word and
    hide a flag in it.

    A program with a spec is judged by the shape engine on `words`, the same
    run read from the words bash hands over, so its quoting holds. When
    `words` is known and bash would expand nothing in it, a python, node or perl call
    is judged on text quoted from `words`, so a quoted `?` or `*` stays
    literal. A run holding a `$` or `~` doesn't qualify: `words` carries the
    expanded value, which would reach the debug log and the AI script check.
    An `ssh` run is judged on its words, each one quoted. Any other run is
    judged on its rebuilt text (`wrappers.join`)."""
    # The values as bash hands them over, so a `$HOME` in a config folder is read.
    given = words.env_set if words and len(words.env_set) == len(run.env_set) else run.env_set
    env_set = [w for w, value in zip(run.env_set, given) if run.appended or not is_harmless_setting(
        value if w.startswith('CLAUDE_CONFIG_DIR=') else w, run.tokens)]
    if run.tokens and _program(run.tokens[0]) in engine.PROGRAMS:
        if env_set:
            return False
        return not run.appended and words is not None and engine.allows(words.tokens, alone=False)
    from .enforce import enforce_bash
    if run.tokens and _program(run.tokens[0]) in ('gh', 'glab') and 'api' in run.tokens and (
            words is None or any(map(BRACE_LIST.search, words.tokens))):
        return False
    if run.tokens and _program(run.tokens[0]) in commands.CWD_FILE_COMMAND_CONFIG:
        # The paths are judged as bash hands them over: rebuilt text would quote
        # a `$HOME` into a folder name. `*` and `?` are judged as written.
        if words is None or any(EXPANSIONS[char] in word for word in words.tokens for char in '[{}'):
            return False
        text = shlex.join(map(unmark_wildcards, words.tokens))
    elif run.tokens and _program(run.tokens[0]) == 'ssh':
        # These tokens are bash's words (_is_written_segment_trusted), so quoting
        # every one keeps a `*` or `~` that ssh sends from being read here.
        text = shlex.join(run.tokens)
    elif (words is not None and _program(run.tokens[0]) in INTERPRETERS
            and not any(mark in word for word in words.tokens for mark in EXPANSIONS.values())
            and not any(re.search(r'[$~]', token) for token in run.tokens)):
        text = shlex.join(words.tokens)
    else:
        text = wrappers.join(run.tokens)
    if enforce_bash(text):
        return False
    names = [word.partition('=')[0] for word in env_set
             if not is_checked_folder_assignment(word) and not is_switch_off_setting(*word.split('=', 1))]
    if env_set and not (
            sets_only_inert_variables(names) and not any(names_server(*word.partition('=')[::2]) for word in env_set)
            and not run.appended and is_unread_script_call(text)):
        return False
    if run.appended:
        own = takes_appended_args_unread(run) or _takes_reversible_args(run)
        chosen = own
        if not own:
            match = _match_read_only(text)
            if not match or is_trusted_location_program(text):
                return False
            chosen = match[1]
        # The replace string is taken from bash's reading, since shlex reads `$'list'` as `$list`.
        # A wildcard in it matches no word here, yet bash may expand it to one.
        if run.replace and (words is None or not words.replace
                            or any(EXPANSIONS[char] in words.replace for char in '*?[')
                            or any(words.replace in word for word in chosen)):
            return False
        if own:
            return True
    return is_segment_trusted(text, trusted)


def find_job_spec_block(segments):
    """A message asking for quotes when a command word among `segments` starts
    with `%`, else None. Bash reads such a word as a background job, which its
    non-interactive shell can't resume. The usual cause is an unquoted format
    string that `|`, `;` or `&` split (`--format=%h|%s`)."""
    for seg in segments:
        word = command_token(seg)
        if word.startswith('%'):
            return (
                f'BLOCKED: this call would fail as written. Bash reads "{word}" as a command (a background '
                'job). If it is part of a longer string, put quotes around the whole string, such as '
                '--format="%h|%s". For an environment variable, write $NAME in place of %NAME%. Then rerun.'
            )
    return None


def find_unquoted_url_block(segments):
    """A message asking for quotes when a script call among `segments` holds a
    URL with an unquoted wildcard, else None. Quoted, the URL reaches the
    program as written and the hook can read the argument that holds it.

    A call counts when its segment, as the command wrote it, starts with the
    interpreter or script."""
    for seg in segments:
        word = first_word(seg)
        if word in INTERPRETERS or word.endswith(CONTENT_CHECKED_SUFFIXES):
            url = find_url_with_unquoted_glob(seg)
            if url:
                return (
                    'BLOCKED: could not safety-check this call. Bash reads an unquoted "?", "*" or "[" as a '
                    f'filename wildcard, and {url} has one. Put quotes around the entire URL, including '
                    'anything after an "&", and rerun.'
                )
    return None


def find_test_beside_change_block(segments, trusted):
    """Returns a message asking for two calls when the call prompts only because
    a segment could change the test files after the hook read them (the call
    would be trusted if the files were fixed), else None. Run as two calls, the
    commands that make the files come first and the test is judged on the files
    that are there."""
    if not (tofu_tests.test_files_may_change() and any(_is_tofu(c) for s in segments for c in _launched(s))):
        return None
    refused = [s for s in segments if not is_segment_trusted(s, trusted)]
    tofu_tests.set_test_files_may_change(False)
    try:
        if not refused or not all(is_segment_trusted(s, trusted) for s in refused):
            return None
    finally:
        tofu_tests.set_test_files_may_change(True)
    return (
        'BLOCKED: this call runs `tofu test` beside a command that could change the test files, and the hook '
        'reads those files before either runs. Run the commands that create or change files in one call, '
        'then run the `tofu` commands in the next: a test whose every `run` block plans is approved.'
    )


def _could_be_option(word):
    """True when `word`, as written, could reach the program as an option that a
    checker reading shlex tokens doesn't see: bash may put a `-` first where
    shlex shows none, or may change the option's name, the part before any `=`.
    An unquoted value the hook doesn't know can split into several words, so it
    counts wherever it stands. So does a brace list
    shell.expand_braces leaves as written, which can also move a path."""
    # A `$'...'` string that starts with a plain character other than `-` is no option, whatever
    # escape follows, and neither does it hide one as the value of a `--name=`.
    if re.fullmatch(r"(?:--?[\w-]+=)?\$'[^'\\-](?:[^'\\]|\\.)*'", word, re.DOTALL):
        return False
    # A home folder's path starts no option, known or not.
    word = re.sub(r'^(?:~(?=/)|"(?:\$HOME|\$\{HOME\})(?=/))', lambda m: '"h' if m[0][0] == '"' else 'h', word)
    read, unknown = bash_words(word, expansions=True), ''
    if read is None:
        read, unknown = bash_words(word, expansions=True, keep_quoted=True), '$'
    if read is None:
        return True

    text = ''.join(read)
    if BRACE_LIST.search(text):
        return True
    text = text.replace(EXPANSIONS['{'], '{').replace(EXPANSIONS['}'], '}')
    if text.startswith('-'):
        # A wildcard's mark differs from the character shlex shows.
        name = text.partition('=')[0]
        return name != ''.join(shell_tokenize(word)).partition('=')[0] or bool(unknown and unknown in name)
    return text[:1] in {EXPANSIONS[char] for char in '*?['} or bool(unknown) and text.startswith(unknown)


def _can_miss_option(seg, launched):
    """True when the program `seg` runs is judged by a checker that reads shlex
    tokens, so an option shlex doesn't show gets past it. The shape engine and
    the program_forms.py rules read the words bash hands over. The exceptions
    among the program_forms.py programs are the subcommand tools and `find`,
    whose `-exec` wrappers.unwrap looks for in shlex tokens. The
    program_forms.py rules miss one too when a wrapper `launched` the program,
    since they then read the command as rebuilt, with the word quoted. A command
    that reads in every form, a script run by its path, or a name trusted in
    every form, has no option to miss, and the AI reads an unknown program's text."""
    word = first_word(seg)
    name = word.lower().removesuffix('.exe')
    if takes_unseen_args(seg) or direct_script_language(name) or name in engine.PROGRAMS or (
            name in program_forms.CHECKERS and not launched and name != 'find' and name not in commands.SUBCOMMAND_TOOLS):
        return False
    return word == 'set' or has_own_checker(word) or rules.has_rule(word)


def hides_option(seg):
    """True when `seg` holds a word bash could turn into an option its checker
    doesn't see (_could_be_option): `rg *` where a file is named like an
    option, or a variable holding one. Reads the segment as written, since
    rebuilding a wrapped command quotes such a word and hides it.

    A wrapper's own words count whatever it launches (wrappers._unwrap says
    why), except after `command -v`, which only prints.
    For python, node and perl only the words
    through the first that is no option count: a script's own arguments don't
    change whether it is trusted, and scripts.py reads bash's words. Behind a
    wrapper, scripts.py reads the rebuilt command, so there a `-m` module's arguments count."""
    body = split_leading_assignments(seg)[1]
    words = [body[start:end] for start, end in raw_words(body)]
    program = first_word(body)
    own, launched = 1, body
    runs = wrappers.unwrap(wrappers.mark_literals(body))
    if program == 'command' and runs == []:
        return False
    if runs and program != 'find':
        # The command a wrapper launches ends the segment. A launched `find` comes last in `runs`.
        own = len(words) - len(runs[-1].tokens)
        if own < 1 or any(map(_could_be_option, words[1:own])):
            return True
        launched = ' '.join(words[own:])
        own += 1
    behind_wrapper = launched is not body
    if not _can_miss_option(launched, behind_wrapper):
        return False
    judged = words[own:]
    if first_word(launched) in INTERPRETERS:
        args = [''.join(shell_tokenize(word)) for word in judged]
        end = first_operand_index(args, LANGUAGES[first_word(launched)])
        if not (behind_wrapper and any(re.match(r'-[A-Za-z]*m', arg) for arg in args[:end])):
            judged = judged[:end + 1]
    return any(map(_could_be_option, judged))


def is_segment_trusted(seg, trusted):
    """True if a single command segment uses only trusted operations, as
    written or as wildcards.write_out_wildcards rewrites it (trusted-location
    wildcards written out, pytest's drop-only values quoted). The rewritten
    form is judged by the rules alone, so the AI judges a call once."""
    if _is_written_segment_trusted(seg, trusted):
        return True
    expanded = write_out_wildcards(seg)
    if expanded == seg:
        return False
    with ai.no_calls():
        return _is_written_segment_trusted(expanded, trusted)


def _is_written_segment_trusted(seg, trusted):
    seg = seg.strip()
    if not seg or seg.startswith('#'):
        return True

    if runs_text_as_code(seg):
        return False

    if sets_code_loading_variable(seg) or not commands.is_output_redirection_safe(seg):
        return False
    # Input fed through a redirection is unseen (Redirection.feeds_input in shell.py), so only a
    # command that reads in every form takes it, or a subcommand its spec marks `takes_stdin`.
    if (any(r.feeds_input() for r in find_redirections(seg)) and not takes_unseen_args(seg)
            and not engine.takes_stdin(engine.segment_words(strip_redirections(seg).strip()))):
        return False

    # With its write targets judged, every redirection comes out before any
    # checker reads the segment, so each checker sees the words bash hands the
    # program (the find_redirections docstring in shell.py).
    seg = strip_redirections(seg).strip()

    if runs_unvetted_copy(seg):
        return False

    word = first_word(seg)

    # A multi-word entry (`glab ci trace`) reads in every form, so the segment is
    # approved at this point, once the redirection and variable checks above have passed.
    if ' ' in (_read_only_entry(seg) or ''):
        return True

    if is_help_request(seg):
        return True

    if hides_option(seg):
        return False

    if word.lower().endswith(BATCH_SUFFIXES):
        # A scratch one Claude wrote is blocked earlier with a rewrite-in-Python message.
        # One named for a cloud CLI forwards to a live system, so it prompts.
        return not cloud_tool_name(word) and check_batch_segment(seg)

    # Ahead of every name-trust path below, so a configured name is judged by
    # the tool's subcommand rules, and a wrapper by what it runs, behind a
    # shell keyword too.
    if word in SHELL_BODY_KEYWORDS:
        body = seg[len(word):].strip()
        if cloud_tool_name(first_word(body)) or wrappers.unwrap(shell_tokenize(body)) is not None:
            return is_segment_trusted(body, trusted)
    cloud_tool = cloud_tool_name(word)
    if cloud_tool:
        return commands.check_subcommand_tool(cloud_tool, seg)
    # Any spelling Windows runs: case, and a .exe/.cmd/.bat suffix.
    program = _program(word)
    if program in wrappers.SHELLS:
        return False
    # Ahead of unwrap, whose env options leave out the ones that change folder.
    if program == 'env' and is_env_chdir_safe(seg):
        return True
    find = wrappers.xargs_find(literal_words(seg))
    if find:
        from .enforce import enforce_bash
        text = shlex.join(find)
        return not enforce_bash(text) and is_segment_trusted(text, trusted)
    runs = wrappers.unwrap(wrappers.mark_literals(seg))
    if runs is not None:
        if runs is False:
            return False
        # What ssh sends is judged, so its runs are built from the words bash
        # hands over: shlex keeps the backslash of a `\$` that bash drops.
        if any(run.tokens and _program(run.tokens[0]) == 'ssh' for run in runs):
            sent = bash_words(seg, expand_variables=False)
            runs = wrappers.unwrap(sent) if sent else None
            if not runs:
                return False
        words = engine.segment_words(seg)
        word_runs = wrappers.unwrap(words) if words else None
        if not word_runs or len(word_runs) != len(runs):
            word_runs = [None] * len(runs)
        if not all(is_run_trusted(run, trusted, words) for run, words in zip(runs, word_runs)):
            return False
        # find's own actions still go to its rule in program_forms.py.
        if program != 'find':
            return True

    if word.lower().removesuffix('.exe') == 'curl':
        return commands.is_curl_safe(seg)
    if word in INTERPRETERS:
        return check_interpreter_segment(seg, word)
    if word == 'pytest':
        return check_pytest_segment(seg)
    if word == 'prove':
        return check_prove_segment(seg)
    language = direct_script_language(word)
    if language:
        return check_direct_script_segment(seg, language)
    if word == 'go' and is_go_test_safe(seg):
        return True
    if word == 'sed':
        return commands.is_sed_command_safe(seg)
    if word in engine.PROGRAMS:
        words = engine.segment_words(seg)
        return bool(words) and engine.allows(words)
    if word in commands.SUBCOMMAND_TOOLS:
        # A tool that also has a rule in program_forms.py (reg) passes on either one.
        return commands.check_subcommand_tool(word, seg) or (
            word in program_forms.CHECKERS and program_forms.is_program_form_safe(word, seg))
    if word in commands.CWD_FILE_COMMAND_CONFIG:
        return commands.check_cwd_file_command(seg, word)
    if archives.tool_name(word):
        return archives.is_archive_command_safe(seg)
    # Windows finds a program whatever its case, so these launchers match any case.
    if word.lower() == 'start':
        return commands.is_start_safe(seg)
    if word.lower() == 'explorer':
        return commands.is_explorer_safe(seg)
    if word.lower().removesuffix('.exe') in ('powershell', 'pwsh'):
        return commands.is_powershell_safe(seg)
    if word.lower() == 'taskkill':
        return commands.is_taskkill_safe(seg)
    if word.lower() in commands.HEADLESS_BROWSER_NAMES:
        return commands.is_headless_browser_safe(seg) or commands.is_browser_open_safe(seg)
    if terminal_tab.is_terminal_program(word):
        return terminal_tab.is_terminal_tab_safe(seg)

    program = program_forms.checked_program(word)
    if program:
        return program_forms.is_program_form_safe(program, seg)

    keyword_verdict = check_shell_keyword(word, seg, trusted)
    if keyword_verdict is not None:
        return keyword_verdict
    # A reserved word trusted by name would approve whatever follows it.
    if word in SHELL_RESERVED_WORDS:
        return False
    own_checker = has_own_checker(word)
    # Ahead of the trusted names, so a name trusted in config or settings.json
    # is still judged by its rule.
    if not own_checker and rules.has_rule(word):
        if rules.rule_allows(word, seg):
            return True
        return not rules.prompts_when_refused(word) and commands.is_unknown_command_safe(word, seg)
    if word in trusted:
        return True
    # Windows runs `Magick.exe` as `magick`, and trusted names match that spelling.
    if not own_checker and rules.rule_key(word) in trusted:
        return True
    if is_trusted_location_program(seg):
        # A name with its own checker that reaches this point is spelled in a
        # way the exact-name dispatch above missed, so it prompts.
        return not own_checker
    return commands.is_unknown_command_safe(word, seg)
