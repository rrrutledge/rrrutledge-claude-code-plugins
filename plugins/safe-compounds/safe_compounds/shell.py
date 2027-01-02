"""Shell command parsing: tokenizing, segment splitting, command-name extraction.

This is the one place shell syntax is walked. Everything that needs to reason
about quoting, operators, or substitutions uses ShellTokenizer or the helpers
here rather than ad-hoc string scanning.
"""
import os
import re
import shlex

from .paths import is_null_device, on_another_computer

# Sentinel returned by first_word for a pure variable assignment (no command).
ASSIGNMENT_ONLY = '__assignment__'

# Segment emitted for text the splitter cannot parse; no allowlist trusts it.
UNPARSEABLE_SEGMENT = '__unparseable_process_substitution__'

# Commands that only read a process-substitution path as data (never run it).
_DATA_CONSUMERS = frozenset({
    'cat', 'comm', 'diff', 'cmp', 'sort', 'join', 'paste', 'grep', 'head', 'tail',
    'wc', 'uniq', 'cut', 'column',
})


class ShellTokenizer:
    """Stateful character scanner with POSIX quote/escape tracking."""

    def __init__(self, text):
        self.text = text
        self.pos = 0
        self.in_single = False
        self.in_double = False
        self.in_ansi = False  # the open single quote is `$'`, which takes escapes

    def peek(self, offset=0):
        idx = self.pos + offset
        return self.text[idx] if idx < len(self.text) else None

    def advance(self, count=1):
        self.pos = min(self.pos + count, len(self.text))

    def at_end(self):
        return self.pos >= len(self.text)

    def consume_escape(self):
        """If positioned on a backslash escape (outside single quotes, or inside
        `$'...'`), consume and return the two-char sequence; otherwise return
        None."""
        if (not self.in_single or self.in_ansi) and self.peek() == '\\' and self.peek(1):
            escaped = self.text[self.pos:self.pos + 2]
            self.advance(2)
            return escaped
        return None

    def update_quote_state(self):
        """Toggle quote state if positioned on an active quote char. Returns
        True if the current char was a quote delimiter."""
        ch = self.peek()
        if ch == "'" and not self.in_double:
            self.in_single = not self.in_single
            self.in_ansi = self.in_single and self._follows_ansi_dollar()
            return True
        if ch == '"' and not self.in_single:
            self.in_double = not self.in_double
            return True
        return False

    def in_quotes(self):
        return self.in_single or self.in_double

    def _follows_ansi_dollar(self):
        """True if an unescaped `$` that isn't half of `$$` precedes `pos`,
        reading past line continuations the way bash joins them."""
        i = self._before(self.pos)
        dollars = 0
        while i >= 0 and self.text[i] == '$':
            dollars += 1
            i = self._before(i)
        if self._backslashes_ending_at(i) % 2:
            dollars -= 1  # the first `$` is escaped
        return dollars % 2 == 1

    def _before(self, i):
        """Index of the character bash reads before index `i`, skipping each
        backslash-newline, or -1 at the start."""
        i -= 1
        while i >= 1 and self.text[i] == '\n' and self._backslashes_ending_at(i - 1) % 2:
            i -= 2
        return i

    def _backslashes_ending_at(self, i):
        count = 0
        while i - count >= 0 and self.text[i - count] == '\\':
            count += 1
        return count


def shell_tokenize(text):
    """Split into tokens using POSIX shell rules, falling back to whitespace."""
    try:
        return shlex.split(text)
    except ValueError:
        return text.split()


def split_options(args, valued, switches=frozenset(), keeps_equals=False, options_first=False):
    """Split args into ([(name, value)], positionals), clustering and valuing
    options as getopt does; `keeps_equals` says how an attached `=` is read.

    `valued` names the options that take a value, as `-o FILE`, `-oFILE`,
    `--output FILE` or `--output=FILE`. A long option written as an unambiguous
    prefix of a long name in `valued` or `switches` (options that take no value)
    is reported under the full name, since GNU tools accept `--out` for
    `--output`. Short options may be clustered (`-rf`).
    Everything after `--` is positional, and with `options_first` so is
    everything from the first positional on.

    `keeps_equals` is for a getopt or optparse program, which reads `-o=x` as the value
    `=x`. Without it the `=` is dropped, as pflag programs (gh) read it."""
    long_names = {n for n in (*valued, *switches) if n.startswith('--')}
    opts, positionals = [], []
    i = 0
    while i < len(args):
        arg = args[i]
        i += 1
        if arg == '--':
            positionals += args[i:]
            break
        if arg.startswith('--'):
            name, eq, value = arg.partition('=')
            matches = [n for n in long_names if n.startswith(name)]
            if name not in long_names and len(matches) == 1:
                name = matches[0]
            if name in valued and not eq:
                value = args[i] if i < len(args) else ''
                i += 1
            opts.append((name, value))
            continue
        if arg.startswith('-') and arg != '-':
            for j, char in enumerate(arg[1:], 1):
                name = '-' + char
                if name in valued:
                    value = arg[j + 1:]
                    if not value:
                        value = args[i] if i < len(args) else ''
                        i += 1
                    elif len(value) > 1 and not keeps_equals:
                        value = value.removeprefix('=')  # a bare `-o=` names the value `=`
                    opts.append((name, value))
                    break
                opts.append((name, ''))
            continue
        if options_first:
            positionals += args[i - 1:]
            break
        positionals.append(arg)
    return opts, positionals


_BASH_VARIABLE = re.compile(r'\$(?:\{([A-Za-z_]\w*)\}|([A-Za-z_]\w*))')
_DOUBLE_QUOTE_ESCAPES = '"\\$`\n'
# Inside double quotes, a `$` right before one of these starts no expansion, so
# bash keeps it as written. It also keeps one before a backslash, quoted or not,
# unless the backslash ends the line: bash then joins the next line to the `$`,
# which can spell a variable name.
_LITERAL_AFTER_DOLLAR = frozenset('"\'/).|,:;^]}=+%&<>~ \t\n')
# The same outside quotes, where `$'` and `$"` open a quoted string of their own
# and '' is the end of the segment.
_LITERAL_AFTER_UNQUOTED_DOLLAR = _LITERAL_AFTER_DOLLAR - set('"\'') | {''}
_BACKSLASH_WITHIN_LINE = re.compile(r'\\[^\n]')
# Unquoted, these make bash run something else or expand to other words (globs).
_UNSURE_UNQUOTED = set(';|&<>(){}`*?[')
# What bash_words(wildcards=True) puts where an unquoted `*` or `?` stood, so a
# caller can tell it from a quoted one.
WILDCARDS = {'*': '', '?': ''}
# What bash_words(expansions=True) puts where an unquoted wildcard, `[` or
# brace stood, so a caller can tell a word bash may rewrite from a quoted one.
EXPANSIONS = {**WILDCARDS, '[': '', '{': '', '}': ''}
# A brace list bash expands into several words, in a word of
# bash_words(expansions=True): a `,` anywhere between an unquoted `{` and a later
# `}`, since bash pairs nested braces in ways a pattern can't follow, or a `..`
# inside one pair. `{owner}/a..b` and `stash@{1}..stash@{0}` hold none.
BRACE_LIST = re.compile(r'{o}.*,.*{c}|{o}[^{o}{c}]*\.\.[^{o}{c}]*{c}'.format(o=EXPANSIONS['{'], c=EXPANSIONS['}']), re.DOTALL)

