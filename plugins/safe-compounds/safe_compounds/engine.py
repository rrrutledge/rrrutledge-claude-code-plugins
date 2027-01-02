"""The shape engine: one reader for every program with a spec in `specs/`.

A spec (`specs/<program>.json`) lists a program's subcommands and options,
and gives each risky one a role. The engine parses a call against it the way
the program's own option parser does, and decides from the roles alone, so a
new subcommand, option or config key is a data edit in the spec. Code holds
only what no spelling can make visible in the words: the named checks in
checks.py, which read live state.

The spec format
---------------
    program            the program's name
    fallback           where an unlisted subcommand or option goes: "prompt"
                       (an `any_options` subcommand passes its options)
    bare               "allow" when the program with no subcommand is safe
    usage_flag         the flag that makes the program only print usage
                       ("Where a call lands" says on which calls)
    global_options     the options read before the subcommand
    option_sets        named groups of options that several subcommands take
    subcommands        name -> entry, nested to any depth
    config_keys        {"settable": {key: allowed values}}, below

A subcommand entry holds `options` (a key of one or more spellings, such as
"-o --push-option", maps to an option entry), `option_sets` (the names of
the sets it also takes), `positionals` (a list of positional entries, the
last one `"repeat": true` to take the rest), `subcommands`,
`default_subcommand` (the nested one a call naming none runs, as `git stash
-m x` runs `stash push`), `any_options` (true for a subcommand safe with
any option, whose options pass unread), `requires_any` (options of which
the call must carry one, unless a `check` passes), `unless` (a named
condition in checks.py that lifts `requires_any` when it holds),
`usage_flag` (above), `takes_stdin` (true when no input fed to the
subcommand through a redirection, which the hook never reads, could make it
unsafe: `git commit` can only put it in a local commit), and the role fields
below, which apply to every call of that subcommand.

An option entry gives `value`: "none", "required" (`--x v`, `--x=v`, `-xv`,
`-x v`) or "optional" (`--x=v` or `-xv` only). A key "-<number>" matches
`-5` style options. Everything after `--` is positional.

Role fields, on an option, positional or subcommand entry:
    role               one of the roles below
    why                the reason, which the hook logs when the role refuses
    when               a pattern the value must match for the role to apply
    match              a pattern the value must fully match, else a prompt
    refuse_match       a pattern no value may match, else a prompt
    allowed_in_trusted beside `refuse_match`: a pattern of refused values that
                       pass when the folder the call acts in (`Call.folder`,
                       moved by `-C`) is a trusted location (a temp folder or a
                       git work tree), since a path relative to that folder
                       reaches only files that are throwaway or kept in Git
    on_use             "block" to block, with `message`, where the role
                       would otherwise prompt
    check              a named check (checks.py) that, when it passes, lifts a
                       deletes or forces role, or a subcommand's
                       `requires_any`
    with_only          beside `check`: the options the call may carry, any
                       other sending it to a prompt, since the check reads
                       the call as only these options leave it. A `chdir` or
                       `sets_config` option needs no listing: the check reads
                       from that folder, and the config rule judges the
                       setting
    unless_first_positional
                       a pattern: the role is lifted when the call's first
                       positional fully matches it and none follows `--`
    changes_config     marks a use that writes config (see sets_config)
    default            on a positional, the value its role judges when the
                       call leaves it out (`git init` makes its repo in `.`)
    when_option        option names: the role applies only when the call
                       carries one, a value read as options included
    unless_option      option names: the role is lifted when the call carries
                       one after the subcommand, as written (a global `-p`
                       is another option, and a value read as options never
                       lifts a role)
    forms              a list of these field groups, each applied on its own

The roles:
    runs_program       prompts: the value or the call runs a program
    loads_code         prompts: the value names code or config the program loads
    prompts            prompts, for a reason `why` gives
    writes             the value must be a place a command may write
                       (commands._dest_allowed). Prompts when the value is
                       spelled like an option, or when another option takes
                       this one as its value, since the program may pair
                       them differently
    new_repo           the value, a folder the call makes a repo in, must sit
                       in the working directory or a trusted location; with
                       `dev_checkout`, a GitHub repo the first positional
                       names may also go in its checkout folder
                       (paths.is_clone_in_place), and a refused one blocks
                       with `message`, which names that folder, unless
                       a clone there would be refused too, the clone is bare,
                       or the call runs on another computer; with
                       `new_worktree`, it is
                       noted as a worktree the session made
                       (paths.note_new_worktree), and a refused one blocks
                       with `message`, which sends it to `.claude/worktrees`,
                       unless it is already there or on another computer; with
                       `new_project`, a refused one blocks with `message`,
                       which sends a throwaway repo to `.tmp`, unless it is a
                       `~/Dev/<owner>/<repo>` folder or its place can't be
                       told. This block also applies to a call run on another
                       computer over ssh, judged from this computer's disk,
                       since the other computer isn't asked about every command
                       (ssh_hosts.py says when)
    deletes, forces    prompt, unless `check` passes
    sets_config        on an option, its `key=value` (a bare `key` sets it to
                       true) goes to the config rule; on a positional, the
                       positional is a key, judged when another positional
                       follows it or the call carries a `changes_config` use
    chdir              later relative paths and live checks are read from
                       this folder

The config rule: a key must be in `config_keys.settable` (matched without
case, `*` as a wildcard), and its value must be one the entry allows: "*"
for any, a list of values, or `{"role": "writes"}` to judge the value as a
path, one with no wildcard. A settable key must leave unchanged where a
checked call acts and what it can lose, since no check reads `-c` settings.

Every chdir in the call is read before any role judges a path, since the
program reads each path from the last folder `-C` names, wherever the path
stands.

Where a call lands, in this order:
- A call that is only subcommand words and the usage flag is approved, whatever
  roles those subcommands carry, since the program only prints usage. An
  `on_use: block` subcommand is left to the steps below. A nested subcommand
  needs its own `"usage_flag": true` because some read the flag as an argument
  and act.
- A spelling the shapes don't read blocks with the standard spelling: an
  abbreviated long option, a brace group or unquoted wildcard bash would
  expand, and any `on_use: block` form. A block form
  anywhere in the call blocks it, whatever else the call carries, so the
  words are read a second time past anything unlisted to find one.
- A call whose approval needs a live check blocks when it doesn't run alone,
  since another command or a wrapper could change what the check reads.
- An unlisted subcommand or option goes to the fallback, and so does an
  unlisted word where a subcommand with nested ones and no positionals
  expects its nested subcommand.
- A role that refuses prompts.
- A live check runs, and the call is approved if it passes. A check that finds
  the call would fail as written records a block, which the hook gives in place
  of the prompt.

A value read from the next word that itself starts with `-` is also read as
options in its place, and each listed option that reading finds is judged
too, so a value kind the spec gets wrong can't hide a risky option. Those
options can only refuse a call: `requires_any` counts the options the call
carries as written.
"""
import collections
import fnmatch
import functools
import json
import os
import re

