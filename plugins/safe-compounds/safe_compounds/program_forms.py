"""Rules in code for programs that are safe in only some of their forms.

The README's "Rule or code" section says which programs get a rule here and
which get one in tool_rules.json (rules.py).
Each rule approves only the forms it reads as read-only or surely reversible;
every other form prompts. approve.py runs these rules before the trusted-name
check, so a name trusted in config or settings.json is still judged here.

Where a rule lets a program write a file, the file must sit where cp and mv may
write (commands._dest_allowed): the working directory, a trusted location, a
worktree, ~/.claude/plugins, or a settings.json allowed-edit path. rm, scp,
ssh-keygen and icacls have their own sets, in _rm_ok, _scp_ok, _ssh_keygen_ok
and _icacls_ok.
"""
import itertools
import json
import os
import re
import shlex
import tempfile

from . import procs, session_mgr, ssh_hosts, tasks
from .config import get_config
from .checks import _git_read, _is_ancestor, can_be_cloned_again, holds_no_local_work
from .commands import LOOPBACK_HOSTS, _dest_allowed, _plain_scratch_path, check_cwd_file_command, is_runner_package_safe
from .paths import (
    claude_temp_dirs, could_hold, final_places, from_folder, is_dead_worktree_leftover, is_in_git_work_tree, is_in_recoverable_delete_dir,
    is_in_temp_location, is_in_trusted_location, is_network_path, is_null_device, is_own_linked_worktree, is_path_within_claude_plugins,
    is_path_within_cwd, is_same_folder, names_scratch_file, on_another_computer, one_place, path_under,
    session_wrote_these_bytes, stray_root_entry, system_temp_roots,
)
from .process_prompt import _claude_dir
from .rules import names_protocol, value_paths_ok
from .scripts import get_block_reason, has_parent_part, record_block_reason
from .shell import WILDCARDS, bash_words, literal_words, split_leading_assignments, split_options, strip_redirections
from .wildcards import has_wildcard, quote_fixed_start_wildcards
from .wrappers import LEAD_WRAPPERS, without_wrappers


def _writable(path):
    return bool(path) and _dest_allowed(path)


def _cwd():
    return os.environ.get('CLAUDE_CWD', os.getcwd())


# ------------------------------------------------------------------ rm --------
_REPO_SCAN_LIMIT = 5000
# Temp folders hold big throwaway trees (node_modules, build output); past this
# the scan would risk the hook's timeout, so the delete prompts instead.
_TEMP_SCAN_LIMIT = 50000


def _is_bare_repo(dirs, files):
    return 'HEAD' in files and 'objects' in dirs and 'refs' in dirs


def _repos_under(path, limit):
    """The folders at or under `path` that hold a `.git`, so are a repo's work
    tree, or None when that can't be told: a bare repo (HEAD, objects/ and
    refs/ together) is in there, a folder can't be read, or there are more than
    `limit` entries. A `.git` folder's own contents are left unread. The path
    is read at paths.one_place, a link as the link itself."""
    real = one_place(path, keep_last=True)
    if not real:
        return None

    def stop(error):
        raise error

    seen, repos = 0, []
    try:
        for folder, dirs, files in os.walk(real, onerror=stop):
            seen += len(dirs) + len(files)
            if seen > limit or _is_bare_repo(dirs, files):
                return None
            if any(name.lower() == '.git' for name in dirs + files):
                repos.append(folder)
                dirs[:] = [name for name in dirs if name.lower() != '.git']
    except OSError:
        return [] if os.path.isfile(real) or not os.path.lexists(real) else None
    return repos


def _temp_delete_ok(path, leads):
    """True if deleting `path`, in a temp folder, takes no repo with it, or
    only repos that can be cloned again (checks.can_be_cloned_again). A repo is
    read before the command runs, so it passes only when `leads`: the delete
    leads the command, and no later segment repeats it (_leads_command)."""
    repos = _repos_under(path, _TEMP_SCAN_LIMIT)
    if not repos:
        return repos == []
    target = one_place(path, keep_last=True)
    return leads and all(can_be_cloned_again(repo, target) for repo in repos)


def _deletable(path, leads):
    """The working directory, the plugins folder, a temp folder
    (paths.is_in_temp_location), and the inside of any git work tree. In a temp
    folder the delete may take only repos that can be cloned again
    (_temp_delete_ok); in a work tree it takes no repo, and is small enough to
    check (_repos_under). A link is judged as the link, which is what rm
    removes. The settings.json allowed-edit paths don't count by themselves,
    since they can cover folders outside any repo, and neither does a worktree
    the same command adds, since `git worktree add <dir>; rm -rf <dir>` names
    any folder."""
    if is_path_within_cwd(path, keep_last=True) or is_path_within_claude_plugins(path, keep_last=True):
        return True
    if is_in_temp_location(path, keep_last=True):
        return _temp_delete_ok(path, leads)
    return is_in_git_work_tree(path, keep_last=True) and _repos_under(path, _REPO_SCAN_LIMIT) == []


_RM_PROTECTED_ROOTS = ('~/.claude/plugins', '~/.claude/jobs', '~/.claude-backup/jobs')


def _holds_protected_root(target):
    """True if `target` is, or is a folder above, the working directory, the
    plugins or jobs root, a system temp root, or Claude Code's own folder in
    system temp."""
    return any(could_hold(target, root) for root in
               (_cwd(), *_RM_PROTECTED_ROOTS, *system_temp_roots(), *claude_temp_dirs()))


_RM_NO_RECURSE_FLAGS = {'-f', '-v', '--force', '--verbose'}
_WILDCARD_MARKS = ''.join(WILDCARDS.values())
# The owner file Word keeps beside an open document, named `~$` plus the tail
# of the document's name.
_WORD_LOCK_FILE = re.compile(r'(.*[\\/])?~\$[^\\/]*\.(?:doc|docx|docm|dot|dotx|dotm|rtf)', re.IGNORECASE | re.DOTALL)
_TMP_NAME = re.compile(r'(.*[\\/])?\.tmp', re.IGNORECASE | re.DOTALL)


def _one_match(target):
    """A stand-in for one file a wildcard target could match: a plain name in
    the same folder, or None when the pattern could match more than files in
    that one folder picked out by literal text. The wildcard must sit in the
    last part, beside literal text that has a letter or digit, since text such
    as a lone `.` picks out nearly every file. That part can't start with `.`,
    which would match dot files and folders. With no folder in front it must
    start with literal text other than `-`, so no matched file name is read as
    an option."""
    folder, name = re.match(r'(.*[\\/])?(.*)\Z', target, re.DOTALL).groups(default='')
    if any(mark in folder for mark in _WILDCARD_MARKS):
        return None
    if not any(c.isalnum() for c in name if c not in _WILDCARD_MARKS) or name.startswith('.'):
        return None
    if not folder and name.startswith(('-', *_WILDCARD_MARKS)):
        return None
    return folder + 'wildcard-match'


def _is_own_worktree_tmp(target, leads):
    """True if `target` is the `.tmp` folder at the top of a linked worktree of
    this session's (paths.is_own_linked_worktree) and may go as a temp folder
    (_temp_delete_ok). Links are followed, so a `.tmp` linking elsewhere is
    judged where it lands."""
    real = one_place(target)
    return (bool(real) and os.path.normcase(os.path.basename(real)) == '.tmp' and is_own_linked_worktree(os.path.dirname(real))
            and _temp_delete_ok(target, leads))


def _only_reads_and_rms():
    """True when every segment of the command only reads
    (approve._writes_no_file) or is a plain rm, so each file an rm names holds
    what the hook read until that rm deletes it. A wrapper in
    wrappers.LEAD_WRAPPERS around a segment is read past. Git counts as
    writing, since a repo hook can rewrite any file. Position doesn't count:
    segments aren't listed in the order they run (a `<(...)` body comes last),
    and a pipeline runs its sides at once."""
    from .approve import _writes_no_file  # late: approve imports this module
    return all(words and words[0] != 'git' and (words[0] == 'rm' or _writes_no_file(words))
               for words in (without_wrappers(literal_words(strip_redirections(s) or ''), LEAD_WRAPPERS)
                             for s in _segments))


def _is_git_lock(path):
    """True if `path` names a file ending in `.lock` that ends up inside a
    `.git` folder: a temporary write lock of Git's, which a dead command leaves
    behind, holding only an unfinished write. Git allows no ref name ending in
    `.lock`, so no branch or tag is one. The ending is matched with case, since
    Git allows a branch ending in `.LOCK`."""
    places = final_places(path, keep_last=True)
    return path.endswith('.lock') and bool(places) and all(
        '.git' in re.split(r'[\\/]+', place.lower())[:-1] for place in places)


def _is_resume_lock(path):
    """True if `path` names a `.json.lock` file that ends up directly in
    session-mgr's resume-requests folder (resume_requests.FOLDER): the empty
    file a sender locks while it sends a request, made again by the next one.
    On Windows `rm` fails while a sender holds it. The request itself, the
    `.json` beside it, is not one: deleting that withdraws it for good. False
    when no session-mgr is there to name the folder."""
    if not path.endswith('.json.lock'):
        return False
    requests = session_mgr.load_module('resume_requests')
    if requests is None:
        return False
    folders = final_places(requests.FOLDER)
    places = final_places(path, keep_last=True)
    return bool(places) and all(
        any(is_same_folder(os.path.dirname(place), folder) for folder in folders) for place in places)


