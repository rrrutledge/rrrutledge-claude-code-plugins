"""Jobs that run in a process of their own and are tried again until they finish.

`start` writes the job to a file and launches its script on it, and the script removes the file once the job is
done. A job whose run failed keeps its file, and `retry`, which `code_confidence.settle` runs, launches it again once
`send_confidence._claim_job` calls the file stale. Each file names its computer, since a job can need that computer's
transcripts.
"""

import contextlib
import glob
import hashlib
import json
import os
import socket
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
import send_confidence as sc  # noqa: E402

# {kind of job, which is also its command: the script that runs it, as `<script> <kind> <file>`}
SCRIPTS = {"learn": "code_confidence.py", "undone": "code_confidence.py", "lesson": "rule_choice.py"}


def pending_dir():
    return os.path.join(sc.data_dir(), "code-pending")


def start(kind, key, job):
    """Start the job unless one of its kind for the same `key` is under way. A launch that fails is left for `retry`."""
    name = f"{kind}-{socket.gethostname()}-{hashlib.sha256(key.encode('utf-8')).hexdigest()}.json"
    _launch(kind, os.path.join(pending_dir(), name), job)


def _launch(kind, path, job):
    if sc._claim_job(path, job):
        with contextlib.suppress(Exception):
            sc._spawn_detached([sys.executable, os.path.join(SCRIPT_DIR, SCRIPTS[kind]), kind, path])


def read(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def review_miss():
    """git-workflow's review_miss.py, which starts a learning session, for a job that starts one."""
    # The session launcher would mark the new session as the handoff of the session this names.
    os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
    sys.path.insert(0, os.path.dirname(sc._client_script("git-workflow", "review_miss.py", skill="pr-code-review")))
    import review_miss as module
    return module


def retry():
    for kind in SCRIPTS:
        for path in glob.glob(os.path.join(glob.escape(pending_dir()), f"{kind}-{socket.gethostname()}-*.json")):
            with contextlib.suppress(OSError, ValueError):  # gone since the listing, or cut off as it was written
                _launch(kind, path, read(path))
