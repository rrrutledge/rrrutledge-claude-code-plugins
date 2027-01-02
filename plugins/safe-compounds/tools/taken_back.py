"""Which earlier PRs' rules a merged PR took back, read from the example commands whose decision it changed.

A rule PR adds example commands with the decision each must get (tests/corpus_def.py and the rule_cases.json it loads).
A later PR that changes the decision of an example away from ALLOW or BLOCK took back that part of the rule of the PR
that gave the example its decision. A binary search over the earlier merges finds that PR. For a decision that came and
went, the search can name any of the PRs that gave it.

It misses a rule narrowed only by new examples, a rule no example shows, and an example that was deleted or reworded.
New examples stay out because they mostly come from PRs that close one unusual command form across many older rules at once, and
those rules still stand.

Usage, from any folder, on a commit of origin/main that this clone has fetched:
    python tools/taken_back.py <merge commit>
prints a JSON list: {"pr": the earlier PR's number, or null for a commit that came from none, "was": "allow" | "block",
"examples": [{"call", "now"}]}.
"""
import collections
import functools
import json
import os
import re
import runpy
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
TESTS = 'plugins/safe-compounds/tests'
WAS = {'ALLOW': 'allow', 'BLOCK': 'block'}


def git(*args):
    return subprocess.run(['git', '-C', REPO, *args], capture_output=True, check=True, text=True, encoding='utf-8').stdout


@functools.cache
def decisions(commit):
    """{an example, as JSON without its name or its decision, so a renamed one is the same: its decision at `commit`}."""
    with tempfile.TemporaryDirectory() as folder:
        for path in git('ls-tree', '--name-only', commit, f'{TESTS}/corpus_def.py', f'{TESTS}/rule_cases.json').split():
            with open(os.path.join(folder, os.path.basename(path)), 'w', encoding='utf-8') as fh:
                fh.write(git('show', f'{commit}:{path}'))
        cases = runpy.run_path(os.path.join(folder, 'corpus_def.py'))['CASES']
    return {json.dumps({k: v for k, v in c.items() if k not in ('id', 'expect')}, sort_keys=True): c['expect'] for c in cases}


def giver(merges, example, decision):
    """The one of `merges`, oldest first, that gave the example the decision the newest still has."""
    low, high = -1, len(merges) - 1
    while high - low > 1:
        middle = (low + high) // 2
        if decisions(merges[middle]).get(example) == decision:
            high = middle
        else:
            low = middle
    return merges[high]


def pr_number(commit):
    """The PR a squash merge came from, by the `(#n)` its subject ends with."""
    found = re.search(r'\(#(\d+)\)$', git('log', '-1', '--format=%s', commit).strip())
    return int(found.group(1)) if found else None


def taken_back(commit):
    """The module docstring's list for one merge commit."""
    merges = git('log', '--first-parent', '--reverse', '--format=%H', commit, '--',
                 f'{TESTS}/corpus_def.py', f'{TESTS}/rule_cases.json').split()
    if merges[-1:] != [git('rev-parse', commit).strip()] or len(merges) == 1:
        return []
    earlier, now = merges[:-1], decisions(commit)
    found = collections.defaultdict(list)
    for example, was in decisions(earlier[-1]).items():
        if was in WAS and now.get(example, was) != was:
            call = json.loads(example).get('command') or example
            found[pr_number(giver(earlier, example, was)), WAS[was]].append({'call': call, 'now': now[example]})
    return [{'pr': pr, 'was': was, 'examples': examples} for (pr, was), examples in found.items()]


def main():
    if len(sys.argv) != 2:
        print(__doc__.split('Usage')[1], file=sys.stderr)
        return 2
    print(json.dumps(taken_back(sys.argv[1]), indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
