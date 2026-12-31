"""Send this session's work back to the computer it came from, and close the session.

A worker on another computer runs it as its last act (engine/send-back.md):

    python send-back.py --runtime-dir <runtime_dir> --notes-file <path> [--done <item id> ...]

Every item the session holds, less the ones it finished or handed on, goes on this computer's digest queue as its record with
`sentBack` added, the notes under this computer's name. The poller takes them back from there (save_status in remote_workers.py).
When it can't queue them all it says why, exits 1, and leaves the session open.
"""
import argparse
import os
import subprocess
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
import sessions  # noqa: E402
from provider_base import live_agent, write_json_atomic  # noqa: E402


def close():
    return subprocess.run([sys.executable, os.path.join(SCRIPT_DIR, "close-session.py")], check=False).returncode


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--runtime-dir", required=True, help="the parent of the items/ folder")
    ap.add_argument("--notes-file", required=True, help="what was found and done, and what is left")
    ap.add_argument("--done", action="append", default=[], metavar="ID", help="an item already finished, or handed to another session, which stays here")
    args = ap.parse_args(argv)
    with open(args.notes_file, encoding="utf-8") as f:
        sent_back = f"Sent back from {os.environ['COMPUTERNAME']}.\n\n{f.read()}"
    agent = live_agent(os.environ.get("CLAUDE_CODE_SESSION_ID"), sessions.all_agents(args.runtime_dir))
    if not agent:
        print("send-back: this session isn't in the session list, so its items can't be told; nothing was sent.")
        return 1
    held = {rec["id"]: rec for _, rec in sessions.worker_items(args.runtime_dir, {agent.get("id"), agent.get("sessionId")})}
    records = [rec for iid, rec in held.items() if iid not in args.done]
    if not records or not all(rec.get("ackItem") for rec in records) or set(args.done) - set(held):
        print("send-back: nothing was sent. Either this session holds no unfinished item, or an item's record can't be read, "
              f"or a --done id names an item it doesn't hold. It holds {', '.join(held) or 'nothing'}.")
        return 1
    for rec in records:
        path = f"{args.notes_file}.json"  # the item's own record stays as it is, for a digest entry it may still get
        write_json_atomic(path, {**rec, "sentBack": sent_back})
        res = sessions.seen_state("queue-clear", args.runtime_dir, rec["id"])  # an entry already there would be kept instead
        if not res.returncode:
            res = sessions.seen_state("queue-add", args.runtime_dir, rec["ackItem"]["_source"], rec["id"], path)
        if res.returncode:
            for one in records:  # this session still holds them all
                sessions.seen_state("queue-clear", args.runtime_dir, one["id"])
            print(f"send-back: {rec['id']} could not be queued - {res.stderr.strip()}; nothing was sent, run this again.")
            return 1
    print(f"send-back: sent {len(records)} item(s) back.")
    if code := close():
        print("send-back: this session is still open, and its work opens on the other computer once it closes: "
              "run close-session.py again.")
    return code


if __name__ == "__main__":
    sys.exit(main())