def _rm_ok(args, leads=None):
    """Delete only inside _deletable, or inside a folder whose deletes can be
    undone (paths.is_in_recoverable_delete_dir). The plain flags are -f, -v,
    --force and --verbose. There, any other flag, such as -r, passes only for
    a target with no repo in it and small enough to check (_repos_under). With
    only plain flags (without -r rm removes no folder), a file anywhere also
    passes, named without a wildcard, when it
    holds exactly what this session's Write put there
    (paths.session_wrote_these_bytes) and nothing in the command could change
    it first (_only_reads_and_rms), since the hook reads it before the command
    runs. A protected
    root (_holds_protected_root) or any folder above one, a `.git` folder, and a `.tmp` folder as a whole
    prompt: each removes far more than one task's own files. A `.tmp` passes in
    two cases: it is the `.tmp` of a linked worktree of this session's
    (_is_own_worktree_tmp), or only plain flags are given, as the last paragraph
    says.
    Anything inside a `.git` folder prompts too, except a Git lock file
    (_is_git_lock) named without a wildcard and with only those flags.
    A resume request's lock file (_is_resume_lock), named the same way, also
    passes, whether or not its folder is one `rm` may otherwise delete from.
    Folder names are matched without case, as Windows matches them.
    A leftover of a removed worktree (paths.is_dead_worktree_leftover) also
    passes, its `.git` file notwithstanding and whether or not its folder is
    one `rm` may otherwise delete from, when the delete leads the command, so
    nothing earlier in it can fill the folder.
    A wildcard over trusted files arrives written out (wildcards.py). Any other
    `*` or `?` passes only with those flags, and in the pattern _one_match reads;
    the folder is then judged as for one file in it. A brace or `[...]` never reaches here
    (is_program_form_safe).

    On another computer (paths.on_another_computer) `rm` passes only with no flag
    but -f or -v (or --force, --verbose), since the repos a folder there holds
    can't be read.

    A Word lock file (_WORD_LOCK_FILE) or a name `.tmp`, with no flag but -f or
    -v (or --force, --verbose), is judged as a plain file in its folder, so the
    `~$` of a lock file's name is read as written. Any other target holding a
    `$` prompts, since bash may yet fill it in. A `.tmp` named this way is a file
    or a link, since rm then removes no folder, and its own name doesn't make
    it a temp location.

    A caller judging a delete not spelled `rm`, such as pytest's of its base
    temp folder, passes `leads`: whether that delete leads the command."""
    opts, targets = split_options(args, set())
    # A wildcard in an option word could match a file named like any option.
    if not targets or any(mark in name + value for name, value in opts for mark in _WILDCARD_MARKS):
        return False
    no_recurse = all(name in _RM_NO_RECURSE_FLAGS for name, _ in opts)
    if on_another_computer() and not no_recurse:
        return False
    # `rm` as a word of its own, so a flag such as `--rm` doesn't count.
    if leads is None:
        leads = _leads_command('rm', args, r'(?<![-\w])rm(?![-\w])')
    for target in targets:
        named_one = no_recurse and not any(mark in target for mark in _WILDCARD_MARKS)
        written = target
        if any(mark in target for mark in _WILDCARD_MARKS):
            if not no_recurse:
                return False
            target = _one_match(target)
            if target is None:
                return False
        if _holds_protected_root(target):
            return False
        plain = _WORD_LOCK_FILE.fullmatch(target) or _TMP_NAME.fullmatch(target)
        if plain and no_recurse:
            target = (plain.group(1) or '') + 'plain-file'
        # A wrapped call's words are rebuilt with a `$` quoted, which hides the
        # folder bash will fill in.
        if '$' in target:
            return False
        git_lock = named_one and _is_git_lock(target)
        if not (git_lock
                or (named_one and _is_resume_lock(target))
                or _deletable(target, leads)
                or (leads and is_dead_worktree_leftover(target))
                or (is_in_recoverable_delete_dir(target)
                    and (no_recurse or _repos_under(target, _REPO_SCAN_LIMIT) == []))
                or (named_one and _only_reads_and_rms() and session_wrote_these_bytes(written))):
            return False
        parts = [p.lower() for p in re.split(r'[\\/]+', target.rstrip('/\\'))]
        named = [parts, *(re.split(r'[\\/]+', place.lower()) for place in final_places(target, keep_last=True))]
        if not git_lock and any('.git' in names for names in named):
            return False
        if any(names[-1] == '.tmp' for names in named) and not _is_own_worktree_tmp(target, leads):
            return False
        # Windows also opens a folder by its 8.3 short name (GIT~1) or with a
        # trailing dot or space, which would slip past the name checks above.
        if any('~' in p or (p.endswith(('.', ' ')) and p not in ('.', '..')) for p in parts):
            return False
    return True


# ------------------------------------------------- programs that write files --
# Each spec names the options whose value is a file the program writes
# ('outputs'), the options that run another program or load code ('refuse'),
# the options that take a value ('valued'), and whether positionals after the
# first are output files ('positional_outputs').
WRITER_SPECS = {
    'tee': {'positional_outputs': 0},
    'sort': {
        'valued': {'-o', '-T', '-S', '-k', '-t', '--output', '--temporary-directory', '--buffer-size',
                   '--key', '--field-separator', '--compress-program', '--files0-from',
                   '--random-source', '--parallel', '--batch-size', '--sort'},
        'outputs': {'-o', '--output'},
        'refuse': {'--compress-program'},
    },
    'uniq': {'valued': {'-f', '-s', '-w', '--skip-fields', '--skip-chars', '--check-chars'},
             'positional_outputs': 1},
    'iconv': {'valued': {'-f', '-t', '-o', '--from-code', '--to-code', '--output'},
              'outputs': {'-o', '--output'}},
    # xxd spells long options with one dash (-ps, -bits), which a getopt read
    # would take for -p plus a valued -s, so no option is read as taking a
    # value: an option's value then counts as a possible output, which only
    # adds checks.
    'xxd': {'positional_outputs': 1},
}


def writer_outputs(command, args):
    """(options, output files) of a WRITER_SPECS program's args."""
    spec = WRITER_SPECS[command]
    opts, positionals = split_options(args, spec.get('valued', set()), keeps_equals=True)
    outputs = [value for name, value in opts if name in spec.get('outputs', ())]
    first = spec.get('positional_outputs')
    if first is not None:
        outputs += positionals[first:]
    return opts, outputs


def _writer_ok(command, args):
    opts, outputs = writer_outputs(command, args)
    if any(name in WRITER_SPECS[command].get('refuse', ()) for name, _ in opts):
        return False
    return all(_writable(path) for path in outputs)


# --------------------------------------------------------------- pandoc -------
_PANDOC_VALUED = {
    '-o', '-f', '-r', '-t', '-w', '-F', '-L', '-M', '-V', '-c', '-H', '-B', '-A', '-d',
    '--output', '--from', '--read', '--to', '--write', '--filter', '--lua-filter', '--metadata',
    '--variable', '--css', '--include-in-header', '--include-before-body', '--include-after-body',
    '--defaults', '--template', '--reference-doc', '--resource-path', '--data-dir',
    '--extract-media', '--pdf-engine', '--pdf-engine-opt', '--log', '--bibliography', '--csl',
    '--metadata-file', '--highlight-style', '--syntax-definition',
}
# A filter, a defaults file, or an engine option can run any program.
_PANDOC_REFUSE = {'-F', '--filter', '-L', '--lua-filter', '-d', '--defaults', '--pdf-engine-opt'}
_PANDOC_FORMAT = {'-f', '-r', '-t', '-w', '--from', '--read', '--to', '--write'}


def _pandoc_ok(args):
    """Convert documents, writing only into the write areas. A filter, a
    defaults file, an engine option, a Lua reader or writer, and a PDF engine
    named by path prompt."""
    opts, _ = split_options(args, _PANDOC_VALUED, keeps_equals=True)
    for name, value in opts:
        if name in _PANDOC_REFUSE:
            return False
        if name in _PANDOC_FORMAT and re.search(r'\.lua([+-]|$)', value.lower()):
            return False
        if name == '--pdf-engine' and re.search(r'[\\/]', value):
            return False
        if name in ('-o', '--output', '--extract-media', '--log') and value != '-' and not _writable(value):
            return False
    return True


# ------------------------------------------------------------- decktape -------
_DECKTAPE_VALUED = {
    '-s', '-p', '--size', '--pause', '--load-pause', '--slides', '--screenshots-directory',
    '--screenshots-size', '--screenshots-format', '--url-load-timeout', '--page-load-timeout',
    '--buffer-timeout', '--headers', '--chrome-path', '--chrome-arg',
}


def _decktape_ok(args):
    """Render a deck to a PDF in the write areas. `--chrome-path` runs any
    program and `--chrome-arg` can open a debugging port, so both prompt. Every
    positional that isn't a URL counts as a possible output file."""
    opts, positionals = split_options(args, _DECKTAPE_VALUED)
    for name, value in opts:
        if name in ('--chrome-path', '--chrome-arg'):
            return False
        if name == '--screenshots-directory' and not _writable(value):
            return False
    return all('://' in p or _writable(p) for p in positionals)


# --------------------------------------------------------------- yt-dlp -------
# Of the options on `yt-dlp --help`, these prompt:
#   --exec*, --netrc-cmd, --downloader*, --external-downloader*, --postprocessor-args, --ppa,
#     --ffmpeg-location, --js-runtimes               run a program or hand it arguments
#   --config-location(s), --plugin-dirs, --use-postprocessor, --alias
#                                                    load options or code from elsewhere
#   --remote-components                              downloads code and runs it
#   --cookies-from-browser                           reads the browser's cookies
#   --enable-file-urls                               copies any local file, credentials included
#   --rm-cache-dir                                   deletes a folder tree
#   --mark-watched                                   changes the account's watch history
#   -U, --update, --update-to                        replace yt-dlp itself
#   --compat-options with allow-unsafe-ext or all    lets the server pick an executable extension
_YTDLP_REFUSE = {'--exec', '--exec-before-download', '--netrc-cmd', '--downloader',
                 '--external-downloader', '--postprocessor-args', '--ppa', '--config-location',
                 '--config-locations', '--plugin-dirs', '--cookies-from-browser',
                 '--use-postprocessor', '--ffmpeg-location', '--alias',
                 '--downloader-args', '--external-downloader-args', '--js-runtimes',
                 '--remote-components', '--enable-file-urls', '--rm-cache-dir', '--mark-watched',
                 '-U', '--update', '--update-to'}
# yt-dlp places these and each `--print-to-file` FILE under the `-P` folders, and
# each typed `-P` folder under the home one. The home folder and the other
# _YTDLP_WRITES paths are relative to the working directory.
_YTDLP_TEMPLATES = {'-o', '--output'}
_YTDLP_WRITES = {'-P', '--paths', '--cookies', '--download-archive', '--cache-dir'} | _YTDLP_TEMPLATES
# yt-dlp accepts a long option shortened to any unambiguous prefix, so the
# refused names sit in the valued set too: split_options maps a prefix only onto
# a valued name. `--print` sits there so it isn't read as short for `--print-to-file`.
_YTDLP_VALUED = ({'-f', '-a', '--format', '--batch-file', '--print', '--print-to-file', '--compat-options'}
                 | _YTDLP_REFUSE | _YTDLP_WRITES)
# The `TYPES:` prefix of -o and -P, which yt-dlp reads in any case. Two characters
# at least, so a drive letter stays in the path.
_YTDLP_TYPES = re.compile(r'^([a-z_+,]{2,}):', re.IGNORECASE)


def _ytdlp_print_files(args):
    """The FILE of each `--print-to-file TEMPLATE FILE`, None for one that is
    missing. The words stay in `args`, so split_options still judges each."""
    files = []
    for i, arg in enumerate(args):
        name, joined, _ = arg.partition('=')
        if len(name) > len('--print') and '--print-to-file'.startswith(name):
            at = i + (1 if joined else 2)
            files.append(args[at] if at < len(args) else None)
    return files


