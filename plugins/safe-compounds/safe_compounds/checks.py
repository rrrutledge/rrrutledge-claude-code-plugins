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
import re
import shlex
import subprocess

from .paths import (
    is_in_git_work_tree, is_in_temp_location, is_in_trusted_location, is_path_within_cwd, on_another_computer,
)
from .scripts import record_block_reason

# Branches a remote delete never takes without a prompt, whatever the remote
# says is its default.
PROTECTED_BRANCHES = {'main', 'master', 'develop', 'development', 'trunk', 'HEAD'}


# A listing of a remote's refs waits on the network and grows with the
# repository's pull requests, so it gets longer than a local read.
LISTING_TIMEOUT = 60


def _git_read(folder, *git_args, timeout=10):
    """The stdout of a read-only git call run in `folder`, or None when it fails."""
    if on_another_computer():
        return None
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


def _is_ancestor(folder, commit, of):
    """True when git, run in `folder`, says `of` contains `commit`."""
    return _git_read(folder, 'merge-base', '--is-ancestor', commit, of) is not None


def _commit_held(folder, commit, main_commit, pull_commits=frozenset()):
    """True when a local branch or the remote's default branch contains `commit`,
    or a pull request's head ref on the remote points at it."""
    if commit in pull_commits:
        return True
    if (_git_read(folder, 'for-each-ref', '--count=1', '--contains', commit, 'refs/heads') or '').strip():
        return True
    return bool(main_commit) and _is_ancestor(folder, commit, main_commit)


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


def delete_targets(call):
    """(remote, branches) that `git push <remote> --delete <branch>...` names,
    `refs/heads/` aside, or None without a remote and a branch."""
    words = call.positional_words()
    if len(words) < 2:
        return None
    return words[0], [w.removeprefix('refs/heads/') for w in words[1:]]


# Where git looks for the ref a short name means (`ref_rev_parse_rules`).
_REF_NAME_RULES = ('{}', 'refs/{}', 'refs/tags/{}', 'refs/heads/{}', 'refs/remotes/{}', 'refs/remotes/{}/HEAD')


