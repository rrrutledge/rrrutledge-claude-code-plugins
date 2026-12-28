"""Names what a `taskkill /PID` would stop, for the permission prompt, since a
bare PID tells the person approving it nothing.

Each PID gets its program name, how long it has run, whether it is proven to be
this session's own, the title of the Claude session behind it, its command, and
with `/T` the processes under it. Anything that can't be read is left out or
said to be unreadable. The caller has already declined to approve the call;
the README's "Three decisions" says what decision the hook sends with this text.
Secret-looking values are masked by pattern, so an unusual spelling can slip by.

The session behind a process is the one named by CLAUDE_CODE_SESSION_ID in its
environment, which Claude Code gives every shell and which a child keeps after
its parent exits. Reading another process's environment takes psutil; without it
only a session's own claude.exe is named.
"""
import ctypes
import glob
import json
import os
import re
import shlex
import time
from ctypes import wintypes

try:
    import psutil
except ImportError:
    psutil = None

from . import procs

COMMAND_WIDTH = 160
MAX_CHILDREN = 6
# Win32 FILETIME counts 100ns ticks from 1601; this is 1970 on that scale, in seconds.
FILETIME_EPOCH_SECONDS = 11644473600
PROCESS_COMMAND_LINE_INFORMATION = 60

_VALUE = r'(?:"[^"]*"|\'[^\']*\'|[^\s"\']+)'
SECRET_PATTERNS = tuple(re.compile(pattern, re.IGNORECASE) for pattern in (
    # An authorization header, its scheme kept.
    r'(authorization["\']?\s*[:=]\s*["\']?(?:[a-z]+\s+)?)[^\s"\']+',
    r'(\bbearer\s+)[^\s"\']+',
    # A named value: flag, variable, or JSON key.
    r'(\bcookie\s*:\s*)[^"\']+',
    r'([?&](?:sig|signature|key|code|auth)=)[^&\s"\']+',
    r'((?:token|secret|password|passwd|pwd(?![\w-])|api[-_]?key|(?:--|_)pat(?![\w-]))[\w-]*["\']?(?:\s*[=:]\s*|\s+))' + _VALUE,
    # user:password after -u/--user, and inside a URL.
    r'((?<!\S)(?:-u|--user)[\s=]*["\'][^"\':]*:)[^"\']+',
    r'((?<!\S)(?:-u|--user)[\s=]*[^\s:"\'\\/]{2,}:)[^\s"\']+',
    r'(://)[^/\s"\']+(?=@)',
))


