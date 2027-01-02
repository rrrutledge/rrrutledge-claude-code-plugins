"""Which earlier PRs' rules a merged PR took back, read from the example commands it changed.

A rule PR adds example commands with the decision each must get (tests/corpus_def.py and the
rule_cases.json it loads). When a PR adds an example, or changes an example's decision, this runs the
example through the hook as it was just before the merge. An example that hook approved or blocked, and that
now gets another decision, is part of a rule taken back. A binary search over the earlier merges then
finds the PR that gave it the decision it lost.

It misses a rule taken back in a form no example shows, or one only another test file shows. Its
search assumes the decision changed once: for one that came and went, it can name any of the PRs that
gave it.

Usage, from any folder, on commits of origin/main that this clone has fetched:
    python tools/taken_back.py <merge commit> [<merge commit> ...]
prints a JSON list: {"by": the later PR's number, "pr": the earlier one's, or null when its rule is older
than the search reaches, "was": "allow" | "block", "examples": [{"id", "call", "was", "now"}]}.
"""
import collections
import io
import json
import os
import re
import runpy
import subprocess
import sys
import tarfile
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor

PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = os.path.dirname(os.path.dirname(PLUGIN_DIR))
sys.path.insert(0, os.path.join(PLUGIN_DIR, 'tests'))

from _runner import run_hook, setup_case  # noqa: E402

PLUGIN = 'plugins/safe-compounds'
WAS = {'ALLOW': 'allow', 'BLOCK': 'block'}
THREADS = 8


def git(*args, text=True):
    return subprocess.run(['git', '-C', REPO, *args], capture_output=True, check=True,
                          **({'text': True, 'encoding': 'utf-8'} if text else {})).stdout


def call_of(case):
    """What an example runs, without its name or its decision, so a renamed example is the same one."""
    return json.dumps({k: v for k, v in case.items() if k not in ('id', 'expect')}, sort_keys=True)


class History:
    """The plugin as each commit holds it, unpacked under `folder` the first time it is read."""

    def __init__(self, folder):
        self.folder = folder
        self.lock = threading.Lock()

    def plugin(self, commit):
        path = os.path.join(self.folder, commit)
        with self.lock:
            if not os.path.isdir(path):
                with tarfile.open(fileobj=io.BytesIO(git('archive', commit, PLUGIN, text=False))) as tar:
                    tar.extractall(path, filter='data')
        return os.path.join(path, *PLUGIN.split('/'))

    def examples(self, commit):
        return runpy.run_path(os.path.join(self.plugin(commit), 'tests', 'corpus_def.py'))['CASES']

    def decision(self, commit, case):
        """What the hook at `commit` decides on the example."""
        root = tempfile.mkdtemp(dir=self.folder)
        cwd, payload = setup_case(root, case)
        return run_hook(payload, cwd, os.path.join(root, 'learned.json'), os.path.join(root, 'home'),
                        hook=os.path.join(self.plugin(commit), 'hook.py'))

    def giver(self, merges, case, was):
        """One of `merges` that decides `was` right after one that decides otherwise, or None when the oldest
        already decides it."""
        low, high = 0, len(merges) - 1
        if self.decision(merges[low], case) == was:
            return None
        while high - low > 1:
            middle = (low + high) // 2
            if self.decision(merges[middle], case) == was:
                high = middle
            else:
                low = middle
        return merges[high]


def pr_number(commit):
    """The PR a squash merge came from, by the `(#n)` its subject ends with."""
    found = re.search(r'\(#(\d+)\)$', git('log', '-1', '--format=%s', commit).strip())
    return int(found.group(1)) if found else None


def taken_back(commit, folder):
    """The module docstring's list for one merge commit."""
    if not git('diff', '--name-only', f'{commit}^', commit, '--', f'{PLUGIN}/tests'):
        return []
    history = History(folder)
    parent = git('rev-parse', f'{commit}^').strip()
    before = {call_of(c): c['expect'] for c in history.examples(parent)}
    changed = [c for c in history.examples(commit) if before.get(call_of(c)) != c['expect']]
    with ThreadPoolExecutor(THREADS) as pool:
        lost = [(c, was) for c, was in zip(changed, pool.map(lambda c: history.decision(parent, c), changed))
                if was in WAS and was != c['expect'] and history.decision(commit, c) == c['expect']]
        merges = git('log', '--first-parent', '--reverse', '--format=%H', parent, '--', f'{PLUGIN}/hook.py',
                     f'{PLUGIN}/safe_compounds').split() if lost else []
        givers = list(pool.map(lambda pair: history.giver(merges, *pair), lost))
    found = collections.defaultdict(list)
    for (case, was), giver in zip(lost, givers):
        found[giver and pr_number(giver), WAS[was]].append(
            {'id': case['id'], 'call': case.get('command') or call_of(case), 'was': was, 'now': case['expect']})
    by = pr_number(commit)
    return [{'by': by, 'pr': pr, 'was': was, 'examples': examples} for (pr, was), examples in found.items()]


def main():
    if len(sys.argv) < 2:
        print(__doc__.split('Usage')[1], file=sys.stderr)
        return 2
    found = []
    for commit in sys.argv[1:]:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            found += taken_back(commit, folder)
    print(json.dumps(found, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
