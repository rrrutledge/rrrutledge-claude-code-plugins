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

Every program safe-compounds has a rule for belongs in `_CHECKS` or
`NOT_CHECKED`, and a test fails until it is in one. Give a new program a check:
run it with a made-up flag in a form that only prints, and add the form to
`_CHECKS` when it rejects the flag. It goes in `NOT_CHECKED` only when no such
form exists or the program isn't installed to try.

A program with no check keeps prompting. So does any lookup that fails or
answers in a way not recognized.

`gh` and `glab` are asked about a bundle of short flags (`-iZ`) whole, so their
parser finds a bad letter after a good one and knows where an attached value
starts (`-XDELETE`). A bundle holding `h` or anything but letters could carry
`h=false`, which would turn help off and run the call, so it is judged by its
first letter, as every short flag is for `curl`.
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
_COBRA_BAD_LETTER = re.compile(r"unknown shorthand flag: '(\w)'", re.I)
# Two or more letters, none of them `h`.
_SHORT_BUNDLE = re.compile(r'-[A-Za-gi-z]{2,}')
_TF_LISTED =re.compile(r'(?<![\w-])-([a-z][a-z0-9-]*)')
_HELP_FLAGS = {'-h', '-help', '--help'}


def _find(program):
    """The file bash would run for `program`, never one in the working
    directory, which Windows would otherwise search first. On Windows the hook's
    PATH finds the system curl where Git Bash runs its own, so Git's is taken."""
    if program == 'curl' and os.name == 'nt':
        git = shutil.which('git')
        if git:
            own = os.path.join(os.path.dirname(os.path.dirname(git)), 'mingw64', 'bin', 'curl.exe')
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


def _flag_name(word):
    """The flag a dash word names, without any value written against it."""
    name = word.partition('=')[0]
    if not name.startswith('--'):
        name = name[:2]
    return name if _FLAG_NAME.fullmatch(name) else None


def _flags_in(args, known_to_take_value):
    """(flag, word) for each flag in `args`, skipping a dash word that is the
    value of the flag before it, up to a `--`."""
    previous = None
    for word in args:
        if word == '--':
            return
        name = _flag_name(word) if word.startswith('-') else None
        if name and name not in _HELP_FLAGS and not (previous and known_to_take_value(previous)):
            yield name, word
        whole = word.startswith('--') or len(word) == 2
        previous = name if name and whole and '=' not in word and name not in _HELP_FLAGS else None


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

    for flag, word in _flags_in(args[len(words):], takes_value):
        answer = ask(word if _SHORT_BUNDLE.fullmatch(word) else flag)
        if _COBRA_UNKNOWN.search(answer):
            letter = _COBRA_BAD_LETTER.search(answer)
            return words, f'-{letter[1]}' if letter else flag
    return None


def _check_curl(program, args):
    def takes_value(flag):
        return 'requires parameter' in _ask(program, ['-q', flag])

    for flag, _ in _flags_in(args, takes_value):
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


_CHECKS = {
    'gh': _check_cobra, 'glab': _check_cobra, 'curl': _check_curl,
    'tofu': _check_terraform, 'terraform': _check_terraform,
}

# Programs that had a rule before this check existed, none yet tried for a form
# that only prints. `claude` ignores a made-up flag beside `--version`.
NOT_CHECKED = frozenset("""
    awk aws az bq bun claude date decktape docker docker-compose docx2pdf ffmpeg find fsutil
    gcloud gofmt grype gsutil git heif-convert hostname iconv kill kubectl mktemp npm pandoc
    pdfimages pdftohtml pdftoppm pdftotext pdfunite pip pnpm psql reg rg rm schtasks snyk sort
    tee trivy uniq wevtutil wmic xxd yarn yt-dlp
""".split())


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
        return (f'BLOCKED: `{command}` has no `{flag}` flag, so this call would fail. '
                f'Check `{command} {"-help" if program in ("tofu", "terraform") else "--help"}` for '
                f'the flags it takes, then re-run without `{flag}` or with the one you meant.{hint}')
    return None
