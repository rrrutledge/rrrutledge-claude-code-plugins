"""Block a call that passes a flag its program doesn't have.

Such a call fails however it is answered, so a prompt for it asks the user to
judge a mistake. The hook asks the installed program's own flag parser and,
when the parser rejects a flag, blocks with the flag's name so the caller fixes
it. A block can't be overridden, so only that rejection blocks.

Only a call already headed for a prompt is looked up, and asking must never run
the call itself, so each program is asked in a form verified to only print:

- `gh`, `glab`: the whole call replayed as a help request, with `--help` right
  after the subcommand words and twice at the end, so a flag that takes a value
  can swallow one and help stays on. Only a built-in group is asked, since an
  alias or extension would run (the comment on `HELP_GROUPS` in approve.py).
- `tofu plan`, `terraform plan`: `plan <flag> -sc-sentinel1 -sc-sentinel2`, one
  flag at a time. The parser stops at the first flag it doesn't know, so nothing
  runs: it names the flag asked about, or a sentinel when that flag exists.
- The programs in `_REPLAYED`: the whole call with a stop and a sentinel added
  at the end. Each of these parsers reads every flag before acting, and rejects
  a flag it doesn't know at the point it reads it, so a call with one is named
  and stops there. A call without one reaches the stop, which prints, or, when
  its last flag takes the stop as a value, the sentinel, which is rejected.
  Each entry says what has to be left out first.
- The PDF tools in `_HELP_LISTED`: their parser takes a flag it doesn't know as
  a file name, so it never names one, but their help lists every flag and the
  kind of value each takes, so the call's flags are looked up there.

On Windows the copy Git Bash runs is the one asked, since the hook's own PATH
finds Windows' `sort.exe` and `find.exe` first.

Every program with a spec, an entry in tool_rules.json, or a checker in
program_forms.py or `SUBCOMMAND_SPECS` belongs in `_CHECKS` or `NOT_CHECKED`,
and a test fails until it is in one. Give a new program a check:
run it with a made-up flag in a form that only prints, from a script so the hook
isn't asked about the made-up flag, and add the form to `_CHECKS` when it
rejects the flag. A new program goes in `NOT_CHECKED` only when no such form
exists or the program isn't installed to try. The comment on `NOT_CHECKED` says
why each entry is there.

A call keeps prompting when its program has no check, when it holds a shell
expansion that could turn into any flag, or when the lookup fails or gets an
unrecognized answer.
"""
import itertools
import os
import re
import shutil
import subprocess
import tempfile

from .approve import _HELP_WORD, HELP_GROUPS
from .shell import shell_tokenize, strip_redirections

_COBRA_GROUPS = {name: groups | {'api', 'auth'} for name, groups in HELP_GROUPS.items()}
# Anchored to the line's start, since an error about a bad value echoes the value.
_COBRA_UNKNOWN = re.compile(r"^\W*(?:unknown flag: (--[\w-]+)|unknown shorthand flag: '(\w)' in)", re.I | re.M)
_TF_UNKNOWN = re.compile(r'flag provided but not defined: -+([\w-]+)')
_TF_FLAG = re.compile(r'--?[A-Za-z][\w-]*')
_HELP_FLAGS = {'-h', '-help', '--help'}
# A variable or substitution anywhere, or a brace or wildcard in a flag.
_EXPANDS = re.compile(r'[$`]|^-[^=]*[{*?\[]')
_SENTINELS = ['-sc-sentinel1', '-sc-sentinel2']


def _git_root():
    """The Git for Windows install folder, found from `git` on PATH, which may
    be its `cmd` or its `mingw64/bin` copy."""
    git = shutil.which('git')
    if not git:
        return None
    folder = os.path.dirname(os.path.abspath(git))
    for _ in range(3):
        if os.path.isdir(os.path.join(folder, 'usr', 'bin')):
            return folder
        folder = os.path.dirname(folder)
    return None


def _find(program):
    """The file bash would run for `program`: Git's own folders first on
    Windows, as Git Bash searches them. Never one in the working directory,
    which Windows would otherwise search first, and never a Windows `.cmd` or
    `.bat` shim, since cmd.exe would read an `&` in an argument as the start of
    another command."""
    root = _git_root() if os.name == 'nt' else None
    if root:
        for folder in (('mingw64', 'bin'), ('usr', 'bin')):
            own = os.path.join(root, *folder, program + '.exe')
            if os.path.isfile(own):
                return own
    found = shutil.which(program)
    if (not found or os.path.dirname(os.path.abspath(found)) == os.getcwd()
            or found.lower().endswith(('.cmd', '.bat'))):
        return None
    return os.path.abspath(found)


