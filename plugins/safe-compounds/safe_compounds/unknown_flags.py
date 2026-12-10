"""Block a call that passes a flag its program doesn't have.

Such a call fails however it is answered, so a prompt for it asks the user to
judge a mistake. The hook asks the installed program whether the flag exists
and, when it doesn't, blocks with the flag's name so the caller fixes it.

Only a call already headed for a prompt is looked up, and asking must never run
the call itself, so each program is asked in a form verified to only print:

- `gh`, `glab`: `<built-in group> [<sub>...] --help <flag>`. `--help` comes
  first, so the flag can't take it as a value, and the parser rejects a flag it
  doesn't know. Only a built-in group is asked, since an alias or extension
  would run (the comment on `HELP_GROUPS` in approve.py).
- `curl`: `-q <flag> --version`, with no URL to request and no `.curlrc`.
- `tofu`, `terraform`: `-help` prints usage whatever flags come with it, so the
  flag is looked for in the subcommand's help text and in the flags cloud.py
  lists for the tool.
- The programs in `_PROBED`, in one of three ways, each described where it is
  defined: an in-order parser is asked `<flag> <answer> --zz-not-a-flag`, where
  `<answer>` prints and exits as soon as it is read (`_in_order_kind`); a
  program that meets an unknown flag with bare usage text is asked twice
  (`_usage_kind`); and a program whose help lists its flags has that read,
  with an in-order ask for a flag left out when the help hides some
  (`_listed_kind`). On Windows the copy Git Bash runs is the one asked.

Every program safe-compounds has a rule for belongs in `_CHECKS` or
`NOT_CHECKED`, and a test fails until it is in one. Give a new program a check:
run it with a made-up flag in a form that only prints, from a script so the
hook isn't asked about the made-up flag, and add the form to `_PROBED` when it
rejects the flag. A form only prints when no flag, whatever it is and whether
or not it takes the next word as its value, can get the program past reading
its flags; a probe that leaves a file behind fails that. It goes in
`NOT_CHECKED`, with the reason, only when no such form exists or the program
isn't installed to try.

A program with no check keeps prompting. So does any lookup that fails or
answers in a way not recognized. A short flag is judged by its first letter,
since the rest of the word may be its value, except for a program that writes
whole words after one dash (`find -name`, `gofmt -cpuprofile`, `pdftotext
-layout`), marked `whole_words`.
"""
import os
import re
import shutil
import subprocess
import tempfile

from .approve import HELP_GROUPS
from .cloud import CLOUD_SPECS
from .shell import shell_tokenize, strip_redirections

_COBRA_GROUPS = {name: groups | {'api', 'auth'} for name, groups in HELP_GROUPS.items()}
_WORD = re.compile(r'[a-z][a-z0-9-]*')
_FLAG_NAME = re.compile(r'--?[A-Za-z0-9][\w.-]*')
_COBRA_UNKNOWN = re.compile(r'unknown (shorthand )?flag', re.I)
_TF_LISTED = re.compile(r'(?<![\w-])-([a-z][a-z0-9-]*)')
_HELP_FLAGS = {'-h', '-help', '--help'}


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
    """The file bash would run for `program`, never one in the working
    directory, which Windows would otherwise search first. On Windows the hook's
    PATH can find a system copy (curl, sort, find) where Git Bash runs its own,
    so Git's own folders are searched first, as Git Bash does."""
    root = _git_root() if os.name == 'nt' else None
    if root:
        for folder in (('mingw64', 'bin'), ('usr', 'bin')):
            own = os.path.join(root, *folder, program + '.exe')
            if os.path.isfile(own):
                return own
    found = shutil.which(program)
    if not found or os.path.dirname(os.path.abspath(found)) == os.getcwd():
        return None
    return os.path.abspath(found)


def _ask(program, args):
    """What `program args` prints, or '' when it can't be asked."""
    path = _find(program)
    if not path or os.environ.get('SAFE_COMPOUNDS_NO_FLAG_LOOKUP'):
        return ''
    try:
        result = subprocess.run([path, *args], capture_output=True, text=True, timeout=5,
                                stdin=subprocess.DEVNULL, cwd=tempfile.gettempdir(),
                                encoding='utf-8', errors='replace')
    except (OSError, subprocess.SubprocessError):
        return ''
    return result.stdout + result.stderr


