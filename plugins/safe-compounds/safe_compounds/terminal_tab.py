"""Windows Terminal (`wt`) calls, which run a command line in a new tab.

A call is approved when it opens one tab running one of two commands:

    wt [-w WINDOW] new-tab [-d DIR] [--title TITLE] claude attach SESSION_ID
    wt [-w WINDOW] new-tab [-d DIR] [--title TITLE] python|perl SCRIPT [ARG ...]

`nt`, `--window` and `--startingDirectory` are the same options spelled out.
`claude attach` takes the eight-character id of a background session and only
shows that session. SCRIPT is a `.py` file for python or a `.pl` file for perl, spelled out from the root or a
drive, in a trusted script folder, so it runs unread. The tab does not start in
the caller's folder, so a script that would need a read is judged against the
wrong files and isn't approved. DIR, where the tab starts, is a full path in a
trusted location.

`wt` reads a `;` in any argument, quoted or not, as the start of another of its
own commands, and it rebuilds the tab's command line, where a `"`, a `%` or a
trailing backslash can change what the program receives. Git Bash also turns an
argument such as `/a:/b` into a `;`-joined path list. A call holding any of
these is never approved. Every other form prompts, except one that names
PowerShell, which enforce.py BLOCKs.
"""

import re

from .paths import is_full_local_path, is_in_trusted_location
from .scripts import TAB_INTERPRETERS, _runs_unread, command_words, language_of

_SESSION_ID = re.compile(r'[0-9a-f]{8}')
_POWERSHELL = re.compile(r'(?<![\w-])(powershell|pwsh)(?![\w-])', re.IGNORECASE)
_TAB_OPTIONS = {'-d': 'dir', '--startingDirectory': 'dir', '--title': 'title'}

ALLOWED_FORMS = ('`wt -w 0 new-tab claude attach <8-character session id>` to show a background session, or '
                 '`wt -w 0 new-tab python|perl <absolute path to a .tmp script>` to run a script in a tab')


def is_terminal_program(word):
    return word.lower().removesuffix('.exe') == 'wt'


def is_refused_powershell(seg):
    """True for a `wt` call that names PowerShell and isn't an approved tab."""
    return bool(_POWERSHELL.search(seg)) and not is_terminal_tab_safe(seg)


def _may_become_path_list(word):
    """True for a word Git Bash could hand `wt` as a `;`-joined Windows path
    list (`/a:/b`): it holds a `/` and a `:` other than a drive letter's."""
    rest = re.sub(r'^[A-Za-z]:(?=[\\/])', '', word)
    return ':' in rest and '/' in rest


def _tab_command(words):
    """The command line the one new tab runs, or None when `words` is not the
    approved `wt` shape."""
    if any(c in word for word in words for c in ';\n"%') or any(word.endswith('\\') for word in words):
        return None
    if any(_may_become_path_list(word) for word in words):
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
        if option == 'dir' and not (is_full_local_path(rest[1]) and is_in_trusted_location(rest[1])):
            return None
        rest = rest[2:]
    return rest


def is_terminal_tab_safe(seg):
    # None too when another segment sets a variable, which the new tab could inherit.
    words = command_words(seg)
    # A wt invoked by path is some other file as far as this check can tell.
    if not words or not is_terminal_program(words[0]):
        return False
    command = _tab_command(words)
    if not command:
        return False
    if command[:2] == ['claude', 'attach']:
        return len(command) == 3 and bool(_SESSION_ID.fullmatch(command[2]))
    if command[0] not in TAB_INTERPRETERS or len(command) < 2:
        return False
    script = command[1]
    return is_full_local_path(script) and script.endswith(language_of(command[0])['direct_suffixes']) and _runs_unread(script)
