"""Find the commands a wrapper launches, so each is judged on its own.

A wrapper (`timeout 60 cp a b`, `env git push`, `xargs grep x`,
`find . -exec cp {} /etc ;`) runs a command named in its own arguments. Trusting
the wrapper by name would approve whatever it runs, so `unwrap` steps over the
wrapper's own options and hands back each command it launches, and approve.py
judges those instead.

Each wrapper's options are an allowlist: an option it does not list prompts,
because an unknown option can move where the command starts (`env -S`, a
bundled `env -iS`) or where it runs (`env -C dir`, which every relative path
check would then misjudge). The `env -C` forms approved, which read paths
from `dir`, are judged before this (`scripts.is_env_chdir_safe`).

A launched command is marked `appended` when the wrapper adds arguments the
hook never sees (`xargs` input, the file names `find` puts in `{}`), and
`env_set`, the assignments made for it (`env FOO=1 x` gives `('FOO=1',)`;
empty when none), which approve.py judges. The `appended` mark is `'unfixed'`
when the word after the program may run a different file than the one it names:
under `find -execdir` or `-okdir`, which run the command in another folder, and
when the `xargs -I` replace string sits in that word. `replace` carries that
string (None without `-I`), so approve.py can see which words input rewrites.

A `find` run by `xargs -I` is judged as a typed call when input can only be
the value of a test (`xargs_find`).
"""
import collections
import itertools
import re
import shlex

from .cloud import _flag_span, _flags, _program
from .shell import bash_words, raw_words, shell_tokenize

# Each wrapper maps to (its options that take a value, its options that take none).
# `--` and env's `-` are read before these lists.
WRAPPERS = {
    'env': (_flags('-u --unset'), _flags('-i --ignore-environment -0 --null')),
    'timeout': (_flags('-s --signal -k --kill-after'),
                _flags('--preserve-status --foreground -v --verbose')),
    'xargs': (_flags('-I -d --delimiter -a --arg-file -E -L -n -P -s --max-args --max-procs --max-chars'),
              _flags('-0 --null -r --no-run-if-empty -t --verbose -x --exit')),
    'command': (frozenset(), _flags('-p')),
    'exec': (_flags('-a'), _flags('-c -l')),
    'nohup': (frozenset(), frozenset()),
    'nice': (_flags('-n --adjustment'), frozenset()),
    'time': (frozenset(), _flags('-p')),
    'mise': (frozenset(), frozenset()),
}
# `mise` is a wrapper only as `mise x -- <command>` or `mise exec -- <command>`,
# which runs the command with the tool versions and `[env]` the folder's mise
# config names, installing a missing tool first. That config is trusted as the
# folder's other content is, the trade a package install makes; its `[env]` is
# not read. Every other `exec` form prompts: `-c` runs a shell string, `-C`
# changes folder, a `tool@version` word installs a tool the config didn't pin,
# and no flag is reviewed. Other mise subcommands are not wrappers.
MISE_EXEC = frozenset({'x', 'exec'})
FIND_RUNNERS = ('-exec', '-execdir', '-ok', '-okdir')
# `find` tests that take exactly one value and only choose which files match.
FIND_VALUE_TESTS = frozenset({'-maxdepth', '-mindepth', '-type', '-name', '-iname', '-path', '-ipath'})
# The xargs options that, beside -I, leave input only filling the replace string.
# -n and -L are not among them: after -I they make xargs append input.
INPUT_REPLACE_BARE = _flags('-0 --null -r --no-run-if-empty -t --verbose')
_DURATION = re.compile(r'(\d+(\.\d*)?|\.\d+)[smhd]?')
# The wrappers read past to find which call runs first and what a segment does.
LEAD_WRAPPERS = ('time', 'timeout')

# Shells and `source` run a script string, file or stdin the hook can't read,
# and the other runners here launch a command through options not listed in
# WRAPPERS, so no call that can run or launch anything is approved, even under a
# learned or configured name. A reviewed program's lone `--help` or `--version`
# runs nothing, so it passes (is_help_request in approve.py).
# SCRIPT_SHELLS are the shells that take a script as text after `-c` or on
# stdin, forms enforce.py BLOCKs.
SCRIPT_SHELLS = frozenset({'bash', 'sh', 'zsh', 'dash', 'ksh', 'fish', 'csh', 'tcsh'})
SHELLS = SCRIPT_SHELLS | frozenset({
    'source', '.',
    'builtin', 'winpty', 'stdbuf', 'setsid', 'watch', 'sudo', 'gsudo', 'doas', 'runas',
    'unbuffer', 'strace', 'ltrace', 'flock', 'ionice', 'taskset', 'chrt', 'parallel',
})


