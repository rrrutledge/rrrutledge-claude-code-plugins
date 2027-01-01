#!/usr/bin/env python
"""Merge a PR in any GitHub repo and sync that repo's main checkout; or, with `--sync-only`, update a
computer's Claude config and Claude Code plugins.

This is the whole ship-plugin chain; its SKILL.md covers the two calls a script can't make for itself.
Every step checks the PR's current state first, so rerunning after any stop resumes where it left off.

  1. Resolve the PR (`--pr`, else the open PR for the current branch) and print its title and, in a
     repo that is one of MARKETPLACES, the plugins it touches.
  2. If the session sits in a worktree on the PR's branch, require it clean and pushed, since the
     worktree is discarded after the merge. From anywhere, stop when the local branch holds commits
     the PR lacks.
  3. Mark a draft ready, stop if workflows on the head commit are waiting for approval (a fork PR's
     can be), merge the base branch into the PR branch on GitHub if it's behind, and wait for checks.
  4. Merge by the repo's default method for the viewer, else the first it allows of squash, merge
     commit, and rebase (falling back to `--auto` when branch protection holds it), wait for the merge,
     record the PR's ship-confidence outcome - whether Russell asked for any change before it merged -
     with document-authoring's `code_confidence.py outcome` from the plugin cache (printing its
     `outcome:` line, or a `note:` when it isn't cached, gives no such line, or times out; recording the outcome
     never stops the ship), and delete the remote branch.
  5. From inside a worktree of the PR's repo, stop with exit code 3 and an `EXIT_WORKTREE` line: the
     sync writes to the main checkout, which a worktree-isolated session leaves to be rerun from there.
     The line is always `keep`: the session leaves without deleting anything, and step 7 removes the
     worktree.
  6. Fast-forward the base branch, fast-forward only, so uncommitted work stays in place: pull in the
     checkout that has the base branch checked out (git refuses, and this stops, if the pull would
     touch a file with local changes), or move the branch ref alone when no checkout has it. A clean
     main checkout still on the merged branch switches to the base branch first.
  7. Remove each clean worktree on the merged branch and the local branch itself, keeping a branch that
     holds commits the merged PR lacks. Steps 4 and 7 delete
     branches only for a PR whose head branch is in the PR's own repo, since a fork's branch name can
     match an unrelated branch here.
  8. After a PR into `main` that changes a plugin or the live Claude config (below), run `--sync-only` here and
     on each other computer in the config repo's `computers:` block, all at once, so the change is live on all of
     them. A change in the plugins repo first waits for the version-bump run on the merge commit, since an update
     installs only a version that moved. A computer that can't be reached gets a `note:`, and its next background update
     brings the change. Any other PR into `main` shipped from the live config checkout brings only this computer's
     config up to date.

In the live config checkout itself, `--sync-only` does the work of steps 6 and 7 for `main` and the edit branches,
since a plain pull there refuses any merge that touches a file with a live edit. When that checkout is on another
branch, step 6 puts it back on `main` first.

The drainer also runs `--sync-only` in the background on each of its computers, which covers a PR merged on
GitHub and a computer that was off. For every Claude account on the computer (the main one and each CLAUDE_CONFIG_DIR one
session-mgr knows), it refreshes each of MARKETPLACES that account uses and runs `claude plugin update` on each plugin
installed from one at a version other than the marketplace's, at its recorded scope and from its project's folder,
then the plugin-specific post-steps (Node deps, browser-chauffeur shim, drainer launcher). It also pulls the
computer's clone of the plugins repo, where the drainer hands workers their skill paths, and installs Node
dependencies there; a clone on another branch is an `ERR`. One runs at a time on a computer; another waits.

On a computer with a CONFIG_CHECKOUT, the clone whose `global/` folder ~/.claude links into, `--sync-only` first
brings it to origin's main, and turns an edit made straight to a live file into a PR, with a Claude session where
Russell reviews it (config_sync.py).

An SSH login can't read the GitHub sign-in that a private marketplace and the CONFIG_CHECKOUT need, so a run started
from one hands itself to the signed-in desktop there.

Usage:
  python ship.py [--pr <n>] [--repo <path>] [--admin]   the whole chain
  python ship.py --sync-only                             update this computer's Claude config, plugins and clone
  python ship.py --sync-only --host <host>               the same on another computer, over ssh

`--admin` passes through to `gh pr merge` to override branch protection, and skips the wait for a required
check that has yet to report.
The repo is the main checkout of `--repo` if given, else of the git repo holding the current directory.
`--repo` takes `--pr` with it, since the open PR for the current branch belongs to the current
directory's repo.
`--sync-only` finds the clone itself, so it runs from any directory. It leaves its errors, or nothing, in
`~/.claude/plugin-update-errors.log`, for a caller that runs it in the background.
`--host` takes any name `ssh` accepts for a computer whose ssh login runs bash; a key or port it needs
goes in `~/.ssh/config`. The source sent there is this script's or, once the worktree it ran from is removed, this
computer's marketplace clone's copy, which the sync here falls back to as well. So that computer needs no copy of
its own; a run handed to the desktop there uses the copy in its marketplace clone.

Exit codes: 0 shipped, 1 a line starting `ERR` needs attention, 3 `EXIT_WORKTREE` (see step 5).
"""
import argparse
import contextlib
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

try:
    import config_sync
except ImportError:  # piped over ssh, with no file beside it
    config_sync = None

