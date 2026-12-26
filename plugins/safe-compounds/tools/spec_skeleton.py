"""Generate the skeleton of a program's spec file (safe_compounds/specs/) from
the program's own help output, for a person or session to assign roles in.

    python tools/spec_skeleton.py git status log push worktree --out .tmp/git.json \\
        --doc "C:/Program Files/Git/mingw64/share/doc/git-doc/git-{sub}.html"

For each subcommand it runs `<program> <subcommand> -h` and reads the option
lines (`-o, --[no-]output <file>`), then the usage lines for nested
subcommands (`git worktree add ...`), which it reads the same way one level
down. `--doc` names an HTML manual page per subcommand (`{sub}` is the
subcommand, `{program}` the program, and `{program}` alone with no
subcommand gives the global options); every option its definition lists
adds the options a short `-h` leaves out, such as the diff and revision
options `git log` takes. Where both name an option, `-h` sets its value kind,
unless `-h` shows no value and the manual page shows one.

Each option comes out with its value kind (the engine docstring in
safe_compounds/engine.py defines them) and no role. The skeleton approves
nothing until roles are assigned: an option that runs a program, loads code,
writes a file, makes a repo, deletes, forces, or sets config needs its role
before the spec ships, and a form that should keep prompting comes out of the
list or takes the `prompts` role with its `why`. Give `--merge <spec>` an
existing spec and the skeleton keeps every entry already in it, roles and
`why` included, adding only what's new.
"""
import argparse
import html
import json
import os
import re
import subprocess
import sys

_HELP_LINE = re.compile(r'^\s{1,8}(-\S.*?)(?:\s{2,}|$)')
_NAME = re.compile(r'(--?(?:\[no-\])?[A-Za-z0-9][\w-]*|-<n(?:umber)?>)')
_DT = re.compile(r'<dt class="hdlist1">(.*?)</dt>', re.S)
_TAG = re.compile(r'<[^>]+>')


def _value_kind(rest):
    """The value kind an option's text after its name gives: `[=<x>]` and
    `[<x>]` are optional, and so is a value written against a short option
    (`-U<n>`), which a hand-written manual uses for both kinds; reading it as
    optional never takes the next word as its value. `=<x>`, ` <x>`,
    ` (a|b)` and ` [<prefix>]x` are required."""
    rest = rest.rstrip()
    if not rest:
        return 'none'
    if rest[0] in '[<':
        return 'optional'
    if rest[0] == '=' or re.match(r'\s+[<(]|\s+\[[^\]]*\]\S', rest):
        return 'required'
    return 'none'


def _expand(name):
    """`--[no-]x` stands for `--x` and `--no-x`."""
    if '[no-]' in name:
        return [name.replace('[no-]', ''), name.replace('[no-]', 'no-')]
    return [name]


def parse_option_text(text):
    """(names, value kind) for one option spelling such as `-o, --[no-]output
    <file>` or `--decorate[=<x>]`, or None when the text names no option."""
    names, rest = [], text
    for part in text.split(', '):
        match = _NAME.match(part.strip())
        if not match:
            break
        names.append(match.group(1))
        rest = part.strip()[match.end():]
    if not names:
        return None
    names = ['-<number>' if n in ('-<n>', '-<number>', '-NUM') else n for n in names]
    if '-<number>' in names:
        return ['-<number>'], 'none'
    return names, _value_kind(rest)


def _entries(spellings):
    """{"-o --output": {"value": kind}} from [(names, kind)], with each
    `--[no-]x` negation folded into the option's key when the option takes no
    value, and given its own key when it does."""
    entries = {}
    seen = set()
    for names, kind in spellings:
        positive, negative = [], []
        for name in names:
            forms = _expand(name)
            positive.append(forms[0])
            negative += forms[1:]
        positive = [n for n in positive if n not in seen]
        negative = [n for n in negative if n not in seen]
        if kind == 'none':
            positive += negative
            negative = []
        if positive:
            entries[' '.join(positive)] = {'value': kind}
        if negative:
            entries[' '.join(negative)] = {'value': 'none'}
        seen.update(positive + negative)
    return entries


def _run_help(argv):
    try:
        result = subprocess.run(argv + ['-h'], capture_output=True, text=True, timeout=20,
                                stdin=subprocess.DEVNULL, encoding='utf-8', errors='replace')
    except (OSError, subprocess.SubprocessError):
        return ''
    return result.stdout + result.stderr


