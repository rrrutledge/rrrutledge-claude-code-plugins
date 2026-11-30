"""Bash segment approval: decide whether one command segment uses only trusted
operations. The orchestrator (hook.py) approves a command when every segment
passes this check."""
import shlex

from . import commands
from .scripts import check_direct_script_segment, check_node_segment, check_python_segment
from .shell import first_word, shell_tokenize

SHELL_BODY_KEYWORDS = {'do', 'then', 'else', 'elif', 'if', 'while', 'until'}
SHELL_STRUCTURE_ONLY = {'for', 'done', 'fi', 'esac', 'case', 'select', 'in'}


def check_shell_keyword(word, seg, trusted):
    """Handle shell structure keywords (if/then/for/...). Returns True when the
    keyword is structural or introduces a trusted command; False otherwise."""
    if word in SHELL_STRUCTURE_ONLY:
        return True
    if word in SHELL_BODY_KEYWORDS:
        rest = seg.lstrip()
        if rest.startswith(word):
            rest = rest[len(word):]
            if not rest or rest[0] in (' ', '\t'):
                rest = rest.strip()
        if not rest:
            return True
        return first_word(rest) in trusted
    return False


# Commands that run another command named in their own arguments. Each maps to
# its options that take a value, so the parser can step over them to reach the
# command it launches; that inner command is then judged as its own segment.
WRAPPERS = {
    'env': {'-u', '--unset', '-C', '--chdir'},
    'exec': {'-a'},
    'command': set(),
    'time': set(),
    'nohup': set(),
    'timeout': {'-s', '--signal', '-k', '--kill-after'},
    'xargs': {'-a', '--arg-file', '-d', '--delimiter', '-E', '-I', '-L', '-n', '--max-args',
              '-P', '--max-procs', '-s', '--max-chars', '--process-slot-var'},
}

# Commands whose safety depends on their arguments. xargs appends arguments the
# hook never sees, so it trusts only an inner command trusted by name alone.
ARGUMENT_JUDGED = {'curl', 'node', 'python', 'python3', 'sed', 'start', 'explorer', 'powershell',
                   'taskkill', 'wt'}


def is_wrapped_command_trusted(word, seg, trusted):
    """Judge the command a wrapper launches instead of the wrapper. A wrapper
    with no command left to run (`env` printing the environment, `command -v`
    looking a name up) is trusted as before."""
    tokens = shell_tokenize(seg)
    i = 1
    while i < len(tokens):
        tok = tokens[i]
        if word == 'env' and (tok in ('-S', '--split-string') or tok.startswith(('-S', '--split-string='))):
            return False
        if word == 'command' and tok in ('-v', '-V'):
            return True
        if tok == '--':
            i += 1
            break
        if tok.startswith('-') and tok != '-':
            i += 2 if tok in WRAPPERS[word] else 1
            continue
        if word == 'env' and '=' in tok:
            i += 1
            continue
        break
    if word == 'timeout':
        i += 1
    inner = tokens[i:]
    if not inner:
        return True
    inner_seg = ' '.join(shlex.quote(t) for t in inner)
    if not is_segment_trusted(inner_seg, trusted):
        return False
    if word != 'xargs':
        return True
    inner_word = first_word(inner_seg)
    return (inner_word in trusted and inner_word not in ARGUMENT_JUDGED
            and inner_word not in WRAPPERS and inner_word not in commands.SUBCOMMAND_TOOLS
            and inner_word not in commands.CWD_FILE_COMMAND_CONFIG
            and inner_word.lower() not in commands.HEADLESS_BROWSER_NAMES)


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
    if word == 'powershell':
        return commands.is_powershell_safe(seg)
    if word.lower() == 'taskkill':
        return commands.is_taskkill_safe(seg)
    if word.lower() in commands.HEADLESS_BROWSER_NAMES:
        return commands.is_headless_browser_safe(seg)
    if word == 'wt':
        # Windows Terminal runs whatever command line follows it in a new tab,
        # and nothing here validates that inner command's arguments, so it
        # always goes to a manual prompt. Claude sessions launch in the
        # background through session-mgr's spawn-session.py, not in a tab.
        return False
    if word.lower().endswith(('.cmd', '.bat')):
        # A batch file can hide what it runs behind & chains, %-expansion and
        # call, so it always goes to a manual prompt. A scratch one Claude
        # wrote is blocked earlier with a rewrite-in-Python message.
        return False

    if check_shell_keyword(word, seg, trusted):
        return True
    if word in trusted:
        return True
    return commands.is_unknown_command_safe(word, seg)
