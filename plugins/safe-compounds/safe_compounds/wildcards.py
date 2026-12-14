"""Ready a segment's filename wildcards for judging: write them out as the files
they match, so a call over files in trusted locations is judged as the call that
names each one, or quote those whose first character already settles how a
program reads them."""
import glob
import os
import shlex

from .paths import convert_msys_path_to_windows, is_in_trusted_location, local_script_path
from .shell import WILDCARDS, ShellTokenizer, bash_words, shell_tokenize

# Quoting, expansions, other pattern forms, operators, and assignments all change
# how bash reads a word. _written_out leaves a word holding any of these alone,
# and quote_fixed_start_wildcards first reads it as bash does.
_NOT_PLAIN = set('\'"\\$`{}[]<>|&;()=')
_MAX_MATCHES = 200


def has_wildcard(text):
    return '*' in text or '?' in text


def trusted_matches(pattern, recursive=False):
    """The files `pattern` matches, forward slashes, when there is at least one
    and every one is in a trusted location (paths.is_in_trusted_location, which
    follows links). None otherwise, and for a pattern this can't read the way
    its caller will: a `[` or `{` form, or a wildcard in a name starting with a
    dot, which could match `..`. `recursive` makes `**` span folders, as node
    reads it; bash without globstar reads it as `*`."""
    if any(c in pattern for c in '[{'):
        return None
    if any(part.startswith('.') and has_wildcard(part) for part in pattern.replace('\\', '/').split('/')):
        return None
    if os.name == 'nt':
        pattern = convert_msys_path_to_windows(pattern)
        if pattern.startswith(('/', '\\')):
            return None
    cwd = os.environ.get('CLAUDE_CWD', os.getcwd())
    found = sorted(path.replace('\\', '/') for path in glob.glob(pattern, root_dir=cwd, recursive=recursive))
    if not found or len(found) > _MAX_MATCHES:
        return None
    for path in found:
        local = local_script_path(path)
        # A name starting with `-` would reach the program as an option.
        if path.startswith('-') or local is None or not is_in_trusted_location(local):
            return None
    return found


def _raw_words(segment):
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


def _written_out(word, deletes):
    """The quoted file names bash puts in place of the unquoted `word`, or None
    to leave it as written. A word that starts with a wildcard stays: an
    earlier segment could create a file that it then matches as an option. When the call deletes, a word that takes everything
    in a folder (`dir/*`) names the folder too, so rm's own protections for
    that folder still apply."""
    if not has_wildcard(word) or _NOT_PLAIN & set(word) or word.startswith(('-', '#', '*', '?')) or '://' in word:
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
    if deletes and not last.strip('*?'):
        if has_wildcard(folder):
            return None
        found.append(folder or '.')
    return ' '.join(shlex.quote(path) for path in found)


def _rewrite_words(segment, rewrite):
    """`segment` with each word replaced by `rewrite(word)`, where that isn't None."""
    pieces, last = [], 0
    for start, end in _raw_words(segment):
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
            text = read[0]
            for char, mark in WILDCARDS.items():
                text = text.replace(mark, char)
            if text == read[0]:  # its wildcards are all quoted
                return None
        if text.startswith(('-', '+', '#', '*', '?', '\\')):
            return None
        return shlex.quote(text)
    return _rewrite_words(segment, quoted)


def write_out_wildcards(segment):
    """`segment` with each unquoted `*` or `?` word whose matches are all in
    trusted locations (trusted_matches) replaced by those names. Every other
    word stays as written."""
    # `rm` anywhere in the segment, so a wrapper (`timeout 5 rm`) counts too.
    # Each word is unquoted first, as bash reads it (`\\rm`, `'rm'`).
    deletes = any(word.rsplit('/', 1)[-1].lower() in ('rm', 'rm.exe')
                  for start, end in _raw_words(segment) for word in shell_tokenize(segment[start:end]))
    return _rewrite_words(segment, lambda word: _written_out(word, deletes))
