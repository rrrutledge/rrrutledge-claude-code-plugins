"""Write/Edit tool handling: approve files in a trusted location
(paths.is_in_trusted_location), redirect stray temp files into .tmp/, and
otherwise fall through to a prompt.

Precedence matters: the dirs in BLOCKED_CLAUDE_DIRS are checked *before* the
temp-folder check, since a path can match both (e.g.
main-worktree/.tmp/scan.py) and no allow decision there can actually
suppress Claude Code's own prompt anyway. Below that, a file in a temp folder
or a .claude config dir is approved *before* the temp-name check, so e.g.
".tmp/commit_tmp.txt" is allowed rather than redirected, and a temp-named file
in a git work tree outside its temp folders is redirected.

The hook's own ~/.claude/safe-compounds-config.json is approved by exact path,
ahead of the temp-name check, so a session can edit the hook's trusted folders
and approval settings without a hook prompt. Claude Code may still confirm that
write itself.

A write that would create a file or folder directly in the home folder or a
drive root is BLOCKed (paths.stray_root_entry gives the reason). So is a write
that would create a folder anywhere outside a git work tree, a temp folder, a
trusted destination dir and the folders is_in_trusted_script_dir names, even
where an Edit/Write allow rule covers it. A trusted
destination dir takes new and existing files alike; the reason sits beside
that check in decide_write_edit.
"""
import os
import re

from . import ai
from .log import log_debug
from .paths import (
    LOOSE_PROJECT_FILE_REMEDY, PLUGIN_CACHE_PATTERN, SAVED_FILE_PATTERN, is_in_git_repo, is_in_git_work_tree, is_in_temp_location,
    climbs_out_of_link, file_exists, is_in_trusted_script_dir, is_new_loose_project_file, is_path_within_allowed_edits, is_path_within_cwd, is_path_within_trusted_destination,
    is_within_claude_jobs_dir, is_within_alt_job_tmp_dir, local_script_path, path_under, resolve_against_cwd, stray_root_entry, stray_root_reason,
)

TEMP_FILE_NAME_PATTERNS = [
    re.compile(r'[_.-][Tt][Mm][Pp]$'),
    re.compile(r'[_.-][Tt][Ee][Mm][Pp]$'),
    re.compile(r'^\s*[Tt][Mm][Pp]([_.-]|$)'),
    re.compile(r'^\s*[Tt][Ee][Mm][Pp]([_.-]|$)'),
    re.compile(r'[_.-][Ss][Cc][Rr][Aa][Tt][Cc][Hh]$'),
    re.compile(r'[_.-][Ss][Tt][Aa][Gg][Ii][Nn][Gg]$'),
]


def first_new_folder(path):
    """The highest folder that writing `path` would create, or None."""
    local = local_script_path(os.path.expanduser(path))
    if local is None:
        return None
    new, folder = None, os.path.dirname(local)
    while not file_exists(folder) and os.path.dirname(folder) != folder:
        new, folder = folder, os.path.dirname(folder)
    return new


def looks_like_temp_file_by_name(file_path):
    basename = os.path.basename(file_path.replace('\\', '/'))
    return any(p.search(basename) for p in TEMP_FILE_NAME_PATTERNS)


def ask_ai_if_temp_file(file_path):
    """Ask Haiku whether a path looks like a temp/staging file; True/False/None."""
    log_debug(f"Asking AI if temp file: {file_path[:100]}")
    prompt = (
        f'Does this file path look like a temporary or staging file that should live in a .tmp/ directory '
        f'rather than where it is being written?\n\n'
        f'File path: {file_path}\n\n'
        'Respond with ONLY "YES" or "NO".\n\n'
        'YES: The name suggests it is temporary, staging, scratch, intermediate output, or a workaround '
        '(e.g. commit_msg_staging, _TMP suffix, scratch_output, temp_data, etc.)\n'
        'NO: The name suggests a permanent project artifact.\n\n'
        'Response (YES or NO):'
    )
    text = ai.ask(prompt, max_tokens=5)
    if text is None:
        return None
    return text.upper().startswith('YES')