def _command_line(pid):
    """Return `pid`'s command line, or None when it can't be read."""
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(procs.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        class UnicodeString(ctypes.Structure):
            _fields_ = [('Length', wintypes.USHORT), ('MaximumLength', wintypes.USHORT),
                        ('Buffer', ctypes.c_void_p)]
        buffer = ctypes.create_string_buffer(0x11000)
        returned = wintypes.ULONG()
        status = ctypes.windll.ntdll.NtQueryInformationProcess(
            handle, PROCESS_COMMAND_LINE_INFORMATION, buffer, len(buffer), ctypes.byref(returned))
        if status != 0:
            return None
        text = UnicodeString.from_buffer(buffer)
        return ctypes.wstring_at(text.Buffer, text.Length // 2)
    finally:
        kernel32.CloseHandle(handle)


def _one_line(text):
    """`text` fit for one prompt line: control characters become spaces and a
    long tail is cut."""
    text = ' '.join(''.join(c if c.isprintable() else ' ' for c in text).split())
    return text if len(text) <= COMMAND_WIDTH else text[:COMMAND_WIDTH - 3] + '...'


def readable_command(command_line):
    """Shorten a command line to what a person needs: a Claude Code shell's
    boilerplate gives way to the command it runs, and secret-looking values are
    masked."""
    text = command_line
    if '$__claude_line' in text:
        return "Claude Code Bash tool shell (it reads its command from a pipe, so the command isn't visible)"
    if 'shell-snapshots' in text:
        try:
            script = ' '.join(shlex.split(text.split(' -c ', 1)[1]))
            inner = shlex.split(script)
            text = 'Claude Code shell running: ' + inner[inner.index('eval') + 1]
        except (ValueError, IndexError):
            pass
    # An escaped quote would otherwise hide a value from the patterns.
    text = text.replace('\\"', '"')
    for pattern in SECRET_PATTERNS:
        text = pattern.sub(r'\1***', text)
    return _one_line(text)


def _claude_dir():
    return os.environ.get('CLAUDE_CONFIG_DIR') or os.path.expanduser('~/.claude')


def _running_sessions(snap):
    """{claude.exe PID: the record Claude Code keeps for that running session}."""
    sessions = {}
    for path in glob.glob(os.path.join(glob.escape(_claude_dir()), 'sessions', '*.json')):
        try:
            with open(path, encoding='utf-8') as handle:
                info = json.load(handle)
            if snap.get(info['pid'], (0, ''))[1] == procs.CLAUDE_PROCESS_NAME:
                sessions[info['pid']] = info
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return sessions


def _session_id_of(pid):
    if psutil is None:
        return None
    try:
        return psutil.Process(pid).environ().get('CLAUDE_CODE_SESSION_ID')
    except (psutil.Error, OSError):
        return None


def _transcript_title(session_id):
    """The title in a session's transcript, or None."""
    if not re.fullmatch(r'[0-9a-fA-F-]+', session_id):
        return None
    titles = {}
    pattern = os.path.join(glob.escape(_claude_dir()), 'projects', '*', f'{session_id}.jsonl')
    for path in glob.glob(pattern):
        try:
            with open(path, encoding='utf-8', errors='replace') as handle:
                for line in handle:
                    if line.startswith(('{"type":"custom-title"', '{"type":"ai-title"')):
                        try:
                            record = json.loads(line)
                        except ValueError:
                            continue
                        titles.update({k: record[k] for k in ('customTitle', 'aiTitle') if record.get(k)})
        except OSError:
            continue
    return titles.get('customTitle') or titles.get('aiTitle')


def _session_line(pid, sessions):
    """What `pid` has to do with a Claude session, or None for nothing known."""
    if pid in sessions:
        info = sessions[pid]
        title = _one_line(info.get('name') or _transcript_title(str(info.get('sessionId'))) or 'untitled')
        return f'IS the Claude session "{title}" - killing it ends that session'
    session_id = _session_id_of(pid)
    if not session_id:
        return None
    running = next((s for s in sessions.values() if s.get('sessionId') == session_id), None)
    title = (running or {}).get('name') or _transcript_title(session_id)
    state = 'still running' if running else 'no longer running'
    named = f'"{_one_line(title)}"' if title else f'{_one_line(session_id)[:8]} (untitled)'
    return f'Started by the session {named}, {state}'


def _age(created, now):
    if created is None:
        return 'unknown age'
    seconds = max(0, now - (created / 10_000_000 - FILETIME_EPOCH_SECONDS))
    if seconds < 90:
        return f'running {seconds:.0f} sec'
    if seconds < 5400:
        return f'running {seconds / 60:.0f} min'
    return f'running {seconds / 3600:.1f} hours'


def _descendants(pid, snap):
    """PIDs under `pid`, skipping a child older than its parent (a reused PID)."""
    found = [pid]
    for parent in found:
        parent_time = procs._process_creation_time(parent)
        for child, (ppid, _name) in snap.items():
            if ppid != parent or child in found:
                continue
            child_time = procs._process_creation_time(child)
            if parent_time is None or child_time is None or child_time >= parent_time:
                found.append(child)
    return found[1:]


def describe(targets):
    """The prompt text for killing `targets`, {PID: whether its descendants go too}."""
    snap = procs._snapshot()
    if not snap:
        return None
    now = time.time()
    host_pid = procs.self_tab_host_pid()
    sessions = _running_sessions(snap)
    lines = ['What this taskkill would stop:']
    for pid, tree in targets.items():
        if pid not in snap:
            lines.append(f'PID {pid}: already exited')
            continue
        gap = None if pid == host_pid else procs.ownership_gap(pid)
        owner = "this session's own" if gap is None else f"NOT proven to be this session's own ({gap})"
        lines.append(f'PID {pid}: {snap[pid][1]}, {_age(procs._process_creation_time(pid), now)} - {owner}')
        session = _session_line(pid, sessions)
        if session:
            lines.append(f'  {session}')
        command = _command_line(pid)
        lines.append(f'  Command: {readable_command(command) if command else "could not be read"}')
        children = _descendants(pid, snap) if tree else []
        if children:
            lines.append(f'  Also stops {len(children)} child process(es):')
            # Every session is named, however far down the tree it sits.
            ordered = sorted(children, key=lambda child: child not in sessions)
            shown = ordered[:max(MAX_CHILDREN, sum(child in sessions for child in children))]
            for child in shown:
                command = _command_line(child)
                detail = _session_line(child, sessions) if child in sessions else (
                    readable_command(command) if command else None)
                lines.append(f'    {child} {snap[child][1]}' + (f': {detail}' if detail else ''))
            if len(children) > len(shown):
                lines.append(f'    and {len(children) - len(shown)} more')
    return '\n'.join(lines)
