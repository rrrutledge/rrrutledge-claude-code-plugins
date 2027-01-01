"""Machine-local journal of the commands the AI judged during sessions.

When no rule covers a command, the hook asks the AI about that one call and
appends the command, its verdict, and the judge's one-line reason here. The
verdict never becomes trust: the hook never reads this file. A hook run that
recorded a SAFE verdict starts tools/sync_learned.py (`start_proposer`), which
reads the file and proposes rules, at whichever scope fits, each in a PR of its
own for a person to review.

Both verdicts are kept, because a DANGEROUS call shows how narrow a rule for
that program would have to be. One JSON object per line, so concurrent sessions
can append without rewriting the file.
"""
import json
import os
import sys
import time

from . import session_mgr
from .log import log_debug

JOURNAL_FILE = os.path.expanduser('~/.claude/safe-compounds-journal.jsonl')
# The branches of the proposed rules' PRs, each named for its program.
RULE_BRANCH_PREFIX = 'safe-compounds-rule/'
_PROPOSER = os.path.join(session_mgr.PLUGIN_DIR, 'tools', 'sync_learned.py')

# A command longer than this is kept cut short; the proposer only needs its shape.
_MAX_COMMAND_CHARS = 500


def journal_path():
    return os.environ.get('SAFE_COMPOUNDS_JOURNAL', JOURNAL_FILE)


_last = None
_recorded_safe = False


def last():
    """The entry this hook run last recorded, or None; prompts.py records it with a deferred call."""
    return _last


def record(program, command, verdict, reason=None):
    """Append one AI verdict (True SAFE, False DANGEROUS) with the judge's
    one-line reason, so a later reader sees why without asking again; an
    undecided call is not kept."""
    global _last, _recorded_safe
    if verdict is None:
        return
    entry = {
        'program': program,
        'command': command[:_MAX_COMMAND_CHARS],
        'verdict': 'SAFE' if verdict else 'DANGEROUS',
        'reason': reason or '',
        'time': int(time.time()),
    }
    _last = entry
    _recorded_safe = _recorded_safe or bool(verdict)
    try:
        with open(journal_path(), 'a', encoding='utf-8') as f:
            f.write(json.dumps(entry) + '\n')
    except OSError as e:
        log_debug(f"Failed to append to the journal: {e}")


def start_proposer():
    """Start the rule proposer in the background when this hook run recorded a
    SAFE verdict. The hook calls this once it has judged the whole command, so
    one proposer run takes all of that command's verdicts. It needs the
    session-mgr plugin; without it the journal waits for
    `/safe-compounds:sync-learned`."""
    if not _recorded_safe or os.environ.get('SAFE_COMPOUNDS_NO_LAUNCH') == '1':
        return
    try:
        launcher = session_mgr.load_module('background_process')
        if launcher is None:
            log_debug('journal: session-mgr is missing, so no rule proposer started')
            return
        # From the home folder, so the run holds no lock on a worktree about to be removed.
        launcher.spawn_background([sys.executable, _PROPOSER], cwd=os.path.expanduser('~'))
    except Exception as e:
        log_debug(f'journal: could not start the rule proposer: {type(e).__name__}: {e}')
