"""Per-program rules for programs that are safe only in some forms.

The README's "Rule or code" section says which programs get a rule here and
which get one in program_forms.py instead.
The rules live in tool_rules.json, keyed by the program's lowercase name
without `.exe`:

    {"winget": {"subcommands": ["list", "search", "show"]},
     "rg": {"unless_flags": ["--pre"]},
     "ffmpeg": {"paths_inside_repo": true}}

A rule may carry any of these keys, and a command passes only when every key
it carries passes:
- subcommands: the first word after the program is one of these, so a flag's
  value can never pass for the subcommand.
- unless_flags: no argument is one of these flags, its `--flag=value` form, its
  `-flag:stream` form (ffmpeg's stream specifier), its single-dash `-flag` form, or an abbreviation of one of these long flags, and a one-letter flag also matches any single-dash argument containing that
  letter, which covers a bundle (`-xd`) and an attached value (`-ofile`).
  Nor may bash be able to rewrite a word into a listed flag that doesn't start
  with `-` (_hides_plain_flag).
- paths_inside_repo: every argument that isn't a flag, every `--flag=value`
  value, and every path attached to a single-dash flag (`-o../x`, `-out:C:/x`) is inside
  the working directory or a trusted location (paths.is_in_trusted_location),
  and none is a URL or holds a variable. /dev/null passes too. A script or
  macro word and a `|command` never pass, and a `format:path` word needs its
  path inside.
- paths_in_values: for a program that takes file names inside an option's value
  (`-vf metadata=print:file=x`, a `tee` output `a.mkv|b.mkv`),
  paths_inside_repo judges each piece of every word as a path
  (value_paths_ok) in place of the whole word, so `-map 0:a` names no drive.
  A brace list (`{a,b}`) never passes.
- bare_flags: flags that take no value, for the two keys below.
- existing_inputs: the word after `flag` is a file the program only reads, so
  one that exists passes wherever it sits, other than a credential store
  (paths.overlaps_sensitive_read_path) or a script ffmpeg would run (`.avs`). A network share, or a word with a `=`,
  which could be a filter graph, is judged like any other word. The word before
  `flag` must be no flag, or one of `bare_flags` or `after_flags`, which take no
  value: after any other flag, `flag` could itself be a value and the next word
  an output.
- new_file_output: one more form beside paths_inside_repo, for ffmpeg saving a
  new media file: the last argument may also sit in a trusted destination
  (paths.is_path_within_trusted_destination). Every word before it must be one
  of `bare_flags`, or one of `value_flags` (with or without a `:stream` suffix)
  followed by its value, with `-n` (never overwrite) and `-i` among them. The
  output has one of `extensions`. Still-image (`jpg`, `png`) and playlist
  (`m3u8`, `mpd`) extensions stay off that list, and `-f` and filters off the
  flag lists, since each can overwrite an existing file despite `-n`.
- at_files: the program reads more arguments from an `@file` word, so one never
  passes.
- value_flags: an argument starting with one of these is that switch and its
  value (`-ojson`, `-sc`), so the one-letter matching of unless_flags skips it.
- subcommand_words: for each subcommand listed, every later word that isn't a
  flag is one of its words (`mise env -s bash`, never `mise env node@24`).
- file_only_flags: the value of each names a `.toml` file, never an inline
  setting (`ruff --config fix=true`).
  A bundle can end in a flag that takes the value (`-co../x` is `-c -o ../x`),
  so the text after each character of a bundle is checked too, `=` or not.
  A word after `--`, and a dash with no flag letter after it (`-/../x`), count
  as paths.
  A plain word counts as a file name in the working directory, which is harmless.
  `xargs` or `find -exec` adding names to such a program, or to one with a
  spec, is BLOCKed (enforce.detect_fed_file_names).
- windows_switches: for a Windows program that reads its switches with `/` or
  `-` in either case, `/x`, `//x` (Git Bash's way to pass `/x`) and `-X` are all read as `-x` before the
  other keys are applied, so list each switch once, as `-x`.
- refused: "prompt" makes a command the rule doesn't pass prompt. The README's
  "Rule or code" section says which rules carry it.

Any other command a rule doesn't pass goes to the AI, which judges that one
call (commands.is_unknown_command_safe).
Rules reach this file through a reviewed PR.
"""
import json
import os
import re

