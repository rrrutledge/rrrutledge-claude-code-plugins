"""Ready a segment's filename wildcards for judging: write them out as the files
they match, so a call over files in trusted locations is judged as the call that
names each one, or quote those whose first character already settles how a
program reads them."""
import glob
import itertools
import math
import os
import re
import shlex

from .paths import convert_msys_path_to_windows, is_in_trusted_location, local_script_path
from .shell import ShellTokenizer, bash_words, shell_tokenize

# A word holding any of these is left alone: quoting, expansions, other pattern
# forms, operators, and assignments all change how bash reads it.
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


def _comma_lists_written_out(pattern):
    """Every pattern a `{a,b}` comma list stands for, or None for a brace form
    this doesn't read: a nested or unmatched brace, a group with no comma
    (`{1..3}`), a `\\` or `$` beside it, or more than _MAX_MATCHES patterns."""
    if '{' not in pattern:
        return [pattern]
    if '\\' in pattern or '$' in pattern:
        return None
    pieces = re.split(r'\{([^{}]*)\}', pattern)
    fixed, groups = pieces[0::2], [group.split(',') for group in pieces[1::2]]
    if any('{' in text or '}' in text for text in fixed) or any(len(group) < 2 for group in groups):
        return None
    if math.prod(map(len, groups)) > _MAX_MATCHES:
        return None
    return [''.join(map(''.join, zip(fixed, (*choice, '')))) for choice in itertools.product(*groups)]


def node_test_pattern_is_trusted(pattern):
    """True when a quoted pattern given to `node --test`, which expands it
    itself, matches only files in trusted locations. Each pattern a comma list
    stands for has to pass trusted_matches on its own."""
    forms = _comma_lists_written_out(pattern)
    return forms is not None and all(trusted_matches(form, recursive=True) is not None for form in forms)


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
    actions whether or not bash expands the word. A word starting with a
    wildcard, `-`, `+`, or `#`, or holding a character in _NOT_PLAIN, stays
    unquoted."""
    def quoted(word):
        if has_wildcard(word) and not _NOT_PLAIN & set(word) and not word.startswith(('-', '+', '#', '*', '?')):
            return shlex.quote(word)
        return None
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
