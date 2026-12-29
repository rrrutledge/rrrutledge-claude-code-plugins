"""Reads the test files a `tofu test` or `terraform test` would load.

A `run` block applies by default, which creates real infrastructure, so a test
is approved only when every `run` block says `command = plan`: it then does what
`plan` does, which is already approved. Anything read with less than certainty
prompts: a JSON test file, an unreadable folder or file, an unterminated string
or comment, unbalanced braces.

The files are read before the command runs, so `test` is not approved beside a
segment that could change them first (`set_test_files_may_change`, set by
hook.py from `approve.leaves_test_files_alone`); `approve.find_test_beside_change_block`
covers the call that turns into a request for two calls.
"""
import os
import re

from .paths import on_another_computer

_HCL_SUFFIXES = ('.tftest.hcl', '.tofutest.hcl')
_JSON_SUFFIXES = ('.tftest.json', '.tofutest.json')

_TOKEN = re.compile(r'''
    (?P<comment>\#[^\n]*|//[^\n]*|/\*.*?\*/)
  | (?P<unclosed>/\*)
  | (?P<quote>")
  | <<-?(?P<heredoc>[\w-]+)\r?\n
  | (?P<word>[\w-]+)
  | (?P<space>[ \t\r]+)
  | (?P<mark>==|.|\n)
''', re.VERBOSE | re.DOTALL)
_STRING_PART = re.compile(r'(?P<end>")|(?P<newline>\n)|\\.|\$\$\{|%%\{|(?P<template>[$%]\{)|.', re.DOTALL)

# Set per hook run. True until `prepare_segments` in hook.py has seen the whole
# command, so a check reached any other way reads the files as changeable.
_may_change = True


def set_test_files_may_change(value):
    global _may_change
    _may_change = value


def test_files_may_change():
    return _may_change


def _read_code(text, pos, tokens):
    """Add the tokens from `pos` to `tokens`, up to the end of the text or a `}`
    that closes nothing opened here; return the position just past it, or None at
    the end of the text. A string is the one token `"`, whatever it holds."""
    depth = 0
    while pos < len(text):
        match = _TOKEN.match(text, pos)
        kind, token, pos = match.lastgroup, match.group(), match.end()
        if kind == 'unclosed':
            raise ValueError('unterminated comment')
        if kind == 'quote':
            pos = _skip_string(text, pos)
        elif kind == 'heredoc':
            pos = _skip_heredoc(text, pos, match.group('heredoc'))
        elif kind in ('comment', 'space'):
            continue
        elif token == '{':
            depth += 1
        elif token == '}':
            if not depth:
                return pos
            depth -= 1
        tokens.append(token if kind in ('word', 'mark') else '"')
    if depth:
        raise ValueError('unbalanced braces')
    return None


def _skip_string(text, pos):
    """The position just past the string that opened before `pos`."""
    while pos < len(text):
        match = _STRING_PART.match(text, pos)
        pos = match.end()
        if match.lastgroup == 'end':
            return pos
        if match.lastgroup == 'newline':
            break
        if match.lastgroup == 'template':
            pos = _read_code(text, pos, [])
            if pos is None:
                break
    raise ValueError('unterminated string')


def _skip_heredoc(text, pos, marker):
    """The position of the newline that ends the heredoc's closing line. A body
    holding `${` or `%{` is not read, since HCL looks for the closing line only
    outside an interpolation. A closing line padded with whitespace other than
    spaces, tabs or a carriage return is not read either, since HCL may close
    there."""
    end = re.compile(rf'^[^\S\n]*{re.escape(marker)}[^\S\n]*$', re.MULTILINE).search(text, pos)
    if not end or end.group().strip(' \t\r') != marker or re.search(r'[$%]\{', text[pos:end.start()]):
        raise ValueError('unread heredoc')
    return end.end()


def _every_run_plans(text):
    tokens = []
    if _read_code(text, 0, tokens) is not None:
        raise ValueError('unbalanced braces')
    depth, in_run, planned = 0, False, False
    for i, token in enumerate(tokens):
        if token == '{':
            depth += 1
        elif token == '}':
            depth -= 1
            if in_run and not depth:
                if not planned:
                    return False
                in_run = False
        elif token == 'run' and not depth:
            if tokens[i + 2:i + 3] != ['{']:
                return False
            in_run, planned = True, False
        elif (in_run and depth == 1 and tokens[i - 1] in ('{', '\n')
                and tokens[i:i + 3] == ['command', '=', 'plan']
                and tokens[i + 3] in ('\n', '}')):
            planned = True
    return True


def every_run_plans(folders):
    """True when nothing can have changed the files and every test file directly
    in `folders` is one whose `run` blocks all plan. A missing folder holds none."""
    if _may_change or on_another_computer():
        return False
    try:
        for folder in folders:
            if not os.path.exists(folder):
                continue
            for name in os.listdir(folder):
                if name.lower().endswith(_JSON_SUFFIXES):
                    return False
                if name.lower().endswith(_HCL_SUFFIXES):
                    with open(os.path.join(folder, name), encoding='utf-8') as file:
                        if not _every_run_plans(file.read()):
                            return False
    except (OSError, ValueError, RecursionError):
        return False
    return True