Run = collections.namedtuple('Run', 'tokens appended env_set replace', defaults=(None,))


class _Literal(str):
    """A token whose wildcard, brace or leading `~` was quoted, so `join` quotes it."""


class _Wildcard(str):
    """A token holding a wildcard bash may expand, so one word can become several."""


def mark_literals(segment):
    """`segment`'s tokens, with each one marked that holds a `*`, `?`, `[`, `{`
    or leading `~` bash hands over as written, which only quoting does. Each
    word is read on its own, so one bash_words can't read leaves the others
    marked. Any other token with a `*`, `?` or `[` is marked a _Wildcard. When
    the written words don't line up with the tokens, none counts as quoted."""
    tokens = shell_tokenize(segment)
    written = [segment[start:end] for start, end in raw_words(segment)]
    if len(written) != len(tokens):
        written = [''] * len(tokens)

    def mark(token, word):
        if not re.search(r'^~|[*?\[{]', token):
            return token
        if bash_words(word, expansions=True) == [token]:
            return _Literal(token)
        return _Wildcard(token) if re.search(r'[*?\[]', token) else token

    return list(map(mark, tokens, written))


def join(tokens):
    """Rebuild command text from tokens. A word holding only ordinary path and
    glob characters stays bare, so a glob or `~` is read the way the shell
    would expand it, unless `mark_literals` found it quoted; anything else is
    quoted."""
    return ' '.join(t if not isinstance(t, _Literal) and re.fullmatch(r'[\w@%+=:,./*?\[\]{}~^-]+', t)
                    else shlex.quote(t) for t in tokens)


def unwrap(tokens):
    """The commands a wrapper segment launches, as a list of Run (empty when
    it launches none, as `env` alone or `command -v git`), False when an
    option hides what it launches, or None when the segment is no wrapper.
    A `find` with no -exec is no wrapper."""
    command = list(itertools.dropwhile(lambda t: '=' in t and not t.startswith('-'), tokens))
    return _unwrap(command, appended=False, env_set=tuple(tokens[:len(tokens) - len(command)]))


def xargs_find(words):
    """The `find` call an `xargs -I` call runs, when input can't change what it
    does, else None. `words` are the words bash passes (`shell.literal_words`),
    since a shlex token can differ from them (a line continuation).

    The call is `find <start paths> (<test> <value>)*`, every test one of
    FIND_VALUE_TESTS, with the replace string in values alone, and not in a
    depth. Input then stays one value `find` consumes, so it can't become an
    action such as `-delete`, name the folder to search, or set how deep the
    search goes. A word that opens an expression (`(`, `!`)
    is not a start path, since what follows it would pair up differently."""
    if not words or words[0] != 'xargs':
        return None
    options = wrapper_options('xargs', words)
    if not options:
        return None
    i, _, replace = options
    given = [w for w in words[1:i] if w not in INPUT_REPLACE_BARE]
    if not replace or given not in (['-I', replace], [f'-I{replace}']):
        return None
    find = words[i:]
    start = next((j for j, w in enumerate(find) if w.startswith('-')), len(find))
    paths, tests = find[1:start], find[start::2]
    depths = [value for test, value in zip(tests, find[start + 1::2]) if test.endswith('depth')]
    if (find[:1] != ['find'] or len(find[start:]) % 2 or not FIND_VALUE_TESTS.issuperset(tests)
            or {'(', ')', '!', ','}.intersection(paths)
            or any(replace in w for w in ['find', *paths, *tests, *depths])):
        return None
    return find


