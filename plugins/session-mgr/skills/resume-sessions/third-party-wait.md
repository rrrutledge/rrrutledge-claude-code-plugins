# Third-party wait - park the rest on a card and close

When a session's next step waits on a third party, it parks the rest of the work on a tracker card and closes in the same turn, without asking.
A third party is anyone or anything other than Russell, a session this one launched, or a named peer; a launched session or named peer is `resume-on-completion.md`'s case.

## What counts

- **An MR or PR waiting on its reviewers.**
  Russell's merge and every step after it go on the card, since none of them can start until the reviewers act.
- **A message thread, decided by who started it.**
  A reply to a conversation the other person started leaves the next move with them, so the session finishes without a card.
  A reply to someone answering an ask Russell started goes on a card, because that next move is theirs and easy to lose track of.

The card carries the deliverable's link and everything Russell comes back to, so a deliverable he hasn't seen yet still closes onto the card.

## Park and close

1. **File the card** per the `session-mgr:phone-mode` skill's "Park the work", steps 2 and 3, which say what the card holds and which card it goes on.
   The card text also names who holds the next step.
   Add `--on <YYYY-MM-DD>` to the park command, set to the day to check on or ping them, tomorrow at the earliest.
2. **Close** per "Park the work", step 4.
