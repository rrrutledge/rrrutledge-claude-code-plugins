"""Emit the one command that resumes THIS session once another session's blocking work is done.

The resume-on-completion pattern: a session whose remaining work is blocked on
another session finishing (a peer already doing that work, or a fresh session it
spawns to do it) captures how to resume itself, hands the resume instruction to
that other session, and closes now instead of idling. When the other session's
work is genuinely done, it runs the command this script prints and the blocked
session comes back in the background, with full history, to finish the rest. See
resume-on-completion.md next to this file for the whole pattern.

This script produces the fiddly part - the exact `ensure-session.py --resume <id>`
line, pointed at the version-pinned installed launcher - so no session has to
hand-assemble it. It only PRINTS the command; delivering it (a SendMessage to a
peer, a line in a spawned session's handoff doc) and self-closing afterward are
the calling session's own steps, since those are tool calls a script can't make.

Run from inside the blocked session via the Bash tool:

    python "<this file>" --title "ROOST - Anne outreach"

Everything else defaults from the session's own environment:

    --session-id   the session to resume        (default: $CLAUDE_CODE_SESSION_ID)
    --cwd          working dir to resume it in   (default: the current directory)
    --title        a new name for the resumed session (default: keep its own)
    --note-file    a file handed to the resumed session as its follow-up prompt, so it wakes knowing
                   why; add --done-title "<launched session's title>" to have this script write the
                   standard "that work is done, your wait is over" note there

The command is emitted for a Git Bash / Bash-tool caller (the shell a peer or a
spawned session runs it from). It carries only forward-slash paths, a guid and an
optional title, each quoted, so it's safe to drop verbatim into a SendMessage body
or a handoff doc, and the safe-compounds hook auto-approves it when run.
"""
import argparse
import os
import sys

# The launcher's CLI, relative to a session-mgr plugin-cache version dir.
LAUNCHER_REL = os.path.join("skills", "resume-sessions", "scripts", "ensure-session.py")


def parse_version(name):
    try:
        return tuple(int(part) for part in name.split("."))
    except ValueError:
        return (0, 0, 0)


def resolve_launcher():
    """Newest INSTALLED copy of ensure-session.py, else the working-clone sibling.

    Mirrors close-session.py's find_real(): whichever copy of this script runs, the
    command it emits points at the version-pinned installed launcher, so a resume is
    never launched from a floating dev-clone branch. Falls back to the launcher next
    to this file (same scripts dir) on a machine where the plugin isn't installed."""
    base = os.path.expanduser(os.path.join(
        "~", ".claude", "plugins", "cache", "rrrutledge-claude-code-plugins", "session-mgr"))
    if os.path.isdir(base):
        for version in sorted(os.listdir(base), key=parse_version, reverse=True):
            candidate = os.path.join(base, version, LAUNCHER_REL)
            if os.path.isfile(candidate):
                return candidate
    sibling = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ensure-session.py")
    if os.path.isfile(sibling):
        return sibling
    return None


def fwd(path):
    """Windows path -> forward slashes, the form the Bash tool and the safe-compounds hook
    read cleanly."""
    return path.replace("\\", "/")


WAKE_NOTE = """The session you launched to do "{done_title}" has run this because its work is done, so your wait is over.
Pick up your own next step now, from where you paused.
Read the report below, if it has one, for what that session did and where to find it.
Then check the card or tracker you left a paper trail on, to see what state it is in.
"""


def write_wake_note(path, done_title):
    """Write the cue a resumed session reads on waking: the work it was blocked on is done. Passed
    to the resume as its follow-up prompt file, so the session wakes with a real prompt instead of
    in place with nothing queued."""
    with open(path, "w", encoding="utf-8") as f:
        f.write(WAKE_NOTE.format(done_title=done_title))


def resume_command(session_id, cwd, title=None, note_file=None):
    """The `ensure-session.py --resume` line that brings session_id back in cwd, or None when no
    launcher can be found. ensure-session.py's --resume-me builds its handoff instruction from this.
    note_file, when given, rides along as --prompt-file: the follow-up that tells the woken session
    why it woke."""
    launcher = resolve_launcher()
    if not launcher:
        return None
    command = f'python "{fwd(launcher)}" --resume {session_id} --cwd "{fwd(os.path.abspath(cwd))}"'
    if title:
        command += f' --title "{title}"'
    if note_file:
        command += f' --prompt-file "{fwd(os.path.abspath(note_file))}"'
    return command


def main(argv=None):
    parser = argparse.ArgumentParser(description="Print the command that resumes this session.")
    parser.add_argument("--session-id", default=os.environ.get("CLAUDE_CODE_SESSION_ID"))
    parser.add_argument("--cwd", default=os.getcwd())
    parser.add_argument("--title")
    parser.add_argument("--note-file", help="file to hand the resumed session as its follow-up prompt; "
                        "with --done-title the script writes it, otherwise it must already exist")
    parser.add_argument("--done-title", help="title of the session whose finished work this resume "
                        "announces; writes the standard wake note to --note-file")
    # Accepted and ignored, so an older caller that still names a terminal window keeps working.
    parser.add_argument("--window", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    if not args.session_id:
        print("schedule-resume: no session id. Pass --session-id, or run this from inside the "
              "session via the Bash tool so $CLAUDE_CODE_SESSION_ID is set.", file=sys.stderr)
        return 1

    if args.done_title:
        if not args.note_file:
            print("schedule-resume: --done-title needs --note-file to write the note to.", file=sys.stderr)
            return 1
        write_wake_note(args.note_file, args.done_title)
    elif args.note_file and not os.path.isfile(args.note_file):
        print(f"schedule-resume: note file not found: {args.note_file}", file=sys.stderr)
        return 1

    command = resume_command(args.session_id, args.cwd, args.title, args.note_file)
    if not command:
        print("schedule-resume: could not locate ensure-session.py (no installed copy and no "
              "working-clone sibling).", file=sys.stderr)
        return 1
    print(command)
    return 0


if __name__ == "__main__":
    sys.exit(main())
