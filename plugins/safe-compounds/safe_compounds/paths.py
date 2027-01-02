"""Cross-platform path reasoning for "is this path inside an allowed area?".

On Windows/MSYS, os.getcwd() yields /c/Users/... while commands may use
C:/Users/... - every comparison here normalizes both forms to a canonical
lowercase forward-slash Windows path so the two compare equal.
"""
import fnmatch
import itertools
import contextlib
import glob
import json
import os
import posixpath
import re
import shutil
import tempfile

from . import session_mgr
from .log import log_debug


def convert_msys_path_to_windows(path):
    """Convert an MSYS /c/... path to Windows C:/... form, and on Windows a
    /tmp path to the user temp folder (no-op otherwise)."""
    match = re.match(r'^/([a-zA-Z])(/.*)?$', path)
    if match:
        drive = match.group(1).upper()
        # A bare /c is the drive's root; `C:` alone is its current folder.
        rest = match.group(2) or '/'
        return f'{drive}:{rest}'
    return _convert_msys_tmp(path)


def _convert_msys_tmp(path):
    """On Windows, Git Bash mounts /tmp on the user temp folder, %TMP% or else
    %TEMP%. A path whose `..` leaves /tmp is left alone, since bash resolves
    /tmp/.. to its own root, not to the folder above user temp."""
    match = re.match(r'^/tmp(/.*)?$', path)
    temp = os.environ.get('TMP') or os.environ.get('TEMP')
    if os.name != 'nt' or not match or not temp or posixpath.normpath('.' + (match[1] or '')).startswith('..'):
        return path
    # realpath spells out an 8.3 short name (RUSSEL~1) the variable may hold.
    return os.path.realpath(temp).replace('\\', '/').rstrip('/') + (match[1] or '')


def normalize_path_cross_platform(path):
    """Return a canonical lowercase forward-slash path for comparison."""
    path = convert_msys_path_to_windows(os.path.expanduser(path).replace('\\', '/'))
    path = re.sub(r'(?<!:)/+', '/', path)
    return path.lower().rstrip('/')


def _canonical(path):
    """Full normalization including .. resolution, for prefix comparison."""
    return os.path.normpath(normalize_path_cross_platform(path)).lower().replace('\\', '/')


def _abs_against_cwd(path):
    """Expand ~, then make relative paths absolute against CLAUDE_CWD."""
    path = _convert_msys_tmp(os.path.expanduser(path))
    # From Python 3.13, isabs is False on Windows for a path that starts at a bare slash.
    if not os.path.isabs(path) and not path.startswith('/'):
        cwd = os.environ.get('CLAUDE_CWD', os.getcwd())
        path = os.path.join(cwd, path)
    return path


def resolve_against_cwd(path):
    """Public wrapper around _abs_against_cwd, for callers outside this module
    that need to show a resolved path in a message (e.g. a block reason)."""
    return _abs_against_cwd(path)


def from_folder(path, folder):
    """`path` as a program running in `folder` reads it: a relative path starts
    at `folder`, and a rooted one stays as written. `~` gets no special reading,
    so the caller expands it first."""
    if path.startswith(('/', '\\')):
        return path
    return os.path.join(folder, path)


# The most folders a wildcard may match before a check stops reading them.
MAX_MATCHES = 200


def is_link(path):
    """True if the last name in `path` is itself a symlink or a junction."""
    try:
        os.readlink(_on_disk(path))
        return True
    except (OSError, ValueError):
        return False


def _brace_groups_as_star(text):
    while (flat := re.sub(r'\{[^{}]*\}', '*', text)) != text:  # innermost first, for nesting
        text = flat
    return text


def _named_on_disk(path):
    """The paths `path` names, in both readings of a `..` that final_places
    describes, or None when that can't be told (_named_in_reading)."""
    path = _on_disk(path).replace(os.sep, '/')
    named = []
    for reading in [os.path.normpath(path)] + [path] * ('..' in path.split('/')):
        found = _named_in_reading(reading)
        if found is None:
            return None
        named += found
    return named


def _named_in_reading(path):
    """The paths a rooted `path` names: itself, and one for each match on disk of
    a wildcard or brace group in it. For the last name only matches that are
    links count, since any other sits in the folder already named. A `..` goes
    up from where the folder before it really is. None when a wildcard matches
    too much to read, or a brace group spans folders ahead of a `..`."""
    drive, rest = os.path.splitdrive(path)
    names = [name for name in rest.replace(os.sep, '/').split('/') if name not in ('', '.')]
    named = [drive + os.sep]
    for position, name in enumerate(names, 1):
        if name == '..':
            named = [os.path.dirname(os.path.realpath(folder)) for folder in named]
            continue
        pattern, matches = _brace_groups_as_star(name), []
        if '..' in names and '{' in pattern:
            return None
        if glob.has_magic(pattern):
            matches = [os.path.join(folder, match) for folder in named
                       for match in glob.glob(pattern, root_dir=folder, include_hidden=True)]
            matches = list(filter(is_link if position == len(names) else os.path.isdir, matches))
        named = [os.path.join(folder, name) for folder in named] + matches
        if len(named) > MAX_MATCHES:
            return None
    return named


def final_places(path, *, keep_last=False):
    """Where on disk `path` ends up, as the system resolves it: absolute paths
    with every link followed. Every check that decides by place asks this.

    There is usually one. A `..` after a link gives two, since programs differ:
    on Windows a relative or /c/... path given to a Git Bash program goes up
    from the link's target, while a C:/... path, git and Python go up from the
    folder holding the link. A wildcard adds the places its matches reach. A
    check that approves needs every place to pass, and one that refuses needs
    only one to match.

    With keep_last the last name stays unresolved, for a command that acts on a
    link itself, as rm does. A trailing slash follows it all the same.
    Empty when the place can't be told. On Windows a Git Bash root such as /usr,
    which this process can't map, comes back as written."""
    path = _on_disk(path).replace(os.sep, '/')
    if os.name == 'nt' and path.startswith('/'):
        return [] if '..' in path.split('/') else [posixpath.normpath(path)]
    places = {}
    try:
        for named in _named_on_disk(path) or ():
            if keep_last and not path.endswith(('/', '/.')):
                place = os.path.join(os.path.realpath(os.path.dirname(named)), os.path.basename(named))
            else:
                place = os.path.realpath(named)
            places[os.path.normcase(place)] = place
    except (OSError, ValueError):
        return []
    return list(places.values())


def links_named(path):
    """The links `path` names, those a wildcard in it matches included, or None
    when that can't be told."""
    named = _named_on_disk(path)
    return None if named is None else list(filter(is_link, named))


def one_place(path, *, keep_last=False):
    """The one place `path` ends up (final_places), or None when it could be
    several, or can't be told or mapped."""
    places = final_places(path, keep_last=keep_last)
    if len(places) != 1 or os.name == 'nt' and places[0].startswith('/'):
        return None
    return places[0]


def _inside(place, folder):
    """True if `place` is `folder` or sits in it, both from final_places. Case
    never counts, since macOS ignores it and gives a path back as spelled."""
    place, folder = (name.replace('\\', '/').rstrip('/').lower() for name in (place, folder))
    return place == folder or place.startswith(folder + '/')