MARKETPLACE = 'rrrutledge-claude-code-plugins'
PLUGINS_REPO = 'rrrutledge/rrrutledge-claude-code-plugins'
# Russell's own marketplaces and their repos, which every computer keeps current. safe-compounds' enforce.py names them
# too (_OWN_MARKETPLACES), to block a manual update of one and name `--sync-only` instead.
MARKETPLACES = {MARKETPLACE: PLUGINS_REPO, 'personal-ai-pod': 'rrrutledge/personal-ai-pod'}
GH_REPO = PLUGINS_REPO  # the PR's repo; ship() sets it from the checkout's origin
HOME = Path.home()
PLUGINS_HOME = HOME / '.claude' / 'plugins'
INSTALLED = PLUGINS_HOME / 'installed_plugins.json'
CACHE = PLUGINS_HOME / 'cache' / MARKETPLACE
# This script in the marketplace clone, which every computer that updates its plugins has.
MARKETPLACE_SHIP = PLUGINS_HOME / 'marketplaces' / MARKETPLACE / 'plugins/ship-plugin/skills/ship-plugin/scripts/ship.py'
CONFIG_CHECKOUT = HOME / 'Dev' / 'rrrutledge' / 'personal-ai-pod'
POLL_SECONDS = 10
CHECKS_TIMEOUT = 30 * 60
# Runs a script piped to it. An ssh login's PATH can lack the folder Python's install manager uses on Windows;
# it goes first, since a `python` elsewhere on a Windows PATH can be the Microsoft Store's stub.
REMOTE_PYTHON = ('PATH="$HOME/AppData/Local/Python/bin:$PATH"; '
                 '"$(command -v python || command -v python3)" -')
MERGE_TIMEOUT = 30 * 60
BUMP_WORKFLOW = 'version-bump.yml'
BUMP_TIMEOUT = 10 * 60
OUTCOME_TIMEOUT = 3 * 60
SYNC_TIMEOUT = 15 * 60
EXIT_WORKTREE = 3
PR_FIELDS = 'number,url,title,state,isDraft,isCrossRepository,headRefName,headRefOid,baseRefName,mergeCommit,files'


class ShipError(Exception):
    """A stop that needs attention; its message is printed after `ERR: `."""


def run(cmd, cwd=None, timeout=None, env=None, stdin=None):
    # gh and git emit UTF-8 (PR bodies carry emoji); the Windows default code page would fail to decode it.
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding='utf-8', errors='replace',
                          timeout=timeout, env=env, input=stdin)


def last_line(r):
    lines = ((r.stdout or '') + (r.stderr or '')).strip().splitlines()
    return lines[-1] if lines else 'error'


def git(*args, cwd=None):
    """stdout of a git command, or None when it fails."""
    r = run(['git', *args], cwd=cwd)
    return r.stdout.strip() if r.returncode == 0 else None


def gh_json(*args):
    r = run(['gh', *args, '--repo', GH_REPO])
    if r.returncode != 0:
        raise ShipError(f'gh {" ".join(args[:2])}: {last_line(r)}')
    return json.loads(r.stdout or 'null')


def version_key(name):
    """Sort key for a dotted version string, numeric where it can be, so 1.10.1 beats 1.9.0."""
    return [(0, int(x), '') if x.isdigit() else (1, 0, x) for x in name.split('.')]


def newest_version_dir(base):
    versions = [p for p in base.glob('*') if p.is_dir()] if base.exists() else []
    return max(versions, key=lambda p: version_key(p.name)) if versions else None


def newest_cached_file(plugin, relative, caches=()):
    """The copy of `relative` inside the newest cached version of `plugin` that has one, or None. Looks
    in `caches`, else in the main account's cache."""
    hits = [(version_key(p.relative_to(cache / plugin).parts[0]), p)
            for cache in caches or [CACHE] for p in (cache / plugin).glob('*/' + relative)]
    return max(hits, key=lambda hit: hit[0])[1] if hits else None


def wait_for(probe, timeout, what):
    """Poll `probe()` until it returns a non-None value or `timeout` seconds pass. Returns the value."""
    deadline = time.time() + timeout
    while True:
        value = probe()
        if value is not None:
            return value
        if time.time() >= deadline:
            raise ShipError(f'timed out after {timeout // 60} min waiting for {what}')
        time.sleep(POLL_SECONDS)


# --- where the session is ---------------------------------------------------------------------------

def url_slug(url):
    """`owner/repo` (lowercased) from the last two path segments of a remote URL, else None."""
    m = re.search(r'[:/]([^/:@]+)/([^/:]+?)(?:\.git)?/*$', url.strip().lower())
    return f'{m.group(1)}/{m.group(2)}' if m else None


def worktree_entries(porcelain):
    """[{'path', 'branch'}] from `git worktree list --porcelain`; the main checkout is always first."""
    entries = []
    for line in porcelain.splitlines():
        if line.startswith('worktree '):
            entries.append({'path': line[len('worktree '):].strip(), 'branch': None})
        elif line.startswith('branch refs/heads/') and entries:
            entries[-1]['branch'] = line[len('branch refs/heads/'):].strip()
    return entries


def resolve_repo(explicit):
    """(main checkout path, GitHub `owner/repo`, remote name) for `explicit` or the current directory.
    gh picks the repo, the same way it picks the current branch's PR (its `set-default` choice, else its
    own remote order), so the PR number and the merge target always agree; the remote is the one whose
    URL names that repo. Raises when gh can't pick one or no remote names it."""
    entries = worktree_entries(git(*(['-C', explicit] if explicit else []), 'worktree', 'list', '--porcelain') or '')
    if not entries:
        raise ShipError('run from a checkout of the PR\'s GitHub repo, or pass --repo <path>')
    path = entries[0]['path']
    r = run(['gh', 'repo', 'view', '--json', 'nameWithOwner'], cwd=path)
    if r.returncode != 0:
        raise ShipError(f'finding the GitHub repo of {path}: {last_line(r)}')
    slug = json.loads(r.stdout)['nameWithOwner'].lower()
    for remote in (git('remote', cwd=path) or '').split():
        if url_slug(git('remote', 'get-url', remote, cwd=path) or '') == slug:
            return Path(path), slug, remote
    raise ShipError(f'no remote of {path} points at {slug}')


