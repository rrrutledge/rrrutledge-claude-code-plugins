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
- `tofu plan`, `terraform plan`, `gofmt`: `[plan] <flag> -sc-sentinel1
  -sc-sentinel2`, one flag at a time. Go's flag parser stops at the first flag
  it doesn't know, so nothing runs: it names the flag asked about, or a
  sentinel when that flag exists.
- The programs in `_REPLAYED`: the whole call with a stop added, which only
  prints or fails. Each of these parsers reads every flag before acting and
  rejects a flag it doesn't know before it acts, so a call with one is named
  and stops there, and a call without one reaches the stop. Each entry says
  where its stop goes and what has to be left out first. A BSD program stops
  reading flags at the first file name and would act on it, so only the GNU
  build named by `gnu` is asked.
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
expansion that could turn into any flag, when the command has a `||` fallback,
or when the lookup fails or gets an unrecognized answer.
"""
import itertools
import os
import re
import shutil
import subprocess
import tempfile

from .approve import HELP_GROUPS
from .cloud import HELP_WORD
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
    git = _which('git')
    if not git:
        return None
    folder = os.path.dirname(git)
    for _ in range(3):
        if os.path.isdir(os.path.join(folder, 'usr', 'bin')):
            return folder
        folder = os.path.dirname(folder)
    return None


def _which(program):
    """`program` on PATH, resolved through any link, unless it is in or under
    the working directory, which Windows searches first and a PATH entry like
    `node_modules/.bin` or `.venv/bin` points into."""
    path = os.pathsep.join(entry for entry in os.environ.get('PATH', '').split(os.pathsep)
                           if os.path.isabs(entry))
    found = shutil.which(program, path=path)
    if not found:
        return None
    found = os.path.realpath(found)
    cwd = os.path.join(os.path.normcase(os.path.realpath(os.getcwd())), '')
    return None if os.path.normcase(found).startswith(cwd) else found


def _find(program):
    """The file bash would run for `program`: Git's own folders first on
    Windows, as Git Bash searches them. On Windows, only an `.exe`: a `.cmd` or
    `.bat` shim runs through cmd.exe, which would read an `&` in an argument
    as the start of another command."""
    root = _git_root() if os.name == 'nt' else None
    if root:
        for folder in (('mingw64', 'bin'), ('usr', 'bin')):
            own = os.path.join(root, *folder, program + '.exe')
            if os.path.isfile(own):
                return own
    found = _which(program)
    return None if not found or (os.name == 'nt' and not found.lower().endswith('.exe')) else found


def _ask(program, args):
    """What `program args` prints, or '' when it can't be asked.
    `POSIXLY_CORRECT` is left out, since it makes a GNU program stop reading
    flags at the first other word, which would turn the stop into a file name.
    `gh` and `glab` get an empty config folder, so no alias exists: a shell
    alias nested under a built-in group would run despite `--help`."""
    path = _find(program)
    if not path or os.environ.get('SAFE_COMPOUNDS_NO_FLAG_LOOKUP'):
        return ''
    env = {name: value for name, value in os.environ.items() if name != 'POSIXLY_CORRECT'}
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as empty:
            result = subprocess.run([path, *args], capture_output=True, timeout=5,
                                    stdin=subprocess.DEVNULL, cwd=empty,
                                    env={**env, 'GH_CONFIG_DIR': empty, 'GLAB_CONFIG_DIR': empty},
                                    encoding='utf-8', errors='replace')
    except (OSError, subprocess.SubprocessError):
        return ''
    return result.stdout + result.stderr


def _check_cobra(program, args):
    words = list(itertools.takewhile(HELP_WORD.fullmatch, args))
    if not words or words[0] not in _COBRA_GROUPS[program]:
        return None
    rest = itertools.takewhile(lambda arg: arg != '--', args[len(words):])
    found = _COBRA_UNKNOWN.search(_ask(program, [*words, '--help', *rest, '--help', '--help']))
    if not found:
        return None
    return words, found[1] or f'-{found[2]}'


def _check_go_flags(program, args):
    """For a program on Go's flag parser, which reads no flags after the first
    other word. For tofu and terraform, flags before the subcommand are global
    ones and go unchecked, and only `plan` is known to reject a flag it doesn't
    have before doing anything."""
    words = []
    if program in ('tofu', 'terraform'):
        args = list(itertools.dropwhile(lambda arg: arg.startswith('-'), args))
        if args[:1] != ['plan']:
            return None
        words, args = ['plan'], args[1:]
    is_value = False
    answers = {}  # one lookup per flag, however often the call repeats it
    for word in args:
        if word == '--':
            break
        if is_value:
            is_value = False
            continue
        if not word.startswith('-') or word == '-':
            break
        flag, equals, _ = word.partition('=')
        if not _TF_FLAG.fullmatch(flag) or flag in _HELP_FLAGS:
            continue
        if flag not in answers:
            answers[flag] = _ask(program, [*words, flag, *_SENTINELS])
        found = _TF_UNKNOWN.search(answers[flag])
        if not found:
            # Not an answer about any flag, as when the value sentinel doesn't
            # parse as a number: the flag exists and takes the next word.
            is_value = not equals
        elif found[1] == flag.lstrip('-'):
            return words, flag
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


_COREUTILS = {'args': _up_to_double_dash, 'after': ['--version', '--zz-not-a-flag'],
              'unknown': r"^\S+: (?:unknown|unrecognized|invalid) option (?:-- )?'?-*([^'\s=]+)",
              'gnu': 'GNU coreutils'}

# How each program's parser is asked about the whole call: `args` gives what of
# the call is replayed (None when it can't be), `before` and `after` are the
# stop, and `unknown` finds the flag the parser rejects, at a line's start,
# since an error about a bad value echoes the value. An `after` stop's second
# word catches a last flag that takes the first as its value.
_REPLAYED = {
    **dict.fromkeys(('date', 'hostname', 'mktemp', 'rm', 'sort', 'tee', 'uniq'), _COREUTILS),
    'find': {'args': _find_args, 'after': ['-version', '-zz-not-a-flag'],
             'unknown': r"^\S+: unknown predicate `-*([^']+)'", 'gnu': 'GNU findutils'},
    # pandoc rejects every unknown flag before it acts on any, then acts on
    # them in order, so a value it can't use first stops it before an action
    # like `--print-default-template` can write to the call's `-o` file.
    'pandoc': {'args': _up_to_double_dash, 'before': ['--tab-stop=zz'],
               'unknown': r'^Unknown option -*([\w-]+)\.'},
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
    gnu = spec.get('gnu')
    if replayed is None or (gnu and gnu not in _ask(program, ['--version'])):
        return None
    answer = _ask(program, [*spec.get('before', []), *replayed, *spec.get('after', [])])
    found = re.search(spec['unknown'], answer, re.M)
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
    **dict.fromkeys(('tofu', 'terraform', 'gofmt'), _check_go_flags),
    **dict.fromkeys(_REPLAYED, _check_replayed),
    **dict.fromkeys(_HELP_LISTED, _check_help_listed),
}
# The flag that prints a program's help, for the block message.
_HELP_FLAG = {'tofu': '-help', 'terraform': '-help', 'find': '-help', 'gofmt': '-h',
              **dict.fromkeys(_HELP_LISTED, '-h')}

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
# - fsutil, powercfg, reg, schtasks, wevtutil: take `/` switches.
# - The rest aren't installed here to try; give each a check once one is.
NOT_CHECKED = frozenset("""
    awk claude curl decktape ffmpeg git iconv kill npm pip xxd
    fsutil powercfg reg schtasks wevtutil
    aws az bq bun docker docker-compose docx2pdf gcloud grype gsutil heif-convert kubectl pnpm
    psql rg snyk trivy wmic yarn yt-dlp
""".split())


def find_unknown_flag_block(segments):
    """A block reason for the first segment that passes a flag its program
    doesn't have, else None."""
    for seg in segments:
        # bash joins a continued line; the tokenizer would keep the newline.
        joined = re.sub(r'\\\r?\n', '', seg)
        tokens = shell_tokenize((strip_redirections(joined) or '').strip())
        if not tokens or tokens[0] not in _CHECKS or any(_EXPANDS.search(t) for t in tokens):
            continue
        program = tokens[0]
        found = _CHECKS[program](program, tokens[1:])
        if not found:
            continue
        words, flag = found
        command = ' '.join([program, *words])
        hint = f' For the version, run `{program} --version`.' if flag in ('--version', '-version') else ''
        return (f'BLOCKED: `{command}` has no `{flag}` flag, so this call would fail. '
                f'Check `{command} {_HELP_FLAG.get(program, "--help")}` for '
                f'the flags it takes, then re-run without `{flag}` or with the one you meant.{hint}')
    return None