def path_under(path, *folders, keep_last=False):
    """True if every place `path` ends up (final_places, which says what
    keep_last does) is one of `folders` or sits in one."""
    places = final_places(path, keep_last=keep_last)
    bases = [base for folder in folders for base in final_places(folder)]
    return bool(places) and all(any(_inside(place, base) for base in bases) for place in places)


def could_hold(folder, path):
    """True if `folder` could be `path` or a folder above it, `folder` read as
    the entry itself when it is a link: for a check that refuses to delete it.
    Each step on the way to `path` counts, since deleting a link there cuts it off."""
    places, step = final_places(path), os.path.normpath(_on_disk(path))
    while step != os.path.dirname(step):
        places += final_places(step, keep_last=True)
        step = os.path.dirname(step)
    return any(_inside(place, base) for base in final_places(folder, keep_last=True) for place in places)


def is_in_git_repo(path):
    """True if `path` or any ancestor contains a .git directory."""
    try:
        path = os.path.normpath(path)
        while path:
            if os.path.isdir(os.path.join(path, '.git')):
                return True
            parent = os.path.dirname(path)
            if parent == path:
                break
            path = parent
        return False
    except Exception:
        return False


def on_another_computer():
    """True when the command being judged runs on another computer over ssh
    (ssh_hosts.py lists the proofs that then fail)."""
    return os.environ.get('SAFE_COMPOUNDS_REMOTE') == '1'


def over_ssh():
    """True when the command being judged arrives over ssh: it runs on another
    computer, or another computer asked this one about it (answer.py). ssh's
    shell can have a shorter PATH than a session's, so a program may have to be
    named by its full path."""
    return on_another_computer() or os.environ.get('SAFE_COMPOUNDS_OVER_SSH') == '1'


def is_path_within_cwd(path, keep_last=False):
    """True if `path` is within (or equal to) CLAUDE_CWD. Nothing is when that
    folder is too broad to grant anything (is_broad_folder)."""
    cwd = os.environ.get('CLAUDE_CWD', os.getcwd())
    if any(map(is_broad_folder, final_places(cwd))):
        return False
    return path_under(path, cwd, keep_last=keep_last)


def first_name_under_home(path):
    """The name directly under the home folder that `path` is or sits in
    (`sc-tmp` for ~/sc-tmp/a.py), lowercased; None for a path outside home."""
    home = _canonical(os.path.expanduser('~')).rstrip('/') + '/'
    canonical = _canonical(_abs_against_cwd(path))
    return canonical[len(home):].split('/')[0] if canonical.startswith(home) else None


def stray_root_entry(path):
    """The new file or folder that writing `path` would put directly in the
    user's home folder or a drive root, whether that is `path` itself or a
    parent folder of it, or None.

    A new entry there is almost never deliberate - it is what scratch work
    looks like when it picks no approved folder, or its intended directory was
    dropped or mangled. Dot names are exempt because they are the normal way
    to configure a tool. Trusted destination dirs and settings.json
    allowed-edit paths are exempt too."""
    try:
        entry = local_script_path(os.path.expanduser(path))
        if not entry or is_path_within_trusted_destination(path) or is_path_within_allowed_edits(path):
            return None
        entry = os.path.normpath(entry)
        home = _canonical(os.path.expanduser('~')).rstrip('/')
        while os.path.dirname(entry) != entry:
            canonical = _canonical(entry)
            parent = os.path.dirname(canonical).rstrip('/')
            if parent == home or re.fullmatch(r'([a-z]:)?', parent):
                new = not os.path.basename(canonical).startswith('.') and not file_exists(entry)
                return entry if new else None
            entry = os.path.dirname(entry)
        return None
    except Exception:
        return None


def stray_root_reason(entry):
    temp = tempfile.gettempdir().replace('\\', '/')
    return (
        f'BLOCKED: This would create "{os.path.basename(entry)}" directly in your home folder or a drive root. '
        f'Put scratch work in .tmp/ in your working repo, or in a folder under {temp}/ (spelled in full), such as the session scratchpad; '
        'otherwise put it inside a git repo. '
        'If the user named this exact path, tell them it needs to go somewhere else or that they should create it themselves.'
    )


# Credential/token stores under home that must never be treated as a safe
# cp/mv/ln/link source, even though they live under an otherwise-trusted base
# (home itself, or Documents for the PowerShell profile).
SENSITIVE_READ_DIRS = [
    '.ssh', '.aws', '.azure', '.gnupg', '.docker', '.kube',
    '.netrc', '.git-credentials', '.npmrc',
    '.claude/ms-graph', '.claude/.credentials.json', '.config/gh', '.config/gcloud',
    'Documents/PowerShell', 'Documents/WindowsPowerShell',
]


def overlaps_sensitive_read_path(path, keep_last=False):
    """True if `path` could take in a SENSITIVE_READ_DIRS entry when read as a
    copy or archive source: it is one, sits inside one, or is a folder above
    one (`~`, `cp -r ~/Documents`), with a glob matching any name it could
    (`~/.ss*`, `~/.{ssh,aws}`). Compared folder by folder, so a glob that might
    match counts; a brace group is read as `*`, and one holding a `~` or `/`
    could name any folder. Both the path and the entry count as written and as
    where they end up, so a link into or out of a store is caught.
    final_places says what keep_last does."""
    if re.search(r'\{[^}]*[~/]', path):
        return True
    path = _brace_groups_as_star(path)
    places = final_places(path, keep_last=keep_last)
    if not places:
        return True
    spelled = [_canonical(place).split('/') for place in (_abs_against_cwd(path), *places)]
    for rel in SENSITIVE_READ_DIRS:
        store = os.path.join(os.path.expanduser('~'), *rel.split('/'))
        # Resolving is the slow part, and a store that is missing leads nowhere.
        for target in (store, *(final_places(store) if os.path.lexists(store) else ())):
            if any(all(map(fnmatch.fnmatchcase, _canonical(target).split('/'), parts)) for parts in spelled):
                return True
    return False


def is_safe_read_location(path):
    """True if `path` is under the user's home, Downloads, Desktop, Documents,
    or a system/session temp dir - locations safe to read from as a copy
    source. These are read-only checks: the destination-containment check
    (_dest_allowed) is what keeps the write side safe, so this only needs to
    keep sensitive files (SSH keys, credentials, tokens) out of the source
    set, not lock the source down to "inside the repo". Excludes known
    credential/token stores (SENSITIVE_READ_DIRS) even when they fall under
    one of those otherwise-trusted bases."""
    try:
        if overlaps_sensitive_read_path(path):
            return False
        home = os.path.expanduser('~')
        bases = [os.path.join(home, sub) if sub else home for sub in ('downloads', 'desktop', 'documents', '')]
        bases += [tempfile.gettempdir(), '/tmp']
        return path_under(path, *bases)
    except Exception:
        return False


def is_path_within_claude_plugins(path, keep_last=False):
    """True if `path` is within ~/.claude/plugins/ (trusted plugin content)."""
    return path_under(path, os.path.expanduser('~/.claude/plugins'), keep_last=keep_last)