def common_dir(cwd=None):
    d = git('rev-parse', '--path-format=absolute', '--git-common-dir', cwd=cwd)
    return os.path.normcase(os.path.realpath(d)) if d else None


def linked_worktree_branch(repo):
    """The current branch when the working directory is a linked worktree of `repo` (not its main
    checkout), else None. A worktree of some other repo is never removed by the ship, so it is None too."""
    git_dir = git('rev-parse', '--path-format=absolute', '--git-dir')
    common = common_dir()
    if not git_dir or not common or os.path.normcase(os.path.realpath(git_dir)) == common:
        return None
    if common != common_dir(str(repo)):
        return None
    return git('rev-parse', '--abbrev-ref', 'HEAD')


def require_pushed(pr):
    """The worktree on the PR's branch is discarded after the merge, so everything in it must already be
    on the PR."""
    if git('status', '--porcelain'):
        raise ShipError('this worktree has uncommitted changes - commit and push them, then rerun')
    if git('rev-parse', 'HEAD') != pr['headRefOid']:
        raise ShipError("this worktree's HEAD differs from the PR's head - push (or pull) it, then rerun")


# --- the PR ------------------------------------------------------------------------------------------

def resolve_pr(number):
    if number is None:
        r = run(['gh', 'pr', 'view', '--json', 'number'])
        if r.returncode != 0:
            raise ShipError('no --pr given and no open PR for the current branch')
        number = json.loads(r.stdout)['number']
    return gh_json('pr', 'view', str(number), '--json', PR_FIELDS)


def plugins_touched(files):
    return sorted({f.split('/')[1] for f in files if f.startswith('plugins/') and f.count('/') >= 2})


def behind_by(pr):
    # The head commit resolves in the PR's repo even when its branch lives on a fork; the branch name doesn't.
    r = run(['gh', 'api', f'repos/{GH_REPO}/compare/{pr["baseRefName"]}...{pr["headRefOid"]}'])
    if r.returncode != 0:
        raise ShipError(f'comparing the branch with {pr["baseRefName"]}: {last_line(r)}')
    return json.loads(r.stdout).get('behind_by', 0)


def required_checks(branch):
    """Names of the checks the rulesets on `branch` require; empty for a private repo on a free plan, which
    has no rulesets."""
    r = run(['gh', 'api', f'repos/{GH_REPO}/rules/branches/{branch}'])
    if r.returncode != 0:
        if 'Upgrade to GitHub' in (r.stderr or '') + (r.stdout or ''):
            return set()
        raise ShipError(f'reading the checks {branch} requires: {last_line(r)}')
    return {c['context'] for rule in json.loads(r.stdout or '[]') if rule['type'] == 'required_status_checks'
            for c in rule['parameters']['required_status_checks']}


def checks_settled(pr, required):
    """Probe: None while any check is pending; the names of failed checks; None while one named in
    `required` has yet to report; [] when all passed or there are none."""
    r = run(['gh', 'pr', 'checks', str(pr['number']), '--repo', GH_REPO, '--json', 'name,bucket'])
    if 'no checks reported' in (r.stderr or '') + (r.stdout or ''):
        checks = []
    else:
        try:
            checks = json.loads(r.stdout or '[]')
        except ValueError:
            return None
    if any(c.get('bucket') == 'pending' for c in checks):
        return None
    failed = [c['name'] for c in checks if c.get('bucket') in ('fail', 'cancel')]
    if not failed and required - {c['name'] for c in checks}:
        return None
    return failed


def make_mergeable(pr, admin):
    n = str(pr['number'])
    if pr.get('isDraft'):
        r = run(['gh', 'pr', 'ready', n, '--repo', GH_REPO])
        if r.returncode != 0:
            raise ShipError(f'marking ready: {last_line(r)}')
        print('ready: marked the draft ready for review')
    # A fork PR's workflows can be held for a maintainer's approval, and `gh pr checks` reports none of them.
    if gh_json('run', 'list', '--commit', pr['headRefOid'], '--status', 'action_required', '--json', 'workflowName'):
        raise ShipError('workflows are waiting for approval on the PR page, so checks have not run - '
                        'approve them there, then rerun')
    behind = behind_by(pr)
    if behind:
        r = run(['gh', 'pr', 'update-branch', n, '--repo', GH_REPO])
        if r.returncode != 0:
            raise ShipError(f'merging {pr["baseRefName"]} into the branch failed ({last_line(r)}) - '
                            'update the branch, resolving any conflicts, then rerun')
        print(f'updated: merged {behind} new {pr["baseRefName"]} commit(s) into the branch')
        time.sleep(POLL_SECONDS)
    # `--admin` overrides the ruleset, so a required check that never reports can't hold up the merge.
    required = set() if admin else required_checks(pr['baseRefName'])
    what = f'checks (required: {", ".join(sorted(required))})' if required else 'checks'
    failed = wait_for(lambda: checks_settled(pr, required), CHECKS_TIMEOUT, what)
    if failed:
        raise ShipError(f'checks failed: {", ".join(failed)}')
    print('checks: green')


def merge_method():
    """The method the GitHub UI would default to, else the first the repo allows of squash, merge
    commit, and rebase."""
    r = run(['gh', 'repo', 'view', GH_REPO, '--json',
             'viewerDefaultMergeMethod,squashMergeAllowed,mergeCommitAllowed,rebaseMergeAllowed'])
    if r.returncode != 0:
        raise ShipError(f'reading the repo\'s allowed merge methods: {last_line(r)}')
    allowed = json.loads(r.stdout or '{}')
    default = (allowed.get('viewerDefaultMergeMethod') or '').lower()
    if default in ('squash', 'merge', 'rebase'):
        return default
    for key, method in (('squashMergeAllowed', 'squash'), ('mergeCommitAllowed', 'merge'), ('rebaseMergeAllowed', 'rebase')):
        if allowed.get(key):
            return method
    return 'squash'