def unmark_wildcards(word):
    """`word` with each WILDCARDS or EXPANSIONS mark turned back into its
    character."""
    for char, mark in EXPANSIONS.items():
        word = word.replace(mark, char)
    return word


# Commands that change the working directory.
CD_WORDS = frozenset({'cd', 'pushd', 'popd'})

# Commands that can set or clear a shell variable (or the working directory)
# for the segments after them.
VARIABLE_SETTERS = frozenset({
    ASSIGNMENT_ONLY, 'export', 'unset', 'read', 'source', '.', 'declare', 'typeset', 'local',
    'readonly', 'eval', 'mapfile', 'readarray', 'for', 'select', 'getopts',
}) | CD_WORDS

# Shell keywords that introduce a command on the same segment (`then git status`).
SHELL_BODY_KEYWORDS = frozenset({'do', 'then', 'else', 'elif', 'if', 'while', 'until', 'time', '!'})
# Shell keywords that only shape the command list, running nothing themselves.
# `case` is left out: its arms run commands written on the same line as it,
# which nothing reads, so a case statement prompts.
SHELL_STRUCTURE_ONLY = frozenset({'for', 'done', 'fi', 'esac', 'select', 'in'})
# Every bash reserved word. One trusted by name, from config or settings,
# would approve whatever command follows it, so approve.py prompts on these.
SHELL_RESERVED_WORDS = (SHELL_BODY_KEYWORDS | SHELL_STRUCTURE_ONLY
                        | {'case', 'coproc', 'function'}) - {'!'}

# Words that can come before a command in a segment without being the command.
_COMMAND_PREFIXES = SHELL_BODY_KEYWORDS | {'command', 'builtin'}


def strip_command_prefixes(words):
    """`words` from the command word on, past any `_COMMAND_PREFIXES`."""
    while words and words[0] in _COMMAND_PREFIXES:
        words = words[1:]
    return words


def _is_findable_path_value(value):
    """True for a PATH value, as written, that adds nowhere new to find a
    program: each `:` entry is `$PATH` or `${PATH}`, or a folder
    paths.is_admin_or_inherited_folder passes, written out or starting with
    `$HOME`. No other variable passes, since its value can hold a `:` (a
    Windows path's drive colon included) that bash splits into entries nobody
    checked. `$HOME` also fails when another segment sets any variable or
    changes folder, since not every way of changing HOME is read. The value may be in
    one pair of double quotes. Any other quote, a backslash, a backtick or `%`
    fails, since the text then isn't what bash reads, and so does `;`, which a
    Windows program reads as one more separator."""
    from .paths import _expand_vars, is_admin_or_inherited_folder
    if len(value) > 1 and value[0] == value[-1] == '"':
        value = value[1:-1]
    if re.search(r'''["'\\`%;]''', value):
        return False

    def passes(entry):
        if entry in ('$PATH', '${PATH}'):
            return True
        home = re.match(r'(\$HOME|\$\{HOME\})(?=/|$)', entry)
        if '$' in entry[home.end() if home else 0:] or (home and variables_may_change()):
            return False
        folder = _expand_vars(entry)
        return '$' not in folder and is_admin_or_inherited_folder(folder)

    return all(map(passes, value.split(':')))


def is_checked_export(segment):
    """True for an `export` of one code-loading variable whose value passes a
    check:

    - `export <MODULE_PATH_VARIABLES name>=<one folder>`, full or relative to the folder the
      command runs in, where paths.is_module_folder passes it.
    - `export PATH=<value>` where _is_findable_path_value passes it, so a name
      looked up afterwards finds only what could already be found, in an order
      the command chooses. A trusted-location folder, which `env PATH=` takes
      for one script that runs unread, fails here, since an export applies to every command
      name looked up after it."""
    written = [segment[start:end] for start, end in raw_words(segment)]
    while written and written[0] in SHELL_BODY_KEYWORDS:
        written = written[1:]
    if len(written) == 2 and written[0] == 'export' and written[1].startswith('PATH='):
        return _is_findable_path_value(written[1][len('PATH='):])
    words = strip_command_prefixes(segment.split())
    from .paths import MODULE_PATH_VARIABLES, is_module_folder
    if len(words) != 2 or words[0] != 'export' or not words[1].startswith(
            tuple(f'{name}=' for name in MODULE_PATH_VARIABLES)):
        return False
    value = bash_words(words[1].partition('=')[2])
    if value is None or len(value) != 1:
        return False
    return is_module_folder(value[0])


def _is_cd_to_cwd(segment):
    """True for `cd <folder>`, with no flag or redirection, where the folder, as
    bash passes it, is the one the command already runs in. After expansion it must be an absolute path or
    start with `.`, since bash searches CDPATH for any other relative name, and
    hold no `..`, which bash resolves differently from the OS through a link."""
    words = strip_command_prefixes(bash_words(segment) or [])
    if len(words) != 2 or words[0] != 'cd':
        return False
    from .paths import convert_msys_path_to_windows, is_same_folder
    target = convert_msys_path_to_windows(words[1]) if os.name == 'nt' else words[1]
    parts = re.split(r'[/\\]', target)
    if '..' in parts or not (parts[0] == '.' or os.path.isabs(target)):
        return False
    return is_same_folder(target, os.environ.get('CLAUDE_CWD', os.getcwd()))


def _printf_sets_variable(segment):
    """True when `printf`'s first argument is `-v`, glued or not, or can't be
    read. One that starts with plain text is the format."""
    body = split_leading_assignments(strip_redirections(segment) or segment)[1]
    args = [body[start:end] for start, end in raw_words(body)][1:]
    if not args or re.match(r'''"?[^-"'$\\`*?[{]''', args[0]):
        return False
    option = bash_words(args[0])
    return option is None or ''.join(option).startswith('-v')


