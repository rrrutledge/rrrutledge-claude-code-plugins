"""Cross-platform path reasoning for "is this path inside an allowed area?".

On Windows/MSYS, os.getcwd() yields /c/Users/... while commands may use
C:/Users/... - every comparison here normalizes both forms to a canonical
lowercase forward-slash Windows path so the two compare equal.
"""
import fnmatch
import itertools
import contextlib
import json
import os
import re
import tempfile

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
    %TEMP%. A path with `..` is left alone, since bash resolves /tmp/.. to its
    own root, not to the folder above user temp."""
    match = re.match(r'^/tmp(/.*)?$', path)
    temp = os.environ.get('TMP') or os.environ.get('TEMP')
    if os.name != 'nt' or not match or not temp or '..' in path.split('/'):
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
    if not os.path.isabs(path) and not re.match(r'^/[a-zA-Z]/', path):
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


def climbs_out_of_link(path):
    """True if a `..` in `path` reaches a different folder on disk than the
    text says, because the folder before it is a link.

    The system follows the link before the `..`, while some programs drop
    `link/..` as text first. On Windows a relative or /c/... path given to a Git
    Bash program does the former, and a C:/... path or a native program such as
    git the latter. So no one place can be named for such a path, and every
    check that approves by place refuses it. A folder merely spelled through a
    link, the working directory included, doesn't count while the `..` stays
    inside it. Neither does a link to a file, which no `..` can follow. A
    wildcard or brace group before the `..` could name a link, so it counts."""
    if '..' not in re.split(r'[\\/]+', path):
        return False
    if path.startswith('/tmp/'):
        path = _convert_msys_tmp('/tmp') + path[4:]  # it leaves a path with `..` alone
    drive, rest = os.path.splitdrive(_on_disk(path))
    place, wildcard = drive + os.sep, False
    for name in re.split(r'[\\/]+' if os.name == 'nt' else '/+', rest):
        if name in ('', '.'):
            continue
        if name != '..':
            place = os.path.join(place, name)
            wildcard = wildcard or (re.search(r'[*?\[{]', name) and not os.path.exists(place))
            continue
        if wildcard:
            return True
        above = os.path.dirname(place)
        real_above = os.path.dirname(os.path.realpath(place))
        if os.path.isdir(place) and os.path.normcase(os.path.realpath(above)) != os.path.normcase(real_above):
            return True
        place = above
    return False


def path_under(path, base, *, resolve_cwd=True):
    """True if `path` equals or is nested within `base` directory. False for a
    path that climbs_out_of_link."""
    try:
        if climbs_out_of_link(path):
            return False
        if resolve_cwd:
            path = _abs_against_cwd(path)
        path_norm = _canonical(path)
        base_norm = _canonical(base)
        if path_norm == base_norm:
            return True
        prefix = base_norm if base_norm.endswith('/') else base_norm + '/'
        return path_norm.startswith(prefix)
    except Exception:
        return False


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


def is_path_within_cwd(path):
    """True if `path` is within (or equal to) CLAUDE_CWD."""
    cwd = os.environ.get('CLAUDE_CWD', os.getcwd())
    return path_under(path, cwd)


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


def overlaps_sensitive_read_path(path):
    """True if `path` could take in a SENSITIVE_READ_DIRS entry when read as a
    copy or archive source: it is one, sits inside one, or is a folder above
    one (`~`, `cp -r ~/Documents`), with a glob matching any name it could
    (`~/.ss*`, `~/.{ssh,aws}`). Compared folder by folder, so a glob that might
    match counts; a brace group is read as `*`, and one holding a `~` or `/`
    could name any folder. A path that climbs_out_of_link could reach one too."""
    if re.search(r'\{[^}]*[~/]', path) or climbs_out_of_link(path):
        return True
    while (flat := re.sub(r'\{[^{}]*\}', '*', path)) != path:  # innermost first, for nesting
        path = flat
    parts = _canonical(_abs_against_cwd(path)).split('/')
    home = os.path.expanduser('~')
    for rel in SENSITIVE_READ_DIRS:
        target = _canonical(os.path.join(home, *rel.split('/'))).split('/')
        if all(fnmatch.fnmatchcase(name, pattern) for name, pattern in zip(target, parts)):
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
        for base in bases:
            if path_under(path, base, resolve_cwd=False) or path_under(_abs_against_cwd(path), base, resolve_cwd=False):
                return True
        return False
    except Exception:
        return False


def is_path_within_claude_plugins(path):
    """True if `path` is within ~/.claude/plugins/ (trusted plugin content)."""
    return path_under(path, os.path.expanduser('~/.claude/plugins'))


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


def is_within_claude_jobs_dir(path):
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
    segs = _canonical(_abs_against_cwd(path)).split('/')
    return any((segs[i] == '.claude' or segs[i].startswith(ALT_CONFIG_DIR_PREFIX)) and segs[i + 1] == 'jobs' for i in range(len(segs) - 1))


def is_within_alt_job_tmp_dir(path):
    """True if `.claude-<name>/jobs/<job-id>/tmp` appears as consecutive path
    segments, anywhere: the scratch folder of a background job running under an
    alternate config folder (`.claude-backup`). Background sessions are told to
    keep their temp files there, so writes to it are allowed.
    `~/.claude/jobs` itself stays blocked, since Claude Code confirms those
    paths natively."""
    segs = _canonical(_abs_against_cwd(path)).split('/')
    return any(segs[i].startswith(ALT_CONFIG_DIR_PREFIX) and segs[i + 1] == 'jobs' and segs[i + 3] == 'tmp'
               for i in range(len(segs) - 3))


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
    gives `.tmp/` for a redirection's write target."""
    return '.tmp' in _canonical(_abs_against_cwd(path)).split('/')


