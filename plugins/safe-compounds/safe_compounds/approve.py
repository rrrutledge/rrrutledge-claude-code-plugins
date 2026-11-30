"""Bash segment approval: decide whether one command segment uses only trusted
operations. The orchestrator (hook.py) approves a command when every segment
passes this check."""
from . import archives, commands
from .scripts import check_direct_script_segment, check_node_segment, check_python_segment
from .shell import first_word, shell_tokenize

SHELL_BODY_KEYWORDS = {'do', 'then', 'else', 'elif', 'if', 'while', 'until'}
SHELL_STRUCTURE_ONLY = {'for', 'done', 'fi', 'esac', 'case', 'select', 'in'}


def check_shell_keyword(word, seg, trusted):
    """Judge a segment led by a shell keyword (if/then/for/...). Structure alone
    passes, and a body keyword passes when the command after it would pass on its
    own."""
    if word in SHELL_STRUCTURE_ONLY:
        return True
    return is_segment_trusted(seg.lstrip().removeprefix(word).strip(), trusted)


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
    if archives.tool_name(word):
        return archives.is_archive_command_safe(seg)
    if word == 'export' and archives.sets_option_variable(seg):
        return False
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
    if word.lower().endswith(('.cmd', '.bat')):
        # A batch file can hide what it runs behind & chains, %-expansion and
        # call, so it always goes to a manual prompt. A scratch one Claude
        # wrote is blocked earlier with a rewrite-in-Python message.
        return False

    # A keyword's verdict is final, so a rejected body never reaches the name
    # checks below, where the keyword itself could be approved as a command.
    if word in SHELL_STRUCTURE_ONLY | SHELL_BODY_KEYWORDS:
        return check_shell_keyword(word, seg, trusted)
    if word in trusted:
        return True
    return commands.is_unknown_command_safe(word, seg)
