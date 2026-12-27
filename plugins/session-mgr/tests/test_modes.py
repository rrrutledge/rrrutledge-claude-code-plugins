"""Tests for modes.py: each mode's switch and its reminder, the note `on` sends to the other open
sessions, and where `park` puts the work.

The switches are redirected to a temp folder, and Trello, the session scan, and delivery are stubbed.
Run directly: python plugins/session-mgr/tests/test_modes.py
"""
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
MARKER = modes.SWITCHES / "phone-mode"
ON = f"phone: on, and its test is {modes.MODES['phone']}"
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
finally:
    bg.claude_agents, bg.session_address, bg.send_note = real[:3]
    if real[3] is None:
        os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
    else:
        os.environ["CLAUDE_CODE_SESSION_ID"] = real[3]


class FakeTrello:  # stands in for the trello_utils module
    def __init__(self, lists=("Unaware", "To Do", "In Progress", "Finished")):
        self.lists, self.calls = [{"id": f"id-{n}", "name": n} for n in lists], []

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


def park(trello, **kw):
    out, real_load = io.StringIO(), modes.load_trello
    modes.load_trello = lambda: trello
    try:
        with contextlib.redirect_stdout(out):
            modes.park("the description", **kw)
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
want = modes.start_on(DAY).strftime("%Y-%m-%dT%H:%M:%S.000Z")
for day in (DAY, datetime.date(2026, 7, 3)):
    local = modes.start_on(day).astimezone()
    check(f"8:00 AM local on {day}, across daylight time", (local.date(), local.hour, local.minute), (day, 8, 0))
t = FakeTrello()
out = park(t, card="C1", on=DAY)
check("an existing card's Start", t.calls[1][2]["start"], want)
check("prints the date", "starts 2026-12-03 08:00" in out, True)
t = FakeTrello()
park(t, board="B", name="n", on=DAY)
check("a new card's Start", t.calls[0][2]["start"], want)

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
                   ("--on takes a YYYY-MM-DD date", ["park", "--card", "C", "--desc-file", desc, "--on", "12-3-2026"])):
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
