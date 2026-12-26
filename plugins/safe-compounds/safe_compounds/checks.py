"""The named checks a spec entry's `check` calls, and the named conditions its
`unless` names (engine.py reads the specs).
Each check takes the parsed call (engine.Call) and returns (passed, reason).
Each condition takes the call and returns True or False from the files on disk,
running nothing.

Each check reads state where the command acts: the folder the command runs in
(CLAUDE_CWD), moved by any `-C` the call gives (Call.folder). It reads only a
folder in the working directory or a trusted location, since git runs the
programs a repository's own config names (an ssh command, a transport) while
it reads.
"""
import functools
import os
import subprocess

from .paths import is_in_git_work_tree, is_in_temp_location, is_in_trusted_location, is_path_within_cwd

# Branches a remote delete never takes without a prompt, whatever the remote
# says is its default.
PROTECTED_BRANCHES = {'main', 'master', 'develop', 'development', 'trunk', 'HEAD'}


# A listing of a remote's refs waits on the network and grows with the
# repository's pull requests, so it gets longer than a local read.
LISTING_TIMEOUT = 60


def _git_read(folder, *git_args, timeout=10):
    """The stdout of a read-only git call run in `folder`, or None when it fails."""
    try:
        result = subprocess.run(['git', *git_args], cwd=folder, capture_output=True, text=True, timeout=timeout,
                                stdin=subprocess.DEVNULL,
                                env={**os.environ, 'GIT_TERMINAL_PROMPT': '0', 'GCM_INTERACTIVE': 'never',
                                     'SSH_ASKPASS_REQUIRE': 'never'})
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None
    return result.stdout if result.returncode == 0 else None


@functools.lru_cache(maxsize=None)
def _remote_refs(folder, remote):
    """(default branch ref, {ref: commit}) read live from where `git push
    <remote>` goes, or None when that can't be read. Cached until the hook
    takes up its next call: one hook run judges a call several times over, and
    a slow or dead remote costs that run one wait."""
    urls = (_git_read(folder, 'remote', 'get-url', '--push', '--all', remote) or '').splitlines()
    if len(urls) != 1 or urls[0].startswith('-'):
        return None
    listing = _git_read(folder, 'ls-remote', '--symref', urls[0], timeout=LISTING_TIMEOUT)
    if listing is None:
        return None
    default, refs = None, {}
    for line in listing.splitlines():
        value, _, ref = line.partition('\t')
        if value.startswith('ref: '):
            if ref == 'HEAD':
                default = value.removeprefix('ref: ')
        else:
            refs[ref] = value
    return default, refs


def _commit_held(folder, commit, main_commit, pull_commits=frozenset()):
    """True when a local branch or the remote's default branch contains `commit`,
    or a pull request's head ref on the remote points at it."""
    if commit in pull_commits:
        return True
    if (_git_read(folder, 'for-each-ref', '--count=1', '--contains', commit, 'refs/heads') or '').strip():
        return True
    return bool(main_commit) and _git_read(folder, 'merge-base', '--is-ancestor', commit, main_commit) is not None


def _own_pushed_work(folder, remote, branch, tip, default_commit):
    """True when this clone made the branch's remote tip and its author is the
    configured user: the remote-tracking branch's newest reflog entry is an
    `update by push` at `tip` (a fetch that moved the branch would be the newest
    entry instead), and every commit on the tip that the remote's default branch
    lacks carries the configured `user.email`."""
    newest = (_git_read(folder, 'reflog', 'show', '--max-count=1', '--format=%H %gs',
                        f'refs/remotes/{remote}/{branch}') or '').strip()
    if newest != f'{tip} update by push':
        return False
    email = (_git_read(folder, 'config', 'user.email') or '').strip().lower()
    if not email or not default_commit:
        return False
    authors = _git_read(folder, 'log', '--format=%ae', tip, '--not', default_commit)
    if authors is None:
        return False
    return all(a.strip().lower() == email for a in authors.splitlines())


def remote_branch_held(call):
    """A remote branch delete (`git push <remote> --delete <branch>...`)
    passes when every branch it names is unprotected, isn't the remote's
    default, and either its remote tip stays held by a local branch or the
    default branch, so pushing that commit again undoes the delete, or the
    branch is the configured user's own work: this clone pushed that tip and
    every commit on it that the default branch lacks has the user's
    `user.email` as author (a branch renamed or rewritten since the push still
    qualifies, since its work lives on under the new name).
    A pull request's head ref (`refs/pull/<n>/head`, which GitHub keeps for
    closed and merged pull requests too) holds a tip as well."""
    words = call.positional_words()
    if len(words) < 2:
        return False, 'a delete names its remote and at least one branch'
    remote, branches = words[0], [w.removeprefix('refs/heads/') for w in words[1:]]
    protected = PROTECTED_BRANCHES.intersection(branches)
    if protected:
        return False, f'{sorted(protected)[0]} is a protected branch'
    folder = call.folder()
    if not os.path.isdir(folder):
        return False, f'{folder} is not a folder'
    if not (is_path_within_cwd(folder) or is_in_trusted_location(folder)):
        return False, f'{folder} is outside the working directory and the trusted locations'
    listed = _remote_refs(folder, remote)
    if listed is None:
        return False, f'the branches of {remote} could not be read'
    default, refs = listed
    if default is None:
        return False, f'{remote} does not say which branch is its default'
    pull_commits = {c for r, c in refs.items() if r.startswith('refs/pull/') and r.endswith('/head')}
    for branch in branches:
        ref = f'refs/heads/{branch}'
        if ref == default:
            return False, f'{branch} is the default branch of {remote}'
        if ref not in refs:
            return False, f'{remote} has no branch {branch}'
        if _commit_held(folder, refs[ref], refs.get(default), pull_commits):
            continue
        if not _own_pushed_work(folder, remote, branch, refs[ref], refs.get(default)):
            return False, (f'no local branch or the default branch holds the tip of {branch}, '
                           'and it is not your own pushed work')
    return True, 'every deleted branch tip stays held or is your own pushed work'