from . import checks
from .cloud import _program
from .commands import _dest_allowed
from .log import log_debug
from .paths import (convert_msys_path_to_windows, dev_checkout, from_folder, is_clone_in_place, is_dev_checkout,
                    is_in_trusted_location, is_outside_dev_projects, is_under_claude_worktrees, note_new_worktree,
                    on_another_computer, resolve_against_cwd)
from .shell import BRACE_LIST, EXPANSIONS, bash_words

SPEC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'specs')
PROGRAMS = frozenset(name[:-5] for name in os.listdir(SPEC_DIR) if name.endswith('.json'))

_MARKS = {mark: char for char, mark in EXPANSIONS.items()}
_GLOB_MARKS = ('', '', '')
_ROLES_THAT_PROMPT = {'runs_program', 'loads_code', 'prompts', 'deletes', 'forces'}

Verdict = collections.namedtuple('Verdict', 'decision reason')
Use = collections.namedtuple('Use', 'name entry value separate')


@functools.lru_cache(maxsize=None)
def load(program):
    """The spec of `program`, or None when it has none."""
    if program not in PROGRAMS:
        return None
    with open(os.path.join(SPEC_DIR, f'{program}.json'), encoding='utf-8') as f:
        return json.load(f)


def _literal(word):
    return ''.join(_MARKS.get(c, c) for c in word)


