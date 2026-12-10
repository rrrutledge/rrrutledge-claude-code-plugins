"""The nonexistent-flag block, against stand-ins that answer as each CLI does."""
import os

import pytest

from safe_compounds import commands, program_forms, rules, unknown_flags
from safe_compounds.shell import split_segments

GH_FLAGS = {'--help': False, '--jq': True, '-q': True, '--header': True, '-H': True,
            '--include': False, '-i': False, '--title': True}
CURL_FLAGS = {'-s': False, '-o': True, '--data': True}
TOFU_HELP = 'Usage: tofu [global options] plan [options]\n\n  -destroy    x\n  -out=path   x\n'


SORT_FLAGS = {'-r': False, '-o': True, '-k': True, '--reverse': False}
FIND_FLAGS = {'-name': True, '-type': True, '-print': False, '-mtime': True, '-exec': True}
ICONV_FLAGS = {'-c': False, '-f': True}
GOFMT_FLAGS = {'-l': False, '-r': True, '-w': False}
PANDOC_HELP = ('pandoc [OPTIONS] [FILES]\n'
               '  -f FORMAT, -r FORMAT  --from=FORMAT, --read=FORMAT\n'
               '  -o FILE               --output=FILE\n'
               '  -s[true|false]        --standalone[=true|false]\n'
               '                        --toc[=true|false], --table-of-contents[=true|false]\n'
               '                        --toc-depth=NUMBER\n'
               '  -v                    --version\n')
PDFTOTEXT_HELP = ('Usage: pdftotext [options] <PDF-file> [<text-file>]\n'
                  '  -f <int>             : first page to convert\n'
                  '  -layout              : maintain original physical layout\n')
PIP_INSTALL_HELP = ('Usage:\n  pip install [options] -r <requirements file> ...\n'
                    '  -r, --requirement <file>    Install from the given requirements file. Use\n'
                    '                              --upgrade to replace.\n'
                    '  -U, --upgrade               Upgrade all specified packages.\n'
                    '  --upgrade-strategy <upgrade_strategy>\n'
                    '  --pre                       Include pre-release versions.\n'
                    '  --prefix <dir>              Installation prefix.\n')
PIP_HIDDEN = {'--no-python-version-warning'}


def in_order(flags, flag, last, unknown, answer):
    if flag not in flags:
        return unknown.format(flag)
    return unknown.format(last) if flags[flag] else answer


def fake_cli(program, args):
    if program == 'sort':
        return in_order(SORT_FLAGS, args[0], args[2], 'sort: unknown option -- {}', 'sort (GNU coreutils) 8.32')
    if program == 'find':
        return in_order(FIND_FLAGS, args[0], args[2], "find: unknown predicate `{}'", 'find (GNU findutils)')
    if program == 'iconv':
        flag, last = args[0], args[2]
        if flag not in ICONV_FLAGS or (ICONV_FLAGS[flag] and last != '--version'):
            return 'Usage: iconv [-c] [-f fromcode] [file ...]'
        return 'iconv (GNU libiconv 1.19)'
    if program == 'gofmt':
        return in_order(GOFMT_FLAGS, args[0], args[2], 'flag provided but not defined: {}', 'usage: gofmt')
    if program == 'pandoc':
        return PANDOC_HELP
    if program == 'pdftotext':
        return PDFTOTEXT_HELP
    if program == 'pip':
        if args == ['install', '--help']:
            return PIP_INSTALL_HELP
        return 'Usage: pip install' if args[1] in PIP_HIDDEN else f'no such option: {args[1]}'
    if program in ('gh', 'glab'):
        flag = args[-1]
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
    ('glab api --help --nosuchflag', '--nosuchflag'),
    ('gh pr list --nosuchflag=3', '--nosuchflag'),
    ('curl -s --nosuchflag https://example.com', '--nosuchflag'),
    ('tofu plan -help -nosuchflag 2>&1 | head -5', '-nosuchflag'),
    ('terraform plan -nosuchflag', '-nosuchflag'),
    ('sort -k2 --nosuchflag f', '--nosuchflag'),
    ('sort -Q f', '-Q'),
    ('find . -name x -nosuchpred', '-nosuchpred'),
    ('iconv -Q f', '-Q'),
    ('pip install --pre --nosuchflag x', '--nosuchflag'),
    ('pip install --upgrade -Q x', '-Q'),
    ('pandoc --toc --nosuchflag in.md', '--nosuchflag'),
    ('find . -exec grep -l x {} \\; -nosuchpred', '-nosuchpred'),
    ('gofmt -r "a -> b" -nosuchflag x.go', '-nosuchflag'),
    ('pandoc --nosuchflag in.md', '--nosuchflag'),
    ('pandoc -Q in.md', '-Q'),
    ('pdftotext -nosuchflag in.pdf', '-nosuchflag'),
    ('pip install -U --nosuchflag x', '--nosuchflag'),
])
def test_blocks_a_flag_the_program_lacks(command, flag):
    reason = block(command)
    assert reason and f'no `{flag}` flag' in reason


@pytest.mark.parametrize('command', [
    'gh api repos/o/r --jq .name -i',
    'gh pr create --title "-x is broken"',
    'gh pr create --title -x',
    'gh api repos/o/r -- --nosuchflag',
    'gh my-extension --nosuchflag',
    'curl -s -o .tmp/f https://example.com',
    'curl --data -x=1 https://example.com',
    'tofu plan -destroy -out=p -var=a=1 -state=s',
    'tofu nosuchsubcommand -nosuchflag',
    'othercli --nosuchflag',
    'sort -o -out.txt -r --reverse f',
    'sort -rQ f',
    'find . -name -x -mtime -1 -print',
    'find . -exec grep -l -q x {} \\; -print',
    'find . -execdir grep -l -q x {} + -print',
    'find . -fprintf out -x -print',
    'find . -fls=out -print',
    'find . -fprintf=out -x -print',
    'iconv -c -f -x f',
    'gofmt -l -w x.go -nosuchflag',
    'pandoc -s --toc --stand -f gfm --from=gfm -fgfm -o out.html in.md',
    'pdftotext -layout -f 1 in.pdf',
    'pip install -r -req.txt --upgrade --req r.txt --no-python-version-warning x',
    'pip -q install x --nosuchflag',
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
    missing = ruled - checked - set(unknown_flags.NOT_CHECKED)
    assert not missing, f'give each a flag check (see the unknown_flags.py docstring): {sorted(missing)}'
    assert not checked & set(unknown_flags.NOT_CHECKED)


def test_a_lookup_that_fails_blocks_nothing(monkeypatch):
    monkeypatch.setattr(unknown_flags, '_ask', lambda program, args: '')
    assert block('gh api --nosuchflag') is None
    assert block('tofu plan -nosuchflag') is None
    for command in ('sort -Q f', 'find . -nosuchpred', 'iconv -Q','pandoc -Q', 'pip install -Q'):
        assert block(command) is None
