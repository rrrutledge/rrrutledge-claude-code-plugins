"""Ready a segment's filename wildcards (`*`, `?`, `[...]`) for judging: write
them out as the files they match, so a call over files in trusted locations is judged as the call that
names each one, or quote those whose fixed start already settles how a
program reads them (a first character, or the `--option=` of one of pytest's
drop-only options), or quote negated-class words for a program that expands
the pattern itself."""
import fnmatch
import glob
import os
import re
import shlex

from .paths import MAX_MATCHES, convert_msys_path_to_windows, is_in_trusted_location, local_script_path, on_another_computer
from .shell import WILDCARDS, bash_words, raw_words, shell_tokenize, unmark_wildcards

# Quoting, expansions, other pattern forms, operators, and assignments all change
# how bash reads a word. _is_plain rejects a word holding any of these, apart
# from the brackets of a plain class (_CLASS); quote_negated_class_words sets
# negated classes aside before that test, and _written_out and
# quote_fixed_start_wildcards first read a quoted word as bash does.
_NOT_PLAIN = set('\'"\\$`{}[]<>|&;()=')
# A `[...]` class that Python's glob reads as bash does. A negated class, a
# POSIX class and any other character in the brackets are left as written.
_CLASS = re.compile(r'\[[\w.,+-]+\]')
# A negated class of those same characters. It matches exactly one character.
NEGATED_CLASS = re.compile(r'\[[!^][\w.,+-]+\]')
# pytest options that only drop tests from collection: pytest never runs or
# writes what they name.
PYTEST_DROP_OPTIONS = ('--ignore', '--ignore-glob', '--deselect')


def has_wildcard(text):
    return '*' in text or '?' in text or bool(_CLASS.search(text))


def trusted_matches(pattern, recursive=False):
    """The files `pattern` matches, forward slashes, when there is at least one
    and every one is in a trusted location (paths.is_in_trusted_location, which
    follows links). None otherwise, and for a pattern this can't read the way
    its caller will: a `{`, a `[` outside a plain class (_CLASS), or a wildcard
    in a name starting with a dot, which could match `..`. None too for a command on another
    computer, where other files match. Without `recursive`, a match
    must agree in case too, since bash's matching is case-sensitive where Windows' is not. `recursive` makes `**` span folders, as node
    reads it; bash without globstar reads it as `*`."""
    if on_another_computer() or '{' in pattern or '[' in _CLASS.sub('', pattern):
        return None
    if any(part.startswith('.') and has_wildcard(part) for part in pattern.replace('\\', '/').split('/')):
        return None
    if os.name == 'nt':
        pattern = convert_msys_path_to_windows(pattern)
        if pattern.startswith(('/', '\\')):
            return None
    cwd = os.environ.get('CLAUDE_CWD', os.getcwd())
    found = sorted(path.replace('\\', '/') for path in glob.glob(pattern, root_dir=cwd, recursive=recursive))
    if not recursive:
        parts = [part for part in pattern.replace('\\', '/').split('/') if part]
        found = [path for path in found
                 if all(map(fnmatch.fnmatchcase, [name for name in path.split('/') if name], parts))]
    if not found or len(found) > MAX_MATCHES:
        return None
    for path in found:
        local = local_script_path(path)
        # A name starting with `-` would reach the program as an option.
        if path.startswith('-') or local is None or not is_in_trusted_location(local):
            return None
    return found


def _is_plain(word):
    """True when `word` can be rewritten: apart from plain classes it holds
    nothing in _NOT_PLAIN, it names no URL, and it starts with no wildcard,
    `-` or `#`."""
    return not (_NOT_PLAIN & set(_CLASS.sub('', word))
                or word.startswith(('-', '#', '*', '?', '[')) or '://' in word)