def sets_variables(segment):
    """True when `segment` can set or clear a variable, or change the folder,
    for the segments after it. A checked `export` doesn't count
    (is_checked_export), and neither does a `cd` into the current folder (_is_cd_to_cwd): it stays there and sets
    no variable that loads code (OLDPWD is already treated as unknown), so a
    later python, node or perl segment can still be read."""
    words = strip_command_prefixes(segment.split())
    if not words:
        return False
    if _is_cd_to_cwd(segment):
        return False
    if is_checked_export(segment):
        return False
    word = first_word(' '.join(words))
    if word == 'printf':
        return _printf_sets_variable(' '.join(words))
    if word == 'wait':  # `-p` names a variable
        return not all(re.fullmatch(r'%?\d+|\$!|-[fn]+', arg) for arg in words[1:])
    if word == 'compgen':  # `-V` names a variable
        return 'V' in segment
    # `{name}>file` sets `name` to the descriptor's number.
    return word in VARIABLE_SETTERS or any(
        segment.startswith('{', redirection.start) for redirection in find_redirections(segment) or ())

# Set per hook run: True when another segment of the command can change a
# variable, so this process's environment may not be the one bash runs with.
_variables_may_change = False


def set_variables_may_change(value):
    global _variables_may_change
    _variables_may_change = value


def variables_may_change():
    return _variables_may_change


# Set per hook run: True when every segment that sets a variable is an `export`
# of names that load no code (approve.only_harmless_exports). Such a command
# can't change which code an interpreter loads, so command_words (scripts.py)
# reads past it for a python, node or perl command; a `$` word still can't be read,
# since the value is unknown.
_exports_are_harmless = False


def set_exports_are_harmless(value):
    global _exports_are_harmless
    _exports_are_harmless = value


def exports_are_harmless():
    return _exports_are_harmless


def _variable_value(name):
    from .paths import unknown_variable
    if _variables_may_change or name in ('OLDPWD', '_') or unknown_variable(name):
        return None
    if name == 'PWD':
        return os.environ.get('CLAUDE_CWD', os.getcwd())
    value = os.environ.get(name)
    if value is None and name == 'HOME':
        value = os.path.expanduser('~')
    return value


# The backslash escapes of a `$'...'` string that bash_words decodes, along with
# the _ANSI_C_NUMERIC forms that name a control character (1-31 or 127). A
# control character can't spell a flag, a subcommand or an ordinary file name.
# Any other escape can build a visible character or a space that the hook can't
# see in the text, so it leaves the word unsure, as does NUL, where bash cuts the
# string short.
_ANSI_C_ESCAPES = {'n': '\n', 't': '\t', 'r': '\r', '\\': '\\', "'": "'", '"': '"',
                   'a': '\a', 'b': '\b', 'e': '\x1b', 'E': '\x1b', 'f': '\f', 'v': '\v'}
_ANSI_C_NUMERIC = re.compile(r'\\(?:x([0-9A-Fa-f]{1,2})|([0-7]{1,3}))')
_CONTROL_CODES = frozenset(range(1, 32)) | {127}


def _ansi_c_string(segment, start):
    """Decode the body of a `$'...'` string that opens just before `start`.

    Returns (text, index just past the closing quote), or (None, None) when the
    quote never closes or the body holds an escape the `_ANSI_C_ESCAPES` comment
    leaves unread.
    Inside `$'...'` bash reads only backslash escapes; a `$`, backtick or
    wildcard is literal text, so a commit message with newlines can be written
    on one line this way.
    """
    out, i, n = [], start, len(segment)
    while i < n:
        c = segment[i]
        if c == "'":
            return ''.join(out), i + 1
        if c == '\\':
            numeric = _ANSI_C_NUMERIC.match(segment, i)
            if numeric:
                hex_digits, octal_digits = numeric.groups()
                code = int(hex_digits, 16) if hex_digits else int(octal_digits, 8)
                if code not in _CONTROL_CODES:
                    return None, None
                out.append(chr(code))
                i = numeric.end()
                continue
            if i + 1 >= n or segment[i + 1] not in _ANSI_C_ESCAPES:
                return None, None
            out.append(_ANSI_C_ESCAPES[segment[i + 1]])
            i += 2
            continue
        out.append(c)
        i += 1
    return None, None


def bash_words(segment, wildcards=False, expansions=False, keep_quoted=False, expand_variables=True, slash_home=False):
    """Return the words bash hands the program for `segment`, or None when unsure.

    Applies what bash does before the program sees its arguments: quote removal,
    backslash escapes, a leading `~`, and `$NAME` / `${NAME}` from the
    environment.
    Text in single quotes and `%NAME%` stay literal, as they do in bash, and so
    does a `$` that starts no expansion: in double quotes, one before a
    _LITERAL_AFTER_DOLLAR character, and unquoted, one before a
    _LITERAL_AFTER_UNQUOTED_DOLLAR character or at the end of the segment, and
    in either, one before a backslash that doesn't end the line.
    A `$'...'` string is decoded for the escapes the `_ANSI_C_ESCAPES` comment
    names, and leaves the word unsure when it holds any other escape.
    `$PWD` is CLAUDE_CWD, the folder the command runs in.
    Unsure means bash could read it otherwise: an unset variable, `$OLDPWD`, `$_`, a
    variable paths.unknown_variable names, a variable or `~` after set_variables_may_change(True), an unquoted value that
    word splitting would break up or filename matching would rewrite, any other
    `$` form, `~+` / `~-` / `~user`, a
    backtick, an unquoted operator, brace or glob, or an unclosed quote.
    With `wildcards`, an unquoted `*` or `?` is kept as its WILDCARDS mark
    instead, for a caller that judges every name it could match.
    With `expansions`, an unquoted `*`, `?`, `[`, `{` or `}` is kept as its
    EXPANSIONS mark, for a caller that judges where bash could rewrite a word.
    With `keep_quoted`, a variable in double quotes stays as its `$` text, since
    bash fills it in without splitting the word, and an unquoted one is unsure.
    Without `expand_variables`, any variable bash would fill in is unsure, so
    the words hold only `$` text bash keeps as written.
    With `slash_home`, a leading `~` is spelled `/c/...`, as Git Bash hands it to
    a program built for it, for a caller that reads a `:` as more than a drive.
    """
    marks = EXPANSIONS if expansions else WILDCARDS if wildcards else {}
    words, current, in_word, quote = [], [], False, None
    i, n = 0, len(segment)
    while i < n:
        c = segment[i]
        if quote == "'":
            if c == "'":
                quote = None
            else:
                current.append(c)
            i += 1
            continue
        if c == '\\':
            if i + 1 >= n:
                return None
            following = segment[i + 1]
            if following == '\n':
                i += 2  # a line continuation: bash drops both characters
                continue
            if quote == '"' and following not in _DOUBLE_QUOTE_ESCAPES:
                current.append(c)
                i += 1
                continue
            current.append(following)
            in_word = True
            i += 2
            continue
        if c == '$' and quote is None and segment.startswith("'", i + 1):
            decoded, end = _ansi_c_string(segment, i + 2)
            if decoded is None:
                return None
            current.append(decoded)
            in_word = True
            i = end
            continue
        if c == '$' and segment[i + 1:i + 2] not in (
                _LITERAL_AFTER_DOLLAR if quote else _LITERAL_AFTER_UNQUOTED_DOLLAR
        ) and not _BACKSLASH_WITHIN_LINE.match(segment, i + 1):
            match = _BASH_VARIABLE.match(segment, i)
            if keep_quoted and quote and match:
                current.append(match.group())
                i = match.end()
                continue
            if not match or keep_quoted or not expand_variables:
                return None
            value = _variable_value(match.group(1) or match.group(2))
            if value is None or (quote is None and (not value or re.search(r'[\s*?\[]', value))):
                return None
            current.append(value)
            in_word = True
            i = match.end()
            continue
        if quote == '"':
            if c == '"':
                quote = None
            elif c == '`':
                return None
            else:
                current.append(c)
            i += 1
            continue
        if c in '\'"':
            quote = c
            in_word = True
        elif c in ' \t\n':
            if in_word:
                words.append(''.join(current))
                current, in_word = [], False
        elif c in marks:
            current.append(marks[c])
            in_word = True
        elif c in _UNSURE_UNQUOTED:
            return None
        elif c == '~' and not in_word:
            # `~+`, `~-` and `~user` name other folders; only a bare `~` is home.
            home = _variable_value('HOME') if i + 1 == n or segment[i + 1] in '/ \t\n' else None
            if home is None:
                return None
            current.append(re.sub(r'^([A-Za-z]):', r'/\1', home).replace('\\', '/') if slash_home else home)
            in_word = True
        else:
            current.append(c)
            in_word = True
        i += 1
    if quote:
        return None
    if in_word:
        words.append(''.join(current))
    return words


