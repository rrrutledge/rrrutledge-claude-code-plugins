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
- The git subcommands in `_GIT_SUBCOMMANDS`: `<subcommand> <flag>
  --sc-sentinel1 --sc-sentinel2`, one flag at a time, the same way. It is asked
  in a throwaway repo with one empty commit, since `show` and `log` read no
  flags without one, and with every `GIT_*` variable and the user's config left
  out, so nothing points it at a real repo. A long flag's value is replaced by
  `1`, so no path in the call is opened. Add a subcommand once it rejects a
  made-up flag before acting and the real-git test passes for it.
- `git revert`, `git cherry-pick`: they answer a rejected flag with bare usage
  text, so each is asked in the same repo the way `_usage_judge` says.
- The programs in `_REPLAYED`: the whole call with a stop added, which only
  prints or fails. Each of these parsers reads every flag before acting and
  rejects a flag it doesn't know before it acts, so a call with one is named
  and stops there, and a call without one reaches the stop. Each entry says
  where its stop goes and what has to be left out first. A BSD program stops
  reading flags at the first file name and would act on it, so only the GNU
  build named by `gnu` is asked.
- `ssh-keygen`: `<flag> --sc-sentinel1 --sc-sentinel2`, one flag at a time.
  It reads every flag before it acts, and a made-up one only prints usage, so
  the sentinels stop it.
- `ssh`, `scp`: `<flag>` alone, one flag at a time. With no host or file it
  only prints usage, and it names a flag it doesn't have.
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
rejects the flag. A program goes in `NOT_CHECKED` when no such form exists or
nobody has tried one yet. The comment on `NOT_CHECKED` says why each entry is
there.

A call keeps prompting when its program has no check, when it holds a shell
expansion that could turn into any flag, when the command has a `||` fallback,
or when the lookup fails or gets an unrecognized answer.
"""
import functools
import itertools
import os
import re
import shutil
import subprocess
import tempfile

from . import engine
from .approve import HELP_GROUPS
from .cloud import HELP_WORD
from .program_forms import SSH_KEYGEN_VALUED
from .shell import shell_tokenize, split_options, strip_redirections

_COBRA_GROUPS = {**HELP_GROUPS, 'glab': HELP_GROUPS['glab'] | {'api', 'auth'}}
# Anchored to the line's start, since an error about a bad value echoes the value.
_COBRA_UNKNOWN = re.compile(r"^\W*(?:unknown flag: (--[\w-]+)|unknown shorthand flag: '(\w)' in)", re.I | re.M)
_TF_UNKNOWN = re.compile(r'flag provided but not defined: -+([\w-]+)')
_TF_FLAG = re.compile(r'--?[A-Za-z][\w-]*')
_HELP_FLAGS = {'-h', '-help', '--help', '--help-all'}
# A variable or substitution anywhere, or a brace or wildcard in a flag.
_EXPANDS = re.compile(r'[$`]|^-[^=]*[{*?\[]')
# A short git flag is asked with whatever is attached to it (`-n5`, `-Sa=b`).
_GIT_FLAG = re.compile(r'--[A-Za-z][\w-]*|-[A-Za-z0-9].*')
# `show` and `log` say the first, `diff` the second, `status` and `commit` the third.
_GIT_UNKNOWN = re.compile(r"^(?:fatal: unrecognized argument: |error: invalid option: "
                          r"|error: unknown (?:option|switch) `)-*([^'\s=]+)", re.M)
# Nested subcommands are spelled with their parent; the module docstring says
# which subcommands belong. `archive` is left out: it opens its
# `-o<path>` file before it rejects a flag, so asking would empty that file.
_GIT_SUBCOMMANDS = frozenset("""
    add apply bisect blame branch cat-file check-attr check-ignore
    check-mailmap checkout cherry clean clone commit commit-tree config
    count-objects describe diff fetch for-each-ref format-patch fsck grep
    hash-object help init interpret-trailers log ls-files ls-remote ls-tree
    merge merge-base merge-file merge-tree mktag mktree mv name-rev patch-id pull push
    range-diff read-tree rebase reflog remote reset restore rm shortlog show
    show-branch show-ref sparse-checkout stash status switch symbolic-ref tag
    update-ref verify-commit verify-pack verify-tag version whatchanged
    worktree write-tree
