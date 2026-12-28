"""Session modes: the switches a session reads before it waits on Russell. SKILL.md, one folder up, says
how a session uses them.

    python modes.py on <mode> | off <mode> | status
    python modes.py park --board <id> --name <text> --desc-file <path> [--list <name>] [--on <day>]
    python modes.py park --card <id> --desc-file <path> [--on <day>]
    python modes.py remind

Each mode's test is in definitions/<mode>.md, and its switch is a marker file, ~/.claude/<mode>-mode: present means on. A running process keeps the environment it started with,
so only a file reaches the sessions already running when the switch flips.

`on` also sends a note to every other live session. `park` puts work on a Trello card whose Start is
an hour from now, or the start of the `--on` day (PARK_ON_HOUR local), so the ordinary Trello drain
picks it up again. `remind` is the awareness hook: one line for each mode that is on.
"""
import argparse
import datetime
import importlib
import os
import pathlib
import sys
from concurrent.futures import ThreadPoolExecutor

SESSION_SCRIPTS = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                               "..", "..", "resume-sessions", "scripts"))
sys.path.insert(0, SESSION_SCRIPTS)
import bg_session  # noqa: E402

SKILL_DIR = pathlib.Path(__file__).resolve().parents[1]
MODES = {path.stem: path for path in sorted((SKILL_DIR / "definitions").glob("*.md"))}
SWITCHES = pathlib.Path.home() / ".claude"
REMINDER = "{} mode is on: before waiting on Russell, check `/session-mgr:modes` for whether it parks that step"
# The note carries the skill folder's path, so a session whose skill list lacks `modes` can still use it. Its
# slashes are forward ones, since the model that delivers a note can garble backslashes.
NOTE = ("{} mode is on.\n"
        "If this session is waiting on Russell, check that step against /session-mgr:modes now.\n"
        f"Without that skill, read {SKILL_DIR.as_posix()}/SKILL.md, whose modes.py is in scripts/ beside it.\n"
        "Otherwise carry on, and check the same way before you next wait on him.")
# Each note costs one `claude -p` process, so this many go out side by side.
NOTES_AT_ONCE = 6
PARK_FOR = datetime.timedelta(hours=1)
# `park --on <day>` starts the card at this hour, local time, so it surfaces at the start of that day.
PARK_ON_HOUR = 8
# Where a new card goes: the first of these lists its board has. The Trello drain reads each of them,
# including on a board whose initiative holds its intake lists out of the queue.
PARK_LISTS = ("In Progress", "To Do", "Job Search Admin")


def switch(mode):
    return SWITCHES / f"{mode}-mode"


def turn_on(mode):
    SWITCHES.mkdir(parents=True, exist_ok=True)
    switch(mode).touch()
    print(f"{mode} mode is on.")
    tell_open_sessions(NOTE.format(mode.capitalize()))


def turn_off(mode):
    switch(mode).unlink(missing_ok=True)
    print(f"{mode} mode is off.")


def tell_open_sessions(note):
    """Send `note` to every live session but the one running this, and print who it missed."""
    agents = bg_session.claude_agents()
    if agents is None:
        print("Open sessions could not be listed, so none were told.")
        return
    me = os.environ.get("CLAUDE_CODE_SESSION_ID")
    others = [a for a in agents if a.get("pid") and a.get("sessionId") != me]

    def tell(agent):
        address = bg_session.session_address(agent.get("sessionId"), agents)
        return bool(address) and bg_session.send_note(address, note, os.getcwd())

    with ThreadPoolExecutor(max_workers=NOTES_AT_ONCE) as pool:
        told = list(pool.map(tell, others))
    print(f"Told {sum(told)} of {len(others)} other open session(s).")
    for agent, ok in zip(others, told):
        if not ok:
            print(f"  not reached: {agent.get('name') or agent.get('sessionId')}")


def load_trello():
    """The trello plugin's trello_utils module, found the way worker-done.py finds it."""
    scripts = importlib.import_module("worker-done").trello_utils_dir()
    if not scripts:
        sys.exit("modes: the trello plugin's trello_utils.py was not found.")
    sys.path.insert(0, scripts)
    import trello_utils
    return trello_utils


def start_on(day):
    """PARK_ON_HOUR local time on the date `day`, as a UTC datetime."""
    local = datetime.datetime.combine(day, datetime.time(PARK_ON_HOUR))
    return local.astimezone().astimezone(datetime.timezone.utc)


def park(desc, board=None, name=None, card=None, list_name=None, on=None):
    """Defer work by PARK_FOR, or to PARK_ON_HOUR on the day `on`: on the existing `card` (Start
    moved, `desc` added as a dated comment), else on a new card `name` on `board` carrying `desc`."""
    trello = load_trello()
    session = trello.get_trello_session()
    now = datetime.datetime.now(datetime.timezone.utc)
    due = start_on(on) if on else now + PARK_FOR
    start = due.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    if card:
        stamp = now.astimezone().strftime("%Y-%m-%d %H:%M %Z")
        # The comment lands first, so a card is never deferred without its note.
        trello.add_comment(card, f"Parked, {stamp}\n\n{desc}", session)
        url = trello.update_card(card, {"start": start}, session)["shortUrl"]
    else:
        lists = trello.get_board_lists(board, session)
        wanted = (list_name,) if list_name else PARK_LISTS
        target = next((lst for w in wanted for lst in lists if lst["name"] == w), None)
        if not target:
            sys.exit(f"modes: no list named {' or '.join(wanted)} on that board. Pass --list with one of: "
                     + ", ".join(lst["name"] for lst in lists))
        new = {"title": name, "description": desc, "start": start}
        url = trello.create_card(target["id"], new, session)["shortUrl"]
    print(f"parked: {url} - starts {due.astimezone().strftime('%Y-%m-%d %H:%M %Z')}.")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    for command in ("on", "off"):
        sub.add_parser(command).add_argument("mode", choices=MODES)
    for command in ("status", "remind"):
        sub.add_parser(command)
    p = sub.add_parser("park")
    where = p.add_mutually_exclusive_group(required=True)
    where.add_argument("--board", help="board id for a new card")
    where.add_argument("--card", help="id of the card that already tracks the work")
    p.add_argument("--name", help="the new card's name (with --board)")
    p.add_argument("--list", dest="list_name", help="the new card's list, when the board has none of the usual ones")
    p.add_argument("--desc-file", required=True, help="file holding the card description or comment")
    p.add_argument("--on", metavar="YYYY-MM-DD", type=datetime.date.fromisoformat,
                   help=f"start at {PARK_ON_HOUR}:00 local on this day instead of an hour out")
    a = ap.parse_args(argv)

    if a.command == "on":
        turn_on(a.mode)
    elif a.command == "off":
        turn_off(a.mode)
    elif a.command == "status":
        for mode, definition in MODES.items():
            print(f"{mode}: on, and its test is {definition}" if switch(mode).exists() else f"{mode}: off")
    elif a.command == "remind":
        for mode in MODES:
            if switch(mode).exists():
                print(REMINDER.format(mode.capitalize()))
    else:
        if a.board and not a.name:
            p.error("--board needs --name")
        with open(a.desc_file, encoding="utf-8") as f:
            desc = f.read().strip()
        park(desc, board=a.board, name=a.name, card=a.card, list_name=a.list_name, on=a.on)
    return 0


if __name__ == "__main__":
    # Session and list names carry characters the Windows console encoding lacks.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