# Shared with enforce.py's Bash-side detect_plugin_cache_reference() and
# writes.py's Write/Edit block: a path under the installed plugin cache
# (~/.claude/plugins/cache/...) hits Claude Code's own "sensitive file"
# confirmation no matter what this hook decides, for any tool. Matched as a
# raw substring/regex (not home-anchored) since callers pass whole command
# strings, not just isolated paths.
PLUGIN_CACHE_PATTERN = re.compile(r'\.claude[/\\]plugins[/\\]cache[/\\]', re.IGNORECASE)

# A file the harness saved: an oversized tool result
# (~/.claude/projects/<project>/<session>/tool-results/) or a chat attachment
# (~/.claude/uploads/). Shared by enforce.detect_tool_results_reference() and
# writes.py's Write/Edit block.
SAVED_FILE_PATTERN = re.compile(
    r'\.claude[/\\]projects[/\\][^/\\\s"\']+[/\\][^/\\\s"\']+[/\\]tool-results(?![\w-])'
    r'|(?<![\w.-])\.claude[/\\]uploads(?![\w.~-])', re.IGNORECASE)


# The name prefix of another account's Claude config folder, `.claude-<name>`.
ALT_CONFIG_DIR_PREFIX = '.claude-'


def is_claude_config_name(name):
    """True for the folder name `.claude` or `.claude-<anything>`."""
    return name == '.claude' or name.startswith(ALT_CONFIG_DIR_PREFIX)


def is_home_config_dir(path):
    """True if `path` is a full literal path to an existing Claude config folder
    directly in home, both as written and where it ends up, so a folder in a repo
    or a link that leads elsewhere fails. The name and place alone mark it as one
    of the user's own accounts."""
    folder = path.rstrip('/\\')
    name = re.split(r'[\\/]', folder)[-1]
    home = os.path.expanduser('~')
    if not (is_claude_config_name(name) and is_full_local_path(folder)
            and is_same_folder(folder, os.path.join(home, name)) and is_folder(folder)):
        return False
    homes, places = final_places(home), final_places(folder)
    return bool(places) and all(
        any(is_same_folder(place, os.path.join(base, name)) for base in homes) for place in places)


def _in_jobs_folder(place):
    """True if a folder named `.claude` or `.claude-<anything>` (`.claude-backup`
    is the config folder this machine's sessions use) is followed by `jobs`
    as consecutive path segments, anywhere.
    ~/.claude/jobs/<job-id>/tmp/... is the harness's own disposable scratch
    directory for background-agent jobs, the same Claude-owned role as the
    session `scratchpad` dir is_in_trusted_script_dir trusts, just for
    background jobs rather than the interactive session. Segment-matched
    rather than anchored to expanduser('~') so it still matches regardless of
    whose home directory the job lives under, mirroring the "anywhere" scope
    is_within_any_tmp_dir() already gives `.tmp`."""
    segs = _canonical(place).split('/')
    return any(is_claude_config_name(segs[i]) and segs[i + 1] == 'jobs' for i in range(len(segs) - 1))


def is_within_claude_jobs_dir(path):
    """True if `path` is in a Claude jobs folder (_in_jobs_folder), as written
    or where it ends up: for the block on writes there, since Claude Code
    confirms those itself."""
    return any(map(_in_jobs_folder, (_abs_against_cwd(path), *final_places(path))))


def is_within_alt_job_tmp_dir(path):
    """True if `.claude-<name>/jobs/<job-id>/tmp` appears as consecutive path
    segments, anywhere, both in `path` and in each place it ends up: the scratch
    folder of a background job running under an alternate config folder
    (`.claude-backup`). Background sessions are told to keep their temp files
    there, so writes to it are allowed.
    `~/.claude/jobs` itself stays blocked, since Claude Code confirms those
    paths natively."""
    def in_job_tmp(place):
        segs = _canonical(place).split('/')
        return any(segs[i].startswith(ALT_CONFIG_DIR_PREFIX) and segs[i + 1] == 'jobs' and segs[i + 3] == 'tmp'
                   for i in range(len(segs) - 3))

    return all(map(in_job_tmp, (_abs_against_cwd(path), *final_places(path))))


def _on_disk(path):
    """`path` as this process opens it, reading ~, relative, and MSYS /c/... forms the way the path checks do."""
    path = resolve_against_cwd(path)
    return convert_msys_path_to_windows(path) if os.name == 'nt' else path


def is_same_folder(target, folder):
    """True when the text of `target` names `folder`, in any spelling. Links are
    not followed, since an earlier command can repoint one. Case counts on a
    filesystem where os.path.normcase keeps it."""
    def spelled(path):
        return os.path.normcase(os.path.normpath(_on_disk(path)))

    return spelled(target) == spelled(folder)


def file_exists(path):
    return os.path.exists(_on_disk(path))


def is_folder(path):
    return os.path.isdir(_on_disk(path))


def is_own_config(path):
    """True if `path` ends up at this plugin's own config file, by exact name,
    directly in the `.claude` folder in the home folder. A link at that name is
    followed, so the file it leads to is the config. The config's path override
    (config.py) is not read."""
    return path_under(path, os.path.expanduser('~/.claude/safe-compounds-config.json'))


LOOSE_PROJECT_FILE_REMEDY = (
    'where Claude Code keeps its transcripts. Put the file in .tmp/ in the current directory instead. '
    'If it truly has to be there, create it from a Python script in .tmp/.'
)


def is_new_loose_project_file(path):
    """True for a file that doesn't exist yet, directly in a project folder
    (.claude/projects/<project>/<file>). Claude Code writes the transcripts at
    that level itself, so a new file there is a stray. Files in its subfolders
    (memory/, a session's workflow scripts) and existing files don't count.
    """
    segs = _canonical(_abs_against_cwd(path)).split('/')
    return len(segs) >= 4 and segs[-4:-2] == ['.claude', 'projects'] and not file_exists(path)


def mode_switch_block(path):
    """The reason to refuse a write of `path` when it is a session mode's switch file
    (~/.claude/<name>-mode, session-mgr's modes.switch), else None. Setting one by hand tells no open
    session the mode came on, and `modes.py on <name>` tells them all. None too where session-mgr isn't
    installed, since there is no command to name. Removing a switch stays unblocked: `modes.py off`
    rejects the name of a retired mode, so its file can only be removed by hand."""
    config = os.path.expanduser('~/.claude')
    folders = {_canonical(folder) for folder in (config, *final_places(config))}
    places = (_canonical(place).rpartition('/') for place in (_abs_against_cwd(path), *final_places(path)))
    found = next(filter(None, (re.fullmatch(r'([\w-]+)-mode', file_name)
                               for folder, _, file_name in places if folder in folders)), None)
    if not found:
        return None
    script = session_mgr.plugin_file('session-mgr', os.path.join('skills', 'modes', 'scripts', 'modes.py'))
    if not script:
        return None
    name = found[1]
    if on_another_computer():
        run = f'Run `modes.py on {name}` from the session-mgr plugin installed on the computer this command runs on'
    else:
        run = f'Run `python "{os.path.normpath(script).replace(os.sep, "/")}" on {name}`'
    return (f'BLOCKED: This sets the `{name}` session mode switch by hand, so open sessions are never told the '
            f'mode came on. {run}, with a 600000 ms timeout. For a mode the installed session-mgr doesn\'t define yet, run '
            f'`modes.py on {name}` from the checkout that adds it.')


