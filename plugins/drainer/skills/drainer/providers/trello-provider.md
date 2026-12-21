# trello provider - outreach boards (Trello API)

A provider for the **outreach** source.
The card's **Start date IS the queue**: harvested on every run like any other source, it returns the cards that are startable now, not wearing a ⛔ Blocked label, and not on a list their initiative holds.
A card is startable once its Start has arrived, or immediately when it has no Start; a future Start is the only per-card way to hold a card back - "not okay to begin until this day" - and an initiative can also hold its cards on named lists (see `trello-queue-model.md`, Initiative hold).
Start, the "work-on-it / go-live" day, decides when a card is startable (see STARTABLE-TASK MODEL), whether the card is an outreach follow-up or a task.
It rides the single schedule with no special cadence.
All Trello reads and mutations go through the **`trello`** skill's `trello_utils.py` - never the Trello REST API directly.
The credentials sit in the environment, so a raw `curl` to `api.trello.com` is tempting; it skips the shared auth, timeout, and read-after-write verification, and a raw write is blocked by the safe-compounds hook, which points back to `trello_utils`.
Implements `../engine/provider.md`; classify by `../engine/triage.md`.
id prefix: `trello-`.

How the adapter reads config (boards registry, initiative tagging, drainer knobs) and how it selects and ranks startable cards lives in the companion **`trello-queue-model.md`** - poller/adapter-facing detail a worker acting on one card never needs, since the card arrives already selected, parsed (`contacts`, `channelLabel`, `initiative`), and ranked in its item JSON.
The rest of this file is worker-facing: how to act on one card and CLEAR it.

## AUTH-GLANCE
Confirm `TRELLO_API_KEY`/`TRELLO_TOKEN` are set.
If not, tell the user to set them and stop.

