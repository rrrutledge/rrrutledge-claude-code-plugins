"""Machine-local journal of the commands the AI judged during sessions.

When no rule covers a command, the hook asks the AI about that one call and
appends the command, its verdict, and the judge's one-line reason here. The verdict never becomes trust: the
hook never reads this file. At session end tools/sync_learned.py reads it and
proposes rules, at whichever scope fits, in a PR for a person to review.

Both verdicts are kept, because a DANGEROUS call shows how narrow a rule for
that program would have to be. One JSON object per line, so concurrent sessions
can append without rewriting the file.
"""
import json
import os
import time

from .log import log_debug

JOURNAL_FILE = os.path.expanduser('~/.claude/safe-compounds-journal.jsonl')

# A command longer than this is kept cut short; the proposer only needs its shape.
_MAX_COMMAND_CHARS = 500


def journal_path():
    return os.environ.get('SAFE_COMPOUNDS_JOURNAL', JOURNAL_FILE)


_last = None


def last():
    """The entry this hook run last recorded, or None; prompts.py records it with a deferred call."""
    return _last


def record(program, command, verdict, reason=None):
    """Append one AI verdict (True SAFE, False DANGEROUS) with the judge's
    one-line reason, so a later reader sees why without asking again; an
    undecided call is not kept."""
    global _last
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
    try:
        with open(journal_path(), 'a', encoding='utf-8') as f:
            f.write(json.dumps(entry) + '\n')
    except OSError as e:
        log_debug(f"Failed to append to the journal: {e}")
