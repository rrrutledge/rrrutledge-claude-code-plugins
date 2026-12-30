"""Which local files a curl command writes, read from its words, so every
caller judges the same list; the `commands.is_curl_safe` and
`transcript_approval.py` docstrings say what each requires of it.

A written file is the value of an option in `_FILE_OPTIONS`, a
`%output{file}` or `%output{>>file}` in a `-w` format, or, with `-O`, the
current folder (or `--output-dir`) and the name each URL ends in. The values in
`_STREAMS` name no file, and neither does `%`, which is stderr for the trace
options. A null device is listed, and the callers' own path checks pass it.

The list can't be told (None) when options come from a file (`-K`), when a `-w`
format does (`@file`), for the `--expand-` form of an option that writes, for an
output name holding `#1` (curl fills it from the URL), with `-O` when the server
(`-J`) or `--expand-url` picks the name, and when bash could hand curl other
words than the command shows.
"""
import os
import re
import urllib.parse

from .shell import BRACE_LIST, EXPANSIONS, bash_words, split_options, strip_redirections, unmark_wildcards

# The options that take a value among those reviewed for a write to a trusted
# host (commands._curl_targets).
VALUE_OPTIONS = {
    '-X', '-H', '-d', '-F', '-T', '-m', '-o', '-w', '-D', '-u', '-A', '-b', '-c', '-e',
    '--request', '--header', '--data', '--data-raw', '--data-binary', '--data-urlencode',
    '--data-ascii', '--json', '--form', '--form-string', '--upload-file', '--max-time',
    '--connect-timeout', '--output', '--write-out', '--dump-header', '--user', '--user-agent',
    '--cookie', '--cookie-jar', '--referer', '--retry', '--retry-delay', '--url',
}
_TRACE_OPTIONS = {'--trace', '--trace-ascii'}
_FILE_OPTIONS = _TRACE_OPTIONS | {
    '-o', '--output', '-D', '--dump-header', '-c', '--cookie-jar', '--stderr', '--etag-save',
    '--alt-svc', '--hsts', '--libcurl', '--ssl-sessions',
}
# Every option whose value split_options must step over to read what follows.
_VALUED = VALUE_OPTIONS | _FILE_OPTIONS | {
    '-C', '-E', '-h', '-K', '-P', '-Q', '-r', '-t', '-U', '-x', '-y', '-Y', '-z',
    '--config', '--output-dir', '--url-query', '--expand-url',
}
# `--head` and `--ssl` are complete option names, listed so neither is read as
# short for `--header` or `--ssl-sessions`, which would take the next word.
_SWITCHES = {'--head', '--ssl', '--remote-name', '--remote-name-all', '--remote-header-name'}
_OUTPUT_OPTIONS = {'-o', '--output'}
_REMOTE_NAME = {'-O', '--remote-name', '--remote-name-all'}
_WRITE_OUT = {'-w', '--write-out'}
_CONFIG = {'-K', '--config'}
_EXPANDABLE = _FILE_OPTIONS | _CONFIG | _WRITE_OUT | {'--output-dir'}
_OUTPUT_IN_FORMAT = re.compile(r'%output\{(?:>>)?([^}]*)\}')
# Values that name no file: an empty one, and the process's own streams.
_STREAMS = {'', '-', '/dev/stdout', '/dev/stderr'}


def _words(segment):
    """`segment`'s words with their unquoted wildcards and braces marked, a
    quoted `$NAME` the hook can't fill left as written, or None when bash could
    split or add words in a way the text doesn't show."""
    text = (strip_redirections(segment) or '').strip()
    if text.startswith('('):  # a subshell's parentheses are not curl's words
        text = text.lstrip('( ').rstrip(') ')
    words = bash_words(text, expansions=True)
    if words is not None:
        return words
    return bash_words(text, expansions=True, keep_quoted=True)


def _named(value):
    """`value` as a file name the hook can judge, or None. A `$` may be a
    variable still to be filled: wrappers.py hands over a wrapped command with
    each word single-quoted, so `"$HOME/x"` arrives looking literal."""
    if '$' in value or any(mark in value for mark in EXPANSIONS.values()):
        return None
    return value


def written_files(segment):
    """The files the curl in `segment` writes, as named (relative ones are
    relative to the folder it runs in), or None when that can't be told."""
    words = _words(segment)
    if not words or any(BRACE_LIST.search(word) for word in words):
        return None
    # curl keeps an attached `=` as part of a short option's value.
    options, positionals = split_options(words[1:], _VALUED, _SWITCHES, keeps_equals=True)
    # A variable where an option can stand may hold one.
    if any(word.startswith('$') for word in positionals) or any('$' in name for name, _ in options):
        return None
    files, outputs, folders, urls = [], [], [], list(positionals)
    remote_name = False
    for name, value in options:
        if name in _CONFIG:
            return None
        if name.startswith('--expand-'):
            rest = '--' + name.removeprefix('--expand-')
            if any(option.startswith(rest) for option in _EXPANDABLE):
                return None
        if name == '--url':
            urls.append(value)
        elif name in _REMOTE_NAME:
            remote_name = True
        elif name == '--output-dir':
            folders.append(_named(value))
        elif name in _WRITE_OUT:
            # An unquoted `%{http_code}` reaches curl as written, since bash
            # expands only a brace list, refused above.
            value = unmark_wildcards(value)
            if value.startswith('@') or '$' in value:
                return None
            targets = _OUTPUT_IN_FORMAT.findall(value)
            if len(targets) != value.count('%output{'):
                return None
            files += [_named(t) for t in targets]
        elif name in _FILE_OPTIONS:
            if value in _STREAMS or (value == '%' and name in _TRACE_OPTIONS):
                continue
            if name in _OUTPUT_OPTIONS:
                if re.search(r'#\d', value):
                    return None
                outputs.append(_named(value))
            else:
                files.append(_named(value))
    if remote_name:
        if any(name in ('-J', '--remote-header-name', '--expand-url') for name, _ in options):
            return None
        outputs.append('.')
        outputs += [os.path.basename(urllib.parse.urlsplit(url).path) or '.' for url in urls]
    if None in files or None in outputs or None in folders:
        return None
    if not folders:
        return files + outputs
    # curl puts the folder in front of the name, an absolute one included. A
    # `--next` part may have no folder, so the bare name is judged too.
    if any(name in ('--next', '-:') for name, _ in options):
        files += outputs
    return files + [f'{folder}/{name}' for folder in folders for name in outputs]