## STARTABLE-TASK MODEL
The default posture is **hungry to start**: everything is startable now unless it's genuinely blocked.
Start is the one date that holds a card back or brings it up, alongside two labels + a description convention:
- **Start date = "work-on-it / go-live"** - the day the card resurfaces for a step Russell or a worker takes there (the `trello` skill's Start test, in "Ending a card").
  Queue order also reads a job application's `Posted:` line (`trello-queue-model.md`, ENUMERATE).
  A startable-now card carries **no** Start; a future Start is the only per-card way to hold a card back until a chosen day; a ⏳ Waiting card's Start is its next step's day.
- **⏳ Waiting** (label) = blocked on a **person's** reply.
  Surfaces on its Start like any card.
  Record `Waiting-for: <name> · <channel>` in the description (Phase 2's reply matcher reads it).
- **⛔ Blocked** (label) = blocked on **another card** finishing.
  Suppressed entirely (`skip_labels`) until unblocked.
  Record `Blocked-by: <upstream-shortlink>[, …]` in the description; optionally attach the upstream card for a human-visible link.
  (The `trello` skill's SKILL.md owns applying this at creation time - it's the mechanics layer every Trello write goes through.)

**Trello's native Due field ranks a card once its Start has arrived.**
The due-band rule lives in `trello-queue-model.md`.
Whether a card is in play is the ENUMERATE gate in `trello-queue-model.md`; every nudge/advance operation in this file acts on Start alone.
When rescheduling a card for any reason (nudge, hold-back, advance, a Russell-requested date change), set **Start**, not Due.

**Unblock has a push and a pull.**
When an upstream card is finished (moved to a terminal/skip list or archived), call `trello_utils.cascade_unblock(board_id, finished_card_id, session)`: it scans the board once, finds cards whose `Blocked-by:` names the finished card, and for each whose **last** blocker just cleared, strips its ⛔ label and sets **Start = today** so it surfaces on the next drain.
(Phase 2 will add a second trigger - an inbound reply resolving a ⏳ card - to this same cascade.)

The push only fires when *a worker* finishes the upstream card through this flow, and only looks within that one board - it's blind to a blocker finished any other way (Russell moving it by hand in Trello, a session that forgot the call) or living on a *different* board than the card it blocks (a task on one board blocking a card on another).
The poller adapter's `_enumerate` therefore also runs `trello_utils.sweep_unblock(board_ids, session)` **once per cycle across every board in the registry** (not per board) as a pull backstop: one combined scan that frees any card whose *every* named blocker is already done, wherever it lives.
It's a no-op when nothing needs freeing, so a blocked card is guaranteed to resurface once its blockers finish - no one has to remember to call cascade_unblock, and cross-board blocking just works.

## CAPTURE (needs-you)
The card itself is the item, and **we own it** - unlike inbound mail/Teams, the same card recurs every follow-up, so the card is a durable cache for everything needed to act.

**The card is already protected against a duplicate worker - start research directly, nothing needs claiming first.**
The poller records this card's id in seen-state the moment it dispatches this session, and every later cycle drops the card as already-seen for as long as its go-live date holds.
The go-live date is part of the id (see the id scheme in `trello-queue-model.md`), so a card whose Start moves to a date already due while this session is open (the recurring sweep, or Russell rescheduling it) comes back as a new item, and the poller forwards it here as part of this card's conversation.
**One CLEAR of the card finishes every item forwarded for it**: run CLEAR once, for this card, however many of its items this session holds.

**Leave the Start date untouched until CLEAR, or until one of DUE-CARD outcome 4's events sets a later date.**
Bumping it to "claim" the card mints a new item for this same card, which the poller forwards back into this session as a duplicate.
A later date from outcome 4 is safe, because a future Start holds the card back until that day.

**Match a decided duplicate before any research.**
The capture's "Related cards on this board" section is the board-wide search `../engine/worker-core.md` §2, "Search around before concluding", calls for.
A card under "Same item" is a candidate: open it and confirm it is this same request (the same posting, the same ask from the same person) rather than a recurrence of it or a different item sharing a name.
A confirmed **decided** card already holds the decision: post a dated comment naming and linking it, CLEAR this card the same way it went (**stop** for Abandoned), and close per worker-core §6a.
A confirmed **open** card means the work belongs on one card, the older of the two, and the newer one stops.
Carry anything new from the newer card into a dated comment on the older one, and stop the newer card with a comment linking the older.
When the newer card is this one, close the same way; when it is the other card, carry on with this one.
The "Same employer or person" cards are context for the research, showing how this employer or contact went before.
A name the section never searched (a contact in the description, another board's employer) goes into the `search_around.py` call in `../engine/worker-core.md` §2, "Search around before concluding".

Read its description + structured comments FIRST; then run INITIATIVE-LOOKUP for program context; act on that before re-discovering anything.
Write `items/<id>.json`:
`{ "id","source":"trello","triage":"needs-you","kind":"reply|work","cardId","board","list","name",`
`"start","url","contacts":[...],"channelLabel":"<Email|Teams|Slack|...>","initiative":"<slug|null>","ts":"<ISO now>" }`
Then find the relevant **thread** (email / Teams / Slack) for the contact + channel and read it to decide the move - a card's `url`/description links to one specific message, not the whole conversation, so pull full context per **that source's own SITUATIONAL-CHECK guidance** before deciding the move (the counterparty may have replied since capture, or the user's own follow-up may still be unanswered - a clarifying question left hanging turns a "ready to act" card into one blocked on the other party; don't miss that).
For **email** threads, additionally search the whole mailbox in both directions (incoming from the contact AND your sent replies) - recent messages may have been swept out of the inbox by a prior drain cycle:
- **outlook-rest / outlook-graph**: search inbox + Archive + Deleted Items (paginated) - CLEAR moves handled messages to **Archive**, and some older cleared items sit in Deleted Items, so search there too.
- **gmail**: search All Mail with no `in:` filter - CLEAR archives (not trashes), so everything is in All Mail.

Run that search in both the ISC Gmail and personal Outlook, whichever mailbox the card's link points to; the rule is `../engine/worker-core.md` §2, "Search both mailboxes", and the reporting wording is in "Search around before concluding."

A card's last comment can also point to a different channel entirely than the one it's sitting in (a "DM me your X," a "connect A with B" that's really an email intro) - see `../engine/worker-core.md` §2, "An ask can hop channels," which every worker (Trello included) already follows.

**Cache back to the card.**
Anything you learn that the next pass would otherwise re-derive - the thread deep link, the contact's role/handle, where they are in the outreach, the last message gist/date, the agreed next step - write into the card's description/comments via the `trello` skill, in a stable structured shape.
CLEAR (advance) then updates that cache.
Over time a card should carry enough that a follow-up needs almost no re-discovery.
(A dedicated card schema for this is worth designing - see the project's Trello-caching follow-up.)
For LinkedIn and anything Russell brings in himself, the card's comments are the only record; the `trello-outreach` skill's "Keep a tracked card current with what only Russell can see" says when to write them and when to ask him.

## INITIATIVE-LOOKUP
Many outreach cards share one program - the user is following up with many people to onboard them to the same initiative - so a card like "Acme Corp / Jane Doe" carries no per-card context of its own.
The initiative supplies the **content** (what the program is, why it matters, the ask); the generic STAGE-PLAYBOOK below supplies the **activity** for the card's current column.
Load once, before drafting:
1. **Take the resolved slug.**
   The item's `initiative` field (set by the adapter from the initiative-colored label, else the board default).
   Empty → no initiative; proceed as a plain card (draft from the card/thread alone, ask the user if blank).
2. **Open `initiatives/<slug>.md`** from the merged-main config repo named in your seed prompt (`../docs/architecture.md`, "Config comes from merged main, not the checked-out branch") and read its content.
   If it carries a `source:` frontmatter pointer, the content lives there instead - fetch it by shape:
   - an **http(s) URL** → a Confluence page (`*.atlassian.net/wiki`) via Atlassian MCP, or the `confluence-investigator` skill on a machine that has it (extract the numeric page id from the URL when one is needed); any other URL via plain web fetch.
   - otherwise the file body itself is the content.
     You want: what the program is, why it matters to the contact, the ask, and any role the contact plays if the initiative defines roles.
     (If the file is missing, the slug is still a useful hint - note the gap and draft from the card/thread.)
3. **Draft from content + playbook.**
   Combine the initiative content with the STAGE-PLAYBOOK intent for the card's column to ground a meaningful message - no need to ask the user what the outreach is about.
   If the content genuinely lacks something the message needs, that's a gap to fix in the initiative doc, not a question to bounce to the user every cycle.

## STAGE-PLAYBOOK (how to advance a card to the next phase)
A card's column is a starting point, not something to describe back.
For each phase the goal is to move the contact to the **next** phase: situation-check first (did they reply? did the planned step happen?), then take or draft the action that drives progression.
Every outreach board is some version of the same awareness→commitment→done funnel, so this advance logic lives here once and stays **generic**; the initiative content (INITIATIVE-LOOKUP) supplies what any given step actually involves for that program.

Map the card's column onto the nearest phase by intent - boards name and sub-divide these differently:

- **Not yet aware → aware.**
  They don't know about it.
  Action: send the first-contact intro, per **A first contact builds trust first** (`message-rules`' `situations/outreach-and-introductions.md`) when they don't know Russell yet; otherwise what it is, why it matters to them, an invite to talk.
  (Sending it advances the card.)
- **Aware → interested.**
  They've heard of it.
  Action: follow up to land a yes - answer questions, surface the benefit, ask what they need to move forward.
- **Interested → committed.**
  They want in.
  Action: nail down the concrete next step, and if the work needs scheduling, get it on a calendar.
- **Committed / scheduled → in progress.**
  A plan or date exists.
  Action: confirm it still holds and that they've started; nudge to re-confirm if it has slipped.
- **In progress → done.**
  They're working on it.
  Action: check for blockers, offer help, push toward completion.
- **Done.**
  Terminal - close the loop and thank them.
  (Usually a `skip_lists` list.)
- **Abandoned.**
  Terminal - not pursuing; no action.

Some boards insert their own steps between these (e.g. a reconciliation or review stage); treat such a column as the nearest generic phase and let the initiative doc say what that step requires.

Always situation-check before acting, then end the card the way DUE-CARD below says.

## DUE-CARD (check it, then advance it, ping, or re-date it)
This section is the one place that says what a worker does with a card whose Start has arrived, and when its Start may move later.

**A card whose Start arrives has something to do, and the worker does it.**
This holds on every board, for every card.
A card's Start is the day its work should be done.
When that day comes, the worker finds out where the work stands and moves the card forward: when the other party did their part, it takes the next step; when they didn't, it follows up with them, or finishes the card when the Start test below finds no follow-up Russell will send; and when the next step is Russell's or its own, it does or presents that step.
Finding it unfinished is expected - that is why the card came due - so "not done yet" is never a reason to wait.
Every due card ends in a step taken; outcome 4 below, whose list names every event that may move Start with nothing else done, is the one exception.

**Every Start this file sets passes the Start test** in the `trello` skill's "Ending a card" - a nudge, an advance, and each of outcome 4's events.
A card that fails it ends in outcome 1 with CLEAR's **finish**.

**Check before you decide.**
Run the checks in `../engine/worker-core.md` §2, "Check before you ask", on each thing the card is waiting on, including a hold condition written on the card.
When the ping would be about a job role, that includes the posting still being open, per the same section's **A ping about a job role also checks the posting is still open**; a closed posting ends the card in outcome 1 with no ping staged.

**A card that prepares for a dated event reaches outcome 1 once that date has passed.**
When the description names the fixed date of the event the card prepares for, and today is past that date with no later date in its comments, the event is the awaited thing and it has happened.
With no follow-up open, finish the card, naming the event and its date in the comment, and self-close per `../engine/worker-core.md` §6a.
A follow-up the event created, open in the card's comments or the contact's thread, becomes the card's next step: advance the card to it, naming the event in the comment.

Then the card ends in exactly one of these:

1. **The awaited thing happened, or the Start test finds nothing left for Russell** - advance or finish the card (CLEAR), and name in the comment what you checked and where.
2. **It didn't happen, and someone else owns the next step** - draft the ping to that person, staged for Russell per DRAFT-MODE (a channel the pod can't draft in, such as LinkedIn or a text message, stages in the chat per `document-authoring`'s **Draft text in chat**, beside the link or place); once he sends it, CLEAR's nudge sets Start to the next check under the nudge cadence below.
   That person can be an outreach contact, a ⏳ Waiting card's party, a business, a colleague, or a family member.
3. **It didn't happen, and Russell or you own the next step** - a needs-you item: a PR to review or merge, an institution login or MFA only he can do, a decision, a purchase, a call to make, an unmet hold condition, or the task itself.
   A step among these that phone mode parks (session-mgr's `/session-mgr:phone-mode`) takes outcome 4.
   Do every part you can do alone first (worker-core step 3), then present what Russell needs to do now, in order ("review and merge PR #417, then let's do the bank logins together").
   Its Start stays put, and it never self-closes through worker-core §6a.
4. **One of the listed events has set a later date that passes the Start test** - set Start to that date, and name in the comment what happened and when.
   Only an event in this list counts:
   - a reply, or an outbound from Russell, that restarts the nudge cadence (what counts is set under "Nudge cadence")
   - an out-of-office or automatic reply, counted from its return date or, when it gives none, from its own date
   - a new date from the other party, such as a rescheduled interview or a stated turnaround
   - this occurrence's work done on a `Recurs:` card
   - the card's work handed to a session this worker launched, named in the comment along with the fact that it resets Start when it finishes
   - the card's work kept by a live peer session, with the comment and check-back date set per session-mgr's `duplicate-sessions.md` step 6
   - another unanswered ask to the same contact, held under worker-core's "One active ask per person at a time", with Start set to that ask's next check
   - work phone mode parked, with the Start and comment set by session-mgr's `/session-mgr:phone-mode`
   - `business_days.py` printing a later day for the follow-up, with Start set to it, per worker-core §2's **`business_days.py` picks the day of every nudge**

**A party who hasn't replied gets a follow-up or a decision.**
On any card, silence from the party who owns the next step ends the card in outcome 1's finish when the Start test finds no follow-up Russell will send for this wait.
Otherwise it ends in outcome 2 or outcome 3, as its cadence and "When the follow-ups are spent" under Nudge cadence set, and in outcome 4 only while another ask to the same contact, or a later day printed by `business_days.py`, holds the follow-up (its held-ask and `business_days.py` bullets).

A `Recurs:` card that has fallen behind - its own records show the last completed occurrence is well past one cadence ago - says so in the result, with how far behind it is, so the backlog is visible instead of rolling forward one occurrence at a time.

## CLEAR (advance the card)
Only **after** the user confirms they sent/handled the message (the one exception to worker-core §2d's clear-early rule), advance the card via the `trello` skill.
A finish the Start test calls for sends nothing, so it CLEARs on the spot and self-closes per worker-core §6a.
- **nudge** - move the Start date to the next check, once the follow-up it waits on has gone out (DUE-CARD outcome 2) or one of DUE-CARD outcome 4's events has moved it later.
  Use the cadence below.
- **advance** - move to a later stage + set the next Start date (it progressed).
- **finish** - move to Finished + clear the Start date, per the `trello` skill's "Ending a card" (Russell's part is done).
- **stop** - move to Abandoned + clear the Start date (not pursuing).
  If a message draft was staged for this card and never sent, discard it too (e.g. `node gmail.js --delete-draft=<draft-id>` for a Gmail draft) - an abandoned card means the draft is dead weight, not a reminder to revisit.
  Each advance also posts a dated comment recording what happened, so the board reflects reality.

**The CLEAR op is the item's digest disposition.**
When a worker auto-handles a card and self-closes it (worker-core §6a), the CLEAR it performed is what the digest reports: **stop → `abandoned`**, **finish → `finished`**, **advance → `advanced`**, **nudge → `nudged`**.
Stamp that value as `disposition` on `items/<id>.json`, with the dated comment's one-liner as `dispositionReason`, before the digest `queue-add` (worker-core, "Close silently"); the digest groups the entries per `../engine/digest-core.md` step 2b.

A card reaches the digest as `nudged` only through DUE-CARD outcome 4, with what happened and the new date in the `dispositionReason`; an outcome 2 nudge follows a follow-up Russell sent, so it never self-closes.

A ⏳ Waiting card nudges and finishes the same way, under the same Start test.
Whenever a card is **finished** (moved to a terminal/skip list), fire `trello_utils.cascade_unblock(board_id, finished_card_id, session)` so any ⛔ Blocked cards waiting on it are freed on the spot, as the STARTABLE-TASK MODEL's unblock section describes.

### Recurring tasks - one card, bumped forward, never archived
A card whose description carries a **`Recurs: <cadence>`** line (e.g. `Recurs: weekly`, `Recurs: monthly`, `Recurs: every Thursday`) is a standing task, not a one-off - it resurfaces under a fresh Start date each cadence rather than ever reaching a terminal list.
This applies to any board, not just outreach: a personal to-do that repeats ("call the bank every Thursday," "back up photos monthly") gets exactly the same treatment.

On CLEAR, once the work for this occurrence is done - or launched and running on its own, as a spawned session that IS the occurrence's work - **do not** move a `Recurs:` card to Abandoned or Finished.
Instead **bump its Start date forward by the stated cadence** (same mechanism as the ordinary **nudge** op above, just driven by the card's own marker instead of a reply-cadence tier) and post the usual dated comment.
When this occurrence's Start was moved off its schedule, step forward by the cadence from the scheduled date its comment names, and set Start to the first date still ahead.
The card goes quiet until that new Start arrives, then resurfaces as a fresh drainable item - the id scheme already stamps the Start into the card's id for exactly this reason (see `trello-queue-model.md`), so this occurrence and the next one are never confused in seen-state.

**A missed occurrence is brought forward by a plain-code sweep.**
Each poller cycle, the adapter moves the Start of a `Recurs:` card whose Start is a full period or more in the past, because finishing an occurrence already moves Start.
The sweep acts silently: one dated comment on the card ("occurrence of <date> missed, moved to <date>"), no digest entry, no opt-out word.
It waits a full period before acting, so a card whose Start is the first of a period it covers retroactively keeps a period of grace.
The cadences it reads and the date math live in `scripts/recurrence.py`.

A `Recurs:` card is never `stop`ped for being "done" - completing one occurrence isn't the end of the task, only this cycle of it.
`stop` still applies if Russell explicitly says to abandon the recurring task altogether (clear the `Recurs:` line too, so it can't come back by mistake).

### Nudge cadence

Every fixed tier below counts from the last written message on that wait, from either side, in calendar days unless the tier says business days.
A contact's reply or Russell's later send restarts the count.

**The script turns the interval into a date.**
Set Start to the day `business_days.py` prints for the interval or date the rules below give, per worker-core §2's **`business_days.py` picks the day of every nudge**, and name the arguments you passed in the dated comment.

**A date that governs the wait beats the fixed tiers below.**
When a date governs the wait, follow up relative to that date instead of picking a tier:
- **Someone owes a dated step or undated work** - follow up once the miss is plain.
  When the contact named the day they will reply or act, use worker-core §2's `--contact-named` form.
  Otherwise pass the due date to `business_days.py` as `<date>` and a reasonable grace period as `<days>`.
  The due date is a deadline the step carries or, for a piece of work beyond a reply with no date named, the day you judge the work should reasonably be done.
  When they name no date but say they are doing that work now or will do it soon, set Start one or two days out, grace period included; a promise to reply stays on the tiers below.
- **Business or process gave an upper-bound estimate** ("may take up to 10 business days") - bump to a little *before* that bound, so the check-in lands inside their stated window instead of waiting for it to expire.

Otherwise, for a reply to an ask with no stated timeframe, pick the tier based on how closely the user works with the contact:

**Frequent collaborator** - someone the user works with regularly who would treat this as a normal part of their day:
- After sending → bump **3 business days**
- After 1st follow-up (no reply) → bump **1 week**

**Infrequent contact** - someone outside the user's regular workflow, or where this ask isn't part of their day job:
- After sending → bump **1 week + 1 day**
- After 1st follow-up (no reply) → bump **2 weeks**

When unsure, default to infrequent.

When the ask requires real commitment or internal approval from the contact (e.g. sponsorship money, a formal agreement), start at **2 weeks** instead of 1 - regardless of how closely the user works with them.

**A board or initiative that states its own cadence overrides the tiers, including the 2-week commitment start.**
When the card's board `purpose` (or its initiative) sets a follow-up interval, that interval is the card's cadence interval for every card there, in every rule below.

**When the follow-ups are spent.**
Once the 1st follow-up has gone unanswered past its interval, the card's follow-ups on the channel it went out on are spent.
While `document-authoring`'s **After two messages in a row go unanswered** rule leaves a channel to try, the card ends in DUE-CARD outcome 2 with a follow-up there.
Otherwise it ends in outcome 3: propose abandoning it, with one more follow-up as the alternative Russell can pick.
A board or initiative cadence that sets its own number of follow-ups spends them at that number the same way, and one that sets only an interval keeps the single follow-up; the channel switch follows the same `document-authoring` rule under either.

**Time the contact is away doesn't count - an out-of-office pauses the clock.**
The cadence measures how long the contact has had to answer, and days they spent on vacation or leave gave them none.
So count the interval from the day they return: a contact away for a whole month has had zero days, and a 1-week follow-up lands one week after they're back.
Before drafting a follow-up on a card whose follow-up rides email, search the mailbox for an out-of-office or automatic reply from that contact since the last written outbound (the email provider's SITUATIONAL-CHECK search, which covers Archive - an auto-reply is usually already triaged and archived by the time the card comes due).
When one turns up, read its return date and bump Start to that return date plus the card's cadence interval, with a dated comment naming the absence and its return date - DUE-CARD outcome 4, with nothing sent.
An auto-reply with no return date gets the full interval counted from the auto-reply's own date.

**The cadence counts from the last written message, so an emoji reaction leaves the clock running.**
A reaction counts as "seen" on any channel and from either side.
A contact's reaction to Russell's ask leaves the clock running, and so does Russell's reaction to a contact's "I'll check and get back to you".
After his own reaction, Russell's next written reply is still his first follow-up, with the card's full cadence behind it.

## JUNK-LEARNING
N/A - outreach cards are curated, not inbound noise.

## DRAFT-MODE
`message-draft` skill, in the mode matching the channel the message goes out on (`outlook` / `teams` / `slack`): the card's channel, or the one `document-authoring`'s **After two messages in a row go unanswered** picks.
A message whose channel has no mode (LinkedIn, a text message) stages its draft in the chat per `document-authoring`'s **Draft text in chat**, handed to Russell in the same message as the link or place, then compared against his screenshot of what he sent.
Before writing the body, follow the pre-draft step in `email-base.md`.