# Built into the plugin: dirs cp/mv/ln/link/mkdir may write to even though they're
# outside the repo. Downloads is a personal-computer staging area (build
# outputs, exported PDFs, attachments) rather than org-specific data, so it's
# trusted by default -- unlike curl_domains/trusted_script_dirs, which really
# are consumer-specific and belong in safe-compounds-config.json instead.
TRUSTED_DESTINATION_DIRS = ['~/Downloads']


def is_path_within_trusted_destination(path):
    """True if `path` is within TRUSTED_DESTINATION_DIRS (built in, e.g.
    ~/Downloads) or a `trusted_destination_dirs` entry from
    safe-compounds-config.json (machine-local extras) - dirs that cp/mv/ln/link/mkdir
    may write to even though they're outside the repo."""
    from .config import get_config
    bases = list(TRUSTED_DESTINATION_DIRS) + get_config().get('trusted_destination_dirs', [])
    for base in bases:
        base = os.path.expanduser(base)
        if path_under(path, base, resolve_cwd=False) or path_under(_abs_against_cwd(path), base, resolve_cwd=False):
            return True
    return False


def is_in_recoverable_delete_dir(path):
    """True if `path` sits in a `recoverable_delete_dirs` entry from
    safe-compounds-config.json: a folder whose deleted files can be brought
    back. The links in the path's folders are followed (real_path_keep_last),
    and a path holding `..` never matches, since collapsing `link/..` as text
    names a different folder than rm reaches. Case counts where the
    filesystem counts it, and a path that lands in a `.git` folder never
    matches. A relative entry adds nothing, and on Windows neither does one
    with no drive, since it would name a different folder from one working
    directory to another. A value that is not a list adds nothing."""
    from .config import get_config
    real = real_path_keep_last(path)
    bases = get_config().get('recoverable_delete_dirs', [])
    if not real or not isinstance(bases, list) or '..' in re.split(r'[\\/]+', path):
        return False
    if '.git' in (part.lower() for part in re.split(r'[\\/]+', real)):
        return False
    for base in bases:
        base = os.path.expanduser(base)
        if os.name == 'nt':
            base = convert_msys_path_to_windows(base)
        if not os.path.isabs(base) or (os.name == 'nt' and not os.path.splitdrive(base)[0]):
            continue
        root = os.path.normcase(os.path.realpath(base)).rstrip(os.sep) + os.sep
        if os.path.normcase(real).startswith(root):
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
    _pending_worktree_paths.add(_canonical(path))
    real = real_path_keep_last(path)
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


def is_path_within_git_worktree(path):
    """True if `path` is within a worktree declared in this compound command."""
    if climbs_out_of_link(path):
        return False
    try:
        path_norm = _canonical(path)
        for wt in _pending_worktree_paths:
            prefix = wt if wt.endswith('/') else wt + '/'
            if path_norm == wt or path_norm.startswith(prefix):
                return True
    except Exception:
        pass
    return False


