"""Bash segment approval: decide whether one command segment uses only trusted
operations. The orchestrator (hook.py) approves a command when every segment
passes this check."""
import os
import re
import shlex

from . import commands
from .cloud import check_wrapped_cloud_tool, cloud_tool_name
from .scripts import check_direct_script_segment, check_node_segment, check_python_segment
from .shell import first_word, shell_tokenize

SHELL_BODY_KEYWORDS = {'do', 'then', 'else', 'elif', 'if', 'while', 'until'}
SHELL_STRUCTURE_ONLY = {'for', 'done', 'fi', 'esac', 'case', 'select', 'in'}


def check_shell_keyword(word, seg, trusted):
    """Handle shell structure keywords (if/then/for/...). Returns True when the
    keyword is structural or introduces a trusted command; False otherwise. The
    keyword itself is never judged as a command name, so it can't be learned."""
    if word in SHELL_STRUCTURE_ONLY:
        return True
    rest = seg.lstrip()
    if rest.startswith(word):
        rest = rest[len(word):]
        if not rest or rest[0] in (' ', '\t'):
            rest = rest.strip()
    if not rest:
        return True
    return is_segment_trusted(rest, trusted)


# Commands that run another command named in their own arguments. Each maps to
# (its flags, its options that take a value), spelled exactly (a short one may
# carry its value attached, as in -n1), so the parser
# can step over them to reach the command it launches; that inner command is
# then judged as its own segment. Any other option prompts, since it may
# change which word is the command.
# env's -C prompts too: it moves the working directory every path check
# resolves against.
WRAPPERS = {
    'env': ({'-i', '--ignore-environment', '-0', '--null'}, {'-u', '--unset'}),
    'exec': ({'-c', '-l'}, {'-a'}),
    'command': ({'-p'}, set()),
    'time': ({'-p'}, set()),
    'nohup': (set(), set()),
    'timeout': ({'--preserve-status', '--foreground', '-v', '--verbose'},
                {'-s', '--signal', '-k', '--kill-after'}),
    'xargs': ({'-0', '--null', '-r', '--no-run-if-empty', '-t', '--verbose', '-x', '--exit'},
              {'-a', '--arg-file', '-d', '--delimiter', '-E', '-I', '-L', '-n', '--max-args',
               '-P', '--max-procs', '-s', '--max-chars'}),
}

def is_wrapped_command_trusted(word, seg, trusted):
    """Judge the command a wrapper launches. A wrapper with no command left to
    run (`env` printing the environment, `command -v` looking a name up) is
    trusted.

    The inner command is passed on as its original text, so checks that read
    quoting and globs see what the shell sees. That needs the wrapper's own
    words to be plain, so a quoted or expanded one prompts."""
    from .enforce import enforce_bash
    flags, valued = WRAPPERS[word]
    words = seg.split()
    replace = None
    i = 0
    while re.match(r'^(\w+=|\d*[<>])', words[i]):
        i += 1
    i += 1
    while i < len(words):
        w = words[i]
        if word == 'command' and w in ('-v', '-V'):
            return True
        if w == '--':
            i += 1
            break
        if w.startswith('-') and w != '-':
            if w in flags:
                i += 1
            elif w in valued:
                if w == '-I' and i + 1 < len(words):
                    replace = words[i + 1]
                i += 2
            elif w.startswith('--') and w.split('=', 1)[0] in valued:
                i += 1
            elif not w.startswith('--') and w[:2] in valued:
                if w[:2] == '-I':
                    replace = w[2:]
                i += 1
            else:
                return False
            continue
        if word == 'env' and re.match(r'^\w+=', w):
            if w.startswith('PATH='):
                return False
            i += 1
            continue
        break
    if word == 'timeout':
        if i < len(words) and not re.fullmatch(r'\d+(\.\d+)?[smhd]?', words[i]):
            return False
        i += 1
    # Braces expand only around a comma or .., so {} itself stays plain.
    if any(re.search(r'["\'\\$`*?\[]|\{[^}]*(,|\.\.)', w) for w in words[:i]):
        return False
    if i >= len(words):
        return True
    # xargs -I puts each input line wherever the replace string appears, so
    # in the command word it lets input choose the program.
    if replace and replace in words[i]:
        return False
    inner_seg = re.sub(r'^\s*(?:\S+\s+){%d}' % i, '', seg)
    if word == 'xargs':
        return is_name_trusted_inner(inner_seg, trusted)
    return not enforce_bash(inner_seg) and is_segment_trusted(inner_seg, trusted)


def is_name_trusted_inner(seg, trusted):
    """Judge a command xargs or find -exec runs. Both add arguments the hook
    can't see, and a command judged by its arguments could be judged on the
    wrong ones, so it must pass the usual checks with no argument rule
    covering it: its name alone decides."""
    from .enforce import enforce_bash
    return (command_rule_verdict(first_word(seg), seg, trusted) is None
            and not enforce_bash(seg) and is_segment_trusted(seg, trusted))


def is_find_trusted(seg, trusted):
    """find reads, unless an action deletes, writes a file, or runs a command.
    The command an -exec runs is judged like one under xargs; find passes its
    words straight to it, with no shell in between."""
    tokens = shell_tokenize(seg)[1:]
    i = 0
    while i < len(tokens):
        if re.fullmatch(r'-(delete|fprint0?|fprintf|fls)', tokens[i]):
            return False
        if tokens[i] in ('-exec', '-execdir', '-ok', '-okdir'):
            end = next((j for j in range(i + 1, len(tokens)) if tokens[j] in (';', '+')), len(tokens))
            if end == i + 1 or '{}' in tokens[i + 1]:
                return False
            inner = ' '.join(shlex.quote(t) for t in tokens[i + 1:end])
            if not is_name_trusted_inner(inner, trusted):
                return False
            i = end
        i += 1
    return True