class _Stop(Exception):
    def __init__(self, decision, reason):
        super().__init__(reason)
        self.verdict = Verdict(decision, reason)


class _Table:
    """The options an entry takes: its own, its option sets', then those of
    its default subcommand, which a call naming no nested one runs."""

    def __init__(self, spec, entry):
        self.options = {}
        self.any_options = bool(entry.get('any_options'))
        default = entry.get('subcommands', {}).get(entry.get('default_subcommand'), {})
        groups = [group.get('options', {}) for group in (entry, default)]
        groups += [spec.get('option_sets', {}).get(name, {})
                   for name in entry.get('option_sets', []) + default.get('option_sets', [])]
        for group in groups:
            for key, option in group.items():
                for name in key.split():
                    self.options.setdefault(name, option)

    def abbreviated(self, name):
        """The one long option `name` abbreviates, or None."""
        found = {n for n in self.options if n.startswith(name) and n.startswith('--')}
        return found.pop() if len(found) == 1 else None


class Call:
    """One parsed call: each option used, each positional with its entry, and
    the folders `chdir` options moved it to."""

    def __init__(self):
        self.uses = []          # (Use, owner entry) in call order
        self.shadow_uses = []   # options read from a value that starts with `-`
        self.positionals = []   # (word, positional entry or None, after `--`)
        self.entries = []       # the subcommand entries the call passed through

    @property
    def chdirs(self):
        """The folders `chdir` options name, in call order."""
        return [use.value or '' for use, _ in self.uses if use.entry.get('role') == 'chdir']

    def positional_words(self):
        return [word for word, _, _ in self.positionals]

    def folder(self, start=None):
        """Where the call acts: the working directory (`start`, when given),
        moved by each chdir. Any `..` stays, for the place checks to judge."""
        folder = start or os.environ.get('CLAUDE_CWD', os.getcwd())
        for value in self.chdirs:
            if value:
                folder = os.path.join(folder, convert_msys_path_to_windows(os.path.expanduser(value)))
        return folder

    def located(self, path):
        """`path` as the program reads it, relative ones from the chdir folder."""
        path = os.path.expanduser(path)
        return from_folder(path, self.folder()) if self.chdirs else path