# A bare (unquoted) Windows drive-letter path, e.g. C:\Users\...
_WINDOWS_DRIVE_PATH = re.compile(r'^[A-Za-z]:\\(?!\\)')


def literal_words(segment, keep_quoted=False):
    """The words bash passes for `segment`, or None when it could rewrite one:
    an unquoted wildcard or `[`, a brace list, or anything `bash_words` is
    unsure of. With `keep_quoted`, a variable in double quotes stays as its `$`
    text, and an unquoted `?` stays too."""
    words = bash_words(segment, expansions=True, keep_quoted=keep_quoted)
    if not words:
        return None
    rewritten = [EXPANSIONS[char] for char in ('*[' if keep_quoted else '*?[')]
    if any(BRACE_LIST.search(word) or any(mark in word for mark in rewritten) for word in words):
        return None
    marks = {mark: char for char, mark in EXPANSIONS.items()}
    return [''.join(marks.get(c, c) for c in word) for word in words]


def has_unquoted_windows_drive_path(segment):
    """True if `segment` contains a Windows drive-letter path outside of any
    quotes. POSIX word-splitting (both real shells and shlex) only preserves a
    backslash literally inside double quotes; unquoted, `\\U` collapses to `U`.
    A command built with an unquoted `C:\\Users\\...` path therefore has its
    path silently mangled by the shell before the program ever sees it - this
    flags that hazard so callers can surface it instead of failing silently.
    """
    tok = ShellTokenizer(segment)
    while not tok.at_end():
        if tok.consume_escape():
            continue
        if tok.update_quote_state():
            tok.advance()
            continue
        if (not tok.in_quotes() and _WINDOWS_DRIVE_PATH.match(segment[tok.pos:])
                and (tok.pos == 0 or not (segment[tok.pos - 1].isalnum() or segment[tok.pos - 1] in '_:'))):
            return True
        tok.advance()
    return False


def find_url_with_unquoted_glob(segment):
    """Return the first word of `segment`, as written, that holds `://` and an
    unquoted, unescaped `?`, `*`, or `[`, else None."""
    tok = ShellTokenizer(segment + ' ')  # the space ends the last word
    start, has_glob = 0, False
    while not tok.at_end():
        if tok.consume_escape():
            continue
        if not tok.update_quote_state() and not tok.in_quotes():
            if tok.peek() in ' \t\n':
                if has_glob and '://' in segment[start:tok.pos]:
                    return segment[start:tok.pos]
                start, has_glob = tok.pos + 1, False
            elif tok.peek() in '*?[':
                has_glob = True
        tok.advance()
    return None


def _balanced_group(cmd, start, opener='(', closer=')'):
    """Given the index just past an `opener`, return (inner_text, index just
    past the matching `closer`), honoring quotes, escapes, and nesting.
    Returns (None, start) when the group never closes."""
    depth = 1
    inner = ShellTokenizer(cmd[start:])
    while not inner.at_end():
        if inner.consume_escape():
            continue
        if inner.update_quote_state():
            inner.advance()
            continue
        if not inner.in_quotes():
            if inner.peek() == opener:
                depth += 1
            elif inner.peek() == closer:
                depth -= 1
                if depth == 0:
                    return cmd[start:start + inner.pos], start + inner.pos + 1
        inner.advance()
    return None, start


def _is_plain_data_argument(before, opener, inner):
    """True when a `<(inner)` group, preceded by the outer segment text `before`,
    is a plain positional input of a bare data-reading command: a closed group
    with a simple body, an input `<(` (an output `>(` pipes the command's data
    into another process), a bare command name (no path), no option that runs
    or writes its argument, and the group starting its own word."""
    if inner is None or opener != '<(' or re.search(r"(^|\s)#|\$'|\bcase\b", inner):
        return False
    if before and not before[-1].isspace():
        return False
    tokens = shell_tokenize(before)
    while tokens and re.match(r'^\w+=', tokens[0]):
        tokens.pop(0)
    if not tokens or tokens[0] not in _DATA_CONSUMERS:
        return False
    return not any(re.match(r'^--?(o|output|compress-program|pre|pre-glob)(=|$)', t)
                   for t in tokens[1:])


def raw_words(segment):
    """(start, end) of each word of `segment` as written."""
    tok = ShellTokenizer(segment)
    start = None
    while not tok.at_end():
        pos = tok.pos
        if tok.consume_escape():
            start = pos if start is None else start
            continue
        if not tok.update_quote_state() and not tok.in_quotes() and segment[pos] in ' \t\n':
            if start is not None:
                yield start, pos
                start = None
        elif start is None:
            start = pos
        tok.advance()
    if start is not None:
        yield start, len(segment)