def _written_out(word, deletes):
    """The quoted file names bash puts in place of `word`, or None to leave it
    as written. A word holding quotes or a backslash is first read as bash reads
    it (`".tmp/"*.py`), and stays when it quotes a wildcard, a leading `~` or
    part of a `[...]` class, or holds a variable. A word that starts with a wildcard stays: an
    earlier segment could create a file that it then matches as an option. When
    the call deletes, a word whose last part is only wildcards and plain classes
    (`dir/*`, `dir/[ab]`) names the folder too, since it may take everything
    there, so rm's own protections for that folder still apply."""
    if not has_wildcard(word):
        return None
    if set('\'"\\') & set(word):
        read = bash_words(word, expansions=True, expand_variables=False)
        if not read or len(read) != 1 or re.search(r'^~|[*?\[]', read[0]):
            return None
        unquoted = unmark_wildcards(read[0])
        if _CLASS.findall(unquoted) != _CLASS.findall(word):  # `[a"-"c]` is no range
            return None
        word = unquoted
    if not _is_plain(word):
        return None
    if word.startswith('~'):
        home = bash_words('~')
        if not word.startswith('~/') or not home:
            return None
        word = home[0].replace('\\', '/') + word[1:]
    found = trusted_matches(word)
    if found is None:
        return None
    folder, _, last = word.replace('\\', '/').rstrip('/').rpartition('/')
    if deletes and not _CLASS.sub('', last).strip('*?'):
        if has_wildcard(folder):
            return None
        found.append(folder or '.')
    return ' '.join(shlex.quote(path) for path in found)


def _rewrite_words(segment, rewrite):
    """`segment` with each word replaced by `rewrite(word)`, where that isn't None."""
    pieces, last = [], 0
    for start, end in raw_words(segment):
        new = rewrite(segment[start:end])
        if new is not None:
            pieces += [segment[last:start], new]
            last = end
    return ''.join(pieces) + segment[last:]


def quote_fixed_start_wildcards(segment):
    """`segment` with each unquoted `*` or `?` word quoted when its first
    character settles that no file it matches is `+` or starts with `-`, so a
    program that spells its actions that way, as `find` does, reads the same
    actions whether or not bash expands the word. A word holding a character
    in _NOT_PLAIN is first read as bash reads it (shell.bash_words: quotes,
    `~`, known variables). A word stays unquoted when that reading is unsure,
    or when the word, as read, starts with a wildcard, `-`, `+`, `#`, or `\\`."""
    def quoted(word):
        if not has_wildcard(word):
            return None
        text = word
        if _NOT_PLAIN & set(word):
            read = bash_words(word, wildcards=True)
            if not read or len(read) != 1:
                return None
            text = unmark_wildcards(read[0])
            if text == read[0]:  # its wildcards are all quoted
                return None
        if text.startswith(('-', '+', '#', '*', '?', '\\')):
            return None
        return shlex.quote(text)
    return _rewrite_words(segment, quoted)


def quote_negated_class_words(segment):
    """(`segment` with each unquoted word holding a negated class quoted, those
    words), for a program that expands a quoted pattern itself. A word stays as
    written when it starts with `[` or `~`, or when the rest of it, with its
    negated classes removed, fails _is_plain."""
    quoted = []

    def quote(word):
        rest = NEGATED_CLASS.sub('', word)
        if rest == word or word.startswith(('[', '~')) or not _is_plain(rest):
            return None
        quoted.append(word)
        return shlex.quote(word)

    return _rewrite_words(segment, quote), quoted


def _quoted_drop_option(word):
    """`word` quoted when it joins a value to one of PYTEST_DROP_OPTIONS with
    `=`, else None. Every file bash could match starts with that same
    `--option=`, so pytest reads each match as another `--option=value`. A word
    holding quoting, an expansion or an operator stays as written."""
    name, has_value, _ = word.partition('=')
    if not has_value or name not in PYTEST_DROP_OPTIONS or (_NOT_PLAIN - set('=[]')) & set(word):
        return None
    return shlex.quote(word)


def write_out_wildcards(segment):
    """`segment` with its unquoted wildcard words readied for a second judging.

    In a call with a `pytest` word anywhere (so `python -m` and wrappers
    count), each drop-only option is quoted first (_quoted_drop_option).
    Then each unquoted wildcard word whose matches are all in trusted
    locations (trusted_matches) is replaced by those names, and every other
    word stays as written. No file names are written out beside `--basetemp`:
    pytest deletes the folder in that place, and bash can sort the matches in
    another order than the one written here."""
    # Programs named anywhere in the segment, so a wrapper (`timeout 5 rm`)
    # counts too. Each word is unquoted first, as bash reads it (`\\rm`, `'rm'`).
    words = [word for start, end in raw_words(segment) for word in shell_tokenize(segment[start:end])]
    programs = {word.rsplit('/', 1)[-1].lower().removesuffix('.exe') for word in words}
    if 'pytest' in programs:
        segment = _rewrite_words(segment, _quoted_drop_option)
    if any(word.startswith('--basetemp') for word in words):
        return segment
    return _rewrite_words(segment, lambda word: _written_out(word, 'rm' in programs))
