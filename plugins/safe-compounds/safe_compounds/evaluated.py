"""Text bash runs as code after the words are read.

A `$(command)` in single quotes is plain text to most programs. A few builtins
and expansions read their text a second time, and bash then runs what is in it:

- the subscript of a variable name: `test -v 'a[$(command)]'`
- an operand of a numeric comparison: `[[ 'a[$(command)]' -eq 1 ]]`. A
  variable's name there is read as its value, and so on, so `[[ x -eq 1 ]]`
  runs what `x` holds. Many commands can fill a variable (`export`, `read`, and
  any command at all fills `$_`), so only a written number, or an expansion
  that is always one, passes.
- a value given to a variable bash keeps as a number: `export RANDOM='a[$(command)]'`
- `${a[...]}`, `${x:offset}`, `${!x}` and `${x@P}`
- the list of an array: `declare -a 'b=($(command))'`, `export b=(['$(command)']=1)`
- the name in a redirection: `{b['$(command)']}>/dev/null`
- `compgen -W`, `-C` and `-F`, `mapfile -C` and `jobs -x`
- the `PS4` variable, once `set -x` is on, so `set -x` passes only where no
  part of the command can set a variable

`variables_set` lists the variables a command sets, for the checks that turn on
which one it is.

`runs_text_as_code` judges by what is known to be inert, since the text can be
spelled without a `$(` (`$'\\x24('`, or a `printf -v` escape). What it refuses
prompts, except a `PS4` set in the same command that turns tracing on, which
enforce.py BLOCKs (`traces_with_ps4`). A builtin that evaluates its arguments
joins _CHECKS.
"""
import fnmatch
import re

from .shell import (
    BRACE_LIST, ShellTokenizer, bash_words, find_redirections, literal_words, raw_words, strip_command_prefixes,
    strip_redirections, unmark_wildcards, variables_may_change,
)

_SUBSCRIPT = r'\[(?:\d+|[@*])\]'
# Expansions that always give a number, with or without double quotes.
_NUMBER = re.compile(
    r'-?\d+|("?)\$(?:[?#!$]|\{(?:[?#!$]|#\w+(?:%s)?|PIPESTATUS\[\d+\])\})\1' % _SUBSCRIPT)
_NAME = re.compile(r'[A-Za-z_]\w*(?:%s)?' % _SUBSCRIPT)
# A subscript, in any text, other than a number, `@` or `*`.
_OPEN_SUBSCRIPT = re.compile(r'\w\[(?!(?:\d+|[@*])\])')
# The `${...}` forms that only read or trim a value. An operator's word may hold
# no quote, backslash, backtick or brace, which could hide another expansion.
# `=` is left out, since it sets the variable, and `@P` runs the value.
_INERT_BRACES = re.compile(
    r'''\$\{\#?(?:\w+|[?\#@*!$-])(?:%s)?
        (?:\}|:(?:\ ?-?\d+)?(?::\ ?-?\d+)?\}|(?::?[-+?]|[\#%%/^,])[^'"\\`{}]*\}|@[^P'"\\`{}]\})''' % _SUBSCRIPT, re.VERBOSE)

# The variables bash keeps as numbers, given anything but a written number.
_INTEGER = re.compile(r'(?:S?RANDOM|HISTCMD|OPTIND)\b(?!=\d+$)')
# An assignment of anything but an array's list.
_ASSIGNMENT = re.compile(r'(?!%s)[A-Za-z_]\w*(?:%s)?\+?=(?!\()' % (_INTEGER.pattern, _SUBSCRIPT))
_LIST = re.compile(r'\w+\+?=\(')

_ARITHMETIC = frozenset({'-eq', '-ne', '-lt', '-le', '-gt', '-ge'})
# The operators `test` looks for in second place before it reads the first
# word as an operator.
_BINARY = _ARITHMETIC | {'=', '==', '!=', '<', '>', '-nt', '-ot', '-ef'}


