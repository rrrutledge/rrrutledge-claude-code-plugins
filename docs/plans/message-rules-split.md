# Plan: split message-rules into a short core and situation files

## Why

`plugins/document-authoring/skills/message-rules/SKILL.md` is 164k characters, about 41k tokens.
In the week of Dec 2-9 it was written into a prompt cache about 1,000 times: 104 skill loads and about 890 direct `Read` opens, most of them by the `writing-review` reviewer and by learning sessions.
That is about $72/week in direct cache writes, plus 41k tokens riding along on every later turn of each session that loaded it.

Every drafting and review session needs the rubric, so the saving comes from making what each session reads smaller.

## The shape

The rubric becomes one always-read core plus nine situation files, all in the `message-rules` skill folder:

```
skills/message-rules/
  SKILL.md                              core, read for every message
  situations/outreach-and-introductions.md
  situations/follow-ups.md
  situations/money-sponsors-partners.md
  situations/declines-setbacks-feedback.md
  situations/job-search.md
  situations/scheduling.md
  situations/groups-and-org.md
  situations/reports-and-deliverables.md
  situations/family-friends-church.md
```

The core ends on a situation index: one row per file, naming the kind of message that loads it.
A session reads the core, picks every row the message matches, and reads those files.
A plain reply to a colleague matches none and reads the core alone.

### Why by situation and not by channel

Almost every rule binds every medium, so a channel split (Slack vs. email) would cut only about 20%.
The bulk of the file is case-specific tails hung on universal rules: Brevity is 27k characters across 16 rules, and **Keep asks open and tentative** alone also carries money asks, same-day invitations, group-channel declines, and headshot requests.
Those tails apply only when the message is that kind of message, and the drafter knows which kind it is before writing a word.
So the universal rule stays in the core, stated once, and each tail moves to the file for its situation.

### How a carved-out exception stays reachable

A rule's exception lives with the rule, and a pointer reaches only a session that loads its target.
The split keeps both true with one design choice: an exception that applies only in a situation lives in that situation's file, and the core rule it narrows names the situation in a short trigger ("a follow-up has its own form: `follow-ups.md`").
The session that needs the exception is exactly the session drafting that kind of message, and that session has already loaded the file.
An exception that can fire in any message stays in the core.

## Where every rule lands

Each row is a cluster of today's rules, with today's section and line range, so the reviewer of the PR can check each one against its new home.

### Core (`SKILL.md`), target 35-40k characters

