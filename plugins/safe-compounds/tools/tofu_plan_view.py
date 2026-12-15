"""Print an OpenTofu or Terraform plan file as JSON with every sensitive value
replaced by "(sensitive)", so the plan can be read in a session without its
secrets reaching the context.

    python tools/tofu_plan_view.py users.tfplan
    python tools/tofu_plan_view.py -chdir=infra users.tfplan [--tofu terraform]

`tofu show -json` prints sensitive values in plaintext, so the hook blocks it
(the `show -json` entries of `blocks.json`) and names this script instead. The
script runs `<tofu> [-chdir=DIR] show -json <plan>` itself and prints only:

- `resource_changes`: address, type, name, actions, and the `before` and
  `after` values with every value the plan marks sensitive (`before_sensitive`
  and `after_sensitive`, a flag per attribute or a flag for a whole subtree)
  replaced;
- `output_changes`, redacted the same way;
- `variables`: the names alone, since the plan carries no sensitive flag on a
  variable's value and a variable can hold a secret.

Everything else the plan holds (`prior_state`, `planned_values`,
`configuration`, `resource_drift`) is left out. A document with no
`resource_changes` key, such as a state file, is refused rather than printed,
so an unfamiliar shape never passes through unredacted.
"""
import argparse
import json
import subprocess
import sys

MASK = '(sensitive)'


def redact(value, marks):
    """`value` with each part `marks` flags as sensitive replaced by MASK.
    A mark of True covers the whole subtree; a dict or list of marks covers
    the matching keys or positions; a missing mark leaves the value."""
    if marks is True:
        return MASK
    if isinstance(value, dict) and isinstance(marks, dict):
        return {k: redact(v, marks.get(k)) for k, v in value.items()}
    if isinstance(value, list) and isinstance(marks, list):
        return [redact(v, marks[i] if i < len(marks) else None) for i, v in enumerate(value)]
    return value


def _change(change):
    return {
        'actions': change.get('actions'),
        'before': redact(change.get('before'), change.get('before_sensitive')),
        'after': redact(change.get('after'), change.get('after_sensitive')),
        'after_unknown': change.get('after_unknown'),
    }


def view(plan):
    """The redacted summary of a parsed plan, or None when the document has
    is not a plan: a plan carries `planned_values`, and omits `resource_changes`
    when nothing changes."""
    if 'planned_values' not in plan and 'resource_changes' not in plan:
        return None
    return {
        'format_version': plan.get('format_version'),
        'terraform_version': plan.get('terraform_version'),
        'variables': sorted(plan.get('variables', {})),
        'resource_changes': [
            {'address': rc.get('address'), 'type': rc.get('type'), 'name': rc.get('name'),
             'change': _change(rc.get('change', {}))}
            for rc in plan.get('resource_changes', [])
        ],
        'output_changes': {name: _change(change)
                           for name, change in plan.get('output_changes', {}).items()},
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('plan')
    parser.add_argument('-chdir', default='')
    parser.add_argument('--tofu', default='tofu', choices=['tofu', 'terraform'])
    args = parser.parse_args(argv)
    command = [args.tofu]
    if args.chdir:
        command.append(f'-chdir={args.chdir}')
    command += ['show', '-json', args.plan]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        sys.stderr.write(result.stderr)
        return result.returncode
    summary = view(json.loads(result.stdout))
    if summary is None:
        sys.stderr.write('Not a plan file (no planned_values); refusing to print it.\n')
        return 1
    json.dump(summary, sys.stdout, indent=2)
    sys.stdout.write('\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
