"""Cross-platform path reasoning for "is this path inside an allowed area?".

On Windows/MSYS, os.getcwd() yields /c/Users/... while commands may use
C:/Users/... - every comparison here normalizes both forms to a canonical
lowercase forward-slash Windows path so the two compare equal.
"""
import fnmatch
import itertools
import json
import os
import re
import subprocess
import tempfile

from .log import log_debug


def convert_msys_path_to_windows(path):
    """Convert an MSYS /c/... path to Windows C:/... form (no-op otherwise)."""
    match = re.match(r'^/([a-zA-Z])(/.*)?$', path)
    if match:
        drive = match.group(1).upper()
        rest = match.group(2) or ''
        return f'{drive}:{rest}'
    return path


def normalize_path_cross_platform(path):
    """Return a canonical lowercase forward-slash path for comparison."""
    path = os.path.expanduser(path)
    msys = re.match(r'^/([a-zA-Z])/(.*)$', path.replace('\\', '/'))
    if msys:
        path = msys.group(1).upper() + ':/' + msys.group(2)
    path = path.replace('\\', '/')
    path = re.sub(r'(?<!:)/+', '/', path)
    return path.lower().rstrip('/')


def _canonical(path):
    """Full normalization including .. resolution, for prefix comparison."""
    return os.path.normpath(normalize_path_cross_platform(path)).lower().replace('\\', '/')


def _abs_against_cwd(path):
    """Expand ~, then make relative paths absolute against CLAUDE_CWD."""
    path = os.path.expanduser(path)
    if not os.path.isabs(path) and not re.match(r'^/[a-zA-Z]/', path):
        cwd = os.environ.get('CLAUDE_CWD', os.getcwd())
        path = os.path.join(cwd, path)
    return path


def resolve_against_cwd(path):
    """Public wrapper around _abs_against_cwd, for callers outside this module
    that need to show a resolved path in a message (e.g. a block reason)."""
    return _abs_against_cwd(path)


def path_under(path, base, *, resolve_cwd=True):
    """True if `path` equals or is nested within `base` directory."""
    try:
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


def is_stray_root_file(path):
    """True if `path` is a non-dotfile sitting directly in the user's home
    folder or in a drive root (~/b5-postings.json, C:/out.json).

    A file there is almost never deliberate - it is what a scratch write
    looks like when its intended directory was dropped or mangled. Dotfiles
    (~/.gitconfig, ~/.bashrc) are exempt because they are the normal way to
    configure a tool."""
    try:
        canonical = _canonical(_abs_against_cwd(path))
        name = os.path.basename(canonical)
        if not name or name.startswith('.'):
            return False
        parent = os.path.dirname(canonical).rstrip('/')
        home = _canonical(os.path.expanduser('~')).rstrip('/')
        return parent == home or re.fullmatch(r'([a-z]:)?', parent) is not None
    except Exception:
        return False