from .paths import (
    file_exists, is_in_trusted_location, is_network_path, is_null_device, is_path_within_cwd,
    is_path_within_trusted_destination, overlaps_sensitive_read_path,
)
from .shell import BRACE_LIST, EXPANSIONS, bash_words, shell_tokenize, split_leading_assignments

# An attached value that names a place outside the working directory: one with a
# slash, or a leading dot or tilde. A plain word (`-b:a`, `-ofile`) is a name in
# the working directory at worst.
_ATTACHED_PATH = re.compile(r'.*[/\\]|[.~]')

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


def _values_are_files(args, flags):
    for i, arg in enumerate(args):
        name, eq, value = arg.partition('=')
        if name not in flags:
            continue
        if not eq:
            value = args[i + 1] if i + 1 < len(args) else ''
        if '=' in value or not value.endswith('.toml'):
            return False
    return True


def _has_flag(args, flags):
    for arg in args:
        name = arg.split('=', 1)[0]
        for flag in flags:
            if flag in (name, name.split(':', 1)[0]) or (flag.startswith('--') and name == flag[1:]):
                return True
            # getopt_long accepts an unambiguous prefix of a long flag, down to one
            # letter; any prefix matches here, which refuses more than getopt would.
            if flag.startswith('--') and len(name) > 2 and name.startswith('--') and flag.startswith(name):
                return True
            if (len(flag) == 2 and flag[1] != '-' and arg.startswith('-')
                    and not arg.startswith('--') and flag[1] in name[1:]):
                return True
    return False


def _path_ok(value):
    if is_null_device(value):
        return True
    # A URL, or a variable the shell expands to a place this can't see.
    if '://' in value or re.search(r'[$`]|%\w+%', value):
        return False
    return is_path_within_cwd(value) or is_in_trusted_location(value)


def _operand_ok(word, at_files):
    """A word that is no flag. With `at_files`, `@file` takes more arguments
    from a file this never reads. `format:path` (ImageMagick) names its file
    after the colon, so both readings are checked. A script or macro (`msl:`,
    a `.msl` file, `vnd.sun.star.script:`, `macro:`) and a `|command` never
    pass."""
    if at_files and word.startswith('@'):
        return False
    if word.startswith('|') or word.lower().endswith('.msl') or not _path_ok(word):
        return False
    prefix = re.match(r'[A-Za-z][\w.+-]+:', word)
    if not prefix:
        return True
    name = prefix[0].lower()
    if name in ('msl:', 'macro:') or name.startswith('vnd.'):
        return False
    return _operand_ok(word[prefix.end():], at_files)


def _attached_ok(arg):
    """The value may follow any one-letter flag of a bundle (`-o../x`, `-co../x`,
    `-o../x=y`) or a multi-letter one after a colon (`-out:C:/x`). A bundle ends
    where a path starts."""
    bundle = max(re.match(r'-[^/\\.~:]*', arg).end(), 2)
    attached = [arg[k:] for k in range(2, bundle + 1)]
    attached += [arg.split(':', 1)[1]] if ':' in arg else []
    return not any((_ATTACHED_PATH.match(v) or re.search(r'[$`%]', v)) and not _path_ok(v) for v in attached)


def _paths_inside(args, at_files=False):
    operands = False
    for arg in args:
        if arg == '--' and not operands:
            operands = True
            continue
        if not arg.startswith('-'):
            if not _operand_ok(arg, at_files):
                return False
            continue
        # A word after `--`, or a dash and no flag letter (`-/../x`, which can
        # also be the value of the flag before it), is a path, and a program
        # that ignores `--` still reads its flag.
        if (operands or not (arg[1:2].isalnum() or arg.startswith('--'))) and not _path_ok(arg):
            return False
        _, eq, value = arg.partition('=')
        if eq and value and not _path_ok(value):
            return False
        if not arg.startswith('--') and not _attached_ok(arg):
            return False
    return True


