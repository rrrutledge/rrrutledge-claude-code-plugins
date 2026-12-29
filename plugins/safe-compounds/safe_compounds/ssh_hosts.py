"""`ssh` to the user's own computers, named in the `trusted_ssh_hosts` config:
a call is approved when the hook would approve what it runs as a local call.

- A remote command is judged by the hook's own rules. Its relative paths
  resolve against the home folder, where ssh starts, and being there earns
  nothing: home is no project folder.
- `cat <file> | ssh <host> python - <args>` is judged as `python <file> <args>`.

Folder checks read this machine's disk, so the rule suits a computer that keeps
its work at the same paths. A feed the hook can't name prompts: any stdin but
one `cat <file>`, or a file a command other than `_HARMLESS_BEFORE` and ssh
could have changed first.
"""
import contextlib
import os
import re
import shlex

from . import paths
from .config import get_config
from .shell import bash_words, split_segments, strip_redirections

_HARMLESS_BEFORE = frozenset({'cat', 'echo', 'sleep'})
_PYTHON = re.compile(r'(python3?|py)(\.exe)?', re.IGNORECASE)
_UNREADABLE = object()

# The arguments of each ssh call on the command line, mapped to what feeds them.
_feeds = {}


def _words(segment):
    return bash_words((strip_redirections(segment) or '').strip()) or []


def _is_ssh(word):
    return os.path.basename(word).lower().removesuffix('.exe') == 'ssh'


def note_command(command):
    """Record what feeds each ssh call in `command`: None for no pipe, the file
    for `cat <file> |`, else unreadable."""
    _feeds.clear()
    boundaries = []
    split_segments(command, boundaries=boundaries)
    starts = [0] + [end for _, end, _ in boundaries]
    ends = [start for start, _, _ in boundaries] + [len(command)]
    changed = False
    for start, end in zip(starts, ends):
        pipeline = [s for s in split_segments(command[start:end]) if s.strip()]
        for position, segment in enumerate(pipeline):
            words = _words(segment)
            if words[:1] == ['timeout'] and len(words) > 2 and words[1].isdigit():
                words = words[2:]
            if words and _is_ssh(words[0]):
                feed = None
                if position:
                    source = _words(pipeline[0])
                    named = position == 1 and len(source) == 2 and source[0] == 'cat' and not changed
                    feed = source[1] if named else _UNREADABLE
                _feeds.setdefault(tuple(words[1:]), set()).add(feed)
            elif words[:1] != [] and words[0] not in _HARMLESS_BEFORE:
                changed = True
            if strip_redirections(segment) != segment:
                changed = True


def is_listed(destination):
    hosts = get_config().get('trusted_ssh_hosts', [])
    return destination in hosts or destination.rpartition('@')[2] in hosts


def runs_trusted(args, remote_words):
    """True when what the ssh call `args` runs on a listed host would be
    approved here. `remote_words` are the words after the host."""
    feeds = _feeds.get(tuple(args))
    if not feeds or _UNREADABLE in feeds:
        return False
    remote = ' '.join(remote_words)
    head = bash_words(remote) or []
    for feed in feeds:
        if feed is None:
            if not _approved(remote):
                return False
        elif not (len(head) > 1 and head[1] == '-' and _PYTHON.fullmatch(os.path.basename(head[0]))
                  and _approved(shlex.join(['python', os.path.abspath(_local(feed)), *head[2:]]), home=False)):
            return False
    return True


def _local(path):
    return path if os.path.isabs(path) else os.path.join(os.environ.get('CLAUDE_CWD', os.getcwd()), path)


def _approved(command, home=True):
    """Judge `command` as the hook judges a local call."""
    from .approve import is_segment_trusted
    from .enforce import enforce_bash
    from .shell import sets_variables
    from .trust import get_trusted
    before = os.environ.get('CLAUDE_CWD')
    folder = contextlib.nullcontext()
    if home:
        os.environ['CLAUDE_CWD'] = os.path.expanduser('~')
        folder = paths.no_working_folder()
    try:
        folder.__enter__()
        segments = [s for s in split_segments(command, process_substitution=True) if s.strip()]
        return (bool(segments) and not enforce_bash(command, written=command)
                and not any(map(sets_variables, segments))
                and all(is_segment_trusted(s, get_trusted()) for s in segments))
    finally:
        folder.__exit__(None, None, None)
        if before is None:
            os.environ.pop('CLAUDE_CWD', None)
        else:
            os.environ['CLAUDE_CWD'] = before