_ALLOWED_EDIT_DIRS = None


def _load_allowed_edit_dirs():
    """Directories covered by Edit/Write allow rules across settings files."""
    dirs = set()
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
                    raw = os.path.expanduser(m.group(1).strip('"\''))
                    if '*' in raw or '?' in raw:
                        parts = raw.replace('\\', '/').split('/')
                        non_glob = list(itertools.takewhile(
                            lambda p: '*' not in p and '?' not in p, parts))
                        base = '/'.join(non_glob).rstrip('/')
                    else:
                        base = os.path.dirname(raw).rstrip('/')
                    if base:
                        dirs.add(normalize_path_cross_platform(base))
            except Exception:
                pass
    return dirs


def reset_allowed_edit_dirs():
    global _ALLOWED_EDIT_DIRS
    _ALLOWED_EDIT_DIRS = None


def is_path_within_allowed_edits(path):
    """True if `path` is within a dir already covered by an Edit/Write rule."""
    global _ALLOWED_EDIT_DIRS
    if _ALLOWED_EDIT_DIRS is None:
        _ALLOWED_EDIT_DIRS = _load_allowed_edit_dirs()
    for allowed in _ALLOWED_EDIT_DIRS:
        if path_under(path, allowed):
            log_debug(f"is_path_within_allowed_edits: {path!r} under {allowed!r}")
            return True
    return False


def local_script_path(filename):
    """Map a script path, as bash passes it to the program, to a normalized local
    path, resolving a relative one against CWD.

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
    return os.path.normpath(path)


def local_path_in_place(filename):
    """local_script_path, or None too for a path that climbs_out_of_link: for a
    caller that approves by where the mapped path sits or what it holds, since
    the mapping drops the `..`."""
    return None if climbs_out_of_link(filename) else local_script_path(filename)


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
    """Return a script file's text, or None when it can't be read."""
    path = filename
    try:
        path = local_path_in_place(filename)
        if path is None:
            return None
        with open(path, 'r', encoding='utf-8') as f:
            return f.read()
    except Exception as e:
        log_debug(f"read_script_file failed for {filename!r} -> {path!r}: {type(e).__name__}: {e}")
        return None


def names_scratch_file(path):
    """True for a path in a `.tmp` folder. `.tmp` has to be written in the path:
    a working directory under a `.tmp` folder would otherwise pass every file
    in it."""
    return '.tmp' in os.path.normpath(path).split(os.sep)


def scratch_text(path):
    """The text of a `.tmp` file a command is to send to a server, or None for
    any other file, whose content could be anything on disk."""
    return read_script_file(path) if names_scratch_file(path) else None


def system_temp_roots():
    """System temp: the OS temp dir, /tmp, and CLAUDE_CODE_TMPDIR when set.
    Each entry pairs the dir with whether to resolve it against the cwd: /tmp
    is already absolute (on Windows, comparisons read it as the user temp
    folder, _convert_msys_tmp)."""
    roots = [(tempfile.gettempdir(), True), ('/tmp', False)]
    if os.environ.get('CLAUDE_CODE_TMPDIR'):
        roots.append((os.environ['CLAUDE_CODE_TMPDIR'], True))
    return roots


def claude_temp_dirs():
    """Claude Code's own area under system temp, which holds the session scratchpad.

    It is claude/ on every platform, and also claude-<uid>/ on macOS and Linux,
    under each of system_temp_roots, paired the same way with whether to
    resolve it against the cwd."""
    names = ['claude']
    if hasattr(os, 'getuid'):
        names.append(f'claude-{os.getuid()}')
    return [(f'{root}/{name}', resolve_cwd) for root, resolve_cwd in system_temp_roots() for name in names]


def is_in_system_temp(path):
    """True if `path` is under system temp (system_temp_roots), Claude Code's
    own scratchpad there included."""
    return any(path_under(path, root, resolve_cwd=resolve_cwd) for root, resolve_cwd in system_temp_roots())


# ---------------------------------------------------- trusted locations -------
# A trusted location is a folder whose contents are scratch or already kept
# safe elsewhere, so a command may run, write, edit, or delete there:
# - a temp folder: any `.tmp` folder, the Claude jobs dir, and system temp
#   with Claude Code's scratchpad inside it, whose contents are throwaway;
# - any git work tree, outside its `.git` folder: whatever is worth keeping
#   there goes into git, so the rest of the tree is disposable.
# Every check that decides by where a path sits asks is_in_trusted_location,
# then adds or removes places by its own rules (the working directory for
# writes, the repo-wide guards for rm), each stated where that check lives.

def is_in_temp_location(path):
    """True if `path` is in a temp folder: a `.tmp` folder anywhere, the
    Claude jobs dir, or system temp."""
    if climbs_out_of_link(path):
        return False
    return is_within_any_tmp_dir(path) or is_within_claude_jobs_dir(path) or is_in_system_temp(path)


def real_path_keep_last(path):
    """`path` with the links in its folders followed and its last name kept
    unresolved, so a link out of a folder is judged where it lands while a
    link itself stays where it sits. A trailing slash resolves the last name
    too. None for a POSIX root this process can't map."""
    local = local_script_path(os.path.expanduser(path))
    if not local:
        return None
    if local.endswith(('/', '\\')):
        return os.path.realpath(local)
    return os.path.join(os.path.realpath(os.path.dirname(local)), os.path.basename(local))


