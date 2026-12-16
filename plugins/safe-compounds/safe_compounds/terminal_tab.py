"""Windows Terminal (`wt`) calls, which run a command line in a new tab.

A call is approved when it opens one tab running one of two commands:

    wt [-w WINDOW] new-tab [-d DIR] [--title TITLE] claude attach SESSION_ID
    wt [-w WINDOW] new-tab [-d DIR] [--title TITLE] python SCRIPT [ARG ...]

`nt`, `--window` and `--startingDirectory` are the same options spelled out.
`claude attach` takes the eight-character id of a background session and only
shows that session. SCRIPT is an absolute drive-letter path to a `.py` file,
since the tab does not start in the caller's folder, and it passes the check a
direct `python SCRIPT` call passes. DIR, where the tab starts, is an absolute
path in a trusted location.

`wt` reads a `;` in any argument, quoted or not, as the start of another of its
own commands, so a call holding one is never approved. Every other form prompts,
except one that names PowerShell, which enforce.py BLOCKs.
"""

import re
import shlex

from .paths import is_in_trusted_location
from .scripts import check_python_segment
from .shell import bash_words

_PYTHONS = ('python', 'python3', 'py')
_ABSOLUTE = re.compile(r'[A-Za-z]:[\\/]')
_SESSION_ID = re.compile(r'[0-9a-f]{8}')
_TAB_OPTIONS = {'-d': 'dir', '--startingDirectory': 'dir', '--title': 'title'}

ALLOWED_FORMS = ('`wt -w 0 new-tab claude attach <8-character session id>` to show a background session, or '
                 '`wt -w 0 new-tab python <absolute path to a script>` to run a script in a tab')


def is_terminal_program(word):
    return word.lower().removesuffix('.exe') == 'wt'


def names_powershell(seg):
    """True when a `wt` call names PowerShell anywhere but as a tab's title or
    folder, so a profile (`-p PowerShell`) and `cmd /c powershell` count."""
    words = bash_words(seg)
    if words is None:
        words = seg.split()
    previous = ''
    for word in words[1:]:
        for part in word.split(';'):
            name = re.split(r'[\\/]', part.strip(' "\'&'))[-1].lower().removesuffix('.exe')
            if name in ('powershell', 'pwsh') and previous not in _TAB_OPTIONS:
                return True
        previous = word
    return False


def _tab_command(words):
    """The command line the one new tab runs, or None when `words` is not the
    approved `wt` shape."""
    if not words or not is_terminal_program(words[0]) or any(';' in w or '\n' in w for w in words):
        return None
    rest = words[1:]
    if rest[:1] in (['-w'], ['--window']):
        if len(rest) < 2 or rest[1].startswith('-'):
            return None
        rest = rest[2:]
    if rest[:1] not in (['new-tab'], ['nt']):
        return None
    rest = rest[1:]
    while rest and rest[0].startswith('-'):
        option = _TAB_OPTIONS.get(rest[0])
        if option is None or len(rest) < 2:
            return None
        if option == 'dir' and not (_ABSOLUTE.match(rest[1]) and is_in_trusted_location(rest[1])):
            return None
        rest = rest[2:]
    return rest


def is_terminal_tab_safe(seg):
    words = bash_words(seg)
    # A wt invoked by path is some other file as far as this check can tell.
    if not words or re.search(r'[\\/]', words[0]):
        return False
    command = _tab_command(words)
    if not command:
        return False
    if command[:2] == ['claude', 'attach']:
        return len(command) == 3 and bool(_SESSION_ID.fullmatch(command[2]))
    if command[0] not in _PYTHONS or len(command) < 2:
        return False
    script = command[1]
    if not (_ABSOLUTE.match(script) and script.endswith('.py')):
        return False
    return check_python_segment(shlex.join(command), command[0])
