# Third-party wait - park the rest on a card, or finish, and close

When a session's next step waits on a third party, it parks the rest of the work on a tracker card and closes in the same turn, without asking.
When the `trello` skill's Start test ("Ending a card") finds no ping for Russell to send, the work is finished instead: the session closes with no card.
A third party is anyone or anything other than Russell, a session this one launched, or a named peer; a launched session or named peer is `resume-on-completion.md`'s case.

## What counts

- **An MR or PR waiting on its reviewers.**
  Russell's merge and every step after it go on the card, since none of them can start until the reviewers act.
- **A message thread, decided by who started it and the Start test.**
  A reply to a conversation the other person started leaves the next move with them, so the session finishes without a card, unless the Start test finds a reminder for Russell to send about work they owe.
  A reply to someone answering an ask Russell started goes on a card when the Start test finds a ping for him to send, since that follow-up is easy to lose track of.

The card carries the deliverable's link and everything Russell comes back to, so a deliverable he hasn't seen yet still closes onto the card.

## Park and close

1. **File the card** per the `session-mgr:modes` skill's "Park the work", steps 2 and 3, which say what the card holds and which card it goes on.
   The card text also names who holds the next step.
   Give the park command `--on <YYYY-MM-DD>` in place of `--mode`, set to the day to ping them, tomorrow at the earliest.
2. **Close** per "Park the work", step 4.
