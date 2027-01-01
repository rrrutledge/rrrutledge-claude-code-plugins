---
name: modes
description: "Session modes. Use on \"remote mode on/off\", \"phone mode\", \"I'm on my phone\", \"I'm back\", when waiting on Russell while a mode is on, or at a drainer browser gate."
---

# Session modes

A mode is a condition Russell is in, with a test for what suits it.
While a mode is on, work it parks goes on a Trello card whose Start brings it back later.
Some modes run on his say-so and some on the clock, and more than one can be on.

Below, `modes.py` stands for `python "${CLAUDE_PLUGIN_ROOT}/skills/modes/scripts/modes.py"`.

## Flip the switch

Run the command that matches what Russell says.

- **"Remote mode on", "phone mode on", or "I'm on my phone":** run `modes.py on remote` with a 600000 ms timeout, then tell Russell what it printed.
  When this session is itself waiting on a step the mode parks, park it next.
- **"Remote mode off", "phone mode off", or "I'm back at my computer":** run `modes.py off remote` and tell him.
  "I'm back at my computer" on a computer your instructions say he is never at means another one, so leave the mode as it is and say so.
  A card parked for remote mode alone comes up within the hour it was given.

A mode on the clock starts and ends by itself.

## What a mode parks

The test in a mode's definition file is the one definition of what that mode parks, and the file's `judges` line says what the test is asked of:

- **`judges: step`** asks it of each step the session waits on Russell for.
- **`judges: work`** asks it of the session's work as a whole.
  Work Russell has asked for since the mode came on goes ahead: he asked for it or talked about it in this conversation since then, or the brief says so.
  Work he asked for before then is judged like any other.
  A session launched for work he asked for while the mode is on needs that line in its brief.
  A brief or a note that says the mode's check already let the work through is the answer.

What every mode that is on lets through goes ahead as usual, and anything else is parked.

## Park the work

A mode being on is Russell's say-so to park and close, so run these steps without asking him.

1. **Check the modes** with `modes.py status`, which names the definition file of each mode that is on.
   When every mode is off, handle the step as usual.
2. **Write the card text** to a `.tmp/` file: what the work is and its source link, the parked step and where it happens (a URL, an app, a window), how far it got, and the next step with everything that waits on it, an item CLEAR the parked step blocks included.
   Add what the session that finishes the card needs from this one: a resume instruction this session was handed, copied whole with absolute paths, and a `Recurs:` card's current Start, which its next occurrence counts from.
   Copy each file that session needs into the main checkout's `.tmp/`, which outlives this session's worktree, and name it in the text.
3. **Put it on the card.**
   Each deliverable has one card, so a session working from a Trello card, or whose work an open card already tracks, parks that card:

   `modes.py park --mode <mode> --card <card id> --desc-file <file>`

   Work with no card gets a new one on the board it belongs to per `trello-boards.yaml` (the `trello-outreach` skill's board registry), Personal Follow-Up by default:

   `modes.py park --mode <mode> --board <board id> --name "<card name>" --desc-file <file>`

   Pass `--mode` once for each mode that parked it.
4. **Close at once when the card holds everything left to do**, in every session, one Russell is talking to included.
   When something is left for him that the card doesn't hold, tell him what it is and stay open.
   - **A drainer worker** first clears its item, once the card covers all of the item's open work (worker-core §2d), then closes per worker-core "Close silently".
     On a Trello item, the park is the CLEAR, and a CLEAR the parked step blocks waits on the card.
   - **Any other session** finishes the way its brief or worker contract names, and with `session-mgr:close` when it names none.

   A session closes the browser tabs it opened (browser-chauffeur's `chauffeur.py --close-owned`) just before it closes.
