"""Keep a git checkout whose files are live, such as the one ~/.claude links into, on origin's main, and turn an
edit made straight to a live file into a pull request.

The checkout stays on `main`, and the live files are the ones under LIVE. The edits made on this computer sit
together on one local branch, `live-edit/<id>`, with one PR. Merging the PR sends the edit everywhere, and closing it
puts main's version back. Each PR gets one Claude session, where Russell reviews it and says whether to merge or close
it (`start_review`).

What the live files should hold is always git's own merge of that branch and main (`merged`), so a live file that
differs from it was edited since the last sync. A file changed on both sides goes live when git merges it
without conflict and may_blend allows the mix. Otherwise it keeps its live text and waits until the edit's PR is settled.

`changed` and `merged` are cached: what they work out from commit and tree ids never changes, and starting git is slow.

Needs git 2.40 or newer, for `merge-tree --merge-base`.
"""
import functools
import json
import os
import platform
import subprocess
import sys
import tempfile
from pathlib import Path

LIVE = 'global'
BRANCHES = 'live-edit/'
NO_FILE = '0' * 40
REVIEW_BRIEF = """# Review a live edit with Russell

An edit was made straight to the live Claude config on this computer, and it is in use here now.
The config sync opened a PR for it: {url}

1. Read the PR, with its diff and its `headRefOid`.
   When it is already merged or closed, say so and close this session.
2. Ask Russell whether to merge or close the PR, in a message he can follow without knowing that this session or the PR exists.
   Tell him that an edit made straight to the config on this computer is waiting for his decision, what it changes, and what that does.
   Merging sends the edit to every computer, and closing puts main's version back here.
   Link the PR, and say which you recommend and why.
3. When he answers, read the PR's state and `headRefOid` again.
   The sync can add a later edit to the PR, so when the head has moved, show him what was added and ask again.
4. Carry out his answer:
   - **Merge:** ship the PR with the `ship-plugin` skill, with `--repo "{repo}"`.
   - **Close:** run `gh pr close {url}`, then the `ship-plugin` skill's `--sync-only` on this computer, which uses the edit's branch to take the edit out of the live files and then deletes the branch.
   - **Change it first:** commit the change in a worktree, on a local branch with a name of its own, push it to the PR's branch `{branch}`, and ask again.
5. Tell him the result, and close this session.
"""


class SyncError(Exception):
    """A stop that leaves the live files as they are; the next sync tries again."""


def _run(repo, cmd, stdin=None, env=None, ok=(0,)):
    r = subprocess.run(cmd, cwd=str(repo), input=stdin, stdin=None if stdin is not None else subprocess.DEVNULL,
                       capture_output=True, text=True, encoding='utf-8', errors='replace', env=env)
    if r.returncode not in ok:
        said = ((r.stderr or '') + (r.stdout or '')).strip().splitlines()
        raise SyncError(f'{" ".join(cmd[:3])}: {" ".join(said[-3:]) or f"exit {r.returncode}"}')
    return r


def git(repo, *args, **kw):
    return _run(repo, ['git', '--literal-pathspecs', *args], **kw).stdout.strip()


def commit_of(repo, ref):
    """The commit `ref` names, or None."""
    return git(repo, 'rev-parse', '--verify', '--quiet', f'{ref}^{{commit}}', ok=(0, 1, 128)) or None


def contains(repo, commit, older):
    return _run(repo, ['git', 'merge-base', '--is-ancestor', older, commit], ok=(0, 1)).returncode == 0


@functools.lru_cache(maxsize=None)
def changed(repo, a, b, *paths):
    """The set of files that differ between two commits or trees, within `paths` when given."""
    out = git(repo, 'diff-tree', '-r', '--no-renames', '--name-only', '-z', a, b, '--', *paths)
    return frozenset(p for p in out.split('\0') if p)


def with_files(repo, tree, source, paths):
    """`tree` with each of `paths` as `source` has it, which can be not at all."""
    if not paths:
        return tree
    entries = {p: f'0 {NO_FILE}\t{p}' for p in paths}
    for line in git(repo, 'ls-tree', '-r', '-z', source, '--', *sorted(paths)).split('\0'):
        if line:
            meta, path = line.split('\t', 1)
            mode, _, blob = meta.split()
            entries[path] = f'{mode} {blob}\t{path}'
    with tempfile.TemporaryDirectory() as folder:
        env = {**os.environ, 'GIT_INDEX_FILE': os.path.join(folder, 'index')}
        git(repo, 'read-tree', tree, env=env)
        git(repo, 'update-index', '-z', '--index-info', stdin=''.join(e + '\0' for e in entries.values()), env=env)
        return git(repo, 'write-tree', env=env)


def commit(repo, tree, parents, message):
    return git(repo, 'commit-tree', f'{tree}^{{tree}}', *(a for p in parents for a in ('-p', p)), '-m', message)


def may_blend(repo, tree, path):
    """Whether a file holding changes from both sides may go live. A script's mix has never run, and a hook script
    that breaks, or settings that don't parse, breaks every session."""
    if path.endswith('.json'):
        try:
            json.loads(git(repo, 'cat-file', 'blob', f'{tree}:{path}'))
        except ValueError:
            return False
        return True
    return path.endswith('.md')


