"""Block rules as data: a call of a program that is refused with a redirect.

A block that says "this program, these subcommand words, this flag: use that
form instead" is one entry in blocks.json, with a test case in the corpus and
no new code.
Blocks that read more than words, flags and an endpoint (quoting, redirection,
where a file or folder sits, which script an interpreter runs) stay in
enforce.py, and git's stay in specs/git.json as `"on_use": "block"`.

An entry is an object with these keys:

    {"program": ["glab"],
     "words": ["mr", "note"],
     "flags": ["-m", "--message"],
     "unless": ["create", "delete", "--resolve"],
     "why": "the reason, for the person reading this file",
     "message": "BLOCKED: the text Claude sees, with {flag} for the flag that matched"}

- program: the program names the entry covers, matched by name (a path and
  `.exe` are dropped). A program behind a wrapper (`timeout 60 glab ...`) is
  covered the same as one run bare.
- words: the subcommand words, which must be the first words after the program
  once leading flags (words that start with `-`) are skipped. A flag's value
  before the subcommand, spelled as a separate word, is not skipped.
- flags: the call carries one of these. A one-letter flag (`-m`) matches a word
  that starts with it, which covers `-m x` and `-mx`; any other flag matches a
  word that is it, or it with `=value`, so `--message x` and `--message=x`
  match and `-Rteam/repo` does not match `-m`.
- flag_value: with `flags`, the call carries one of the flags with exactly this
  value, as `-` is for `glab mr update -d -`. A one-letter flag takes its value
  attached (`-d-`), as the next word (`-d -`), or as the next word when it ends
  a bundle (`-yd -`), and a long flag may be an abbreviation of a listed one.
- rewritten_switches: in place of flags, true: the call carries a word Git Bash
  won't hand the program as a switch. That is `/`, a letter, then letters or digits (`/query`, `/V1`), which
  it rewrites into a file path, or `//?`, which arrives with both slashes. `/?`
  arrives as written, and a path with a second slash (`/c/x`) is no switch.
- unless: the entry does not fire when any word of the call before `--` is one
  of these, or one of these with `=value`, leading flags included.
- api: for a `gh api` or `glab api` call, in place of words and flags: a list of
  {"methods": [...], "path": "..."} the call may match, or a path list in
  "path". The call is read the way the CLI reads it (`read_api_call`), so a flag
  ahead of the endpoint and the method spelled `-XPUT`, `--method=PUT` or
  implied by a field are all seen. In a path, `<n>` is a number, `<rest>` is
  anything further down (or nothing), and any other `<name>` is one segment.
  A `gh` endpoint is read with its query string, doubled slashes and host
  removed (`gh_api_path`), a `glab` one with its query string and outer
  slashes removed.
- why: the reason for the block.
- message: the text Claude sees. `{flag}` becomes the flag that matched, and
  `{plugin_root}` the folder of the running plugin copy, with forward slashes,
  so a script the message names runs as written.

tests/test_blocks.py fails when an entry carries a key not listed here or has
no BLOCK case in the corpus that fires it.
"""
import json
import os
import re

from . import session_mgr
from .cloud import _program
from .commands import gh_api_path, read_gh_api, read_glab_api

BLOCKS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'blocks.json')
KNOWN_KEYS = {'program', 'words', 'flags', 'flag_value', 'rewritten_switches', 'unless', 'api', 'why', 'message'}
_API_READERS = {'gh': read_gh_api, 'glab': read_glab_api}

_REWRITTEN_SWITCH = re.compile(r'/[A-Za-z][A-Za-z0-9]*|//\?')

_BLOCKS = None


def load_blocks():
    """The entries of blocks.json, each with its api paths compiled."""
    global _BLOCKS
    if _BLOCKS is None:
        # A missing or malformed file raises, so every block turning off at once is loud.
        with open(BLOCKS_FILE, encoding='utf-8') as f:
            entries = json.load(f)
        _BLOCKS = [{**entry, '_api': [(frozenset(rule['methods']), [_path_regex(p) for p in _paths(rule)])
                                      for rule in entry.get('api', [])]}
                   for entry in entries]
    return _BLOCKS


def _paths(rule):
    path = rule['path']
    return [path] if isinstance(path, str) else path


def _path_regex(template):
    parts = []
    for part in re.split(r'(<\w+>)', template):
        if part == '<n>':
            parts.append(r'\d+')
        elif part == '<rest>':
            parts.append(r'(?:/.*)?')
        elif part.startswith('<'):
            parts.append(r'[^/]+')
        else:
            parts.append(re.escape(part))
    return re.compile(''.join(parts), re.DOTALL)


def _skip_leading_flags(args):
    i = 0
    while i < len(args) and args[i].startswith('-'):
        i += 1
    return i


def _matches_flag(word, flag):
    if len(flag) == 2:
        return word.startswith(flag)
    return word.partition('=')[0] == flag


def _flag_hit(head, flags):
    return next((flag for word in head for flag in flags if _matches_flag(word, flag)), None)


def _values_of(head, flag):
    """The values `head` gives `flag`, read like getopt for a one-letter flag."""
    for i, word in enumerate(head):
        following = head[i + 1] if i + 1 < len(head) else ''
        if len(flag) == 2:
            if not word.startswith('-') or word.startswith('--'):
                continue
            if word == flag or (word.endswith(flag[1]) and not word.startswith(flag)):
                yield following
            elif word.startswith(flag):
                yield word[2:].removeprefix('=')
        elif word.startswith('--') and len(word.partition('=')[0]) > 2:
            name, eq, value = word.partition('=')
            if flag.startswith(name):
                yield value if eq else following


def _word_exempt(word, names):
    return word in names or word.partition('=')[0] in names


def _api_fires(entry, program, args):
    reader = _API_READERS.get(program)
    if reader is None:
        return None
    method, endpoint, _, _ = reader(args)
    path = gh_api_path(endpoint) if program == 'gh' else endpoint.split('?')[0].strip('/')
    for methods, regexes in entry['_api']:
        if method in methods and any(regex.fullmatch(path) for regex in regexes):
            return ''
    return None


def _fires(entry, program, args):
    """The text for `{flag}` when `entry` fires on a call of `program` with `args`
    (its words after the program), else None."""
    start = _skip_leading_flags(args)
    if 'api' in entry:
        if args[start:start + 1] != ['api']:
            return None
        return _api_fires(entry, program, args[start + 1:])
    words = entry.get('words', [])
    if args[start:start + len(words)] != words:
        return None
    head = args[:args.index('--')] if '--' in args else args
    if any(_word_exempt(word, entry.get('unless', ())) for word in head):
        return None
    if entry.get('rewritten_switches'):
        return next((word for word in head if _REWRITTEN_SWITCH.fullmatch(word)), None)
    flags = entry.get('flags')
    if not flags:
        return ''
    if 'flag_value' in entry:
        for flag in flags:
            if entry['flag_value'] in _values_of(head, flag):
                return flag
        return None
    return _flag_hit(head, flags)


def find_block(runs):
    """(entry, flag text) of the first entry that fires on one of `runs`, each
    a program's words with its wrappers removed, or None."""
    for words in runs:
        program = _program(words[0])
        for entry in load_blocks():
            if program in entry['program']:
                flag = _fires(entry, program, words[1:])
                if flag is not None:
                    return entry, flag
    return None


def block_message(runs):
    """The block's message for the first entry that fires on `runs`, or None."""
    found = find_block(runs)
    if not found:
        return None
    entry, flag = found
    return (entry['message'].replace('{flag}', flag)
            .replace('{plugin_root}', session_mgr.PLUGIN_DIR.replace('\\', '/')))
