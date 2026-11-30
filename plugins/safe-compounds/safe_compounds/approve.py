"""Bash segment approval: decide whether one command segment uses only trusted
operations. The orchestrator (hook.py) approves a command when every segment
passes this check."""
from . import commands
from .cloud import check_wrapped_cloud_tool, cloud_tool_name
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
        inner = first_word(rest)
        if cloud_tool_name(inner) or check_wrapped_cloud_tool(inner, rest) is not None:
            return is_segment_trusted(rest, trusted)
        return inner in trusted
    return False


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

    # Ahead of every name-trust path below, so a learned or configured name and a
    # `.cmd` launcher are both judged by the tool's subcommand rules.
    cloud_tool = cloud_tool_name(word)
    if cloud_tool:
        if not commands.check_subcommand_tool(cloud_tool, seg):
            return False
        # A batch file named by path must also pass the batch file check, since
        # any file can borrow a tool's name.
        path = shell_tokenize(seg)[0]
        if path.lower().endswith(('.cmd', '.bat')) and ('/' in path or '\\' in path):
            return commands.is_cmd_file_safe(path, trusted)
        return True
    wrapped = check_wrapped_cloud_tool(word, seg)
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
    if word in commands.SUBCOMMAND_TOOLS:
        return commands.check_subcommand_tool(word, seg)
    if word in commands.CWD_FILE_COMMAND_CONFIG:
        return commands.check_cwd_file_command(seg, word)
    if word == 'start':
        return commands.is_start_safe(seg)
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
    if word.lower().endswith('.cmd'):
        tokens = shell_tokenize(seg)
        filepath = tokens[0] if tokens else seg.strip()
        return commands.is_cmd_file_safe(filepath, trusted)

    if check_shell_keyword(word, seg, trusted):
        return True
    if word in trusted:
        return True
    return commands.is_unknown_command_safe(word, seg)
