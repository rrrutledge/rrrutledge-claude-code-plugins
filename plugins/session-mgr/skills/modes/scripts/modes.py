"""Session modes: what a session reads before it waits on Russell, and what the drainer reads before it opens
a session. SKILL.md, one folder up, says how a session uses them.

    python modes.py on <mode> | off <mode> | status
    python modes.py park --board <id> --name <text> --desc-file <path> [--list <name>] [--on <day> | --mode <mode>...]
    python modes.py park --card <id> --desc-file <path> [--on <day> | --mode <mode>...]
    python modes.py remind

A mode is one definition file, <mode>.md, in definitions/ or in ~/.claude/modes/. Its body is the mode's
test, and its frontmatter has two keys, both required:

    schedule: manual      on and off by hand. The switch is a marker file, ~/.claude/<mode>-mode: present
                          means on. A running process keeps the environment it started with, so only a file
                          reaches the sessions already running when the switch flips.
    schedule: <weekday>   on for the whole of that day, local midnight to midnight
    judges: step          asks whether Russell can take a step where he is
    judges: work          asks whether the work belongs now. It covers all but the work Russell has asked for
                          since the mode came on, and the drainer asks it before it opens a session.

`on` also sends a note to every other live session, and `announce`, which the drainer's keeper calls, sends
the same note once when a scheduled mode starts. `park` puts work on a Trello card whose Start is when the
modes that parked it end, an hour from now for a mode with no set end, or the start of the `--on` day
(PARK_ON_HOUR local), so the ordinary Trello drain picks it up again. A card parked by a mode that judges
steps wears the label LAPTOP_ONLY until a park that needs none, or the drainer opening the card on Russell's own computer. `remind` is the awareness hook: one
line for each mode that is on.
"""
import argparse
import datetime
import hashlib
import importlib
import os
import pathlib
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from typing import NamedTuple

SESSION_SCRIPTS = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                               "..", "..", "resume-sessions", "scripts"))
sys.path.insert(0, SESSION_SCRIPTS)
import bg_session  # noqa: E402

SKILL_DIR = pathlib.Path(__file__).resolve().parents[1]
SWITCHES = pathlib.Path.home() / ".claude"
# The shipped definitions, then this user's own, beside Claude Code's per-user skills and agents folders.
FOLDERS = (SKILL_DIR / "definitions", SWITCHES / "modes")
ANNOUNCED = SWITCHES / "session-mgr" / "modes-announced.json"
MANUAL = "manual"
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
KEYS = {"schedule": (MANUAL, *WEEKDAYS), "judges": ("step", "work")}
REMINDERS = {
    "step": "{} mode is on: before waiting on Russell, check `/session-mgr:modes` for whether it parks that step",
    "work": "{} mode is on: before waiting on Russell, check `/session-mgr:modes` for whether it parks this work. "
            "Work he has asked for since the mode came on goes ahead, and a session you launch for it says so in its brief",
}
# The note carries the skill folder's path, so a session whose skill list lacks `modes` can still use it. Its
# slashes are forward ones, since the model that delivers a note can garble backslashes.
NOTE = ("{} mode is on.\n"
        "If this session is waiting on Russell, check /session-mgr:modes now for whether that mode parks it.\n"
        f"Without that skill, read {SKILL_DIR.as_posix()}/SKILL.md, whose modes.py is in scripts/ beside it.\n"
        "Otherwise carry on, and check the same way before you next wait on him.")
# Each note costs one `claude -p` process, so this many go out side by side.
NOTES_AT_ONCE = 6
# How many calls to `announce` try to tell the open sessions about one window. The keeper calls it every
# minute, so this gives a laptop that wakes with no network that many minutes to get one.
ANNOUNCE_TRIES = 10
PARK_FOR = datetime.timedelta(hours=1)
# `park --on <day>` starts the card at this hour, local time, so it surfaces at the start of that day.
PARK_ON_HOUR = 8
# Where a new card goes: the first of these lists its board has. The Trello drain reads each of them,
# including on a board whose initiative holds its intake lists out of the queue.
PARK_LISTS = ("In Progress", "To Do", "Job Search Admin")
# On a parked card, this keeps the drainer from opening its next session on another computer, whose
# sessions would only park the same step again. The drainer's Trello adapter reads it by this name.
LAPTOP_ONLY = "Laptop only"


def local_now():
    return datetime.datetime.now().astimezone()


def local_time(day, hour=0):
    """`hour` o'clock local time on the date `day`, with the UTC offset that day has then."""
    return datetime.datetime.combine(day, datetime.time(hour)).astimezone()