def is_null_device(path):
    """True for /dev/null, as bash passes it to the program. It discards what it
    is given, so a check that judges an output file treats it as no output file,
    and calls this before joining the path to a folder."""
    return path == '/dev/null'


def is_within_any_tmp_dir(path):
    """True if `.tmp` appears as its own path segment, anywhere -- not just
    under the current repo's CWD. `.tmp/` is the user's universal scratch
    convention (every repo's throwaway output lives there, per CLAUDE.md), so
    a `.tmp` destination is disposable regardless of which repo it falls
    under. Mirrors the same "anywhere" scope is_output_redirection_safe()
    gives `.tmp/` for a redirection's write target. Every place `path` ends up
    counts (final_places)."""
    places = final_places(path)
    return bool(places) and all(map(_has_tmp_folder, places))


def _has_tmp_folder(place):
    return '.tmp' in _canonical(place).split('/')


# Built into the plugin: trusted destination dirs on every machine
# (is_path_within_trusted_destination says what may write there). Downloads is a personal-computer staging area (build
# outputs, exported PDFs, attachments) rather than org-specific data, so it's
# trusted by default -- unlike curl_domains/trusted_script_dirs, which really
# are consumer-specific and belong in safe-compounds-config.json instead.
TRUSTED_DESTINATION_DIRS = ['~/Downloads']


def is_path_within_trusted_destination(path, keep_last=False):
    """True if `path` is within TRUSTED_DESTINATION_DIRS (built in, e.g.
    ~/Downloads) or a `trusted_destination_dirs` entry from
    safe-compounds-config.json (machine-local extras) - dirs that cp/mv/ln/link/mkdir,
    `scp`, curl, `unzip -n`, `ffmpeg -n` and Write/Edit may write to
    even though they're outside the repo."""
    from .config import get_config
    bases = list(TRUSTED_DESTINATION_DIRS) + get_config().get('trusted_destination_dirs', [])
    return path_under(path, *bases, keep_last=keep_last)


def is_in_recoverable_delete_dir(path):
    """True if `path` sits in a `recoverable_delete_dirs` entry from
    safe-compounds-config.json: a folder whose deleted files can be brought
    back. Every place it ends up counts, a link read as the link itself
    (final_places with keep_last). Case counts where the filesystem counts it,
    and a path that lands in a `.git` folder never matches. A relative entry
    adds nothing, and on Windows neither does one with no drive, since it would
    name a different folder from one working directory to another. A value that
    is not a list adds nothing."""
    from .config import get_config
    places = final_places(path, keep_last=True)
    bases = get_config().get('recoverable_delete_dirs', [])
    if not places or not isinstance(bases, list):
        return False
    if any('.git' in re.split(r'[\\/]+', place.lower()) for place in places):
        return False
    for base in bases:
        base = os.path.expanduser(base)
        if os.name == 'nt':
            base = convert_msys_path_to_windows(base)
        if not os.path.isabs(base) or (os.name == 'nt' and not os.path.splitdrive(base)[0]):
            continue
        root = os.path.normcase(os.path.realpath(base)).rstrip(os.sep) + os.sep
        if all(os.path.normcase(place).startswith(root) for place in places):
            return True
    return False


# Paths declared by "git worktree add <path>" in the current compound command.
_pending_worktree_paths = set()

# The worktrees note_new_worktree records per session, for is_own_linked_worktree.
WORKTREES_FILE = os.path.expanduser('~/.claude/safe-compounds-worktrees.jsonl')


def _session_id():
    """The session making this call; its subagents' calls carry the same id."""
    from .prompts import current_call
    return current_call().get('session_id') or ''


def worktrees_file():
    return os.environ.get('SAFE_COMPOUNDS_WORKTREES', WORKTREES_FILE)


def is_under_claude_worktrees(path):
    """True if `path` is a `.claude/worktrees` folder or is below one."""
    normalized = '/' + path.replace('\\', '/').rstrip('/')
    return normalized.endswith('/.claude/worktrees') or '/.claude/worktrees/' in normalized + '/'


def reset_pending_worktree_paths():
    _pending_worktree_paths.clear()


_in_trial = False


@contextlib.contextmanager
def trial():
    """Judge commands that aren't about to run: no worktree they would make is
    recorded as this session's, and the call's own pending ones come back."""
    global _in_trial
    before = set(_pending_worktree_paths)
    _in_trial = True
    try:
        yield
    finally:
        _in_trial = False
        _pending_worktree_paths.clear()
        _pending_worktree_paths.update(before)


def note_new_worktree(path):
    """Note a worktree the current call makes at `path`: the rest of the command
    may write into it, and the session is recorded as its maker. A path that
    already exists gets no maker record, since it may be another session's."""
    _pending_worktree_paths.update(final_places(path))
    real = one_place(path, keep_last=True)
    session = _session_id()
    if _in_trial or not session or not real or os.path.lexists(real):
        return
    entry = {'session_id': session, 'path': os.path.normcase(real)}
    try:
        with open(worktrees_file(), 'a', encoding='utf-8') as f:
            f.write(json.dumps(entry) + '\n')
    except OSError as e:
        log_debug(f"Failed to record a new worktree: {e}")


def _session_made_worktree(folder):
    """True if the latest record for `folder` names this session."""
    from .prompts import read_lines
    target, maker = os.path.normcase(folder), None
    for entry in read_lines(worktrees_file()):
        if entry.get('path') == target:
            maker = entry.get('session_id')
    return bool(maker) and maker == _session_id()


def session_wrote_these_bytes(path):
    """True if `path` is a regular file, not a link, holding exactly what a
    Write call of this session's put there, so a delete can be undone by
    writing it again from the transcript. The session's transcript and its
    subagents' are read, and only a Write with a result there that isn't an
    error counts. A file on another computer never passes, since only this
    computer's copy can be read."""
    from .prompts import current_call
    if on_another_computer():
        return False
    transcript = current_call().get('transcript_path')
    place = one_place(path, keep_last=True)
    if not transcript or not place or os.path.islink(place) or not os.path.isfile(place):
        return False
    agents = os.path.join(glob.escape(os.path.splitext(transcript)[0]), 'subagents', 'agent-*.jsonl')
    return any(_transcript_wrote(source, os.path.normcase(place))
               for source in (transcript, *glob.glob(agents)))


def _transcript_wrote(transcript, place):
    """True if a successful Write in `transcript` put at `place`, a normcased
    path, the bytes it holds now. Only lines naming Write, or the id of a
    matching one, are parsed, since a transcript runs to many megabytes."""
    pending = set()
    try:
        size = os.path.getsize(place)
        with open(transcript, encoding='utf-8', errors='replace') as f:
            for line in f:
                if '"Write"' not in line and not any(use in line for use in pending):
                    continue
                try:
                    blocks = json.loads(line)['message']['content']
                except (ValueError, KeyError, TypeError):
                    continue
                for block in blocks if isinstance(blocks, list) else []:
                    if not isinstance(block, dict):
                        continue
                    if block.get('type') == 'tool_result' and block.get('tool_use_id') in pending:
                        if not block.get('is_error'):
                            return True
                    elif block.get('type') == 'tool_use' and block.get('name') == 'Write' and block.get('id'):
                        tool_input = block.get('input') or {}
                        named, content = tool_input.get('file_path'), tool_input.get('content')
                        if not isinstance(named, str) or not isinstance(content, str):
                            continue
                        data = content.encode('utf-8', 'replace')
                        real = one_place(named, keep_last=True)
                        # The size goes first, so a large file is never read for nothing.
                        if len(data) == size and real and os.path.normcase(real) == place:
                            with open(place, 'rb') as held:
                                if held.read() == data:
                                    pending.add(block['id'])
    except OSError:
        return False
    return False