@functools.lru_cache(maxsize=None)
def merged(repo, edit, main, base=None):
    """(the tree that should be live with the edits in commit `edit` on top of `main`, the files that keep the edit's
    version and wait). `base` is what the two are compared with, their merge base when omitted."""
    out = git(repo, '-c', 'merge.renames=false', 'merge-tree', '--write-tree', '--name-only', '-z', '--no-messages',
              *([f'--merge-base={base}'] if base else []), edit, main, ok=(0, 1))
    tree, *conflicts = [part for part in out.split('\0') if part]
    if conflicts:
        known = {p for side in (edit, main)
                 for p in git(repo, 'ls-tree', '-r', '--name-only', '-z', side, '--', *conflicts).split('\0')}
        if not known.issuperset(conflicts):  # git renamed the edited file to make room for the folder
            raise SyncError(f'main has a folder where a live edit has a file, or the reverse ({names(conflicts)}) - '
                            "close the edit's PR to take main's")
    blends = changed(repo, main, tree) & changed(repo, edit, tree)
    waiting = set(conflicts) | {p for p in blends if not may_blend(repo, tree, p)}
    return with_files(repo, tree, edit, waiting), frozenset(waiting)


def names(paths):
    paths = sorted(p.removeprefix(f'{LIVE}/') for p in paths)
    return ', '.join(paths[:3]) + (f' and {len(paths) - 3} more' if len(paths) > 3 else '')


def record(repo, edit, main, live, typed):
    """Commit the files `typed` since the last sync, as the tree `live` has them, onto the edit branch's commit `edit`,
    or onto `main` when there is none. The commit takes in `main` too unless a file waits, so the PR shows the edits
    alone."""
    tree, parents = main, [main]
    if edit:
        tree, waiting = merged(repo, edit, main)
        parents = [edit, main]
        if waiting or contains(repo, edit, main):
            tree, parents = edit, [edit]
    return commit(repo, with_files(repo, tree, live, typed), parents, f'Live edit: {names(typed)}')


def put_live(repo, now, want):
    """Turn the live files from the tree `now`, which the index holds, into `want`. git writes only what differs, and
    refuses when one of those files has been saved since."""
    git(repo, 'update-index', '-q', '--refresh', ok=(0, 1))
    git(repo, 'read-tree', '-m', '-u', now, want)


def pull_request(repo, branch):
    """The branch's newest PR (`number`, `state`, `url`, `headRefOid`), or None."""
    found = json.loads(_run(repo, ['gh', 'pr', 'list', '--head', branch, '--state', 'all', '--limit', '1',
                                   '--json', 'number,state,url,headRefOid']).stdout or '[]')
    return found[0] if found else None


def settled_part(repo, edit, pr):
    """The newest commit of the edit branch that the merged or closed `pr` holds. Commits after it are still unsettled,
    even ones pushed, since a PR can be settled while a sync runs."""
    if not commit_of(repo, pr['headRefOid']):
        git(repo, 'fetch', '--quiet', 'origin', f'refs/pull/{pr["number"]}/head')
    # First parents are the edit branch's own commits: the others are main's, which the PR can hold newer ones of.
    own = git(repo, 'rev-list', '--first-parent', edit).split()
    return next(c for c in own if contains(repo, pr['headRefOid'], c))


def ours(repo, edit, pr):
    """Whether everything on the open `pr` came from the edit branch. If not, it is somebody else's to finish."""
    return bool(commit_of(repo, pr['headRefOid'])) and contains(repo, edit, pr['headRefOid'])


def open_pull_request(repo, branch, title, files):
    body = (f'These files were edited where they are live, on {platform.node()}, and the edit is in use there now:\n\n'
            + ''.join(f'- `{p}`\n' for p in sorted(files))
            + "\nMerging this sends the edit to every computer.\nClosing it puts main's version back.\n"
              '\nThe background sync (`ship.py --sync-only`) opened this, and adds any further edit made before it is settled.\n')
    return _run(repo, ['gh', 'pr', 'create', '--head', branch, '--base', 'main', '--title', title,
                       '--body', body]).stdout.strip().splitlines()[-1]


def start_review(repo, ensure_session, branch, title, url):
    """Start the Claude session where Russell reviews the PR at `url`, unless the PR has had one: session-mgr's
    `ensure_session` script leaves `<brief>.session` beside the brief once a session starts. Returns rows."""
    brief = Path(repo, '.tmp', branch.replace('/', '-') + '.md')
    if os.path.exists(f'{brief}.session'):
        return []
    # With the calling session's id, the launch would count as that session handing its work over and closing. The other
    # two are ship.py's, to stop sign-in prompts during a sync, and would stop them in every session the launch's Claude
    # daemon starts.
    env = {k: v for k, v in os.environ.items()
           if k not in ('CLAUDE_CODE_SESSION_ID', 'GIT_TERMINAL_PROMPT', 'GCM_INTERACTIVE')}
    try:
        brief.parent.mkdir(exist_ok=True)
        brief.write_text(REVIEW_BRIEF.format(url=url, branch=branch, repo=Path(repo).as_posix()), encoding='utf-8')
        _run(repo, [sys.executable, str(ensure_session), '--title', title, '--cwd', str(repo), '--prompt-file', str(brief),
                    '--model', 'sonnet'], env=env)
    except (SyncError, OSError) as e:
        return [(title, 'config', f'ERR: no session started to review {url}, and the next sync tries again: {e}')]
    return [(title, 'config', f'opened a session to review {url}')]