def _temp_redirect_reason(file_path):
    base = os.path.basename(file_path.replace('\\', '/'))
    return (
        f'BLOCKED: "{base}" looks like a temporary file but is not in .tmp/. '
        'Write it to .tmp/ instead (e.g. .tmp/commit-msg.txt).'
    )


DEFAULT_BLOCKED_DIR_ALTERNATIVE = 'Write scratch/staging files to .tmp/ in your own working repo instead.'

# Every entry's pattern is unanchored -- like PLUGIN_CACHE_PATTERN, it just
# has to appear somewhere in the path, so it needs no home-expansion or
# cross-platform normalization to catch both C:\...\.claude\drainer\... and
# /c/.../.claude/drainer/... forms. Add a new dir here for any other
# ~/.claude/<tool>/ runtime dir that should never receive a Write/Edit --
# every legitimate write there happens some other way (a setup script, a
# config read), never through this tool.
BLOCKED_CLAUDE_DIRS = [
    {
        'pattern': re.compile(r'\.claude[/\\]drainer[/\\]', re.IGNORECASE),
        'target': '~/.claude/drainer/',
    },
    {
        'pattern': re.compile(r'\.claude[/\\]browser-chauffeur[/\\]', re.IGNORECASE),
        'target': '~/.claude/browser-chauffeur/',
    },
    {
        # Shared with enforce.py's detect_plugin_cache_reference(), which scans whole raw
        # Bash command strings for this same pattern, not just Write/Edit paths.
        'pattern': PLUGIN_CACHE_PATTERN,
        'target': 'the installed plugin cache (~/.claude/plugins/cache/...)',
        'alternative': (
            "Point the plugin's checked-out repo source instead, or write scratch/staging "
            'files to .tmp/ in your own working repo.'
        ),
    },
    {
        'pattern': SAVED_FILE_PATTERN,
        'target': 'the files the harness saves under ~/.claude (tool results and chat attachments)',
        'alternative': (
            'Write the file to .tmp/ in your own working repo instead. A script that reads a '
            'saved file can open it by its full path inside the script.'
        ),
    },
]


JOBS_DIR_ENTRY = {
    'target': 'the jobs folder of a .claude config folder (~/.claude/jobs/, ~/.claude-backup/jobs/)',
    'alternative': (
        'The jobs tree is off-limits, even a .tmp/ folder inside it; the one exception is a '
        'background job\'s jobs/<id>/tmp under a .claude-* config folder. Write the file to '
        '.tmp/ in your own working repo instead, outside the config folder.'
    ),
}


def _loose_project_file_reason(file_path):
    base = os.path.basename(file_path.replace('\\', '/'))
    return (
        f'BLOCKED: "{base}" would be a new file directly in a Claude project folder (~/.claude/projects/<project>/), '
        + LOOSE_PROJECT_FILE_REMEDY
    )


def _blocked_dir_reason(file_path, entry):
    base = os.path.basename(file_path.replace('\\', '/'))
    alternative = entry.get('alternative', DEFAULT_BLOCKED_DIR_ALTERNATIVE)
    return (
        f'BLOCKED: "{base}" targets {entry["target"]}. That sits under Claude Code\'s own '
        "sensitive config root, so a write there always hits Claude Code's native confirmation "
        f'no matter what this hook decides. {alternative}'
    )


def _creates_folder_outside_repos(new_folder):
    """True if `new_folder` would be made outside every git repo, judged by the existing folder that
    takes it. A repo's `.git` folder counts, since it is part of the repo though outside its work tree."""
    existing = os.path.dirname(new_folder)
    if '.git' in existing.replace('\\', '/').lower().split('/'):
        return False
    # git_work_tree_top answers None for a name bash would expand, which a Write path holds literally
    # (`app/[id]`), so ask about the nearest folder above without one.
    while re.search(r'[$%*?\[{`]', existing) and os.path.dirname(existing) != existing:
        existing = os.path.dirname(existing)
    return not is_in_git_work_tree(existing)