def _holds_repo_marker(folder):
    """True if `folder` holds what git itself makes for a work tree: a `.git`
    folder with a HEAD file, or a `.git` file naming its git dir (a linked
    worktree or submodule). An empty `.git` folder, which a plain mkdir can
    make, doesn't count."""
    dot_git = os.path.join(folder, '.git')
    if os.path.isdir(dot_git):
        return os.path.isfile(os.path.join(dot_git, 'HEAD'))
    try:
        with open(dot_git, encoding='utf-8', errors='replace') as f:
            return f.read(8) == 'gitdir: '
    except OSError:
        return False


def git_work_tree_top(path, keep_last=False):
    """The top folder of the git work tree `path` sits in, or None.

    Every link in the path is followed, so a write or run through a link a
    repo carries is judged where it lands. With keep_last, the last name is
    left unresolved (real_path_keep_last), for rm, which removes a link itself.
    A folder holding a repo marker (_holds_repo_marker) is a work tree top, a
    linked worktree included.
    None when the path is in `.git`, or in a work tree whose top is the home
    folder, a folder above it, a drive root, or inside a trusted destination
    folder (~/Downloads and the config extras): Write/Edit and cp take a new
    file there, a `.git` marker included, so a marker there proves nothing.
    None too for a path bash would expand (a variable or glob), one that
    climbs_out_of_link, a POSIX root this process can't map, and a name
    Windows could open as another one (an 8.3 short name such as GIT~1, or a
    trailing dot or space).
    Making a repo is a write: git's `new_repo` role (specs/git.json) lets
    `git init`, `clone` and `worktree add` make one only in the working
    directory or a trusted location, so a command can't turn another folder
    into a work tree. `clone` may also make a GitHub repo's own checkout
    (is_dev_checkout)."""
    if re.search(r'[$%*?\[{`]', path) or climbs_out_of_link(path):
        return None
    real = real_path_keep_last(path)
    if not real:
        return None
    if not keep_last:
        real = os.path.realpath(real)
    parts = [p.lower() for p in re.split(r'[\\/]+', real) if p]
    if any(p == '.git' or '~' in p or p.endswith(('.', ' ')) for p in parts[1:]):
        return None
    folder = real
    while not _holds_repo_marker(folder):
        if folder == os.path.dirname(folder):
            return None
        folder = os.path.dirname(folder)
    home = os.path.realpath(os.path.expanduser('~'))
    if (path_under(home, folder, resolve_cwd=False) or re.fullmatch(r'([a-z]:)?/?', _canonical(folder))
            or is_path_within_trusted_destination(folder)):
        return None
    return folder


_GITHUB_REPO = re.compile(r'(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)'
                          r'([A-Za-z0-9][A-Za-z0-9-]*)/([A-Za-z0-9._-]+?)(?:\.git)?/?')