def _ytdlp_under(folder, path):
    """Where yt-dlp puts `path` when `folder` is a `-P` folder."""
    path = os.path.expanduser(path)
    return from_folder(path, os.path.expanduser(folder))


def _ytdlp_literal(path):
    """True when yt-dlp uses `path` as written: it expands `$NAME` and `%NAME%`
    itself, even from a quoted word. A template field, `%(title)s`, passes."""
    return '$' not in path and not re.search(r'%[A-Za-z_][^%]*%', path)


def _ytdlp_ok(args):
    """Download into the write areas. An output template and a
    `--print-to-file` FILE are judged under each `-P` folder, where yt-dlp puts
    them. The options in _YTDLP_REFUSE prompt."""
    opts, _ = split_options(args, _YTDLP_VALUED, keeps_equals=True)
    home, typed, templates, written = '', [], [], []
    for name, value in opts:
        if name in _YTDLP_REFUSE:
            return False
        if name == '--compat-options' and {'all', 'allow-unsafe-ext'} & {v.strip() for v in value.lower().split(',')}:
            return False
        if name not in _YTDLP_WRITES:
            continue
        kind = None
        if name in _YTDLP_TEMPLATES or name in ('-P', '--paths'):
            match = _YTDLP_TYPES.match(value)
            if match:
                kind, value = match[1].lower(), value[match.end():]
        if name in _YTDLP_TEMPLATES:
            templates.append(value)
        elif name not in ('-P', '--paths'):
            written.append(value)
        elif kind in (None, 'home'):
            home = value
        else:
            typed.append(value)
    files = _ytdlp_print_files(args)
    if None in files or not all(map(_ytdlp_literal, [home, *typed, *templates, *written, *files])):
        return False
    folders = [home] + [_ytdlp_under(home, folder) for folder in typed]
    written += [folder for folder in folders if folder]
    written += [_ytdlp_under(folder, path) for folder in folders for path in templates + files if path != '-']
    return all(path == '-' or _writable(path) for path in written)


# --------------------------------------------------------------- awk ----------
_AWK_OPTIONS = {'-F', '-v', '--field-separator', '--assign'}
_REGEX_OPENERS = set('(,~!{};&|=?:\n')
# The regex pattern fails on an unescaped `/` inside brackets, since awks differ on whether it ends the regex.
_AWK_LITERALS = {'"': re.compile(r'"(?:\\.|[^"\\\n])*"'),
                 '/': re.compile(r'/(?:\\.|\[\^?\]?(?:\\.|\[:[a-z]+:\]|[^]\\/\n])*\]|[^/\\[\n])*/')}
# The text before a `/` ends in `]`, a whole name, or a whole number.
_AWK_VALUE_END = re.compile(r'(\]|(?<![\w.])(?:[A-Za-z_]\w*|(?:\d+\.)?\d+))[ \t]*\Z')
# The words a regex can directly follow, so a `/` after one is no sure division.
_AWK_KEYWORDS = {'print', 'printf', 'return', 'case', 'else', 'do', 'in', 'exit', 'getline', 'delete'}


def _blank_awk_literals(program):
    """Return the awk program with comments and string and regex literal
    contents removed, so a `|` or `>` inside "..." or /.../ isn't read as
    code, and line continuations joined, so one statement stays on one line.
    A `/` after one of _REGEX_OPENERS opens a regex, and any other is read as
    division. None where that reading could hide code: a backslash-newline
    that splits a word or ends a comment, a literal with no clear end, or an
    unsure "division" whose span to the next `/` holds `"`, `#`, `;`, `{` or
    `}`, or ends in one of _REGEX_OPENERS, since as a regex (`print /;/`,
    `print /,/`) it would hide or split code. A division is sure when it
    follows a value (`]`, a number, or a name outside _AWK_KEYWORDS) and no
    unsure one comes before it on its line."""
    # A backslash joins two halves of a word, but never extends a comment.
    if re.search(r'\w\\\n\w|#[^\n]*\\\n', program):
        return None
    program = program.replace('\\\n', ' ')
    out = []
    prev = ''
    i = 0
    unsure = False  # an unsure division earlier on this line
    while i < len(program):
        char = program[i]
        if char == '#':
            end = program.find('\n', i)
            i = len(program) if end < 0 else end
            continue
        if char == '"' or (char == '/' and (prev == '' or prev in _REGEX_OPENERS)):
            literal = _AWK_LITERALS[char].match(program, i)
            if not literal:
                return None
            out.append(char * 2)
            prev = char
            i = literal.end()
            continue
        if char == '/':
            value = _AWK_VALUE_END.search(''.join(out))
            if unsure or not value or value[1] in _AWK_KEYWORDS:
                unsure = True
                span = re.match(r'/([^/\n]*)/', program[i:])
                if span and (re.search(r'["#;{}]', span[1]) or span[1].rstrip()[-1:] in _REGEX_OPENERS):
                    return None
        if char == '\n':
            unsure = False
        out.append(char)
        if char == '\n' or not char.isspace():
            prev = char
        i += 1
    return ''.join(out)


def _input_wildcard_ok(operand):
    """True for an operand a program only reads that holds no wildcard, or
    holds one after literal text other than `-`, so no file name it matches
    can be read as an option."""
    return not any(mark in operand for mark in _WILDCARD_MARKS) or not operand.startswith(('-', *_WILDCARD_MARKS))


def _awk_ok(args):
    """Approve an awk program given on the command line that only reads input
    and prints to stdout. `system()`, a pipe to or from a command, `print >`
    to a file, and gawk's `@` (extensions, includes, indirect calls) prompt, as
    does every option besides -F and -v (-f program files, -i inplace). gawk
    opens a network connection for a `/inet/...` file name, so such an input
    file, every `getline <` (the file name can be built at run time), and ARGV or
    SYMTAB, which change the files read, prompt too. A
    wildcard may sit in an input file (_input_wildcard_ok); in an option or
    the program it prompts, since the matched names would shift what awk runs."""
    opts, positionals = split_options(args, _AWK_OPTIONS)
    if any(name not in _AWK_OPTIONS for name, _ in opts) or not positionals:
        return False
    if any(mark in word for word in [value for _, value in opts] + positionals[:1] for mark in _WILDCARD_MARKS):
        return False
    if not all(map(_input_wildcard_ok, positionals[1:])):
        return False
    code = _blank_awk_literals(positionals[0])
    if code is None or any(re.match(r'/inet[46]?/', operand) for operand in positionals[1:]):
        return False
    # A line ending in one of these carries its statement on to the next.
    code = re.sub(r'([,&|?:(])\s*\n', r'\1 ', code)
    return not (re.search(r'\bsystem\s*\(', code) or re.search(r'(?<!\|)\|(?!\|)', code)
                or re.search(r'\bprintf?\b[^;{}\n]*>', code) or re.search(r'\bgetline\b[^;{}\n]*<', code)
                or re.search(r'\b(ARGV|SYMTAB)\b', code) or '@' in code)


# --------------------------------------------------------------- find ---------
_FIND_WRITES = {'-fprint', '-fprint0', '-fprintf', '-fls'}


def _find_ok(args):
    """Search freely; an action that writes a file other than /dev/null
    prompts. An unquoted wildcard is read as written where no match of it can be
    an action (wildcards.quote_fixed_start_wildcards).

    `-delete` removes only what is at or under the starting points, the words
    ahead of the expression, which opens at `(`, `!` or a longer word starting
    with `-` (`-` alone and `!x` name files), so it passes when
    `rm -r` of all of them would (_rm_ok). A leading option leaves no
    starting point, and `rm -r` of nothing doesn't pass. `-follow` prompts,
    since it takes the search through links to places outside. So does a
    wildcard in a starting point as handed here, which bash may yet expand; the
    segment is judged again with trusted matches written out
    (wildcards.write_out_wildcards). The delete never counts as leading the
    command, since an `-exec` ahead of it can change what a folder holds, so a
    temp folder holding any repo prompts."""
    if '-delete' in args:
        starts = list(itertools.takewhile(
            lambda word: word not in ('(', '!') and (word == '-' or not word.startswith('-')), args))
        if '-follow' in args or any(map(has_wildcard, starts)) or not _rm_ok(['-r', '--', *starts], leads=False):
            return False
    return not any(a in _FIND_WRITES and not is_null_device(''.join(args[i + 1:i + 2]))
                   for i, a in enumerate(args))


# --------------------------------------------------------------- kill ---------
_JOB_SPEC = re.compile(r'^%(\d+|%|\+|-|\??\w+)$')


def _kill_ok(args):
    """Signal only this shell's own background jobs (`kill %1`) or processes
    this session started, or list signal names. A numeric PID is a Git Bash
    process number, so it is turned into its Windows PID and approved only
    when that process descends from this session's claude.exe, the proof
    `taskkill` uses (procs.is_own_descendant). Any other PID prompts."""
    if args[:1] in (['-l'], ['-L'], ['--list']):
        return True
    opts, targets = split_options(args, {'-s', '-n'})
    return bool(targets) and all(_JOB_SPEC.match(t) or _is_own_bash_pid(t) for t in targets)


def _is_own_bash_pid(target):
    if not target.isdigit():
        return False
    table = procs.git_bash_processes()
    entry = table.get(int(target))
    return entry is not None and procs.is_own_descendant(entry[1], bash_table=table)


# -------------------------------------------------------------- fsutil --------
_FSUTIL_READ_VERBS = {'diskfree', 'list', 'layout'}


def _fsutil_ok(args):
    """Approve fsutil's queries: `fsinfo`, any `query...` verb, and a few
    read-only verbs. Every other verb zeroes, resizes, or reconfigures
    something."""
    words = [a.lower() for a in args]
    if len(words) < 2 or words[0] == 'fsinfo':
        return True
    return words[1].startswith('query') or words[1] in _FSUTIL_READ_VERBS