def is_segment_trusted(seg, trusted):
    """True if a single command segment uses only trusted operations."""
    seg = seg.strip()
    if not seg or seg.startswith('#'):
        return True

    if not commands.is_output_redirection_safe(seg):
        return False

    # Strip stream-merge/discard redirect clauses (2>&1, >&2, 2>/dev/null, ...)
    # before any per-command checker runs. Several checkers (is_start_safe,
    # check_cwd_file_command, ...) do positional argument analysis on the
    # tokenized segment, and a trailing redirect clause left in place reads as
    # a real argument (e.g. "start file.html 2>&1" picks "2>&1" as the launch
    # target instead of "file.html"). Doing this once here, rather than in
    # each checker, fixes every current and future positional checker at once.
    seg = commands.strip_safe_redirections(seg)

    word = first_word(seg)
    if runs_file_claude_could_write(seg, word):
        return False
    verdict = command_rule_verdict(word, seg, trusted)
    if verdict is not None:
        return verdict
    if word in SHELL_STRUCTURE_ONLY or word in SHELL_BODY_KEYWORDS:
        return check_shell_keyword(word, seg, trusted)
    if word in trusted:
        return True
    return commands.is_unknown_command_safe(word, seg)


def claude_could_write(path):
    """True for a place the hook lets Claude create files: the same places
    cp/mv and the Write tool may write to."""
    return commands._dest_allowed(path) or commands.is_path_within_trusted_destination(path)


def runs_file_claude_could_write(seg, word):
    """A command is trusted by its name, which only holds when the name finds
    the real program. Setting PATH (as a prefix, or with export), or a command
    path somewhere Claude can write, can point that name at a file Claude
    wrote; a script there is the exception, since its own rule reads it."""
    tokens = shell_tokenize(seg)
    if any(re.match(r'PATH\+?=', t) for t in tokens):
        return True
    path = next((t for t in tokens if not re.match(r'^(\w+=|\d*[<>])', t)), '')
    if '/' not in path and '\\' not in path:
        return False
    if word.lower().endswith(('.py', '.js', '.mjs', '.ts')):
        return False
    return claude_could_write(path)


def command_rule_verdict(word, seg, trusted):
    """The verdict of the rule that judges this command by its arguments, or
    None when no such rule covers it and its name alone decides. Windows finds
    a program whatever its case, so the name is matched in any case."""
    word = word.lower()
    if word.endswith(('.cmd', '.bat')):
        # A batch file can hide what it runs behind & chains, %-expansion and
        # call, so it always goes to a manual prompt. A scratch one Claude
        # wrote is blocked earlier with a rewrite-in-Python message.
        return False

    # Ahead of every name-trust path below, so a learned or configured name is
    # judged by the tool's subcommand rules, behind a shell keyword too.
    if word in SHELL_BODY_KEYWORDS:
        body = seg[len(word):].strip()
        if cloud_tool_name(first_word(body)) or check_wrapped_cloud_tool(body) is not None:
            return is_segment_trusted(body, trusted)
    cloud_tool = cloud_tool_name(word)
    if cloud_tool:
        return commands.check_subcommand_tool(cloud_tool, seg)
    wrapped = check_wrapped_cloud_tool(seg)
    if wrapped is not None:
        return wrapped

    if word == 'curl':
        return commands.is_curl_safe(seg)
    if word == 'node':
        return check_node_segment(seg)
    if word in ('python', 'python3'):
        return check_python_segment(seg, word)
    if word.endswith('.py'):
        return check_direct_script_segment(seg, 'python')
    if word.endswith(('.js', '.mjs', '.ts')):
        return check_direct_script_segment(seg, 'javascript')
    if word == 'sed':
        return commands.is_sed_command_safe(seg)
    if word in ('awk', 'gawk', 'mawk', 'nawk'):
        return commands.is_awk_safe(seg)
    if word == 'claude':
        return commands.is_claude_safe(seg)
    if word == 'find':
        return is_find_trusted(seg, trusted)
    if word in ('source', '.'):
        # Runs a file's lines in this shell, so it is approved only for a real
        # file Claude could not have written (a pipe or /dev/stdin prompts).
        args = shell_tokenize(seg)[1:]
        return (bool(args) and os.path.isfile(args[0]) and not args[0].startswith(('/dev/', '/proc/'))
                and not claude_could_write(args[0]))
    if word in commands.SUBCOMMAND_TOOLS:
        return commands.check_subcommand_tool(word, seg)
    if word in commands.CWD_FILE_COMMAND_CONFIG:
        return commands.check_cwd_file_command(seg, word)
    if word in WRAPPERS:
        return is_wrapped_command_trusted(word, seg, trusted)
    if word == 'start':
        return commands.is_start_safe(seg)
    if word == 'explorer':
        return commands.is_explorer_safe(seg)
    if word.removesuffix('.exe') in ('powershell', 'pwsh'):
        return commands.is_powershell_safe(seg)
    if word == 'taskkill':
        return commands.is_taskkill_safe(seg)
    if word in commands.HEADLESS_BROWSER_NAMES:
        return commands.is_headless_browser_safe(seg)
    if word == 'wt':
        # Windows Terminal runs whatever command line follows it in a new tab,
        # and nothing here validates that inner command's arguments, so it
        # always goes to a manual prompt. Claude sessions launch in the
        # background through session-mgr's spawn-session.py, not in a tab.
        return False
    return None
