"""The nonexistent-flag block, against stand-ins that answer as each CLI does."""
import os

import pytest

from safe_compounds import commands, program_forms, rules, unknown_flags
from safe_compounds.shell import split_segments

# flag -> whether it takes a value
GH_FLAGS = {'--help': False, '--jq': True, '-q': True, '-H': True, '-i': False, '-d': False,
            '-t': True, '--title': True, '-R': True, '--json': True}
TOFU_FLAGS = {'destroy': False, 'out': True, 'var': True, 'state-out': True, 'parallelism': int}


def fake_gh(args):
    words = iter(args)
    for word in words:
        if not word.startswith('-'):
            continue
        name = word.partition('=')[0]
        letters = [name] if name.startswith('--') else [f'-{c}' for c in name[1:]]
        for i, flag in enumerate(letters):
            if flag not in GH_FLAGS:
                return (f'unknown flag: {flag}' if flag.startswith('--')
                        else f"Unknown shorthand flag: '{flag[1]}' in {word}.")
            if GH_FLAGS[flag]:
                if i == len(letters) - 1 and '=' not in word:
                    next(words, None)
                break
    return 'Usage:'


def fake_tofu(args):
    words = iter(args[1:])
    for word in words:
        name, equals, _ = word.lstrip('-').partition('=')
        if name not in TOFU_FLAGS:
            return f'flag provided but not defined: -{name}'
        if TOFU_FLAGS[name] and not equals:
            value = next(words, None)
            if TOFU_FLAGS[name] is int:
                return f'invalid value "{value}" for flag -{name}: parse error'
    return 'Usage:'


@pytest.fixture(autouse=True)
def stand_in(monkeypatch):
    monkeypatch.setattr(unknown_flags, '_ask',
                        lambda program, args: (fake_gh if program in ('gh', 'glab') else fake_tofu)(args))


def block(command):
    return unknown_flags.find_unknown_flag_block(split_segments(command))


@pytest.mark.parametrize('command, flag', [
    ('gh api repos/o/r/contents/F -H "Accept: x" --jq . -o .tmp/F', '-o'),
    ('gh api --version 2>&1 | head -3; gh --version', '--version'),
    ('gh api --help --nosuchflag', '--nosuchflag'),
    ('gh api --help -o', '-o'),
    ('gh api --help -Z -i', '-Z'),
    ('gh api --help -iZ', '-Z'),
    ('glab api --help -Z', '-Z'),
    ('glab api --help --nosuchflag', '--nosuchflag'),
    ('gh pr -R o/r view 12 --nosuchflag=3', '--nosuchflag'),
    ('tofu plan -a -c -e', '-a'),
    ('tofu plan -help -nosuchflag 2>&1 | head -5', '-nosuchflag'),
    ('tofu -chdir=x plan -destroy -out p -nosuchflag=1', '-nosuchflag'),
    ('terraform plan -nosuchflag', '-nosuchflag'),
])
def test_blocks_a_flag_the_program_lacks(command, flag):
    reason = block(command)
    assert reason and f'no `{flag}` flag' in reason


@pytest.mark.parametrize('command', [
    'gh api repos/o/r --jq .name -i',
    'gh pr -R o/r view 12 --json state',
    'gh pr create -dt "-x is broken"',
    'gh pr create --title -x',
    'gh api repos/o/r -- --nosuchflag',
    'gh my-extension --nosuchflag',
    'gh pr list $FLAGS --nosuchflag',
    'gh pr view 1 --j{q=.a,son=a}',
    'gh pr create --title \\\n  "-x is broken"',
    'tofu plan -destroy -out=p -var=a=1 -state-out=s',
    'tofu plan -out -nosuchflag',
    'tofu plan -parallelism -5',
    'tofu apply -nosuchflag',
    'curl --nosuchflag https://example.com',
])
def test_leaves_other_calls_alone(command):
    assert block(command) is None


def test_points_a_version_flag_at_the_program():
    assert 'run `gh --version`' in block('gh api --version')


def test_every_program_with_a_rule_has_a_flag_check_decision():
    specs = os.path.join(os.path.dirname(unknown_flags.__file__), 'specs')
    ruled = (set(rules.load_rules()) | set(program_forms.CHECKERS) | set(commands.SUBCOMMAND_SPECS)
             | {name[:-5] for name in os.listdir(specs) if name.endswith('.json')})
    checked = set(unknown_flags._CHECKS)
    missing = ruled - checked - unknown_flags.NOT_CHECKED
    assert not missing, f'give each a flag check (see the unknown_flags.py docstring): {sorted(missing)}'
    assert not checked & unknown_flags.NOT_CHECKED


def test_an_echoed_value_is_not_a_rejected_flag(monkeypatch):
    monkeypatch.setattr(unknown_flags, '_ask',
                        lambda program, args: 'invalid argument "unknown flag: --zzz" for "-L, --limit" flag')
    assert block('gh pr list -L "unknown flag: --zzz"') is None


def test_a_lookup_that_fails_blocks_nothing(monkeypatch):
    monkeypatch.setattr(unknown_flags, '_ask', lambda program, args: '')
    assert block('gh api --nosuchflag') is None
    assert block('tofu plan -nosuchflag') is None
