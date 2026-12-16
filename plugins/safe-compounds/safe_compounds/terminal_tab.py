"""Windows Terminal (`wt`) calls, which run a command line in a new tab.

A call is approved when it opens one tab running one of two commands:

    wt [-w WINDOW] new-tab [-d DIR] [--title TITLE] claude attach SESSION_ID
    wt [-w WINDOW] new-tab [-d DIR] [--title TITLE] python SCRIPT [ARG ...]

`nt`, `--window` and `--startingDirectory` are the same options spelled out.
`claude attach` takes the eight-character id of a background session and only
shows that session. SCRIPT is an absolute drive-letter path to a `.py` file in
a trusted script folder, so it runs unread. The tab does not start in the
caller's folder, so a script that would need a read is judged against the wrong
files and isn't approved. DIR, where the tab starts, is an absolute path in a
trusted location.

`wt` reads a `;` in any argument, quoted or not, as the start of another of its
own commands, and it rebuilds the tab's command line, where a `"`, a `%` or a
trailing backslash can change what the program receives. A call holding any of
these is never approved. Every other form prompts, except one that names
PowerShell, which enforce.py BLOCKs.
"""

import re

from .paths import is_in_trusted_location
from .scripts import _runs_unread
from .shell import bash_words

_PYTHONS = ('python', 'python3', 'py')
_ABSOLUTE = re.compile(r'[A-Za-z]:[\\/]')
_SESSION_ID = re.compile(r'[0-9a-f]{8}')
_TAB_OPTIONS = {'-d': 'dir', '--startingDirectory': 'dir', '--title': 'title'}

ALLOWED_FORMS = ('`wt -w 0 new-tab claude attach <8-character session id>` to show a background session, or '
                 '`wt -w 0 new-tab python <absolute path to a .tmp script>` to run a script in a tab')


def is_terminal_program(word):
    return word.lower().removesuffix('.exe') == 'wt'


def names_powershell(seg):
    """True when a `wt` call names PowerShell as something it could run, so a
    profile (`-p PowerShell`) and `cmd /c "powershell ..."` count. A tab's title
    or folder, and the arguments of a python script in a tab, don't."""
    words = bash_words(seg)
    if words is None:
        words = seg.split()
    previous, in_script_args = '', False
    for word in words[1:]:
        for index, part in enumerate(word.split(';')):
            if index:
                in_script_args = False
            if in_script_args or (index == 0 and previous in _TAB_OPTIONS):
                continue
            for token in part.split():
                name = re.split(r'[\\/]', token.strip('"\'&'))[-1].lower().removesuffix('.exe')
                if name in ('powershell', 'pwsh'):
                    return True
        if previous in _PYTHONS and word.endswith('.py'):
            in_script_args = True
        previous = word
    return False


def _tab_command(words):
    """The command line the one new tab runs, or None when `words` is not the
    approved `wt` shape."""
    if any(c in word for word in words for c in ';\n"%') or any(word.endswith('\\') for word in words):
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
    if not words or not is_terminal_program(words[0]):
        return False
    command = _tab_command(words)
    if not command:
        return False
    if command[:2] == ['claude', 'attach']:
        return len(command) == 3 and bool(_SESSION_ID.fullmatch(command[2]))
    if command[0] not in _PYTHONS or len(command) < 2:
        return False
    script = command[1]
    return bool(_ABSOLUTE.match(script)) and script.endswith('.py') and _runs_unread(script)