def _absent_message(git, remote, names, absent):
    """The block for a delete naming refs `remote` does not have. `git` starts
    each command it suggests, any `-C` included."""
    listed = ', '.join(f'`{name}`' for name in absent)
    left = ', '.join(f'`{name}`' for name in names if name not in absent)
    then = (f' Then delete only {left}, with its own `{git} push {remote} --delete` call.' if left
            else ' There is nothing left to delete.')
    return (f'BLOCKED: `{remote}` has no branch or tag {listed}, so there is nothing to delete by that name. '
            f'Run `{git} fetch --prune {remote}` as its own call to clear stale remote-tracking branches '
            f'(`{git} ls-remote --heads --tags {remote}` shows what is there).{then}')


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
    closed and merged pull requests too) holds a tip as well.
    A delete naming a ref the remote does not have records a block, which the
    hook gives in place of the prompt: there is nothing there to delete. A name
    deleted by `gh api` or `glab api` prompts: that call names a
    repository on the host, not a remote this folder can list."""
    targets = delete_targets(call)
    if targets is None:
        return False, 'a delete names its remote and at least one branch'
    remote, branches = targets
    folder = call.folder()
    if not os.path.isdir(folder):
        return False, f'{folder} is not a folder'
    if not (is_path_within_cwd(folder) or is_in_trusted_location(folder)):
        return False, f'{folder} is outside the working directory and the trusted locations'
    listed = _remote_refs(folder, remote)
    if listed is None:
        return False, f'the branches of {remote} could not be read'
    default, refs = listed
    # A non-ASCII name may be decoded unlike the listing, so it is never called absent.
    absent = [b for b in branches if b.isascii() and not any(rule.format(b) in refs for rule in _REF_NAME_RULES)]
    # git reads `tag <name>` as one ref, which the names here split in two.
    if absent and 'tag' not in branches:
        # Quoted, a `~` stays literal, so it is expanded first.
        git = ' '.join(['git', *(f'-C {shlex.quote(os.path.expanduser(c))}' for c in call.chdirs if c)])
        record_block_reason(_absent_message(git, remote, branches, absent))
        return False, f'{remote} has no branch or tag {absent[0]}'
    protected = PROTECTED_BRANCHES.intersection(branches)
    if protected:
        return False, f'{sorted(protected)[0]} is a protected branch'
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
    # `ls-files -v --stage`: a status letter, then the file mode. `H` is a plain tracked file.
    # It runs first: on a gitlink, `status` would run git in the nested repo, under that repo's config.
    index = _git_read(folder, 'ls-files', '-v', '--stage')
    if index is None or any(not line.startswith('H ') or line.startswith('H 160000 ') for line in index.splitlines()):
        return False
    if _git_read(folder, '--no-optional-locks', 'status', '--porcelain', '--untracked-files=all') != '':
        return False
    return _git_read(folder, 'for-each-ref', 'refs/worktree', 'refs/bisect', 'refs/rewritten') == ''


# The settings a clone and everyday work write into a repo's own config. Any
# other may name a program git runs while it reads, which an unpacked download
# could carry.
_CLONE_CONFIG = re.compile(
    r'core\.(repositoryformatversion|filemode|bare|logallrefupdates|symlinks|ignorecase|precomposeunicode'
    r'|autocrlf|longpaths)'
    r'|remote\..+\.(url|pushurl|fetch|tagopt|gh-resolved)'
    r'|branch\..+\.(remote|merge|rebase|vscode-merge-base)'
    r'|user\.(name|email)')
_NETWORK_URL = re.compile(r'(https|ssh)://|[\w.-]+@[\w.-]+:')


def can_be_cloned_again(folder, target):
    """True when deleting `target`, which holds the repo work tree at `folder`,
    loses nothing of that repo that cloning it again wouldn't bring back,
    ignored files, local settings, reflog-only commits, and local branch names
    aside:

    - the work tree and its git folder are in a temp folder, the git folder
      inside `target`, and every linked worktree of the repo inside it too and
      outside any `.git` folder, where the scan for repos doesn't look
    - its own config holds only what _CLONE_CONFIG lists
    - nothing only the work tree has (holds_no_local_work)
    - every remote is reached over https or ssh, and every commit on a ref or
      HEAD is on one of them, as of the last fetch
    - every local tag is on a remote, read live
    """
    names = _git_read(folder, 'config', '--local', '--name-only', '--list')
    if names is None or not all(_CLONE_CONFIG.fullmatch(name) for name in names.splitlines()):
        return False
    found = repo_paths(folder)
    git_dir = (_git_read(folder, 'rev-parse', '--absolute-git-dir') or '').strip()
    if not found or not git_dir:
        return False
    top, common = found

    def goes(path):
        # Case counts where the file system counts it (normcase).
        real, gone = os.path.normcase(os.path.realpath(path)), os.path.normcase(os.path.normpath(target))
        return real == gone or real.startswith(gone + os.sep)

    if not (top == os.path.normcase(os.path.realpath(folder)) and is_in_temp_location(top)
            and os.path.basename(common) == '.git' and goes(common)):
        return False
    worktrees = (_git_read(folder, 'worktree', 'list', '--porcelain') or '').splitlines()
    listed = [line.removeprefix('worktree ') for line in worktrees if line.startswith('worktree ')]
    if (not listed or any(line.startswith('prunable') for line in worktrees)
            or not all(goes(path) and '.git' not in path.lower().split('/') for path in listed)):
        return False
    if not holds_no_local_work(folder, git_dir):
        return False
    remotes = (_git_read(folder, 'remote') or '').split()
    urls = []
    for remote in remotes:
        for push in ((), ('--push',)):
            urls += (_git_read(folder, 'remote', 'get-url', *push, '--all', remote) or '').splitlines()
    if not urls or not all(_NETWORK_URL.match(url) for url in urls):
        return False
    pushed = [f'--remotes={remote}' for remote in remotes]
    # Tags are left to the live check below: one can sit on a commit no remote branch holds.
    if _git_read(folder, 'log', '-1', '--format=%H', '--exclude=refs/tags/*', '--all', 'HEAD', '--not', *pushed) != '':
        return False
    tags = _git_read(folder, 'for-each-ref', '--format=%(objectname) %(refname)', 'refs/tags')
    if not tags:
        return tags == ''
    listings = [_remote_refs(folder, remote) for remote in remotes]
    return all(any(listing and listing[1].get(ref) == commit for listing in listings)
               for commit, ref in (line.split(' ', 1) for line in tags.splitlines()))


def throwaway_clone(call):
    """A command that discards work passes when git, run where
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