def _ask(program, args):
    """What `program args` prints, or '' when it can't be asked.
    `POSIXLY_CORRECT` is left out, since it makes a GNU program stop reading
    flags at the first other word, which would turn the stop into a file name."""
    path = _find(program)
    if not path or os.environ.get('SAFE_COMPOUNDS_NO_FLAG_LOOKUP'):
        return ''
    env = {name: value for name, value in os.environ.items() if name != 'POSIXLY_CORRECT'}
    try:
        result = subprocess.run([path, *args], capture_output=True, timeout=5, env=env,
                                stdin=subprocess.DEVNULL, cwd=tempfile.gettempdir(),
                                encoding='utf-8', errors='replace')
    except (OSError, subprocess.SubprocessError):
        return ''
    return result.stdout + result.stderr


def _check_cobra(program, args):
    words = list(itertools.takewhile(_HELP_WORD.fullmatch, args))
    if not words or words[0] not in _COBRA_GROUPS[program]:
        return None
    rest = itertools.takewhile(lambda arg: arg != '--', args[len(words):])
    found = _COBRA_UNKNOWN.search(_ask(program, [*words, '--help', *rest, '--help', '--help']))
    if not found:
        return None
    return words, found[1] or f'-{found[2]}'


def _check_terraform(program, args):
    """Flags before the subcommand are global ones and go unchecked. Only
    `plan` is known to reject a flag it doesn't have before doing anything."""
    args = list(itertools.dropwhile(lambda arg: arg.startswith('-'), args))
    if args[:1] != ['plan']:
        return None
    is_value = False
    for word in args[1:]:
        if word == '--':
            break
        if is_value:
            is_value = False
            continue
        flag, equals, _ = word.partition('=')
        if not _TF_FLAG.fullmatch(flag) or flag in _HELP_FLAGS:
            continue
        found = _TF_UNKNOWN.search(_ask(program, ['plan', flag, *_SENTINELS]))
        if not found:
            # Not an answer about any flag, as when the value sentinel doesn't
            # parse as a number: the flag exists and takes the next word.
            is_value = not equals
        elif found[1] == flag.lstrip('-'):
            return ['plan'], flag
        else:
            is_value = not equals and found[1] == _SENTINELS[1].lstrip('-')
    return None


def _up_to_double_dash(args):
    return list(itertools.takewhile(lambda arg: arg != '--', args))


# `find` flags left out of its replay: each opens its file while the flags are
# still being read. The count is how many words each takes.
_FIND_FILE_FLAGS = {'-fls': 1, '-fprint': 1, '-fprint0': 1, '-fprintf': 2, '-files0-from': 1}


def _find_args(args):
    """`find` args without each of `_FIND_FILE_FLAGS` and its values. `find`
    reads a `-exec` command's words itself without running them, so they stay,
    and it has no `--` that ends its flags."""
    kept, skip = [], 0
    for word in args:
        if skip:
            skip -= 1
        elif word in _FIND_FILE_FLAGS:
            skip = _FIND_FILE_FLAGS[word]
        else:
            kept.append(word)
    return kept


_GO_VALUE_FLAG = re.compile(r'^\s+-([\w.-]+) \w+$', re.M)


def _gofmt_args(args):
    """`gofmt` args up to its first file name, since Go reads no flags after
    one and would format the files with the stop among them. The flags that
    take the next word as their value are read from `gofmt -h`. None when the
    help can't be read."""
    value_flags = set(_GO_VALUE_FLAG.findall(_ask('gofmt', ['-h'])))
    if not value_flags:
        return None
    kept = []
    words = iter(args)
    for word in words:
        if word == '--' or not word.startswith('-') or word == '-':
            break
        kept.append(word)
        if '=' not in word and word.lstrip('-') in value_flags:
            kept.extend(itertools.islice(words, 1))
    return kept


_COREUTILS = {'args': _up_to_double_dash, 'stop': ['--version', '--zz-not-a-flag'],
              'unknown': r"^\S+: (?:unknown|unrecognized|invalid) option (?:-- )?'?-*([^'\s=]+)"}

# How each program's parser is asked about the whole call: `args` gives what of
# the call is replayed (None when it can't be), `stop` is added after it, and
# `unknown` finds the flag the parser rejects. `help` is the flag the block
# message points to, `--help` when not given.
_REPLAYED = {
    **dict.fromkeys(('date', 'hostname', 'mktemp', 'rm', 'sort', 'tee', 'uniq'), _COREUTILS),
    'find': {'args': _find_args, 'stop': ['-version', '-zz-not-a-flag'],
             'unknown': r"unknown predicate `-*([^']+)'", 'help': '-help'},
    'gofmt': {'args': _gofmt_args, 'stop': ['-h', '-zz-not-a-flag'],
              'unknown': r'flag provided but not defined: -+([\w.-]+)', 'help': '-h'},
    # pandoc honors `--version` and `--help` even beside a flag it doesn't
    # know, but it rejects every unknown flag before any value it can't use.
    'pandoc': {'args': _up_to_double_dash, 'stop': ['--tab-stop=zz', '--tab-stop=zz'],
               'unknown': r'Unknown option -*([\w-]+)\.'},
}