# One brace expansion: a comma list (`{a,b}`) or a range (`{1..3}`, `{a..c}`).
_BRACE = re.compile(r'\{(?:([^{}]*,[^{}]*)|(-?\d+)\.\.(-?\d+)|([a-z])\.\.([a-z])|([A-Z])\.\.([A-Z]))\}')
# Quoting and expansions change how bash reads a brace, so a word holding one
# stays as written.
_BRACE_UNREAD = re.compile(r'''['"\\$`]''')
_OPERATORS = ';|&()<>'
# A word bash reads as an assignment or a reserved word when it is typed, but as
# an ordinary word when a brace expansion makes it.
_ASSIGNMENT_WORD = re.compile(r'[A-Za-z_]\w*\+?=')
_MAX_BRACE_WORDS = 200


def brace_words(word):
    """The words bash makes from `word` by brace expansion, empty ones dropped
    as bash drops them, or None when `word` holds a brace in another form (a
    nested list, a stepped or zero-padded range) or more than _MAX_BRACE_WORDS
    words would result."""
    forms = _brace_forms(word)
    return None if forms is None else [made for made in forms if made]


def _brace_forms(word):
    """brace_words with the empty words kept: a later brace's empty item still
    joins the text before it."""
    match = _BRACE.search(word)
    if not match:
        return None if re.search(r'[{}]', word) else [word]
    listed, low, high, *letters = match.groups()
    if listed is not None:
        items = listed.split(',')
    else:
        if low is None:
            low, high = (str(ord(c)) for c in letters if c)
        elif any(re.match(r'-?0\d', n) for n in (low, high)):
            return None
        first, last = int(low), int(high)
        if abs(last - first) >= _MAX_BRACE_WORDS:
            return None
        step = 1 if last >= first else -1
        items = [str(n) for n in range(first, last + step, step)]
        if match[2] is None:
            items = [chr(int(n)) for n in items]
    head, rest = word[:match.start()], _brace_forms(word[match.end():])
    if rest is None or re.search(r'[{}]', head) or len(items) * len(rest) > _MAX_BRACE_WORDS:
        return None
    return [head + item + tail for item in items for tail in rest]


def _words_and_operators(cmd):
    """(start, end) of each word and operator run of `cmd`. A word holding a
    character in _BRACE_UNREAD isn't split."""
    for start, end in raw_words(cmd):
        word = cmd[start:end]
        if _BRACE_UNREAD.search(word):
            yield start, end
            continue
        for part in re.finditer(f'[{_OPERATORS}]+|[^{_OPERATORS}]+', word):
            yield start + part.start(), start + part.end()


def expand_braces(cmd):
    """`cmd` with each unquoted brace word replaced by the words bash makes from
    it, so every check reads what the program will receive. These stay as
    written: a word _BRACE_UNREAD matches, a redirect's target, a word
    brace_words can't read, and one whose expansion would read differently typed
    out (a comment, an assignment, a reserved word)."""
    pieces, last, previous = [], 0, ''
    for start, end in _words_and_operators(cmd):
        word, before, previous = cmd[start:end], previous, cmd[start:end]
        if '{' not in word or _BRACE_UNREAD.search(word) or re.search(r'[<>][&|]?$', before):
            continue
        words = brace_words(word)
        if words is None or any(
                w.startswith('#') or _ASSIGNMENT_WORD.match(w) or w in SHELL_RESERVED_WORDS | {'!'} for w in words):
            continue
        # The space keeps a last word such as `2` from reading as the descriptor of a redirect glued on.
        pieces += [cmd[last:start], ' '.join(words), ' ' if cmd[end:end + 1] in ('<', '>') else '']
        last = end
    return ''.join(pieces) + cmd[last:]


def plain_quotes(cmd):
    """`cmd` with each `$'...'` and `$"..."` string written as the ordinary
    quoted string bash makes of it, so a check that splits words with shlex,
    which reads the `$` as text, sees the word the program will receive. A
    `$'...'` that _ansi_c_string can't read stays as written."""
    pieces, last = [], 0
    tok = ShellTokenizer(cmd)
    while not tok.at_end():
        if tok.consume_escape():
            continue
        quote, was_open = tok.pos, tok.in_quotes()
        if tok.update_quote_state() and not was_open and tok._follows_ansi_dollar():
            if tok.in_double:
                pieces.append(cmd[last:quote - 1])
                last = quote
            else:
                text, end = _ansi_c_string(cmd, quote + 1)
                if text is not None:
                    pieces += [cmd[last:quote - 1], "'", text.replace("'", "'\\''"), "'"]
                    last = tok.pos = end
                    tok.in_single = tok.in_ansi = False
                    continue
        tok.advance()
    return ''.join(pieces) + cmd[last:]


# What may follow a group's `)`: blanks, redirects that only discard or merge
# output, then the end of the command, an operator or an outer group's `)`.
_AFTER_GROUP = re.compile(
    r'(?:[ \t]*(?:2>&1|[12&]?>[ \t]*/dev/null(?![^ \t\r\n;|&)])))*[ \t\r]*(?=$|\n|;|&&|\||\))')


def _opens_group(cmd, pos, before, group_openers):
    """True when the `(` at cmd[pos] opens a subshell group. `before` is the
    text ahead of it, and `group_openers` holds the positions in `before` of the
    groups already opened. A group's `(` stands where a command can start: at
    the start, or after an operator, a shell keyword, or another group's `(`.
    `((` is arithmetic, and a `(` glued to `!?*+@` is an extended glob
    (`rm !(keep)`)."""
    if cmd[pos + 1:pos + 2] == '(' or before.replace('\\\n', '').endswith(('!', '?', '*', '+', '@')):
        return False
    # A backslash-newline joins two lines: in `<\<newline>(`, the `(` follows `<`.
    head = re.sub(r'(?:[ \t\r]|\\\n)+$', '', before)
    if not head or head.endswith(('\n', ';', '&&', '|', '|&')) or len(head) - 1 in group_openers:
        return True
    return head.split()[-1] in SHELL_BODY_KEYWORDS


