"""`docker exec` of a database client in a local project's own container.

A dev database is treated like the files in a Git work tree: the project's to
change, so any SQL passes, deletes and drops included, and a read may print
whatever a table holds. SQL can also make the database server run a program
(`COPY ... TO PROGRAM`) or reach another server (`dblink`). Those pass too:
reading the SQL text can't reliably tell these apart from ordinary queries. A
call passes only when all of these hold:

- `exec` follows `docker` directly, so no `--context` or `-H` points it at
  another server, and the command sets no `DOCKER_*` variable.
- Docker's endpoint is a local socket or pipe.
- Compose started the container from a folder in a Git work tree, as the
  container's own label says.
- The client connects to that container's database: no host, port or
  connection string, and no `PG*` variable in the container naming one.
- The client's own shell escapes are not used.

The client runs directly, or as the one command of `sh -c` / `bash -c`, where
`"$VAR"` may name the user or database and is read from the container's
environment.

CLIENTS maps each database client to the check of its arguments; `psql` is the
only one reviewed.
"""
import functools
import json
import os
import re
import subprocess

from .paths import assigned_vars, is_in_git_work_tree, on_another_computer
from .shell import literal_words, rewrite_for_judging, split_options, split_segments

_DOCKER_TIMEOUT = 5
_EXEC_SWITCHES = frozenset({'-i', '-t', '-it', '-ti', '--interactive', '--tty'})
_CONTAINER = re.compile(r'[A-Za-z0-9][\w.-]*')
# A user or database name. A connection string holds `=` or `://`.
_NAME = re.compile(r'[A-Za-z_][\w.-]*')
_VARIABLE = re.compile(r'\$(?:(\w+)|\{(\w+)\})')

# psql's options that change what is run or how it prints. The others stay
# prompts: `-h` and `-p` name a server, `-o` and `-L` write a file, `-f` runs a
# file nobody read, and `-W`, `-s` and `-S` wait on a terminal.
_PSQL_VALUED = frozenset("""-c --command -U --username -d --dbname -v --set --variable -P --pset
    -F --field-separator -R --record-separator -T --table-attr""".split())
_PSQL_SWITCHES = frozenset("""-X --no-psqlrc -t --tuples-only -A --no-align -q --quiet -x --expanded
    -H --html --csv -1 --single-transaction -a --echo-all -b --echo-errors -e --echo-queries
    -E --echo-hidden -n --no-readline -w --no-password -l --list -z --field-separator-zero
    -0 --record-separator-zero""".split())
# A `-c` starting `\` is one psql command, and its argument can run a shell
# (backticks), so only listing and display commands with plain arguments pass.
_PSQL_LISTING = re.compile(r'\\(?:d[A-Za-z+]{0,4}|l\+?|x|timing)(?:[ \t]+[\w.*?]+)?[ \t]*')


def _psql_is_safe(args, name_of, in_shell):
    """`name_of` turns a user or database word into the name psql gets.
    `in_shell` says a shell in the container reads the words, so it fills in any
    `$` in a `-c` with text nobody checked."""
    options, positionals = split_options(args, _PSQL_VALUED, _PSQL_SWITCHES, keeps_equals=True)
    if any(name not in _PSQL_VALUED | _PSQL_SWITCHES for name, _ in options) or len(positionals) > 2:
        return False
    names = positionals + [value for name, value in options
                           if name in ('-U', '--username', '-d', '--dbname')]
    if not all(_NAME.fullmatch(name_of(word) or '') for word in names):
        return False
    commands = [value for name, value in options if name in ('-c', '--command')]
    # With neither, psql reads what it runs from stdin.
    if not commands and not any(name in ('-l', '--list') for name, _ in options):
        return False
    for command in (c.strip() for c in commands):
        if in_shell and '$' in command:
            return False
        # Any other `-c` goes to the server as SQL.
        if command.startswith('\\') and not _PSQL_LISTING.fullmatch(command):
            return False
    return True


CLIENTS = {'psql': _psql_is_safe}


def _docker(*args, env=None):
    """What `docker <args>` prints, or None when it fails."""
    from .unknown_flags import _which   # imported late: that module imports this one's importers
    docker = _which('docker')   # never one in the working directory, which Windows searches first
    if not docker:
        return None
    try:
        result = subprocess.run([docker, *args], capture_output=True, encoding='utf-8', errors='replace',
                                env=env, timeout=_DOCKER_TIMEOUT, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def _docker_is_local():
    """True when every endpoint the command could reach is a local pipe or
    socket: the one this environment picks, and the saved context's, which the
    command falls back to if it unsets a `DOCKER_*` variable."""
    show = ('context', 'inspect', '--format', '{{.Endpoints.docker.Host}}')
    saved = {name: value for name, value in os.environ.items() if not name.startswith('DOCKER_')}
    endpoints = [os.environ.get('DOCKER_HOST') or _docker(*show), _docker(*show, env=saved)]
    return all((endpoint or '').startswith(('npipe://', 'unix://')) for endpoint in endpoints)


def _local_project_environment(container):
    """The container's environment as a dict when it is a local project's
    container on this computer's Docker, else None."""
    if not _docker_is_local():
        return None
    try:
        config = json.loads(_docker('inspect', '--type', 'container', '--format',
                                    '{{json .Config}}', container) or '')
        folder = config['Labels']['com.docker.compose.project.working_dir']
        environment = dict(entry.partition('=')[::2] for entry in config['Env'] or [])
    except (ValueError, KeyError, TypeError):
        return None
    if not os.path.isabs(folder) or not is_in_git_work_tree(folder):
        return None
    if {'PGHOST', 'PGHOSTADDR', 'PGSERVICE', 'PGDATABASE'} & set(environment):
        return None
    return environment


def is_exec_safe(segment):
    """True for a `docker exec` segment that passes the module's conditions."""
    words = literal_words(segment)
    if not words or words[:2] not in (['docker', 'exec'], ['docker.exe', 'exec']):
        return False
    if on_another_computer() or any(name.startswith('DOCKER_') for name in assigned_vars()):
        return False
    words = words[2:]
    while words and words[0] in _EXEC_SWITCHES:
        words = words[1:]
    if len(words) < 2 or not _CONTAINER.fullmatch(words[0]):
        return False
    container, run = words[0], words[1:]
    in_shell = len(run) == 3 and run[0] in ('sh', 'bash') and run[1] == '-c'
    if in_shell:
        # Comments come out first, so none hides a later line. `$'` and `$"`
        # are refused because `sh` here may be dash, which reads the `$` as text and
        # ends a `$'` quote where bash doesn't.
        script, unsure, _ = rewrite_for_judging(run[2])
        if unsure or "$'" in run[2] or '$"' in run[2] or len([s for s in split_segments(script) if s.strip()]) != 1:
            return False
        run = literal_words(script, keep_quoted=True)
        if not run:
            return False
    check = CLIENTS.get(run[0])
    if not check:
        return False
    environment = functools.cache(lambda: _local_project_environment(container))

    def name_of(word):
        variable = _VARIABLE.fullmatch(word) if in_shell else None
        return (environment() or {}).get(variable[1] or variable[2]) if variable else word

    # The text is judged before Docker is asked, unless it names a variable.
    return check(run[1:], name_of, in_shell) and environment() is not None
