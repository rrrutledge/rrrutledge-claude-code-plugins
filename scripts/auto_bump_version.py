#!/usr/bin/env python
"""Post-merge automation: patch-bump every plugin changed since its last version change.

The failure this prevents: a behavior change lands under plugins/<name>/ while
plugins/<name>/.claude-plugin/plugin.json keeps the same version, so
`claude plugin update` (which keys off the version number) never re-pulls the
new source and the fix silently never ships. A push-to-main workflow runs this,
so an ordinary fix needs no version bump in its PR.

The rule reads main's history alone: a plugin is due when a non-doc file under
it differs from the last first-parent commit that changed its version. So a run
that fails is made up by the next one, and a minor/major bump made in a PR is
left as it is.

For skill plugins the behavior IS markdown - skills/**/SKILL.md and
commands/*.md are the payload, not documentation. So a blanket "*.md is docs"
exemption would skip bumping exactly the changes that most need to ship.
The exemption is therefore narrow: only genuine meta-docs (README, CHANGELOG,
CONTRIBUTING, LICENSE) and anything under a docs/ directory are bump-exempt.

Without --push, writes the bumped plugin.json files in place and stops there.
With --push (the workflow), bumps on top of the latest origin/main, commits and
pushes. A merge that lands in between gets the push rejected, and the bump is
computed again on the new main, which leaves no version line to conflict on.
"""
import json
import pathlib
import re
import subprocess
import sys

PUSH_ATTEMPTS = 5
BOT_IDENTITY = ['-c', 'user.name=github-actions[bot]',
                '-c', 'user.email=github-actions[bot]@users.noreply.github.com']


def git(*args, stderr=None):
    """Return git's stdout; its error text goes to the job log unless `stderr` says otherwise."""
    return subprocess.run(['git', *args], stdout=subprocess.PIPE, stderr=stderr,
                          text=True, encoding='utf-8', check=True).stdout


def file_at(ref, path):
    """Return file contents at a git ref, or None if it doesn't exist there."""
    try:
        return git('show', f'{ref}:{path}', stderr=subprocess.DEVNULL)
    except subprocess.CalledProcessError:
        return None


# Genuine meta-docs that don't change plugin behavior - safe to edit without a
# version bump. Everything else under a plugin (SKILL.md, commands/*.md, scripts,
# hooks, plugin.json) is treated as behavior and requires a bump.
DOC_BASENAMES = {'readme.md', 'changelog.md', 'contributing.md', 'license', 'license.md'}


def is_doc_only(path):
    parts = path.lower().split('/')
    if 'docs' in parts:
        return True
    return parts[-1] in DOC_BASENAMES


def version_of(ref, manifest):
    raw = file_at(ref, manifest)
    if raw is None:
        return None
    try:
        return json.loads(raw).get('version')
    except json.JSONDecodeError:
        return None


def bump_patch(version):
    parts = version.split('.')
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        raise ValueError(f'Not a plain X.Y.Z version, cannot auto-bump: {version!r}')
    major, minor, patch = parts
    return f'{major}.{minor}.{int(patch) + 1}'


def last_version_change(manifest):
    """The newest first-parent commit that gave the manifest a different version; adding the manifest counts."""
    for sha in git('log', '--first-parent', '--format=%H', 'HEAD', '--', manifest).split():
        if version_of(sha, manifest) != version_of(f'{sha}^', manifest):
            return sha


def is_due(plugin, manifest):
    since = last_version_change(manifest)
    changed = git('diff', '--name-only', '--no-renames', since, 'HEAD', '--', f'plugins/{plugin}')
    return any(not is_doc_only(f) for f in changed.splitlines())


def apply_bumps():
    """Patch-bump every due plugin in the working tree; return the manifests written."""
    written = []
    for path in sorted(pathlib.Path('plugins').glob('*/.claude-plugin/plugin.json')):
        manifest = path.as_posix()
        plugin = path.parts[1]
        version = version_of('HEAD', manifest)
        if version is None or not is_due(plugin, manifest):
            continue

        new_version = bump_patch(version)
        updated, count = re.subn(
            r'("version"\s*:\s*")' + re.escape(version) + r'(")',
            r'\g<1>' + new_version + r'\g<2>',
            path.read_text(encoding='utf-8'), count=1,
        )
        if count != 1:
            raise RuntimeError(f'Could not find version string {version!r} to replace in {manifest}')
        path.write_text(updated, encoding='utf-8')
        print(f'{plugin}: auto-bumped {version} -> {new_version}')
        written.append(manifest)
    return written


def bump_and_push():
    for attempt in range(1, PUSH_ATTEMPTS + 1):
        git('fetch', 'origin', 'main')
        git('checkout', '--detach', 'origin/main')
        written = apply_bumps()
        if not written:
            print('No version bumps needed.')
            return 0
        git(*BOT_IDENTITY, 'commit', '-m', 'chore: auto-bump patch version for changed plugins', '--', *written)
        try:
            git('push', 'origin', 'HEAD:main')
            return 0
        except subprocess.CalledProcessError:
            print(f'Push attempt {attempt} of {PUSH_ATTEMPTS} rejected', file=sys.stderr)
    return 1


def main(argv):
    if '--push' in argv:
        return bump_and_push()
    apply_bumps()
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
