"""The nonexistent-flag block, against stand-ins that answer as each CLI does."""
import os

import pytest

from safe_compounds import commands, program_forms, rules, unknown_flags
from safe_compounds.shell import split_segments

GH_FLAGS = {'--help': False, '--jq': True, '-q': True, '--header': True, '-H': True,
            '--include': False, '-i': False, '--title': True}
CURL_FLAGS = {'-s': False, '-o': True, '--data': True}
TOFU_HELP = 'Usage: tofu [global options] plan [options]\n\n  -destroy    x\n  -out=path   x\n'


def fake_cli(program, args):
    if program in ('gh', 'glab'):
        flag = args[-1]
        if not flag.startswith('--') and len(flag) > 2:
            for i, letter in enumerate(flag[1:], 1):
                if f'-{letter}' not in GH_FLAGS:
                    return f"unknown shorthand flag: '{letter}' in -{flag[i:]}"
                if GH_FLAGS[f'-{letter}']:
                    break
            return 'Usage:'
        if flag not in GH_FLAGS:
            return f'unknown flag: {flag}'
        return f'flag needs an argument: {flag}' if GH_FLAGS[flag] else 'Usage:'
    if program == 'curl':
        flag = args[1]
        if flag not in CURL_FLAGS:
            return f'curl: option {flag}: is unknown'
        if len(args) == 2 and CURL_FLAGS[flag]:
            return f'curl: option {flag}: requires parameter'
        return 'curl 8.0'
    if args[:-1] == ['plan']:
        return TOFU_HELP
    return 'Usage: tofu [global options] <subcommand> [args]\n'


@pytest.fixture(autouse=True)
def stand_in(monkeypatch):
    monkeypatch.setattr(unknown_flags, '_ask', fake_cli)


def block(command):
    return unknown_flags.find_unknown_flag_block(split_segments(command))


@pytest.mark.parametrize('command, flag', [
    ('gh api repos/o/r/contents/F -H "Accept: x" --jq . -o .tmp/F', '-o'),
    ('gh api --version 2>&1 | head -3; gh --version', '--version'),
    ('gh api --help --nosuchflag', '--nosuchflag'),
    ('gh api --help -o', '-o'),
    ('glab api --help -Z', '-Z'),
    ('gh api --help -iZ 2>&1 | head -3', '-Z'),
    ('glab api -iZ projects/1', '-Z'),
    ('glab api --help --nosuchflag', '--nosuchflag'),
    ('gh pr list --nosuchflag=3', '--nosuchflag'),
    ('curl -s --nosuchflag https://example.com', '--nosuchflag'),
    ('tofu plan -help -nosuchflag 2>&1 | head -5', '-nosuchflag'),
    ('terraform plan -nosuchflag', '-nosuchflag'),
])
def test_blocks_a_flag_the_program_lacks(command, flag):
    reason = block(command)
    assert reason and f'no `{flag}` flag' in reason


@pytest.mark.parametrize('command', [
    'gh api repos/o/r --jq .name -i',
    'gh api repos/o/r -iq .name',
    'gh api repos/o/r -qZZ',
    'gh api repos/o/r -ih=false',
    'gh pr create --title "-x is broken"',
    'gh pr create --title -x',
    'gh api repos/o/r -- --nosuchflag',
    'gh my-extension --nosuchflag',
    'curl -s -o .tmp/f https://example.com',
    'curl --data -x=1 https://example.com',
    'tofu plan -destroy -out=p -var=a=1 -state=s',
    'tofu nosuchsubcommand -nosuchflag',
    'othercli --nosuchflag',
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


def test_a_lookup_that_fails_blocks_nothing(monkeypatch):
    monkeypatch.setattr(unknown_flags, '_ask', lambda program, args: '')
    assert block('gh api --nosuchflag') is None
    assert block('tofu plan -nosuchflag') is None