def _read_options(spec, table, words, i, stop_at_positional, call, owner, lenient=False):
    """Read words from `i` against `table`, adding each option to `call`.
    Returns the index of the first positional when `stop_at_positional`, else
    reads to the end, adding positionals to `call.positionals` unmatched.
    An empty word that follows an option as its value is the value `''`;
    None means the call gives the option no value.
    `lenient` reads past an unlisted option or a missing value."""
    while i < len(words):
        word = words[i]
        i += 1
        if word == '--':
            call.positionals += [(w, None, True) for w in words[i:]]
            return len(words)
        if word.startswith('--') and len(word) > 2:
            name, eq, value = word.partition('=')
            option = table.options.get(name)
            if option is None and (lenient or table.any_options):
                continue
            if option is None:
                full = table.abbreviated(name)
                if full:
                    raise _Stop('block', f'BLOCKED: `{name}` abbreviates `{full}`. Write `{full}` in full, '
                                'so the hook reads the option the program will, and re-run.')
                raise _Stop('fallback', f'{spec["program"]}: option {name} is not in the spec')
            kind = option.get('value', 'none')
            separate = False
            if kind == 'required' and not eq:
                if i >= len(words) and lenient:
                    break
                if i >= len(words):
                    raise _Stop('fallback', f'{name} is missing its value')
                value, separate = words[i], True
                i += 1
            elif kind == 'none' and eq and not lenient:
                raise _Stop('fallback', f'{name} takes no value')
            call.uses.append((Use(name, option, value if (eq or separate) else None, separate), owner))
            continue
        if word.startswith('-') and len(word) > 1:
            if re.fullmatch(r'-\d+', word) and '-<number>' in table.options:
                call.uses.append((Use('-<number>', table.options['-<number>'], word[1:], False), owner))
                continue
            j = 1
            while j < len(word):
                name = '-' + word[j]
                option = table.options.get(name)
                if option is None and (lenient or table.any_options):
                    break
                if option is None:
                    raise _Stop('fallback', f'{spec["program"]}: option {name} is not in the spec')
                kind = option.get('value', 'none')
                rest = word[j + 1:]
                if kind == 'none':
                    call.uses.append((Use(name, option, None, False), owner))
                    j += 1
                    continue
                separate = False
                if kind == 'required' and not rest:
                    if i >= len(words) and lenient:
                        break
                    if i >= len(words):
                        raise _Stop('fallback', f'{name} is missing its value')
                    rest, separate = words[i], True
                    i += 1
                # An empty word of its own (`-m ""`) is a value; no attached text is none.
                call.uses.append((Use(name, option, rest if rest or separate else None, separate), owner))
                break
            continue
        if stop_at_positional:
            return i - 1
        call.positionals.append((word, None, False))
    return i


def read_global_options(spec, words, call=None, lenient=True):
    """Read the options before the subcommand into `call`, and return the
    index of the word after them."""
    table = _Table(spec, {'options': spec.get('global_options', {})})
    return _read_options(spec, table, words, 1, True, call or Call(), spec, lenient)


def _parse(spec, marked, lenient=False):
    """The Call for `marked` words, or raise _Stop. `lenient` reads past
    every unlisted word, for the search for a block form."""
    for word in marked:
        if BRACE_LIST.search(word) and not lenient:
            raise _Stop('block', f'BLOCKED: `{_literal(word)}` is a brace group bash expands into more words '
                        'before the program reads them. Write each word out, and re-run.')
        if any(mark in word for mark in _GLOB_MARKS) and not lenient:
            raise _Stop('block', f'BLOCKED: bash expands the wildcard in `{_literal(word)}` into file names '
                        f'before {spec["program"]} reads them. Quote it so the program matches the '
                        'pattern itself, or write the names out, and re-run.')
    words = [_literal(word) for word in marked]
    call = Call()
    i = read_global_options(spec, words, call, lenient)
    entry, group = spec, spec.get('subcommands', {})
    first = True
    while i < len(words) and group:
        word = words[i]
        if word not in group and entry.get('default_subcommand') and not first:
            entry = group[entry['default_subcommand']]
            call.entries.append(entry)
            break
        if word not in group:
            if first and lenient:
                return call
            if not lenient and (first or not entry.get('positionals')):
                raise _Stop('fallback', f'{spec["program"]}: subcommand {word} is not in the spec')
            break
        entry = group[word]
        call.entries.append(entry)
        first = False
        nested = entry.get('subcommands', {})
        i = _read_options(spec, _Table(spec, entry), words, i + 1, bool(nested), call, entry, lenient)
        group = nested
    if not call.entries:
        if i < len(words) or call.positionals:
            raise _Stop('fallback', f'{spec["program"]}: no subcommand in the spec')
        return call
    _read_options(spec, _Table(spec, entry), words, i, False, call, entry, lenient)
    named = entry.get('positionals', [])
    for k, (word, _, after) in enumerate(call.positionals):
        slot = named[k] if k < len(named) else (named[-1] if named and named[-1].get('repeat') else None)
        call.positionals[k] = (word, slot, after)
    for use, owner in list(call.uses):
        if use.separate and re.match(r'--?[A-Za-z0-9]', use.value):
            shadow = Call()
            table = _Table(spec, owner if owner is not spec else {'options': spec.get('global_options', {})})
            if not lenient and any(form.get('role') == 'writes' for form in _forms(table.options.get(use.value, {}))):
                raise _Stop('prompt', f'{use.name} takes {use.value} as its value here, but the program may '
                            'read it as the option that writes a file')
            _read_options(spec, table, [use.value], 0, False, shadow, owner, lenient=True)
            call.shadow_uses += shadow.uses
    return call