def decide_write_edit(file_path):
    """Return ('allow'|'block'|'prompt', reason_or_None) for a Write/Edit path."""
    for entry in BLOCKED_CLAUDE_DIRS:
        if entry['pattern'].search(file_path):
            return 'block', _blocked_dir_reason(file_path, entry)

    # Same segment matcher the Bash side uses (enforce.detect_claude_jobs_write), so both
    # tools treat ~/.claude/jobs identically; a path ending in .tmp/ inside it is still blocked.
    if is_within_claude_jobs_dir(file_path) and not is_within_alt_job_tmp_dir(file_path):
        return 'block', _blocked_dir_reason(file_path, JOBS_DIR_ENTRY)

    if is_new_loose_project_file(file_path):
        return 'block', _loose_project_file_reason(file_path)

    # Ahead of the temp approval, since writing into a temp folder also creates any missing parent folders.
    stray = stray_root_entry(file_path)
    if stray:
        return 'block', stray_root_reason(stray)

    cwd = os.environ.get('CLAUDE_CWD', os.getcwd())

    # A temp folder (paths.is_in_temp_location) is the place a temp-named file belongs, so it is
    # approved ahead of the temp-name check. Both checks collapse `..` first, so `.tmp/../x` is read
    # as the x it lands on, and refuse one that climbs out of a link (paths.climbs_out_of_link).
    if is_in_temp_location(file_path):
        return 'allow', None

    resolved = os.path.normpath(resolve_against_cwd(file_path)).replace('\\', '/')
    if re.search(r'(^|/)\.claude/(skills|commands|screenshots)/', resolved) and not climbs_out_of_link(file_path):
        return 'allow', None

    # The hook's own machine-local config (config.py) is this plugin's file: the one file, by exact
    # name, directly in a .claude folder in the home folder. No other file in that folder joins it.
    # Approval is by path alone: a symlink at that name is not followed, and the config's path override is not read.
    if path_under(file_path, os.path.expanduser('~/.claude/safe-compounds-config.json')):
        return 'allow', None

    if looks_like_temp_file_by_name(file_path):
        return 'block', _temp_redirect_reason(file_path)

    # Any git work tree, the rest of the trusted locations, wherever it sits.
    if (is_in_git_repo(cwd) and is_path_within_cwd(file_path)) or is_in_git_work_tree(file_path):
        return 'allow', None

    # A new folder outside these places is where scratch work lands when it skips `.tmp/`, and an
    # allow rule as wide as a whole projects folder covers it too, so this runs ahead of the grants.
    new_folder = first_new_folder(file_path)
    if new_folder and _creates_folder_outside_repos(new_folder) and not (
            is_path_within_trusted_destination(file_path) or is_in_trusted_script_dir(file_path)):
        return 'block', (
            f'BLOCKED: This would create the folder "{os.path.basename(new_folder)}" outside a git repo, a temp '
            'folder and ~/Downloads. Write the file to .tmp/ in your working repo instead. If the user named '
            'this exact path, tell them it needs to go somewhere else or that they should create the folder '
            'themselves.'
        )

    # The same places cp/mv/ln/link/mkdir may write outside the repo. A dir the user already covered with an
    # Edit/Write allow rule is theirs to have granted. A trusted destination dir (~/Downloads plus
    # config extras) takes a Write or Edit of a file that already exists as well as a new one:
    # cp and mv may already overwrite a file there, so a Write or Edit is as reversible as they are.
    if is_path_within_allowed_edits(file_path) or is_path_within_trusted_destination(file_path):
        return 'allow', None

    if ask_ai_if_temp_file(file_path):
        return 'block', _temp_redirect_reason(file_path)

    return 'prompt', None
