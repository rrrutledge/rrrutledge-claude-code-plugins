"""Emit the one command that resumes THIS session once the awaited session answers or finishes.

The resume-on-completion pattern: a session whose next step is blocked on
another session (a peer's answer or finished work, or that of a fresh session it
spawns) captures how to resume itself, hands the resume instruction to
that other session, and closes now instead of idling. When the other session
has what was asked of it, it runs the command this script prints and the blocked
session comes back in the background, with full history, to finish the rest. See
resume-on-completion.md next to this file for the whole pattern.

This script produces the fiddly part - the exact `ensure-session.py --resume <id>`
line - so no session has to hand-assemble it. The line points at the launcher in the marketplace checkout, whose
path is the same on every computer with this Windows account name. With --elsewhere it also names this computer
(--home), so a peer on another one sends the resume here (resume_requests.py). It only PRINTS the command; delivering it (a SendMessage to a
peer, a line in a spawned session's handoff doc) and self-closing afterward are
the calling session's own steps, since those are tool calls a script can't make.

Run from inside the blocked session via the Bash tool:

    python "<this file>" --title "ROOST - Anne outreach"

Everything else defaults from the session's own environment:

    --session-id   the session to resume        (default: $CLAUDE_CODE_SESSION_ID)
    --cwd          working dir to resume it in   (default: the current directory)
    --title        a new name for the resumed session (default: keep its own)
    --note-file    a file handed to the resumed session as its follow-up prompt, so it wakes knowing
                   why; add --done-title "<the awaited session's title>" to have this script write the
                   standard "your wait is over" note there
    --waiting-on   the awaited session's id, for a --done-title that several sessions, or none, answer to
    --elsewhere    the --done-title session is on another computer, so it isn't looked up here; refused when a
                   resume from there couldn't work (resume_requests.this_computer)

The awaited session, found by its --done-title, is recorded as what this one waits on (bg_session.record_wait),
so find-orphans.py wakes this session if nobody ever runs the command. One that is --elsewhere is recorded under
an id made from its title, or from --waiting-on when two share a title, so asking it again replaces the wait. With --workers (a coordinator), no
session is looked up here; each --worker-of launch records the wait on that worker.

The command is emitted for a Git Bash / Bash-tool caller (the shell a peer or a
spawned session runs it from). Its paths use forward slashes and are quoted, as is the
optional title, so it's safe to drop verbatim into a SendMessage body
or a handoff doc, and the safe-compounds hook auto-approves it when run.
"""
import argparse
import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bg_session  # noqa: E402
import resume_requests  # noqa: E402

MARKETPLACE_LAUNCHER = os.path.expanduser(f"~/{resume_requests.MARKETPLACE_SCRIPTS}/ensure-session.py")


def resolve_launcher():
    """ensure-session.py in the marketplace checkout, which stays on main. The copy beside this file where there is no such checkout."""
    if os.path.isfile(MARKETPLACE_LAUNCHER):
        return MARKETPLACE_LAUNCHER
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "ensure-session.py")


def fwd(path):
    """Windows path -> forward slashes, the form the Bash tool and the safe-compounds hook
    read cleanly."""
    return path.replace("\\", "/")


WAKE_NOTE = """The "{done_title}" session has run your resume command, so your wait is over.
Pick up your own next step now, from where you paused.
Read the report below, if it has one, for what that session answered or did, and where to find it.
Then check the card or tracker you left a paper trail on, to see what state it is in.
"""


def write_wake_note(path, done_title):
    """Write the cue a resumed session reads on waking: its wait is over. Passed
    to the resume as its follow-up prompt file, so the session wakes with a real prompt instead of
    in place with nothing queued."""
    with open(path, "w", encoding="utf-8") as f:
        f.write(WAKE_NOTE.format(done_title=done_title))


def resume_command(session_id, cwd, title=None, note_file=None, home=None, answers=None):
    """The `ensure-session.py --resume` line that brings session_id back in cwd.
    ensure-session.py's --resume-me builds its handoff instruction from this.
    note_file, when given, rides along as --prompt-file: the follow-up that tells the woken session
    why it woke. For a session on another computer to run, home is this computer's name and answers the id of
    the wait it ends."""
    command = f'python "{fwd(resolve_launcher())}" --resume {session_id} --cwd "{fwd(os.path.abspath(cwd))}"'
    if title:
        command += f' --title "{title}"'
    if note_file:
        command += f' --prompt-file "{fwd(os.path.abspath(note_file))}"'
    if home:
        command += f' --home {home} --home-python "{fwd(sys.executable)}" --answers {answers}'
    return command