# A drive letter stays with its path.
_VALUE_PIECE = re.compile(r'(?:\s*[A-Za-z]:(?=/))?[^=:|,;\[\]]+')
# Where a word, a `tee` output or a quoted value starts, past any protocol (`file:`).
_NAME_START = r"(?:^|[|\]'])\s*(?:[A-Za-z]\w+:)*"
# A name in a drive's current folder (`Q:out`): a lone letter and a colon there,
# or a lone letter whose colon is escaped.
_DRIVE_NAME = re.compile(_NAME_START + r"[A-Za-z]:(?![/\\])|(?<![\w%])[A-Za-z]\\+:(?![/\\])")
# ffmpeg's network protocols, each of which also opens without `//`.
_NETWORK_NAME = re.compile(
    _NAME_START + r'(?:amqp|dtls|ffrtmp|ftp|gopher|http|icecast|ipfs|ipns|mms|prompeg|rist|rtmp|rtp|rtsp|sctp|sftp|smb|srt|tcp'
    r'|tls|udp|zmq)\w*:', re.IGNORECASE)
# These take commands while they run, which can set another filter's file name.
_COMMAND_FILTERS = re.compile('sendcmd|zmq')
# Inputs ffmpeg hands to a script engine, which can run any program.
_SCRIPT_FORMATS = {'avisynth', 'vapoursynth'}


def value_paths_ok(word):
    """True when every piece of `word` passes as a path, split where ffmpeg
    splits a filter graph, a codec parameter list, or a `tee` output. ffmpeg
    drops quotes and undoes backslash escapes at each level it parses, so
    `.\\./x` and `.'.'/x` both open `../x`: the word is judged as written, where
    a backslash can be a Windows separator, and again after each undoing."""
    judged = None
    while judged != word:
        judged = word
        unquoted = word.replace("'", '')
        if any(map(_DRIVE_NAME.search, (word, unquoted))) or _NETWORK_NAME.search(unquoted):
            return False
        text = re.sub(r"\\+(?=[=:|,;\[\]'])", '', word).replace("'", '').replace('\\', '/')
        if '://' in text or _COMMAND_FILTERS.search(text) or not all(_path_ok(piece.strip()) for piece in _VALUE_PIECE.findall(text)):
            return False
        word = re.sub(r'\\(.)', r'\1', word, flags=re.DOTALL)
    return True


def _without_existing_inputs(args, rule):
    """`args` less each file the `existing_inputs` key passes (module docstring)."""
    form = rule.get('existing_inputs')
    if not form or any(arg.lower() in _SCRIPT_FORMATS for arg in args):
        return args

    def is_input(i):
        before = args[i - 2] if i > 1 else ''
        return (i > 0 and args[i - 1] == form['flag']
                and (not before.startswith('-') or before in rule['bare_flags'] + form['after_flags'])
                # Asking whether a share exists would contact its server.
                and '=' not in args[i] and not is_network_path(args[i])
                and not args[i].lower().endswith('.avs')
                and file_exists(args[i]) and not overlaps_sensitive_read_path(args[i]))

    return [arg for i, arg in enumerate(args) if not is_input(i)]


def names_protocol(path):
    """True for a colon past the drive letter, which ffmpeg reads as a protocol (`md5:`, `file:`)."""
    return ':' in re.sub(r'^[A-Za-z]:', '', path)