def merge(pr, admin):
    method = merge_method()
    base = ['gh', 'pr', 'merge', str(pr['number']), '--repo', GH_REPO, f'--{method}']
    r = run(base + (['--admin'] if admin else []))
    if r.returncode == 0:
        print(f'merge: {method}-merged')
        return
    first = last_line(r)
    r = run(base + ['--auto'])
    if r.returncode != 0:
        raise ShipError(f'merge refused: {first}')
    print('merge: queued with --auto until branch protection allows it')


def merged_pr(number):
    """Probe: the PR once merged; raises if it was closed unmerged."""
    data = gh_json('pr', 'view', str(number), '--json', PR_FIELDS)
    if data.get('state') == 'CLOSED':
        raise ShipError(f'PR #{number} was closed without merging')
    return data if data.get('state') == 'MERGED' and data.get('mergeCommit') else None


def record_outcome(url):
    """Record the merged PR's ship-confidence outcome (docstring step 4)."""
    script = newest_cached_file('document-authoring', 'send-confidence/code_confidence.py')
    if not script:
        print('note: outcome not recorded (document-authoring is not in the plugin cache)')
        return
    try:
        r = run([sys.executable, str(script), 'outcome', '--url', url], timeout=OUTCOME_TIMEOUT)
        line = next((l for l in (r.stdout or '').splitlines() if l.startswith('outcome:')), None) or last_line(r)
    except subprocess.TimeoutExpired:
        line = f'timed out after {OUTCOME_TIMEOUT}s'
    print(line if line.startswith('outcome:') else f'note: outcome not recorded ({line})')


def delete_remote_branch(branch):
    run(['gh', 'api', '-X', 'DELETE', f'repos/{GH_REPO}/git/refs/heads/{branch}'])


def unmerged_commits(repo, remote, branch, number, head, base):
    """How many non-merge commits local `branch` holds that neither the PR's `head` nor its `base` has,
    such as one held back for Russell's next turn; None when it can't be told."""
    if git('rev-parse', '--verify', '--quiet', f'refs/heads/{branch}', cwd=str(repo)) is None:
        return 0
    if git('cat-file', '-e', f'{head}^{{commit}}', cwd=str(repo)) is None:
        git('fetch', remote, f'pull/{number}/head', cwd=str(repo))
    count = git('rev-list', '--count', '--no-merges', f'refs/heads/{branch}', f'^{head}',
                f'^refs/remotes/{remote}/{base}', cwd=str(repo))
    return None if count is None else int(count or 0)


def clean_up_local(repo, remote, branch, number, head, base):
    """Remove each clean worktree still on the merged branch, then the local branch. A worktree with
    changes in it stays, and is reported, as does a branch with commits the PR didn't merge."""
    ahead = unmerged_commits(repo, remote, branch, number, head, base)
    kept = False
    for entry in worktree_entries(git('worktree', 'list', '--porcelain', cwd=str(repo)) or '')[1:]:
        if entry['branch'] != branch:
            continue
        if git('-C', entry['path'], 'status', '--porcelain'):
            print(f'kept: worktree {entry["path"]} has uncommitted changes')
            kept = True
        elif git('worktree', 'remove', entry['path'], cwd=str(repo)) is not None:
            print(f'removed: worktree {entry["path"]}')
        else:
            print(f'kept: worktree {entry["path"]} could not be removed')
            kept = True
    if ahead != 0:
        why = 'could not be compared with the PR' if ahead is None else f'has {ahead} commit(s) that did not merge'
        print(f'kept: local branch {branch} {why}')
    elif not kept and git('rev-parse', '--verify', '--quiet', f'refs/heads/{branch}', cwd=str(repo)):
        if git('branch', '-D', branch, cwd=str(repo)) is None:
            print(f'kept: local branch {branch} could not be deleted')


def sync_base(repo, base, remote, merged):
    """Fast-forward `base` without disturbing uncommitted work: pull in the checkout that has it checked
    out, or move the branch ref alone when none does. A clean main checkout still on the `merged` branch
    switches to `base` first, since that branch's work now lives in `base`. Returns the path of the
    checkout on `base`, or None."""
    entries = worktree_entries(git('worktree', 'list', '--porcelain', cwd=str(repo)) or '')
    holder = next((e['path'] for e in entries if e['branch'] == base), None)
    if (not holder and merged and entries and entries[0]['branch'] == merged and not git('status', '--porcelain', cwd=str(repo))
            and git('checkout', base, cwd=str(repo)) is not None):
        holder = entries[0]['path']
    cmd = ['pull', '--ff-only', remote, base] if holder else ['fetch', remote, f'{base}:{base}']
    r = run(['git', *cmd], cwd=holder or str(repo))
    if r.returncode != 0:
        raise ShipError(f'syncing {base} in {holder or repo}: git {" ".join(cmd)}: {last_line(r)}')
    print(f'pulled: {base} in {holder or repo}' + ('' if holder else ' (no checkout is on it, so only the branch moved)'))
    return holder


# --- the cache sync ---------------------------------------------------------------------------------

def install_records(data):
    """(qualified key, plugin name, install record) for every install from one of MARKETPLACES."""
    return [(key, key.split('@', 1)[0], rec) for key, records in sorted(data.get('plugins', {}).items())
            if key.partition('@')[2] in MARKETPLACES for rec in records]