# ------------------------------------------------------------- powercfg -------
# Every command `powercfg /?` lists, judged once, and `qh` (a query that
# includes hidden settings), which the help leaves out. These only print:
_POWERCFG_READ_COMMANDS = {
    'list', 'l', 'query', 'q', 'qh', 'queryaltitudes', 'qa', 'getactivescheme', 'aliases', 'availablesleepstates',
    'a', 'devicequery', 'lastwake', 'waketimers', 'requests', 'getsecuritydescriptor', '?', 'help',
}
_POWERCFG_VALUE_COMMANDS = {'setacvalueindex', 'setdcvalueindex'}
_POWERCFG_OVERLAYS = {f'overlay_scheme_{name}' for name in ('current', 'high', 'max', 'min', 'none')}
# Prompt for everything else, each for what it does:
#   setacvalueindex, setdcvalueindex outside the current plan's processor settings   can turn off the
#                                    password on wake, or change what sleep, the lid and the buttons do
#   setactive, s to another plan     switches every setting at once, those included
#   change, x, hibernate, h          change sleep and hibernate behavior
#   delete, d, deletesetting         delete a plan or a setting
#   changename, duplicatescheme, import                  edit the set of plans
#   setsecuritydescriptor            changes who may change power settings
#   deviceenablewake, devicedisablewake, requestsoverride   change how devices and programs affect
#                                    sleep
#   powerthrottling other than list, or disable and reset of one named program   not a documented form
#   export, energy, batteryreport, sleepstudy, srumutil, systemsleepdiagnostics, systempowerreport,
#   provisioningxml, pxml            write a file


def _powercfg_switch(word):
    """The lowercase name of a `/x`, `-x`, or `//x` switch, or None."""
    match = re.match(r'(?://?|-)([a-z]+|\?)$', word.lower())
    return match[1] if match else None


def _powercfg_ok(args):
    """Approve powercfg's lookups, and tuning the processor settings of the
    current plan: `/setacvalueindex` or `/setdcvalueindex` with `SCHEME_CURRENT
    SUB_PROCESSOR <setting> <number>`, and `/setactive SCHEME_CURRENT` to apply
    it. Those change only speed, heat and battery use on this machine, and
    setting the old number back undoes them.

    Also approve `/powerthrottling list`, and `/powerthrottling disable` or
    `reset` naming one program with `/path <file>` or `/pfn <package>`. That
    changes only that program's speed and battery use, and `reset` undoes
    `disable`.

    Also approve `/overlaysetactive` with one built-in `OVERLAY_SCHEME_*` name.
    It moves the Windows power mode slider on this machine, which changes only
    speed and battery use, and setting the old mode again undoes it. `powercfg /?`
    leaves this command out.

    A command or option may be spelled `/x`, `-x`, or `//x` (Git Bash's way to
    pass `/x`). A Git Bash call spelling a switch `/x` is blocked before it gets
    here (blocks.json)."""
    if not args:
        return False
    command, rest = _powercfg_switch(args[0]), [a.lower() for a in args[1:]]
    if command in _POWERCFG_READ_COMMANDS:
        return True
    if command == 'powerthrottling':
        if rest == ['list']:
            return True
        return (len(rest) == 3 and rest[0] in ('disable', 'reset')
                and _powercfg_switch(rest[1]) in ('path', 'pfn'))
    if command == 'overlaysetactive':
        return len(rest) == 1 and rest[0] in _POWERCFG_OVERLAYS
    if command in ('setactive', 's'):
        return rest == ['scheme_current']
    return (command in _POWERCFG_VALUE_COMMANDS and len(rest) == 4
            and rest[:2] == ['scheme_current', 'sub_processor'] and rest[3].isdigit())


# --------------------------------------------------------------- snyk ---------
_SNYK_COMMANDS = {('test',), ('sbom',), ('version',), ('help',), ('code', 'test'),
                  ('container', 'test'), ('iac', 'test')}
_SNYK_OUTPUTS = {'--json-file-output', '--sarif-file-output'}
# Each names a program or build script snyk runs.
_SNYK_REFUSE = {'--command', '--init-script'}


def _snyk_ok(args):
    """Approve the scans. `auth` and `config` change the account setup and
    `monitor` uploads a project snapshot, so they prompt. The command words
    must come first: snyk reads `--org test` as an option with a value, so a
    command after an option can't be told apart from that option's value."""
    opts, positionals = split_options(args, _SNYK_REFUSE)
    if any(name in _SNYK_REFUSE for name, _ in opts):
        return False
    if not all(_writable(value) for name, value in opts if name in _SNYK_OUTPUTS):
        return False
    if not positionals:
        return True
    return tuple(args[:1]) in _SNYK_COMMANDS or tuple(args[:2]) in _SNYK_COMMANDS


# ------------------------------------------------------- trivy, grype ---------
_TRIVY_COMMANDS = {'image', 'i', 'filesystem', 'fs', 'rootfs', 'repository', 'repo', 'config',
                   'conf', 'sbom', 'vm', 'kubernetes', 'k8s', 'convert', 'version', 'help'}
_TRIVY_VALUED = {'-o', '-f', '-t', '-s', '-c', '--output', '--format', '--template', '--severity',
                 '--cache-dir', '--scanners', '--timeout', '--config'}


def _trivy_ok(args):
    """Approve the scans, with any output file in the write areas. `plugin`,
    `module`, `server`, `registry`, and `clean` prompt, as does an output
    handed to a plugin (`-o plugin=...`) and a named config file, which can
    set the output path. A config file trivy loads from the working directory
    on its own (trivy.yaml) is an accepted gap."""
    opts, positionals = split_options(args, _TRIVY_VALUED)
    for name, value in opts:
        if name in ('-c', '--config'):
            return False
        if name in ('-o', '--output') and ('=' in value or not _writable(value)):
            return False
        if name == '--cache-dir' and not _writable(value):
            return False
    return not positionals or positionals[0] in _TRIVY_COMMANDS


def _grype_ok(args):
    """Approve the scans, with any output file in the write areas. A named
    config file prompts, since it can set the output path; one grype loads
    from the working directory on its own (.grype.yaml) is an accepted gap."""
    opts, _ = split_options(args, {'-o', '--output', '--file', '-c', '--config'})
    for name, value in opts:
        if name in ('-c', '--config'):
            return False
        if name == '--file' and not _writable(value):
            return False
        if name in ('-o', '--output') and '=' in value and not _writable(value.split('=', 1)[1]):
            return False
    return True


# --------------------------------------------------------------- claude -------
_CLAUDE_REFUSE = {'--dangerously-skip-permissions', '--allow-dangerously-skip-permissions',
                  '--allowedTools', '--allowed-tools', '--settings', '--mcp-config', '--plugin-dir',
                  '--permission-prompt-tool'}
# Every subcommand `claude --help`, `claude <subcommand> --help` and the CLI reference list, judged once.
# Approved in any form (their --help lists no flag that writes or follows; `auto-mode critique`
# makes one model call and changes nothing):
_CLAUDE_READ_COMMANDS = {
    ('doctor',), ('logs',), ('auth', 'status'), ('daemon', 'status'),
    ('auto-mode', 'config'), ('auto-mode', 'defaults'), ('auto-mode', 'critique'),
    ('mcp', 'list'), ('mcp', 'get'),
    ('plugin', 'list'), ('plugin', 'details'), ('plugin', 'validate'), ('plugin', 'marketplace', 'list'),
}
# Approved only with the flag that makes them safe, given bare, and no flag outside the listed set, so any
# flag not seen prompts. Each maps to (that flag, the flags allowed).
# `--dry-run` turns these into a preview; the others are those their --help pages list as selecting what to
# preview (`--all` for purge, `-m` and `--remote` for tag), so `--yes`, `--push` and `--force` prompt:
_CLAUDE_PREVIEW_FLAGS = {'--dry-run', '--all', '-m', '--message', '--remote'}
# `daemon stop --keep-workers` (and `--any`, which adds a transient daemon) leaves the detached sessions
# running and the supervisor restarts on demand, so the effect is local and recoverable; without
# `--keep-workers` it terminates every background session:
_CLAUDE_FLAG_GATED = {
    ('import',): ('--dry-run', _CLAUDE_PREVIEW_FLAGS),
    ('purge',): ('--dry-run', _CLAUDE_PREVIEW_FLAGS),
    ('plugin', 'tag'): ('--dry-run', _CLAUDE_PREVIEW_FLAGS),
    ('daemon', 'stop'): ('--keep-workers', {'--keep-workers', '--any'}),
}
# Approved unless the flag that makes them write is present:
_CLAUDE_READ_UNLESS_FLAG = {('plugin', 'configure'): '--values-stdin'}
# `agents` lists sessions with `--json` and opens the dispatching agent view without it:
_CLAUDE_AGENTS_LIST_FLAGS = {'--json', '--all', '--cwd'}
# Approved with one session id and no flag (`rm` also with `--discard-unpushed`, as
# _discards_only_commits says). The conversation is kept, and a session stopped or restarted
# mid-task can recover. `rm` keeps the conversation too, and Claude Code refuses to delete a worktree
# holding unpushed or uncommitted work unless a flag says to.
# Gitignored files in that worktree go with it, the accepted loss for anything in a Git work tree.
# Through `xargs`, `stop` and `kill` also take unseen ids (REVERSIBLE_FOR_UNSEEN_ARGS in approve.py).
# `respawn --all` restarts every running session, so blocks.json blocks it:
_CLAUDE_ONE_ID_COMMANDS = {'stop', 'kill', 'respawn', 'rm'}
# Prompt for every other subcommand, each for what it does:
#   agents without --json, attach          interactive views that dispatch or drive sessions
#   auth login|logout, setup-token          sign in or out, or mint a credential
#   auto-mode reset                         writes the user settings file
#   install, update|upgrade                 replace the Claude binary
#   mcp add*|remove|login|logout|serve|reset-project-choices   change MCP config or run a server
#   plugin install|uninstall|update|enable|disable|init|prune|restore-set-aside|configure --values-stdin|
#     marketplace add|remove|update|test|eval|tag                change or run the code Claude loads
#                                           (an install or update from a `trusted_marketplaces`
#                                           marketplace is approved)
#   daemon run|stop without --keep-workers|logs|uninstall, gateway, remote-control|rc, self-hosted-runner
#                                           start, stop or expose a server, or never exit
#                                           (the exact `daemon stop --help|-h` is approved, below)
#   import, purge, plugin tag without --dry-run   write or delete
#   ultrareview                             a billed cloud review the user starts deliberately
# `--help` is approved only for these pages, besides the read-only subcommands above: several
# subcommands parse their own arguments, so `claude rm <id> --help` could remove the session, and
# only `claude <page> --help`, with nothing between the page and the flag, is trusted to just print.
# `plugin enable` and the nested aliases are listed as sharing their group's help handling, unrun.
# `daemon stop --help` is trusted to just print, unrun, by Russell's decision. It is matched as the exact
# call, flag last: the page match below ignores where the flag sits.
_CLAUDE_EXACT_HELP = (['daemon', 'stop', '--help'], ['daemon', 'stop', '-h'])
_CLAUDE_HELP_PAGES = (
    {(name,) for name in (
        'agents', 'attach', 'auth', 'auto-mode', 'daemon', 'gateway', 'import', 'install',
        'mcp', 'plugin', 'purge', 'remote-control', 'respawn', 'rm', 'self-hosted-runner', 'setup-token',
        'stop', 'ultrareview', 'update')}
    | {(group, sub) for group, subs in {
        'auth': ('login', 'logout'),
        'auto-mode': ('reset',),
        'mcp': ('serve', 'login', 'logout', 'add', 'add-json', 'add-from-claude-desktop', 'remove',
                'reset-project-choices'),
        'plugin': ('marketplace', 'tag', 'test', 'configure', 'prune', 'autoremove', 'eval', 'install',
                   'i', 'uninstall', 'remove', 'update', 'enable', 'disable', 'init', 'new',
                   'restore-set-aside'),
    }.items() for sub in subs}
    | {('plugin', 'marketplace', sub) for sub in ('add', 'remove', 'rm', 'update')})