def _flag_name(word, whole_words=False):
    """The flag a dash word names, without any value written against it. A
    program with `whole_words` reads `-name` as one flag, not `-n` plus a value."""
    name = word.partition('=')[0]
    if not name.startswith('--') and not whole_words:
        name = name[:2]
    return name if _FLAG_NAME.fullmatch(name) else None


def _flags_in(args, known_to_take_value, whole_words=False, stop_at_word=False):
    """Each flag in `args`, skipping a dash word that is the value of the flag
    before it, up to a `--`, or up to the first other word for a program that
    stops reading flags there."""
    i = 0
    while i < len(args):
        word = args[i]
        i += 1
        if word == '--':
            return
        if not word.startswith('-') or word == '-':
            if stop_at_word:
                return
            continue
        name = _flag_name(word, whole_words)
        if not name or name in _HELP_FLAGS:
            continue
        yield name
        attached = '=' in word or (not whole_words and not word.startswith('--') and len(word) > 2)
        # A value that doesn't start with a dash is passed over anyway, except
        # where the first such word ends the flags.
        if (not attached and i < len(args) and (args[i].startswith('-') or stop_at_word)
                and known_to_take_value(name)):
            i += 1


def _leading_words(args):
    words = []
    for arg in args:
        if not _WORD.fullmatch(arg):
            break
        words.append(arg)
    return words


def _check_cobra(program, args):
    words = _leading_words(args)
    if not words or words[0] not in _COBRA_GROUPS[program]:
        return None

    def ask(flag):
        return _ask(program, [*words, '--help', flag])

    def takes_value(flag):
        return 'flag needs an argument' in ask(flag).lower()

    for flag in _flags_in(args[len(words):], takes_value):
        if _COBRA_UNKNOWN.search(ask(flag)):
            return words, flag
    return None


def _check_curl(program, args):
    def takes_value(flag):
        return 'requires parameter' in _ask(program, ['-q', flag])

    for flag in _flags_in(args, takes_value):
        if 'is unknown' in _ask(program, ['-q', flag, '--version']):
            return [], flag
    return None


def _check_terraform(program, args):
    """Flags before the subcommand are global ones and go unchecked."""
    start = next((i for i, arg in enumerate(args) if not arg.startswith('-')), len(args))
    words = _leading_words(args[start:])
    if not words:
        return None
    text = _ask(program, [*words, '-help'])
    # A subcommand it doesn't know gets the program's own help, which lists none
    # of a subcommand's flags.
    usage = next((line for line in text.splitlines() if line.startswith('Usage:')), '')
    if not re.search(rf'\b{re.escape(" ".join(words))}\b', usage):
        return None
    spec = CLOUD_SPECS[program]
    known = set(_TF_LISTED.findall(text))
    known |= {f.partition('=')[0].lstrip('-') for f in spec['value_flags'] | spec['bare_flags']}
    for word in args[start + len(words):]:
        if word == '--':
            break
        name = word.partition('=')[0]
        if _FLAG_NAME.fullmatch(name) and not name.lstrip('-')[0].isdigit() and name.lstrip('-') not in known:
            return words, name
    return None


_SENTINEL = '--zz-not-a-flag'


def _in_order_kind(spec):
    """For a program that reads its flags in order and stops at the first it
    doesn't know, naming it, or at `answer`, which only prints. Asking
    `<flag> <answer> <sentinel>` names the flag when it is unknown, names the
    sentinel when the flag took `answer` as its value, and prints the answer
    when the flag stands alone."""
    def kind(ask, flag):
        text = ask(flag, spec['answer'], _SENTINEL)
        unknown = spec['unknown']
        if re.search(unknown.format(re.escape(flag.lstrip('-'))), text, re.M):
            return 'unknown'
        if re.search(unknown.format(re.escape(_SENTINEL.lstrip('-'))), text, re.M):
            return 'value'
        if spec['prints'] in text:
            return 'bare'
        return 'value' if text.strip() else None
    return kind