def _forms(entry):
    return entry.get('forms') or [entry]


def _applies(form, value):
    when = form.get('when')
    return when is None or (value is not None and re.search(when, value))


def _setting_ok(spec, key, value, call):
    """The config rule for one key and value."""
    settable = spec.get('config_keys', {}).get('settable', {})
    allowed = next((v for k, v in settable.items() if fnmatch.fnmatchcase(key.lower(), k.lower())), None)
    if allowed is None:
        return f'config key {key} is not in config_keys.settable'
    if value is None or allowed == '*':
        return None
    if isinstance(allowed, dict) and allowed.get('role') == 'writes':
        return None if not re.search(r'[*?\[]', value) and _dest_allowed(call.located(value)) else f'{key} names a place outside where a command may write'
    if isinstance(allowed, list) and value in allowed:
        return None
    return f'{key}={value} is not a value config_keys.settable allows'


def _judge_form(spec, form, value, call, pending, kind):
    """Apply one form's role to `value`; raise _Stop when it refuses."""
    if not _applies(form, value):
        return
    needed = form.get('when_option')
    if needed and not any(use.name in needed for use, _ in call.uses + call.shadow_uses):
        return
    if any(use.name in form.get('unless_option', ()) and owner is not spec for use, owner in call.uses):
        return
    why = form.get('why', '')
    if value is not None:
        if form.get('match') and not re.fullmatch(form['match'], value):
            raise _Stop('fallback', f'{value} is outside the values the spec allows. {why}'.strip())
        if (form.get('refuse_match') and re.search(form['refuse_match'], value)
                and not (form.get('allowed_in_trusted') and re.fullmatch(form['allowed_in_trusted'], value)
                         and is_in_trusted_location(call.folder()))):
            raise _Stop('fallback', f'{value} is a value the spec refuses. {why}'.strip())
    role = form.get('role')
    if role is None or role in _ROLES_THAT_PROMPT:
        pattern = form.get('unless_first_positional')
        if pattern:
            words = call.positional_words()
            if words and re.fullmatch(pattern, words[0]) and not any(after for _, _, after in call.positionals):
                return
        if form.get('on_use') == 'block':
            raise _Stop('block', form['message'].format(value=value or '', rest=(value or '')[1:]))
        if role is None:
            return
        if form.get('check'):
            pending.append(form)
            return
        raise _Stop('prompt', why or f'{kind} has the {role} role')
    if role == 'writes':
        # git strips some options before others read their values, so a
        # destination spelled like an option may not be the one written.
        if value is not None and re.match(r'--?[A-Za-z0-9]', value):
            raise _Stop('prompt', f'{value} looks like an option, so the destination is unclear. {why}'.strip())
        if value is not None and not _dest_allowed(call.located(value)):
            raise _Stop('prompt', f'{value} is outside where a command may write. {why}'.strip())
    elif role == 'new_repo':
        if value is not None:
            words = call.positional_words()
            bare = any(use.name in ('--bare', '--mirror') for use, _ in call.uses)   # no checkout
            source = words[0] if form.get('dev_checkout') and words and not bare else ''
            checkout = dev_checkout(source)
            if checkout and len(words) == 1:
                value = os.path.basename(checkout)   # the folder git makes when the call names none
            path = call.located(value)
            if not (is_clone_in_place(path, source) or is_in_trusted_location(path)):
                # A repo on another computer can't be read here, so that computer's hook blocks it.
                if form.get('new_worktree') and not (on_another_computer() or is_under_claude_worktrees(path)):
                    raise _Stop('block', form['message'].format(value=value))
                if checkout and is_dev_checkout(checkout, source) and not on_another_computer():
                    raise _Stop('block', form['message'].format(checkout=checkout))
                if form.get('new_project') and is_outside_dev_projects(path):
                    # As `~`, so a call run on another computer isn't shown this one's home folder.
                    home = re.escape(os.path.normpath(os.path.expanduser('~')))
                    shown = re.sub(home + r'(?=$|[\\/])', '~', os.path.normpath(resolve_against_cwd(convert_msys_path_to_windows(path))))
                    raise _Stop('block', form['message'].format(value=shown))
                raise _Stop('prompt', f'{value} would make a repo outside the working directory and the '
                            'trusted locations')
            if form.get('new_worktree'):
                note_new_worktree(path)
    elif role == 'sets_config' and kind == 'option':
        key, eq, setting = (value or '').partition('=')
        refusal = _setting_ok(spec, key, setting if eq else 'true', call)
        if refusal:
            raise _Stop('prompt', refusal)