def help_spellings(text):
    spellings = []
    for line in text.splitlines():
        match = _HELP_LINE.match(line)
        if match:
            parsed = parse_option_text(match.group(1))
            if parsed:
                spellings.append(parsed)
    return spellings


def doc_spellings(path):
    """Option spellings from an HTML manual page's definition lists."""
    if not path or not os.path.exists(path):
        return []
    with open(path, encoding='utf-8', errors='replace') as f:
        page = f.read()
    spellings = {}
    for raw in _DT.findall(page):
        text = html.unescape(_TAG.sub('', raw)).strip()
        if not text.startswith('-') or text in ('-', '--'):
            continue
        parsed = parse_option_text(text)
        if not parsed:
            continue
        names, kind = parsed
        for name in names:
            before = spellings.get(name)
            if before and before != kind:
                kind = 'optional' if 'none' in (before, kind) else 'required'
            spellings[name] = kind
    return [([name], kind) for name, kind in spellings.items()]


def _skip_group(text, i):
    """The index just past the bracket group that opens at `i`."""
    depth = 0
    for j in range(i, len(text)):
        if text[j] in '[(':
            depth += 1
        elif text[j] in '])':
            depth -= 1
            if depth == 0:
                return j + 1
    return len(text)


def _leading_words(text):
    """The subcommand words a usage line names first: past option groups
    (`[-v | --verbose]`), into a group that opens with a word (`[push`,
    `(init | list)`), each alternative of that group."""
    i = 0
    while i < len(text):
        char = text[i]
        if char.isspace():
            i += 1
        elif char in '[(' and text[i + 1:].lstrip()[:1] in ('-', '<', '['):
            i = _skip_group(text, i)
        elif char in '[(':
            end = _skip_group(text, i)
            words = []
            for part in text[i + 1:end - 1].split('|'):
                match = re.match(r'\s*([a-z][a-z-]+)(?=[\s\])]|$)', part)
                if match:
                    words.append(match.group(1))
            return words
        else:
            match = re.match(r'([a-z][a-z-]+)(?=\s|$)', text[i:])
            return [match.group(1)] if match else []
    return []


def nested_subcommands(text, words):
    """Nested subcommand names the usage lines give after `words`."""
    prefix = ' '.join(words) + ' '
    found = []
    for line in text.splitlines():
        if ('usage:' in line or line.strip().startswith('or:')) and prefix in line:
            for name in _leading_words(line.split(prefix, 1)[1]):
                if name not in found and name != 'options':
                    found.append(name)
    return found


def positionals(text, words):
    """Positional names from the first usage line for `words`."""
    for line in text.splitlines():
        if ' '.join(words) in line and ('usage:' in line or line.strip().startswith('or:')):
            rest = line.split(' '.join(words), 1)[1]
            names = []
            for match in re.finditer(r'<([\w-]+)>(\.\.\.)?', rest):
                before = rest[:match.start()].rstrip(' =').split()
                if before and before[-1].lstrip('[(|').startswith('-') and not before[-1].endswith(('-', ']')):
                    continue
                entry = {'name': match.group(1)}
                if match.group(2):
                    entry['repeat'] = True
                if entry['name'] not in [n['name'] for n in names] and 'option' not in entry['name']:
                    names.append(entry)
            return names
    return []


def skeleton(program, words, doc, sets):
    """One subcommand's entry. A subcommand with nested ones puts its own
    options in `sets` under its name, and it and each nested one take that
    set, since its manual page covers every nested subcommand (`git stash
    show -p`)."""
    text = _run_help([program, *words])
    page = doc.format(program=program, sub=words[0]) if doc and len(words) == 1 else None
    entry = {}
    from_doc = doc_spellings(page)
    doc_kinds = {n: kind for names, kind in from_doc for n in _expand(names[0])}
    from_help = [(names, next((doc_kinds[n] for name in names for n in _expand(name) if n in doc_kinds
                               and kind == 'none'), kind)) for names, kind in help_spellings(text)]
    options = _entries(from_help + from_doc)
    named = positionals(text, [program, *words])
    nested = nested_subcommands(text, [program, *words]) if len(words) == 1 else []
    if nested:
        name = ' '.join(words)
        sets[name] = options
        entry['option_sets'] = [name]
        entry['subcommands'] = {}
        for sub in nested:
            nested_entry = skeleton(program, [*words, sub], None, sets)
            nested_entry['option_sets'] = [name]
            entry['subcommands'][sub] = nested_entry
        return entry
    if options:
        entry['options'] = options
    if named:
        entry['positionals'] = named
    return entry