def is_path_within_git_worktree(path, keep_last=False):
    """True if `path` is within a worktree declared in this compound command."""
    return path_under(path, *_pending_worktree_paths, keep_last=keep_last)


_ALLOWED_EDIT_RULES = None


def _load_allowed_edit_rules():
    """The Edit/Write allow rules across settings files, each as a (folder,
    rest) pair: the rule's leading names, then the ones from its first wildcard
    on. It grants what `rest` matches under `folder`, and everything in that,
    so with no `rest` it grants `folder`, a file or a folder, and all in it.
    This is Claude Code's own gitignore reading of a rule, so a rule naming one
    file grants that file alone.

    A rule grants nothing when it names no one place: a relative one, one with a
    single leading slash (relative to its settings file; `//` is absolute), and
    one holding `[` or `{`, which final_places would read as wildcards."""
    rules = set()
    cwd = os.environ.get('CLAUDE_CWD', os.getcwd())
    roots = [os.path.expanduser('~/.claude')]
    if cwd:
        roots.append(os.path.join(cwd, '.claude'))
    for root in roots:
        for name in ('settings.json', 'settings.local.json'):
            try:
                with open(os.path.join(root, name), encoding='utf-8') as f:
                    data = json.load(f)
                for rule in data.get('permissions', {}).get('allow', []):
                    m = re.match(r'^(?:Edit|Write)\((.+)\)', rule)
                    if not m:
                        continue
                    raw = m.group(1).strip('"\'')
                    if '[' in raw or '{' in raw:
                        continue
                    if raw.startswith('//'):
                        raw = raw[1:]
                    elif raw.startswith(('/', '\\')):
                        continue
                    parts = os.path.expanduser(raw).replace('\\', '/').split('/')
                    while parts and parts[-1] == '':
                        parts.pop()
                    wild = {'*', '?'}
                    # A pattern ending in a slash matches folders only, so it grants what's in them.
                    if raw.endswith('/') and parts and wild & set(parts[-1]):
                        parts += ['*', '**'] if parts[-1] == '**' else ['**']
                    # `folder/*` and `folder/**` grant the folder. After a wildcard they stay,
                    # since they set how deep a match has to be.
                    if len(parts) > 1 and parts[-1] in ('*', '**') and not wild & set(parts[-2]):
                        parts.pop()
                    fixed = list(itertools.takewhile(lambda p: not wild & set(p), parts))
                    folder = re.sub(r'/+', '/', '/'.join(fixed) + '/')
                    if re.match(r'/.|[A-Za-z]:/', folder):
                        rules.add((folder, tuple(parts[len(fixed):])))
            except Exception:
                pass
    return rules


def reset_allowed_edit_rules():
    global _ALLOWED_EDIT_RULES
    _ALLOWED_EDIT_RULES = None


def _rest_pattern(rest):
    """The regex for the names of a rule from its first wildcard on, matched
    against the start of a path below the rule's folder with a slash added. A
    `**` spans any number of folders, and at least one name when it ends the rule."""
    wildcards = {'*': '[^/]*', '?': '[^/]'}
    return ''.join(
        f"(?:[^/]+/){'+' if i == len(rest) - 1 else '*'}" if part == '**'
        else '[^/]+/' if part == '*'
        else ''.join(wildcards.get(c, re.escape(c)) for c in part) + '/'
        for i, part in enumerate(rest))


def _granted(place, folder, rest):
    """True if the rule read as (folder, rest) covers `place`, with `folder` one of its final_places."""
    if not _inside(place, folder):
        return False
    below = place.replace('\\', '/')[len(folder.replace('\\', '/').rstrip('/')) + 1:]
    return re.match(_rest_pattern(rest), below + '/', re.IGNORECASE) is not None


def is_path_within_allowed_edits(path, keep_last=False):
    """True if every place `path` ends up is covered by an Edit/Write allow rule."""
    global _ALLOWED_EDIT_RULES
    if _ALLOWED_EDIT_RULES is None:
        _ALLOWED_EDIT_RULES = _load_allowed_edit_rules()
    places = final_places(path, keep_last=keep_last)
    grants = [(base, rest) for folder, rest in _ALLOWED_EDIT_RULES for base in final_places(folder)]
    return bool(places) and all(any(_granted(place, *grant) for grant in grants) for place in places)


def local_script_path(filename):
    """Map a script path, as bash passes it to the program, to a local path,
    resolving a relative one against CWD. A `..` stays in it, since the place it
    leads to depends on the links before it (final_places).

    The caller expands variables and `~` with bash's rules first, so nothing is
    expanded here: a `$`, `%` or `~` left in the path is literal, as in bash.
    Returns None for a POSIX root such as /usr on Windows, a Git Bash mount this
    process can't map to the folder bash would use."""
    path = filename
    if os.name == 'nt':
        path = convert_msys_path_to_windows(path)
        if path.startswith(('/', '\\')):
            return None
    if not os.path.isabs(path):
        path = os.path.join(os.environ.get('CLAUDE_CWD', os.getcwd()), path)
    return path if '..' in re.split(r'[\\/]+', path) else os.path.normpath(path)


def is_script_missing(filename):
    """True only when `filename` names one local path with nothing at it.

    A glob or brace pattern leaves the path unknown.
    So does a path local_script_path can't map, and one the OS refuses to stat."""
    path = local_script_path(filename)
    if path is None or any(c in filename for c in '*?[{'):
        return False
    try:
        os.stat(path)
    except OSError as e:
        return isinstance(e, (FileNotFoundError, NotADirectoryError))
    return False


def read_script_file(filename):
    """Return a script file's text, or None when it can't be read or the name
    could reach more than one file (one_place)."""
    path = filename
    try:
        path = local_script_path(filename)
        path = path and one_place(path)
        if not path:
            return None
        with open(path, 'r', encoding='utf-8') as f:
            return f.read()
    except Exception as e:
        log_debug(f"read_script_file failed for {filename!r} -> {path!r}: {type(e).__name__}: {e}")
        return None


def names_scratch_file(path):
    """True for a path in a `.tmp` folder. `.tmp` has to be written in the path:
    a working directory under a `.tmp` folder would otherwise pass every file
    in it. The file has to end up in a `.tmp` folder too, so a link can't lead
    to a file elsewhere. A network share is refused before the disk is asked,
    since opening one can send the Windows sign-in to its server."""
    return (not is_network_path(path) and '.tmp' in os.path.normpath(path).split(os.sep)
            and is_within_any_tmp_dir(path))


def scratch_text(path):
    """The text of a `.tmp` file a command is to send to a server, or None for
    any other file, whose content could be anything on disk, a file on another
    computer included."""
    return read_script_file(path) if names_scratch_file(path) and not on_another_computer() else None


