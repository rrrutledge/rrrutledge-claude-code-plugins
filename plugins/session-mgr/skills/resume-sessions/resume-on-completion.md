# Resume-on-completion - pause a blocked session and pick it up when another session answers or finishes

Use this when a session's remaining work is genuinely blocked on **another specific session, for its answer or its finished work** - a fresh session this session spawns to do that work now, or a session already doing it (a peer, or this session's own side quest) - rather than on Russell answering in this session.
The default when blocked is to launch a session to do the blocking work right away and set up the resume.
The blocked session captures how to resume itself, hands the resume instruction to that other session, and closes now.
When the other session has the answer or has finished the work, it runs the resume command and the blocked session comes back in the background with its full history to finish the rest.

Closing right away takes the blocked session off Russell's session list and, for a drainer worker, releases the drain slot it was holding, so neither sits idle during the wait.

## When this pattern applies (and when a tracker card is still right)

**The test: my next step cannot start until a session I launched, or a named peer, answers me or finishes - so I hand that session the resume command and close paused, in the same turn.**
It fires the moment it becomes true, a question sent to a peer included.
Three sessions stay open for the wait instead:

- **Own subagents or background commands running:** closing kills them.
- **Terminal session waiting on an answer:** closing kills the tab Russell is talking to it in.
- **Waiting on a peer on another computer** (`ListAgents` shows it as `on <computer>`): the resume command runs only on this computer.

A session that stays open hands over no resume command: it launches with `--keep-open` instead of `--resume-me`, and asks the other session to reply with `SendMessage`.

At the launch, a session whose own next step reports or builds on the launched work is blocked on that session from the launch on.
After the launch, once a running session's work becomes the prerequisite of this session's next step (a `--keep-open` side quest included), this session is blocked from that turn on; hand that session the resume command and close paused by the by-hand path under "The steps".
Russell's own steps that queue behind the blocking work come back with the resume, so this session closes paused with them still ahead.
A Russell-only step inside the launched session is that session's to wait on, so that session stays open for it (or parks it per `/session-mgr:modes`) and this one closes paused.
A step of his that waits on your own work, or that he puts off to later, comes back to you on its own `Russell still to do:` line in that session's report.

Reach for resume-on-completion only when a **specific, identifiable session** has the answer or the blocking work, so there is an exact session to resume against:

- **A fresh session this session spawns** to do the blocking work now, launched as a background session through session-mgr's `ensure-session.py` (a drainer worker reaches it through `<skill>/scripts/spawn-handoff.py`, per `worker-core.md` step 3).
- **A session already running, with the answer or the blocking work,** is the variant: a peer (find it with `ListAgents`), as when Russell redirects a worker to let that pre-existing session finish first, or this session's own `--keep-open` side quest.
  It gets the same resume instruction.

When the blocker is instead a **third party**, use the **tracker-card** pattern in `third-party-wait.md`.
Resume-on-completion supplements that pattern for the identifiable-session case.

## The steps

**A fresh spawn does steps 1 and 2 in the launch itself: add `--resume-me` to the `ensure-session.py` call (a drainer worker's `spawn-handoff.py` forwards it).**
The launcher appends the resume command and the "run it once this is done" instruction to the end of the brief, where the new session reads it with the Read tool (a seed line truncates on the command's quotes), then prints the remaining steps; record the paper trail (step 3) and close paused (step 4) in that same turn.
Steps 1 and 2 below are the by-hand path for a session already running, the one with the answer or the blocking work, called the peer there.

1. **Capture the resume command.**
   From inside the blocked session, via the Bash tool, run:
   ```
   python "$HOME/Dev/rrrutledge/rrrutledge-claude-code-plugins/plugins/session-mgr/skills/resume-sessions/scripts/schedule-resume.py" \
       --note-file ".tmp/resume-note-<slug>.md" --done-title "<the peer session's title>"
   ```
   It reads this session's id from `$CLAUDE_CODE_SESSION_ID` and its working directory from the current directory (override either with `--session-id` / `--cwd`), writes the wake note to `--note-file` (the cue that the wait is over), and prints the exact `python "<ensure-session.py>" --resume <guid> --cwd "<cwd>" --prompt-file "<note>"` line that brings this session back as a background session, told why it woke.
   The command carries only paths and a guid, so it drops verbatim into a message or a doc without anything mangling it.

2. **Hand that command to the peer with `SendMessage`.**
   Say what the peer must have before running it: your question's answer, or confirmation the work is done (Russell submitted / merged / confirmed - whatever "done" means for that task, his own steps included per "When this pattern applies"), then paste the command and tell the peer to write a short report to `.tmp/<slug>.report.md` in its own working directory first (its answer or what it did, where to find it, anything that differed from the ask, and any `Russell still to do:` lines, telling the peer which of his steps go on them per that section), then run the command via its Bash tool with `--report-file ".tmp/<slug>.report.md"` added, which adds the report to the note.

   When you are asking a question, do step 3 first, then send the question and the command in one message as your last act before step 4.

3. **Record a paper trail** when a Trello card tracks the work.
   Leave a dated comment on it noting the pause and naming the session you handed the resume to, and keep the card in an active list with its Start set to when to check back (see the `trello` skill).
   A terminal session that no card tracks files a backstop card for the remaining steps on the board the work belongs to, with that comment and Start, since the drainer wakes only background sessions.
   The resumed session finishes that card along with the work.

4. **Close this session now, paused**, via the **`session-mgr:close`** skill with `--pause` (a drainer worker: `python <skill>/scripts/close-session.py --pause`).
   This fires `SessionEnd` cleanly, so the session deregisters from the live-session registry rather than looking crash-interrupted.
   `--pause` stops the session instead of removing it, because a plain close deletes its worktree and the resume needs that worktree intact.

The resume carries the wake note as a follow-up prompt, so the session comes back under a new session id (the old id leaves the live-session registry), carrying the full history, and starts a turn on that note, registers that id when `SessionStart` fires, and finishes the remaining work exactly where it stopped.

## When the other session never runs the command

Once nothing a paused background session waits on can still resume it, the drainer wakes it with a note saying no answer came; `stranded_waits` in `scripts/find-orphans.py` holds the rule.

## Why this is safe against a duplicate worker (drainer)

When a drainer worker's item is a Trello card, the poller stamps that card's id into seen-state the moment it dispatches the worker.
The id stays "already seen" for as long as the card's Start date holds, and a card with a future Start is not startable, so a worker that closes under this pattern **without clearing the card**, its Start either untouched or moved to step 3's check-back date, gets no second worker dispatched onto it while the resume is pending (see `providers/trello-provider.md`, CAPTURE and DUE-CARD outcome 4).
Leave the card un-cleared: the work is not done, and the resumed session is what CLEARs it once the remaining work finishes.

The resumed session is not mistaken for a stale orphan: while it runs it appears in `claude agents --json`, which `find-orphans.py` reads for liveness, and the original session's clean self-close already deregistered it, so `find-orphans.py` leaves it asleep between close and resume ("When the other session never runs the command" covers a resume that never comes).