""".split()) | frozenset(f'{parent} {child}' for parent, children in {
    'config': 'edit get list remove-section rename-section set unset',
    'reflog': 'delete drop exists expire list show write',
    'remote': 'add get-url prune remove rename set-branches set-head set-url show update',
    'sparse-checkout': 'check-rules disable init set',
    'stash': 'apply branch clear drop export import pop push save',
    'worktree': 'add list lock move prune remove repair unlock',
}.items() for child in children.split())
# Real flags git rejects as asked: `diff --merge-base` needs a commit, `log` and
# `show` know `--format`, `--max-parents` and `--min-parents` only with `=value`
# attached, and `--no-walk` takes only `=sorted` or `=unsorted`, not the `=1` the
# flag lookup puts in place of a written value.
_GIT_NEEDS_MORE = {'--merge-base', '--format', '--max-parents', '--min-parents', '--no-walk'}
# Git's parser for these two never names the flag it rejects: it prints usage.
_GIT_USAGE_ONLY = frozenset({'revert', 'cherry-pick'})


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
    alias nested under a built-in group would run despite `--help`.
    `git` runs in a throwaway repo (`_git_repo`)."""
    path = _find(program)
    if not path or os.environ.get('SAFE_COMPOUNDS_NO_FLAG_LOOKUP'):
        return ''
    env = {name: value for name, value in os.environ.items() if name != 'POSIXLY_CORRECT'}
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as empty:
            env.update(GH_CONFIG_DIR=empty, GLAB_CONFIG_DIR=empty)
            folder = empty
            if program == 'git':
                env = _git_env(env)
                folder = _git_repo(path).name
            result = _run([path, *args], folder, env)
    except (OSError, subprocess.SubprocessError):
        return ''
    return result.stdout + result.stderr


_LOOKUP_SECONDS = 5


def _run(command, folder, env):
    return subprocess.run(command, capture_output=True, timeout=_LOOKUP_SECONDS, stdin=subprocess.DEVNULL,
                          cwd=folder, env=env, encoding='utf-8', errors='replace')