def is_dev_checkout(path, source):
    """True if `path` is where the GitHub repo at URL `source` gets checked
    out: `~/Dev/<owner>/<repo>`, names matched without case, as GitHub matches
    them. Links are followed, so a link leading elsewhere doesn't count. git
    clones only into a new or empty folder, so a clone there replaces nothing."""
    match = _GITHUB_REPO.fullmatch(source)
    real = real_path_keep_last(path)
    if not match or not real or match[2].endswith('.') or climbs_out_of_link(path):
        return False
    owner_folder, repo = os.path.split(os.path.realpath(real))
    dev, owner = os.path.split(owner_folder)
    home_dev = os.path.realpath(os.path.expanduser('~/Dev'))
    return (os.path.normcase(dev) == os.path.normcase(home_dev)
            and [owner.lower(), repo.lower()] == [match[1].lower(), match[2].lower()])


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
    try:
        with open(os.path.join(top, '.git'), encoding='utf-8', errors='replace') as f:
            git_dir = f.readline().removeprefix('gitdir:').strip()
    except OSError:
        return False
    if os.path.basename(os.path.dirname(os.path.normpath(git_dir))) != 'worktrees':
        return False
    current = git_work_tree_top(os.environ.get('CLAUDE_CWD', os.getcwd()))
    return os.path.normcase(current or '') == os.path.normcase(top) or _session_made_worktree(top)


def is_in_trusted_location(path):
    """True if `path` is in a temp folder or a git work tree."""
    return is_in_temp_location(path) or is_in_git_work_tree(path)


# Variables whose value in the hook's own process differs from the session
# shell's: Claude Code sets them per plugin, so here they name safe-compounds.
HOOK_ONLY_VARS = {'CLAUDE_PLUGIN_ROOT', 'CLAUDE_PLUGIN_DATA'}