def open_groups(cmd):
    """`cmd` with the parentheses of its `( ... )` subshell groups blanked, so
    each command inside is judged as written without them. A group runs its
    commands with the rights they have alone, and what they change in the shell
    ends with the group, so judging those changes as if they outlasted it errs
    toward refusing.

    All or nothing: `cmd` comes back unchanged when its parentheses don't pair,
    or a group is followed by anything _AFTER_GROUP leaves out, such as an
    input redirect, which would feed every command inside, while the opened
    text attaches it to the last command only. `((`, `$(`, `<(`, a function's `()` and an array's `=(` open
    no group. A command with a here-document or a `$'` string stays unchanged."""
    if '(' not in cmd or '<<' in cmd or "$'" in cmd:
        return cmd
    tok = ShellTokenizer(cmd)
    stack, group_openers, blank = [], set(), []
    while not tok.at_end():
        if tok.consume_escape():
            continue
        if tok.update_quote_state():
            tok.advance()
            continue
        ch, pos = tok.peek(), tok.pos
        if not tok.in_quotes() and ch == '(':
            if _opens_group(cmd, pos, cmd[:pos], group_openers):
                group_openers.add(pos)
            stack.append(pos)
        elif not tok.in_quotes() and ch == ')':
            if not stack:
                return cmd
            opener = stack.pop()
            if opener in group_openers:
                if not _AFTER_GROUP.match(cmd, pos + 1):
                    return cmd
                blank += [opener, pos]
        tok.advance()
    if stack or not blank:
        return cmd
    chars = list(cmd)
    for i in blank:
        chars[i] = ' '
    return ''.join(chars).strip()


def rewrite_for_judging(cmd, keep_groups=False, group_jobs=False):
    """Return `(text, unsure, backgrounded)`, where `text` is `cmd` with the line
    continuations bash drops removed (so `$\\<newline>(` reads as `$(`), brace
    expansions written out (expand_braces), subshell groups opened
    (open_groups, unless `keep_groups`) and `$'...'` and `$"..."` strings written
    in ordinary quotes (plain_quotes), all four unless unsure, comments removed and each `&` control operator, which backgrounds the command before
    it, written as `;`. Other quoted and escaped text is kept as it is, and so are the
    other operators spelled with `&`: `&&`, `|&`, `;&`, and the redirects
    (`2>&1`, `<&0`, `&>file`). `backgrounded` is True when at least one `&` was
    rewritten.

    `unsure` is True when this scan can't tell how bash reads the command: a `#`
    right after `)`, `|`, `<`, or `>`; any `#` or `&` that follows a `$`,
    backtick, `[`, `{`, or a `(` that opens no subshell group, each of which
    opens syntax with its own rules; a `#` inside a subshell group, or a `&`
    there unless `group_jobs`; or a quote left open. A `#` or `&` in doubt stays as written. A `case` pattern's
    `)` inside a group reads as the group's end; the call still prompts, since
    `case` is untrusted.

    `group_jobs` reads a `&` inside a subshell group as the control operator
    too. The hook uses that reading for a command that waits on its jobs
    (hook.handle_bash)."""
    rewritten = list(cmd)
    unsure = False
    backgrounded = False
    nested = False  # past an opener that leaves the rest of the command unsure
    # groups: for each open `(`, whether it opens a group.
    # group_openers: the position of every group's `(` seen so far.
    groups, group_openers = [], set()
    joins = []  # where each backslash-newline that bash drops starts
    tok = ShellTokenizer(cmd)
    prev = ' '
    while not tok.at_end():
        escaped = tok.consume_escape()
        if escaped:
            # A backslash-newline joins two lines, so `prev` keeps the character before it.
            if escaped != '\\\n':
                prev = escaped
            elif not tok.in_ansi:
                joins.append(tok.pos - 2)
            continue
        ch = tok.peek()
        tok.update_quote_state()
        if not tok.in_single and ch in ('$', '`'):
            nested = True
        if not tok.in_quotes():
            nested = nested or ch in ('[', '{')
            if ch == '(':
                # A removed comment is empty strings here; blanks keep the positions.
                before = ''.join(c or ' ' for c in rewritten[:tok.pos])
                groups.append(_opens_group(cmd, tok.pos, before, group_openers))
                if groups[-1]:
                    group_openers.add(tok.pos)
                else:
                    nested = True
            elif ch == ')' and groups:
                groups.pop()
            comment = ch == '#' and prev in (' ', '\t', '\n', ';', '&', '(', ')', '|', '<', '>')
            background = (ch == '&' and cmd[tok.pos + 1:].replace('\\\n', '')[:1] not in ('&', '>')
                          and prev not in ('<', '>', '|', ';', '&'))
            in_group = any(groups) and not (group_jobs and background)
            if (comment or background) and (nested or in_group or (comment and prev in (')', '|', '<', '>'))):
                unsure = True
            elif comment:
                while not tok.at_end() and tok.peek() != '\n':
                    rewritten[tok.pos] = ''
                    tok.advance()
                continue
            elif background:
                rewritten[tok.pos] = ';'
                backgrounded = True
        prev = ch
        tok.advance()
    unsure = unsure or tok.in_quotes()
    if not unsure:
        for start in joins:
            rewritten[start:start + 2] = '', ''
    text = ''.join(rewritten)
    if not unsure:
        text = expand_braces(text)
        if not keep_groups:
            text = open_groups(text)
        text = plain_quotes(text)
    return text, unsure, backgrounded


def _double_bracket_end(cmd, pos, before):
    """The index just past the `]]` that closes a `[[` at cmd[pos], or `pos` when
    none starts there. `before` is the text of its segment so far: bash reads
    `[[` as a test only where a command can start. A `;`, newline, lone `&` or
    process substitution before the `]]` gives `pos`, so what follows is split
    as any other text. The closing `]]` is one with whitespace before it and
    whitespace, `;`, `&`, `|`, a parenthesis, a redirection or the end after it.
    Any other `]]` gives `pos`, since bash may end the test there, and so does
    any test on another computer, whose shell may not know `[[`."""
    if on_another_computer() or not re.match(r'\[\[\s', cmd[pos:pos + 3]) or not all(word in SHELL_BODY_KEYWORDS for word in before.split()):
        return pos
    tok = ShellTokenizer(cmd)
    tok.pos = pos + 2
    while not tok.at_end():
        if tok.consume_escape():
            continue
        if not tok.update_quote_state() and not tok.in_quotes():
            if re.match(r'\s\]\](?=[\s;&|()<>]|$)', cmd[tok.pos:tok.pos + 4]):
                return tok.pos + 3
            if tok.peek() in ';\n' or cmd[tok.pos:tok.pos + 2] in ('<(', '>(', ']]'):
                return pos
            if tok.peek() == '&':
                if tok.peek(1) != '&':
                    return pos
                tok.advance()
        tok.advance()
    return pos