def _text(word):
    """What bash makes of one word as written, or None when that isn't known or
    could be several words, as with a wildcard. A number expansion reads as `0`."""
    if _NUMBER.fullmatch(word):
        return word if word.lstrip('-').isdigit() else '0'
    made = literal_words(word)
    return made[0] if made and len(made) == 1 else None


def _is_other_wildcard(word):
    """True for a wildcard that no file named `-v` matches. One with a `[` could,
    since bash reads more kinds of set there than fnmatch does."""
    made = bash_words(word, expansions=True)
    return bool(made and len(made) == 1 and not BRACE_LIST.search(made[0]) and '[' not in unmark_wildcards(made[0])
                and not fnmatch.fnmatchcase('-v', unmark_wildcards(made[0])))


def _opens_expansion(segment):
    """True for a `${...}` outside single quotes that isn't an _INERT_BRACES form."""
    tok = ShellTokenizer(segment)
    while not tok.at_end():
        if tok.consume_escape():
            continue
        if not tok.update_quote_state() and not tok.in_single and segment.startswith('${', tok.pos):
            if not _INERT_BRACES.match(segment, tok.pos):
                return True
        tok.advance()
    return False


def _test_evaluates(words, texts):
    """For `test` and `[`. A word whose text isn't known could be `-v`, so it
    passes only as one quoted word that `test` can't read as an operator: the
    left side of a comparison, or the last word. So does a wildcard that can't
    match a file named `-v`."""
    if words[-1:] == [']']:
        words, texts = words[:-1], texts[:-1]
    for i, text in enumerate(texts):
        following = texts[i + 1:i + 2]
        if text is None and not _is_other_wildcard(words[i]):
            one_word = re.fullmatch(r'"[^"@]*"', words[i])
            if not one_word or (following and following[0] not in _BINARY | {'-a', '-o'}):
                return True
        if text == '-v' and following and not _NAME.fullmatch(following[0] or ''):
            return True
    return False


def _double_bracket_evaluates(words, texts):
    """For `[[`, whose operators are read before any expansion. A test cut off
    from its `]]` can't be read whole."""
    if words[-1:] != [']]']:
        return True
    for i, word in enumerate(words):
        if word in _ARITHMETIC:
            sides = (words[i - 1].lstrip('(!') if i else '', words[i + 1].rstrip(')'))
            if not all(map(_NUMBER.fullmatch, sides)):
                return True
        # `-v` may be glued to what comes before it: `(-v`, `x&&-v`.
        if re.search(r'(?:^|[&|(!])-v$', texts[i] or word):
            if not _NAME.fullmatch((texts[i + 1] or '').rstrip(')')):
                return True
    return False


def _printf_evaluates(words, texts):
    """For `printf`, whose leading `-v` options each name a variable."""
    while texts:
        text = texts[0]
        # An unquoted `$!` can be empty, and bash then drops the word.
        if text is None or _NUMBER.fullmatch(words[0]) and words[0].startswith('$'):
            # Quoted, and starting with none of `-`, `$`, a backtick, `\` or `"`, it is the format.
            return not re.match(r'"[^-$`\\"]', words[0])
        if not text.startswith('-v'):
            return False
        name = text[2:] or (texts[1:2] or [''])[0] or ''
        if not _NAME.fullmatch(name) or _INTEGER.match(name):
            return True
        texts, words = texts[1 if text[2:] else 2:], words[1 if text[2:] else 2:]
    return False


def _names_evaluate(words, texts):
    """For a builtin that sets or clears the variables its arguments name."""
    return any(text is None or _OPEN_SUBSCRIPT.search(text) or _LIST.match(text) or _INTEGER.search(text)
               for text in texts)


def _mapfile_evaluates(words, texts):
    """For `mapfile`, whose `-C` runs a command."""
    return _names_evaluate(words, texts) or any(re.match(r'-\w*C', text) for text in texts)