# Each names the folder a program reads its user's config and modules from.
HOME_FOLDER_VARIABLES = frozenset({'HOME', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA'})

# Variables the current command assigns, so the hook can't know their value.
_assigned_vars = set()


def record_assigned_vars(segments):
    """Note every NAME= or NAME+= assignment, its name quoted or not, and
    `for` / `select` loop variable in this command's segments."""
    _assigned_vars.clear()
    for seg in segments:
        _assigned_vars.update(re.findall(r'(?:^|\s)([A-Za-z_]\w*)\+?=', re.sub(r"""['"\\]""", '', seg)))
        _assigned_vars.update(re.findall(r'(?:^|[\s(])(?:for|select)\s+([A-Za-z_]\w*)', seg))


def assigned_vars():
    """The names the current command assigns, whose value this process doesn't hold."""
    return _assigned_vars


def _expand_vars(path):
    """Expand environment variables, reading an unset HOME as the home folder
    (Windows often leaves HOME unset in the hook's own environment). A path
    naming a variable the command assigns or one only the hook holds is left
    unexpanded, and so is a leading ~ when the command assigns HOME."""
    names = {a or b for a, b in re.findall(r'\$\{?([A-Za-z_]\w*)|%([^%]+)%', path)}
    if names & (_assigned_vars | HOOK_ONLY_VARS) or (path.startswith('~') and 'HOME' in _assigned_vars):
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

    A path still holding a variable after expansion is never trusted: the
    session's shell may hold a value the hook can't see, so the hook can't
    know which file it names."""
    from . import config
    expanded = _expand_vars(filename)
    if '$' in expanded or re.search(r'%[^%]+%', expanded):
        return False
    path = _abs_against_cwd(expanded)
    config_dirs = [os.path.expanduser('~/.claude'), os.environ.get('CLAUDE_CONFIG_DIR')]
    if any(base and path_under(path, base, resolve_cwd=False) for base in config_dirs):
        return True
    name = first_name_under_home(path)
    if name and name.startswith(ALT_CONFIG_DIR_PREFIX) and path_under(
            path, os.path.expanduser(f'~/{name}/plugins/cache'), resolve_cwd=False):
        return True
    if is_in_trusted_location(expanded):
        return True
    for entry in config.get_config().get('trusted_script_dirs', []):
        entry = _expand_vars(os.path.expanduser(entry))
        if (os.path.isabs(entry) or entry.startswith(('/', '\\'))) and path_under(path, entry, resolve_cwd=False):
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
# it, System32, SysWOW64, or Windows PowerShell's own folder, because some of
# its deeper folders (Temp, Tasks, spool) let ordinary users write. /usr/local
# and /opt are left out because Homebrew makes them user-owned.
ADMIN_ONLY_PROGRAM_TREES = re.compile(
    r'^(c:/program files( \(x86\))?|/usr/(bin|sbin|lib|libexec)|/bin|/sbin|/mingw64)/')
ADMIN_ONLY_PROGRAM_FOLDERS = {
    'c:/windows', 'c:/windows/system32', 'c:/windows/syswow64',
    'c:/windows/system32/windowspowershell/v1.0',
}


# A program at the start of a segment: a forward-slash path of plain
# characters, with at least one folder, ending in a name with no extension or
# .exe. It is written bare, or whole inside one pair of quotes, where a folder
# name may also hold spaces.
TMP_PROGRAM = re.compile(
    r'''(?:(?P<quote>["'])(?P<quoted>(?:[\w.+@: -]*/)+[\w+@-]+(?:\.exe)?)(?P=quote)'''
    r'''|(?P<bare>(?:[\w.+@:-]*/)+[\w+@-]+(?:\.exe)?))(?=[ \t]|$)''')


def is_trusted_location_program(seg):
    """True if a segment starts with a TMP_PROGRAM path into a trusted location
    (is_in_trusted_location). The match reads the segment's own text and takes
    only characters bash leaves as they are, so the path the hook judges is the
    one the shell runs. A program there is
    trusted, a downloaded one included; is_segment_trusted still judges a name
    with a checker or rule of its own by that. A `..` never qualifies, for the
    reason the is_full_local_path docstring gives."""
    match = TMP_PROGRAM.match(seg)
    if not match:
        return False
    program = match['quoted'] or match['bare']
    if '..' in program.split('/'):
        return False
    local = local_script_path(program)
    return local is not None and is_in_trusted_location(local)


def is_full_local_path(path):
    """True for a path spelled out from the root or a drive. A path built from a
    variable, a glob, or a brace names no folder until it runs, a quote left in
    the token means bash would read the path differently, and a `..` can climb
    back out through a symlink or junction, so none of these qualifies. A path
    starting with two slashes or two backslashes names a network share on
    Windows and in Git Bash, so it doesn't either."""
    return not (re.search(r'[$*?\[`{}"\']', path) or not re.match(r'^(/|[a-zA-Z]:[\\/])', path)
                or re.match(r'^[/\\]{2}', path) or '..' in re.split(r'[/\\]', path))


def is_one_trusted_folder(folder, is_trusted=is_in_trusted_location):
    """True when `folder`, an environment value as the program receives it,
    names one folder and `is_trusted` passes it (by default, it sits in a
    trusted location). A `$`, `%` or leading `~` is literal to the program
    while the location check expands it, and a second `:` (beyond a drive
    letter's) or a `;`, node's separator on Windows, can name another folder,
    so each fails. So does any `..` part, since node drops `link/..` as text
    (climbs_out_of_link)."""
    if (re.search(r'[$%;]|^~', folder) or ':' in re.sub(r'^[A-Za-z]:(?=[\\/])', '', folder)
            or '..' in re.split(r'[/\\]', folder)):
        return False
    return is_trusted(folder)


def is_node_path_folder(folder):
    """True when `folder`, a NODE_PATH value, names one folder whose scripts
    run without a read of their contents (is_in_trusted_script_dir). NODE_PATH
    only adds a place node looks for modules, so such a folder adds no code
    that couldn't already run unread."""
    return is_one_trusted_folder(folder, is_in_trusted_script_dir)


def is_on_inherited_path(folder):
    """True when `folder` is one the hook's own PATH, which it takes from the
    session, already names in full. Letter case counts wherever the filesystem
    counts it, so a look-alike folder doesn't pass."""
    local = local_script_path(folder)
    own = os.environ.get('PATH', '').split(os.pathsep)
    return local is not None and os.path.normcase(local) in {
        os.path.normcase(os.path.normpath(entry)) for entry in own if os.path.isabs(entry)}


def is_admin_only_program(path):
    """True if a program path spelled out in full (is_full_local_path) sits
    where only an administrator can put it."""
    if not is_full_local_path(path):
        return False
    canonical = _canonical(path)
    return bool(ADMIN_ONLY_PROGRAM_TREES.match(canonical)
                or os.path.dirname(canonical) in ADMIN_ONLY_PROGRAM_FOLDERS)