def _usage_kind(spec):
    """For a program that answers a flag it doesn't know with its usage text,
    naming nothing. `<flag> <answer> <answer>` prints the answer whether or not
    the flag took the first one as its value, so only an unknown flag gets the
    usage; `<flag> <answer> <sentinel>` then tells a flag that takes a value.
    The usage may quote the answer, so the answer counts only without it. It
    suits only a program that takes any value while reading its flags, since a
    value it rejects there also gets the usage."""
    def answered(text):
        return spec['prints'] in text and 'Usage:' not in text

    def kind(ask, flag):
        text = ask(flag, spec['answer'], spec['answer'])
        if not answered(text):
            return 'unknown' if 'Usage:' in text else None
        return 'bare' if answered(ask(flag, spec['answer'], _SENTINEL)) else 'value'
    return kind


_LISTED = re.compile(r'(?<![\w-])(--?[A-Za-z?][\w-]*)(=| [A-Z<])?')


def _listed(text):
    """{flag: takes a value} from help text. Each line's flags are those before
    its description, which follows two spaces or a `: `, and they share a value
    (`-r, --requirement <file>`)."""
    listed = {}
    for line in text.splitlines():
        options = re.split(r'\s{2,}(?![\s-])|\s*: ', line.strip(), maxsplit=1)[0]
        if not options.startswith('-'):
            continue
        found = _LISTED.findall(options)
        value = any(mark for _, mark in found)
        for name, _ in found:
            listed[name] = listed.get(name) or value
    return listed


def _listed_kind(spec):
    """For a program whose help lists the flags it takes, a value shown as
    `-f FORMAT`, `-f <int>` or `--from=FORMAT`. A long flag may be cut short
    when the program takes a unique beginning (`prefixes`), unless the help
    lists it whole. With `confirm`, a
    flag the help leaves out is asked about that way, for a program that hides
    some flags from its help."""
    def kind(ask, flag):
        listed = _listed(ask(*spec['help']))
        if not listed:
            return None
        matches = [flag] if flag in listed else [
            name for name in listed
            if spec.get('prefixes') and flag.startswith('--') and name.startswith(flag)]
        if matches:
            return 'value' if any(listed[name] for name in matches) else 'bare'
        return spec['confirm'](ask, flag) if spec.get('confirm') else 'unknown'
    return kind


_GETOPT_UNKNOWN = r"(?:unknown|unrecognized|invalid) option (?:-- )?'?-*{}'?$"
_COREUTILS = _in_order_kind({'answer': '--version', 'prints': 'GNU coreutils',
                             'unknown': _GETOPT_UNKNOWN})
_POPPLER = {'kind': _listed_kind({'help': ['-h']}), 'whole_words': True, 'help': '-h'}

# How each program below is asked about a flag: `kind` answers 'unknown',
# 'value' (it takes the next word), 'bare', or None when it can't tell.
_PROBED = {
    **{name: {'kind': _COREUTILS} for name in ('date', 'hostname', 'mktemp', 'rm', 'sort', 'tee', 'uniq')},
    'find': {'kind': _in_order_kind({'answer': '-version', 'prints': 'GNU findutils',
                                     'unknown': r"unknown predicate `-*{}'"}),
             'whole_words': True},
    'gofmt': {'kind': _in_order_kind({'answer': '-h', 'prints': 'usage: gofmt',
                                      'unknown': r'flag provided but not defined: -*{}$'}),
              'whole_words': True, 'stop_at_word': True, 'help': '-h'},
    # Each pip lookup takes seconds, so its help is read once for the whole call.
    'pip': {'kind': _listed_kind({'help': ['--help'], 'prefixes': True,
                                  'confirm': _in_order_kind({'answer': '--help', 'prints': 'Usage:',
                                                             'unknown': r'no such option: -*{}$'})}),
            'subcommand': True},
    'iconv': {'kind': _usage_kind({'answer': '--version', 'prints': 'libiconv'})},
    'pandoc': {'kind': _listed_kind({'help': ['--help'], 'prefixes': True})},
    **{name: _POPPLER for name in ('pdfimages', 'pdftohtml', 'pdftoppm', 'pdftotext', 'pdfunite')},
}

# `find` flags never asked about: these open their file while the flags are
# still being read, so even a probe would create it. The count is how many
# words each takes.
_FIND_FILE_FLAGS = {'-fls': 1, '-fprint': 1, '-fprint0': 1, '-fprintf': 2, '-files0-from': 1}
_FIND_RUNS = {'-exec', '-execdir', '-ok', '-okdir'}


