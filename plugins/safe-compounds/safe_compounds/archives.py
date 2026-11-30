"""Safety checkers for unzip, tar, and zip.

Listing and testing an archive is approved anywhere. Unpacking and creating are
approved where cp/mv may write. Each checker allowlists the options it
understands, so an option that deletes originals, runs another program, or lets
an archive write outside the chosen folder goes to a manual prompt.
"""
import re

from .commands import _dest_allowed
from .paths import is_path_within_trusted_destination
from .shell import first_word, shell_tokenize

_INFO_ONLY = (['--version'], ['--help'])


def _args(seg, command):
    """The arguments after the command name, or None when something precedes it:
    an env assignment such as UNZIP= or TAR_OPTIONS= injects options unseen."""
    tokens = shell_tokenize(seg)
    if not tokens or first_word(tokens[0]).lower().removesuffix('.exe') != command:
        return None
    return tokens[1:]


# --------------------------------------------------------------- unzip --------
# Modes that list, test, or print to stdout, leaving the disk untouched.
_UNZIP_READ_MODES = set('ltvzpc')
_UNZIP_EXTRACT_FLAGS = set('qonjfuaCLDbh')


def is_unzip_safe(seg):
    """Approve unzip's read modes anywhere, and extraction into a folder cp may
    write to. A trusted destination dir (~/Downloads) takes extraction only with
    -n, because the command doesn't show which files an archive would replace."""
    args = _args(seg, 'unzip')
    if args is None:
        return False
    if args and args[0].startswith('-Z'):
        return True  # zipinfo mode only describes the archive
    flags, dirs, archive = set(), [], None
    tokens = iter(args)
    for token in tokens:
        if not token.startswith('-'):
            archive = archive or token
        elif token.startswith('-d'):
            dirs.append(token[2:] or next(tokens, ''))
        elif archive:
            # Past the archive name, unzip takes only -d and -x as options.
            if token != '-x':
                return False
        else:
            for i, char in enumerate(token[1:], start=1):
                if char == 'd':
                    dirs.append(token[i + 1:] or next(tokens, ''))
                    break
                if char not in _UNZIP_READ_MODES | _UNZIP_EXTRACT_FLAGS:
                    return False
                flags.add(char)
    if archive is None or flags & _UNZIP_READ_MODES:
        return True
    dirs = dirs or ['.']
    never_overwrites = 'n' in flags and not flags & set('ofu')
    return all(d and (_dest_allowed(d) or (never_overwrites and is_path_within_trusted_destination(d)))
               for d in dirs)


# ----------------------------------------------------------------- tar --------
_TAR_SHORT_MODES = {'c': 'create', 'x': 'extract', 't': 'list'}
_TAR_LONG_MODES = {'--create': 'create', '--extract': 'extract', '--get': 'extract', '--list': 'list'}
_TAR_SHORT_FLAGS = set('vzjJZakpmoO')
_TAR_LONG_FLAGS = {
    '--verbose', '--gzip', '--bzip2', '--xz', '--zstd', '--auto-compress', '--keep-old-files',
    '--skip-old-files', '--overwrite', '--no-same-owner', '--no-same-permissions',
    '--preserve-permissions', '--to-stdout', '--wildcards', '--force-local', '--totals',
}
_TAR_SHORT_VALUES = {'f': '--file', 'C': '--directory'}
_TAR_LONG_VALUES = {'--file', '--directory', '--exclude', '--strip-components'}


def _parse_tar(args):
    """Return (modes, {long option: [values]}), or None for an unknown option."""
    modes, values = set(), {}
    tokens = iter(args)

    def add_short(char):
        if char in _TAR_SHORT_MODES:
            modes.add(_TAR_SHORT_MODES[char])
            return True
        return char in _TAR_SHORT_FLAGS

    def add_value(name, value):
        values.setdefault(name, []).append(value)

    if args and not args[0].startswith('-'):
        # Old style (`tar xzf a.tar`): each value letter takes the next argument in turn.
        for char in next(tokens):
            if char in _TAR_SHORT_VALUES:
                add_value(_TAR_SHORT_VALUES[char], next(tokens, ''))
            elif not add_short(char):
                return None
    for token in tokens:
        if token.startswith('--'):
            name, equals, value = token.partition('=')
            if name in _TAR_LONG_VALUES:
                add_value(name, value if equals else next(tokens, ''))
            elif token in _TAR_LONG_MODES:
                modes.add(_TAR_LONG_MODES[token])
            elif token not in _TAR_LONG_FLAGS:
                return None
        elif token.startswith('-') and token != '-':
            for i, char in enumerate(token[1:], start=1):
                if char in _TAR_SHORT_VALUES:
                    add_value(_TAR_SHORT_VALUES[char], token[i + 1:] or next(tokens, ''))
                    break
                if not add_short(char):
                    return None
    return modes, values


def is_tar_safe(seg):
    """Approve listing anywhere, extraction into a folder cp may write to, and
    creation of an archive at such a path."""
    args = _args(seg, 'tar')
    if args is None:
        return False
    if args in _INFO_ONLY:
        return True
    parsed = _parse_tar(args)
    if parsed is None:
        return False
    modes, values = parsed
    archives = values.get('--file', [])
    dirs = values.get('--directory', [])
    # Repeated -C values chain relative to each other, so only one is judged.
    if len(modes) != 1 or len(archives) > 1 or len(dirs) > 1:
        return False
    # GNU tar reads `host:path` as an archive on another machine.
    if any(':' in re.sub(r'^[A-Za-z]:', '', a) for a in archives):
        return False
    mode = modes.pop()
    if mode == 'list':
        return True
    if mode == 'extract':
        return _dest_allowed(dirs[0] if dirs else '.')
    return all(a == '-' or _dest_allowed(a) for a in archives)


# ----------------------------------------------------------------- zip --------
_ZIP_FLAGS = re.compile(r'^-[rqvjyXD0-9]+$')


def is_zip_safe(seg):
    """Approve creating or updating an archive at a path cp may write to. -m
    (delete the originals), -d (delete entries), and -T/-TT (run a command) fall
    outside the allowed flags."""
    args = _args(seg, 'zip')
    if args is None:
        return False
    if args in _INFO_ONLY:
        return True
    archive = None
    for token in args:
        if token in ('-x', '-i'):
            if archive is None:
                return False
        elif token.startswith('-') and token != '-':
            if not _ZIP_FLAGS.match(token):
                return False
        elif archive is None:
            archive = token
    return archive is not None and (archive == '-' or _dest_allowed(archive))


CHECKERS = {'unzip': is_unzip_safe, 'tar': is_tar_safe, 'zip': is_zip_safe}
