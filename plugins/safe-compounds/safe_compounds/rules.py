"""Per-program rules for programs that are safe only in some forms.

A program safe in every form goes into TRUSTED_COMMANDS (trust.py), and a new
subcommand of a tool the hook already models goes into that tool's set in
commands.py. Every other rule lives in tool_rules.json, keyed by the program's
lowercase name without `.exe`:

    {"winget": {"subcommands": ["list", "search", "show"]},
     "rg": {"unless_flags": ["--pre"]},
     "ffmpeg": {"paths_inside_repo": true}}

A rule may carry any of these keys, and a command passes only when every key
it carries passes:
- subcommands: the first word after the program that isn't a flag is one of these.
- unless_flags: no argument is one of these flags, in its `--flag=value` form,
  or, for a one-letter flag, with its value attached (`-ofile`).
- paths_inside_repo: every argument that isn't a flag, and every `--flag=value`
  value, is inside the working directory or a `.tmp` folder, and none is a URL.
  A plain word such as `192k` counts as a file name in the working directory,
  which is harmless.

A command a rule doesn't pass is not refused: it goes to the AI, which judges
that one call (commands.is_unknown_command_safe).
Rules reach this file through a reviewed PR, which tools/sync_learned.py
proposes at session end.
"""
import json
import os

from .paths import is_path_within_cwd, is_within_any_tmp_dir
from .shell import shell_tokenize

RULES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'tool_rules.json')

_RULES = None


def rule_key(program):
    return program.lower().removesuffix('.exe')


def load_rules():
    global _RULES
    if _RULES is None:
        try:
            with open(RULES_FILE, encoding='utf-8') as f:
                _RULES = json.load(f)
        except (OSError, ValueError):
            _RULES = {}
    return _RULES


def _has_flag(args, flags):
    for arg in args:
        for flag in flags:
            if arg == flag or arg.startswith(flag + '='):
                return True
            if len(flag) == 2 and flag[0] == '-' and flag[1] != '-' and arg.startswith(flag):
                return True
    return False


def _path_ok(value):
    if '://' in value:
        return False
    return is_path_within_cwd(value) or is_within_any_tmp_dir(value)


def _paths_inside(args):
    for arg in args:
        if arg.startswith('-'):
            name, eq, value = arg.partition('=')
            if eq and value and not _path_ok(value):
                return False
        elif not _path_ok(arg):
            return False
    return True


def passes(rule, args):
    """True when the argument list (program name excluded) satisfies every key of `rule`."""
    if not rule:
        return False
    if 'subcommands' in rule:
        sub = next((a for a in args if not a.startswith('-')), None)
        if sub not in rule['subcommands']:
            return False
    if _has_flag(args, rule.get('unless_flags', [])):
        return False
    if rule.get('paths_inside_repo') and not _paths_inside(args):
        return False
    return True


def rule_allows(word, seg):
    """True when tool_rules.json has a rule for this program and the segment passes it."""
    rule = load_rules().get(rule_key(word))
    if rule is None:
        return False
    return passes(rule, shell_tokenize(seg)[1:])
