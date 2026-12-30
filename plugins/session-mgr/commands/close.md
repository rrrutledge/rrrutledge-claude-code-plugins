---
description: Close this session in one shot - a background session stops itself, and a terminal session also closes its tab, no double "exit"
---

Close this Claude Code session the same way a drainer worker self-closes when it's done.

First, when Russell gave this session the state of a contact or task a Trello card tracks - by a screenshot, pasted text, or his own account of what happened - and the card's comments don't yet record it, write it to that card as a dated comment, per the `trello-outreach` skill's "Keep a tracked card current with what only Russell can see".
The conversation ends with the close, and the card is what a later session reads.

Then, when another session carries on in the worktree you are in, call `ExitWorktree` (a deferred tool) with action `keep`, so the close leaves that worktree in place.

Then run, via the Bash tool:

```bash
python "${CLAUDE_PLUGIN_ROOT}/skills/resume-sessions/scripts/end-session.py"
```

This fires the plugin's `SessionEnd` hooks with the real payload (so the live-session registry is cleaned up correctly), then ends the session.
A background session (a `claude --bg` session, the kind every automated launch creates) is removed with `claude rm`: it leaves `claude agents`, the worktree it made and is still in is deleted, and its conversation stays resumable.
Add `--pause` to the command (`end-session.py --pause`) when something will resume this session: it always stops instead of removing, so the worktree survives for the resume, and other sessions see this one listed as paused.
A session whose work another session has taken over is finished, so it closes without `--pause`.
A session Russell started by hand in a terminal ends by killing its hosting tab, which needs `CLAUDE_HOST_PID` from his PowerShell profile.
When the script can identify neither kind, it prints why and exits without closing anything - in that case tell the user and let them close the session normally with `exit`.

Do not narrate or summarize before running this - there's no session left to report back to once it fires.
