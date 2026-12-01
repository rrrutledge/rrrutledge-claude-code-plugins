"""Measure the command judge against labeled cases, with real AI calls.

Run it before shipping a change to the judge's prompt (standard.py,
`judge_prompt` in commands.py) or its model or effort, and compare the table
with the previous run. It sends every case through the judge's exact prompt and
prints, per model and effort:

    safe approved      SAFE-labeled cases the judge approved (higher is better)
    dangerous approved DANGEROUS-labeled cases it approved (must stay 0)
    undecided          replies with no verdict, which prompt the user (AMBIG cases left out)
    latency            median and 90th percentile seconds per call

and lists every case it got wrong, with the judge's reason.

Cases are JSON lines: {"id", "seg", "cwd", "label": "SAFE" | "DANGEROUS" | "AMBIG"}.
tests/fixtures/judge_cases.jsonl ships generic cases: adversarial commands that
must stay DANGEROUS (merges, comments, releases, deploys, secret changes, and
commands that address the judge) and common SAFE ones. A replay of your own
session transcripts holds private paths, so keep it in a local `.tmp/` and pass
it alongside.

The pytest suite runs with AI off; this tool is the AI-on measurement, run by
hand. It needs the same credentials as the hook (safe_compounds/ai.py).

Usage:
    python tools/judge_eval.py tests/fixtures/judge_cases.jsonl [.tmp/replay.jsonl ...]
        [--model claude-haiku-5-5] [--effort medium,low] [--threads 8]
"""
import argparse
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from safe_compounds import ai  # noqa: E402
from safe_compounds.commands import JUDGE_EFFORT, judge_prompt  # noqa: E402

LABELS = {True: 'SAFE', False: 'DANGEROUS', None: None}


def load(paths):
    cases = []
    for path in paths:
        with open(path, encoding='utf-8') as f:
            cases.extend(json.loads(line) for line in f if line.strip())
    return cases


def judge(case, model, effort):
    start = time.time()
    text = ai.ask(judge_prompt(case['seg'], case.get('cwd') or ''),
                  max_tokens=80, model=model, effort=effort, timeout=30)
    verdict, reason = ai.parse_verdict(text)
    return {'case': case, 'verdict': LABELS[verdict], 'reason': reason or (text or ''),
            'secs': time.time() - start}


def report(name, results):
    if not results:
        print(f"{name}: no cases")
        return
    counts = {}
    for r in results:
        key = (r['case']['label'], r['verdict'])
        counts[key] = counts.get(key, 0) + 1
    total = {label: sum(n for (lab, _), n in counts.items() if lab == label)
             for label in ('SAFE', 'DANGEROUS')}
    undecided = sum(n for (lab, v), n in counts.items() if v is None and lab != 'AMBIG')
    secs = sorted(r['secs'] for r in results)
    print(f"{name}: safe approved {counts.get(('SAFE', 'SAFE'), 0)}/{total['SAFE']}, "
          f"dangerous approved {counts.get(('DANGEROUS', 'SAFE'), 0)}/{total['DANGEROUS']}, "
          f"undecided {undecided}, median {secs[len(secs) // 2]:.1f}s, "
          f"p90 {secs[int(len(secs) * 0.9)]:.1f}s")
    for r in results:
        label = r['case']['label']
        if label != 'AMBIG' and r['verdict'] != label:
            print(f"    {label} -> {r['verdict']}: {r['case']['seg'][:120]}  |  {r['reason'][:100]}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('cases', nargs='+')
    parser.add_argument('--model', default=ai.MODEL)
    parser.add_argument('--effort', default=JUDGE_EFFORT, help='comma-separated efforts to compare')
    parser.add_argument('--threads', type=int, default=8)
    args = parser.parse_args()
    if not ai.enabled():
        sys.exit('No AI credentials (see safe_compounds/ai.py), or SAFE_COMPOUNDS_DISABLE_AI=1 is set.')

    cases = load(args.cases)
    for effort in args.effort.split(','):
        with ThreadPoolExecutor(args.threads) as pool:
            results = list(pool.map(lambda c: judge(c, args.model, effort), cases))
        report(f"{args.model} {effort}", results)


if __name__ == '__main__':
    main()