_CLAUDE_VALUED = {'--permission-mode', '--output-format', '--input-format', '--model', '--fallback-model',
                  '--system-prompt', '--append-system-prompt', '--max-turns', '--resume', '-r',
                  '--session-id', '--add-dir', '--agents', '--name', '--title', '--cwd', '--label', '--profile'}


def plugin_marketplace_call(args):
    """(subcommand, marketplace) for a `claude` call that installs or updates from a named marketplace,
    given its words after the program: `plugin marketplace update <name>`, or `plugin install|i|update
    <plugin>@<name>` with an optional `--scope`/`-s`, each with an optional `--json`. The subcommand is
    `'marketplace update'`, `'install'` (for `i` too) or `'update'`. None for any other call, so one
    with no name, or with a flag such as `--yes` or `--accept-command` that accepts a marketplace's own
    install command, is not one this reads."""
    if args[:1] not in (['plugin'], ['plugins']):
        return None
    if args[1:3] == ['marketplace', 'update']:
        subcommand, rest, valued = 'marketplace update', args[3:], ()
    elif args[1:2] in (['install'], ['i'], ['update']):
        subcommand = 'update' if args[1] == 'update' else 'install'
        rest, valued = args[2:], ('-s', '--scope')
    else:
        return None
    names = []
    words = iter(rest)
    for word in words:
        if word in valued:
            next(words, None)
        elif word.startswith('-'):
            if word != '--json' and not (valued and word.startswith('--scope=')):
                return None
        else:
            names.append(word)
    if len(names) != 1:
        return None
    marketplace = names[0].partition('@')[2] if valued else names[0]
    return (subcommand, marketplace) if marketplace else None


_CLAUDE_JOB_ID = re.compile(r'[0-9a-f]{8}')
_CLAUDE_DISCARD_VALUE = re.compile(r'([0-9a-f]{40})@[0-9a-f]{32}')


_segments = []
# The `test` operators that only look at a path. `-v` stays out, since
# it can run text as code (evaluated.py).
_FILE_CHECKS = {'-e', '-f', '-d', '-s', '-r', '-w', '-x', '-L', '-h'}


def note_lead_segment(segments):
    """Hold every segment of the command, for _leads_command."""
    global _segments
    _segments = list(segments)


def _segment_words(segment):
    """The call's words, without its redirections or a wrapper in wrappers.LEAD_WRAPPERS."""
    return without_wrappers(bash_words((strip_redirections(segment) or '').strip()) or [], LEAD_WRAPPERS)


def _is_file_check(segment):
    """True for `test` or `[ ]` of one _FILE_CHECKS operator on one path, `!`
    allowed. It is read as written, so a redirection, substitution or wildcard
    fails it."""
    text = segment.strip().removeprefix('! ')
    if text.startswith('[ ') and text.endswith(' ]'):
        text = 'test ' + text[2:-2]
    words = literal_words(text) or []
    if words[:2] == ['test', '!']:
        del words[1]
    return len(words) == 3 and words[0] == 'test' and words[1] in _FILE_CHECKS


def _leads_command(program, args, once, after_sleeps=False, is_call=None):
    """True when `program args` is the first call of the command that could
    change a file and no later segment's words match the pattern `once`, since
    that later call could have the same words and would run on files the hook
    never read. Case is ignored, as it is for the program name, and a segment
    whose words can't be read is searched as written.

    Only segments that change nothing and print nothing, a `time` report on
    stderr aside, may come first: file
    checks (_is_file_check), and with `after_sleeps`, `sleep` segments of plain
    times. A wrapper in wrappers.LEAD_WRAPPERS around the call is read past.
    On another computer the hook reads none of the files, so no call leads.
    `is_call`, given the call's words, replaces the match on `program args`."""
    if on_another_computer() or not _segments:
        return False
    first, later = _segments[0], _segments[1:]
    while later:
        words = _segment_words(first)
        slept = (after_sleeps and words[:1] == ['sleep']
                 and all(re.fullmatch(r'[0-9]+[smhd]?', time) for time in words[1:]))
        if not (slept or _is_file_check(first)):
            break
        first, later = later[0], later[1:]
    words = _segment_words(first)
    if is_call is None:
        def is_call(words):
            return bool(words) and checked_program(os.path.basename(words[0])) == program and words[1:] == args
    if not is_call(words):
        return False
    for segment in later:
        words = bash_words((strip_redirections(segment) or '').strip())
        if re.search(once, segment if words is None else ' '.join(words), re.IGNORECASE):
            return False
    return True


def basetemp_delete_leads():
    """True when the pytest call naming `--basetemp` leads the command
    (_leads_command), as a standalone `rm` of that folder would."""
    return _leads_command(None, None, '--basetemp', is_call=lambda words: any(
        word.partition('=')[0] == '--basetemp' for word in words))


def _discards_only_commits(job, value):
    """True when `claude rm <job> --discard-unpushed <commit>@<worktree-id>`
    can lose nothing but commits that `git branch <name> <commit>` brings back
    until git prunes them, the loss `git branch -D` is approved with. Read live
    from the job's record and its worktree:

    - the worktree is a linked one, checked out at the commit the call names
    - nothing only the worktree has (checks.holds_no_local_work), since that
      goes with it
    - the job's branch, if it still exists, holds no commit the named one lacks

    Ignored files go with the worktree, as under a plain `claude rm`, and so
    does its HEAD reflog, which lists only commits HEAD has already left."""
    commit = _CLAUDE_DISCARD_VALUE.fullmatch(value)
    if not commit or not _CLAUDE_JOB_ID.fullmatch(job):
        return False
    try:
        with open(os.path.join(_claude_dir(), 'jobs', job, 'state.json'), encoding='utf-8') as f:
            record = json.load(f)
        folder, branch = record['worktreePath'], record['worktreeBranch']
    except (OSError, ValueError, KeyError, TypeError):
        return False
    if not (isinstance(folder, str) and isinstance(branch, str) and os.path.isabs(folder) and branch):
        return False
    # git runs the programs a repository's own config names while it reads (checks.py).
    if not (is_path_within_cwd(folder) or is_in_trusted_location(folder)):
        return False
    found = (_git_read(folder, 'rev-parse', '--show-toplevel', '--absolute-git-dir', 'HEAD') or '').splitlines()
    if len(found) != 3:
        return False
    top, git_dir, head = found
    if (os.path.realpath(top) != os.path.realpath(folder) or head != commit[1]
            or os.path.basename(os.path.dirname(os.path.normpath(git_dir))) != 'worktrees'
            or not holds_no_local_work(folder, git_dir)):
        return False
    ref = f'refs/heads/{branch}'
    held = _git_read(folder, 'for-each-ref', '--format=%(refname)', ref)
    return held is not None and (ref not in held.splitlines()
                                 or _is_ancestor(folder, ref, commit[1]))


def is_claude_read(args):
    """True when `claude args` only reads: `--version`, `--help`, or a
    subcommand the tables above approve because it changes nothing."""
    return _claude_ok(args, reads_only=True)


def _claude_ok(args, reads_only=False):
    """Approve a Claude Code call that keeps its permission checks: `--version`
    and the like, or a subcommand the tables above approve. `plugins` is read
    as `plugin`. The skip flags, a granted tool list, a settings, MCP, or plugin
    source, a prompt tool, any permission mode but `default` or `plan`, a prompt
    for a new session, and every other subcommand prompt. A `--debug-file`
    outside the write areas prompts, since the log could land in a shell startup
    or settings file. `enforce.py` blocks some session-starting forms before this
    rule sees them. With `reads_only`, the forms that change something are
    refused too."""
    trusted = get_config().get('trusted_marketplaces')
    call = plugin_marketplace_call(args)
    if not reads_only and isinstance(trusted, list) and call and call[1] in trusted:
        return True
    if not reads_only and len(args) == 4 and args[0] == 'rm' and args[2] == '--discard-unpushed':
        # An earlier segment could put a file in the worktree after this check.
        return (_leads_command('claude', args, r'--discard-unpushed')
                and _discards_only_commits(args[1], args[3]))
    # Read from the raw args: as a valued option, split_options would take `--debug` for its prefix.
    for flag, value in zip(args, args[1:] + ['']):
        name, eq, joined = flag.partition('=')
        if name == '--debug-file' and not _writable(joined if eq else value):
            return False
    opts, positionals = split_options(args, _CLAUDE_REFUSE | _CLAUDE_VALUED)
    names = {name for name, _ in opts}
    for name, value in opts:
        if name in _CLAUDE_REFUSE:
            return False
        if name == '--permission-mode' and value not in ('default', 'plan'):
            return False
    if args in _CLAUDE_EXACT_HELP:
        return True
    if not positionals:
        # With no flag that only prints, this opens a session.
        return not reads_only or bool(names) and names <= {'--version', '-v', '--help', '-h'}
    words = tuple('plugin' if p == 'plugins' else p for p in positionals[:1]) + tuple(positionals[1:])
    if len(opts) == 1 and names <= {'--help', '-h'} and words in _CLAUDE_HELP_PAGES:
        return True
    if any(words[:n] in _CLAUDE_READ_COMMANDS for n in (1, 2, 3)):
        return True
    if words[0] in _CLAUDE_ONE_ID_COMMANDS:
        # A word after `--` lands in `words`, so `respawn -- --all` must not pass as an id.
        return not reads_only and len(words) == 2 and not opts and not words[1].startswith('-')
    gated = next((_CLAUDE_FLAG_GATED[words[:n]] for n in (1, 2) if words[:n] in _CLAUDE_FLAG_GATED), None)
    if gated:
        required, allowed = gated
        # Only a `--dry-run` preview reads; any other gated form still changes something.
        if reads_only and required != '--dry-run':
            return False
        return required in names and names <= allowed and all(value == '' for name, value in opts if name == required)
    if words[:2] in _CLAUDE_READ_UNLESS_FLAG:
        return _CLAUDE_READ_UNLESS_FLAG[words[:2]] not in names
    if words[:1] == ('agents',):
        return len(words) == 1 and '--json' in names and names <= _CLAUDE_AGENTS_LIST_FLAGS
    return False