def split_segments(cmd, process_substitution=False, boundaries=None):
    """Split a compound command into segments on &&, ||, ;, |, and bare newline
    operators, only when those operators appear outside quotes -- matching real
    bash, where an unquoted newline terminates a statement exactly like `;`.
    A backslash-newline line continuation is consumed whole by consume_escape()
    before reaching this check, so it stays part of the current segment instead
    of splitting -- exactly like a `\\<newline>`-continued command runs as one
    statement in bash. The `&&`, `||` and `|` inside a `[[ ... ]]` belong to the
    test, so it stays whole (_double_bracket_end).

    With process_substitution=True (the trust check only), a `<(...)` after a
    data-reading command is split out as its own segments; anything else with
    `<(` or `>(` ends the split at that point with an untrusted segment, so the
    call prompts.  The text detectors in enforce.py keep the default, which
    leaves `<(...)` text in place, so a new caller that decides trust must pass
    the flag.

    A `boundaries` list gets `(start, end, operator)` for each `&&`, `||`, `;`
    and newline of `cmd` itself, the places one command ends and the next
    starts; a `|` joins the two sides of one pipeline, so it isn't one."""
    segments = []
    inner_segments = []
    current = []
    tok = ShellTokenizer(cmd)

    while not tok.at_end():
        escaped = tok.consume_escape()
        if escaped:
            current.append(escaped)
            continue

        if tok.update_quote_state():
            current.append(tok.peek())
            tok.advance()
            continue

        if not tok.in_quotes():
            test_end = _double_bracket_end(cmd, tok.pos, ''.join(current)) if cmd.startswith('[[', tok.pos) else tok.pos
            if test_end > tok.pos:
                current.append(cmd[tok.pos:test_end])
                tok.pos = test_end
                continue
            two = cmd[tok.pos:tok.pos + 2]
            if process_substitution and two in ('<(', '>('):
                # The inner command runs as a real process, so it is judged as
                # its own segments, while the outer segment keeps a /dev/fd
                # path where the substitution stood so its argument positions
                # still match what bash runs.  That is only safe when the outer
                # command reads the path as data; a command that can run or
                # interpret it (source, awk -f, bash) or a group that never
                # closes gets a segment no allowlist trusts, forcing a prompt.
                inner, end = _balanced_group(cmd, tok.pos + 2)
                if not _is_plain_data_argument(''.join(current), two, inner):
                    segments.append(''.join(current))
                    return segments + inner_segments + [UNPARSEABLE_SEGMENT]
                inner_segments.extend(split_segments(inner, process_substitution=True))
                current.append('/dev/fd/63')
                tok.pos = end
                continue
            if two == '>|':  # the clobber redirection `>|`, kept in its segment
                current.append(two)
                tok.advance(2)
                continue
            if two in ('&&', '||'):
                if boundaries is not None:
                    boundaries.append((tok.pos, tok.pos + 2, two))
                segments.append(''.join(current))
                current = []
                tok.advance(2)
                continue
            if tok.peek() in (';', '|', '\n'):
                if boundaries is not None and tok.peek() != '|':
                    boundaries.append((tok.pos, tok.pos + 1, tok.peek()))
                segments.append(''.join(current))
                current = []
                tok.advance()
                continue

        current.append(tok.peek())
        tok.advance()

    segments.append(''.join(current))
    return segments + inner_segments


def extract_substitutions(cmd):
    """Return the inner command strings of all $(...) substitutions, respecting
    nesting and single-quote suppression."""
    subs = []
    tok = ShellTokenizer(cmd)

    while not tok.at_end():
        if tok.consume_escape():
            continue
        if tok.update_quote_state():
            tok.advance()
            continue

        if not tok.in_single and tok.peek() == '$' and tok.peek(1) == '(':
            depth = 1
            start = tok.pos + 2
            inner = ShellTokenizer(cmd[start:])
            while not inner.at_end() and depth > 0:
                if inner.consume_escape():
                    continue
                if inner.update_quote_state():
                    inner.advance()
                    continue
                if not inner.in_quotes():
                    if inner.peek() == '$' and inner.peek(1) == '(':
                        depth += 1
                        inner.advance()
                    elif inner.peek() == ')':
                        depth -= 1
                        if depth == 0:
                            subs.append(cmd[start:start + inner.pos])
                            break
                inner.advance()
            tok.pos = start + inner.pos + 1
            continue

        tok.advance()

    return subs


def strip_var_assignment(segment):
    """Strip a leading VAR=value assignment (handling $(), quotes, escapes) and
    return the remainder, or the original segment if there is no assignment."""
    m = re.match(r'^(\w+)\+?=', segment)
    if not m:
        return segment
    i = m.end()
    in_sq = in_dq = False
    depth = 0
    while i < len(segment):
        c = segment[i]
        if c == '\\' and i + 1 < len(segment) and not in_sq:
            i += 2
            continue
        if c == "'" and not in_dq and depth == 0:
            in_sq = not in_sq
        elif c == '"' and not in_sq and depth == 0:
            in_dq = not in_dq
        elif not in_sq:
            if segment[i:i + 2] == '$(':
                depth += 1
                i += 1
            elif c == ')' and depth > 0:
                depth -= 1
        if not in_sq and not in_dq and depth == 0 and c in (' ', '\t'):
            break
        i += 1
    return segment[i:].strip()


def split_leading_assignments(segment):
    """Return (names, rest): the variables a segment's leading VAR=value or
    VAR+=value assignments set, and the text after them."""
    names = []
    segment = segment.strip()
    while (m := re.match(r'^(\w+)\+?=', segment)):
        rest = strip_var_assignment(segment)
        if rest == segment:
            break
        names.append(m.group(1))
        segment = rest
    return names, segment


# Longest first, so `>>` is never read as `>` followed by a stray `>`.
_REDIRECT_OPERATOR = re.compile(r'&>>|&>|<<<|<<-|<<|<>|<&|>&|>>|>\||<|>')
# Operators that open their target for writing, creating it when missing.
_WRITING_OPERATORS = frozenset({'>', '>>', '>|', '&>', '&>>', '<>'})
_INPUT_OPERATORS = frozenset({'<', '<>', '<<<', '<<', '<<-'})
_WORD_END = frozenset(' \t\n;|&<>()')
# Groups that stay inside one word, whatever `<`, `>` or blanks they hold,
# mapped to the character that closes each.
_WORD_GROUPS = {'$(': ')', '<(': ')', '>(': ')', '${': '}'}
# Blanks and line continuations, which bash drops, between an operator and its target.
_TARGET_GAP = re.compile(r'(?:[ \t]|\\\n)*')


