"""Tests for modes.py: each mode's switch and its reminder, the modes that run on the clock, the note the
other open sessions get, definitions that can't be used, and where `park` puts the work and when it returns.

The switches and the user's own definitions are redirected to a temp folder, and Trello, the session scan, and delivery are stubbed.
Run directly: python plugins/session-mgr/tests/test_modes.py
"""
import _winapi
import contextlib
import datetime
import importlib.util
import io
import json
import os
import pathlib
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.abspath(os.path.join(HERE, ".."))
SCRIPT = os.path.join(PLUGIN, "skills", "modes", "scripts", "modes.py")
spec = importlib.util.spec_from_file_location("modes", SCRIPT)
modes = importlib.util.module_from_spec(spec)
spec.loader.exec_module(modes)

modes.SWITCHES = pathlib.Path(tempfile.mkdtemp()) / "home"
modes.ANNOUNCED = modes.SWITCHES / "session-mgr" / "modes-announced.json"
SHIPPED = modes.FOLDERS[0]
MINE = modes.SWITCHES / "modes"
modes.FOLDERS = (SHIPPED, MINE)
MARKER = modes.SWITCHES / "phone-mode"
ON = f"phone: on, and its test is {SHIPPED / 'phone.md'}"
failures = []


def check(name, got, want):
    if got == want:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}\n         got:  {got!r}\n         want: {want!r}")
        failures.append(name)


