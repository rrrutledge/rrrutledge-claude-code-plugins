"""Safety checkers for unzip, tar, zip, and `python -m zipfile`.

Listing and testing an archive is approved anywhere. Unpacking and creating are
approved where cp may write, and creating reads its inputs from where cp may
copy. Each checker allowlists the options it understands, so an option that
deletes originals, runs another program, or lets an archive write outside the
chosen folder goes to a manual prompt.

Overwriting where cp may write is allowed, as it is for cp. A trusted
destination dir (~/Downloads plus `trusted_destination_dirs`) is the
exception: it takes only `unzip -n` (never overwrite), because the command
doesn't show which files an archive would replace. These checkers outrank a
configured `unzip`, `tar`, or `zip` entry.
"""
import os

from .commands import _dest_allowed, _source_allowed
from .paths import is_path_within_trusted_destination
from .shell import shell_tokenize


def tool_name(word):
    """The archive tool `word` names, or None. Windows resolves TAR.EXE and Tar
    to the same program, so any case matches."""
    name = word.lower().removesuffix('.exe')
    return name if name in CHECKERS else None


def is_archive_command_safe(seg):
    """Judge a segment that runs an archive tool. Anything ahead of the command
    name, such as a TAR_OPTIONS= assignment that injects options unseen, goes to
    a prompt, as does a `$` expansion, whose value the checkers can't see."""
    tokens = shell_tokenize(seg)
    if not tokens or '=' in tokens[0] or '$' in seg:
        return False
    tool = tool_name(os.path.basename(tokens[0].replace('\\', '/')))
    if not tool:
        return False
    return CHECKERS[tool](tokens[1:])


# --------------------------------------------------------------- unzip --------
# Modes that list, test, or print to stdout, leaving the disk untouched.
_UNZIP_READ_MODES = set('ltvzpc')
_UNZIP_EXTRACT_FLAGS = set('qonjfuaCLDbh')


def _unzip_ok(args):
    """Approve unzip's read modes anywhere, and extraction into a folder cp may
    write to. A trusted destination dir (~/Downloads) takes extraction only with
    -n, because the command doesn't show which files an archive would replace."""
    if args and args[0].startswith('-Z'):
        return True  # zipinfo mode only describes the archive
    flags, dirs, archive = set(), [], None
    tokens = iter(args)
    for token in tokens:
        if not token.startswith('-'):
            archive = archive or token
        elif archive and not token.startswith('-d'):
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
    never_overwrites = 'n' in flags and not flags & set('ofu')
    return all(d and (_dest_allowed(d) or (never_overwrites and is_path_within_trusted_destination(d)))
               for d in dirs or ['.'])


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
    """Return (modes, {long option: [values]}, member paths), or None for an
    unknown option. A long flag appears in the dict with no values. Each member
    is joined to the -C directory in effect where it appears."""
    modes, values, members = set(), {}, []
    tokens = iter(args)

    def add_short(char):
        if char == 'O':
            values['--to-stdout'] = []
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
            elif token in _TAR_LONG_FLAGS:
                values[token] = []
            else:
                return None
        elif token.startswith('-') and token != '-':
            for i, char in enumerate(token[1:], start=1):
                if char in _TAR_SHORT_VALUES:
                    add_value(_TAR_SHORT_VALUES[char], token[i + 1:] or next(tokens, ''))
                    break
                if not add_short(char):
                    return None
        else:
            base = values.get('--directory', [''])[-1]
            members.append(os.path.join(base, os.path.expanduser(token)))
    return modes, values, members


def _tar_ok(args):
    """Approve listing anywhere, extraction into a folder cp may write to, and
    creation of an archive at such a path."""
    parsed = _parse_tar(args)
    if parsed is None:
        return False
    modes, values, members = parsed
    archives = values.get('--file', [])
    dirs = values.get('--directory', [])
    # Repeated -C values chain relative to each other, so only one is judged.
    if len(modes) != 1 or len(archives) > 1 or len(dirs) > 1:
        return False
    # GNU tar reads `host:path`, a drive letter included, as an archive on another machine.
    if '--force-local' not in values and any(':' in a for a in archives):
        return False
    mode = modes.pop()
    if mode == 'list':
        return True
    if mode == 'extract':
        return _dest_allowed(dirs[0] if dirs else '.')
    return (all(a == '-' or _dest_allowed(a) for a in archives)
            and all(_source_allowed(m) for m in members))


def unpacks_into_current_folder(words):
    """True when `words` is a tar call that unpacks to disk and names no folder."""
    if tool_name(os.path.basename(words[0].replace('\\', '/'))) != 'tar':
        return False
    parsed = _parse_tar(words[1:])
    if parsed is None:
        return False
    modes, values, _ = parsed
    return modes == {'extract'} and not {'--directory', '--to-stdout'} & values.keys()


# ----------------------------------------------------------------- zip --------
_ZIP_FLAGS = set('rqvjyXD0123456789')


def _zip_ok(args):
    """Approve creating or updating an archive at a path cp may write to. -m
    (delete the originals), -d (delete entries), and -T/-TT (run a command) fall
    outside the allowed flags."""
    paths, in_patterns = [], False
    for token in args:
        if token == '@':
            return False  # ends a pattern list, so what follows reads as input again
        if token in ('-x', '-i') and paths:
            in_patterns = True
        elif token.startswith('-') and token != '-':
            if not set(token[1:]) <= _ZIP_FLAGS:
                return False
            in_patterns = False
        elif not in_patterns:
            paths.append(token)
    if not paths:
        return False
    archive, *inputs = paths
    return (archive == '-' or _dest_allowed(archive)) and all(_source_allowed(p) for p in inputs)


# ------------------------------------------------------ python -m zipfile ------
def zipfile_args_ok(args):
    """Approve the arguments of `python -m zipfile`: -l (list) and -t (test)
    anywhere, -e (extract) into a folder cp may write to, and -c (create) when
    cp may write the archive and copy each source.

    -e overwrites files in its folder, so a trusted destination dir prompts.
    Python's extraction drops drive letters, leading separators, and `..` from
    entry names, so no entry lands outside that folder. Long and attached
    option spellings and --metadata-encoding prompt. So does a path holding `%`
    or starting with `~` once bash has read it: zipfile takes it literally,
    while the path checks may expand it."""
    if len(args) < 2:
        return False
    option, *paths = args
    if any(not p or p.startswith(('-', '~')) or '%' in p for p in paths):
        return False
    if option in ('-l', '-t'):
        return len(paths) == 1
    if option == '-e':
        return len(paths) == 2 and _dest_allowed(paths[1])
    if option == '-c':
        return _dest_allowed(paths[0]) and all(_source_allowed(p) for p in paths[1:])
    return False


CHECKERS = {'unzip': _unzip_ok, 'tar': _tar_ok, 'zip': _zip_ok}