def system_temp_roots():
    """System temp: the OS temp dir, /tmp (on Windows the user temp folder,
    _convert_msys_tmp), and CLAUDE_CODE_TMPDIR when set."""
    return list(filter(None, (tempfile.gettempdir(), '/tmp', os.environ.get('CLAUDE_CODE_TMPDIR'))))


def claude_temp_dirs():
    """Claude Code's own area under system temp, which holds the session scratchpad.

    It is claude/ on every platform, and also claude-<uid>/ on macOS and Linux,
    under each of system_temp_roots."""
    names = ['claude']
    if hasattr(os, 'getuid'):
        names.append(f'claude-{os.getuid()}')
    return [f'{root}/{name}' for root in system_temp_roots() for name in names]


# ---------------------------------------------------- trusted locations -------
# A trusted location is a folder whose contents are scratch or already kept
# safe elsewhere, so a command may run, write, edit, or delete there:
# - a temp folder: any `.tmp` folder, the Claude jobs dir, and system temp
#   with Claude Code's scratchpad inside it, whose contents are throwaway;
# - any git work tree, outside its `.git` folder: whatever is worth keeping
#   there goes into git, so the rest of the tree is disposable.
# Checks that decide by where a path sits ask is_in_trusted_location, then add
# or remove places by their own rules (the working directory for writes, the
# repo-wide guards for rm), each stated where that check lives. The icacls
# permission change is the exception, judged by the home folder alone
# (program_forms._icacls_ok).

def is_in_temp_location(path, keep_last=False):
    """True if every place `path` ends up (final_places) is in a temp folder: a
    `.tmp` folder anywhere, the Claude jobs dir, or system temp, Claude Code's
    own scratchpad there included."""
    places = final_places(path, keep_last=keep_last)
    roots = [place for root in system_temp_roots() for place in final_places(root)]
    return bool(places) and all(_has_tmp_folder(place) or _in_jobs_folder(place) or any(_inside(place, root) for root in roots)
                                for place in places)


def _git_file_target(folder):
    """What follows `gitdir: ` in the `.git` file of `folder`, or None when
    `folder` has no readable `.git` file starting with `gitdir: `."""
    try:
        with open(os.path.join(folder, '.git'), encoding='utf-8', errors='replace') as f:
            text = f.read(65536)
    except OSError:
        return None
    return text.removeprefix('gitdir: ') if text.startswith('gitdir: ') else None


def _holds_repo_marker(folder):
    """True if `folder` holds what git itself makes for a work tree: a `.git`
    folder with a HEAD file, or a `.git` file naming its git dir (a linked
    worktree or submodule). An empty `.git` folder, which a plain mkdir can
    make, doesn't count."""
    dot_git = os.path.join(folder, '.git')
    if os.path.isdir(dot_git):
        return os.path.isfile(os.path.join(dot_git, 'HEAD'))
    return _git_file_target(folder) is not None


def is_dead_worktree_leftover(path):
    """True if `path` is a folder whose only entry is a `.git` file naming a
    linked worktree's git dir, in a repo that is there and no longer holds that
    git dir. Deleting such a folder loses nothing."""
    real = one_place(path, keep_last=True)
    # A link or junction to a leftover is another thing to delete than the folder.
    if not real or is_link(real):
        return False
    try:
        if os.listdir(real) != ['.git']:
            return False
    except OSError:
        return False
    target = (_git_file_target(real) or '').rstrip('\r\n')
    if not target or '\n' in target:
        return False
    # Looking up a network path would contact a server a file named.
    if is_network_path(target):
        return False
    git_dir = os.path.normpath(os.path.join(real, target))
    dot_git = os.path.dirname(os.path.dirname(git_dir))
    return (os.path.basename(os.path.dirname(git_dir)) == 'worktrees' and os.path.basename(dot_git) == '.git'
            and os.path.isfile(os.path.join(dot_git, 'HEAD')) and not os.path.lexists(git_dir))


def git_work_tree_top(path, keep_last=False):
    """The top folder of the git work tree `path` sits in, or None.

    The path is judged where it ends up (final_places, which says what keep_last
    does), and one that could end up in several places counts when they share
    one work tree.
    A folder holding a repo marker (_holds_repo_marker) is a work tree top, a
    linked worktree included.
    None when the path is in `.git`, or in a work tree whose top is too broad
    (is_broad_folder) or inside a trusted destination folder (~/Downloads and
    the config extras): Write/Edit and cp take a new file there, a `.git`
    marker included, so a marker there proves nothing.
    None too for a path bash would expand (a variable or glob), a POSIX root
    this process can't map, and a name Windows could open as another one (an
    8.3 short name such as GIT~1, or a trailing dot or space).
    Making a repo is a write: git's `new_repo` role (specs/git.json) lets
    `git init`, `clone` and `worktree add` make one only in the working
    directory or a trusted location, so a command can't turn another folder
    into a work tree. is_clone_in_place says where a `clone` differs."""
    if re.search(r'[$%*?\[{`]', path):
        return None
    tops = {_work_tree_top_of(place) for place in final_places(path, keep_last=keep_last)}
    return tops.pop() if len(tops) == 1 else None


def _work_tree_top_of(real):
    """git_work_tree_top for one place from final_places."""
    if os.name == 'nt' and real.startswith('/'):
        return None
    parts = [p.lower() for p in re.split(r'[\\/]+', real) if p]
    if any(p == '.git' or '~' in p or p.endswith(('.', ' ')) for p in parts[1:]):
        return None
    folder = real
    while not _holds_repo_marker(folder):
        if folder == os.path.dirname(folder):
            return None
        folder = os.path.dirname(folder)
    if is_broad_folder(folder) or is_path_within_trusted_destination(folder):
        return None
    return folder


def live_config_checkout():
    """The top folder of the git work tree that `~/.claude/settings.json` really
    sits in, links followed, or None when it sits in none. Whatever that work
    tree has checked out is the config every session here runs."""
    return git_work_tree_top(os.path.expanduser('~/.claude/settings.json'))


def is_broad_folder(folder):
    """True if `folder` is the home folder, a folder above it, or a drive root,
    so that sitting inside it says nothing about a path."""
    home = os.path.realpath(os.path.expanduser('~'))
    return path_under(home, folder) or bool(re.fullmatch(r'([a-z]:)?/?', _canonical(folder)))


_GITHUB_REPO = re.compile(r'(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)'
                          r'([A-Za-z0-9][A-Za-z0-9-]*)/([A-Za-z0-9._-]+?)(?:\.git)?/?')


def dev_checkout(source):
    """Where the GitHub repo at URL `source` gets checked out,
    `~/Dev/<owner>/<repo>`, or None when `source` names no GitHub repo."""
    match = _GITHUB_REPO.fullmatch(source)
    return f'~/Dev/{match[1]}/{match[2]}' if match and not match[2].endswith('.') else None


def is_dev_checkout(path, source):
    """True if `path` is the dev_checkout of `source`, names matched without
    case, as GitHub matches them. Links below `~/Dev` are followed, so a link
    leading elsewhere doesn't count. git clones only into a new or empty
    folder, so a clone there replaces nothing."""
    checkout, real = dev_checkout(source), one_place(path)
    if not checkout or not real:
        return False
    home_dev = os.path.realpath(os.path.expanduser('~/Dev'))
    return _canonical(real) == _canonical(os.path.join(home_dev, checkout.removeprefix('~/Dev/')))


