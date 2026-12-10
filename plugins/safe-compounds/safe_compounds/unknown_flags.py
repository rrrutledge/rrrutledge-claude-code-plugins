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

Every program with a spec, an entry in tool_rules.json, or a checker in
program_forms.py or `SUBCOMMAND_SPECS` belongs in `_CHECKS` or `NOT_CHECKED`,
and a test fails until it is in one. Give a new program a check:
run it with a made-up flag in a form that only prints, and add the form to
`_CHECKS` when it rejects the flag. A new program goes in `NOT_CHECKED` only
when no such form exists or the program isn't installed to try. The comment on
`NOT_CHECKED` says why each entry is there.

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


def _ask(program, args):
    """What `program args` prints, or '' when it can't be asked. A program in
    the working directory, which Windows searches first, is never run. Neither
    is a Windows `.cmd` or `.bat` shim: cmd.exe would read an `&` in an
    argument as the start of another command.

    `gh` and `glab` get an empty config folder, so no alias exists: a shell
    alias nested under a built-in group would run despite `--help`."""
    found = shutil.which(program)
    if (not found or os.path.normcase(os.path.dirname(os.path.abspath(found))) == os.path.normcase(os.getcwd())
            or found.lower().endswith(('.cmd', '.bat'))
            or os.environ.get('SAFE_COMPOUNDS_NO_FLAG_LOOKUP')):
        return ''
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as empty:
            result = subprocess.run([os.path.abspath(found), *args], capture_output=True, timeout=5,
                                    stdin=subprocess.DEVNULL, cwd=empty,
                                    env={**os.environ, 'GH_CONFIG_DIR': empty, 'GLAB_CONFIG_DIR': empty},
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


_CHECKS = {
    'gh': _check_cobra, 'glab': _check_cobra,
    'tofu': _check_terraform, 'terraform': _check_terraform,
}

# Programs with no verified form that only prints. `claude` ignores a made-up
# flag beside `--version`, and `curl` reads `--version` as the value of a flag
# that takes one. The rest are untried.
NOT_CHECKED = frozenset("""
    awk aws az bq bun claude curl date decktape docker docker-compose docx2pdf ffmpeg find fsutil
    gcloud gofmt grype gsutil git heif-convert hostname iconv kill kubectl mktemp npm pandoc
    pdfimages pdftohtml pdftoppm pdftotext pdfunite pip pnpm psql reg rg rm schtasks snyk sort
    tee trivy uniq wevtutil wmic xxd yarn yt-dlp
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
                f'Check `{command} {"-help" if program in ("tofu", "terraform") else "--help"}` for '
                f'the flags it takes, then re-run without `{flag}` or with the one you meant.{hint}')
    return None