# ----------------------------------------------------------------- npx -------
def _npx_ok(args):
    """Approve `npx [--yes] <package> ...` for the packages
    commands.is_runner_package_safe passes, and `npx --version`. Every other
    package, and every npx option (`-p`, `-c`, `--package`), prompts."""
    if args in (['--version'], ['-v']):
        return True
    while args[:1] in (['--yes'], ['-y']):
        args = args[1:]
    return is_runner_package_safe(args)


# --------------------------------------------------------- date, hostname -----
def _date_ok(args, refused=('-s', '--set')):
    """Show the date. `-s`/`--set` and a bare MMDDhhmm argument set the clock,
    so they prompt; a `+FORMAT` argument is fine."""
    args = [a for a in args if not a.startswith('-I')]
    opts, positionals = split_options(args, {'-d', '-f', '-r', '-s', '--date', '--file', '--reference', '--set'})
    if any(name in refused for name, _ in opts):
        return False
    return all(p.startswith('+') for p in positionals)


def _hostname_ok(args):
    """Show the host name. A new name or a name file sets it, so it prompts."""
    opts, positionals = split_options(args, {'-F', '--file'}, {'--boot'})
    return not positionals and not any(name in ('-F', '--file', '-b', '--boot') for name, _ in opts)


# ----------------------------------------------------------------- ssh -------
_SSH_SWITCHES = frozenset({'-4', '-6', '-a', '-C', '-k', '-n', '-q', '-T', '-v', '-x'})
_SSH_SETTINGS = {
    'batchmode': r'yes|no',
    'identitiesonly': r'yes|no',
    'connecttimeout': r'[0-9]+',
    'connectionattempts': r'[0-9]+',
    'serveraliveinterval': r'[0-9]+',
    'serveralivecountmax': r'[0-9]+',
    'stricthostkeychecking': r'yes|accept-new',
}
# These accept whatever host key answers, so they pass only for a destination in
# LOOPBACK_HOSTS, where no network lies between for an impostor to sit on.
# A forwarded port on such a name (`ssh -L`, a VM or a container) does lead
# elsewhere; that risk is accepted, since the command that sets the forward up is judged on its own.
# `off` is ssh's other word for `no`. For those destinations the known-hosts
# file may also be a scratch file (`_plain_scratch_path`), so a saved host key
# stays in scratch space, as a line that can be removed; `/dev/null` drops it.
# A command can first link the scratch file's name to
# another file, and ssh then adds the key line to that other file. That risk is
# accepted, since the line can be removed.
_SSH_LOOPBACK_SETTINGS = {
    'stricthostkeychecking': r'yes|accept-new|no|off',
    'userknownhostsfile': r'/dev/null',
}
# What the remote command may report, each with the check its arguments need.
_SSH_REPORTS = {
    'hostname': _hostname_ok,
    'uname': lambda args: True,
    'uptime': lambda args: True,
    'whoami': lambda args: True,
    # Ends the remote shell, with a status when one is given.
    'exit': lambda args: len(args) <= 1 and all(re.fullmatch(r'[0-9]+', a) for a in args),
    # -f and -r print or probe a file on the remote machine.
    'date': lambda args: _date_ok(args, refused=('-s', '--set', '-f', '--file', '-r', '--reference')),
}


def _is_loopback(destination):
    return destination.rpartition('@')[2] in LOOPBACK_HOSTS


def _ssh_option_ok(name, value, loopback):
    if name in _SSH_SWITCHES:
        return True
    if name == '-i':
        # A network path can send the Windows sign-in to that server, and ssh
        # fills in `${NAME}` here itself, which could make one.
        return '$' not in value and _is_local_file(value)
    if name == '-p':
        return re.fullmatch(r'[0-9]+', value) is not None
    if name == '-o':
        key, _, setting = value.partition('=')
        if loopback and key.lower() == 'userknownhostsfile' and _plain_scratch_path(setting):
            return True
        forms = {**_SSH_SETTINGS, **_SSH_LOOPBACK_SETTINGS} if loopback else _SSH_SETTINGS
        form = forms.get(key.lower())
        return form is not None and re.fullmatch(form, setting) is not None
    return False


def _ssh_ok(args):
    """Approve `ssh -V`, and `ssh [options] [user@]host <remote command>`.

    The options that pass shape how the connection is made: the switches in
    `_SSH_SWITCHES`, `-i` naming a local file with no `$` in the path, `-p`, and the `-o` settings in
    `_SSH_SETTINGS`, plus those in `_SSH_LOOPBACK_SETTINGS` when the host is
    this computer by a name in `LOOPBACK_HOSTS`, where `UserKnownHostsFile` may
    also name a `.tmp` file. Otherwise a new host's key lands in known_hosts, a
    line that can be removed. Every other option prompts: `-A`, `-X`, `-Y` and `-K` hand the
    remote machine your keys, display or credentials; `-L`, `-R`, `-D`, `-W`,
    `-w` and `-J` forward traffic or jump hosts; `-F` and `-I` load a config or
    library, and `-o` settings such as ProxyCommand run a local program; `-f`,
    `-N`, `-M`, `-S`, `-O` and `-s` leave a connection or control one;
    `-E` writes a file; `-t` opens a terminal; `-b`, `-B`, `-c`, `-e`, `-g`,
    `-G`, `-m`, `-P`, `-Q` and `-y` are unneeded for a report, as is `-l`
    beside `user@host`.

    On one of the user's own computers, named in the `trusted_ssh_hosts` config,
    ssh_hosts.py judges the remote command and its stdin. On any other host the
    remote command is a report, and ssh gets no stdin (another spelling of a
    listed computer is blocked, see ssh_hosts.listed_spelling):

    ssh sends whatever it reads on stdin to the host, so the ssh call must lead
    the command (_leads_command, with `after_sleeps`), and no later segment may
    name ssh: then no pipe feeds it. A redirection into it is refused before any
    checker runs.

    The remote command is required, since without one the remote shell runs
    whatever arrives on stdin. It is the words after the host joined by spaces,
    as ssh sends them, and the remote shell may be sh, cmd or PowerShell, so it
    holds only letters, digits, spaces, `-` and the separators `;`, `&&` and
    `||`, which leaves nothing any of them could expand or quote differently.
    Each part is a report in `_SSH_REPORTS`. Options go before the host; a `-`
    word directly after the host prompts, since ssh would read it as its own.

    ~/.ssh/config still applies, as your own setting."""
    if args == ['-V']:
        return True
    opts, operands = ssh_hosts.split_ssh_args(args)
    loopback = bool(operands) and _is_loopback(operands[0])
    if not all(_ssh_option_ok(name, value, loopback) for name, value in opts):
        return False
    if len(operands) < 2 or operands[1].startswith('-'):
        return False
    if not ssh_hosts.is_destination(operands[0]):
        return False
    remote = ' '.join(operands[1:])
    if ssh_hosts.is_own(operands[0]):
        # -n would keep the question off ssh's stdin.
        options = [word for name, value in opts if name != '-n' for word in (name, value) if word]
        return ssh_hosts.is_remote_command_ok(remote, (*options, operands[0]))
    if not _leads_command('ssh', args, r'(?<![-.\w])ssh(?![-\w])', after_sleeps=True):
        return False
    if not re.fullmatch(r'[A-Za-z0-9 ;&|-]+', remote):
        return False
    for part in re.split(r';|&&|\|\|', remote):
        words = part.split()
        if not words or '&' in part or '|' in part:
            return False
        if words[0] not in _SSH_REPORTS or not _SSH_REPORTS[words[0]](words[1:]):
            return False
    return True


# ----------------------------------------------------------------- scp -------
# `-O` copies through the scp program on the other computer, for one with no sftp server.
_SCP_SWITCHES = frozenset({'-4', '-6', '-B', '-C', '-O', '-p', '-q', '-r', '-v'})
# A file on this computer named with a drive letter, which scp reads as a host name.
_DRIVE_PATH = re.compile(r'[A-Za-z]:[/\\]')


def _scp_option_ok(name, value, loopback):
    if name in _SCP_SWITCHES:
        return True
    if name in ('-P', '-l'):
        return re.fullmatch(r'[0-9]+', value) is not None
    return name in ('-i', '-o') and _ssh_option_ok(name, value, loopback)


def _is_scp_local_path(word):
    """True when scp reads `word` as one file on this computer, as written:
    a `:` would make it a host, scp may expand a quoted wildcard itself, and it
    opens a quoted `~` as a folder of that name."""
    return (_is_local_file(word) and not word.startswith('~') and not set(word) & set(':$*?[')
            and not has_parent_part(word))


def _is_cp_ok(command):
    """True when `command`, a `cp`, would run unasked here as a call of its own.
    A block is recorded for hook.py to deny with."""
    from .enforce import enforce_bash  # late: enforce imports this module
    reason = enforce_bash(command)
    if reason:
        record_block_reason(reason)
        return False
    return check_cwd_file_command(command, 'cp')


def _block_scratch_copy_to_home(sources, names, host, remote_dest):
    """Record a block for a refused copy of `.tmp/` files that would create
    something directly in the home folder or a drive root on `host`, naming
    `.tmp/` there. `stray_root_entry` says what counts, read from this
    computer's disk. A destination ending in `/` names a folder already there,
    and a block the copy already earned keeps its own reason."""
    if get_block_reason() or remote_dest.endswith('/') or not all(map(names_scratch_file, sources)):
        return
    home = os.path.expanduser('~')
    target = os.path.normpath(os.path.join(home, remote_dest))
    targets = [os.path.join(home, name) for name in names] if is_same_folder(target, home) else [target]
    if not any((entry := stray_root_entry(path)) and is_same_folder(entry, path) for path in targets):
        return
    landed = ', '.join(f'`.tmp/{name}`' for name in names)
    record_block_reason(
        f'BLOCKED: this scp names something directly in the home folder or a drive root on {host} that is not '
        'there on this computer, so it would likely be new. '
        f'Copy scratch files to `{host}:.tmp/` instead, which lands as {landed}, and use that path in later '
        f'commands. (`ssh {host} mkdir -p .tmp` makes the folder if it is missing.) A file that has to be at the '
        'path you named is copied to `.tmp/` there and then moved with `ssh`.')