class Redirection:
    """One redirection in a segment: `segment[start:end]` is its whole text,
    file-descriptor prefix and target included, and `target` is the target as
    written, quotes and all."""

    def __init__(self, start, end, operator, target):
        self.start, self.end, self.operator, self.target = start, end, operator, target

    def word(self):
        """The target as bash reads it, or None when bash could read it
        otherwise (bash_words) or split it into several words."""
        words = bash_words(self.target)
        return words[0] if words and len(words) == 1 else None

    def _copies_stream(self):
        """`>&` and `<&` copy a stream when given a number or `-`."""
        return bool(re.fullmatch(r'\d+-?|-', self.word() or ''))

    def writes_file(self):
        """True when it opens a file for writing. Bash reads `>&name` as
        `&>name`."""
        return self.operator in _WRITING_OPERATORS or (self.operator == '>&' and not self._copies_stream())

    def feeds_input(self):
        """True when it hands the program input the hook never reads: a file
        other than /dev/null, a here-string, or a here-document."""
        if is_null_device(self.word()):
            return False
        return self.operator in _INPUT_OPERATORS or (self.operator == '<&' and not self._copies_stream())


def _word_end(segment, i):
    """Index just past the shell word starting at `i`, keeping quoted text,
    escapes, and each `_WORD_GROUPS` group inside it."""
    tok = ShellTokenizer(segment)
    tok.pos = i
    while not tok.at_end():
        if tok.consume_escape():
            continue
        if tok.update_quote_state():
            tok.advance()
            continue
        if not tok.in_quotes():
            two = segment[tok.pos:tok.pos + 2]
            if two in _WORD_GROUPS:
                _, end = _balanced_group(segment, tok.pos + 2, two[1], _WORD_GROUPS[two])
                tok.pos = end if end > tok.pos + 2 else len(segment)
                continue
            if tok.peek() in _WORD_END or _is_line_end_cr(segment, tok.pos):
                break
        tok.advance()
    return tok.pos


def _is_line_end_cr(segment, i):
    """True for a carriage return that ends a line (CRLF line endings), which
    ends a redirection target as the newline after it would."""
    return segment[i] == '\r' and segment[i + 1:i + 2] in ('', '\n')


def find_redirections(segment):
    """Return every redirection in `segment`, in order, or None when one has
    no target.

    Bash removes a redirection from a command wherever it stands, before the
    command word, between arguments, or after them, so the program and the
    arguments it gets are the words left over.  An unquoted `<` or `>` ends
    the word before it, and a word made only of digits (or `{name}`) right
    against the operator is the file descriptor it redirects.  The target is
    the next word, whether or not a blank comes first.  `<(...)` and `>(...)`
    stay in the words as process substitutions."""
    found = []
    tok = ShellTokenizer(segment)
    word_start = None
    while not tok.at_end():
        start = tok.pos
        if tok.consume_escape():
            word_start = start if word_start is None else word_start
            continue
        if tok.update_quote_state():
            word_start = start if word_start is None else word_start
            tok.advance()
            continue
        ch = tok.peek()
        if tok.in_quotes():
            tok.advance()
            continue
        if ch in ' \t\n' or _is_line_end_cr(segment, start):
            word_start = None
            tok.advance()
            continue
        two = segment[start:start + 2]
        operator = _REDIRECT_OPERATOR.match(segment, start) if two not in ('<(', '>(') else None
        if not operator:
            if two in _WORD_GROUPS:
                word_start = start if word_start is None else word_start
                tok.pos = _word_end(segment, start)
                continue
            word_start = None if ch in _WORD_END else (start if word_start is None else word_start)
            tok.advance()
            continue
        prefix = segment[word_start:start].replace('\\\n', '') if word_start is not None else ''
        if prefix and re.fullmatch(r'\d+|\{[A-Za-z_]\w*\}', prefix) and not operator.group().startswith('&'):
            start = word_start
        target_start = _TARGET_GAP.match(segment, operator.end()).end()
        target_end = _word_end(segment, target_start)
        if target_end == target_start:
            return None
        found.append(Redirection(start, target_end, operator.group(), segment[target_start:target_end]))
        word_start = None
        tok.pos = target_end
    return found


def process_substitution_bodies(segment):
    """The command text inside each unquoted `<(...)` and `>(...)` in
    `segment`, outermost first."""
    bodies = []
    tok = ShellTokenizer(segment)
    while not tok.at_end():
        if tok.consume_escape():
            continue
        if tok.update_quote_state():
            tok.advance()
            continue
        if not tok.in_quotes() and segment[tok.pos:tok.pos + 2] in ('<(', '>('):
            inner, end = _balanced_group(segment, tok.pos + 2)
            bodies.append(segment[tok.pos + 2:] if inner is None else inner)
            tok.pos = len(segment) if inner is None else end
            continue
        tok.advance()
    return bodies


def strip_redirections(segment):
    """Return `segment` with every redirection removed, as the words bash
    hands the program, or None when a redirection has no target."""
    found = find_redirections(segment)
    if found is None:
        return None
    parts, last = [], 0
    for redirection in found:
        parts.append(segment[last:redirection.start])
        parts.append(' ')
        last = redirection.end
    parts.append(segment[last:])
    return ''.join(parts)


def command_segments(cmd):
    """split_segments, with each segment's redirections removed, for checks
    that read a command's words. A segment whose redirections can't be read
    stays as written; the trust check prompts on it."""
    segments = []
    for seg in split_segments(cmd):
        stripped = strip_redirections(seg)
        segments.append(seg if stripped is None else stripped)
    return segments


def command_token(segment):
    """Return the executable as written in a segment - a bare name or the
    path spelled out - ignoring env-var assignments and redirections before
    it. A segment whose redirections can't be read is read as written, so the
    block rules keyed on the program still see it; the trust check prompts on
    it."""
    stripped = strip_redirections(segment)
    segment = segment if stripped is None else stripped
    _, segment = split_leading_assignments(segment)
    if not segment:
        return ASSIGNMENT_ONLY
    # Unquote the word the way bash does, so a quoted path with spaces
    # ("/c/Program Files/.../x.exe") stays whole and quotes or escapes inside
    # a path can't make it read as a different folder than bash runs. Only
    # the first word is read, so a stray quote later in the line can't spoil it.
    lexer = shlex.shlex(segment, posix=True)
    lexer.whitespace_split = True
    lexer.commenters = ''
    try:
        word = lexer.get_token() or ''
    except ValueError:
        word = ''
    return word.lstrip('(')


def first_word(segment):
    """Return the executable name from a segment, ignoring leading env-var
    assignments and redirections, and reducing paths to their basename."""
    cmd = command_token(segment)
    if '/' in cmd or '\\' in cmd:
        cmd = os.path.basename(cmd.replace('\\', '/'))
    if cmd.endswith('.exe'):
        cmd = cmd[:-4]
    return cmd


def get_subcommands(seg, skip=1):
    """Return non-flag tokens after the first `skip` tokens (e.g. the args of a
    subcommand-style CLI)."""
    tokens = shell_tokenize(seg)
    return [t for t in tokens[skip:] if not t.startswith('-')]