class Mode(NamedTuple):
    name: str
    path: pathlib.Path
    schedule: str
    judges: str
    test: str

    @property
    def title(self):
        return self.name.capitalize()

    @property
    def version(self):
        """Changes when the test does, so a verdict can say which wording it was judged by."""
        return hashlib.sha256(self.test.encode("utf-8")).hexdigest()[:16]

    def window(self, now):
        """`(start, end)` of the stretch the mode is on for at `now`, or None while it is off. A manual
        mode's end is None, since nobody knows it."""
        if self.schedule == MANUAL:
            try:
                flipped = switch(self.name).stat().st_mtime
            except FileNotFoundError:
                return None
            return datetime.datetime.fromtimestamp(flipped).astimezone(), None
        today = now.astimezone().date()
        if WEEKDAYS[today.weekday()] != self.schedule:
            return None
        return local_time(today), local_time(today + datetime.timedelta(days=1))

    def returns(self, now):
        """When work this mode parks at `now` comes back: the end of its window, or PARK_FOR from now when
        it has no set end or is already over."""
        window = self.window(now)
        return (window and window[1]) or now + PARK_FOR


def read_definition(path):
    """The Mode a definition file holds. Raises ValueError saying what is wrong with it."""
    try:
        text = path.read_text(encoding="utf-8-sig")  # an editor may add a byte-order mark
    except (OSError, UnicodeDecodeError) as e:
        raise ValueError(f"could not be read ({e})")
    parts = re.match(r"---[ \t]*\n(.*?)\n---[ \t]*\n(.*)", text, re.DOTALL)
    if not parts:
        raise ValueError("has no frontmatter")
    front, body = parts.groups()
    found = {}
    for line in filter(str.strip, front.splitlines()):
        key, _, value = line.partition(":")
        found[key.strip()] = value.strip()
    if found.keys() != KEYS.keys():
        raise ValueError(f"needs exactly the keys {' and '.join(KEYS)}, and has {', '.join(found) or 'none'}")
    for key, allowed in KEYS.items():
        if found[key] not in allowed:
            raise ValueError(f"has {key}: {found[key]}, which is none of {', '.join(allowed)}")
    if not body.strip():
        raise ValueError("has no test under its frontmatter")
    return Mode(path.stem, path, found["schedule"], found["judges"], body.strip())


def load():
    """`({name: Mode}, problems)`. A definition or a folder that can't be used is a problem, one line of
    text, so a broken setup never passes for a mode that isn't there. A missing folder is simply no modes."""
    modes, problems = {}, []
    for folder in FOLDERS:
        try:
            names = sorted(os.listdir(folder))
        except OSError as e:
            if os.path.lexists(folder):  # there, but a link that leads nowhere, or not a readable folder
                problems.append(f"{folder} could not be read ({e})")
            continue
        for path in (folder / name for name in names if name.endswith(".md")):
            try:
                mode = read_definition(path)
                if mode.name in modes:
                    raise ValueError(f"has the name of {modes[mode.name].path}, which is used instead")
                modes[mode.name] = mode
            except ValueError as e:
                problems.append(f"{path} {e}")
    return modes, problems


def active(now=None):
    """The modes that are on at `now`, the present moment when omitted."""
    now = now or local_now()
    return [mode for mode in load()[0].values() if mode.window(now)]


def switch(name):
    return SWITCHES / f"{name}-mode"


def turn_on(mode):
    SWITCHES.mkdir(parents=True, exist_ok=True)
    if not switch(mode.name).exists():  # its file time is when the mode came on
        switch(mode.name).touch()
    print(f"{mode.name} mode is on.")
    tell_open_sessions(NOTE.format(mode.title))


def turn_off(mode):
    switch(mode.name).unlink(missing_ok=True)
    print(f"{mode.name} mode is off.")


def announce(say=print):
    """Tell the open sessions about each scheduled mode that has started, once per window. When none could be
    reached, the next call tries again, up to ANNOUNCE_TRIES."""
    now = local_now()
    for mode in active(now):
        if mode.schedule == MANUAL:
            continue  # `on` told them
        start = mode.window(now)[0].isoformat()
        last = bg_session._load_record(ANNOUNCED).get(mode.name) or {}
        left = last["triesLeft"] if last.get("window") == start else ANNOUNCE_TRIES
        if not left:
            continue
        say(f"{mode.name} mode is on.")
        left = 0 if tell_open_sessions(NOTE.format(mode.title), say) else left - 1
        bg_session.update_record(str(ANNOUNCED), lambda record: record.update(
            {mode.name: {"window": start, "triesLeft": left}}))


def tell_open_sessions(note, say=print):
    """Send `note` to every live session but the one running this, and `say` who it missed. True when it
    reached at least one, or there was none to reach."""
    agents = bg_session.claude_agents()
    if agents is None:
        say("Open sessions could not be listed, so none were told.")
        return False
    me = os.environ.get("CLAUDE_CODE_SESSION_ID")
    others = [a for a in agents if a.get("pid") and a.get("sessionId") != me]

    def tell(agent):
        address = bg_session.session_address(agent.get("sessionId"), agents)
        return bool(address) and bg_session.send_note(address, note, os.getcwd())

    with ThreadPoolExecutor(max_workers=NOTES_AT_ONCE) as pool:
        told = list(pool.map(tell, others))
    say(f"Told {sum(told)} of {len(others)} other open session(s).")
    for agent, ok in zip(others, told):
        if not ok:
            say(f"  not reached: {agent.get('name') or agent.get('sessionId')}")
    return any(told) or not others