# Credential/token stores under home that must never be treated as a safe
# cp/mv/ln source, even though they live under an otherwise-trusted base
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
    could name any folder."""
    if re.search(r'\{[^}]*[~/]', path):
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


def is_within_claude_jobs_dir(path):
    """True if `.claude/jobs` appears as consecutive path segments, anywhere --
    ~/.claude/jobs/<job-id>/tmp/... is the harness's own disposable scratch
    directory for background-agent jobs, the same Claude-owned role as the
    session `scratchpad` dir is_in_trusted_script_dir trusts, just for
    background jobs rather than the interactive session. Segment-matched
    rather than anchored to expanduser('~') so it still matches regardless of
    whose home directory the job lives under, mirroring the "anywhere" scope
    is_within_any_tmp_dir() already gives `.tmp`."""
    segs = _canonical(_abs_against_cwd(path)).split('/')
    return any(segs[i] == '.claude' and segs[i + 1] == 'jobs' for i in range(len(segs) - 1))


def file_exists(path):
    """Whether the file exists, reading ~, relative, and MSYS /c/... forms the way the path checks do."""
    path = resolve_against_cwd(path)
    if os.name == 'nt':
        path = convert_msys_path_to_windows(path)
    return os.path.exists(path)


def is_new_loose_project_file(path):
    """True for a file that doesn't exist yet, directly in a project folder
    (.claude/projects/<project>/<file>). Claude Code writes the transcripts at
    that level itself, so a new file there is a stray. Files in its subfolders
    (memory/, a session's workflow scripts) and existing files don't count.
    """
    segs = _canonical(_abs_against_cwd(path)).split('/')
    return len(segs) >= 4 and segs[-4:-2] == ['.claude', 'projects'] and not file_exists(path)


def is_within_any_tmp_dir(path):
    """True if `.tmp` appears as its own path segment, anywhere -- not just
    under the current repo's CWD. `.tmp/` is the user's universal scratch
    convention (every repo's throwaway output lives there, per CLAUDE.md), so
    a `.tmp` destination is disposable regardless of which repo it falls
    under. Mirrors the same "anywhere" scope is_output_redirection_safe()
    gives `.tmp/` for a redirection's write target."""
    return '.tmp' in _canonical(_abs_against_cwd(path)).split('/')


# Built into the plugin: dirs cp/mv/ln may write to even though they're
# outside the repo. Downloads is a personal-computer staging area (build
# outputs, exported PDFs, attachments) rather than org-specific data, so it's
# trusted by default -- unlike curl_domains/trusted_script_dirs, which really
# are consumer-specific and belong in safe-compounds-config.json instead.
TRUSTED_DESTINATION_DIRS = ['~/Downloads']


def is_path_within_trusted_destination(path):
    """True if `path` is within TRUSTED_DESTINATION_DIRS (built in, e.g.
    ~/Downloads) or a `trusted_destination_dirs` entry from
    safe-compounds-config.json (machine-local extras) - dirs that cp/mv/ln
    may write to even though they're outside the repo."""
    from .config import get_config
    bases = list(TRUSTED_DESTINATION_DIRS) + get_config().get('trusted_destination_dirs', [])
    for base in bases:
        base = os.path.expanduser(base)
        if path_under(path, base, resolve_cwd=False) or path_under(_abs_against_cwd(path), base, resolve_cwd=False):
            return True
    return False


# Paths declared by "git worktree add <path>" in the current compound command.
_pending_worktree_paths = set()


def reset_pending_worktree_paths():
    _pending_worktree_paths.clear()


def extract_pending_worktree_paths(segments):
    """Record new worktree paths so cp/mv/mkdir into them can be approved."""
    from .shell import shell_tokenize
    skip_opts = {'-C', '-c', '--git-dir', '--work-tree', '--namespace', '--super-prefix'}
    for seg in segments:
        tokens = shell_tokenize(seg.strip()) if seg.strip() else []
        i = 0
        while i < len(tokens) and tokens[i].startswith('-'):
            i += 2 if tokens[i] in skip_opts else 1
        if i >= len(tokens) or tokens[i] != 'git':
            continue
        i += 1
        while i < len(tokens) and tokens[i].startswith('-'):
            i += 2 if tokens[i] in skip_opts else 1
        if i >= len(tokens) or tokens[i] != 'worktree':
            continue
        i += 1
        if i >= len(tokens) or tokens[i] != 'add':
            continue
        i += 1
        while i < len(tokens):
            if tokens[i] in {'-b', '-B', '--reason', '--track'} and i + 1 < len(tokens):
                i += 2
            elif tokens[i].startswith('-'):
                i += 1
            else:
                break
        if i < len(tokens):
            norm = _canonical(tokens[i].strip('\'"'))
            _pending_worktree_paths.add(norm)
            log_debug(f"Recorded pending worktree path: {norm}")


def is_path_within_git_worktree(path):
    """True if `path` is within a worktree declared in this compound command."""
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


def is_untracked_in_git_repo(filename):
    """True if `filename` sits inside a git work tree but git does not track it.

    Asks git itself rather than looking for a .git directory, because a linked
    worktree's .git is a file. A script outside any repo, or one git tracks,
    is False: only an uncommitted file inside a repo reads as scratch.
    """
    try:
        path = local_script_path(filename)
        if not os.path.isfile(path):
            return False
        result = subprocess.run(
            ['git', '-C', os.path.dirname(path), 'ls-files', '--error-unmatch', '--', os.path.basename(path)],
            capture_output=True, text=True, timeout=10,
        )
        return result.returncode == 1
    except Exception as e:
        log_debug(f"is_untracked_in_git_repo failed for {filename!r}: {type(e).__name__}: {e}")
        return False


def is_tracked_in_git_repo(filename):
    """True if `filename` is an existing file that git tracks, asked of git itself
    so a linked worktree counts. A missing file, a file outside any repo, and an
    untracked file are all False."""
    try:
        path = local_script_path(filename)
        if not os.path.isfile(path):
            return False
        result = subprocess.run(
            ['git', '-C', os.path.dirname(path), 'ls-files', '--error-unmatch', '--', os.path.basename(path)],
            capture_output=True, text=True, timeout=10,
        )
        return result.returncode == 0
    except Exception as e:
        log_debug(f"is_tracked_in_git_repo failed for {filename!r}: {type(e).__name__}: {e}")
        return False


def local_script_path(filename):
    """Map a script path, as bash passes it to the program, to a normalized local
    path, resolving a relative one against CWD.

    The caller expands variables and `~` with bash's rules first, so nothing is
    expanded here: a `$`, `%` or `~` left in the path is literal, as in bash.
    Returns None for a POSIX root such as /tmp on Windows, a Git Bash mount this
    process can't map to the folder bash would use."""
    path = filename
    if os.name == 'nt':
        path = convert_msys_path_to_windows(path)
        if path.startswith(('/', '\\')):
            return None
    if not os.path.isabs(path):
        path = os.path.join(os.environ.get('CLAUDE_CWD', os.getcwd()), path)
    return os.path.normpath(path)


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
        path = local_script_path(filename)
        if path is None:
            return None
        with open(path, 'r', encoding='utf-8') as f:
            return f.read()
    except Exception as e:
        log_debug(f"read_script_file failed for {filename!r} -> {path!r}: {type(e).__name__}: {e}")
        return None


def claude_temp_dirs():
    """Claude Code's own area under system temp, which holds the session scratchpad.

    It is claude/ on every platform, and also claude-<uid>/ on macOS and Linux,
    under the OS temp dir, /tmp, or CLAUDE_CODE_TMPDIR. Each entry pairs the dir
    with whether to resolve it against the cwd: /tmp is compared unresolved,
    because Windows Python would otherwise read it as a folder on the current drive.
    """
    roots = [(tempfile.gettempdir(), True), ('/tmp', False)]
    if os.environ.get('CLAUDE_CODE_TMPDIR'):
        roots.append((os.environ['CLAUDE_CODE_TMPDIR'], True))
    names = ['claude']
    if hasattr(os, 'getuid'):
        names.append(f'claude-{os.getuid()}')
    return [(f'{root}/{name}', resolve_cwd) for root, resolve_cwd in roots for name in names]


def _session_repo_roots():
    """The repo the session works in: the git root above CLAUDE_CWD and, for a
    linked worktree, its main checkout too. Empty when CLAUDE_CWD is outside
    any repo."""
    cwd = os.environ.get('CLAUDE_CWD', os.getcwd())
    if os.name == 'nt':
        cwd = convert_msys_path_to_windows(cwd)
    cwd = os.path.abspath(cwd)
    path = cwd
    while True:
        dot_git = os.path.join(path, '.git')
        if os.path.isdir(dot_git):
            return [path]
        if os.path.isfile(dot_git):
            roots = [path]
            try:
                with open(dot_git, encoding='utf-8') as f:
                    gitdir = f.read().strip().removeprefix('gitdir:').strip()
                gitdir = os.path.normpath(os.path.join(path, convert_msys_path_to_windows(gitdir)))
                main, sep, _ = gitdir.replace('\\', '/').partition('/.git/worktrees/')
                if sep:
                    roots.append(main)
            except OSError:
                pass
            return roots
        parent = os.path.dirname(path)
        if parent == path:
            return []
        path = parent


def _is_in_any_worktree_tmp(path):
    """True if `path` is an untracked file in the .tmp/ at the root of any
    linked worktree of the session's repo, wherever that worktree lives. Every
    worktree's .tmp/ is the same Claude scratch, so a session in the main
    checkout trusts a worktree's .tmp/ as it trusts its own.

    Only scratch Claude wrote counts, so a worktree of someone else's branch
    can't bring trusted code with it:
    - the worktree is one git records in the main checkout's .git/worktrees/,
      and its own .git file points back to that record, so neither a .git
      file planted elsewhere nor a deleted worktree's leftover record counts;
    - the file, once every link is resolved, is still inside that worktree's
      own .tmp/, so a link a branch commits as .tmp or inside it leads
      nowhere trusted;
    - git doesn't track the file."""
    if '.tmp' not in re.split(r'[/\\]', path):
        return False
    session = _session_repo_roots()
    local = local_script_path(path)
    if not session or local is None:
        return False
    real = os.path.realpath(local)
    admin_root = os.path.join(session[-1], '.git', 'worktrees')
    try:
        names = os.listdir(admin_root)
    except OSError:
        return False
    for name in names:
        admin = os.path.join(admin_root, name)
        try:
            with open(os.path.join(admin, 'gitdir'), encoding='utf-8') as f:
                dot_git = os.path.join(admin, _git_recorded_path(f.read()))
            with open(dot_git, encoding='utf-8') as f:
                back = _git_recorded_path(f.read().strip().removeprefix('gitdir:'))
        except OSError:
            continue
        worktree = os.path.dirname(dot_git)
        back = os.path.join(worktree, back)
        tmp = os.path.realpath(os.path.join(worktree, '.tmp'))
        if (_canonical(os.path.realpath(back)) == _canonical(os.path.realpath(admin))
                and _canonical(tmp) == _canonical(os.path.join(os.path.realpath(worktree), '.tmp'))
                and path_under(real, tmp, resolve_cwd=False)):
            return is_untracked_in_git_repo(real)
    return False


def _git_recorded_path(text):
    """A path as git wrote it in a worktree record, for this OS: on Windows an
    MSYS-built git may write /c/... for C:/..."""
    text = text.strip()
    return convert_msys_path_to_windows(text) if os.name == 'nt' else text


# Folders whose scripts run without being read, each tied to a fixed place, so
# a folder that merely shares one of these names (say a scripts/ folder in an
# unzipped download) gets no trust from its name.
# Inside the session's repo: Claude's .tmp/ scratch, the repo's own .claude/
# config, and its plugins/ and scripts/ code. The worktrees under .claude/ are
# left out, since each holds a whole checkout plus whatever lands in it; only
# each worktree's root .tmp/ is trusted, by _is_in_any_worktree_tmp.
REPO_TRUSTED_SCRIPT_DIRS = ['.tmp', '.claude', 'plugins', 'scripts']


# Variables whose value in the hook's own process differs from the session
# shell's: Claude Code sets them per plugin, so here they name safe-compounds.
HOOK_ONLY_VARS = {'CLAUDE_PLUGIN_ROOT', 'CLAUDE_PLUGIN_DATA'}

# Variables the current command assigns, so the hook can't know their value.
_assigned_vars = set()


def record_assigned_vars(segments):
    """Note every NAME= assignment in this command's segments."""
    _assigned_vars.clear()
    for seg in segments:
        _assigned_vars.update(re.findall(r'(?:^|\s)(?:export\s+)?([A-Za-z_]\w*)=', seg))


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
    """True if the script lives in a trusted folder: one of
    REPO_TRUSTED_SCRIPT_DIRS in the session's repo, .tmp/ under the cwd,
    untracked scratch in the .tmp/ at the root of any worktree of the
    session's repo (_is_in_any_worktree_tmp says which),
    ~/.claude or CLAUDE_CONFIG_DIR (installed plugins and background-job
    scratch), the harness session scratchpad, or a "trusted_script_dirs"
    config entry. An absolute config entry is that folder; a relative one is
    that folder inside the session's repo, and one that names the repo itself
    or a folder outside it is ignored.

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
    if path_under(path, os.path.join(os.environ.get('CLAUDE_CWD', os.getcwd()), '.tmp')):
        return True
    if _is_in_any_worktree_tmp(path):
        return True
    if 'scratchpad' in normalize_path_cross_platform(path).split('/') and any(
        path_under(path if resolve_cwd else expanded, base, resolve_cwd=False)
        for base, resolve_cwd in claude_temp_dirs()
    ):
        return True
    repo_dirs = list(REPO_TRUSTED_SCRIPT_DIRS)
    for entry in config.get_config().get('trusted_script_dirs', []):
        entry = _expand_vars(os.path.expanduser(entry))
        if os.path.isabs(entry) or entry.startswith(('/', '\\')):
            if path_under(path, entry, resolve_cwd=False):
                return True
        else:
            entry = os.path.normpath(entry)
            if entry != '.' and entry.split(os.sep)[0] != '..':
                repo_dirs.append(entry)
    return any(
        path_under(path, os.path.join(root, d), resolve_cwd=False)
        and not (d == '.claude' and path_under(path, os.path.join(root, '.claude', 'worktrees'), resolve_cwd=False))
        for root in _session_repo_roots() for d in repo_dirs
    )


# Folders where only an administrator can add or replace a program, so a file
# found there by its full path is the tool its name says it is. Every other
# folder - home, Downloads, .tmp/, a repo, a relative path - can be written by
# anything running as the user, so a file there could be named anything
# (is_tmp_program states the trust .tmp/ gets all the same).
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


# A program written unquoted at the start of a segment: a forward-slash path of
# plain characters, with at least one folder, ending in a name with no
# extension or .exe.
TMP_PROGRAM = re.compile(r'((?:[\w.+@:-]*/)+[\w+@-]+(?:\.exe)?)(?=[ \t]|$)')


def is_tmp_program(seg):
    """True if a segment starts with a TMP_PROGRAM path into .tmp/ under the
    cwd or at the root of a session repo, or to untracked scratch in a linked
    worktree's .tmp/ (_is_in_any_worktree_tmp says which). The match reads the
    segment's own text, so the path the hook judges is the one the shell runs.
    .tmp/ is
    Claude's scratch, so a program there is trusted, a downloaded one included;
    is_segment_trusted still judges a name with a checker or rule of its own by
    that. A `..` never qualifies, for the reason the is_admin_only_program
    docstring gives."""
    match = TMP_PROGRAM.match(seg)
    if not match or '..' in match[1].split('/'):
        return False
    local = local_script_path(match[1])
    if local is None:
        return False
    roots = [os.environ.get('CLAUDE_CWD', os.getcwd()), *_session_repo_roots()]
    return (any(path_under(local, os.path.join(root, '.tmp'), resolve_cwd=False) for root in roots)
            or _is_in_any_worktree_tmp(local))


def is_admin_only_program(path):
    """True if a program path spelled out in a command sits where only an
    administrator can put it. A path built from a variable, a glob, or a
    brace names no folder until it runs, a quote left in the token means bash
    would read the path differently, and a `..` can climb back out through a
    symlink or junction, so none of these ever qualifies. A path starting
    with two slashes or two backslashes names a network share on Windows and
    in Git Bash, so it never qualifies either."""
    if (re.search(r'[$*?\[`{}"\']', path) or not re.match(r'^(/|[a-zA-Z]:)', path)
            or re.match(r'^[/\\]{2}', path) or '..' in re.split(r'[/\\]', path)):
        return False
    canonical = _canonical(path)
    return bool(ADMIN_ONLY_PROGRAM_TREES.match(canonical)
                or os.path.dirname(canonical) in ADMIN_ONLY_PROGRAM_FOLDERS)
