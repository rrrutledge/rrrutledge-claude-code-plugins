# drainer nudge dates - `business_days.py` picks the day of every nudge

The part of `engine/worker-core.md` §2 to read before setting a nudge's date or staging a nudge, in a drainer item or any other drafting session.
`<skill>` is the same drainer skill folder as in worker-core: the `drainer` plugin's `skills/drainer`.

Run the form below that matches the wait, and use the day it prints.
`<date>` is the day the wait counts from: the last written message on it, unless the cadence names another day.

- **There is no wait** - the message is ready to go and no cadence, chosen day, or named day holds it: `python <skill>/scripts/business_days.py nudge-day <today> 0`.
- **The cadence sets the wait** - `python <skill>/scripts/business_days.py nudge-day <date> <days>`, with `--business` when the interval is in business days.
- **Someone chose the day to nudge** (Russell picked it, or the contact asked to be pinged then) - `python <skill>/scripts/business_days.py nudge-day <date> --on <chosen date>`.
  For a `Recurs:` occurrence, or when no message started the wait, pass the scheduled or chosen date as both `<date>` and `<chosen date>`.
- **The contact named the day they will reply or act** - `python <skill>/scripts/business_days.py nudge-day <named date> --contact-named`, passing the named day itself as `<named date>`.

When the printed day is later than today, run worker-core §2's "Check before you ask" and posting checks, and if they still lead to the nudge, stage nothing and move the item's next date to the printed day.
Record the move the way the source's CLEAR records a re-date, naming the arguments you passed, so the next check reuses them.
A message with no item behind it, or whose item's source keeps no next date, waits on a Trello card with that Start.
Other open work on the item goes ahead now, and its date moves once the nudge is all that's left.

When the printed day falls past a cutoff the nudge has to beat - a deadline someone set, an event, or the close of a stated window - bring the item to Russell with its date unchanged, and he decides what happens.
Otherwise move the date to the printed day without asking, whether the earlier day was chosen for the nudge itself or worked out from a cadence, a grace period, or your judgment of when the work should be done.
