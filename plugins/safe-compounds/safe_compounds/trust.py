"""The set of trusted command names.

Built from a hardcoded base (TRUSTED_COMMANDS + SHELL_BUILTINS), the user's
config, and the settings.json allow list. Tests pin the set exactly via
SAFE_COMPOUNDS_TRUSTED_JSON.

A name here approves the command whatever its arguments, unless a checker in
approve.py or evaluated.py or the program's rule runs first, so a program
belongs in TRUSTED_COMMANDS only when every form those let through is read-only
or surely reversible; any other program safe in only some forms gets a rule
instead, where the README's "Rule or code" section puts it. The AI never adds
names: its verdict on an unknown program covers one command (commands.is_unknown_command_safe).
"""
import json
import os
import re

from .shell import ASSIGNMENT_ONLY

SHELL_BUILTINS = {
    '[', '[[', 'basename', 'dirname', 'printf', 'read', 'true', 'false',
}

TRUSTED_COMMANDS = {
    'base32', 'base64', 'basename', 'bc',
    'cal', 'cat', 'cd', 'cksum', 'clip', 'cmp', 'column', 'comm', 'compgen', 'cut', 'cygpath',
    'df', 'diff', 'dir', 'dirname', 'disown', 'du',
    'echo', 'exit', 'expand', 'explorer', 'export', 'expr',
    'factor', 'fg', 'file', 'findstr', 'fmt', 'fold', 'free',
    'getconf', 'gh', 'git', 'grep', 'groups',
    'head', 'hexdump',
    'id', 'identify',
    'jobs', 'join', 'jq',
    'less', 'locale', 'logname', 'look', 'ls', 'lsof',
    'md5sum', 'more',
    'netstat', 'nl', 'npm', 'nproc', 'nslookup', 'numfmt', 'nvm',
    'od',
    'paste', 'pdffonts', 'pdfinfo', 'pg_isready', 'ping', 'pip', 'pnpm', 'printenv', 'ps', 'pwd',
    # pyflakes takes only -h, -V and paths, and parses what it reads without running it.
    'pyflakes',
    'Read', 'readlink', 'realpath', 'rev', 'rmdir',
    'seq', 'set', 'sha1sum', 'sha256sum', 'sha512sum', 'sleep', 'stat', 'strings', 'systeminfo',
    'tac', 'tail', 'tasklist', 'test', 'touch', 'tr', 'tree',
    # tsort (GNU and BSD) reads its input and prints an ordering; no option writes a file or runs a program.
    'tsort', 'tty', 'type',
    'uname', 'unexpand', 'uptime', 'users',
    'ver',
    'w', 'wait', 'wc', 'where', 'which', 'who', 'whoami',
    'yarn', 'yes',
}


def load_trusted_from_settings():
    """Command names appearing in Bash(...) allow rules across settings files."""
    trusted = set()
    for name in ('settings.json', 'settings.local.json'):
        path = os.path.join(os.path.expanduser('~/.claude'), name)
        try:
            with open(path, encoding='utf-8') as f:
                settings = json.load(f)
            for rule in settings.get('permissions', {}).get('allow', []):
                m = re.match(r'^Bash\(([a-zA-Z][\w-]*)', rule)
                if m:
                    trusted.add(m.group(1))
        except Exception:
            pass
    return trusted


def get_trusted():
    """Return the full trusted command set (plus the assignment sentinel).

    When SAFE_COMPOUNDS_TRUSTED_JSON points at a JSON list, that list is used
    verbatim instead of the live sources - this is how tests pin behavior.
    """
    override = os.environ.get('SAFE_COMPOUNDS_TRUSTED_JSON')
    if override:
        try:
            with open(override, encoding='utf-8') as f:
                base = set(json.load(f))
        except Exception:
            base = set()
        return base | {ASSIGNMENT_ONLY}
    from . import config
    configured = set(config.get_config().get('trusted_commands', []))
    return (SHELL_BUILTINS | TRUSTED_COMMANDS | configured
            | load_trusted_from_settings() | {ASSIGNMENT_ONLY})