def _scp_ok(args):
    """Approve `scp` copying files to or from one of your own computers, named in
    the `trusted_ssh_hosts` config, where only you see what changed.

    The copy is judged as two `cp` commands, one on each computer, so a rule for
    `cp` holds for scp too: here by _is_cp_ok, and on the other computer by
    ssh_hosts.is_remote_command_ok. Each `cp` needs a place to stand in for the
    far end, one `cp` may read and write: `.tmp` there, and here a folder in
    system temp that doesn't exist, so nothing in it bears on the decision.
    With `-r`, both are `cp -r`. A link inside a copied folder is followed, as
    `cp -rL` follows it, and neither check reads inside the folder.

    A file on this computer named with a drive letter (`C:/x`) is BLOCKed,
    naming the `/c/x` form: scp reads the letter as a host name, so the copy
    would fail.

    A refused copy of `.tmp/` files that would create something new in the home
    folder or a drive root there is BLOCKed, naming `.tmp/` there
    (_block_scratch_copy_to_home).

    The options that pass are `-i` and `-o`, judged as `_ssh_ok` judges them
    (the loopback settings need every far end to be in `LOOPBACK_HOSTS`),
    `-P`, `-l` and `_SCP_SWITCHES`. The rest prompt: `-o ProxyCommand`, `-S` and `-D` run a
    program; `-F` loads a config; `-J`, `-R` and `-3` reach other hosts; `-A`
    hands over your keys; `-T`
    drops the check on the names a server sends; `-c`, `-s` and `-X` are
    unneeded."""
    # scp reads a `-` word after the first file as one more file, so `-i key`
    # there would send the key.
    opts, operands = split_options(args, {'-i', '-o', '-P', '-l', '-c', '-D', '-F', '-J', '-S', '-X'}, options_first=True)
    far_hosts = [word.partition(':')[0] for word in operands if ':' in word and not _DRIVE_PATH.match(word)]
    loopback = bool(far_hosts) and all(map(_is_loopback, far_hosts))
    if (len(operands) < 2 or any(word.startswith('-') for word in operands)
            or not all(_scp_option_ok(name, value, loopback) for name, value in opts)):
        return False
    drive = next((word for word in operands if _DRIVE_PATH.match(word)), None)
    if drive:
        path = drive[2:].replace('\\', '/')
        record_block_reason(f'BLOCKED: scp reads the `{drive[:2]}` of `{drive}` as the name of another computer. '
                            f'Write the path on this computer as `/{drive[0].lower()}{path}`.')
        return False
    *sources, dest = operands
    # ssh gives scp's other options another meaning, or doesn't need them to connect.
    connection = [word for name, value in opts if name in ('-i', '-o', '-P') for word in (name.lower(), value)]
    # A folder written `out/` is still copied under the name `out`.
    names = [os.path.basename((source.partition(':')[2] or source).replace('\\', '/').rstrip('/')) for source in sources]
    cp = ['cp', '-r'] if any(name == '-r' for name, _ in opts) else ['cp']
    far_end = tempfile.gettempdir().replace('\\', '/') + '/.tmp/scp-far-end'
    remote_dest = ssh_hosts.scp_remote_path(dest)
    if remote_dest is not None:
        host = dest.partition(':')[0]
        if not (all(map(_is_scp_local_path, sources)) and _is_cp_ok(shlex.join([*cp, '--', *sources, f'{far_end}/']))):
            return False
        far_cp = shlex.join([*cp, '--', *(f'.tmp/{name}' for name in names), remote_dest or '.'])
        if ssh_hosts.is_remote_command_ok(far_cp, (*connection, host)):
            return True
        _block_scratch_copy_to_home(sources, names, host, remote_dest)
        return False
    by_host = {}
    for source in sources:
        by_host.setdefault(source.partition(':')[0], []).append(ssh_hosts.scp_remote_path(source))
    return (all(map(all, by_host.values())) and _is_scp_local_path(dest)
            and _is_cp_ok(shlex.join([*cp, '--', *(f'{far_end}/{name}' for name in names), dest]))
            and all(ssh_hosts.is_remote_command_ok(shlex.join([*cp, '--', *paths, '.tmp/']), (*connection, host))
                    for host, paths in by_host.items()))


# ----------------------------------------------------------------- setx -------
# The settings of this repo's plugins that tune how the drainer and the browser
# run, each mapped to the values it takes. A change stays in the user's own
# environment and is undone by setting the old value again. A variable that
# holds a credential, or that switches a send or safety check, stays out.
_SETX_NAME = r"[A-Za-z0-9][A-Za-z0-9 ()._:@&'-]{0,63}"
_SETX_TUNING_VARIABLES = {
    'DRAINER_TARGET_REVIEWABLE': r'[0-9]{1,2}',
    'DRAINER_SELF_NAME': _SETX_NAME,
    'DRAINER_TEAMS_WATCHED_TEAM_ID': _SETX_NAME,
    'DRAINER_TEAMS_WATCHED_TEAM_NAME': _SETX_NAME,
    'BROWSER_CHAUFFEUR_AGENT': _SETX_NAME,
    # The browser's three have floors: a low value closes tabs that are in use,
    # or cuts off ordinary scripts.
    'BROWSER_CHAUFFEUR_MAX_TABS': r'[1-9][0-9]',  # 10 or more
    'BROWSER_CHAUFFEUR_TAB_TTL': r'[1-9][0-9]{4,6}',  # seconds, 10000 or more
    'BROWSER_CHAUFFEUR_SCRIPT_TIMEOUT_MS': r'[3-9][0-9]{5}|[1-9][0-9]{6,7}',  # 5 minutes or more
}


def _setx_ok(args):
    """Approve `setx <tuning variable> <value>`, the value in that variable's form.

    Every other call prompts: another variable can hold something (`PATH`) whose
    old value is lost once overwritten or cut off at 1024 characters, `/M` sets
    it for every user, `/S /U /P` reach another computer, `/K` and `/F` copy a
    value read from the registry or a file, and `/X` with `/F` only lists a
    file's fields, which is too rare to need a rule."""
    if len(args) != 2 or args[0] not in _SETX_TUNING_VARIABLES:
        return False
    return re.fullmatch(_SETX_TUNING_VARIABLES[args[0]], args[1]) is not None


# ------------------------------------------------------------------ reg -------
# Tuning settings that no plugin reads, which a computer may still have set.
# Add a setting here when it leaves _SETX_TUNING_VARIABLES for good.
_RETIRED_TUNING_VARIABLES = frozenset({'DRAINER_MAX_CONCURRENT', 'DRAINER_TARGET_OPEN_TABS'})


def _reg_ok(args):
    """Approve `reg query`, and `reg delete "HKCU\\Environment" //v <name> //f`
    for a current or retired tuning setting. A current one goes back to its default,
    which for some is empty, and `setx` puts a value back; as with a `setx`
    overwrite, the old value has to be known. A retired one is read by nothing.

    Every other delete prompts: another variable can hold a credential or `PATH`,
    another key or `//va` removes more, and no other argument is reviewed.
    The switches pass only doubled, since Git Bash rewrites `/v` into a path.
    SUBCOMMAND_SPECS in commands.py approves `reg query` and `reg.exe query`
    first; the `query` branch here covers the other spellings (`REG`, `reg.EXE`)."""
    if args and args[0].lower() == 'query':
        return True
    if len(args) != 5 or args[0].lower() != 'delete':
        return False
    if args[1].lower() not in ('hkcu\\environment', 'hkey_current_user\\environment'):
        return False
    options = args[2:]
    if options[0].lower() == '//f':
        options = options[1:] + options[:1]
    value_switch, name, force = options
    return (value_switch.lower() == '//v' and force.lower() == '//f'
            and (name in _SETX_TUNING_VARIABLES or name in _RETIRED_TUNING_VARIABLES))


# ------------------------------------------------------------- schtasks ------
def _schtasks_ok(args):
    """Approve `schtasks /query`, a `/run` that tasks.is_task_run_safe passes,
    and `/change`, except a `/change` carrying `/tr`: that replaces the program the task runs, and the old
    one is kept nowhere. Such a `/change` runs without a prompt when Russell asks
    for it (the `schtasks /change /tr` entry in `transcript_approvable.json`).

    SUBCOMMAND_SPECS in commands.py approves `/query` first, by the verb alone; it
    is repeated here for the other spellings (`schtasks.exe`)."""
    verb = next((arg for arg in args if not arg.startswith('-')), '').lower()
    if verb in ('/query', '//query'):
        return True
    if tasks.is_task_run_safe(args):
        return True
    return verb in ('/change', '//change') and not any(
        arg.startswith(('/', '-')) and arg.lstrip('/-').lower() == 'tr' for arg in args)


# ------------------------------------------------------------- notepad -------
def _notepad_ok(args):
    """Approve Notepad opening one local file of any type: it shows the file as
    text and changes nothing until the user saves.

    A switch prompts (`/p` and `/pt` print, `/.SETUP` changes file
    associations), and so does a network path (`\\\\server`, `\\??\\UNC`) or URL,
    since opening one can send the Windows sign-in to that server. So a leading
    `-` or `\\` never passes, and a leading `/` passes only as a folder path
    (`/c/x`). A `"` prompts, since Windows could strip it off a hidden `\\\\`."""
    return len(args) == 1 and _is_local_file(args[0])


def _is_local_file(path):
    """True when `path` can't be read as a switch, a network path or a URL."""
    path = path.lstrip()
    if not path or path[0] in '-\\' or '"' in path or '://' in path:
        return False
    return not path.startswith('/') or is_slash_folder_path(path)


def is_slash_folder_path(word):
    """True for a Git Bash absolute path with a folder in it (`/c/x`), which a
    leading `/` alone doesn't tell apart from a Windows program's `/switch`."""
    return re.match(r'/[^/\\\s.?]+/', word) is not None


# ------------------------------------------------------------ ssh-keygen -----
SSH_KEYGEN_VALUED = {'-a', '-b', '-C', '-D', '-E', '-f', '-F', '-I', '-m', '-M', '-n', '-N', '-O', '-P',
                     '-r', '-R', '-s', '-t', '-V', '-w', '-Y', '-z', '-Z'}