def marketplace_version(key, plugins_home):
    """The version of the plugin `key` names in the refreshed local clone of its marketplace, or None when it can't
    be read. Claude gives a plugin that states no version the first 12 characters of the clone's commit."""
    name, _, marketplace = key.partition('@')
    clone = plugins_home / 'marketplaces' / marketplace
    try:
        manifest = json.loads((clone / 'plugins' / name / '.claude-plugin' / 'plugin.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return manifest.get('version') or (git('rev-parse', 'HEAD', cwd=str(clone)) or '')[:12] or None


def same_folder(a, b):
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def is_project(folder):
    """Whether Claude keeps a project's installs under `folder`: it exists and isn't inside another checkout, as a
    worktree is, since there Claude reads and updates the main checkout's install."""
    if not Path(folder).is_dir():
        return False
    main = worktree_entries(git('worktree', 'list', '--porcelain', cwd=folder) or '')
    return not main or same_folder(main[0]['path'], folder)


def outdated(data, plugins_home):
    """(qualified key, plugin name, scope, project folder or '') for each install whose version differs from its
    marketplace's, or whose versions can't be read. Claude updates a project's install only from that project's
    folder. The drainer comes last: it restarts once its own update lands, and updates plugins as it starts."""
    out = set()
    for key, name, rec in install_records(data):
        wanted, folder = marketplace_version(key, plugins_home), rec.get('projectPath') or ''
        if not (wanted and rec.get('version') == wanted) and (not folder or is_project(folder)):
            out.add((key, name, rec.get('scope', 'user'), folder))
    return sorted(out, key=lambda target: (target[1] == 'drainer', target))


def pkg_dirs_with_deps(root):
    """Every directory under `root` holding a package.json that declares dependencies, skipping any
    node_modules tree (a dependency's own manifest is never ours to install)."""
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d != 'node_modules']
        if 'package.json' not in filenames:
            continue
        try:
            data = json.loads((Path(dirpath) / 'package.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if data.get('dependencies'):
            out.append(Path(dirpath))
    return out


def npm_install(cwd):
    """`npm install` (production deps only) in `cwd`. On Windows npm is a .cmd shim, so it goes through the
    shell to resolve; cwd (which may contain spaces) is handed to the process, never spliced into the
    command string."""
    args = 'npm install --omit=dev --no-audit --no-fund'
    if os.name == 'nt':
        r = subprocess.run(args, cwd=str(cwd), shell=True, capture_output=True, text=True, encoding='utf-8', errors='replace')
    else:
        r = subprocess.run(args.split(), cwd=str(cwd), capture_output=True, text=True, encoding='utf-8', errors='replace')
    return r.returncode == 0, last_line(r)


def package_hash(pkg_dir):
    return hashlib.sha256(b''.join((pkg_dir / f).read_bytes() for f in ('package.json', 'package-lock.json')
                                   if (pkg_dir / f).exists())).hexdigest()


def npm_install_once(pkg_dir):
    """npm_install, unless a mark in node_modules says it already worked for these package files. One that
    fails leaves no mark, so the next run tries it again. Returns a short status, or None for nothing to do."""
    mark = pkg_dir / 'node_modules' / '.deps-installed'
    if mark.exists() and mark.read_text(encoding='utf-8') == package_hash(pkg_dir):
        return None
    ok, tail = npm_install(pkg_dir)
    if not ok:
        return f'ERR (npm install: {tail})'
    mark.parent.mkdir(exist_ok=True)
    mark.write_text(package_hash(pkg_dir), encoding='utf-8')
    return 'ok'


def ensure_node_deps(name, cache):
    """Install the Node dependencies of a plugin's newest cached version, since the cache update lays down
    new source but never runs the skill's install step - without this, a bump that touched a dependency
    leaves the tool dying with `Cannot find module`.

    A package.json with a setup.js beside it bootstraps its own per-user store, so setup.js runs, and does
    nothing when the store is ready; one without resolves deps by Node's upward node_modules walk, so npm
    install runs there.
    Returns a short status, or None when there was nothing to install."""
    cache_dir = newest_version_dir(cache / name)
    if not cache_dir:
        return None
    statuses = []
    for pkg_dir in pkg_dirs_with_deps(cache_dir):
        setup = pkg_dir / 'setup.js'
        if setup.exists():
            r = run(['node', str(setup)])
            statuses.append(None if r.returncode == 0 else f'ERR (setup.js: {last_line(r)})')
        else:
            statuses.append(npm_install_once(pkg_dir))
    statuses = [s for s in statuses if s]
    if not statuses:
        return None
    return 'ok' if all(s == 'ok' for s in statuses) else '; '.join(statuses)


def ensure_checkout_node_deps(repo):
    """Install Node dependencies in the local clone, for the plugins that resolve them by Node's upward
    node_modules walk (a package.json with no setup.js beside it). The drainer hands workers the clone's
    skill paths instead of the blocked cache, and those scripts need node_modules beside their
    package.json. A plugin with a setup.js keeps its dependencies in a per-user store that resolves from
    anywhere. Returns (plugin, 'checkout-deps', status) rows."""
    rows = []
    plugins = Path(repo) / 'plugins'
    for pkg_dir in pkg_dirs_with_deps(plugins):
        if (pkg_dir / 'setup.js').exists():
            continue
        status = npm_install_once(pkg_dir)
        if status:
            rows.append((pkg_dir.relative_to(plugins).parts[0], 'checkout-deps', status))
    return rows


def load_cached_module(script):
    """Import a plugin script from the cache, with the modules beside it importable."""
    sys.path.insert(0, str(script.parent))
    try:
        spec = importlib.util.spec_from_file_location(script.stem, script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(script.parent))


def find_clone():
    """This computer's clone of the plugins repo, the one the drainer hands workers skill paths in, or None
    when it has none or has no drainer."""
    script = newest_cached_file('drainer', 'skills/drainer/scripts/provider_base.py')
    plugins = load_cached_module(script).find_plugins_checkout() if script else None
    return Path(plugins).parent if plugins else None


def sync_clone():
    """Pull this computer's clone and install its Node dependencies. Returns sync()'s kind of rows."""
    try:
        repo = find_clone()
        if not repo:
            return []
        holder = sync_base(repo, 'main', 'origin', None)
        if not holder or not same_folder(holder, repo):
            return [('clone', '-', f'ERR: {repo} is not on main, so workers read old files there - '
                                   'check out main there')]
        return ensure_checkout_node_deps(repo)
    except (ShipError, ImportError, OSError) as e:
        return [('clone', '-', f'ERR: {e}')]


def browser_chauffeur_reshim(caches):
    """browser-chauffeur's scripts resolve helpers through a shim that hardcodes a version path, so re-run
    the newest cached setup.js to re-point it at the new version."""
    setup = newest_cached_file('browser-chauffeur', 'skills/browser-chauffeur/templates/setup.js', caches)
    if not setup:
        return None
    r = run(['node', str(setup)])
    return 'ok' if r.returncode == 0 else 'ERR (re-run browser-chauffeur setup.js manually)'


def drainer_redeploy_launcher(caches):
    """The drainer's scheduled task runs a version-independent copy of launch-drainer.py in
    ~/.claude/drainer/, so re-copy the newest cached launcher there. Skipped when the drainer isn't set
    up on this machine."""
    stable_dir = HOME / '.claude' / 'drainer'
    launcher = newest_cached_file('drainer', 'skills/drainer/scripts/launch-drainer.py', caches)
    if not stable_dir.exists() or not launcher:
        return None
    try:
        shutil.copy2(launcher, stable_dir / 'launch-drainer.py')
        return 'ok'
    except OSError as e:
        return f'ERR ({e})'


POST_STEPS = {
    'browser-chauffeur': ('shim', browser_chauffeur_reshim),
    'drainer': ('launcher', drainer_redeploy_launcher),
}


def account_dirs():
    """Every Claude account's config dir, None for the main one first, from session-mgr's list of
    accounts. Without session-mgr, the main account and the one this process runs under."""
    script = newest_cached_file('session-mgr', 'skills/resume-sessions/scripts/bg_session.py')
    if script:
        return load_cached_module(script).account_config_dirs()
    current = os.environ.get('CLAUDE_CONFIG_DIR')
    return [None, current] if current and Path(current).resolve() != (HOME / '.claude').resolve() else [None]


def account_env(config_dir):
    env = {k: v for k, v in os.environ.items() if k != 'CLAUDE_CONFIG_DIR'}
    if config_dir:
        env['CLAUDE_CONFIG_DIR'] = config_dir
    return env


def marketplaces_used(data, plugins_home):
    """Which of MARKETPLACES an account has added, or has plugins from."""
    try:
        known = json.loads((plugins_home / 'known_marketplaces.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        known = {}
    used = {key.partition('@')[2] for key, _, _ in install_records(data)}
    return [m for m in MARKETPLACES if m in known or m in used]


def sync_account(config_dir):
    """Refresh each of MARKETPLACES that one account uses and update every plugin it has installed from them, at its
    recorded scope. Returns (rows, names updated, that account's cache of MARKETPLACE)."""
    plugins_home = Path(config_dir) / 'plugins' if config_dir else PLUGINS_HOME
    installed = plugins_home / 'installed_plugins.json' if config_dir else INSTALLED
    cache = plugins_home / 'cache' / MARKETPLACE if config_dir else CACHE
    where = f' in {Path(config_dir).name}' if config_dir else ''
    if not installed.exists():
        rows = [] if config_dir else [('-', '-', f'ERR: no installed_plugins.json at {installed}')]
        return rows, set(), cache
    data = json.loads(installed.read_text(encoding='utf-8'))
    env = account_env(config_dir)
    rows, updated = [], set()
    for marketplace in marketplaces_used(data, plugins_home):
        r = run(['claude', 'plugin', 'marketplace', 'update', marketplace], env=env)
        if r.returncode != 0:
            rows.append((marketplace, f'marketplace{where}', f'ERR: {last_line(r)}'))
    data = json.loads(installed.read_text(encoding='utf-8'))
    for key, name, scope, folder in outdated(data, plugins_home):
        r = run(['claude', 'plugin', 'update', key, '--scope', scope], cwd=folder or None, env=env)
        note = last_line(r)
        if r.returncode != 0 and 'not found' in note.lower():
            rows.append((name, scope + where, 'skipped (not in marketplace)'))
            continue
        if r.returncode == 0:
            updated.add(name)
        rows.append((name, scope + where, 'ok' if r.returncode == 0 else f'ERR: {note}'))
    for key, name in sorted({(key, name) for key, name, _ in install_records(data)}):
        deps = ensure_node_deps(name, cache.parent / key.partition('@')[2])
        if deps:
            rows.append((name, f'node-deps{where}', deps))
    return rows, updated, cache


def sync_config():
    """Bring this computer's CONFIG_CHECKOUT up to date (config_sync.py). Returns sync()'s kind of rows."""
    if not CONFIG_CHECKOUT.is_dir():
        return []
    if not config_sync:  # the desktop didn't take the run
        return [('config', '-', 'ERR: needs the signed-in desktop, where the GitHub sign-in can be read')]
    try:
        return config_sync.sync(CONFIG_CHECKOUT, newest_cached_file(
            'session-mgr', 'skills/resume-sessions/scripts/ensure-session.py'))
    except Exception as e:  # the plugins still update
        kind = '' if isinstance(e, config_sync.SyncError) else f'{type(e).__name__}: '
        return [('config', '-', f'ERR: {kind}{e}')]


def sync_in_desktop():
    """When this process is outside the signed-in Windows desktop, as an ssh login is, run `--sync-only` in the desktop
    and return its exit code. None when this process should run it."""
    script = newest_cached_file('session-mgr', 'skills/resume-sessions/scripts/desktop_launch.py')
    if os.name != 'nt' or not script:
        return None
    try:
        desktop = load_cached_module(script)
        if not desktop._outside_desktop(os.getpid()):
            return None
        code, output = desktop.submit(['--sync-only'], str(MARKETPLACE_SHIP))
    except Exception as e:  # the plugins still update, session-mgr's own launcher among them
        print(f'note: not run in the desktop ({type(e).__name__}: {e})')
        return None
    if code == desktop.NOTHING_LAUNCHED and output.startswith('desktop_launch:'):
        print(f'note: {output}')
        return None
    print(output)
    return code


def lock_file(fh):
    """Probe: True once this process holds the lock on `fh`. The system frees it when the process ends."""
    try:
        if os.name == 'nt':
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return None


@contextlib.contextmanager
def one_sync_at_a_time():
    """Hold this computer's plugin-update lock, since a ship and a background run can overlap."""
    path = HOME / '.claude' / 'ship-plugin-sync.lock'
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'a+') as fh:
        wait_for(lambda: lock_file(fh), SYNC_TIMEOUT, 'another plugin update on this computer')
        yield


def give_up():
    """End this process and everything it started, which frees the lock a hung command would hold for good."""
    error = f'ERR: stopped after {SYNC_TIMEOUT // 60} min'
    write_errors([error])
    with contextlib.suppress(OSError, ValueError):  # whoever read this output may be gone
        print(error, flush=True)
    if os.name == 'nt':
        run(['taskkill', '/F', '/T', '/PID', str(os.getpid())])
    os._exit(1)


def write_errors(errors):
    (HOME / '.claude' / 'plugin-update-errors.log').write_text('\n'.join(errors), encoding='utf-8')


def run_sync(step):
    """Run `step`, which returns sync rows, alone on this computer and within SYNC_TIMEOUT. Print the rows and return
    the errors among them."""
    # A sign-in prompt would hold the lock with nobody to answer it.
    os.environ.update(GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='never')
    # An ssh login's PATH lacks the folder claude installs to.
    os.environ['PATH'] = os.environ.get('PATH', '') + os.pathsep + str(HOME / '.local' / 'bin')
    limit = threading.Timer(SYNC_TIMEOUT, give_up)
    limit.daemon = True
    try:
        with one_sync_at_a_time():
            limit.start()
            rows = step()
    except Exception as e:  # a failure comes back as a row, for the caller to print and count
        rows = [('-', '-', f'ERR: {type(e).__name__}: {e}')]
    limit.cancel()
    print_sync(rows)
    return [f'{s}: {name} [{scope}]' for name, scope, s in rows if s.startswith('ERR')]


def sync_only():
    """Update this computer's Claude config, plugins and clone, and leave the errors in the log."""
    code = sync_in_desktop()
    if code is not None:
        return code
    errors = run_sync(lambda: sync_config() + sync() + sync_clone())
    write_errors(errors)
    return 1 if errors else 0


def sync():
    """Sync every account's plugins, then run the machine-wide post-steps once for each plugin any of
    them updated. Returns (plugin, scope-or-step, status) rows."""
    rows, updated, caches = [], set(), []
    for config_dir in account_dirs():
        try:
            account_rows, names, cache = sync_account(config_dir)
        except (OSError, ValueError) as e:
            rows.append(('-', f'in {Path(config_dir or HOME / ".claude").name}', f'ERR: {e}'))
            continue
        rows += account_rows
        updated |= names
        caches.append(cache)
    for name in sorted(updated):
        if name in POST_STEPS:
            label, step = POST_STEPS[name]
            status = step(caches)
            if status:
                rows.append((name, label, status))
    return rows


def print_sync(rows):
    for name, scope, status in rows:
        print(f'{status}: {name} [{scope}]')
    if not rows:
        print(f'nothing to update: every plugin installed from {" or ".join(MARKETPLACES)} is at its marketplace version')


def sync_computer(host=None):
    """Run `--sync-only` on `host` by piping this script's source to its Python, or here in a process of its own, which a hung
    update can end alone. Returns its exit code and what it printed."""
    # Shipping from the PR branch's worktree copy of this file removes that worktree before the sync.
    script = __file__ if os.path.isfile(__file__) else str(MARKETPLACE_SHIP)
    if host:
        # ServerAliveInterval ends the call when the connection drops partway.
        r = run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=15', '-o', 'ServerAliveInterval=15', '--', host,
                 f'{REMOTE_PYTHON} --sync-only'], stdin=Path(script).read_text(encoding='utf-8'))
    else:
        r = run([sys.executable, os.path.abspath(script), '--sync-only'])
    # The sync itself exits 0 or 1 and always prints; anything else means its result never came back.
    if r.returncode not in (0, 1) or not r.stdout:
        raise ShipError(f'no result from the sync on {host or "this computer"}, which may have run in part: {last_line(r)}')
    return r.returncode, r.stdout


def changes_config(pr, slug):
    """Whether the merged PR changed the live Claude config: its live files on main, in CONFIG_CHECKOUT's repo."""
    return (CONFIG_CHECKOUT.is_dir() and pr['baseRefName'] == 'main'
            and any(f['path'].startswith(f'{config_sync.LIVE}/') for f in pr.get('files', []))
            and url_slug(git('remote', 'get-url', 'origin', cwd=str(CONFIG_CHECKOUT)) or '') == slug)


def bump_run(sha):
    """Probe: the version-bump run's conclusion for the push of `sha`, once it has completed."""
    r = run(['gh', 'run', 'list', '--repo', GH_REPO, '--workflow', BUMP_WORKFLOW, '--commit', sha,
             '--json', 'status,conclusion'])
    runs = json.loads(r.stdout or '[]') if r.returncode == 0 else []
    return runs[0]['conclusion'] if runs and runs[0]['status'] == 'completed' else None


def sync_every_computer():
    """Run the background update now, here and on each other computer the config repo's `computers:` block names, all
    at once. Returns 1 when one reported an error."""
    code, others = 0, {}
    script = newest_cached_file('drainer', 'skills/drainer/scripts/drainer_config.py')
    config = CONFIG_CHECKOUT / 'drainer-local' / 'config.md'
    if script and config.exists():
        others = load_cached_module(script).parse_computers(config.read_text(encoding='utf-8'))
    else:
        print(f'note: only this computer is updated now, since the list of the others ({config}) or the drainer that '
              'reads it is missing here. Their next background update brings the change.')
    with ThreadPoolExecutor() as pool:
        syncs = {'this computer': pool.submit(sync_computer), **{
            name: pool.submit(sync_computer, computer['host']) for name, computer in others.items() if computer['host']}}
        for name, sync in syncs.items():
            print(f'on {name}:')
            try:
                result, output = sync.result()
                print(output, end='')
                code = code or result
            except ShipError as e:
                if name in others:
                    print(f'note: {e}. Its next background update brings the change.')
                else:
                    print(f'ERR: {e}')
                    code = 1
    return code


# --- entry point ------------------------------------------------------------------------------------

def ship(number, repo_arg, admin):
    global GH_REPO
    if repo_arg and number is None:
        raise ShipError('--repo needs --pr, since the open PR for the current branch is in this directory\'s repo')
    repo, slug, remote = resolve_repo(repo_arg)
    GH_REPO = slug
    is_plugins = slug == PLUGINS_REPO
    pr = resolve_pr(number)
    is_marketplace = slug in MARKETPLACES.values()
    touched = plugins_touched([f['path'] for f in pr.get('files', [])]) if is_marketplace else []
    print(f'PR #{pr["number"]}: {pr["title"]}')
    if is_marketplace:
        print(f'plugins: {", ".join(touched) or "none"}')
    in_worktree = linked_worktree_branch(repo)
    in_live = same_folder(repo, CONFIG_CHECKOUT)
    # A fork PR's head branch lives in the fork, so a same-named branch here is someone else's. An edit branch in the
    # live checkout is config_sync's, which needs it to tell what the PR settled.
    own_branch = not pr.get('isCrossRepository') and not (in_live and pr['headRefName'].startswith(config_sync.BRANCHES))

    if pr['state'] == 'OPEN':
        if in_worktree == pr['headRefName']:
            require_pushed(pr)
        if own_branch:
            held = unmerged_commits(repo, remote, pr['headRefName'], pr['number'], pr['headRefOid'],
                                    pr['baseRefName'])
            if held is None:
                print(f'note: could not check local branch {pr["headRefName"]} for commits the PR lacks')
            elif held:
                raise ShipError(f'local branch {pr["headRefName"]} has {held} commit(s) that are not on the '
                                'PR - push them, then rerun')
        make_mergeable(pr, admin)
        merge(pr, admin)
    elif pr['state'] == 'CLOSED':
        raise ShipError(f'PR #{pr["number"]} was closed without merging')
    pr = wait_for(lambda: merged_pr(pr['number']), MERGE_TIMEOUT, 'the merge')
    print(f'merged: as {pr["mergeCommit"]["oid"][:7]}')
    record_outcome(pr['url'])
    if own_branch:
        delete_remote_branch(pr['headRefName'])

    if in_worktree:
        print('EXIT_WORKTREE keep')
        print(f'then rerun: python "{MARKETPLACE_SHIP}" --pr {pr["number"]} --repo "{repo}"')
        return EXIT_WORKTREE

    base = pr['baseRefName']
    if not (in_live and base == 'main' and git('symbolic-ref', '--short', 'HEAD', cwd=str(repo)) == 'main'):
        with one_sync_at_a_time() if is_plugins else contextlib.nullcontext():
            sync_base(repo, base, remote, pr['headRefName'] if own_branch else None)
    if own_branch:
        clean_up_local(repo, remote, pr['headRefName'], pr['number'], pr['headRefOid'], base)
    if touched and base == 'main':
        if is_plugins:
            conclusion = wait_for(lambda: bump_run(pr['mergeCommit']['oid']), BUMP_TIMEOUT, 'the version-bump run')
            if conclusion != 'success':
                print(f'note: the version-bump run ended as {conclusion}. Without a new version this update skips the '
                      "change, and the next merge's bump brings it.")
        code = sync_every_computer()
        print('live: on each computer updated above, after a restart of Claude Code or /reload-plugins')
        return code
    if changes_config(pr, slug):
        return sync_every_computer()
    if not (in_live and base == 'main'):
        return 0
    return 1 if run_sync(sync_config) else 0


def utf8_output():
    """A PR title or commit message can hold any character, but a Windows console or pipe defaults to a
    legacy code page that cannot print an emoji, so write UTF-8 and replace what still cannot encode."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')


def main(argv=None):
    utf8_output()
    p = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    p.add_argument('--pr', type=int, help='PR number (default: the open PR for the current branch)')
    p.add_argument('--repo', help="path to a checkout of the PR's repo (default: from cwd)")
    p.add_argument('--admin', action='store_true', help='override branch protection when merging')
    p.add_argument('--sync-only', action='store_true', help="only update a computer's Claude config, plugins and clone of the plugins repo")
    p.add_argument('--host', help='with --sync-only: the computer to update, over ssh (its login runs bash; ~/.ssh/config holds any key or port)')
    args = p.parse_args(argv)
    if args.sync_only and args.repo:
        p.error('--sync-only finds the clone itself, so it takes no --repo')
    if args.host is not None and (not args.host or not args.sync_only):
        p.error('--host names a computer and goes with --sync-only alone')
    try:
        if args.host:
            code, output = sync_computer(args.host)
            print(output, end='')
            return code
        if args.sync_only:
            return sync_only()
        return ship(args.pr, args.repo, args.admin)
    except ShipError as e:
        print(f'ERR: {e}')
        return 1


if __name__ == '__main__':
    sys.exit(main())