def is_outside_dev_projects(path):
    """True if `path` is known to end up somewhere other than a project's own
    folder, `~/Dev/<owner>/<repo>`; False too when its one place can't be told."""
    real = one_place(path)
    if not real:
        return False
    home_dev = os.path.realpath(os.path.expanduser('~/Dev'))
    return _canonical(os.path.dirname(os.path.dirname(real))) != _canonical(home_dev)


def is_clone_in_place(path, source):
    """True if a repo may be made at `path` for where it sits: in the working
    directory, or, for a clone of a GitHub repo at URL `source` below `~/Dev`,
    in its own checkout folder alone (is_dev_checkout)."""
    if dev_checkout(source) and path_under(path, '~/Dev'):
        return is_dev_checkout(path, source)
    return is_path_within_cwd(path)


def is_in_git_work_tree(path, keep_last=False):
    """True if `path` sits in a git work tree, per git_work_tree_top."""
    return git_work_tree_top(path, keep_last) is not None


def is_own_linked_worktree(folder):
    """True if `folder` is the top of a linked worktree that is this session's:
    the one the working directory sits in, or one the session made
    (note_new_worktree). Its `.git` file names a git dir inside a `worktrees`
    folder, which a submodule's doesn't."""
    top = git_work_tree_top(folder)
    if not top or os.path.normcase(top) != os.path.normcase(folder):
        return False
    git_dir = (_git_file_target(top) or '').partition('\n')[0].strip()
    if os.path.basename(os.path.dirname(os.path.normpath(git_dir))) != 'worktrees':
        return False
    current = git_work_tree_top(os.environ.get('CLAUDE_CWD', os.getcwd()))
    return os.path.normcase(current or '') == os.path.normcase(top) or _session_made_worktree(top)


def is_in_trusted_location(path, keep_last=False):
    """True if `path` is in a temp folder or a git work tree."""
    return is_in_temp_location(path, keep_last) or is_in_git_work_tree(path, keep_last)


# Variables whose value in the hook's own process differs from the session
# shell's: Claude Code sets them per plugin, so here they name safe-compounds.
HOOK_ONLY_VARS = {'CLAUDE_PLUGIN_ROOT', 'CLAUDE_PLUGIN_DATA'}

