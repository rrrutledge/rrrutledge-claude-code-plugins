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


SORT_FLAGS = {'-r': False, '-k': True, '-o': True, '--reverse': False, '--version': False}
FIND_PREDICATES = {'-name': 1, '-print': 0, '-type': 1, '-version': 0}
GOFMT_FLAGS = {'l': False, 'w': False, 'r': True, 'cpuprofile': True}
PANDOC_FLAGS = {'--toc', '--from', '-o', '-s', '--version'}
WINGET_FLAGS = {'--id': True, '--exact': False, '-e': False}
PDF_HELP = ('Usage: pdftotext [options] <PDF-file> [<text-file>]\n'
            '  -f <int>             : first page to convert\n'
            '  -layout              : maintain original physical layout\n'
            '  -h                   : print usage information\n')


def fake_sort(args):
    """GNU getopt: flags anywhere, in order, each read before anything runs."""
    words = iter(args)
    for word in words:
        if not word.startswith('-') or word == '-':
            continue
        flags = [word.partition('=')[0]] if word.startswith('--') else [f'-{c}' for c in word[1:]]
        for i, flag in enumerate(flags):
            if flag not in SORT_FLAGS:
                return f'sort: unknown option -- {flag.lstrip("-")}'
            if flag == '--version':
                return 'sort (GNU coreutils) 8.32'
            if SORT_FLAGS[flag]:
                if i == len(flags) - 1 and '=' not in word:
                    next(words, None)
                break
    return 'SORTED'


def fake_find(args):
    assert not {'-fprint', '-fls'} & set(args), 'a file flag reached the probe'
    if args == ['--version']:
        return 'find (GNU findutils) 4.10.0'
    words = iter(args)
    for word in words:
        if not word.startswith('-'):
            continue
        if word not in FIND_PREDICATES:
            return f"/usr/bin/find: unknown predicate `{word}'"
        if word == '-version':
            return 'find (GNU findutils) 4.10.0'
        for _ in range(FIND_PREDICATES[word]):
            next(words, None)
    return 'FOUND'


def fake_gofmt(args):
    """Go's flag parser: flags up to the first other word."""
    words = iter(args)
    for word in words:
        if not word.startswith('-'):
            return 'FORMATTED'
        name = word.lstrip('-').partition('=')[0]
        if name not in GOFMT_FLAGS:
            return f'flag provided but not defined: -{name}\nusage: gofmt [flags] [path ...]'
        if GOFMT_FLAGS[name] and '=' not in word:
            next(words, None)
    return 'FORMATTED'


def fake_pandoc(args):
    """Every unknown flag is reported before any value is judged."""
    words = iter(args)
    for word in words:
        flag = word.partition('=')[0]
        if not flag.startswith('-'):
            continue
        if flag not in PANDOC_FLAGS | {'--tab-stop'}:
            return f'Unknown option {flag}.\nTry pandoc --help for more information.'
        if flag in ('-o', '--from') and '=' not in word:
            next(words, None)
    if '--tab-stop=zz' in args:
        return 'Argument of --tab-stop must be a number greater than 0'
    return 'CONVERTED'


def fake_winget(args):
    """The first unknown flag is named, as written, before any command acts."""
    words = iter(args)
    for word in words:
        if word.startswith('-') and word.partition('=')[0] not in WINGET_FLAGS:
            return f"Argument {'name' if word.startswith('--') else 'alias'} was not recognized for the current command: '{word}'"
        if WINGET_FLAGS.get(word):
            next(words, None)
    return 'INSTALLED'


FAKES = {'gh': fake_gh, 'glab': fake_gh, 'tofu': fake_tofu, 'terraform': fake_tofu,
         'sort': fake_sort, 'rm': fake_sort, 'find': fake_find, 'gofmt': fake_gofmt,
         'pandoc': fake_pandoc, 'winget': fake_winget, 'pdftotext': lambda args: PDF_HELP if args == ['-h'] else 'RAN'}
CALLS = []