# The reflog subjects under which a branch writes a commit itself, and the one
# that ends a rebase, which names the commit the rebase started from.
_WROTE_COMMIT = re.compile(r'(commit(?! \(merge\))|cherry-pick(?!: fast-forward)|revert|am)\b')
_REBASE_FINISH = re.compile(r'(?:rebase|pull\b.*) \(finish\): .* onto ([0-9a-f]+)$')


def _written_by(folder, ref):
    """The commits the branch `ref` wrote itself, from its reflog: by commit
    (merges aside), cherry-pick, revert, am, or rebase (everything a finished
    one put on top of its starting commit). Merge commits, fast-forwards,
    resets and branch creation don't count."""
    written = set()
    for line in (_git_read(folder, 'reflog', 'show', '--format=%H %gs', ref) or '').splitlines():
        commit, _, subject = line.partition(' ')
        rebased = _REBASE_FINISH.match(subject)
        if rebased:
            written.update((_git_read(folder, 'rev-list', f'{rebased[1]}..{commit}') or '').split())
        elif _WROTE_COMMIT.match(subject):
            written.add(commit)
    return written


def _rewrote_dropped(folder, target):
    """True when `target` is a local branch, as git resolves the name (a tag of
    the same name wins), and it wrote every commit a reset to it would take off
    HEAD."""
    ref = (_git_read(folder, 'rev-parse', '--symbolic-full-name', target) or '').strip()
    if not ref.startswith('refs/heads/'):
        return False
    dropped = _git_read(folder, 'rev-list', f'{ref}..HEAD')
    return dropped is not None and _written_by(folder, ref).issuperset(dropped.split())


def work_tree_discard(call):
    """`git reset --hard` to any commit passes in a throwaway clone
    (throwaway_clone). Elsewhere, when the folder it acts in is the working
    directory or a trusted location, it passes with no target, `HEAD`, a commit
    that contains HEAD, or a local branch that itself wrote every commit the
    reset drops (_written_by), so the reset follows that branch through its own
    squash, amend, rebase or dropped commit; a commit the branch dropped on
    purpose leaves the current branch too. It discards uncommitted changes in a
    work tree whose committed work is in Git (the README's "Trusted locations"
    says why the rest is disposable, as it does for `rm`), and any commit it
    takes off the current branch stays in a reflog. Any other target can drop
    commits and prompts, except an `origin/` branch, which the `--hard` entry in
    specs/git.json lets through."""
    passed, reason = throwaway_clone(call)
    if passed:
        return passed, reason
    folder = call.folder()
    words = call.positional_words()
    if len(words) > 1:
        return False, 'a reset takes one commit'
    if not os.path.isdir(folder):
        return False, f'{folder} is not a folder'
    if not (is_path_within_cwd(folder) or is_in_trusted_location(folder)):
        return False, f'{folder} is outside the working directory and the trusted locations'
    if words in ([], ['HEAD']) or _is_ancestor(folder, 'HEAD', words[0]):
        return True, 'discards uncommitted changes in a work tree and keeps every commit on the branch'
    if _rewrote_dropped(folder, words[0]):
        return True, f'{words[0]} wrote every commit the reset drops, so the reset follows its rewrite'
    return False, f'{words[0]} does not contain HEAD and did not write every commit the reset would drop'


CHECKS = {'remote_branch_held': remote_branch_held, 'throwaway_clone': throwaway_clone,
          'work_tree_discard': work_tree_discard}


def in_work_tree(call):
    """The folder the call acts in is a git work tree."""
    return is_in_git_work_tree(call.folder())


CONDITIONS = {'in_work_tree': in_work_tree}