def repo_paths(folder):
    """(work tree top, common git folder) as git reports them in `folder`, links
    followed, or None when git can't read a repository there."""
    found = (_git_read(folder, 'rev-parse', '--path-format=absolute', '--show-toplevel',
                       '--git-common-dir') or '').splitlines()
    if len(found) != 2:
        return None
    return tuple(os.path.normcase(os.path.realpath(p)) for p in found)


def holds_no_local_work(folder, git_dir):
    """True when the work tree at `folder`, whose git folder is `git_dir`, holds
    nothing that only it has, apart from commits on refs and ignored files:

    - no uncommitted or untracked file, and no file marked assume-unchanged or
      skip-worktree, whose edits `git status` hides
    - no submodule, whose unpushed commits are stored inside the git folder
    - no ref private to the work tree (`refs/worktree`, `refs/bisect`,
      `refs/rewritten`)
    - no rebase, `am`, or autostashed merge under way, whose stashed edits only
      the git folder points at
    """
    if any(os.path.lexists(os.path.join(git_dir, name))
           for name in ('modules', 'rebase-merge', 'rebase-apply', 'MERGE_AUTOSTASH')):
        return False
    changes = _git_read(folder, '--no-optional-locks', 'status', '--porcelain', '--untracked-files=all')
    # `ls-files -v --stage`: a status letter, then the file mode. `H` is a plain tracked file.
    index = _git_read(folder, 'ls-files', '-v', '--stage')
    if changes != '' or index is None:
        return False
    if any(not line.startswith('H ') or line.startswith('H 160000 ') for line in index.splitlines()):
        return False
    return _git_read(folder, 'for-each-ref', 'refs/worktree', 'refs/bisect', 'refs/rewritten') == ''


def throwaway_clone(call):
    """A command that discards work or deletes refs passes when git, run where
    the call acts, uses a repository that lives wholly in a temp folder: the
    work tree is in a temp folder, and the git folder is that work tree's own
    `.git`. Everything the command can lose is then in a temp folder. Git
    reports both paths, so a plain folder in a `.tmp` inside a real repository
    (where git acts on that repository), a linked worktree (which shares
    branches with its main repository) and a `core.worktree` pointing elsewhere
    all fail."""
    folder = call.folder()
    refused = False, f'{folder} is not in a clone that lives wholly in a temp folder'
    if not (os.path.isdir(folder) and is_in_temp_location(folder)):
        return refused
    found = repo_paths(folder)
    if not found:
        return refused
    top, git_dir = found
    if git_dir != os.path.normcase(os.path.join(top, '.git')) or not is_in_temp_location(top):
        return refused
    return True, 'changes only a clone in a temp folder'


def work_tree_discard(call):
    """`git reset --hard` to any commit passes in a throwaway clone
    (throwaway_clone). Elsewhere it passes with no target, or `HEAD`, when the
    folder it acts in is the working directory or a trusted location: it
    discards uncommitted changes in a work tree whose committed work is in Git
    (the README's "Trusted locations" says why the rest is disposable, as it
    does for `rm`), and it moves no branch, so every commit stays. A reset to
    another commit moves the branch and prompts, except to an `origin/` branch,
    which the `--hard` entry in specs/git.json lets through."""
    passed, reason = throwaway_clone(call)
    if passed:
        return passed, reason
    folder = call.folder()
    words = call.positional_words()
    if words not in ([], ['HEAD']):
        return False, 'a reset to another commit moves the branch'
    if not os.path.isdir(folder):
        return False, f'{folder} is not a folder'
    if not (is_path_within_cwd(folder) or is_in_trusted_location(folder)):
        return False, f'{folder} is outside the working directory and the trusted locations'
    return True, 'discards uncommitted changes in a work tree and moves no branch'


CHECKS = {'remote_branch_held': remote_branch_held, 'throwaway_clone': throwaway_clone,
          'work_tree_discard': work_tree_discard}


def in_work_tree(call):
    """The folder the call acts in is a git work tree."""
    return is_in_git_work_tree(call.folder())


CONDITIONS = {'in_work_tree': in_work_tree}