def _entries_with_options(spec):
    for name, entry in spec['subcommands'].items():
        yield name, entry
        for nested, nested_entry in entry.get('subcommands', {}).items():
            yield f'{name} {nested}', nested_entry


def factor(spec, smallest=8):
    """Move each group of at least `smallest` options that the same two or
    more subcommands share, value kinds and all, into `option_sets`, named
    after the subcommand with the fewest options among them, so a role given
    there holds for every subcommand that takes the option."""
    owners = {}
    for path, entry in _entries_with_options(spec):
        for key, value in entry.get('options', {}).items():
            owners.setdefault((key, json.dumps(value, sort_keys=True)), []).append(path)
    groups = {}
    for item, paths in owners.items():
        if len(paths) > 1:
            groups.setdefault(tuple(paths), []).append(item)
    entries = dict(_entries_with_options(spec))
    sets = spec.setdefault('option_sets', {})
    for paths, items in sorted(groups.items(), key=lambda g: -len(g[1])):
        if len(items) < smallest:
            continue
        name = min(paths, key=lambda p: (len(entries[p].get('options', {})), p))
        while name in sets:
            name += "'"
        sets[name] = {key: json.loads(value) for key, value in items}
        for path in paths:
            for key, _ in items:
                del entries[path]['options'][key]
            entries[path].setdefault('option_sets', []).append(name)
    for entry in entries.values():
        if 'options' in entry and not entry['options']:
            del entry['options']
    return spec


def dump(value, indent=0):
    """JSON with each option, positional and short list on one line, so a
    change to one option is a one-line diff."""
    pad = ' ' * indent
    if isinstance(value, dict) and value and any(isinstance(v, (dict, list)) and v for v in value.values()):
        if all(isinstance(v, dict) and not any(isinstance(x, (dict, list)) for x in v.values())
               for v in value.values()) or indent > 40:
            lines = [f'{pad} {json.dumps(k)}: {json.dumps(v)}' for k, v in value.items()]
        else:
            lines = [f'{pad} {json.dumps(k)}: {dump(v, indent + 1).lstrip()}' for k, v in value.items()]
        return pad + '{\n' + ',\n'.join(lines) + '\n' + pad + '}'
    if isinstance(value, list) and value and all(isinstance(v, dict) for v in value):
        return pad + '[\n' + ',\n'.join(f'{pad} {json.dumps(v)}' for v in value) + '\n' + pad + ']'
    return pad + json.dumps(value)


def merge(old, new):
    """`new` with every entry `old` already has kept as `old` has it."""
    if not isinstance(old, dict) or not isinstance(new, dict):
        return old
    out = dict(new)
    for key, value in old.items():
        out[key] = merge(value, new[key]) if key in new else value
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('program')
    parser.add_argument('subcommands', nargs='*')
    parser.add_argument('--doc', help='HTML manual page path, with {program} and {sub}')
    parser.add_argument('--merge', help='an existing spec whose entries are kept')
    parser.add_argument('--out', help='write here instead of stdout')
    args = parser.parse_args(argv)
    spec = {'program': args.program, 'fallback': 'prompt'}
    if args.doc:
        global_page = args.doc.replace('-{sub}', '').format(program=args.program, sub='')
        spec['global_options'] = _entries(doc_spellings(global_page))
    spec['option_sets'] = {}
    spec['subcommands'] = {sub: skeleton(args.program, [sub], args.doc, spec['option_sets'])
                           for sub in args.subcommands}
    factor(spec)
    if args.merge:
        with open(args.merge, encoding='utf-8') as f:
            spec = merge(json.load(f), spec)
    text = dump(spec)
    if args.out:
        with open(args.out, 'w', encoding='utf-8') as f:
            f.write(text + '\n')
    else:
        sys.stdout.write(text + '\n')


if __name__ == '__main__':
    main()
