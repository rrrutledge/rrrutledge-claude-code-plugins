"""Where the records that sessions leave are: their transcripts, and the small records that the plugins keep about
them. `find` searches for either, and a script that adds to a small record writes to `own`. Any plugin loads this from
session-mgr the way it loads any sibling plugin's script. Stdlib only.

Kinds, and what `name` is for each:

    transcript              a session id
    subagent-transcript     a subagent id
    project-folder          a session's working directory
    review-log              a branch's log (git-workflow's review_miss.py)
    investigation-ledger    (none) safe-compounds' record of its investigations (its tools/explain.py)
"""
import glob
import os
import re

# Under each account's folder, `.claude*` in a home folder.
_TRANSCRIPTS = {
    "transcript": ("projects", "*", "{}.jsonl"),
    "subagent-transcript": ("projects", "*", "*", "subagents", "agent-{}.jsonl"),
    "project-folder": ("projects", "{}"),
}
# Under ~/.claude.
_SMALL_RECORDS = {
    "review-log": ("review-log", "{}.jsonl"),
    "investigation-ledger": ("safe-compounds-explained.jsonl",),
}


def _tail(parts, name):
    return [part.format(name) for part in parts]


def _homes(kind):
    """This computer's home folder, and for a session's transcript the copied home folders in SEND_CONFIDENCE_HOMES
    (`os.pathsep` between them), where the caller keeps copies of other computers' transcripts."""
    copied = os.environ.get("SEND_CONFIDENCE_HOMES", "").split(os.pathsep) if kind == "transcript" else []
    return [os.path.expanduser("~"), *filter(None, copied)]


def find(kind, name="*"):
    """The paths of the records of `kind` called `name`, or of all of them: transcripts from every Claude account, small
    records from ~/.claude."""
    if kind in _SMALL_RECORDS:
        return glob.glob(os.path.join(glob.escape(os.path.expanduser("~")), ".claude", *_tail(_SMALL_RECORDS[kind], name)))
    if kind == "project-folder":
        name = re.sub(r"[^A-Za-z0-9*-]", "-", name)  # as Claude Code spells the directory in the folder's name
    tail = _tail(_TRANSCRIPTS[kind], name)
    return [path for home in _homes(kind) for path in glob.glob(os.path.join(glob.escape(home), ".claude*", *tail))]


def own(kind, name=""):
    """The path of the small record that this computer writes."""
    return os.path.join(os.path.expanduser("~"), ".claude", *_tail(_SMALL_RECORDS[kind], name))