# Each names the folder a program reads its user's config and modules from.
HOME_FOLDER_VARIABLES = frozenset({'HOME', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA'})

# Variables the current command assigns, so the hook can't know their value.
_assigned_vars = set()


def record_assigned_vars(segments):
    """Note every NAME= or NAME+= assignment, its name quoted or not, `for` /
    `select` loop variable, and name a builtin or redirection fills
    (evaluated.variables_set) in this command's segments. A bare `export NAME`
    leaves the value as it was, so it doesn't count."""
    from .evaluated import variables_set  # evaluated imports this module, through shell
    _assigned_vars.clear()
    for seg in segments:
        _assigned_vars.update(re.findall(r'(?:^|\s)([A-Za-z_]\w*)\+?=', re.sub(r"""['"\\]""", '', seg)))
        _assigned_vars.update(re.findall(r'(?:^|[\s(])(?:for|select)\s+([A-Za-z_]\w*)', seg))
    # Read in one pass after the above: variables_set asks unknown_variable as it reads.
    filled = {name for seg in segments for name, value in variables_set(seg)
              if value != f'${name}' and re.fullmatch(r'[A-Za-z_]\w*', name)}
    _assigned_vars.update(filled)


def assigned_vars():
    """The names the current command assigns, whose value this process doesn't hold."""
    return _assigned_vars


def unknown_variable(name):
    """True when this process's value of `name` may differ from the one the
    command reads: the command assigns it, only the hook holds it, or the
    command arrives over ssh, whose shell holds its own values. HOME and PWD
    are taken to match there, as the folder rules take another computer's disk
    to."""
    return (name in _assigned_vars or name in HOOK_ONLY_VARS
            or (over_ssh() and name not in ('HOME', 'PWD')))


def _expand_vars(path, from_config=False):
    """Expand environment variables, reading an unset HOME as the home folder
    (Windows often leaves HOME unset in the hook's own environment). A path
    from the command naming an unknown_variable is left unexpanded, and so is
    a leading ~ when the command assigns HOME. A `from_config` entry names this
    computer's folders, so it expands even for a command run elsewhere."""
    names = {a or b for a, b in re.findall(r'\$\{?([A-Za-z_]\w*)|%([^%]+)%', path)}
    unknown = names & (_assigned_vars | HOOK_ONLY_VARS) if from_config else any(map(unknown_variable, names))
    if unknown or (path.startswith('~') and 'HOME' in _assigned_vars):
        return '$' + path
    if 'HOME' not in os.environ:
        path = re.sub(r'\$\{HOME\}|\$HOME\b', lambda _: os.path.expanduser('~').replace('\\', '/'), path)
    return os.path.expandvars(path)


def is_in_trusted_script_dir(filename):
    """True if the script lives where it runs without a read of its contents:
    a trusted location (is_in_trusted_location: any temp folder or git work
    tree, tracked or not, downloads that land there included), ~/.claude or
    CLAUDE_CONFIG_DIR (installed plugins), the plugin cache of another
    account's config folder directly in home (a session that moved between
    accounts still names the cache it started on), or an absolute
    "trusted_script_dirs" config entry. A relative config entry adds nothing, since it would name a
    folder inside a repo, which is already trusted.

    A path written under a config folder with no `..` counts even where a link
    leads out of it (`~/.claude/skills` kept in a synced folder): a command that
    could make such a link could put the script there instead.

    A path still holding a variable after expansion is never trusted: the
    session's shell may hold a value the hook can't see, so the hook can't
    know which file it names."""
    from . import config
    expanded = _expand_vars(filename)
    if '$' in expanded or re.search(r'%[^%]+%', expanded):
        return False
    path = _abs_against_cwd(expanded)
    config_dirs = list(filter(None, (os.path.expanduser('~/.claude'), os.environ.get('CLAUDE_CONFIG_DIR'))))
    written = os.path.normpath(_on_disk(path))
    if path_under(path, *config_dirs) or '..' not in re.split(r'[\\/]+', path) and any(
            _inside(written, os.path.normpath(_on_disk(folder))) for folder in config_dirs):
        return True
    name = first_name_under_home(path)
    if name and name.startswith(ALT_CONFIG_DIR_PREFIX) and path_under(
            path, os.path.expanduser(f'~/{name}/plugins/cache')):
        return True
    if is_in_trusted_location(expanded):
        return True
    for entry in config.get_config().get('trusted_script_dirs', []):
        entry = _expand_vars(os.path.expanduser(entry), from_config=True)
        if (os.path.isabs(entry) or entry.startswith(('/', '\\'))) and path_under(path, entry):
            return True
    return False


# Folders where only an administrator can add or replace a program, so a file
# found there by its full path is the tool its name says it is. Every other
# folder - home, Downloads, .tmp/, a repo, a relative path - can be written by
# anything running as the user, so a file there could be named anything
# (is_trusted_location_program states the trust a trusted location gets all the same).
# Program Files is admin-only all the way down, apart from the rare installer
# that opens its own folder to users, which is an accepted gap. A folder at
# the drive root is left off even when its installer locked it, because any
# user can create a new folder there under a look-alike name. Git Bash's /usr
# and /mingw64 are admin-only for a system-wide Git install under Program
# Files; a per-user Git install is an accepted gap. C:/Windows counts only for programs directly in
# it, System32, SysWOW64, or Windows PowerShell's or OpenSSH's own folder, because some of
# its deeper folders (Temp, Tasks, spool) let ordinary users write. /usr/local
# and /opt are left out because Homebrew makes them user-owned.
ADMIN_ONLY_PROGRAM_TREES = re.compile(
    r'^(c:/program files( \(x86\))?|/usr/(bin|sbin|lib|libexec)|/bin|/sbin|/mingw64)/')
ADMIN_ONLY_PROGRAM_FOLDERS = {
    'c:/windows', 'c:/windows/system32', 'c:/windows/syswow64',
    'c:/windows/system32/windowspowershell/v1.0', 'c:/windows/system32/openssh',
}


# A program at the start of a segment: a forward-slash path of plain
# characters, with at least one folder, ending in a name with no extension or
# .exe. It is written bare, or whole inside one pair of quotes, where a folder
# name may also hold spaces.
TMP_PROGRAM = re.compile(
    r'''(?:(?P<quote>["'])(?P<quoted>(?:[\w.+@: -]*/)+[\w+@-]+(?:\.exe)?)(?P=quote)'''
    r'''|(?P<bare>(?:[\w.+@:-]*/)+[\w+@-]+(?:\.exe)?))(?=[ \t]|$)''')


def is_trusted_location_program(seg, folder=None):
    """True if a segment starts with a TMP_PROGRAM path into a trusted location
    (is_in_trusted_location). The match reads the segment's own text and takes
    only characters bash leaves as they are, so the path the hook judges is the
    one the shell runs. A program there is
    trusted, a downloaded one included; is_segment_trusted still judges a name
    with a checker or rule of its own by that. A `..` never qualifies, for the
    reason the is_full_local_path docstring gives. A relative path is read from
    `folder` when one is given."""
    match = TMP_PROGRAM.match(seg)
    if not match:
        return False
    program = match['quoted'] or match['bare']
    if '..' in program.split('/'):
        return False
    local = local_script_path(program if folder is None else from_folder(program, folder))
    return local is not None and is_in_trusted_location(local)


def is_network_path(path):
    r"""True for a path starting with two slashes or two backslashes, which names
    a network share on Windows and in Git Bash, or with Windows' `\??\` prefix,
    which can spell one."""
    return bool(re.match(r'^([/\\]{2}|[/\\]\?\?[/\\])', path))


def is_full_local_path(path):
    """True for a path spelled out from the root or a drive. A path built from a
    variable, a glob, or a brace names no folder until it runs, a quote left in
    the token means bash would read the path differently, and a `..` can lead to
    more than one place (final_places), so none of these qualifies. A network
    share (`is_network_path`) doesn't either."""
    return not (re.search(r'[$*?\[`{}"\']', path) or not re.match(r'^(/|[a-zA-Z]:[\\/])', path)
                or is_network_path(path) or '..' in re.split(r'[/\\]', path))


def is_one_trusted_folder(folder, is_trusted=is_in_trusted_location):
    """True when `folder`, an environment value as the program receives it,
    names one folder and `is_trusted` passes it (by default, it sits in a
    trusted location). A `$`, `%` or leading `~` is literal to the program
    while the location check expands it, and a second `:` (beyond a drive
    letter's) or a `;`, node's separator on Windows, can name another folder,
    so each fails. So does any `..` part, which no such value needs."""
    if (re.search(r'[$%;]|^~', folder) or ':' in re.sub(r'^[A-Za-z]:(?=[\\/])', '', folder)
            or '..' in re.split(r'[/\\]', folder)):
        return False
    return is_trusted(folder)


# Variables that only add a place an interpreter looks for modules.
MODULE_PATH_VARIABLES = ('NODE_PATH', 'PERL5LIB')


def is_module_folder(folder):
    """True when `folder`, a MODULE_PATH_VARIABLES value, names one folder whose
    scripts run without a read of their contents (is_in_trusted_script_dir). So a
    folder that passes adds no code that couldn't already run unread."""
    return is_one_trusted_folder(folder, is_in_trusted_script_dir)


# Where python.org's install manager puts python on Windows, under the home
# folder. Over ssh a python here is judged as `python` even off PATH
# (approve._is_path_program), so a file planted here under that name,
# on any system, runs unasked. A task whose program is a python here, or in a
# version folder beside it (is_per_user_python_install), is started unasked too.
PER_USER_PYTHON_FOLDER = 'AppData/Local/Python/bin'


def is_per_user_python_folder(folder):
    """True when `folder`, a full path with no `..`, is PER_USER_PYTHON_FOLDER."""
    own = os.path.join(os.path.expanduser('~'), PER_USER_PYTHON_FOLDER)
    return os.path.normcase(os.path.normpath(folder)) == os.path.normcase(os.path.normpath(own))


def is_per_user_python_install(folder):
    """True when `folder` is `pythoncore-<version>` beside PER_USER_PYTHON_FOLDER,
    where the install manager puts each version. A task names its python there."""
    parent, name = os.path.split(os.path.normpath(folder))
    return name.startswith('pythoncore-') and is_per_user_python_folder(
        os.path.join(parent, os.path.basename(PER_USER_PYTHON_FOLDER)))


def is_on_inherited_path(folder):
    """True when `folder` is one the hook's own PATH, which it takes from the
    session, already names in full. Letter case counts wherever the filesystem
    counts it, so a look-alike folder doesn't pass."""
    local = local_script_path(folder)
    own = os.environ.get('PATH', '').split(os.pathsep)
    return local is not None and os.path.normcase(os.path.normpath(local)) in {
        os.path.normcase(os.path.normpath(entry)) for entry in own if os.path.isabs(entry)}


def is_file_name_runs(name, local):
    """True when the bare `name`, looked up on PATH, runs the file `local`. A file
    found in the working directory, which Windows searches first and bash
    doesn't, never counts."""
    try:
        found = shutil.which(name, path=os.environ.get('PATH', ''))
        return (found is not None and is_on_inherited_path(os.path.dirname(found) or '.')
                and os.path.samefile(found, local))
    except OSError:
        return False


def is_admin_or_inherited_folder(folder):
    """True for a folder a PATH may name without adding anywhere new to find a
    program: an admin-only folder (is_admin_only_program), or a full path with
    no `~` or `%` that the session's PATH already names."""
    if is_admin_only_program(folder.rstrip('/') + '/x'):
        return True
    return not re.search(r'[~%]', folder) and is_full_local_path(folder) and is_on_inherited_path(folder)


def is_admin_only_program(path):
    """True if a program path spelled out in full (is_full_local_path) sits
    where only an administrator can put it."""
    if not is_full_local_path(path):
        return False
    canonical = _canonical(path)
    return bool(ADMIN_ONLY_PROGRAM_TREES.match(canonical)
                or os.path.dirname(canonical) in ADMIN_ONLY_PROGRAM_FOLDERS)