def _unwrap(tokens, appended, env_set):
    program = _program(tokens[0]) if tokens else ''
    if program == 'find':
        return _unwrap_find(tokens, env_set)
    if program not in WRAPPERS:
        return None
    if program == 'command' and tokens[1:2] in (['-v'], ['-V']):
        return []
    if program == 'mise' and not _calls_mise_exec(tokens):
        return None
    # Run by xargs, a wrapper naming no command runs what the input names.
    runs_input = appended
    appended = appended or program == 'xargs'
    options = wrapper_options(program, tokens)
    if options is None:
        return False
    i, assignments, replace = options
    env_set = env_set + assignments
    # Bash can expand a brace group or a wildcard into more words, so in the
    # wrapper's own words it can move where the command starts
    # (`env -u {X,./evil.cmd} ls`).
    if any(re.search(r'\{[^}]*(,|\.\.)', t) or isinstance(t, _Wildcard) for t in tokens[1:i]):
        return False
    if i >= len(tokens):
        return False if runs_input else []
    # xargs -I writes each input line wherever the replace string appears, so
    # in the command word, or in a wrapper's words hiding the command word one
    # level down, it lets the input choose the program.
    if replace and (replace in tokens[i] or _unwrap(tokens[i:], appended, env_set) is not None):
        return False
    # In the word after the program it can rewrite which script an interpreter runs.
    if replace and any(replace in t for t in tokens[i + 1:i + 2]):
        appended = 'unfixed'
    runs = _resolve(tokens[i:], appended, env_set)
    if replace and runs:
        return [run._replace(replace=replace) for run in runs]
    return runs


def _calls_mise_exec(tokens):
    """True when a `mise` call runs `exec`, first or behind global flags."""
    words = list(itertools.takewhile(lambda t: t != '--', tokens[1:]))
    if words[:1] and words[0].startswith('-'):
        return not MISE_EXEC.isdisjoint(words)
    return bool(words) and words[0] in MISE_EXEC


def wrapper_options(program, tokens):
    """Step over the options of `tokens`, a call of the wrapper `program`, and
    over `timeout`'s duration. Returns (index of the first word after them, the
    assignments `env` makes, the `xargs -I` replace string or None), or None for
    an option outside the wrapper's allowlist or a `timeout` with no duration."""
    if program == 'mise':
        exec_form = tokens[1:2] and tokens[1] in MISE_EXEC and tokens[2:3] == ['--']
        return (3, (), None) if exec_form else None
    value_flags, bare_flags = WRAPPERS[program]
    env_set, replace, i = (), None, 1
    while i < len(tokens):
        token = tokens[i]
        if token == '--':
            i += 1
            break
        if token.startswith('-') and token != '-':
            # A value flag takes the next word even when it starts with `-`, as getopt does.
            span = _flag_span(token, 'value', value_flags, bare_flags)
            if span is None:
                return None
            # -I may come last in a bundle (-rI{}), its value attached or next. An `I` after
            # another value flag (-aIDs) is that flag's value.
            if program == 'xargs' and not token.startswith('--'):
                flag = next((j for j in range(1, len(token)) if f'-{token[j]}' in value_flags), None)
                if flag and token[flag] == 'I':
                    replace = token[flag + 1:] or ''.join(tokens[i + 1:i + 2])
            i += span
        elif program == 'env' and (token == '-' or '=' in token):
            if token != '-':
                env_set = env_set + (token,)
            i += 1
        else:
            break
    if program == 'timeout':
        if i >= len(tokens) or not _DURATION.fullmatch(tokens[i]):
            return None
        i += 1
    return i, env_set, replace


def without_wrappers(words, programs):
    """`words` with a leading call of each of `programs`, `time` or `timeout`,
    dropped in the order given, its options and duration with it: they only
    measure or limit the call. One is kept as written when its options can't be
    read (`time -o` writes a file), or when it is named by a path, which can run
    any script. Every other wrapper is kept."""
    for program in programs:
        if words and words[0] == program:
            options = wrapper_options(program, words)
            if options:
                words = words[options[0]:]
    return words


def _unwrap_find(tokens, env_set):
    runs = []
    found = False
    i = 1
    while i < len(tokens):
        if tokens[i] not in FIND_RUNNERS:
            i += 1
            continue
        found = True
        # find ends the command at `;`, or at `+` only right after `{}`; a `+`
        # anywhere else is an argument of the command.
        end = next((j for j in range(i + 1, len(tokens))
                    if tokens[j] == ';' or (tokens[j] == '+' and tokens[j - 1] == '{}')), None)
        inner = tokens[i + 1:end]
        if end is None or not inner:
            return False
        appended = 'unfixed' if tokens[i] in ('-execdir', '-okdir') else True
        resolved = _resolve(inner, appended=appended, env_set=env_set)
        if resolved is False:
            return False
        runs.extend(resolved)
        i = end + 1
    return runs if found else None


def _resolve(tokens, appended, env_set):
    nested = _unwrap(tokens, appended, env_set)
    if nested is None:
        return [Run(tokens, appended, env_set)]
    if nested is not False and _program(tokens[0]) == 'find':
        # A launched find is judged itself too, beside what it runs.
        nested.append(Run(tokens, appended, env_set))
    return nested
