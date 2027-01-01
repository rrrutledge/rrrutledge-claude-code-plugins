# Handoff Launch Patterns

Choose one of three patterns before launching a background session with this plugin's `ensure-session.py` (the launcher in [SKILL.md](SKILL.md)), based on whether the launched session is a full handover, a side quest, or a dependency.
The pattern is the launch's own flag, so the choice is made in the launch command and cannot be skipped:

| Pattern | Flag | This session afterwards |
|---|---|---|
| 1 - Hand off and exit | none | closes in the same turn |
| 2 - Launch and continue | `--keep-open` | carries on with its own work |
| 3 - Launch, close, and resume | `--resume-me` | closes paused |

The launcher records the choice, and the `Stop` hook blocks a session's turn from ending while a plain handoff (no flag) or a `--resume-me` launch is unresolved.
The session resolves it by closing, or by running the `launch_marker.py keep-open` command the launcher printed when Russell asked it to carry on.
The `Stop` hook doesn't see a launch on another computer through `desktop_launch.py`, so apply the pattern yourself: close this session after a handoff, and carry on after a side quest.
For Pattern 3 there, launch without `--resume-me`, then hand the new session your resume command by the steps in [resume-on-completion.md](../resume-sessions/resume-on-completion.md#the-steps).

**Russell talks to the launched session directly, so the launching session never stands in between.**
Every background session runs with Remote Control on (see [SKILL.md](SKILL.md)), so Russell picks up the conversation in the new session himself and needs nothing relayed back through the session that launched it.
So "Russell might not see the new session" or "I should wait to hear how it went" is never a reason to stay open: the handover is complete the moment the new session is running with its brief.

---

## Pattern 1 - Hand off and exit (the default)

Use when: the launched session takes over the work, which is what a handoff almost always means.

Launch the session, confirm it started (the launcher prints its short id), then tell Russell its title in one line and close this session with the `session-mgr:close` skill in that same turn.
When the launched session works in this session's worktree, that skill says how to leave the worktree in place first.
The launched session is the new "main" session from this point on: questions, review, and the final send all happen there.

---

## Pattern 2 - Launch and continue (side quest)

Use when: the launched session is independent work running in parallel, and this session still has its own unfinished work.

Launch the session with `--keep-open` and keep going on this session's own work.
Russell often asks for this mid-conversation ("launch a handoff for that side issue, and we'll carry on"), so a request to carry on means `--keep-open`.
No monitoring needed.
When this session's own work is done, it closes as usual; the side quest lives on in its own session.
A side quest that becomes the prerequisite of this session's next step blocks this session from that turn on, so it closes paused per the after-the-launch case in [resume-on-completion.md](../resume-sessions/resume-on-completion.md#when-this-pattern-applies-and-when-a-tracker-card-is-still-right).

---

## Pattern 3 - Launch, close, and resume on completion (dependency)

Use when: this session's next step - including a reply reporting the launched work done - can't start until the launched session finishes.
If this session has nothing left to do once the launched work finishes, it's Pattern 1 instead.

For a launch on this computer, add `--resume-me` so the launcher writes the resume instruction into the brief, then close this session paused in the same turn.
The mechanism is the skill's "Blocked on another in-flight session" section.
