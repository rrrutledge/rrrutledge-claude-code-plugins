"""The named checks a spec entry's `check` calls (engine.py reads the specs).
Each takes the parsed call (engine.Call) and returns (passed, reason).

Each check reads state where the command acts: the folder the command runs in
(CLAUDE_CWD), moved by any `-C` the call gives (Call.folder). It reads only a
folder in the working directory or a trusted location, since git runs the
programs a repository's own config names (an ssh command, a transport) while
it reads.
"""
import os
import subprocess

from .paths import is_in_trusted_location, is_path_within_cwd

# Branches a remote delete never takes without a prompt, whatever the remote
# says is its default.
PROTECTED_BRANCHES = {'main', 'master', 'develop', 'development', 'trunk', 'HEAD'}


def _git_read(folder, *git_args):
    """The stdout of a read-only git call run in `folder`, or None when it fails."""
    try:
        result = subprocess.run(['git', *git_args], cwd=folder, capture_output=True, text=True, timeout=10,
                                stdin=subprocess.DEVNULL,
                                env={**os.environ, 'GIT_TERMINAL_PROMPT': '0', 'GCM_INTERACTIVE': 'never',
                                     'SSH_ASKPASS_REQUIRE': 'never'})
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None
    return result.stdout if result.returncode == 0 else None


def _remote_refs(folder, remote):
    """(default branch ref, {ref: commit}) read live from where `git push
    <remote>` goes, or None when that can't be read."""
    urls = (_git_read(folder, 'remote', 'get-url', '--push', '--all', remote) or '').splitlines()
    if len(urls) != 1 or urls[0].startswith('-'):
        return None
    listing = _git_read(folder, 'ls-remote', '--symref', urls[0])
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


def remote_branch_held(call):
    """A remote branch delete (`git push <remote> --delete <branch>...`)
    passes when every branch it names is unprotected, isn't the remote's
    default, and its remote tip stays held by a local branch or the default
    branch, so pushing that commit again undoes the delete.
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
        if not _commit_held(folder, refs[ref], refs.get(default), pull_commits):
            return False, f'no local branch or the default branch holds the tip of {branch}'
    return True, 'every deleted branch tip stays held'


def work_tree_discard(call):
    """`git reset --hard` with no target, or `HEAD`, passes when the folder it
    acts in is the working directory or a trusted location. It discards
    uncommitted changes in a work tree whose committed work is in Git (the README's
    "Trusted locations" says why the rest is disposable, as it does for `rm`),
    and it moves no branch, so every commit stays. A reset to another commit
    moves the branch and still prompts."""
    words = call.positional_words()
    if words not in ([], ['HEAD']):
        return False, 'a reset to another commit moves the branch'
    folder = call.folder()
    if not os.path.isdir(folder):
        return False, f'{folder} is not a folder'
    if not (is_path_within_cwd(folder) or is_in_trusted_location(folder)):
        return False, f'{folder} is outside the working directory and the trusted locations'
    return True, 'discards uncommitted changes in a work tree and moves no branch'


CHECKS = {'remote_branch_held': remote_branch_held, 'work_tree_discard': work_tree_discard}