| Today's rules | Today's home |
|---|---|
| Scope, artifact-rule framing, every-medium default | preamble, lines 6-21 |
| Warm sandwich, all of it | lines 25-32 |
| Link anchoring by format, preview shows URLs, represent every person/channel/event/document, the two no-link exceptions, threaded reply drops what the reader sees | Links, lines 36-71, minus the call-offer bullet |
| One ask per message, name the need, pick the one you'd recommend and its general exceptions (reader's own convenience, someone else owns the idea, lighter fallback, accept every offer), just ask and don't pre-fill, flag a buried ask, blocked ask carries what you saw, tell them what's happening | Asks, lines 77-160, in part |
| Register: the warmth axis, warm by default, the neutral exceptions and how they turn warm, personal friend vs. professional (the core sentence; the email-greeting tail moves) | Register, lines 218-247, minus the recruiter tails |
| Brevity's opening and its universal bullets: restatement in all forms, open on the reaction, stay on subject, never repeat back, the accept-a-proposal sentence, small-favor thanks, lead with the outcome and leave the next step to them | Brevity, lines 249-293, in part |
| Keep asks open and tentative: the general rule and the presumes-the-fact recast | lines 294-310, in part |
| Holding the voice's universal bullets: keep a short message plain, warm but understated, I'll vs. we'll, never open with "Happy to", lead into a new mid-thread item, float a candidate tentatively, offer visibility, "We'll let you know", gap stated as fact, a commitment carries its own strength, the negative-mention bullet's opening rule, acknowledge their stated next step, the 👍 reaction, side-detail reassurance | lines 359-458, in part |
| Core voice's universal bullets: sign off as Russ (email) and no sign-off in chat, warm/direct/humble, banned words, partner framing, open with warmth and its universal sub-bullets, emphasis without bold, answer the question first and its exceptions, leave out internal mechanics, quoted fragments, the 1:1 greeting rules, address by name, superior by title, Japanese contacts, ellipses, apologize briefly, confirm understanding, turn an observation into a question, "let me know", the no-pressure release and its general exceptions, light appreciation and its general exceptions, short acknowledgements stand alone, hedge politely, warm exclamations, two spaces | Core voice, lines 524-683, in part |
| Emoji: the character form, the one-emoji cap, the palette table, the list of registers that reach past it (each register's detail moves with its situation) | Emoji, lines 685-708 |
| Persona chooser: the `1on1` email greeting, Reply All, email sign-off pointer, email subject, energizing close and its universal skips, react to the specific thing they shared, long-gap check-in, wrap-up of a rare exchange | Persona modes, lines 712-785, in part |
| When unsure, all of it | lines 833-836 |
| Situation index | new |

### Situation files, target 8-15k characters each

| File | Loaded when the message is | Rules it takes from today's file |
|---|---|---|
| `outreach-and-introductions.md` | a first touch, a reconnect after a long gap, a warm-intro request, an introduction, a handoff to a new contact, someone copied in or added, an invitation into something new | First-touch outreach (lines 313-329); the `outreach` persona (787-810); introduction via an intermediary (776-780); handed off to a third party (726-730); sender copies in a new person (731); adding a recipient and naming a copy-in (398-402); connecting two people in a group chat (403-404); introducing two people (405-406); courting an external party (109-110); a contact offers to connect, and hedged offers (757-766); share event news (791-793); proactive update (774); delivering a promised follow-up (775); written follow-up to a live discussion (576) |
| `follow-ups.md` | a nudge, a check-in on an open ask, a reminder | All of **Follow-up nudges** (470-522); the stalled-with-real-stakes release exception (643); the pointing-emoji and clerk-nudge emoji registers (706); same-day deliverable request (312); fast-moving thread of repeat updates (572) |
| `money-sponsors-partners.md` | anything to a sponsor or partner, or any ask involving money, billing, invoices, or a negotiation | Touchy asks and the "at the very least" floor (296-298, 307); sponsor and partner gratitude, billing, and the renewal close (656-657, 749-751); staff invoice acknowledgement (656); paying a vendor as the org (377); a decision-relevant fact still outstanding (151-155); asking an institution for your own records (111); relaying a request for personal info (112); asking an existing contributor for more (308); near-term ask gating a bigger decision (309) |
| `declines-setbacks-feedback.md` | a decline either way, bad news, a mistake of Russell's, critical feedback, a problem report, a delay | A contact declines (120-126); declining an offer (127-130); declining or partly granting a request (131-133); an ask resting on your own mistake (134-135); root cause and "fixed" (156-159); the negative-mention sub-cases (425-437); critical feedback (681-683); critique as a decline (594); give your own bad news an upside (630-631); the apology tails: chat mistake, unprepared, week-old mail, same-day scheduling gap, deferring promised work (621-629); difficult words (605-606); unconfirmed problem cause (607); a promised action finished late (341) |
| `job-search.md` | anything to a recruiter, interviewer, referrer, or contact helping with Russell's job search | Recruiter nudge, prep question, rejection feedback, referrer news (231-241); the ATS-coordinator rule (245); job-search sympathy, the "one opening that might go through" wording, interview read, job-search resource, keep-posted promise (754-759, 767) |
| `scheduling.md` | proposing, accepting, confirming, or moving a call or meeting, or a calendar invite body | The call-offer bullet and booking-link rules (59-66); timezones and "US Central" (347-351); availability for a date (352-353); an existing call (354-355); hand the invite back (356-357); same-day invitation (311); confirming a booked call (345); the `meeting-invite` persona (812-819); rescheduling apology (782) |
| `groups-and-org.md` | a channel or group post, a multi-recipient reply, a message speaking for an org Russell leads, or work handed to or reviewed with colleagues | The `announcement` persona (821-831); group greetings (602-604); multi-recipient greetings and spotlight (716-725); speak as the org and the pre-tenure gap (372-379); plan up for colleagues' OK, group-channel decline, forwarded joint opportunity, prestigious slot, "Please"/"can"/"Should we" wording (300-306); "we" for coordinating follow-up (171-173); handing a teammate a task, asking to change how something works (103-108); edits to someone's draft (140-147); route to the owner, domain experts, loop the owner in, new main contacts (274-293); AI meeting notes (466-468); a status-check nudge in a stalled thread (476-478, pointer from `follow-ups.md`); name tension with their earlier advice and the unsure-what-next exception (89-94) |
| `reports-and-deliverables.md` | a formal document, a report or status update, a handoff of a finished deliverable, or a message carrying an attachment or image | **Formal writing** and **Reports, reviews & status updates** (163-210); the attached-document rules (183-192); handing off a finished deliverable and inline images (459-465); the completed-task report's exceptions and plan wording (336-346); document a sequence (599-601); retell the record in prose (597); flag a numeric error inline (343); confirming a factual yes/no (380-383); a create-a-deliverable ask (301) |
| `family-friends-church.md` | anything to family, a personal friend, or in a church or ward role | Personal-friend greeting and fast-email detail (221-225); family and spouse sign-offs (532-533); LDS `Bro.` sign-off (531); departing ward member (534-538); family release and thanks exceptions (644, 654); clerk repeat-thanks (655); the family ❤️ and playful-beat emoji registers (704, 708); family checklist-in-a-paragraph (365, 600) |

A rule that two clusters both claim goes to the core.

### Bullets that need separating before they move

Most situation tails are their own sentence with their own bold lead-in, so they lift out whole.
These bullets each hold a core rule with tails for several situation files woven through them, so the move separates them sentence by sentence, sending each tail where the tables above place it:

- **Keep asks open and tentative** (lines 294-312): core, plus tails for money, scheduling, groups, and follow-ups.
- **Register's warm-by-default bullet** (229-241): core, plus tails for job search.
- **When specific people own the answer** (274-286): groups, plus a tail for money.
- **Energizing close** (737-751): core, plus tails for outreach, groups, reports, and money.
- **The no-pressure release** (641-644): core, plus tails for follow-ups and family.
- **Light, genuine appreciation** (645-655): core, plus tails for family and money.
- **Apologize genuinely and briefly** (621-629): core, plus tails for declines and scheduling.
- **1:1s often open with no greeting** (608-612): core, plus a tail for family and friends.

About 108 lines point at another rule by name.
Each pointer to a rule that leaves the core gets its new file named, verified by the coverage check below.

## Shrinking the text during the move

Splitting alone leaves the same 164k characters across ten files.
Three passes during the move shrink the text while keeping every rule:

1. **State each rule once.**
   Today several rules appear in two or three places in different words: the email sign-off (Core voice and the `1on1` persona), the long-gap check-in (Asks, Holding the voice, and `1on1`), the no-pressure release (Core voice, Keep asks open, and three nudge bullets), and the "replying to someone who just messaged" greeting (Register and Core voice).
   Each gets one home, and the other mentions become a pointer of a few words.
2. **Cut the cross-reference chains.**
   Many sentences carry two or three clauses like "per X under Y in Z, except where W under V applies".
   Inside one small file most of those become unnecessary, and the rest shrink to the rule's name.
3. **Drop illustrations the general statement already carries**, per `authoring-rules`' **Make the general statement carry it**, keeping the quoted Russell phrasings that are themselves the rule ("No problem ✅", "Sound OK?").

The target is about 110k characters total, down from 164k, with the core and each situation file at the targets in their headings above.

## Every consumer, updated

| Consumer | Change |
|---|---|
| `writing-review/reviewer-prompt.md` | `[MESSAGE_RULES_PATH]` becomes the core path plus a `[SITUATION_PATHS]` list; the reviewer reads the core, then each listed file, and checks the situation index itself for any situation the writer missed. |
| `writing-review/SKILL.md` | The dispatcher fills `[SITUATION_PATHS]` from the situations the drafter named. |
| `document-authoring/SKILL.md` Read step | Read the core, then every situation file the message matches; name those situations to the reviewer. |
| `document-authoring/learn-from-send.md` | The overlap search greps the whole `message-rules` folder and reads only the file it lands in; a new rule goes in the situation file it applies to, and into the core only when it binds every kind of message. |
| `send_confidence.py` learning prompt | "Files you may change" lists the `message-rules` folder. |
| `authoring-rules`, `writing-flow` | Name the core and the index in one clause each. |
| drainer `worker-core.md`, `triage.md`, `email-base.md`, `gmail-provider.md`, `slack-provider.md`; `gmail` and `message-draft` skills | Their pointers name rules (**Acknowledge with the channel's native 👍 reaction**, **When someone hands you off to a third party**); each rule keeps its bold name, so a pointer gets the file added only where the rule moved out of the core. |
| personal-ai-pod: `apply-for-job` (`outreach.md`, `warm-intro-outreach.md`, `finished-document-rules.md`) and `family-newsletter` | The same pointer check, in a follow-up PR in that repo after this one merges. |

## Keeping it small afterward

Learning sessions add a rule or two most days, which is how the file reached 164k.
Two guards ship with the split:

- **Size and index test.** A test in `plugins/document-authoring/` fails when the core passes 40k characters or a situation file passes 20k, and when the index and the `situations/` folder disagree.
  A file that outgrows its budget is the cue to compress it or split the situation.
- **New rules default to situations.** `learn-from-send.md` sends a new rule to its situation file by default, as above.

## Confirming nothing was lost and drafts don't change

1. **Coverage check, by script.**
   A one-off script extracts every bold-led rule from today's file (`git show main:...`) into a map with a destination column, filled in during the move and committed with the PR.
   It then checks that each rule's bold name, or its mapped new name, appears in its destination, and prints any rule with no home and any pointer whose named rule isn't in the file it names.
   The PR ships only with that list empty.
2. **Cold rule-by-rule review.**
   One fresh subagent per new file gets the old text of every rule mapped there plus the new file, and reports any rule that is missing, narrowed, widened, or reworded into a different meaning.
3. **Watch after merge.**
   For two weeks, compare the send-confidence log's edit distance between draft and sent text, and the share of drafts sent unedited, against the two weeks before.

## Expected savings

A typical message reads the core plus at most one or two situation files: about 50k characters, or 12-13k tokens, against 41k today.
A plain reply reads the core alone, about 9-10k tokens.
That cuts the rubric's direct cache-write cost by roughly two-thirds, about $45-50 of the $72/week, and takes about 28k tokens off every later turn of each session that loads it, which is where most of the remaining saving lands.

## Delivery

One PR in this repo carries the split, the consumer updates, the budget test, and the coverage map, with `document-authoring` bumped to `1.29.0` since every consumer's loading changes.

## Later: a rewrite around principles

Many tails apply one of a dozen underlying ideas to a single case, so a rewrite around those ideas could shrink the text much further.
It comes after the split, one situation file at a time, each in its own PR.
Each rewrite needs a check this split doesn't: every rule in the file turned into a short scenario with its right answer, which the rewritten text has to settle the same way, so a case recast as a principle still steers the draft.

## Open decision

Nine situation files is the grain this plan proposes.
Fewer, larger files (five or six) would mean fewer reads per message but more unneeded text in each; more files would cut each load further but make the index harder to match.