def _find_flags_only(args):
    """`find` args without each `-exec` family flag and the command after it, up
    to its `;` or `+`, since that command's flags are its own, and without each
    of `_FIND_FILE_FLAGS` and its values."""
    kept, skip, inside = [], 0, False
    for word in args:
        if inside:
            inside = word not in (';', '+')
        elif skip:
            skip -= 1
        elif word.partition('=')[0] in _FIND_FILE_FLAGS:
            skip = _FIND_FILE_FLAGS[word.partition('=')[0]] - ('=' in word)
        elif word in _FIND_RUNS:
            inside = True
        else:
            kept.append(word)
    return kept


def _check_probed(program, args):
    spec = _PROBED[program]
    words = []
    if spec.get('subcommand'):
        # Flags before a subcommand belong to the program, after it to the
        # subcommand; only a call that starts with its subcommand, or has none,
        # can be asked about without telling a flag's value from a subcommand.
        if args and _WORD.fullmatch(args[0]):
            words = args[:1]
        elif any(not arg.startswith('-') for arg in args):
            return None
    rest = args[len(words):]
    if program == 'find':
        rest = _find_flags_only(rest)
    answers, kinds = {}, {}

    def ask(*more):
        if more not in answers:
            answers[more] = _ask(program, [*words, *more])
        return answers[more]

    def kind(flag):
        if flag not in kinds:
            kinds[flag] = spec['kind'](ask, flag)
        return kinds[flag]

    def takes_value(flag):
        return kind(flag) == 'value'

    for flag in _flags_in(rest, takes_value, spec.get('whole_words', False), spec.get('stop_at_word', False)):
        if kind(flag) == 'unknown':
            return words, flag
    return None


_CHECKS = {
    'gh': _check_cobra, 'glab': _check_cobra, 'curl': _check_curl,
    'tofu': _check_terraform, 'terraform': _check_terraform,
    **{name: _check_probed for name in _PROBED},
}

# Each program with a rule but no check, and why. A program not installed here
# couldn't be tried; give it a check once it is.
NOT_CHECKED = {
    'awk': 'no form only prints: a flag before `--version` that takes a file reads it, '
           'and `--version` before the flag hides an unknown one',
    'claude': 'ignores a made-up flag beside `--version`',
    'decktape': 'takes about 7 seconds to print its help, past the 5-second lookup',
    'ffmpeg': 'a codec option such as `-crf` is unknown until an output names its codec, '
              'so asking about one alone calls a real flag unknown',
    'git': 'no form only prints for every subcommand: `--help` opens the manual, '
           'and several honor `-h` only when it is the sole word',
    'kill': 'a signal is written as a flag (`-9`, `-TERM`)',
    'npm': 'takes any flag as a config setting, so none is unknown',
    'xxd': 'reads `-seek -16` and `-s16` alike, and answers a rejected value with the '
           'same usage text as an unknown flag, so neither its answers nor its help '
           'tell a flag from a value',
    **dict.fromkeys(('fsutil', 'reg', 'schtasks', 'wevtutil'),
                    'takes `/` switches, which this check does not read'),
    **dict.fromkeys(('aws', 'az', 'bq', 'bun', 'docker', 'docker-compose', 'docx2pdf', 'gcloud',
                     'grype', 'gsutil', 'heif-convert', 'kubectl', 'pnpm', 'psql', 'rg', 'snyk',
                     'trivy', 'wmic', 'yarn', 'yt-dlp'), 'not installed here to try'),
}


def find_unknown_flag_block(segments):
    """A block reason for the first segment that passes a flag its program
    doesn't have, else None."""
    for seg in segments:
        tokens = shell_tokenize((strip_redirections(seg) or '').strip())
        if not tokens or tokens[0] not in _CHECKS:
            continue
        program = tokens[0]
        found = _CHECKS[program](program, tokens[1:])
        if not found:
            continue
        words, flag = found
        command = ' '.join([program, *words])
        hint = (f' For the version, run `{program} --version`.'
                if flag in ('--version', '-version') and words else '')
        help_flag = ('-help' if program in ('tofu', 'terraform')
                     else _PROBED.get(program, {}).get('help', '--help'))
        return (f'BLOCKED: `{command}` has no `{flag}` flag, so this call would fail. '
                f'Check `{command} {help_flag}` for '
                f'the flags it takes, then re-run without `{flag}` or with the one you meant.{hint}')
    return None
