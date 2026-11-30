"""Commands that run another command named in their own arguments.

A wrapper is unwrapped and the command it runs is judged by the same checks as
if it were typed on its own, so each command has one verdict, wrapped or not.
A form whose command can't be read off the line - its arguments come from
input or from a file, or the hook can't find where the command starts - is
BLOCKed with a request for a form the hook can judge.
"""
import re

from .cloud import _flag_span, _flags
from .shell import first_word, shell_tokenize

# Each wrapper mapped to its own flags: (those taking a value, those taking
# none). A flag that changes where the command runs or splits a string into it
# (`env -C`, `env -S`) is left out, so it can't be unwrapped.
WRAPPERS = {
    'env': (_flags('-u --unset'), _flags('- -- -i --ignore-environment')),
    'timeout': (_flags('-s --signal -k --kill-after'),
                _flags('-- --preserve-status --foreground -v --verbose')),
    'command': (frozenset(), _flags('-- -p')),
    'exec': (_flags('-a'), _flags('-- -c -l')),
    'nohup': (frozenset(), _flags('--')),
    'nice': (_flags('-n --adjustment'), _flags('--')),
}

FIND_RUNS = ('-exec', '-execdir', '-ok', '-okdir')

UNSEEN_ARGUMENTS = (
    'BLOCKED: {what} runs a command with arguments the hook can\'t see, so that command '
    'can\'t be checked. {instead}, or write the logic as a .tmp/ Python script and run it.')
CANT_UNWRAP = (
    'BLOCKED: the hook can\'t tell which command "{seg}" runs: it uses a {word} option the '
    'hook doesn\'t know, or a word the shell would quote or expand. Run the command on its '
    'own, or give {word} only the options listed for it in WRAPPERS in wrappers.py, written '
    'without quotes, $, or wildcards.')


def unwrap(seg):
    """The command a wrapper runs, as its original text, so every check judges
    it exactly as if it were typed on its own. '' when it runs none (`env`
    printing the environment, `command -v` looking a name up); None when the
    hook can't tell. VAR=value words, before the wrapper or env's own, stay with
    the command, as the prefix it is judged with."""
    words = seg.split()
    i = 0
    while i < len(words) and re.match(r'^(\w+=|\d*[<>])', words[i]):
        i += 1
    prefix = ' '.join(words[:i] + [''])
    name = program_name(seg)
    value_flags, bare_flags = WRAPPERS[name]
    i += 1
    if name == 'command' and words[i:i + 1] in (['-v'], ['-V']):
        return prefix.strip()
    while i < len(words) and words[i].startswith('-'):
        # A value flag takes the next word as its value whatever it looks like
        # (`env -u -u prog`), so the look-ahead is given a plain word.
        span = _flag_span(words[i], 'value', value_flags, bare_flags)
        if span is None:
            return None
        i += span
    if name == 'timeout':
        if i >= len(words) or not re.fullmatch(r'(\d+\.?\d*|\.\d+)[smhd]?', words[i]):
            return None
        i += 1
    # The command's own text is passed on untouched, which needs the wrapper's
    # words to mean what they say: braces expand only around a comma or `..`.
    if any(re.search(r'["\'\\$`*?\[]|\{[^}]*(,|\.\.)', w) for w in words[:i]):
        return None
    return prefix + re.sub(r'^\s*(?:\S+\s+){%d}' % i, '', seg) if i < len(words) else prefix.strip()


def program_name(seg):
    """The program a segment starts with, in the spelling Windows runs it by
    (any case, with or without `.exe`)."""
    return first_word(seg).lower().removesuffix('.exe')


def block_reason(seg):
    """The BLOCK message for a segment whose command can't be read off the
    line, or None. A wrapper's command is checked the same way in turn, and so
    is a command after a shell keyword (`time`, `!`, `then`)."""
    from .approve import SHELL_BODY_KEYWORDS
    from .enforce import enforce_bash
    while first_word(seg) in SHELL_BODY_KEYWORDS:
        seg = re.sub(rf'^\s*{re.escape(first_word(seg))}\s*', '', seg, count=1)
    name = program_name(seg)
    if name == 'xargs':
        return UNSEEN_ARGUMENTS.format(what='xargs', instead='Run the command on the files directly')
    if name == 'find' and any(t in FIND_RUNS for t in shell_tokenize(seg)):
        return UNSEEN_ARGUMENTS.format(
            what='find -exec', instead='List the files with find, then run the command on them directly')
    if name in ('source', '.'):
        return ('BLOCKED: source runs a shell file\'s lines, which the hook can\'t check. '
                'Run the commands directly, or write the logic as a .tmp/ Python script and run it.')
    if name in WRAPPERS:
        inner = unwrap(seg)
        if inner is None:
            return CANT_UNWRAP.format(seg=seg.strip(), word=name)
        return enforce_bash(inner) if inner else None
    return None