def _flag_in_call(name, args):
    """The flag in `args` a parser named as `name` (written without its
    dashes), or None when no word of the call is that flag, as when it named
    the sentinel. A one-letter name may be one of a cluster (`-rQ`)."""
    for word in args:
        if not word.startswith('-'):
            continue
        flag = word.partition('=')[0]
        if word.lstrip('-') == name:
            return word
        if flag.lstrip('-') == name:
            return flag
        if len(name) == 1 and not word.startswith('--') and name in word[1:]:
            return f'-{name}'
    return None


def _check_replayed(program, args):
    spec = _REPLAYED[program]
    replayed = spec['args'](args)
    if replayed is None:
        return None
    found = re.search(spec['unknown'], _ask(program, [*replayed, *spec['stop']]), re.M)
    flag = found and _flag_in_call(found[1], replayed)
    return ([], flag) if flag else None


_HELP_LISTED = ('pdfimages', 'pdftohtml', 'pdftoppm', 'pdftotext', 'pdfunite')
_LISTED = re.compile(r'(?<![\w-])(-[A-Za-z?][\w-]*)( <)?')
_PDF_FLAG = re.compile(r'-[A-Za-z][\w-]*')


def _listed(text):
    """{flag: takes a value} from a PDF tool's help, whose lines read
    `  -f <int>             : first page to convert`."""
    listed = {}
    for line in text.splitlines():
        options = line.strip().partition(' : ')[0]
        if options.startswith('-'):
            for name, value in _LISTED.findall(options):
                listed[name] = bool(value)
    return listed


def _check_help_listed(program, args):
    """Each dash word is one whole flag (`-layout`), and a flag the help shows
    with a value takes the next word."""
    listed = _listed(_ask(program, ['-h']))
    if not listed:
        return None
    words = iter(_up_to_double_dash(args))
    for word in words:
        if not _PDF_FLAG.fullmatch(word):
            continue
        if word not in listed:
            return [], word
        if listed[word]:
            next(words, None)
    return None


_CHECKS = {
    'gh': _check_cobra, 'glab': _check_cobra,
    'tofu': _check_terraform, 'terraform': _check_terraform,
    **dict.fromkeys(_REPLAYED, _check_replayed),
    **dict.fromkeys(_HELP_LISTED, _check_help_listed),
}

# Programs with no verified form that only prints:
# - awk: a flag that takes a file reads it before `--version` is reached, and
#   `--version` first hides an unknown flag; a probe left `awkprof.out` behind.
# - claude: ignores a made-up flag beside `--version`.
# - curl: reads `--version` as the value of a flag that takes one.
# - decktape, pip: take 7 to 14 seconds to answer, past the 5-second lookup.
# - ffmpeg: a codec option such as `-crf` is unknown until an output names its
#   codec, so a real flag can be called unknown.
# - git: `--help` opens the manual, and several subcommands honor `-h` only
#   when it is the sole word.
# - iconv: answers an unknown flag and a missing value with the same bare usage
#   text, so it never names the flag.
# - kill: a signal is written as a flag (`-9`, `-TERM`).
# - npm: takes any flag as a config setting, so none is unknown.
# - xxd: reads `-seek -16` and `-s16` alike, and answers a rejected value with
#   the same usage text as an unknown flag.
# - fsutil, reg, schtasks, wevtutil: take `/` switches.
# - The rest aren't installed here to try; give each a check once one is.
NOT_CHECKED = frozenset("""
    awk claude curl decktape ffmpeg git iconv kill npm pip xxd
    fsutil reg schtasks wevtutil
    aws az bq bun docker docker-compose docx2pdf gcloud grype gsutil heif-convert kubectl pnpm
    psql rg snyk trivy wmic yarn yt-dlp
""".split())


def find_unknown_flag_block(segments):
    """A block reason for the first segment that passes a flag its program
    doesn't have, else None."""
    for seg in segments:
        tokens = shell_tokenize((strip_redirections(seg) or '').strip())
        if not tokens or tokens[0] not in _CHECKS or any(_EXPANDS.search(t) for t in tokens):
            continue
        program = tokens[0]
        found = _CHECKS[program](program, tokens[1:])
        if not found:
            continue
        words, flag = found
        command = ' '.join([program, *words])
        hint = f' For the version, run `{program} --version`.' if flag in ('--version', '-version') else ''
        help_flag = ('-help' if program in ('tofu', 'terraform') else '-h' if program in _HELP_LISTED
                     else _REPLAYED.get(program, {}).get('help', '--help'))
        return (f'BLOCKED: `{command}` has no `{flag}` flag, so this call would fail. '
                f'Check `{command} {help_flag}` for '
                f'the flags it takes, then re-run without `{flag}` or with the one you meant.{hint}')
    return None