@pytest.fixture(autouse=True)
def stand_in(monkeypatch):
    CALLS.clear()

    def ask(program, args):
        CALLS.append([program, *args])
        return FAKES[program](args)
    monkeypatch.setattr(unknown_flags, '_ask', ask)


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
    ('sort -k2 f --nosuchflag', '--nosuchflag'),
    ('sort --nosuchflag=3 f', '--nosuchflag'),
    ('rm -rQ x', '-Q'),
    ('find . -name x -nosuchpred', '-nosuchpred'),
    ('find . -fprint=x', '-fprint=x'),
    ('gofmt -r "a -> b" -nosuchflag x.go', '-nosuchflag'),
    ('gofmt --nosuchflag x.go', '--nosuchflag'),
    ('pandoc --toc --nosuchflag in.md', '--nosuchflag'),
    ('pandoc --nosuchflag=3 in.md', '--nosuchflag'),
    ('pdftotext -layout -nosuchflag in.pdf', '-nosuchflag'),
    ('winget install --id x --nosuchflag', '--nosuchflag'),
    ('winget install x --nosuchflag=3 -e', '--nosuchflag'),
    ('winget install -zz x', '-zz'),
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
    'sort -r -k2 f',
    'sort -o',
    'sort -k -x f',
    'rm -r -- -Q',
    'find . -name -nosuchpred -print',
    'find . -fprint out -name x',
    'find . -name',
    'gofmt -l -w .',
    'gofmt -r -x',
    'gofmt -l x.go -nosuchflag',
    'gofmt -l - -nosuchflag',
    'pandoc -o -x.html in.md',
    'pandoc --from',
    'pandoc -s -- -x.md',
    'pdftotext -f -3 -layout in.pdf',
    'pdftotext -layout in.pdf -',
    'iconv -Q x',
    'winget install --exact --id x',
    'winget install --id',
])
def test_leaves_other_calls_alone(command):
    assert block(command) is None
    ran = [call for call in CALLS if FAKES[call[0]](call[1:]) in ('SORTED', 'FOUND', 'FORMATTED', 'CONVERTED', 'RAN', 'INSTALLED')]
    assert not ran, f'a probe ran the call: {ran}'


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


def test_a_bsd_program_is_never_replayed(monkeypatch):
    """BSD rm stops reading flags at the first file name and would delete it."""
    asked = []
    monkeypatch.setattr(unknown_flags, '_ask', lambda program, args: asked.append(args) or 'usage: rm [-f | -i]')
    assert block('rm keep.txt -Q') is None
    assert asked == [['--version']]


@pytest.mark.parametrize('command, asked, blocked', [
    ('ssh -Z host.example hostname', [['-Z']], True),
    ('ssh -p 22 -Z host.example hostname', [['-p'], ['-Z']], True),
    ('ssh host.example uname -Z', [], False),
    ('scp -Z a.txt host.example:.tmp/', [['-Z']], True),
])
def test_ssh_is_asked_one_flag_with_no_host(monkeypatch, command, asked, blocked):
    calls = []
    answers = {'-p': 'ssh: option requires an argument -- p',
               '-Z': f'{command.split()[0]}: unknown option -- Z'}
    monkeypatch.setattr(unknown_flags, '_ask', lambda program, args: calls.append(args) or answers[args[0]])
    assert (block(command) is not None) == blocked
    assert calls == asked


def test_pandoc_is_stopped_before_it_acts():
    block('pandoc -o t.html --print-default-template=html')
    assert CALLS[-1][1] == '--tab-stop=zz'


def test_the_lookup_never_runs_a_program_under_the_working_directory(tmp_path, monkeypatch):
    tool = tmp_path / 'bin' / ('pandoc.exe' if os.name == 'nt' else 'pandoc')
    tool.parent.mkdir()
    tool.write_text('')
    tool.chmod(0o755)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('PATH', 'bin')
    assert unknown_flags._find('pandoc') is None
    monkeypatch.setenv('PATH', str(tool.parent))
    assert unknown_flags._find('pandoc') is None
    # A Git install planted in the repo doesn't count as Git's own folders.
    exe = '.exe' if os.name == 'nt' else ''
    (tmp_path / 'usr' / 'bin').mkdir(parents=True)
    for planted in (tmp_path / f'git{exe}', tmp_path / 'usr' / 'bin' / f'sort{exe}'):
        planted.write_text('')
        planted.chmod(0o755)
    monkeypatch.setenv('PATH', str(tmp_path))
    assert unknown_flags._find('sort') is None


def test_a_repeated_flag_is_looked_up_once():
    block('tofu plan -var a=1 -var b=2 -var c=3')
    assert sum(call[2] == '-var' for call in CALLS) == 1


def test_a_lookup_that_fails_blocks_nothing(monkeypatch):
    monkeypatch.setattr(unknown_flags, '_ask', lambda program, args: '')
    assert block('gh api --nosuchflag') is None
    assert block('tofu plan -nosuchflag') is None