def drop(repo, branch, on_github):
    """Delete an edit branch here, and on GitHub when `on_github` is set. GitHub may have deleted it already after a
    merge."""
    if on_github:
        git(repo, 'push', '--quiet', 'origin', '--delete', branch, ok=(0, 1, 128))
    git(repo, 'update-ref', '-d', f'refs/remotes/origin/{branch}')
    git(repo, 'update-ref', '-d', f'refs/heads/{branch}')


def sync(repo, ensure_session=None):
    """Bring the checkout to origin's main around this computer's edits, and the edits' PR up to date. Returns ship.py's
    (name, where, status) rows, and raises SyncError. `ensure_session` is the path of session-mgr's ensure-session.py;
    without it no review session starts."""
    branch = git(repo, 'for-each-ref', '--format=%(refname:short)', f'refs/heads/{BRANCHES}').partition('\n')[0]
    edit = commit_of(repo, f'refs/heads/{branch}') if branch else None
    # Asked before the fetch, so that main holds the edit of a PR that reads as merged.
    pr = pull_request(repo, branch) if branch else None
    git(repo, 'fetch', '--quiet', 'origin', 'main')
    if git(repo, 'symbolic-ref', '--quiet', '--short', 'HEAD', ok=(0, 1)) != 'main':
        raise SyncError(f'{repo} is not on main - check out main there')
    before, main = commit_of(repo, 'HEAD'), commit_of(repo, 'refs/remotes/origin/main')
    if not contains(repo, main, before):
        raise SyncError(f"main in {repo} holds commits GitHub's lacks - move them to a branch")
    # A settled PR's edit is taken back out, which leaves main's version of it and whatever was typed since.
    settled = pr and pr['state'] != 'OPEN'
    base = settled_part(repo, edit, pr) if settled else None
    try:
        git(repo, 'reset', '--quiet')
        git(repo, 'add', '--all', '--', LIVE)
        now = git(repo, 'write-tree')
        # The second is what a sync that stopped part way was writing.
        expected = [merged(repo, edit, before)[0], merged(repo, edit, main, base)[0]] if edit else [before, main]
        typed = frozenset.intersection(*(changed(repo, tree, now, LIVE) for tree in expected))
        if typed:
            edit = record(repo, edit, before, now, typed)
            branch = branch or BRANCHES + edit[:12]
            git(repo, 'update-ref', f'refs/heads/{branch}', edit)
        want, waiting = merged(repo, edit, main, base) if edit else (main, frozenset())
        put_live(repo, now, want)
        git(repo, 'update-ref', 'refs/heads/main', main)
    finally:
        git(repo, 'reset', '--quiet')
    rows = [('config', platform.node(), f'at {main[:7]}')]
    left = changed(repo, main, want, LIVE)
    if edit and (settled or not left):
        done_with = settled or not pr or ours(repo, edit, pr)
        if pr and not settled and done_with:  # exits 1 when it has merged since it was read
            _run(repo, ['gh', 'pr', 'close', branch, '--comment', 'The edit is no longer in the live files.'], ok=(0, 1))
        drop(repo, branch, on_github=done_with)
        if not left:
            return rows
        if waiting:
            tree, parent = with_files(repo, edit, want, changed(repo, edit, want, LIVE) - waiting), edit
        else:
            tree, parent = want, main
        edit = commit(repo, tree, [parent], f'Live edit: {names(left)}')
        branch, pr = BRANCHES + edit[:12], None
        git(repo, 'update-ref', f'refs/heads/{branch}', edit)
    return rows + (publish(repo, branch, edit, pr, left, waiting, ensure_session) if edit else [])


def publish(repo, branch, edit, pr, left, waiting, ensure_session):
    """Push the edit branch, open its PR, and start the PR's review session, whichever is still to do. Returns rows."""
    rows, title = [], f'Live edit on {platform.node()}: {names(left)}'
    if pr and not ours(repo, edit, pr):
        rows.append((names(left), 'config', f'waiting: somebody else has pushed to {pr["url"]}, so a later live edit '
                                            'gets its own PR once that one is settled'))
    elif edit != commit_of(repo, f'refs/remotes/origin/{branch}'):
        git(repo, 'push', '--quiet', 'origin', f'{edit}:refs/heads/{branch}')
    url = pr['url'] if pr else open_pull_request(repo, branch, title, left)
    if not pr:
        rows.append((names(left), 'config', f'opened {url}'))
    if ensure_session:
        rows += start_review(repo, ensure_session, branch, title, url)
    return rows + [(names([p]), 'config', f"waiting: the live edit holds back main's change to this file until {url} "
                                          'is merged or closed') for p in sorted(waiting)]