def _git_env(env):
    """`env` with no `GIT_*` variable, which could point git at a real repo,
    with the user's and system's config off, and with untranslated messages."""
    kept = {name: value for name, value in env.items() if not name.upper().startswith('GIT_')}
    return {**kept, 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1', 'LC_ALL': 'C'}


@functools.lru_cache(maxsize=None)
def _git_repo(git):
    """A temp repo with one empty commit, made once and removed at exit."""
    repo = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    env = _git_env(dict(os.environ))
    identity = ['-c', 'user.name=sc', '-c', 'user.email=sc@localhost']
    for args in (['init', '-q'], [*identity, 'commit', '-q', '--allow-empty', '-m', 'sc']):
        _run([git, *args], repo.name, env).check_returncode()
    return repo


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
    return _ask_each_flag(program, words, args, _named_judge(program, words, _TF_UNKNOWN, '-'), flags_first=True)


def _check_ssh(program, args):
    """Only the dash words before the host are asked about, each by its first
    flag letter."""
    def judge(flag, asked):
        answer = _ask(program, [flag[:2]])
        if re.search(r'^(?:(?:ssh|scp): )?(?:unknown|illegal) option -- ', answer, re.M):
            return flag[:2], False
        return None, len(flag) == 2 and 'requires an argument' in answer

    return _ask_each_flag(program, [], args, judge, flags_first=True)


def _check_git(program, args):
    """Global options go unchecked. A nested subcommand is read as one only
    right after its parent. A nested subcommand's name anywhere later could be
    a flag's value, so that word and every word after it go unchecked."""
    spec = engine.load(program)
    start = engine.read_global_options(spec, [program, *args]) - 1
    if start >= len(args):
        return None
    words, rest = [args[start]], args[start + 1:]
    nested = spec['subcommands'].get(args[start], {}).get('subcommands', {})
    if rest and rest[0] in nested:
        words, rest = [*words, rest[0]], rest[1:]
    else:
        rest = list(itertools.takewhile(lambda arg: arg not in nested, rest))
    if words[0] in _GIT_USAGE_ONLY:
        return _ask_each_flag(program, words, rest, _usage_judge(program, words), flags_first=False)
    if ' '.join(words) not in _GIT_SUBCOMMANDS:
        return None
    # `git config` reads no flags after its first other word: a later `-1` is a value.
    return _ask_each_flag(program, words, rest, _named_judge(program, words, _GIT_UNKNOWN, '--'), flags_first=False,
                          stops_at_word=words[0] == 'config')


_SSH_KEYGEN_UNKNOWN = re.compile(r'unknown option -- (\S)')


def _check_ssh_keygen(program, args):
    def judge(flag, asked):
        found = _SSH_KEYGEN_UNKNOWN.search(_ask(program, [asked, '--sc-sentinel1', '--sc-sentinel2']))
        # `-` is the answer to a long flag, and also to the sentinels themselves.
        if found and (found[1] != '-' or flag.startswith('--')):
            return (flag if found[1] == '-' else f'-{found[1]}'), False
        # The next word is a value when the cluster's first value flag ends it.
        name, value = split_options([flag], SSH_KEYGEN_VALUED)[0][-1]
        return None, name in SSH_KEYGEN_VALUED and not value

    return _ask_each_flag(program, [], args, judge, flags_first=False, stops_at_word=True)


def _ask_each_flag(program, words, args, judge, flags_first, stops_at_word=False):
    """Ask about each flag in `args`, up to the first one `program words`
    rejects. `judge(flag, asked)` asks about one flag, written `asked`, and
    gives the flag it rejects (or None) and whether the next word is that
    flag's value. `flags_first` is for a parser that reads no flags after the
    first other word; without it, a short flag may be a cluster or carry its
    value. `stops_at_word` also ends the flags at the first other word, and a
    short flag may still be a cluster or carry its value."""
    judge = functools.lru_cache(maxsize=None)(judge)  # one lookup per flag, however often the call repeats it
    is_value = False
    for word in args:
        if word in ('--', '--end-of-options'):
            break
        if is_value:
            is_value = False
            continue
        if not word.startswith('-') or word == '-':
            if flags_first or stops_at_word:
                break
            continue
        is_short = not flags_first and not word.startswith('--')
        flag, equals, _ = (word, '', '') if is_short else word.partition('=')
        if flag in _HELP_FLAGS | _GIT_NEEDS_MORE or not (_TF_FLAG if flags_first else _GIT_FLAG).fullmatch(flag):
            continue
        # Some git flags exist only with a value attached (`--format=`).
        rejected, takes_next = judge(flag, f'{flag}=1' if equals and not flags_first else flag)
        if rejected:
            return words, rejected
        is_value = takes_next and not equals
    return None


def _named_judge(program, words, unknown, dashes):
    """For a parser that names the flag it rejects. Each flag is asked with two
    made-up flags after it that stop `program words` from acting. `unknown`
    finds the flag its answer rejects: the one asked about, or a made-up one
    when that flag exists, the second when it took the first as its value.
    `dashes` starts a made-up flag."""
    sentinels = [f'{dashes}sc-sentinel1', f'{dashes}sc-sentinel2']

    def judge(flag, asked):
        found = unknown.search(_ask(program, [*words, asked, *sentinels]))
        if not found:
            # Not an answer about any flag, as when the value sentinel doesn't
            # parse as a number: the flag exists and takes the next word.
            return None, True
        if found[1] == flag.lstrip('-').partition('=')[0]:
            return flag, False
        is_short = dashes == '--' and not flag.startswith('--')
        if is_short and len(found[1]) == 1 and found[1] in flag[1:]:
            return f'-{found[1]}', False
        return None, found[1] == sentinels[1].lstrip('-')

    return judge


def _usage_judge(program, words):
    """For `git revert` and `git cherry-pick`, which answer a rejected flag with
    bare usage text. The empty range `HEAD..HEAD` leaves nothing to act on.
    `--continue` and the other sequencer flags get usage beside a range too, so
    a flag is rejected only when it also gets usage asked alone."""
    @functools.lru_cache(maxsize=None)
    def answer(flag):
        with_range = _ask(program, [*words, 'HEAD..HEAD', flag])
        if not with_range.startswith('usage:'):
            return with_range
        return _ask(program, [*words, flag])

    def judge(flag, asked):
        found = answer(asked)
        if not found.startswith('usage:'):
            return None, 'requires a value' in found
        if not flag.startswith('--'):
            # Name the rejected letter of a cluster (`-q` in `-nq`).
            for letter in flag[1:]:
                found = answer(f'-{letter}')
                if found.startswith('usage:'):
                    return f'-{letter}', False
                if 'requires a value' in found:
                    break
        return flag, False

    return judge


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
    **dict.fromkeys(('date', 'hostname', 'mktemp', 'rm', 'sort', 'split', 'tee', 'uniq'), _COREUTILS),
    'find': {'args': _find_args, 'after': ['-version', '-zz-not-a-flag'],
             'unknown': r"^\S+: unknown predicate `-*([^']+)'", 'gnu': 'GNU findutils'},
    # pandoc rejects every unknown flag before it acts on any, then acts on
    # them in order, so a value it can't use first stops it before an action
    # like `--print-default-template` can write to the call's `-o` file.
    'pandoc': {'args': _up_to_double_dash, 'before': ['--tab-stop=zz'],
               'unknown': r'^Unknown option -*([\w-]+)\.'},
    # winget reads every flag before any command acts, and names the first it doesn't know as written.
    'winget': {'args': _up_to_double_dash, 'after': ['--zz-not-a-flag', '--zz-not-a-flag'],
               'unknown': r"^Argument (?:name|alias) was not recognized for the current command: '-*([^'=]+)"},
    # GNU objdump reads every flag before it opens a file. LLVM's copy (macOS) isn't asked.
    'objdump': {'args': _up_to_double_dash, 'after': ['--zz-not-a-flag', '--zz-not-a-flag'],
                'unknown': r"^\S+: unrecognized option [`']-*([^'=]+)", 'gnu': 'GNU objdump'},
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
    'gh': _check_cobra, 'glab': _check_cobra, 'git': _check_git, 'ssh': _check_ssh, 'scp': _check_ssh, 'ssh-keygen': _check_ssh_keygen,
    **dict.fromkeys(('tofu', 'terraform', 'gofmt'), _check_go_flags),
    **dict.fromkeys(_REPLAYED, _check_replayed),
    **dict.fromkeys(_HELP_LISTED, _check_help_listed),
}
# The flag that prints a program's help, for the block message.
# `git <subcommand> --help` opens the manual.
_HELP_FLAG = {'git': '-h', 'ssh-keygen': "'-?'", 'tofu': '-help', 'terraform': '-help', 'find': '-help', 'gofmt': '-h',
              **dict.fromkeys(_HELP_LISTED, '-h')}

