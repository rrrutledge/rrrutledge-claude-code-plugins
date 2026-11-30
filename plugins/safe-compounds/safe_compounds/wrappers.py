"""Find the commands a wrapper launches, so each is judged on its own.

A wrapper (`timeout 60 cp a b`, `env git push`, `xargs grep x`,
`find . -exec cp {} /etc ;`) runs a command named in its own arguments. Trusting
the wrapper by name would approve whatever it runs, so `unwrap` steps over the
wrapper's own options and hands back each command it launches, and approve.py
judges those instead.

Each wrapper's options are an allowlist: an option it does not list prompts,
because an unknown option can move where the command starts (`env -S`, a
bundled `env -iS`) or where it runs (`env -C dir`, which every relative path
check would then misjudge).

A launched command is marked `appended` when the wrapper adds arguments the
hook never sees (`xargs` input, the file names `find` puts in `{}`), and
`env_set` when a variable is set for it (`env FOO=1 x`).
"""
import itertools
import re
import shlex

from .cloud import _flag_span, _program


def _flags(text):
    return frozenset(text.split())


# Each wrapper maps to (its options that take a value, its options that take none).
WRAPPERS = {
    'env': (_flags('-u --unset'), _flags('- -- -i --ignore-environment -0 --null')),
    'timeout': (_flags('-s --signal -k --kill-after'),
                _flags('-- --preserve-status --foreground -v --verbose')),
    'xargs': (_flags('-I -d --delimiter -a --arg-file -E -L -n -P -s --max-args --max-procs --max-chars'),
              _flags('-- -0 --null -r --no-run-if-empty -t --verbose -x --exit')),
    'command': (frozenset(), _flags('-- -p')),
    'exec': (_flags('-a'), _flags('-- -c -l')),
    'nohup': (frozenset(), _flags('--')),
    'nice': (_flags('-n --adjustment'), _flags('--')),
    'time': (frozenset(), _flags('-- -p')),
}
FIND_RUNNERS = ('-exec', '-execdir', '-ok', '-okdir')
_DURATION = re.compile(r'(\d+(\.\d*)?|\.\d+)[smhd]?')

# Shells run a script string or stdin the hook can't read, so any call prompts.
SHELLS = frozenset({'bash', 'sh', 'zsh', 'dash', 'ksh', 'fish', 'csh', 'tcsh'})


class Run:
    """One command a wrapper launches."""

    def __init__(self, tokens, appended, env_set):
        self.tokens = tokens
        self.appended = appended
        self.env_set = env_set

    @property
    def text(self):
        return join(self.tokens)


def join(tokens):
    """Rebuild command text from tokens. A word holding only ordinary path and
    glob characters stays bare, so a glob or `~` is read the way the shell
    would expand it; anything else is quoted."""
    return ' '.join(t if re.fullmatch(r'[\w@%+=:,./*?\[\]{}~^-]+', t) else shlex.quote(t)
                    for t in tokens)


def unwrap(tokens):
    """The commands a wrapper segment launches, as a list of Run (empty when
    it launches none, as `env` alone or `command -v git`), False when an
    option hides what it launches, or None when the segment is no wrapper.
    A `find` with no -exec is no wrapper."""
    command = list(itertools.dropwhile(lambda t: '=' in t and not t.startswith('-'), tokens))
    return _unwrap(command, appended=False, env_set=len(command) < len(tokens))


def _unwrap(tokens, appended, env_set):
    program = _program(tokens[0]) if tokens else ''
    if program == 'find':
        return _unwrap_find(tokens, env_set)
    if program not in WRAPPERS:
        return None
    if program == 'command' and tokens[1:2] in (['-v'], ['-V']):
        return []
    value_flags, bare_flags = WRAPPERS[program]
    appended = appended or program == 'xargs'
    replace = None
    i = 1
    while i < len(tokens):
        token = tokens[i]
        if token == '--':
            i += 1
            break
        if token.startswith('-') and token != '-':
            span = _flag_span(token, ''.join(tokens[i + 1:i + 2]), value_flags, bare_flags)
            if span is None:
                return False
            if program == 'xargs' and token.startswith('-I'):
                replace = token[2:] or ''.join(tokens[i + 1:i + 2])
            i += span
        elif token == '-' or (program == 'env' and '=' in token):
            env_set = env_set or token != '-'
            i += 1
        else:
            break
    if program == 'timeout':
        if i >= len(tokens) or not _DURATION.fullmatch(tokens[i]):
            return False
        i += 1
    if i >= len(tokens):
        return []
    # xargs -I writes each input line wherever the replace string appears, so
    # in the command word it lets the input choose the program.
    if replace and replace in tokens[i]:
        return False
    return _resolve(tokens[i:], appended, env_set)


def _unwrap_find(tokens, env_set):
    runs = []
    found = False
    i = 1
    while i < len(tokens):
        if tokens[i] not in FIND_RUNNERS:
            i += 1
            continue
        found = True
        end = next((j for j in range(i + 1, len(tokens)) if tokens[j] in (';', '+')), len(tokens))
        inner = tokens[i + 1:end]
        if not inner:
            return False
        resolved = _resolve(inner, appended=True, env_set=env_set)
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