def _is_new_file_output(args, form, bare_flags):
    """True when `args` is the `new_file_output` form (module docstring). Each
    value flag takes the next word whatever it looks like, as ffmpeg does."""
    # A brace, variable, backtick, or wildcard can expand to an option this never sees.
    if not form or not args or any(char in arg for arg in args for char in '{$`*?['):
        return False
    *options, output = args
    words = iter(options)
    seen = set()
    for word in words:
        name = word.split(':', 1)[0]
        if word in bare_flags:
            seen.add(word)
        elif name in form['value_flags'] and next(words, None) is not None:
            seen.add(name)
        else:
            return False
    # A protocol skips `-n`.
    if names_protocol(output) or output.startswith('-') or any(char in output for char in '%|]'):
        return False
    return ({'-n', '-i'} <= seen
            and os.path.splitext(output)[1][1:].lower() in form['extensions']
            and is_path_within_trusted_destination(output))


def _as_dash_switch(arg):
    """One argument as the `windows_switches` key reads it (module docstring).
    A `--long` flag and a word that is no switch stay as written."""
    switch = re.match(r'(?://?|-)([^-/].*)', arg, re.DOTALL)
    return f'-{switch[1].lower()}' if switch else arg


def _hides_plain_flag(rule, segment):
    """True when bash makes, or could make, a word of `segment` into one of the
    rule's `unless_flags` that doesn't start with `-`, such as `gen*` into
    `generate` or `/[o]` into `/o`. Only the text before the first wildcard or brace is fixed,
    so the word counts when a flag starts with that text. approve.hides_option
    covers the flags that start with `-`."""
    flags = rule.get('unless_flags', [])
    if rule.get('windows_switches'):
        flags = ['/' + flag.lstrip('-') for flag in flags]
    flags = [flag.lower() for flag in flags if not flag.startswith('-')]
    words = bash_words(segment, expansions=True) if flags else []
    if words is None:
        return True
    starts = [re.split(f"[{''.join(EXPANSIONS[c] for c in '*?[{')}]", word) for word in words]
    starts = [(re.sub('^/+', '/', start.lower()), rest) for start, *rest in starts]
    return any(flag.startswith(start) if rest else flag == start for start, rest in starts for flag in flags)


def prompts_when_refused(word):
    """True when a form this program's rule doesn't pass must prompt."""
    return load_rules().get(rule_key(word), {}).get('refused') == 'prompt'


def passes(rule, args):
    """True when the argument list (program name excluded) satisfies every key of `rule`."""
    if not rule:
        return False
    unless_flags = rule.get('unless_flags', [])
    if rule.get('windows_switches'):
        args = [_as_dash_switch(arg) for arg in args]
        unless_flags = [_as_dash_switch(flag) for flag in unless_flags]
    if 'subcommands' in rule:
        if not args or args[0] not in rule['subcommands']:
            return False
    values = tuple(rule.get('value_flags', []))
    if _has_flag([arg for arg in args if not (values and arg.startswith(values))], unless_flags):
        return False
    words = rule.get('subcommand_words', {}).get(args[0]) if args else None
    if words is not None and any(not arg.startswith('-') and arg not in words for arg in args[1:]):
        return False
    if not _values_are_files(args, rule.get('file_only_flags', [])):
        return False
    if rule.get('paths_inside_repo'):
        checked = args[:-1] if _is_new_file_output(args, rule.get('new_file_output'), rule.get('bare_flags')) else args
        checked = _without_existing_inputs(checked, rule)
        if rule.get('paths_in_values'):
            return all(map(value_paths_ok, checked))
        return _paths_inside(checked, rule.get('at_files', False))
    return True


def has_rule(word):
    return rule_key(word) in load_rules()


def rule_allows(word, seg):
    """True when tool_rules.json has a rule for this program and the segment passes it.
    A segment that sets a variable first is never passed: the variable can hand
    the program an option no argument shows."""
    rule = load_rules().get(rule_key(word))
    names, rest = split_leading_assignments(seg)
    if rule is None or names:
        return False
    if rule.get('paths_in_values'):
        words = bash_words(rest, expansions=True)
        if words is None or any(map(BRACE_LIST.search, words)):
            return False
    if _hides_plain_flag(rule, rest):
        return False
    return passes(rule, shell_tokenize(rest)[1:])