def load_trello():
    """The trello plugin's trello_utils module, found the way worker-done.py finds it."""
    scripts = importlib.import_module("worker-done").trello_utils_dir()
    if not scripts:
        sys.exit("modes: the trello plugin's trello_utils.py was not found.")
    sys.path.insert(0, scripts)
    import trello_utils
    return trello_utils


def label_laptop_only(trello, session, card, wanted):
    """Put LAPTOP_ONLY on the card, or take it off, so it says what this park needs."""
    found = trello.trello_request("GET", f"/cards/{card}", session, params={"fields": "idBoard,labels"})
    worn = next((label["id"] for label in found["labels"] if label["name"] == LAPTOP_ONLY), None)
    if wanted and not worn:
        trello.ensure_labels_exist(found["idBoard"], {LAPTOP_ONLY: {"color": "black"}}, session)
        label = next(l for l in trello.get_board_labels(found["idBoard"], session) if l["name"] == LAPTOP_ONLY)
        trello.add_label_to_card(card, label["id"], session)
    elif worn and not wanted:
        trello.remove_label_from_card(card, worn, session)


def park(desc, due, board=None, name=None, card=None, list_name=None, laptop_only=False):
    """Defer work until `due`: on the existing `card` (Start moved, `desc` added as a dated comment), else
    on a new card `name` on `board` carrying `desc`. `laptop_only` when the work waits for a step that
    needs Russell's own computer."""
    trello = load_trello()
    session = trello.get_trello_session()
    start = due.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    if card:
        stamp = local_now().strftime("%Y-%m-%d %H:%M %Z")
        # The comment lands first, so a card is never deferred without its note.
        trello.add_comment(card, f"Parked, {stamp}\n\n{desc}", session)
        parked = trello.update_card(card, {"start": start}, session)
    else:
        lists = trello.get_board_lists(board, session)
        wanted = (list_name,) if list_name else PARK_LISTS
        target = next((lst for w in wanted for lst in lists if lst["name"] == w), None)
        if not target:
            sys.exit(f"modes: no list named {' or '.join(wanted)} on that board. Pass --list with one of: "
                     + ", ".join(lst["name"] for lst in lists))
        new = {"title": name, "description": desc, "start": start}
        parked = trello.create_card(target["id"], new, session)
    try:
        label_laptop_only(trello, session, card or parked["id"], laptop_only)
    except Exception as e:  # the card is parked either way
        print(f"modes: could not set the {LAPTOP_ONLY} label: {e}")
    print(f"parked: {parked['shortUrl']} - starts {due.astimezone().strftime('%Y-%m-%d %H:%M %Z')}.")


def print_status(modes, problems):
    now = local_now()
    for mode in modes.values():
        if mode.window(now):
            scope = ", asked of all work but what Russell has asked for since it came on" if mode.judges == "work" else ""
            print(f"{mode.name}: on, and its test is {mode.path}{scope}")
        else:
            print(f"{mode.name}: off" + ("" if mode.schedule == MANUAL else f" until {mode.schedule.capitalize()}"))
    for problem in problems:
        print(f"problem: {problem}")


def main(argv=None):
    modes, problems = load()
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    for command in ("on", "off"):
        sub.add_parser(command).add_argument(
            "mode", choices=[mode.name for mode in modes.values() if mode.schedule == MANUAL])
    for command in ("status", "remind"):
        sub.add_parser(command)
    p = sub.add_parser("park")
    where = p.add_mutually_exclusive_group(required=True)
    where.add_argument("--board", help="board id for a new card")
    where.add_argument("--card", help="id of the card that already tracks the work")
    p.add_argument("--name", help="the new card's name (with --board)")
    p.add_argument("--list", dest="list_name", help="the new card's list, when the board has none of the usual ones")
    p.add_argument("--desc-file", required=True, help="file holding the card description or comment")
    when = p.add_mutually_exclusive_group()
    when.add_argument("--on", metavar="YYYY-MM-DD", type=datetime.date.fromisoformat,
                      help=f"start at {PARK_ON_HOUR}:00 local on this day instead of an hour out")
    when.add_argument("--mode", action="append", default=[], choices=modes,
                      help="a mode that parked the work, once for each: start when the last of them ends")
    a = ap.parse_args(argv)

    if a.command == "on":
        turn_on(modes[a.mode])
    elif a.command == "off":
        turn_off(modes[a.mode])
    elif a.command == "status":
        print_status(modes, problems)
    elif a.command == "remind":
        for mode in active():
            print(REMINDERS[mode.judges].format(mode.title))
    else:
        if a.board and not a.name:
            p.error("--board needs --name")
        now = local_now()
        due = local_time(a.on, PARK_ON_HOUR) if a.on else max(
            (modes[name].returns(now) for name in a.mode), default=now + PARK_FOR)
        with open(a.desc_file, encoding="utf-8") as f:
            desc = f.read().strip()
        park(desc, due, board=a.board, name=a.name, card=a.card, list_name=a.list_name,
             laptop_only=any(modes[name].judges == "step" for name in a.mode))
    return 0


if __name__ == "__main__":
    # Session and list names carry characters the Windows console encoding lacks.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