def _declare_evaluates(words, texts):
    """For `declare` and its kin. `-i` has bash work out every later value of
    the variable as a number, and `-n` reads its value as a name."""
    return _names_evaluate(words, texts) or any(re.match(r'-\w*[in]', text) for text in texts)


def _export_evaluates(words, texts):
    """For `export`, which refuses a name with a subscript, so what counts is
    an array's list, which it reads as code when unquoted or under `-a`, and
    an _INTEGER. A value may be unknown where bash keeps it one word: after a
    name written without quotes, or inside one pair of double quotes."""
    def inert(word, text):
        if text is not None:
            return not re.match(r'-\w*[aA]', text) and not _INTEGER.match(text)
        return _ASSIGNMENT.match(word[1:] if re.fullmatch(r'"[^"@]*"', word) else word)
    return not all(map(inert, words, texts))


def _compgen_evaluates(words, texts):
    """For `compgen`: `-C` and `-F` run a command, and `-W` expands its list."""
    return any(text is None or re.search(r'[$`]', text) or re.match(r'-\w*[CF]', text) for text in texts)


def _jobs_evaluates(words, texts):
    """For `jobs`, whose `-x` runs a command."""
    return any(text is None or re.match(r'-\w*x', text) for text in texts)


def _set_evaluates(words, texts):
    """For `set`, whose `-x` and `-o xtrace` print the `PS4` prompt, and for
    `shopt`, whose `-so xtrace` does the same."""
    if not variables_may_change():
        return False
    options = texts[:texts.index('--')] if '--' in texts else texts
    return any(text is None or text == 'xtrace' or re.match(r'-\w*x', text) for text in options)


def _always(words, texts):
    return True


_CHECKS = {
    'test': _test_evaluates, '[': _test_evaluates, '[[': _double_bracket_evaluates,
    'printf': _printf_evaluates, 'export': _export_evaluates, 'compgen': _compgen_evaluates,
    'jobs': _jobs_evaluates, 'set': _set_evaluates, 'shopt': _set_evaluates,
    'let': _always,
    'mapfile': _mapfile_evaluates, 'readarray': _mapfile_evaluates,
    **dict.fromkeys(('read', 'wait', 'unset', 'getopts'), _names_evaluate),
    **dict.fromkeys(('declare', 'typeset', 'local', 'readonly'), _declare_evaluates),
}


def _assignments_and_command(segment):
    """The assignments ahead of `segment`'s command and the command's words,
    read past a `(`, the shell keywords, `command`, `builtin` and `time -p`.
    Where it isn't known what bash makes of a word, the word stays as written,
    less its quotes."""
    body = (strip_redirections(segment) or '').strip().lstrip('( \t\n')
    words = strip_command_prefixes([body[start:end] for start, end in raw_words(body)])
    assignments = []
    while words and (words[0] in ('-p', '--') or re.match(r'\w+\+?=', words[0])):
        assignments.append(words[0])
        words = strip_command_prefixes(words[1:])
    return assignments, [_text(word) or word.strip('"\'') for word in words]


def turns_on(segment, letter, name):
    """True for a `set` or `shopt` whose options, as written, turn on the shell
    option `set` calls `-<letter>` and `-o <name>`."""
    command, *options = _assignments_and_command(segment)[1] or ['']
    options = options[:options.index('--')] if '--' in options else options
    if command == 'shopt':
        return name in options and all(any(re.match(rf'-\w*{flag}', o) for o in options) for flag in 'so')
    return command == 'set' and any(
        re.match(rf'-\w*{letter}', option) or (option == name and re.match(r'-\w*o', before))
        for before, option in zip([''] + options, options))


# Builtins whose `NAME=value` arguments set variables.
DECLARERS = frozenset({'export', 'declare', 'typeset', 'local', 'readonly'})


