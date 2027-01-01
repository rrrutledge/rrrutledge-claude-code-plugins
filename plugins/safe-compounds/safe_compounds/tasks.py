"""`schtasks /run /tn <name>`: approved when the task runs only scripts the hook
runs unread.

What a task runs is read from its registration at each call, so there is no
list of task names to keep up. The call is approved when the task runs as its
user at normal privilege and every action is a program that
scripts.is_unread_python_run passes. Any other task, and one that can't be
read, prompts.

The registration sits on the computer that runs the task, so this check fails
for a command judged for another computer, and ssh_hosts.py asks that computer.
A command
that also creates a task, or changes what one runs or who as, is refused too,
since the registration read now is not the one that would run.
"""
import os
import re
import subprocess
import xml.etree.ElementTree as ET

from .log import log_debug
from .paths import on_another_computer
from .scripts import is_unread_python_run
from .shell import bash_words, split_segments, strip_redirections

_NAMESPACE = {'t': 'http://schemas.microsoft.com/windows/2004/02/mit/task'}
# A schtasks switch that creates a task, or changes what it runs or who as.
_REGISTERING_SWITCH = re.compile(r'(?i)(//?|-)(create|tr|rl|ru)')
# The first word of an action's arguments, as Windows splits them.
_FIRST_ARGUMENT = re.compile(r'\s*(?:"([^"]*)"|([^\s"]+))(?=\s|$)')

# True when the command being judged may register or change a task.
_registers = False


def note_registrations(command):
    """Note whether `command`, as written, may register or change a task."""
    global _registers
    _registers = any(map(_may_register, split_segments(command)))


def _may_register(segment):
    """True when `segment` runs schtasks with a registering switch, read as the
    words bash hands over; a segment naming schtasks that can't be read counts."""
    words = bash_words((strip_redirections(segment) or '').strip())
    if words is None:
        return 'schtasks' in segment.lower()
    return any('schtasks' in word.lower() for word in words) and any(map(_REGISTERING_SWITCH.fullmatch, words))


def is_task_run_safe(args):
    """True when `args`, the words after `schtasks`, start one task that runs
    only scripts the hook runs unread. `/run` and `/tn <name>` are the only
    words accepted, so a call aimed at another machine (`/s`) prompts."""
    # Git Bash needs `//run` where another shell takes `/run`.
    switches = [re.sub(r'^//?', '/', arg).lower() for arg in args]
    if len(args) != 3 or '/run' not in switches or '/tn' not in switches[:2]:
        return False
    at = switches.index('/tn')
    if sorted((switches.index('/run'), at, at + 1)) != [0, 1, 2]:
        return False
    if _registers or on_another_computer() or os.name != 'nt':
        return False
    return _runs_only_unread_scripts(_query(args[at + 1]))


def _query(name):
    """The bytes `schtasks /query /xml` prints for the task, or None."""
    from .unknown_flags import _find  # late: unknown_flags imports program_forms, which imports this module
    schtasks = _find('schtasks')
    if not schtasks:
        return None
    try:
        result = subprocess.run([schtasks, '/query', '/xml', '/tn', name], capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as e:
        log_debug(f'schtasks: {name} could not be read: {type(e).__name__}')
        return None
    return result.stdout if result.returncode == 0 else None


def _runs_only_unread_scripts(output):
    """True when the task definition in `output` passes the module's test."""
    if not output:
        return False
    # The XML declares UTF-16, but schtasks writes console bytes into a pipe.
    text = output.decode('utf-16' if output.startswith(b'\xff\xfe') else 'utf-8', errors='replace')
    if '\ufffd' in text:
        return False
    try:
        task = ET.fromstring(re.sub(r'^\s*<\?xml.*?\?>', '', text).strip())
    except ET.ParseError:
        return False
    principals = task.findall('t:Principals/t:Principal', _NAMESPACE)
    if len(principals) != 1 or not _is_normal_user(principals[0]):
        return False
    actions = task.findall('t:Actions/*', _NAMESPACE)
    return bool(actions) and all(_is_unread_action(action) for action in actions)


def _is_normal_user(principal):
    def text(tag):
        return principal.findtext(f't:{tag}', None, _NAMESPACE)
    return (text('LogonType') == 'InteractiveToken' and text('GroupId') is None
            and text('RunLevel') in (None, 'LeastPrivilege'))


def _is_unread_action(action):
    if action.tag != f'{{{_NAMESPACE["t"]}}}Exec':
        return False
    program = (action.findtext('t:Command', '', _NAMESPACE)).strip().strip('"')
    first = _FIRST_ARGUMENT.match(action.findtext('t:Arguments', '', _NAMESPACE))
    return bool(first) and is_unread_python_run(program, first[1] or first[2])