def run(*argv):
    """modes.main's printed output."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        modes.main(list(argv))
    return out.getvalue().strip()


bg = modes.bg_session
real = (bg.claude_agents, bg.session_address, bg.send_note, os.environ.get("CLAUDE_CODE_SESSION_ID"))
sent = []
AGENTS = [{"sessionId": "me", "pid": 1, "name": "caller"},
          {"sessionId": "a", "pid": 2, "name": "Slack: reachable"},
          {"sessionId": "b", "pid": 3, "name": "Trello: unreachable"},
          {"sessionId": "c", "pid": 4, "name": "no inbox"},
          {"sessionId": "gone", "name": "stopped"}]
try:
    bg.claude_agents = lambda: AGENTS
    bg.session_address = lambda sid, agents: None if sid == "c" else (sid, None)
    bg.send_note = lambda address, message, cwd: sent.append((address[0], message)) or address[0] != "b"
    os.environ["CLAUDE_CODE_SESSION_ID"] = "me"

    print("switch: off until turned on, and the reminder prints only while on")
    check("starts off", run("status"), "phone: off")
    check("no reminder while off", run("remind"), "")
    check("turning it off while off is fine", run("off", "phone"), "phone mode is off.")

    print("\non: creates the marker and notes every other live session")
    out = run("on", "phone")
    on_note = sent[0][1]
    check("marker created", (MARKER.exists(), run("status")), (True, ON))
    check("reminder", run("remind"), "Phone mode is on: before waiting on Russell, check `/session-mgr:modes` for "
          "whether it parks that step")
    check("only the other live sessions with an inbox are sent to", sorted(s for s, _ in sent), ["a", "b"])
    check("the note names the mode, and the skill with its path",
          all(m.startswith("Phone mode is on.") and "/session-mgr:modes" in m and "/skills/modes/SKILL.md" in m
              for _, m in sent), True)
    check("the note has no backslash to garble", any("\\" in m for _, m in sent), False)
    check("counts what landed", "Told 1 of 3 other open session(s)." in out, True)
    check("names each miss", [line.strip() for line in out.splitlines() if "not reached" in line],
          ["not reached: Trello: unreachable", "not reached: no inbox"])

    bg.claude_agents = lambda: None
    check("an unreadable session list still turns it on", ("none were told" in run("on", "phone"), run("status")),
          (True, ON))
    run("off", "phone")
    check("off removes the marker", (MARKER.exists(), run("status")), (False, "phone: off"))

    print("\na mode on the clock: on for its whole day, local midnight to midnight")
    MINE.mkdir(parents=True)

    def define(name, schedule="sunday", judges="work", test="Is it deep work?"):
        (MINE / f"{name}.md").write_text(f"---\nschedule: {schedule}\njudges: {judges}\n---\n\n{test}\n",
                                         encoding="utf-8")

    def at(*when):
        return datetime.datetime(*when).astimezone()

    def names_on(now):
        return [m.name for m in modes.active(now)]

    def wall(moment):
        return moment.astimezone().strftime("%Y-%m-%d %H:%M")

    define("focus")
    focus = modes.load()[0]["focus"]
    check("off a minute before midnight", names_on(at(2027, 1, 2, 23, 59)), [])
    check("on at midnight", names_on(at(2027, 1, 3)), ["focus"])
    check("on to the day's last minute", names_on(at(2027, 1, 3, 23, 59)), ["focus"])
    check("off at the next midnight", names_on(at(2027, 1, 4)), [])
    # An ordinary Sunday, then the two in 2027 when US daylight time starts and ends.
    for day in ((2027, 1, 3), (2027, 3, 14), (2027, 11, 7)):
        start, end = focus.window(at(*day, 12))
        check(f"midnight to midnight on {datetime.date(*day)}", (wall(start), wall(end)),
              (f"{datetime.date(*day)} 00:00", f"{datetime.date(day[0], day[1], day[2] + 1)} 00:00"))
        check("a time given in UTC reads the same", focus.window(at(*day, 23, 30).astimezone(datetime.timezone.utc)),
              (start, end))

    print("\nboth modes on: each reminds, and the last to end sets the return")
    sunday, monday = at(2027, 1, 3, 15), at(2027, 1, 4)
    phone = modes.load()[0]["phone"]
    real_now, modes.local_now = modes.local_now, lambda: sunday
    MARKER.touch()
    check("both are on", names_on(sunday), ["phone", "focus"])
    check("one reminder each, and the second says what it covers",
          [line.split(" mode")[0] + (" asked" if "he has asked for" in line else "") for line in run("remind").splitlines()],
          ["Phone", "Focus asked"])
    check("status names both tests", run("status").splitlines(),
          [ON, f"focus: on, and its test is {MINE / 'focus.md'}, asked of all work but what Russell has asked for since it came on"])
    check("a manual mode returns work in an hour", phone.returns(sunday), sunday + datetime.timedelta(hours=1))
    check("a mode on the clock returns it when it ends", focus.returns(sunday), monday)
    check("one that ended while the session was parking returns it in an hour", focus.returns(monday),
          monday + datetime.timedelta(hours=1))
    parked, real_park = [], modes.park
    modes.park = lambda desc, due, **kw: parked.append(due) or laptop.append(kw["laptop_only"])
    laptop = []
    desc_file = MINE.parent / "desc.txt"
    desc_file.write_text("d", encoding="utf-8")
    for flags in ([], ["--mode", "phone"], ["--mode", "phone", "--mode", "focus"], ["--mode", "focus", "--mode", "phone"]):
        run("park", "--card", "C", "--desc-file", str(desc_file), *flags)
    check("park --mode takes the latest return", parked, [sunday + datetime.timedelta(hours=1)] * 2 + [monday] * 2)
    check("and any mode that judges steps marks the card for Russell's own computer", laptop, [False, True, True, True])
    modes.park = real_park
    MARKER.unlink()
    modes.local_now = lambda: monday
    check("off again, status says when it is next on", run("status").splitlines(), ["phone: off", "focus: off until Sunday"])
    modes.local_now = real_now

    modes.turn_on(phone)
    os.utime(MARKER, (1000, 1000))
    modes.turn_on(phone)
    check("turning a mode on again leaves the time it came on", MARKER.stat().st_mtime, 1000)

    print("\nannounce: one note per window, and again only when nobody was reached")

    def announce(now):
        """(sessions sent to, the lines said)"""
        sent.clear()
        said = []
        modes.local_now = lambda: now
        modes.announce(said.append)
        modes.local_now = real_now
        return sorted(s for s, _ in sent), said

    MARKER.touch()  # a mode switched by hand told the sessions itself
    bg.claude_agents = lambda: AGENTS
    check("nothing before it starts", announce(at(2027, 1, 2, 23, 59)), ([], []))
    bg.claude_agents = lambda: None
    check("an unreadable session list tells nobody", announce(sunday)[0], [])
    bg.claude_agents = lambda: AGENTS
    reach, bg.send_note = bg.send_note, lambda address, message, cwd: sent.append((address[0], message)) or False
    check("no network: tried, and nobody reached", announce(sunday)[0], ["a", "b"])
    bg.send_note = reach
    to, said = announce(sunday)
    check("so the next call tries again", to, ["a", "b"])
    check("with the note `on` sends", {m for _, m in sent}, {on_note.replace("Phone", "Focus")})
    check("and says who it missed", said, ["focus mode is on.", "Told 1 of 3 other open session(s).",
                                           "  not reached: Trello: unreachable", "  not reached: no inbox"])
    check("one session reached settles the window", announce(at(2027, 1, 3, 23, 59)), ([], []))
    check("the next window tells them again", announce(at(2027, 1, 10))[0], ["a", "b"])
    bg.send_note = lambda address, message, cwd: sent.append((address[0], message)) or False
    tries = [bool(announce(at(2027, 1, 24))[0]) for _ in range(modes.ANNOUNCE_TRIES + 2)]
    check("a window nobody can be reached in is given up on", tries, [True] * modes.ANNOUNCE_TRIES + [False] * 2)
    bg.send_note = reach
    bg.claude_agents = lambda: AGENTS[:1]
    announce(at(2027, 1, 17))
    bg.claude_agents = lambda: AGENTS
    check("a window that found no session open is settled too", announce(at(2027, 1, 17, 9)), ([], []))
    MARKER.unlink()

    print("\na definition that can't be used is reported, and a missing folder is quiet")
    check("a good folder has no problems", modes.load()[1], [])
    for name, content, said in (
            ("bare", "Is it deep work?\n", "has no frontmatter"),
            ("short", "---\nschedule: sunday\n---\nx\n", "needs exactly the keys schedule and judges"),
            ("extra", "---\nschedule: sunday\njudges: work\ncolor: red\n---\nx\n", "needs exactly the keys"),
            ("someday", "---\nschedule: someday\njudges: work\n---\nx\n", "has schedule: someday"),
            ("empty", "---\nschedule: sunday\njudges: work\n---\n\n", "has no test"),
            ("phone", "---\nschedule: sunday\njudges: work\n---\nx\n", "has the name of")):
        (MINE / f"{name}.md").write_text(content, encoding="utf-8")
        found, problems = modes.load()
        check(f"{name}: {said}", (len(problems), said in problems[0], f"{name}.md" in problems[0]), (1, True, True))
        check("  the good ones still load", (sorted(found), found["phone"].path), (["focus", "phone"], SHIPPED / "phone.md"))
        check("  and status prints it", f"problem: {problems[0]}" in run("status"), True)
        (MINE / f"{name}.md").unlink()
    check("a changed test changes the version", define("focus", test="Is it a chore?") or
          modes.load()[0]["focus"].version != focus.version, True)
    check("a changed schedule does not", define("focus", schedule="monday") or
          modes.load()[0]["focus"].version == focus.version, True)
    (MINE / "focus.md").unlink()
    MINE.mkdir(exist_ok=True)
    spaced = MINE / "spaced.md"
    spaced.write_bytes(b"\xef\xbb\xbf---\r\nschedule: sunday\r\njudges: work\r\n---  \r\n\r\nx\r\n")
    check("a byte-order mark, Windows line ends, and spaces after the dashes are fine",
          (modes.load()[1], modes.load()[0]["spaced"].test), ([], "x"))
    spaced.unlink()
    MINE.rmdir()
    check("no folder: no problem", (sorted(modes.load()[0]), modes.load()[1]), (["phone"], []))
    target = MINE.parent / "gone"
    target.mkdir()
    _winapi.CreateJunction(str(target), str(MINE))
    target.rmdir()
    check("a folder link that leads nowhere is a problem", [str(MINE) in p for p in modes.load()[1]], [True])
    os.rmdir(MINE)
finally:
    bg.claude_agents, bg.session_address, bg.send_note = real[:3]
    if real[3] is None:
        os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
    else:
        os.environ["CLAUDE_CODE_SESSION_ID"] = real[3]


class FakeTrello:  # stands in for the trello_utils module
    def __init__(self, lists=("Unaware", "To Do", "In Progress", "Finished")):
        self.lists, self.calls = [{"id": f"id-{n}", "name": n} for n in lists], []
        self.board_labels, self.worn = [], []

    def get_trello_session(self):
        return ("k", "t")

    def get_board_lists(self, board, session):
        return self.lists

    def create_card(self, list_id, data, session):
        self.calls.append(("create", list_id, data))
        return {"id": "new", "shortUrl": "https://trello.com/c/new"}

    def add_comment(self, card, text, session):
        self.calls.append(("comment", card, text))

    def update_card(self, card, updates, session):
        self.calls.append(("update", card, updates))
        return {"shortUrl": "https://trello.com/c/old"}

    def trello_request(self, method, path, session, params=None):
        return {"idBoard": "B", "labels": [l for l in self.board_labels if l["id"] in self.worn]}

    def ensure_labels_exist(self, board, labels, session):
        self.board_labels += [{"id": f"id-{n}", "name": n} for n in labels]

    def get_board_labels(self, board, session):
        return self.board_labels

    def add_label_to_card(self, card, label, session):
        self.calls.append(("label", card, label))
        self.worn.append(label)

    def remove_label_from_card(self, card, label, session):
        self.calls.append(("unlabel", card, label))
        self.worn.remove(label)


def park(trello, *, on=None, **kw):
    now = modes.local_now()
    due = modes.local_time(on, modes.PARK_ON_HOUR) if on else now + modes.PARK_FOR
    out, real_load = io.StringIO(), modes.load_trello
    modes.load_trello = lambda: trello
    try:
        with contextlib.redirect_stdout(out):
            modes.park("the description", due, **kw)
    finally:
        modes.load_trello = real_load
    return out.getvalue()


def an_hour_out(start):
    due = datetime.datetime.fromisoformat(start.replace("Z", "+00:00"))
    ahead = due - datetime.datetime.now(datetime.timezone.utc)
    return datetime.timedelta(minutes=59) < ahead <= datetime.timedelta(hours=1)


START = "2026-11-27T00:30:15.000Z"

print("\npark --board: a new card on the working list, starting an hour from now")
t = FakeTrello()
out = park(t, board="B", name="Card name")
made = t.calls[0][2]
check("one card, created on In Progress", [c[:2] for c in t.calls], [("create", "id-In Progress")])
check("carries the name and description", (made["title"], made["description"]), ("Card name", "the description"))
check("starts an hour from now", an_hour_out(made["start"]), True)
check("prints the card link", "https://trello.com/c/new" in out, True)
t = FakeTrello(("Applied", "Identified", "Job Search Admin"))
park(t, board="B", name="n")
check("a board with intake lists uses its admin list", t.calls[0][1], "id-Job Search Admin")
t = FakeTrello()
park(t, board="B", name="n", list_name="Unaware")
check("--list wins", t.calls[0][1], "id-Unaware")
t = FakeTrello(("Backlog",))
try:
    park(t, board="B", name="n")
    refused = ""
except SystemExit as e:
    refused = str(e)
check("no usual list -> refused, naming the board's lists, nothing created",
      ("Backlog" in refused, t.calls), (True, []))

print("\npark --card: the comment first, then Start an hour out")
t = FakeTrello()
out = park(t, card="C1")
check("order", [c[0] for c in t.calls], ["comment", "update"])
check("dated comment carries the description",
      (t.calls[0][2].startswith("Parked, 20"), t.calls[0][2].endswith("\n\nthe description")),
      (True, True))
check("only Start moves, an hour out",
      (t.calls[1][1], list(t.calls[1][2]), an_hour_out(t.calls[1][2]["start"])), ("C1", ["start"], True))
check("prints the card link", "https://trello.com/c/old" in out, True)

print("\npark --on: Start at 8:00 AM local on that day")
DAY = datetime.date(2026, 12, 3)
want = modes.local_time(DAY, 8).astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
for day in (DAY, datetime.date(2026, 7, 3)):
    local = modes.local_time(day, modes.PARK_ON_HOUR)
    check(f"8:00 AM local on {day}, across daylight time", (local.date(), local.hour, local.minute), (day, 8, 0))
t = FakeTrello()
out = park(t, card="C1", on=DAY)
check("an existing card's Start", t.calls[1][2]["start"], want)
check("prints the date", "starts 2026-12-03 08:00" in out, True)
t = FakeTrello()
park(t, board="B", name="n", on=DAY)
check("a new card's Start", t.calls[0][2]["start"], want)

print("\npark: the label for work only Russell's own computer can take")
t = FakeTrello()
park(t, card="C1", laptop_only=True)
check("an existing card gets it, after it is parked", t.calls[2:], [("label", "C1", "id-Laptop only")])
park(t, card="C1", laptop_only=True)
check("a second such park leaves it", [c[0] for c in t.calls[3:]], ["comment", "update"])
park(t, card="C1")
check("a park that needs no such step takes it off", t.calls[-1], ("unlabel", "C1", "id-Laptop only"))
t = FakeTrello()
park(t, board="B", name="n", laptop_only=True)
check("a new card gets it too", t.calls[1:], [("label", "new", "id-Laptop only")])
t = FakeTrello()
t.ensure_labels_exist = lambda *a: 1 / 0
out = park(t, card="C1", laptop_only=True)
check("a label that can't be set is said, and the card is parked anyway",
      ("could not set the Laptop only label" in out, "parked: https://trello.com/c/old" in out), (True, True))

print("\nthe trello plugin's own writers keep the hour, not just the day")
trello = modes.load_trello()
requests = []
real_request = trello.trello_request
try:
    trello.trello_request = lambda method, path, session, params=None, body=None: requests.append(body) or {}
    trello.create_card("L", {"title": "n", "start": START}, ("k", "t"))
    trello.update_card("C", {"start": START}, ("k", "t"))
finally:
    trello.trello_request = real_request
check("start unchanged", [r["start"] for r in requests], [START, START])

print("\nargument checks")
desc = os.path.join(tempfile.mkdtemp(), "desc.md")
with open(desc, "w", encoding="utf-8") as f:
    f.write("d")
for name, argv in (("a mode needs a definition", ["on", "nap"]),
                   ("--board needs --name", ["park", "--board", "B", "--desc-file", desc]),
                   ("a board or a card", ["park", "--desc-file", desc]),
                   ("--on takes a YYYY-MM-DD date", ["park", "--card", "C", "--desc-file", desc, "--on", "12-3-2026"]),
                   ("--on or --mode", ["park", "--card", "C", "--desc-file", desc, "--on", "2026-12-03", "--mode", "phone"]),
                   ("--mode needs a definition", ["park", "--card", "C", "--desc-file", desc, "--mode", "nap"])):
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            modes.main(argv)
        code = 0
    except SystemExit as e:
        code = e.code
    check(name, code, 2)

print("\nhooks: the reminder runs at session start and on each prompt")
with open(os.path.join(PLUGIN, "hooks", "hooks.json"), encoding="utf-8") as f:
    hooks = json.load(f)["hooks"]
for event in ("SessionStart", "UserPromptSubmit"):
    commands = [h["command"] for group in hooks[event] for h in group["hooks"]]
    check(event, any(c.endswith('skills/modes/scripts/modes.py" remind') for c in commands), True)

if failures:
    print(f"\n{len(failures)} failure(s)")
    sys.exit(1)
print("\nall passed")