# Programs with no verified form that only prints:
# - arp: answers an unknown switch with its whole usage text, never naming it.
# - awk: a flag that takes a file reads it before `--version` is reached, and
#   `--version` first hides an unknown flag; a probe left `awkprof.out` behind.
# - claude: ignores a made-up flag beside `--version`.
# - curl: reads `--version` as the value of a flag that takes one.
# - decktape, pip: take 7 to 14 seconds to answer, past the 5-second lookup.
# - ffmpeg: a codec option such as `-crf` is unknown until an output names its
#   codec, so a real flag can be called unknown.
# - iconv: answers an unknown flag and a missing value with the same bare usage
#   text, so it never names the flag.
# - kill: a signal is written as a flag (`-9`, `-TERM`).
# - nbtstat: answers an unknown flag with its whole usage text, never naming it.
# - npm: takes any flag as a config setting, so none is unknown.
# - npx: takes any flag as a config setting too, and a replay could run a package.
# - sc: takes `name= value` options and no flags.
# - xxd: reads `-seek -16` and `-s16` alike, and answers a rejected value with
#   the same usage text as an unknown flag.
# - fsutil, powercfg, reg, schtasks, setx, wevtutil: take `/` switches.
# - notepad, onedrive: a window or client with `/` switches, so asking would
#   open it.
# - icacls: `/` switches, and no form that reads them all before acting.
# - Nobody has tried the rest; give each a check where it is installed.
NOT_CHECKED = {
    'arp', 'awk', 'aws', 'az',
    'bq', 'bun',
    'claude', 'curl',
    'decktape', 'docker', 'docker-compose', 'docx2pdf',
    'eslint',
    'ffmpeg', 'ffprobe', 'fltmc', 'fsutil',
    'gcc', 'gcloud', 'grype', 'gsutil',
    'heif-convert',
    'icacls', 'iconv',
    'kill', 'kubectl',
    'magick', 'mise', 'mypy',
    'nbtstat', 'notepad', 'npm', 'npx',
    'onedrive',
    'pip', 'pnpm', 'powercfg', 'prettier', 'psql', 'py-spy',
    'query',
    'reg', 'rg', 'ruff',
    'sc', 'schtasks', 'setx', 'shellcheck', 'snyk', 'soffice',
    'tailscale', 'trivy', 'typeperf',
    'wevtutil', 'wmic',
    'xxd',
    'yarn', 'yq', 'yt-dlp',
}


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