def _config_changed(call):
    return (any(use.entry.get('changes_config') for use, _ in call.uses + call.shadow_uses)
            or any(entry.get('changes_config') for entry in call.entries))


def _judge(spec, call, alone, run_checks):
    pending = []
    for use, _ in call.uses + call.shadow_uses:
        for form in _forms(use.entry):
            _judge_form(spec, form, use.value, call, pending, 'option')
    for entry in call.entries:
        for form in _forms(entry):
            if form.get('role') or form.get('on_use'):
                _judge_form(spec, form, None, call, pending, 'subcommand')
        required = entry.get('requires_any')
        if (required and not any(use.name in required for use, _ in call.uses)
                and not (entry.get('unless') and checks.CONDITIONS[entry['unless']](call))):
            if not entry.get('check'):
                raise _Stop('fallback', f'the call carries none of {", ".join(required)}')
            pending.append(entry)
    words = call.positionals
    for k, (word, slot, _) in enumerate(words):
        if slot is None:
            continue
        for form in _forms(slot):
            if form.get('role') == 'sets_config':
                if k + 1 < len(words) or _config_changed(call):
                    value = words[k + 1][0] if k + 1 < len(words) else None
                    refusal = _setting_ok(spec, word, value, call)
                    if refusal:
                        raise _Stop('prompt', refusal)
                continue
            _judge_form(spec, form, word, call, pending, 'positional')
    named = call.entries[-1].get('positionals', []) if call.entries else []
    for slot in named[len(words):]:
        if 'default' in slot:
            for form in _forms(slot):
                _judge_form(spec, form, slot['default'], call, pending, 'positional')
    if pending:
        names = [form['check'] for form in pending]
        allowed = set().union(*(form.get('with_only', []) for form in pending))
        extra = [use.name for use, _ in call.uses + call.shadow_uses
                 if allowed and use.name not in allowed and use.entry.get('role') not in ('chdir', 'sets_config')]
        if extra:
            raise _Stop('prompt', f'{", ".join(names)} reads the call without {", ".join(extra)}')
        if not alone:
            raise _Stop('block', f'BLOCKED: this {spec["program"]} call is approved only after a live check '
                        f'({", ".join(names)}) that another command in the same line, or a wrapper, could '
                        'make stale. Run it as its own command, and re-run the rest separately.')
        if not run_checks:
            return Verdict('allow', 'pending live check')
        for name in names:
            passed, reason = checks.CHECKS[name](call)
            if not passed:
                return Verdict('prompt', f'{name}: {reason}')
    return Verdict('allow', 'the spec takes every word and no role refuses')


def read_call(spec, words):
    """The Call for `words`, read past anything unlisted, or None."""
    try:
        return _parse(spec, words, lenient=True)
    except _Stop:
        return None


