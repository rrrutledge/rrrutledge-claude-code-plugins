"""Bash segment approval: decide whether one command segment uses only trusted
operations. The orchestrator (hook.py) approves a command when every segment
passes this check."""
from . import commands
from .cloud import check_wrapped_cloud_tool, cloud_tool_name
from .scripts import check_direct_script_segment, check_node_segment, check_python_segment
from .shell import first_word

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

    if word.lower().endswith(('.cmd', '.bat')):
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
    if word in commands.SUBCOMMAND_TOOLS:
        return commands.check_subcommand_tool(word, seg)
    if word in commands.CWD_FILE_COMMAND_CONFIG:
        return commands.check_cwd_file_command(seg, word)
    if word == 'start':
        return commands.is_start_safe(seg)
    if word.lower().removesuffix('.exe') in ('powershell', 'pwsh'):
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

    if word in SHELL_STRUCTURE_ONLY or word in SHELL_BODY_KEYWORDS:
        return check_shell_keyword(word, seg, trusted)
    if word in trusted:
        return True
    return commands.is_unknown_command_safe(word, seg)