def variables_set(segment, lasting=False):
    """`(name, value)` for each variable `segment` sets by name: an assignment
    ahead of a command, an argument of a DECLARERS builtin, a name `read`,
    `wait`, `mapfile`, `getopts`, `printf -v` or `compgen -V` fills, the variable
    of a `for` or `select`, or the `{name}` of a redirection. The value is None
    for one the shell fills in, and `$NAME` for a bare `export NAME`, which hands
    on whatever it holds. An appended value (`+=`) keeps its `+`. With
    `lasting`, an assignment ahead of a command is left out, since it is gone
    when that command ends.

    Reads what is written, so a name it can't read is left to
    runs_text_as_code. Any argument of `read` and its kin counts as a name,
    glued to an option (`-aNAME`) or not. `unset` counts for PATH alone, since
    with PATH unset bash looks for programs outside the folders PATH named."""
    names = [name[1] for redirection in find_redirections(segment) or ()
             if (name := re.match(r'\{(\w+)\}', segment[redirection.start:]))]
    assignments, words = _assignments_and_command(segment)
    command, *args = words or ['']
    found = []
    for word in ([] if lasting and command else assignments) + (args if command in DECLARERS else []):
        name, plus, value = re.match(r'(\w*)(?:\[[^]]*\])?(?:(\+?)=(.*))?', word, re.DOTALL).groups()
        found.append((name, f'${name}' if value is None else plus + value))
    if command in ('for', 'select'):
        names += args[:1]
    elif command == 'unset':
        names += [arg for arg in args if arg.partition('[')[0] == 'PATH']
    elif command in ('printf', 'compgen'):
        for arg, following in zip(args, args[1:] + ['']):
            option = re.match(r'-v(.*)' if command == 'printf' else r'-\w*?V(.*)', arg, re.DOTALL)
            if option:
                names.append(option[1] or following)
    elif command in ('read', 'wait', 'mapfile', 'readarray', 'getopts'):
        names += [arg[start:] for arg in args for start in range(len(arg) if arg.startswith('-') else 1)]
    return found + [(name.partition('[')[0], None) for name in names]


def traces_with_ps4(segments):
    """True when one of a command's `segments` turns tracing on and one sets
    `PS4`, whose text bash would then run as code. Each test reads what is
    written, so a form neither can read is left to runs_text_as_code."""
    return any(turns_on(s, 'x', 'xtrace') for s in segments) and any(
        name == 'PS4' and value != '$PS4' for s in segments for name, value in variables_set(s, lasting=True))


def runs_text_as_code(segment):
    """True when bash could run some of `segment`'s text as code after reading
    its words (the module docstring says how). Reads the segment as written, so
    an expansion in a redirection's target counts, and checks the assignments and
    the builtin it finds past a `(`, the shell keywords, `command` and `builtin`."""
    if _opens_expansion(segment):
        return True
    body = strip_redirections(segment)
    if body is None:
        return False  # the redirection check refuses it
    body = body.strip()
    if re.match(r'(?:for\s*)?\(\(', body):  # arithmetic, whose names are read as code
        return True
    if re.search(r'\b(?:for|select)\s+' + _INTEGER.pattern, body):
        return True
    body = body.lstrip('( \t\n')
    words = [body[start:end] for start, end in raw_words(body)]
    if any(re.match(r'\{\w+\[.*\]\}$', word) for word in words):
        return True  # `{a[...]}>file`, whose operator strip_redirections took
    texts = list(map(_text, words))
    rest = strip_command_prefixes(texts)
    while rest:
        word = words[-len(rest)]
        if re.match(r'\w+(?:\[.*\])?\+?=', word):
            if not _ASSIGNMENT.match(word):
                return True
        elif len(rest) == len(texts) or rest[0] not in ('-p', '--'):  # `time -p`, `command --`
            if rest[0] == 'export' and None in rest[1:] and (word != 'export' or {'command', 'builtin'} & set(texts)):
                return True  # only a plain `export` keeps an unknown value one word
            check = _CHECKS.get(word if word in ('[', '[[') else rest[0])
            return bool(check and check(words[len(words) - len(rest) + 1:], rest[1:]))
        rest = strip_command_prefixes(rest[1:])
    return False