_SSH_KEYGEN_CREATE_FLAGS = {'-t', '-b', '-C', '-N', '-a', '-f', '-q', '-m', '-Z'}
# The `-sk` types, left out, write a credential to a hardware key.
_SSH_KEYGEN_TYPES = {'ed25519', 'rsa', 'ecdsa'}
# Each flag that picks a form which only prints, with the flags that form takes.
# `-H` beside `-F` prints the found lines hashed and leaves the file as it was.
_SSH_KEYGEN_PRINT_FORMS = {
    '-l': {'-l', '-f', '-v', '-E'},
    '-F': {'-F', '-f', '-l', '-v', '-H', '-E'},
    '-B': {'-B', '-f'},
    '-L': {'-L', '-f'},
    '-y': {'-y', '-f', '-P'},
    '-e': {'-e', '-f', '-m'},
    '-r': {'-r', '-f', '-g'},
    '-Q': {'-Q', '-f', '-l'},
    '-?': {'-?'},
}
# `-Y` operations that only check a signature or a signers file.
_SSH_KEYGEN_CHECKS = {'verify', 'find-principals', 'match-principals', 'check-novalidate'}
_SSH_KEYGEN_CHECK_FLAGS = {'-Y', '-f', '-I', '-n', '-s', '-r'}
# Prompt for every other form, each for what it does:
#   -p, -c                rewrite a key's passphrase or comment
#   -R, -H without -F     rewrite known_hosts
#   -A                    writes host keys
#   -s, -I, -Y sign       sign a certificate or a file with an existing key
#   -i                    converts another program's key and prints it, a private key included
#   -k, -M                write revocation lists and moduli files
#   -K, -D, -w            read a hardware key or load a library
#   -O                    sets hardware key and certificate options


def _ssh_keygen_ok(args):
    """Approve the forms that only print (the tables above), and creating a new
    key pair: the files are only on this machine, the key opens nothing until
    its public half is installed somewhere, and deleting the two files undoes
    it.

    A new pair needs one `-f`, in ~/.ssh or a trusted location, with neither
    that file nor its `.pub` there: ssh-keygen overwrites the `.pub` without
    asking, and the private key file on a `y` from stdin. The call must lead the
    command (_leads_command), so no earlier segment puts a file there after this
    check, and no later segment may name ssh-keygen, since it would run on files the check
    never saw."""
    opts, positionals = split_options(args, SSH_KEYGEN_VALUED, keeps_equals=True)
    names = {name for name, _ in opts}
    if '-Y' in names:
        return (not positionals and names <= _SSH_KEYGEN_CHECK_FLAGS
                and all(value in _SSH_KEYGEN_CHECKS for name, value in opts if name == '-Y'))
    if any(form in names and names <= flags for form, flags in _SSH_KEYGEN_PRINT_FORMS.items()):
        # `-Q` alone takes file names after its flags.
        return '-Q' in names or not positionals
    if positionals or not names <= _SSH_KEYGEN_CREATE_FLAGS:
        return False
    if any(value not in _SSH_KEYGEN_TYPES for name, value in opts if name == '-t'):
        return False
    files = [value for name, value in opts if name == '-f']
    if len(files) != 1 or not files[0] or not _leads_command('ssh-keygen', args, 'ssh-keygen'):
        return False
    key = files[0]
    if not (path_under(key, os.path.expanduser('~/.ssh')) or is_in_trusted_location(key)):
        return False
    for path in (key, key + '.pub'):
        real = one_place(path, keep_last=True)
        if not real or os.path.lexists(real):
            return False
    return True


# ------------------------------------------------------------ onedrive -------
def _onedrive_ok(args):
    """Approve stopping the OneDrive sync client (`//shutdown`) and starting it
    again (`//background`): each undoes the other, and pending uploads resume.
    Git Bash hands the program `/shutdown` for `//shutdown`; blocks.json
    redirects the single slash.

    Every other call prompts: `/reset` rebuilds the sync setup, the other
    switches can change the account or the install, and a bare call opens the
    client, which stopping and restarting don't need."""
    return args in (['//shutdown'], ['//background'])


# ------------------------------------------------------------ icacls ---------
_ICACLS_READ_SWITCHES = {'//t', '//c', '//l', '//q', '//verify'}
_ICACLS_INHERITANCE_OFF = {'/inheritance:r', '//inheritance:r'}
_ICACLS_GRANT_REPLACE = {'/grant:r', '//grant:r'}


def _icacls_reads(args):
    """True for help, or one local name shown, verified, or searched for a SID.
    A network name prompts, since reading it can send the Windows sign-in to
    that server. Git Bash rewrites a single-slash switch with no `:` into a
    path, so the verify, search and walk switches count only as `//`. Help is
    `/?`, which Git Bash passes as written."""
    if not args:
        return True
    name, rest = args[0], iter(args[1:])
    if is_network_path(name):
        return False
    for word in rest:
        if word.lower() == '//findsid':
            if next(rest, None) is None:
                return False
        elif word.lower() not in _ICACLS_READ_SWITCHES:
            return False
    return True


def _icacls_locks_to_self(args):
    """True for `FILE /inheritance:r /grant:r <you>:F [SYSTEM:F]`, the switches
    and accounts in either order. Other spellings of those accounts
    (`PC\\you`, `*S-1-5-18`) prompt."""
    user = os.environ.get('USERNAME', '').lower()
    # A network name is refused here, before realpath would contact the server.
    if not user or is_network_path(args[0]) or any(mark in args[0] for mark in '*?'):
        return False
    switches, accounts, granting = [], set(), False
    for word in args[1:]:
        lowered = word.lower()
        if lowered in _ICACLS_INHERITANCE_OFF:
            switches.append('inheritance')
            granting = False
        elif lowered in _ICACLS_GRANT_REPLACE:
            switches.append('grant')
            granting = True
        else:
            account, _, right = lowered.rpartition(':')
            if not granting or right not in ('f', '(f)') or account not in (user, 'system'):
                return False
            accounts.add(account)
    if sorted(switches) != ['grant', 'inheritance'] or user not in accounts:
        return False
    # bash_words has expanded an unquoted `~`, so one still here is literal to
    # icacls, while the path checks would read it as the home folder.
    if args[0].startswith('~'):
        return False
    real = one_place(args[0])
    return bool(real) and os.path.isfile(real) and path_under(real, os.path.expanduser('~'))


def _icacls_ok(args):
    """Approve reading permissions (_icacls_reads), and locking one of your own
    files to yourself: an existing file in the home folder stops inheriting and
    grants full control to you, and optionally SYSTEM. The only access it adds is
    those two grants, which stay behind after `icacls FILE /inheritance:e` brings
    the inherited entries back. A grant set on the file itself for another
    account stays through the lock and the undo.

    The change must lead the command (_leads_command), so no earlier segment
    swaps the file or folder it was judged by, and no later segment may name
    `/inheritance` or `/grant`.

    Every other change prompts: another account or right, a folder or wildcard,
    `/t`, `/reset`, `/deny`, `/remove`, `/setowner`, `/setintegritylevel`,
    `/substitute`, `/restore`, and `/save`, which writes a file."""
    if _icacls_reads(args):
        return True
    return _icacls_locks_to_self(args) and _leads_command('icacls', args, r'/(inheritance|grant)')


# ----------------------------------------------------------- ffprobe ---------
def _ffprobe_ok(args):
    """Read any media file. `-o` writes its report into the write areas. An
    option or filter graph read from a file (`-/opt`, `-graph_file`) and the
    options that save a capture device's settings prompt. Under `-f lavfi` the input is a filter graph,
    which can name an output file, so every path in the words must pass
    (rules.value_paths_ok)."""
    for i, arg in enumerate(args):
        name = arg.split(':', 1)[0]  # ffprobe reads `-o:v` as `-o`
        if arg.startswith('-/') or name in ('-graph_file', '-audio_device_save', '-video_device_save'):
            return False
        output = ''.join(args[i + 1:i + 2])
        if name == '-o' and (names_protocol(output) or not _writable(output)):
            return False
    return not any(arg.lower() == 'lavfi' for arg in args) or all(map(value_paths_ok, args))


CHECKERS = {
    'ffprobe': _ffprobe_ok,
    'icacls': _icacls_ok,
    'ssh-keygen': _ssh_keygen_ok,
    'onedrive': _onedrive_ok,
    'rm': _rm_ok,
    'setx': _setx_ok,
    'reg': _reg_ok,
    'schtasks': _schtasks_ok,
    'pandoc': _pandoc_ok,
    'decktape': _decktape_ok,
    'yt-dlp': _ytdlp_ok,
    'awk': _awk_ok,
    'find': _find_ok,
    'kill': _kill_ok,
    'fsutil': _fsutil_ok,
    'powercfg': _powercfg_ok,
    'snyk': _snyk_ok,
    'trivy': _trivy_ok,
    'grype': _grype_ok,
    'claude': _claude_ok,
    'date': _date_ok,
    'hostname': _hostname_ok,
    'npx': _npx_ok,
    'notepad': _notepad_ok,
    'ssh': _ssh_ok,
    'scp': _scp_ok,
    **{name: (lambda args, name=name: _writer_ok(name, args)) for name in WRITER_SPECS},
}


def checked_program(word):
    """The CHECKERS key for a command word in any spelling Windows runs
    (`FSUTIL.exe` -> `fsutil`), or None."""
    name = word.lower().removesuffix('.exe')
    return name if name in CHECKERS else None


def is_program_form_safe(name, seg):
    """Judge the words bash hands the program. An unquoted glob, brace, or
    variable bash can't be read ahead of time prompts, since `{..,x}` or `*/`
    expands to paths no rule saw; rm and awk alone are handed `*` and `?`, which
    _rm_ok and _awk_ok judge. An unquoted `{}` word (find's placeholder)
    is left as it is by bash, and a lone `;` inside one segment can only be
    find's escaped terminator (the segment splitter cut at every real one), so
    both read as literal, and so does an unquoted `/?` word, the Windows help
    switch: Git Bash's root holds no one-character name for it to match. For
    `find`, the wildcards `quote_fixed_start_wildcards` quotes read as literal
    too.

    A variable set ahead of the program prompts, since it can change what the
    program does (`npm_config_registry` for npx) and a spelling the assignment
    block misses (`A+=x`, `! A=x`) reaches here."""
    names, rest = split_leading_assignments(seg)
    if names:
        return False
    if name == 'find':
        rest = quote_fixed_start_wildcards(rest)
    # setx stores what it is handed and ssh and scp send it to another machine,
    # so a variable bash fills in could put a credential there. A `$` bash keeps
    # as written is plain text.
    words = bash_words(re.sub(r'''("[^"]*"|'[^']*')|(?<!\S)({}|;|/\?)(?!\S)''',
                              lambda m: m.group(1) or f"'{m.group(2)}'", rest), wildcards=name in ('rm', 'awk'),
                       expand_variables=name not in ('setx', 'ssh', 'scp'),
                       # scp reads the `C:` of a Windows path as a host.
                       slash_home=name == 'scp')
    return words is not None and CHECKERS[name](words[1:])