def _block_form(spec, words):
    """The message of the first `on_use: block` form anywhere in the call,
    the words read past anything unlisted, or None."""
    call = read_call(spec, words)
    if call is None:
        return None
    found = [(form, use.value) for use, _ in call.uses + call.shadow_uses for form in _forms(use.entry)]
    found += [(form, None) for entry in call.entries for form in _forms(entry)]
    found += [(form, word) for word, slot, _ in call.positionals if slot for form in _forms(slot)]
    for form, value in found:
        if form.get('on_use') == 'block' and _applies(form, value):
            return form['message'].format(value=value or '', rest=(value or '')[1:])
    return None


def asks_usage(spec, words):
    """True when the call is only subcommand words and the spec's usage flag,
    on a path where that flag prints usage."""
    flag = spec.get('usage_flag')
    if not flag or len(words) < 3 or words[-1] != flag:
        return False
    entry = spec
    for depth, word in enumerate(words[1:-1]):
        entry = entry.get('subcommands', {}).get(word)
        if entry is None or entry.get('on_use') == 'block' or (depth and not entry.get('usage_flag')):
            return False
    return True


def read_form(words, subcommand, option):
    """The Call for `words` when the spec takes it and it runs `subcommand`
    with `option` (under any of its names), else None. Runs no live check."""
    if judge(words, run_checks=False).decision != 'allow':
        return None
    spec = load(_program(words[0]))
    try:
        call = _parse(spec, words)
    except _Stop:     # a usage call (`-h`), which `judge` allows unparsed
        return None
    entry = spec['subcommands'][subcommand]
    form = _Table(spec, entry).options[option]
    if call.entries != [entry] or not any(use.entry is form for use, _ in call.uses):
        return None
    return call


def judge(words, alone=True, run_checks=True):
    """The Verdict for one call, `words` as segment_words gives them:
    'allow', 'prompt', 'block' (its reason the message), or 'fallback'."""
    spec = load(_program(words[0])) if words else None
    if spec is None:
        return Verdict('fallback', 'no spec')
    if len(words) == 1:
        return Verdict('allow' if spec.get('bare') == 'allow' else 'fallback', 'no subcommand')
    if asks_usage(spec, words):
        return Verdict('allow', 'only prints usage')
    try:
        call = _parse(spec, words)
        if not call.entries and spec.get('bare') != 'allow':
            return Verdict('fallback', 'no subcommand')
        verdict = _judge(spec, call, alone, run_checks)
    except _Stop as stop:
        verdict = stop.verdict
    if verdict.decision in ('prompt', 'fallback'):
        message = _block_form(spec, words)
        if message:
            verdict = Verdict('block', message)
    if verdict.decision != 'allow':
        log_debug(f'{spec["program"]}: {verdict.decision}: {verdict.reason}')
    return verdict


def segment_words(segment):
    """The words bash hands the program for `segment`, with the marks of
    shell.EXPANSIONS where bash could rewrite one, or None when unsure."""
    return bash_words(segment, expansions=True)


def spelling_block(words, alone, readable):
    """The block message for one call, or None. Words bash may hand over
    differently (`readable` False, read by shell_tokenize) are searched
    only for a block form."""
    if not readable:
        return _block_form(load(_program(words[0])), words)
    verdict = judge(words, alone=alone, run_checks=False)
    return verdict.reason if verdict.decision == 'block' else None


def takes_stdin(words):
    """True when the call's subcommand has `takes_stdin` in its spec. The
    call's words are judged separately."""
    spec = load(_program(words[0])) if words else None
    if spec is None:
        return False
    try:
        call = _parse(spec, words)
    except _Stop:
        return False
    return bool(call.entries) and call.entries[-1].get('takes_stdin', False)


def allows(words, alone=True):
    """True when the call is approved."""
    return judge(words, alone=alone).decision == 'allow'