# The shortest running title taken for the start of a longer one that a listing cut.
CUT_TITLE = 24


def awaited_session(title, session_id):
    """The guid of the one running session titled `title`, or else the one paused session, `session_id` left
    out, or None with the reason printed. Listings cut long titles, so when none matches exactly, a listed
    title that begins with the given one counts, and so does one of CUT_TITLE characters or more that the given
    one begins with."""
    agents = bg_session.claude_agents()
    if agents is None:
        print("schedule-resume: the running sessions couldn't be listed. Run this again.", file=sys.stderr)
        return None
    titles = {a["sessionId"]: " ".join((a.get("name") or "").split()) for a in agents
              if a.get("pid") and a.get("sessionId") and a["sessionId"] != session_id}
    paused = {g: " ".join((e.get("name") or "").split()) for g, e in bg_session.paused_sessions(agents).items() if g != session_id}
    title = " ".join(title.split())
    found = next(filter(None, (
        [g for g, t in group.items() if t == title or loose and (t.startswith(title) or len(t) >= CUT_TITLE and title.startswith(t))]
        for loose in (False, True) for group in (titles, paused))), [])
    titles.update(paused)
    if len(found) == 1:
        return found[0]
    print(f'schedule-resume: {len(found) or "no"} running or paused sessions are titled "{title}". Run this again with '
          "--waiting-on <id>, taking the id of the session you wait on from this list:\n"
          + "\n".join(f"    {g}  {titles[g]}" for g in found or titles), file=sys.stderr)
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description="Print the command that resumes this session.")
    parser.add_argument("--session-id", default=os.environ.get("CLAUDE_CODE_SESSION_ID"))
    parser.add_argument("--cwd", default=os.getcwd())
    parser.add_argument("--title")
    parser.add_argument("--note-file", help="file to hand the resumed session as its follow-up prompt; "
                        "with --done-title the script writes it, otherwise it must already exist")
    parser.add_argument("--done-title", help="title of the session whose answer or finished work "
                        "this resume announces; writes the standard wake note to --note-file")
    parser.add_argument("--waiting-on", metavar="ID", help="id of the session this one waits on, when "
                        "--done-title doesn't name exactly one session")
    parser.add_argument("--elsewhere", action="store_true", help="the --done-title session is on another computer")
    parser.add_argument("--workers", action="store_true", help="with --done-title: a coordinator's command, made "
                        "before its workers launch; each --worker-of launch records the wait on that worker")
    # Accepted and ignored, so an older caller that still names a terminal window keeps working.
    parser.add_argument("--window", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    if not args.session_id:
        print("schedule-resume: no session id. Pass --session-id, or run this from inside the "
              "session via the Bash tool so $CLAUDE_CODE_SESSION_ID is set.", file=sys.stderr)
        return 1

    if args.elsewhere and not args.done_title:
        print("schedule-resume: --elsewhere needs --done-title, the title of the session on the other computer.", file=sys.stderr)
        return 1
    home = None
    if args.done_title:
        if not args.note_file:
            print("schedule-resume: --done-title needs --note-file to write the note to.", file=sys.stderr)
            return 1
        if args.elsewhere:
            try:
                home = resume_requests.this_computer()
            except resume_requests.NotReachable as e:
                print(f"schedule-resume: a session on another computer can't resume this one: {e}. Stay open, and ask it "
                      "to reply with SendMessage.", file=sys.stderr)
                return 1
            args.waiting_on = uuid.uuid5(uuid.NAMESPACE_URL, args.waiting_on or args.done_title).hex
        elif not args.workers:
            args.waiting_on = args.waiting_on or awaited_session(args.done_title, args.session_id)
        if not args.waiting_on and not args.workers:
            return 1
        write_wake_note(args.note_file, args.done_title)
    elif args.note_file and not os.path.isfile(args.note_file):
        print(f"schedule-resume: note file not found: {args.note_file}", file=sys.stderr)
        return 1

    command = resume_command(args.session_id, args.cwd, args.title, args.note_file, home, args.waiting_on)
    if args.waiting_on:
        bg_session.record_wait(args.session_id, args.waiting_on, args.done_title, args.elsewhere)
    elif not args.workers:
        print("schedule-resume: no wait recorded, so this session stays asleep if nobody runs the command. Name the "
              "session you wait on with --done-title or --waiting-on.", file=sys.stderr)
    print(command)
    return 0


if __name__ == "__main__":
    sys.exit(main())
