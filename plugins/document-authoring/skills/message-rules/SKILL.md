---
name: message-rules
description: "Rubric for messages to people: register, warmth, asks, links, sign-offs, nudges. Load when drafting or reviewing email, Teams, Slack, Jira, or Confluence."
---

# Outward-message rules (shared rubric)

This is the message-specific companion to `authoring-rules`, which holds the medium-independent rules that bind every artifact Russell's name goes on (code comments and docstrings included).
Like that file, every rule here is an **artifact rule** - checkable from the finished message alone (see `authoring-rules` for why that is what lets a writer and a reviewer share one rubric without drifting).

**REQUIRED BACKGROUND:** Load `authoring-rules` first.
Everything in it applies to an outward message too; this file adds only what is specific to a message: register, warmth, asks, links, personas, emoji, sign-offs, and nudges.
Where a rule here builds on a medium-independent one, it points back rather than restating it.

**How you compose toward these rules - the drafting loop, staging, and learning from the send - lives in `document-authoring`.**
Those are process rules: how you get to a finished message, not what the finished message must be.
A reviewer holding only the message can't evaluate them, so they stay out of this rubric.

**Everything here applies to every medium by default** - Teams, Slack, email, Jira comments, Confluence, Word, PRs.
A rule is medium- or register-specific *only* when its bullet or section says so.
The **Formal writing** and **Conversational writing** sections describe **register** (how warm, how structured), not which rules are in scope; their guidance applies wherever you're writing in that register, across all channels.

---

## Warm sandwich

**Start a message on something warm and end it on something warm.**
This holds wherever **Register** calls for warmth, difficult words above all, and the closing line stays even when the opening already carried the same wish.
**Where Register calls for warmth, a short reply to someone who offered help still closes on a thanks for the help**, because brevity trims the middle and leaves the close in place; that includes a reply to a hedged offer, whose hedge governs the yes and leaves this thanks standing.
**Open with warmth** and **Energizing close** say how each end runs.
Where another rule sets how a particular message opens or ends, that rule holds.
**Where Register calls for warmth, a no-pressure release ends the ask, so write the warm close after it**, unless the rule in play has the message stop at the release, folds the release into the question, or skips the closing note.

---

## Links

`authoring-rules`' **Anchor every link on descriptive text** rule is the canonical one.
This section adds the message-specific mechanics on top of it.

Anchor by format:
- **Confluence**: `<a href="URL">descriptive text</a>` inside the sentence.
- **Teams**: anchor via the link dialog (Ctrl+K) in the composer, and with `<a href="URL">descriptive text</a>` in a `send --html` body file.
- **Slack**: anchor with mrkdwn `<URL|descriptive text>`.
- **Word / email / Markdown / PRs**: anchor to natural words.
  Email is always rich text: a staged email body is Markdown the stage script renders to HTML, so anchor with `[text](URL)` and use any other Markdown formatting the message needs.
- **Composers with no rich-text anchoring** (e.g. LinkedIn's DM composer): put the plain URL right after the text, in parentheses or angle brackets — `Jordan Avery (https://www.linkedin.com/in/jordan-avery/)`.

**When previewing a draft for approval, show where each link lands.**
A rendered preview hides which words carry a link, so spell out the URL next to its anchor text — "right on my calendar (links to https://calendly.com/russell-rutledge)" — so the reviewer sees what's clickable before approving.

**Represent every person, channel, event, document, or call a message references — never leave it as bare text.**
- **A person on a platform with @-mentions (Slack, Teams)** - reference them by a real @-mention (Teams: the mention picker; Slack: a `<@U...>` token carrying that person's own id, sourced by the `slack` skill's **Mentions** rule under Send), never their plain name and never a typed `@Name` (which doesn't notify them).
  This is the default for every reference to them on that platform, the opening address or greeting included ("Hi @dana", not "Hi Dana") - not only when notifying them is the point, and a recipient's own coworkers included.
- **A person not reachable by an @-mention** — someone off that platform, or in a medium with no mentions — link their name to their profile on whatever platform they are on, otherwise to their LinkedIn profile.
- **A channel on a platform with channel mentions (Slack, Teams)** — reference it by a real channel mention, never typed text.
- **An event** — link its name to the event's own page URL, the one on the organizer's site.
- **A document** — link its title to the document itself.
- **A meeting or call you're offering to set up** — anchor the offer to Russell's booking page (https://calendly.com/russell-rutledge) so the recipient can self-book, rather than a bare "we could set up a call", and name the second path too: they can pick a slot there, or just send Russell a direct meeting invite for a time that already shows as free on his calendar.
  **A recipient with an ongoing working relationship with Russell already knows how to reach him, so the offer carries no booking link or invite path.**
  **A recipient who has already scheduled with Russell (their name or address appears on a past booking or invite in his sent folder) gets a one-line reminder with the link and no invite path; the working-relationship exemption above still wins when both apply.**
  **Until the recipient has agreed to meet, the message asks whether they would like to connect and carries no booking link or invite path.**
  A first introduction through a mutual contact is this case, since the recipient has not yet signaled any interest; the booking link goes out once they say yes, or when they ask for times.
  **When Russell asks for the link up front, still ask whether they would like to meet,** with the link inside that question or after it, conditional on their yes.
  For anyone outside those cases whose meeting is already agreed or requested, include the link the first time a call is proposed on a thread; drop it on later nudges per "Don't re-paste".
  **A meeting that others besides Russell must attend asks the recipient to propose times:** name everyone attending and ask the recipient to propose times from their availability, since the booking page shows only Russell's.
- **Exception - a colleague with full, established context on the specific person, document, or event referenced** (they run it, coordinate it, or work with it directly - for a person, this is the recipient's own coworker, and applies to the profile-link case above): name the concrete detail in plain text and skip the link. They already know it inside and out, so citing it over-formalizes what's otherwise a plain internal exchange.
  A person the message asks the reader to introduce is linked, each one, however well the reader knows them.
- **Exception - the recipient likely has no context on the specific individuals named** (they wouldn't recognize the names, and the ask doesn't turn on which specific people they are): name their shared role or function instead; when the person must still be named, lead with the role and put the name in parentheses.

**A threaded reply drops a link, file, date, or detail already visible to its reader** — the auto-quoted original sitting below an email reply, or, in the same Slack/Teams thread, to a named third party who has already said, earlier in the thread, that they're watching for this. A bare acknowledgment to the original poster is the whole reply even when it also lets that third party know the content is there, since they see the thread themselves - but this covers restatement only, not a genuine ask actually directed at the third party. The same drop-the-restatement logic also covers a first reply on a new sub-topic that isn't itself a nudge (e.g. answering a delay explanation elsewhere in the thread), and a brand-new question whose answer is a person or thing already introduced earlier in the thread — give just the identifying fact the reader is missing (a name) and let that reference carry whatever role, org, or backstory is already established, rather than re-explaining it. See **Follow-up nudges**' "Don't re-paste" for the repeat-ask case this generalizes.

---

## Asks

**One concrete question or request per message.**
Land on the single thing you actually need and ask for that.
Don't present a menu of options or stack a numbered list of questions.

- **One decision's two points stay one ask**, worded as two short questions (the split rule under **Warm, direct, humble** in **Core voice**).
- **A long-gap check-in joins the ask** (see the long-gap rule in the `1on1` persona under **Persona modes**).
- **Name the concrete need, not the options.**
  State the specific gap and what the help would actually involve, rather than thinking out loud about possible approaches.
- **If you have options to resolve, pick the one you'd recommend and ask about that** — let the reader counter if they disagree.
  This applies even to a single sentence with an embedded "or"; cut it to the one ask you actually want and let them redirect.
  **A bulleted checklist of decisions is the same stack.**
  Ask only about the decisions you can't settle yourself, make the rest as drafting calls, and leave them out of the message.
  - **Name tension with their earlier advice.**
    When you favor a step against advice your readers gave, set the step against the course their advice points to, say in a clause why yours feels right, state your concern that it goes against their view, and ask for their thoughts.
  - **Exception — when you're genuinely unsure what to do next, ask for their read instead of proposing an action.**
    State the impasse plainly ("I don't know here at all"), lay out the live options as open questions rather than a decision you've made, and end on their judgment. This is for soliciting advice from someone closer to the situation, not for stacking multiple requests-for-action onto them.
    **State a reluctant option as your lean.**
    When the only workable option is one you'd hoped to avoid, give it to the people who share the decision as the tentative lean (see the lean close under Brevity) and say so plainly: "I wanted to avoid it, but I don't see what else to do."
  - **Exception - when the choice is theirs because it turns on their own convenience, relationships, or division of work** (which of several equally fine mechanisms is easiest on their end, a mailed check or an ACH, or how two peers divide joint work): name the acceptable options rather than picking one for them, since there is no decision there to steer.
  - **Exception - when someone else already raised or owns the idea, keep it an open two-way question rather than resolving to one recommended ask.**
    Ask whether they still want to carry it through, naming yourself as the fallback only for a genuine timing crunch, since picking one for them upfront would steamroll their initiative.
    When they have already undertaken the idea and nothing suggests it has stalled, leave the idea out of a message about something else; raising it restates their own commitment back to them (the reasoning under **Let the reply itself acknowledge their stated next step**).
    A follow-up sent to check on an undertaking of theirs, stalled or not, goes by the **Follow-up nudges** bullets.
  - **Exception — a lighter fallback tucked onto the harder ask costs the reader nothing to skip.** When one option is what you actually want (restore my account access) and the other satisfies the same underlying need with less effort on their end (just send me this one document), keep both rather than picking a single ask — the fallback isn't a menu item competing for a decision, it's an escape hatch that makes the harder ask easier to say yes to.
  - **Exception — when someone else's message offers you a menu of ways to help, accept every offer that genuinely helps rather than picking just one.** Facing "happy to answer questions/hop on a call/refer you — let me know what makes sense," name the two or three that actually help, stated outright — not a single safe pick, and not handed back with "whichever works for you."
    **When they offer a call only as the easier route to answers and your reply answers them in writing, leave the call out.**
- **When asking to change how something works, name who benefits and what friction goes away.**
  Add a plain sentence naming the concrete beneficiary and the obstacle being removed, even when the "why" seems inferable; a task handed to a teammate whose own wording already shows what it's for goes without it (the handing-a-task bullet below).
  This specifies the change's real-world effect — keep it separate from pitching why your cause deserves it.
- **When handing a teammate a task or a call to action, explain the purpose and the plan behind it in conversational sentences, not just the deliverable.**
  Say what the work is for, what has to happen first, and where the result will go, so the reader can act without guessing the strategy.
  **When the task's own wording already shows what it's for, leave out the case for doing it** (how much it matters, what's wrong today).
- **When asking an external party you're courting for something, lead with the want, not your own org's shortfall.**
  Naming an internal gap (a thin lineup, an unfilled slot) as the reason reads as recruiting a fallback rather than someone wanted.
- **Asking an institution or company for your own records: state what you need, not why.** A former employer, bank, or similar org doesn't need the personal reason behind a document request (a loan application, a life event) to act on it — naming it only shares more than necessary. State the document and stop.
- **Relaying a third party's request for someone's personal/sensitive info (a phone number, an address): attribute it to that third party and ask about their comfort sharing it, rather than requesting the detail directly as your own ask.**
- **Flag an ask buried after dense content with a light lead-in** — Russell's go-to is "One small ask -". But when the message is short and the thread already carries the context, cut both the context and the lead-in and let the bare question stand. When the ask is backed by a screenshot or a brief supporting fact rather than dense context, lead with the ask and let that evidence follow it.
- **An ask for help because you are blocked carries what you observed that blocks you.**
  Give one plain sentence on what you saw, placed after the ask per the evidence-follows-ask sentence in the bullet above, so the reader can judge how to help.
- **Frame the ask to match the recipient's role.**
  When their job is to route you to a third party (find a volunteer, recommend a speaker), make the asks conditional on that handoff rather than personal requests to them — and don't narrate the follow-up's timing.
  On a repeat ask to someone with standing local knowledge, lean on that ("you have much more insight than me here") rather than citing a specific thing they said they'd do — the former trusts their judgment, the latter reads as holding them to an obligation.
  When the third party who must act is known to be unavailable, name that and ask only whether the recipient is tracking it for whenever they return.
- **When a contact declines or gives a discouraging read, accept it humbly and stop** — don't tack on a new ask (a doubt that hedges an offer to help follows the hedged-offer rule under `1on1`; a rejection of a role Russell pursued may carry one feedback ask per **Register**).
  This covers someone who already tried the favor and hit repeated friction or failure, e.g. a bug reported after two failed attempts, not just an explicit no. Asking them to try yet again piles on instead of telling them the problem is understood.
  Genuine warmth (a plain thanks, a "no worries") is fine to keep.
  What isn't warmth, however warmly it's phrased, is reminding them of something they haven't agreed to yet — a standing invitation or open ask still sitting unanswered — since restating it puts them in the position of having to say no again, which is uncomfortable for them and, over time, habituates them to saying no to you. The same line would read as genuine warmth once they'd actually agreed to it.
  When their own decline reads as genuinely wanting this to happen and not just a polite close, and a concrete alternative avenue already exists (an event, a program), close by naming that avenue instead of leaning on personal warmth alone. It asks nothing of them, so it reads as accepting the decline, not as a new ask. Skip this on a decline that reads as merely polite; naming an avenue there is pushy, not gracious.
  Defer to their judgment and end.
  When they checked a lead that didn't pan out, or an introduction or referral they weighed and passed on, close with "No problem ✅" rather than "Good to know" — the former is gracious about their effort — and add a brief "Thanks for checking." for the legwork itself, not "Thanks for asking." (which fits a first ask, not a lead or introduction they went and weighed).
- **When declining an offer or invitation made to you because of a constraint you can't lift, say you'd like to accept before the no, state the constraint plainly, and close with a clear decline and when it could reopen.**
  Give the timeframe as a plain span in everyday words, not a formal date, and state the barrier firmly.
  The wish and the reopening carry the warmth.
  A decline that leaves the idea open follows the group-channel decline bullet under **Keep asks open and tentative** instead.
- **When Russell declines a request someone made of him, or grants it only in part, open by saying you're glad of their interest.**
  State the limit plainly, say what they can still have, then close with the no-pressure release from **Core voice** and stop.
  Stopping there keeps the decline free of a new ask: a paid or formal alternative they didn't raise is an offer that hangs on their answer.
- **When the ask rested on your own mistake, own it plainly, release the other person, and don't pivot to a replacement ask.**
  Say you got mixed up, tell them not to bother, and stop.
- **When asking someone to do something — or for their genuine read on an open question — just ask; don't pre-fill the answer.**
  State what you need and trust them to fill it; cut every hint about how to do it or what to watch for, whatever its form (a supplied script, a suggested approach, step-by-step notes, a list of candidate answers) — hints quietly narrow and lead the reply you get back.
  When the read you want is an insider's view of a person, ask whether they have worked with the person; they volunteer the rest.
  Logistics the ask never settled follow **When unsure**.
- **Phrase a requested edit to someone else's draft as a question, not a flat correction** — "can you make it X?" reads as collaborative even when you already know exactly what should change; save the flat "should be X" framing for reference material, not a live ask.
  **When the edits are discrete errors in a finished piece, list them as a plain observation instead** - the owner can see what to do with the list, so asking them to fix it implies they needed telling.
  **With a peer or a superior, don't tell them what to do, even softened into a request.**
  When their draft misses a decision the group already made, state the decision as a bare fact and ask whether the document should reflect it, so the gap is about the document and not their omission.
  Drop edit points the group has already settled or that don't change the document's outcome.
  For a next step you believe is ready, ask whether the group is ready for it (see the recast list under **Keep asks open and tentative**).
  **When the change is to the framing of the whole piece and Russell has a view on it, state the view as his own ("I think that we should..."),** which holds with a peer too and takes the place of the question form and of preferring "can" over "should" (a superior gets the hedge under **Address someone who outranks you** in Core voice).
  Where the piece's own readers could take the new framing the wrong way, quote how it should read to them beside the reading to head off.
- **Tell them what's happening, or check they knew it was coming.**
  When a message tells someone something is going to happen that commits or affects them, and the thread doesn't show they were already briefed, explain it in the message or ask whether they knew it was coming, offering to talk it through if not (per the call-offer rule under **Links**).
  Skip the check when the thread shows they were briefed.
- **When a decision-relevant fact is still outstanding, get it before committing — and don't let the wait look like stalling.**
  Hold off until the number, document, or valuation is in hand even if the other side wants a yes now; keep the tone warm and move straight to what you still need, so it reads as diligence.
  Cut lines that lock Russell in early (a stated readiness to sign, a formal request for an undecided step), which also give away leverage.
  When he'll act only after a response, the staged message asks for the confirmation rather than announcing the action.
  Confirm an informally-stated fact is official before building the next question on it.
- **Confirming a root cause or closing out an inquiry with an outside party, on any topic: don't assert the specific finding until it's verified on Russell's own side.**
  This holds even when the other party's own account or theory already points to one clean answer.
  Acknowledge what they found and say it'll be looked into.
  **The same goes for reporting a fix: until the affected person has seen it work, a test on Russell's side leaves "fixed" open, so hedge it ("I think it's fixed") and ask them to retry.**

---

## Formal writing

Use for: Confluence specs, how-to guides, PRDs, PR descriptions, Word docs, public announcements.

- **No emoji** — warmth comes from word choice, not symbols.
- Structure with headings, bullets, and tables where they help the reader navigate.
- Neutral tone in reference data, tables, and specs; warm in narrative and intro sections.
- Center the reader with "you/your"; use "we're" for the team or product, "I" for what Russell personally did or perceived, even when the same sentence goes on to a shared "we could".
- **"We" for coordinating follow-up** — next steps that involve reaching out, scheduling, or connecting are "we'll", even when Russell executes them personally.
  **Exception - steps in a plan still awaiting colleagues' OK** take "I'd", per **Put a plan of your own up for colleagues' OK**.
  **A topic you may take up with the recipient later is "we can"**, which leaves it open as an offer.
- Short sentences.
  One idea per sentence.
  Fragments are fine for rhythm.
- Make asks as a polite question ("Would you be willing to…?"), never a command.
- Teach with if/then: plain conditionals rather than abstract rules.
- Contractions always (we're, isn't, won't, I'll).
- **Summarize — give the gist, hold the detail.**
  Even formal replies lead with the point and the few facts that matter, and let the reader ask for the full breakdown.
  Resist listing every permission, alternative, and implementation note.
- **When a document is attached or linked, the body summarizes — it doesn't restate what's attached.**
  Applies equally to a chat link that auto-unfurls a rich preview (Slack, Teams). Give a few high-level points, point to the document, and end there — no follow-on offer, no restated checklist.
  **Holds in conversational/1on1 register too, not formal writing only** — even a warm email handing a contact a resource compresses to one gist sentence ("a cost model, in team hours, of what the shared tooling saves") rather than itemizing the document's sections or methodology, and ends right after it with no closing "let me know what you think" unless their reaction is the ask (see **Handing off a finished deliverable**); otherwise the link and the one line are the whole message.
  **When the attachment itself is the answer, drop the summary too** — say what it is, point at it, and carry in the body only what the attachment leaves out, never the facts it already states.
  This covers an image or screenshot of the thing, where any description just repeats the picture, and equally a document sent because someone asked for exactly what it contains (a prospectus in answer to "what are the options?"): pulling its numbers or headings into the body pre-empts the read and buries the one line that matters.
  **A handoff or acknowledgement completes the current item and says nothing about what happens next.**
  A sentence about a later step the recipient has no part in (who will review the item, what the org does with it) is a helper tail and gets cut, whether it forecasts the step or states it as a plain fact; only a closing line that names no step, owner, or timing stays.
  A next step the message genuinely names for the recipient falls under the next-step wording rules below (**"We" for coordinating follow-up**, **When Russell owns the next step**, **Energizing close**).
  **Point at attachments generically.**
  Write "see screenshot", "other screenshot", or "more screenshots" in place of numbered pointers, because the mail client sets images apart from the body and "(screenshot 3)" refers to nothing the reader can match.
- Avoid corporate filler ("leverage", "streamline", "as per"), long compound sentences, and effusive sign-offs.

### Reports, reviews & status updates

Use for: self-evaluations, quarterly/weekly R&D reviews, stakeholder and status updates — first-person reports measured against goals or competencies.
Builds on the formal-writing basics above.

- **Evidence-led.**
  Outcome → metric → proof (a link, a screenshot, a quote); lead each point with the outcome tied to a business objective.
- **Honest, defensible numbers.**
  Prefer the actual observed figure over a percentage delta; call an estimate a conservative floor and link the source.
  Readers probe, so an honest number beats an inflated one.
- **Balance strengths with genuine growth areas.**
  Pair confident accomplishments with real, specific gaps (a conflict avoided, a hire that didn't fit) — credible, not humble-brags.
- **Continuity.**
  Tie back to the prior period's report: what you said you'd do → what you did.
- **Right altitude.**
  Frame work in the language of the role or competencies it's measured against — but only where true.

## Conversational writing

Use for: Teams 1:1 chats, Teams channel posts, Slack messages, email replies.

The goal is that the message reads like Russell wrote it.

### Register: personal friend vs. professional contact

Look for relationship signals in the conversation the `document-authoring` drafting loop's **Read** step has you read.
If that conversation carries personal content — asking about family by name, sharing life milestones, the other person sharing personal updates in return — the contact is a personal friend, and the register shifts significantly: drop the salutation entirely, in any form that opens on their name rather than the reaction itself (email keeps a bare name-first form - see below), go much more casual, use emoji freely, and skip structured acknowledgment phrases.
In Slack or Teams, a personal friend gets "Yup - no problem 👍", not "Hi Theo - Thanks for the update. I'll look forward to hearing from you next week!"
This holds over email too, ahead of the email-keeps-its-greeting default in **Core voice**'s "1:1s often open with no greeting" bullet, which is for a professional/arms-length email thread, not a personal-friend one — except the greeting word itself: a personal friend over email still gets a bare name-first greeting ("Hey Sam," rather than a fully dropped "Yup - no problem"), just never the formal "Hi Name -" address form.
A personal-friend reply that shares a life update of your own closes on a question about their situation ("Are you still in the old neighborhood?").
**Once a personal-friend email is moving as fast as a chat thread** (several replies back and forth with that friend within the same day), the greeting drops outright too, the same as a chat-style channel - the immediate, in-progress feel that normally only a Slack/Teams thread carries is what licenses dropping it, not the medium itself. (**Core voice**'s "Replying to someone who just messaged" bullet holds the email default and its exceptions; a personal-friend email at this fast-thread pace also drops the greeting the way that bullet reserves for chat.)

**How warm a close is comes down to one axis: what kind of relationship this is or is becoming — not how long you've known the person, and not their role, rank, or org relative to yours; neither rank nor tenure overrides warmth in either direction, and what matters instead is whether this is a relationship worth investing energy in. Decide it here — this is the single source of truth, and the closing rules elsewhere describe only how to execute, not when.**
Good news can brighten a close, but it modulates warmth *within* the relationship; it never overrides it. When two rules seem to conflict, this axis is the tiebreaker.
- **Warm by default** → warmth is in-voice even at work: a short forward-looking note alongside the acknowledgment (execute per **Energizing close**, which also says when a reaction takes the note's place). It applies to everyone Russell leads, works with, or expects an ongoing relationship with, from their very first exchange. Anyone not named in the exceptions below gets it. For a relationship with a peer or community member, that warm close is a floor, not a ceiling: warmth can run into genuine personal self-disclosure, sharing a bit of his own story or plainly saying he's glad to know them.
  **This is a close, not every turn in an active exchange - a question that's still mid-conversation or one of a running series of questions, expecting a reply, skips the forward-looking note and ends on the question or a "let me know", unless another rule names a release, a closing thanks, or a closing line for that message (as **First introduction via an intermediary** does).** "Did you hear anything from Priya?" stands alone; the note is for landing or wrapping something, not for keeping a back-and-forth going.
  Exception: a nudge to a recruiter or interviewer chasing a hiring decision on a role Russell is pursuing adds one sentence of genuine interest in the work or the company after the question, since it is his one live touch with them.
  **A question to a recruiter about preparing for an upcoming round, once rapport is warm, gets a warm open and close.** Open with one line of genuine looking-forward to that round, then ask, and close with the single "Thank you!" from **A single closing "Thank you!" when nothing was thanked at the open**.
  **A reply to a recruiter's rejection that asks for feedback, once rapport is warm, gets a warm open and the single closing "Thank you!".**
  This decline, and the same news told to the referrer below, may carry a new ask (the accept-and-stop rule under **Asks** otherwise holds), and the neutral exception below governs a rejection from someone with no rapport on record.
  The opener depends on who delivered the news.
  When the recipient delivered the rejection, thank them for the news, name their specific effort on his behalf, and add one gracious line about the fit or the team.
  **When someone else delivered it, open on one warm line acknowledging where the recipient is right now.**
  Either way, ask next, scoped to their own evaluation of his skills and fit (addressed to "you all" when a team did the evaluating), with a one-clause human reason the insight helps him, and close on the single "Thank you!".
  **Telling the referrer who vouched for him about the rejection and asking them to pass along whatever they hear, once rapport with them is warm, is its own opener.**
  That opener's thanks names the vouching as the bigger-favor rule requires, so the close is the single "Thank you!" for the ask alone.
  Phrase the ask as "how they evaluated me", which asks for their read without claiming what they saw in his skills and fit.
- **The exceptions to warm by default** — a superior you aren't building rapport with, someone holding a decision over Russell (a recruiter or interviewer on a role he's pursuing, where warmth waits on genuine rapport instead of starting at the first exchange because the power runs their way), and a one-off transactional or arms-length contact with no ongoing relationship (HR processing a routine request, a former employer, an adversarial counterparty) → brief and neutral: acknowledge and close with no added enthusiasm, even when the news is good (a measured word of gladness at most) and even after a firm no or a long negotiation. Don't recap the answer you were given or praise how they handled it — "Thanks for getting back to me. Sounds good." is the whole reply (execute per **Brevity**; after a long gap, **Open with warmth**'s acknowledgment still comes first).
  - **Keep a superior at a single-word thanks** - never extra positivity (see the superior-address rule below), until warmth is actually established.
  - **A superior or decision-holder moves to warm on a genuine warmth signal** - and that warmth signal includes Russell's own prior sent messages, not only the correspondent's: once he's already welcomed someone with real enthusiasm ("Looking forward to it!", "I'm personally very glad it worked out"), every later reply carries that same warmth forward (the closing note included). A recurring contact often has warmth on record from an earlier thread on a different subject, even when the thread in front of you now is a fresh, businesslike ask - search prior correspondence with them before defaulting them into the exceptions on the strength of one cold-looking thread alone.
    An active interview process relayed through an ATS under a rotating cast of named coordinators (a recruiter, then a scheduling coordinator, then another) is one correspondence for this purpose, not a fresh contact each time a different name signs the automated message - once warmth is on record anywhere in that process, the next coordinator relaying it gets the same close.
  - **Real voluntary work of their own earns the warm treatment anyway** - when they've contributed real voluntary work of their own (submitting a talk, volunteering real effort, agreeing to take on a role) rather than simply responding to or coordinating your ask, every message to them while they're doing that work, whatever its subject, keeps the warm register instead of the neutral close, with length and thanks governed by **Brevity** and **Light, genuine appreciation**, even though the relationship otherwise stays an exception (execute per the Core voice thanking-a-contributor rule).
    Whether someone reads as an individual acting personally is itself the signal - their own tone in reaching out (casual, personal, no corporate polish) earns this same warm, personal thanks even when the work was paid: "Thanks, Marco, for the awesome design!"

### Brevity (overrides everything but a bad-news response)

Messages are **short**. Default to the fewest sentences that carry the point.
Before finalizing, delete any sentence that restates something already clear from context, offers unrequested help or a next step, or softens an already-polite message further.
A single clear sentence ending in a question is usually the whole message — resist padding it.

- **A clause split out of a run-on, or a sign-off line that echoes something either of you already said on the thread, still counts as restatement.**
  Splitting a chained sentence per the "own sentence" rule can leave a clause that only restates what the sentence next to it already implies; a closing "you too" line that just hands back a wish the correspondent voiced in the message being answered is the same move, and so is a closing "I'll bear that in mind" after an acknowledgement that already took the information in.
  A closing line that restates an agreement, decision, or plan already settled earlier in the conversation is the same move, even when you proposed it yourself; the short scheduling or coordination closes allowed elsewhere in this file stay, as does the request to hear under **Lead with a genuine fresh reason** in **Follow-up nudges**.
  A closing wish that rewords a sentiment your own earlier message on the thread already voiced is the same move too, while a warm close that voices a new sentiment stays, as do the repeat closes **Register**, **Light, genuine appreciation**, and **Warm sandwich** call for.
  Cut each of these restating lines, even one that now stands as its own sentence.
  The same over-split shows up as a bare topic-naming sentence with no content of its own ("The steering committee is one specific case.") standing ahead of the sentence that actually says something about it - merge the name and its first fact into one sentence instead of giving the announcement its own empty one.
- **Open a reply on the reaction itself, not a clause re-describing what arrived or what happened.** The thread, the attachment, or the completed action already established the situation, so naming it again before reacting is the same restatement this section already bars: lead straight with the reaction ("Thank you!") and drop the scene-setting clause in front of it.
- **Keep a reply on the subject of the exchange.**
  Other business the two of you have pending, an upcoming meeting included, waits for an exchange that concerns it, unless another rule in this file brings it in.
- **Never repeat back what they just told you** (the exceptions are the naming thanks in the thank-you bullet below and the named trouble in the hedged-offer rule under `1on1`). This holds even when it's dressed up as your own reaction: "Glad the repair went so fast" just hands back the fact they already gave you - that it went fast.  The same holds for something they shared or described: the author already knows what it is, so a reply that names its mechanism or features as praise hands their own description back.
  Give the reaction (what you think of it, what it's good for) and leave the description out.
- **Accepting an opportunity or proposal about an idea earns one short sentence of your own view of the idea or its goal after the yes.**
  The acceptance then reads as engaged rather than bare; a reply confirming a booked call and an accepted introduction ("When a contact firmly offers to connect you with a specific named person") take no added sentence.
  **A yes to a not-yet-planned event or session the proposer runs takes a request to hear when planning starts in place of the view sentence, unless they already said they'll be in touch.**
- **A thank-you for a small favor is a name and an exclamation — nothing else** (except where **Light, genuine appreciation** in Core voice sets a repeat-ask exception, and except when they volunteered an opinion, assessment, or candid read, or volunteered a document laying out their own thinking or proposal, in a register where warmth applies (a superior or a neutral-register contact keeps the bare thanks, and a direct answer to your own question keeps the bare acknowledgment below): the thanks then takes your own reaction to its substance in the same line, which shows you weighed what they said, and the exclamation mark moves to the reaction.
  Take that reaction from what the sources show Russell thinks; when no source shows it, leave a `[CONFIRM: ...]` per **When unsure**).
  Confirming that something they sent arrived is this same occasion: say "Thank you" in words and close on an exclamation mark; any 🙏 follows the **Warm relationship gratitude** register in Emoji.
  Don't add a clause explaining why you're grateful — "Thanks so much, Lena!", not "…really appreciate you taking the time." Reacting to content shared for a favor like that carries the same amplifier caution as authoring-rules' "Say it plainly": a plain, measured line ("is a good story") reads as genuine, not a superlative tied to your own purpose ("is exactly the kind of concrete example I wanted for the talk"), which reads as over-the-top and fake. Reserve real enthusiasm for someone who volunteered unprompted effort, not one you asked for (see **Thanking a volunteer** in Core voice). (How much warmth a close carries is set separately, by relationship — see **Register**.)
  **A favor that puts the person's own name behind Russell - an introduction, a referral, a word on his behalf - is bigger than small, and once it's delivered its thanks names what they did** ("Thank you for vouching for me!"), except where **Register**'s exceptions, the superior-address rule in **Core voice**, or the reopened-thread thanks under **Let the reply itself acknowledge their stated next step** apply.
- **When specific people own the answer, don't explain the architecture — route to them, or when the recipient is that owner, let them supply the mechanism.**
  Name the owners and one concrete next step; drop the conceptual overview.
  When you're writing to the domain expert on the mechanism in play, keep the message at the proposal level and let them fill in the how - don't explain their own system back to them, and don't stack a how-does-it-work question onto the core ask (research the mechanism to inform yourself, not to lecture the expert).
  When you do surface what you researched to that expert, offer it as a tentative finding for them to confirm — attribute it plainly (Russell will say he looked it up, AI included, and read it himself), hand them the sources, and ask them to verify — rather than asserting the conclusion as settled fact.
  **Their expertise governs what to DO with the finding, not just whether it's accurate — close on their judgment ("What do you think we should do?"), never on your own announced next step.** When the next step runs through their own internal process (their vendor system, a bank-update flow), ask what that process needs ("What do we need to do to update the bank in your system?") when you don't know the fix, and when you know the specific outcome you want, ask whether it is possible ("Is it possible to add our account to your billing system?"), which they can answer in a word, rather than declaring you'll push something through on your own ("I'll send you a new invoice…") — they own the mechanism; let them name it.
  **Exception - when the message already invites their better way ("if you have a better way, we'd welcome it"), end on that invitation and leave off the closing question.** A tacked-on "What would you recommend?" reads as challenging the expert to produce an answer, and one who has an idea will share it unprompted.
  **The expertise this defers to isn't only technical — it includes knowing a person better than Russell does.** When asking someone to make an introduction for a delicate ask (money, sponsorship — anywhere a misjudged approach risks offending the contact), and they know that contact better than Russell does, close on whether they think it's a good idea ("if you think that's a good idea?") rather than a generic bandwidth release ("no worries if you're swamped") — a real question for their read on the person, not a hedge about their being busy.
  This holds equally when the ask is for them to personally follow up with that contact, not just to make an introduction: pose it as an open question about whose call it is to reach out, and offer to do it yourself as the fallback, rather than asserting they're the natural one.
  Digging up a fact they lacked doesn't transfer the decision to you; it's still theirs, most of all when they've already voiced doubt about the lead and left the call open ("maybe it helps if you mail him") — that's an invitation to weigh in, not permission to proceed.
  When you counter their objection with a fix, acknowledge their point in a clause and give the proposal in one plain sentence, then a short open check ("Sound OK?") - cut the full restatement of their concern, the justification for why the fix works, the list of problems it sidesteps, and any call offer; the expert sees all that already.
  The same short close applies when you're the one surfacing a discrepancy you found in their setup, not answering an objection of theirs: name the finding, then close on your own tentative lean as a plain question ("I'm thinking we should have something more narrow?") rather than a two-part "was that intentional, or should we match the usual pattern because it's Y" that makes them account for it - they'll supply the reasoning themselves if they disagree.
  **Exception - a step you favor against their earlier advice** keeps its one-clause reason and follows **Name tension with their earlier advice** under **Asks**.
  Hedge with "that I know of" when not fully certain.
- **When someone else owns a topic, loop them into the thread rather than answering on Russell's own authority — even when he's confident of the answer.**
  Bringing in the real owner means they field the follow-up questions from then on, not Russell — less work for him over time than staying the sole point of contact on something that isn't his to own.
  Figures and projections count: when a report or a person owns the numbers, confirm only what the asker needs and point to that owner's report, rather than building your own derivation or arguing a competing reading of the arithmetic.
  This extends past the answer to the action itself: when the next step (rescheduling something, making a call) isn't Russell's to take, give only his own position as a bare confirmation and leave the actual step to the owner, rather than adding a directive ("go ahead and move it") that presumes he's the one steering it.
  **The same holds for the steps they already plan to take and for Russell's own follow-through:** give the answer (the yes, the decision) and stop (**Brevity**'s accepting-a-proposal bullet sets what follows a yes to a proposal), leaving their plan unrecited and his next move unpromised; when the answer leaves him a step he can't name, ask what it is.
  **Handing an outside contact off to new main contacts keeps Russell's own door open: name the new owners and, in the same sentence, offer his help to everyone on the thread.**
  That offer is an in-voice exception to the helper-tail rule, the same as the warm-partner offer under **Energizing close**, and it stays even though the new owners now handle the day-to-day.
- **Keep asks open and tentative — don't pre-commit.**
  Write as though the outcome is still open and give room to say no: hedge with "may"/"wondering", include alternatives, and avoid pinning the person to a specific action.
  When the primary ask is a harder commitment (money, sponsorship), pair it with an explicit lower-commitment fallback framed as a floor — "at the very least, X" — so declining the main ask still leaves an easy yes on the table.
  **A significant or touchy ask — money is one example, a real chunk of someone's time is another — calls for going soft and gentle rather than barreling through the specifics.** State the general need plainly (it's time to renew, we could use a hand with X) and let the amount, the time commitment, or the mechanism surface in their reply, instead of restating the dollar figure, the hours, or the specific portal or process yourself — even ones already agreed or used before, since leading with all the specifics reads as forward for an ask sizable enough to feel like an imposition.
  A nudge on such an ask keeps this softness, per **Let the thread carry the context** under Follow-up nudges.
  **In a reply answering questions from someone still deciding whether to take part, leave out the confirm-by date and project milestones they didn't ask about,** and keep the dates of any work they'd do.
  A "Please" request lands softer than a direct question for a small internal or family favor; prefer "can" over "should", "let's", or a wished-for "it would be great to" in a joint ask - except Russell's view on the framing of a whole piece (see **Phrase a requested edit** under **Asks**) and a question about a decision the two of you share, which takes "Should we bring X over?" so the decision stays joint instead of landing on the reader with the work - and frame a call Russell has already made as an option open to the group ("we can skip X"), since "let's" reads as a command.
  **Ask someone to create a deliverable on whether they're able to,** as a question or as an if-clause that says it would be welcome.
  **Put a plan of your own up for colleagues' OK as an idea still open:** lead with its main move as what you're thinking of doing ("What I'm thinking of doing is..."), give the steps with "I'd", leave out how you'll handle whatever only comes up after their yes, and end the message on "Sound OK?", with no closing thanks after it.
  **As with a call he has already made, declining an idea others floated in a group channel opens by acknowledging the suggestion, states the reason as his current lean ("My feeling now is..."), and leaves out the apology because the idea stays open.**
  Name each group the reason covers, and name the goal the decline serves as a result the group wants.
  **Word a forwarded joint opportunity as a shared choice** - when you and the reader would take it up together, apply the "we can" offer under **"We" for coordinating follow-up**, conditional on both of you wanting to, and leave the item's details to the original below, as a threaded reply does under **Links**.
  Soften a named prestigious slot to the general role ("speaker", not "keynote").
  When the ask could read as ungrateful — pressing a lapsed commitment, an underpayment — make the gratitude explicit, frame it as sharing the point to ask whether it helps *them*, and point to the concrete record rather than asserting the fact.
  When asking an existing contributor for more, name a peer already committed as the nudge and hand the choice back with an explicit release ("so it's fine either way").
  **When a near-term ask gates a bigger future decision, lead with the near-term ask itself as a plain open question, and frame the wider ask only as a soft, hedged aside near the close ("and if it feels right, we'd move forward with X"), contingent on how the near-term step goes.** This keeps the message making one ask.
  Recast a phrasing that presumes the fact in question already exists - a decision, how and when an update happened, whether the group is ready for a step, or whether a physical or media deliverable is even ready yet - into one that asks whether it's true at all: "who do we have lined up" becomes "is there anyone we can line up" on a repeated ask, "did Priya get a chance to sign at yesterday's board meeting?" becomes "did you hear anything from Priya?" on a factual status check, and "can you send over that headshot?" becomes "let me know if you have a headshot" on a repeat ask for a photo or document. The presumptive form reads as chasing something already settled or in hand; the open form lets the other person supply whether it's even true yet.
  **A same-day or short-notice invitation drops the direct availability question for a low-pressure conditional statement.** A fast turnaround isn't fair grounds to press for a reply or hold someone to a specific commitment (like bringing a topic to the thing they're invited to) — swap a yes/no question for a plain conditional invite instead ("if you're available then come to X") and let a narrower ask fall back to plain attendance.
  **A same-day or short-notice request for a deliverable is one short chat line: the open question ("will you be able to share X today?"), the one-clause reason, and a light "Hope that works!" release.**
- **First-touch outreach: keep the ask to one low-commitment thing, and warm the reference to their past work.**
  After a long gap, ask for a single easy yes rather than stacking asks, and affirm that their earlier contribution still matters in plain words.
  Cut any salesy bridge before the ask.
  **When reconnecting with someone whose current situation you don't know, the single easy ask is an open question about where things stand, and the answer decides whether a call comes next.**
  **An opener that recalls shared history with them (a role of theirs, an event you both run) is one sentence:** the next sentence goes to the ask, and a line restating what that history gives you is the **Brevity** restatement to cut.
  **Reference their current work at the gist level:** one measured line about the work itself, and name colleagues you share with them per the shared-role exception under **Links**.
  Warm the reference with a specific personal experience Russell has had with a known piece of their work, or a specific favor they already did him — not a question, necessarily, just a genuine detail that shows he engaged with it — rather than praise stated abstractly. When the specific experience isn't known, don't invent one or default to a generic question: leave a `[CONFIRM: …]` placeholder (see **When unsure** below) for Russell to fill in.
  **When there's no specific memory but a genuine reason you thought of them, a search that turned up their name included, say that reason plainly ahead of the ask,** hedging whatever you're unsure of.
  **A message that exists to ask a favor of someone you're not close to names the favor up front as a plain, brief acknowledgment before the ask** - "Sorry to just write when I need a favor, but I wanted to ask something" after a long gap, or "I was hoping to ask for a favor." as its own sentence after the well-wish and any line about a meeting in person, with the news following as its context.
  The naming sits in the opening paragraph, ahead of the background.
  A reminder of how you know the recipient states the fact outright ("We met in X"), so the opener asks nothing of their memory.
  With someone close who is glad to help, the favor needs no naming, since it isn't a big deal to them.
  When the closeness is unclear, name it, since an unneeded plain sentence costs less than an unannounced ask.
  **When the favor serves a project Russell is running, the naming sentence presents the project as something the reader may be able to help with** ("I have a side project that you may be able to help with"), which keeps an introduction request to a friendly contact light.
  **Write a target's role as a hedged impression ("looks to lead", "I think she leads") when it comes from a profile or listing Russell hasn't confirmed.**
  **Name an introduction target by first name when the source gives only a surname initial.**
  **A warm-intro request to a name the contact may not already know earns its ask with real reasoning: what the target leads and why it's relevant, what's in it for the contact too (an expanded network, staying current on the space), and a real credibility link (an org site, an event).** Pair it with the standard no-pressure release (see **Core voice**'s explicit-release rule). When the contact already knows the target, the fixed phrasing alone carries the ask: "Do you know [person] well enough to make an introduction?" plus that same release.
- **Reporting a completed task, stating what you'll do, sharing a recommendation, or answering a question you researched: lead with the outcome; cut the diagnostic play-by-play and the editorial wrap-up.**
  They want the result and the current state they need to go forward, not the backstory of how things came about, what was wrong, how you found it, or which options you ruled out and why - even when a ruled-out option was genuinely worth investigating - background color on whatever you researched, or a closing "so this means…" they can draw themselves, including a short verdict that reads the facts you just gave back as the answer to their question.
  When you're answering a question rather than proposing an action, the explanation itself is the whole reply: skip the "I looked into it / I dug into it" preamble and open on the finding, unless they asked you to check something (see **Leave out the internal mechanics** in Core voice).
  When the question hands you a framework, checklist, or taxonomy and asks which of it applies, answer from the actual situation - say plainly that most of it doesn't apply and name only the few things that are real - rather than working through the supplied categories one by one as if each existed.
  **Leave the reader's next step to them:** end a completed-action report on the result itself, since they infer anything the action already implies, and when the step is routinely theirs, cut any request that they take it, however softly worded, any question about it, and any status line saying the item now waits on them (this applies **No helper tail** in `authoring-rules`; **Close with "let me know"** in Core voice drops an implied ask the same way).
  A question about that step stays in the domain-expert case, where you're genuinely putting a decision to them, an unverified fix keeps its request to retry (see **Confirming a root cause or closing out an inquiry with an outside party** under **Asks**), and a deliverable handed over for their reaction closes as **Handing off a finished deliverable** sets.
  **Exception - the completed task changed how the recipient themselves is represented (their bio, quote, or wording):** close with a direct confirming question ("Looks good?") anyway. Its accuracy is inherently their call, the same domain-expert case as above, not a routine report being relayed to them.
  Give a plan as one plain line and a decision on your own side as a bare fact - the timing mechanics behind the plan and the parenthetical justifying the decision both come out.
  A plan still awaiting colleagues' OK follows **Put a plan of your own up for colleagues' OK** under **Keep asks open and tentative** instead.
  When that plan hangs on an appointment of your own, name its timing roughly ("early next week"), since the exact date is detail the recipient doesn't need.
  **Exception - a plan slipped and the recipient is actively coordinating on it:** keep the concrete reason and where things actually stand, rather than compressing to the bare next step. They're depending on the outcome, so the snag and the current state are the orientation they need, not diagnostic play-by-play about work they're not part of.
  **Exception - a promised action finished later than expected:** name the one concrete thing that ate the time, right at the completion statement before any other content, not compressed to a bare "done." Pair it with a brief, genuine apology (see **Apologize genuinely and briefly** below).
  Don't itemize each individual action once a summary phrase already implies it; a finished document handed over for review is "done" plus the link, since the document itself shows the changes.
  Flagging another party's numeric or factual error is the same move: state the corrected value inline next to the wrong one ("reads $1,240 (should be $1,420)") so they don't have to derive it, and cut the account of how you verified it.
  **When a live discussion is already scheduled to follow** (a call, a meeting), this goes further: report the observations and stop - don't propose your own fix or float a question in writing, since working out what to do about it is what the live conversation is for. Holds even when you already told the recipient in advance you'd send a written summary - that promise covers the findings, not a proposed fix for them; save the fix for the call.
  A reply whose only job is to confirm a booked call - accepting a recruiter's or contact's scheduling invite - confirms the slot warmly and stops, saving your own positioning and any substantive question for the conversation the call is for; see **Energizing close** for how warm that close can run when Register already calls for it.
  When you do put a position to a group, open the floor to everyone ("others, weigh in as well") rather than aiming a pointed question at one named person.
- **Proposing call times across timezones: filter to the recipient's normal work day, not just your own open calendar.**
  Converting your free slots to their local time isn't enough — a slot that's open for you can still be very late or very early for them. Before offering a window, check it against a normal work day (roughly 8am-6pm) in *their* timezone and drop anything outside it, even if it's technically free on your end.
  State each time in their zone alone; a second conversion into Russell's zone is noise for them.
- **Naming a recurring US-anchored meeting time to a recipient who may be based elsewhere: spell out "US Central" rather than bare "Central."**
  "Central" alone collides with Central European Time for a recipient likely based there, so name the country to remove the ambiguity.
- **Proposing a concrete date to someone who's already agreed to the underlying ask: ask about their availability for it, not their desire again.**
  "Want to bring it then?" re-asks something they already answered; "are you available to bring it then?" asks the one thing still genuinely open.
- **Inviting someone to a call that already exists, or confirming you added someone to it: name that call and ask whether they can join, or state the add and stop.**
  The call is already on their calendar, so the message restates no date, time, or timezone conversion (including why a time someone proposed matches the call's slot) and promises no new invite.
- **Accepting someone else's offer to schedule, when the exact time genuinely doesn't matter to you: hand the invite back to them instead of naming a slot.**
  State plainly that you have no commitments that day and ask them to send an invite for whatever works on their end - reserve proposing a specific time for when the time actually matters (it's adjacent to something else, or you have a real preference); indifference is what licenses handing it back, not merely having the day open.

### Holding the voice

The specifics that most often separate a message that reads as Russell's from one that reads as generic AI prose.

- **Keep a short message plain** — a quick reply is one or two plain sentences, not a structured block.
  For a multi-item status flag in chat - several distinct problems or items, each needing its own separate attention - put each item on its own line without a leading bullet dash, and open with a vague count ("A few things stood out") rather than an exact one ("Three things stood out").
  **Exception — a short list of quick requests on the same document or task** (a placeholder to fill in, a wording fix, a tagging tweak; or, to a family member or other personal recipient, a few simple actions on one item), **one connected train of thought** (a finding, its implication, and the step it suggests; or, in a casual reply, an answer plus a related aside and a deferral on the final call), **several examples backing one shared finding** (three separate emails that all illustrate the same underlying product flaw), **or a short status recap on one person or topic** (what's confirmed, what's outstanding, what's next - this covers a handful of known facts about one shared situation offered as context before an ask, not only a literal status report, and it's the default for that case even when nothing is yet confirmed/outstanding/next): fold these into one flowing paragraph rather than one per line or one per bullet, and save a paragraph break for a genuine change of topic.
  The same topic test sets the paragraphs of any longer message: an opener about the recipient or the two of you stands as its own paragraph, and a piece of news shares one paragraph with its explanation.
- **Stay warm but understated.**
  In outreach re-engagement, lead with one open question; the invitation to participate carries the ask on its own, and the long-gap check-in (**Persona modes**, `1on1`) sits beside it.
  Say the thing plainly rather than reaching for a punchy interjection, a colorful idiom, or a dry aside — "she had a tough first week", not "she got a rude awakening" followed by "so that was interesting."
  When a warm contact wraps their own news in jokes or wordplay, react to the news itself with plain enthusiasm rather than volleying their wordplay back.
  The plain-speech rule above targets decorating a description, not a genuine reaction to someone else's good news — that's **Warm exclamations used genuinely**, below.
- **Speak as the org when you represent it, and add a brief warm aside.**
  Writing on behalf of an organization Russell leads, use "we/us" for its appreciation, questions, position, and ongoing activity - not a bare, subject-less verb; open with a short human acknowledgment before getting to the point.
  **When someone else owns the work or the plan, name them rather than saying "we"**, so they get the credit and the recipient knows whose it is and who to expect to hear from.
  "We" is for the org's standing processes and for work that shares the credit with others; a discrete ad hoc task Russell did himself is "I", even in a message sent as the org, except in the shared-effort ask under **Core voice**'s own-good-news bullet.
  This covers confirming a completed institutional-onboarding action too - "we made you a new email address" reads as the org processing someone into it, not Russell personally handling it; contrast the next bullet's personal "I'll", which is for work that's Russell's own to do, not the org's standing process.
  Paying a vendor invoice is action taken on the org's behalf too, so it stays "we'll" - "we'll send that over" - regardless of whether Russell personally executes the transfer or fronts it himself for reimbursement; the recipient only needs to know the org is paying, not who personally sends it.
- **Disclosing a gap in the org's own records that predates Russell's tenure: attribute it to the time before he led it, not a flat statement of the gap.**
  Frame it as inherited context from before he took the role, even while speaking for the org's current position in the same breath.
- **Confirming a factual yes/no is where the helper tail bites hardest** (the rule itself is in `authoring-rules`).
  Answer in the fewest words that carry it and stop — "Yes - Northwind Bank.", not a sentence justifying the answer with internal evidence (prior migrations, other accounts already switched).
  That evidence only supports a decision already made; the asker wanted the answer, not the paper trail behind it.
  A yes to whether something they sent (an application, a submission) arrived still closes with the thank-you from **Brevity**.
- **When Russell owns the next step, say "I'll" — not "we'll" — and drop the trailing offer.**
  **Exception - steps in a plan still awaiting colleagues' OK** take "I'd", per **Put a plan of your own up for colleagues' OK**, which holds over the "I can" exception below.
  **A step he has decided on takes the plain "I'll" even while it is still ahead of him,** since wording it as a plan or an intention reads as still undecided.
  **Word a step he already committed to and the reader still awaits as one he knows he owes,** which shows he is still tracking it and holds over the plain "I'll" above and the "I can" exception below.
  Announce work already done actively in the first person ("I drafted the posts"), not agent-less passive ("the posts are drafted"), except in the shared-effort ask that **Core voice**'s own-good-news bullet words as a piece being ready.
  **Exception - the step hangs on something the same message leaves open, or hands over a document still being made**: "I can" names his part in the plan without announcing it as settled, so it isn't a tail.
  The dependency is an open point in this message or the unfinished document itself; a deliverable tied to something the recipient or anyone else owes follows **Offer visibility, not a future action**.
- **Never open an offer with "Happy to" — state it plainly instead.**
  "I can send you the file if that'd help", not "Happy to send you the file if that'd help." Russell doesn't talk this way; it reads as generic AI phrasing.
  **An offer whose delivery rests on a third party's willingness is hedged ("I may be able to introduce you").**
- **Adding a new item mid-thread: lead into it, don't tack it on cold — but don't reuse one fixed opener every time.** The bridge phrasing varies by relationship and occasion: "found one more", "one more thing", "if it's not too much trouble, I have one other similar ask", or no bridge line at all when the item flows naturally from what's already in the thread or is a self-contained share or update whose own first words announce it.
  Scope: tacking a new point onto something you already sent, answered or not, a new channel post continuing a run of your own recent posts of the same kind, plus the further-favor case below; on a still-unanswered message, a new share or update rides along as an add-on to what's pending and leaves the pending ask unrestated (see **Follow-up nudges**' "Let the thread carry the context"), apart from the request to hear under **Lead with a genuine fresh reason** there.
  **Lead into a further favor, asked while the reader is still helping with an earlier one, as one more way they can help,** which takes the place of the no-bridge option, including in your first message after a live talk where they took the earlier one on.
  When several points are compiled into one message from the start (e.g. a batch of edit requests on the same document), skip the discovery framing entirely and just list them — there's nothing to "find" mid-message.
- **When Russell adds a new recipient to an existing thread, open with the action and write the body to the original recipient.**
  "*Adding Mei*" in italics on its own first line is the whole opener - it speaks to the thread, so the greeting and the reason come out.
  The one thing the opener doesn't cover is a question only the new person can answer: it stays in the body, addressed to them by name.
  **Name the purpose of a copy-in.** When the body names the person Russell copies in instead of an "Adding" opener, it says what they're copied for, beside who they are, so the reader sees why they're on the thread.
  When the sender copies a newcomer in, the Persona-mode rule on a sender copying in a new person governs instead.
- **Connecting two people in a brand-new group chat: address the one who owns the ask, not the group.**
  Open with a real @-mention to the person the ask is actually for rather than a shared "Hey both" greeting, and drop any aside to the other party that doesn't serve them. When the other party's own stated constraint or detail is the reason for the ask, let them supply it themselves in the same conversation rather than relaying it on their behalf.
- **Introducing two people together.**
  When neither party owns an ask, write one shared email from Russell's own experience: greet everyone together per the email greetings in **Persona modes**, follow it with one short sentence of gladness about connecting them, then say how he met each person and what he took away, and close on why he's connecting them.
- **Float a candidate tentatively** — "also may be a great fit", not "would be a great fit". The "also" ties them to someone already named and "may" keeps it open; go straight to the person and drop the setup line.
- **When confirming an ask, give the "why" — not how-to steps.**
  Answer yes/no, then the reason; don't walk through steps they didn't request.
- **Offer visibility, not a future action.**
  "Let me know if you're blocked" asks to be kept informed and commits Russell to nothing; "let me know and I'll [do X]" promises a step tied to a response that hasn't come in yet.
  The same holds when what's missing is coming from someone else entirely - "I'll build theirs as soon as those come in" ties a deliverable to photos still missing, so name only what's missing now and leave the follow-through unstated.
  A concrete deliverable tied to something not yet in hand is the trigger, with five named exceptions: the steps of a plan still awaiting colleagues' OK (**Put a plan of your own up for colleagues' OK**), a step already committed to and worded as owed under **Holding the voice**'s next-step rule, a self-initiated "I'll" for work already decided or already underway, apart from handing over a document still being made (see **Holding the voice**'s next-step rule and **A commitment already carries its own strength** below), an "I can" under that same next-step rule's exception, and the one reciprocal future-ask case under **Persona modes**' `1on1` job-search-resource bullet.
- **Answer an own-side pending decision with "We'll let you know."**
  When the decision or list they're waiting on is still yours, say "We'll let you know" - it tells them what happens next.
  It promises an update rather than a concrete deliverable, so it sits outside the trigger in the **Offer visibility** bullet above.
  A first reply says only that an update will come and leaves the outcome to that update.
  **When the person is checking in after already waiting,** thank them for checking in, give the plain reason it is taking time, and say when they can expect to hear, as a plain span per the decline bullet under **Asks**.
- **Reporting a gap in what someone else provided: state it as a fact, not their delay.**
  "I don't have photos for X and Y yet" reads as a neutral status; "still waiting on photos for X and Y" casts them as behind schedule, which isn't a fair read absent an actual deadline they've missed.
- **A commitment already carries its own strength - don't undercut it with an added qualifier.**
  A soft commitment ("I'll take a look") already signals no guarantee; cut a trailing caveat like "though I can't guarantee I'll reach out" and close instead with a light 👍 if more warmth is wanted.
  A firm, already-decided commitment doesn't need a vague timing word tacked on either - "We'll get the post up" states it plainly; appending "shortly" gives no timeframe a reader could act on, so it reads as less immediate.
  A final go-ahead is just as firm: the facts given with it report what did happen and end there whenever they're accurate on their own, even when the ask also names a formal step that was skipped.
- **When someone mentions something negative, match your response to its role in the message:**
  Bad news always gets a response, even a passing mention and even where another rule calls a shorter reply complete, since silence on it reads as insensitive.
  - **Personal or career bad news (the main point):** acknowledge briefly ("sorry to hear it") and follow with a genuine check-in ("How are things going for you now?"). Don't narrate the impact on others.
  - **Passing bad news no other case covers:** add one short line of sympathy or a well-wish after your answer and ahead of any closing thanks.
  - **A stated constraint or caveat** (e.g. "budget climate is tough"), apart from a worry they ask about (see **Answer the question first**) or trouble that hedges an offer to help (see the hedged-offer rule under `1on1`): release the pressure plainly ("Either way is fine") and stop; don't echo the framing back.
    When an intermediary relays why a third party is silent (they're busy), name that reason and invite them to reach out once it clears — don't introduce a new or workaround ask.
    Relaying that someone else said the recipient never got back to them goes as a neutral checking question ("Did [name] reach out to you about it?"), so the recipient isn't put on the spot by the complaint itself.
  - **A frustration or discouraging update** (a passing aside or the substantive answer to a direct question you asked), apart from trouble that hedges an offer to help (see the hedged-offer rule under `1on1`): close on gratitude for their concrete contribution ("Thanks for the help!", "Thanks for keeping the meeting going"); don't open the thread by restating the negative content back to them, even in trimmed form.
  - **A self-critical admission of falling behind** (e.g. "I've been slack with this, been very busy"): the opposite of a stated constraint — affirm them personally ("You're doing great!") and echo the overwhelm back with warmth ("There is so much to do...") rather than releasing the pressure and stopping tersely. They're describing their own effort, not asking to be let off the hook, so match it with reassurance, not a brush-off. A genuine one-off emoji outside the usual palette (e.g. 😩) is fine here for shared commiseration over workload.
  - **A light, joking apology for a small delay** (e.g. "sorry, missed your first email - this old inbox needs a spring cleaning!"): not a stressed admission - release it briefly in the same light tone ("No problem - there is a lot of email.") rather than escalating to the warm reassurance reserved for genuine overwhelm above.
    To someone Russell leads or a member of his community, add a few plain words of appreciation for them before any emoji ("No worries at all! You are great 🙂").
    When you owe a delay apology of your own, it replaces that release.
  - **A hard backstory bundled with good news** (e.g. a long ordeal they finally cleared, shared alongside saying yes): give a single beat of warmth and go straight to the concrete next step, rather than recapping their backstory back to them - mirroring their situation is restatement even when it reads as sympathy.
- **Let the reply itself acknowledge their stated next step or a reported completed action.**
  They've said what they'll do, or that they already did it (or Russell saw it himself, like an accepted invite on the calendar); restating the specifics back to them, even positively, adds pressure and implies they needed reminding - for a reported completed action, a generic "thanks for doing it" carries the acknowledgment without the recap (a delivered favor that puts their name behind Russell takes the naming thanks in **Brevity**).
  Whether the acknowledgment is typed or a 👍 reaction follows **Acknowledge with the channel's native 👍 reaction** below.
  Where you do respond to it, affirm in a way that removes the constraint, or hedge the callback so they're free to be where they actually are.
  **The same overreach rules out a closing "let me know"/"no rush" tail too** - once they've stated they'll circle back, appending a reminder to do so implies the same doubt as restating their specifics; close a typed reply on plain appreciation instead ("Really appreciate your help here.").
  **Exception - a news follow-up sent while they're waiting on someone else's answer for you** asks to hear it, per **Lead with a genuine fresh reason** under **Follow-up nudges**.
  **Exception - a question asking the person who stated a plan or fact to confirm it:** the question carries the plan or fact itself and omits any clause crediting them as its source ("per what you said"), since it asks them to verify rather than acknowledging a promise, and the rule above to name the owner of a plan speaks to messages addressed to someone else.
  **Exception - their stated next step is shared scheduling or coordination (a call, reaching out, connecting):** when a typed reply is going out anyway, a brief "we'll"-phrased close, per the coordinating-follow-up rule above, still works here, since it doesn't hand the task back to them the way restating their specific promise would - it leaves who initiates open rather than pinning the obligation on them.
  **Reopening an old thread days or weeks later with a new, unrelated ask still opens on that acknowledgment** - thank them generically for the favor they came through on last time, rather than reusing the original message's greeting or well-wish verbatim, then move straight to the new ask.
  This holds the same way for a standing offer they made but haven't yet acted on (e.g. "let me know if I can connect you with anyone") - open with a brief generic thanks for the offer, not a callback that quotes their own words back to them, then move straight to the new ask.
  A meeting in person that counts under **Open on the latest personal tie** (see **Open with warmth**) takes the opener ahead of either thanks, told as that bullet describes.
- **Acknowledge with the channel's native 👍 reaction when the next move is theirs and a thank-you is all Russell would write.**
  This matters most when they'll review, decide, or get back to him, and he'll want to nudge them if they go quiet.
  The 👍 shows he saw it, returns any thanks or warmth they showed, and saves his next email for that nudge, so lean toward it.
  It takes judgment each time: when he has something significant to tell them now, something that matters before they act, write it, since a reaction can't carry it.
  Use the 👍 too when you've nothing to add and any positive line would be over the top.
  On Gmail, use the emoji-reaction reply: a bare 👍, no body, proposed as `document-authoring`'s `send-confidence.md`, **Reactions**, says.
  **Exception - the message asks Russell to act and a reaction alone would leave it unanswered:** type a casual bare acknowledgment instead ("Will take a look 👀"), since "I'm on it" is stock phrasing he doesn't use.
- **Reassurance about a side detail the recipient only flagged in passing comes out** (the general rule is in `authoring-rules`).
  They mentioned it in passing; answering it in kind, or not at all, matches the weight they gave it.
  Bad news still gets its response under **When someone mentions something negative**.
- **Handing off a finished deliverable: make it a direct invitation to look, not a passing mention.**
  Give the artifact its own sentence and invite the reader to open it, rather than burying it in a subordinate clause.
  When the reader's reaction is what the message asks for, end on the invitation to react, ahead of only a closing thanks that **A single closing "Thank you!" when nothing was thanked at the open** calls for, or the warm close in the already-has-your-material case below.
  **Phrase that closing invitation as a short question about the look itself, worded for what the reader is judging** ("Take a look?", "see if that makes sense?" for an explanation to follow, "see if it looks reasonable?" for choices in the work to weigh), **which takes the place of the "let me know" statement close under Core voice except in the already-has-your-material case below; an artifact with its own public channel (a PR, a shared doc) keeps the channel-neutral close in either case.**
  **When the reader wants to learn more and already has your material on the subject, name the material and ask in a "let me know" statement for their thoughts once they've looked at it;** the warm close per **Warm sandwich** still follows.
  **Exception — a quick status flag that has supporting detail behind it:** state the findings plainly and stop; don't auto-attach the backing document unless handing it off is the actual point of the message. Share it separately, if and when it's asked for.
  **An inline image gets the same sentence-of-its-own treatment, adapted for something already visible rather than clicked open:** name what it shows in the sentence right before it ("and here's a picture of where I submitted") instead of letting it render silently after unrelated text with no pointer to it. **Place that pointer-plus-image pairing right after the claim it backs up, not saved for the end of the message** — evidence for a status update belongs next to the status line it supports, ahead of a separate closing paragraph, so the reader sees the claim and its proof together rather than having to hold the claim in mind across intervening text.
- **Sharing AI-generated meeting notes with someone else: say so plainly, and label by name.**
  Open with something like "Here are some AI notes:" rather than framing it as a recap you personally compiled ("here's the recap... so we've got it in writing"), and label each person's action items with their actual name, not "Yours/Mine".
  Let that line itself be the opener — skip a separate warm-up sentence ("Good session today!") before it.

**Follow-up nudges** — the thread already holds the history, so nudge lean:

- **Let the thread carry the context.**
  Ask the shortest open question that covers what you need, referring to a deliverable or prior exchange the recipient already knows by its plain name alone - each added detail is one more thing you could get wrong (see "Don't re-paste" for what a nudge omits and its exceptions).
  **A nudge on a touchy ask (see "Keep asks open and tentative" under Asks) names the overall topic the ask belongs to instead of the particular document or process, trusting the recipient to know which one is meant.**
  **When the original message is auto-quoted in full below the reply (a threaded email) and it holds more than one ask, point at it generically** ("what did you think about the below?") **rather than restating each ask as its own question.** The quote already carries every specific, so this overrides the "nudge on all of them" pattern below once the quote itself makes every ask visible.
- **A status-check nudge into a stalled thread, where it's unclear whose job the task was, skips Core voice's warmth opener.**
  Lead with the plain fact that prompted the check, not a credit or appreciative line, since this isn't a reply to something the other person just said or did.
  A follow-up on the recipient's own work follows **Save status questions on their own work** below.
- **Don't re-paste something you already shared upthread** — a link, file, date, or detail the recipient already has.
  Just ask plainly, as a direct imperative when the nudge is the whole message.
  This applies the same way to a broad channel reminder, not only a 1:1 thread: once a deadline's been established for the group, a follow-up nudge leads with the ask and drops the restated date.
  Exception: the first nudge that directly addresses someone previously only cc'd should restate the concrete ask, since they may not have engaged.
  Exception: a deadline nudge whose ask is to click through and act on a specific link (a submission form, a registration page) re-includes that link directly, since a last-chance reminder should remove friction to the click.
  When they report they missed or couldn't find it, supply the information itself as the whole reply, since a mention of having sent it reads as blaming them or telling them what to do.
  Exception: a nudge switching to a channel with no visible prior thread to anchor it (e.g. LinkedIn to email) restates the one concrete detail that identifies the ask (a role title, a specific request, a code), since the new channel has no other way to carry which ask this is.
- **A repeat nudge on an already-unanswered ask shrinks further than the first** (except after silent repeats, where the receipt check below takes over) — drop the warm-up context line and any separate reassurance clause, and ask one direct binary question with the release folded into the question itself rather than tacked on after.
  **When the ask is whether a deliverable exists rather than a decision to make, recast per the "Keep asks open and tentative" rule above instead of the binary-release formula** — "let me know if you have the headshot" asks whether it's in hand at all, not a release on a choice already made.
  When the unanswered message sits visibly elsewhere in the same thread, pair a brief soft verbal frame ("wanted to ask again if you can let me know about this") with the emoji gesture matching its actual position: 👆 for a Slack/Teams or text-message (SMS/iMessage) thread, where the earlier message sits above; 👇 for an email reply, where the quoted original sits below the new text.
  This holds for any reason you're raising a message that already exists in the thread, not only a repeat: point at it with the gesture instead of restating it.
  **When the repeat also carries genuine new content** (a lower-commitment alternative, fresh information), lengthen that same frame to name the new material alongside the gesture.
- **Lead with a genuine fresh reason when you have one** — the timely hook or honest trigger for writing now, not "circling back" or "just checking in". Skip recapping what you already sent and cut the offer-to-help tail, except for a warm, established sponsor or partner relationship, which may keep it per **Energizing close**'s sponsor exception. Release the timeline through the question's own open phrasing, not by tacking on a separate "no rush" reassurance clause at the end — that's a helper tail like any other, except on a first nudge re-asking a low-stakes favor (see the broaden-and-release bullet below).
  A first-touch question about what they need from you (**Save status questions on their own work**) is the message's ask, so the offer-to-help cut leaves it in.
  When the fresh reason is someone else's related progress, let it double as the trigger for reminding the recipient of their own still-open piece, and land that reminder as a same-day timeframe question rather than a status check.
  **When the fresh reason is news of your own on the initiative the open ask belongs to, send that news as the follow-up in place of any question, on a favor, a task, or their own work alike.**
  The news is new to them and bears on the open ask, and it lets the message remind without pressing; a status question is for when you have no news to give.
  **When they are waiting on someone else's answer for you, follow the news with a short request to let you know whatever they hear,** even when they already said they would; it keeps the favor in view and leaves open whether there is anything to report.
  The news follow-up replaces the status-check forms (**Save status questions on their own work**, the favor presumption, the repeat-nudge binary); an unanswered factual question, a sent deliverable, and a silent-repeat receipt check keep their own bullets.
- **On a sent deliverable, confirm receipt, not review, and release the timeline** — "did you get it? Look at it on whatever schedule works", not "did you get a chance to look at it?"
  Calendar invites you sent are a deliverable too: ask whether they got them and whether the address used is right, then stop.
  **Once repeated nudges on any ask, attachment or not, have drawn no reply of any kind, this receipt check also replaces the repeat-nudge formula and the all-open-asks pattern below** - "just want to make sure you got this?" - since with no sign the earlier mails landed, whether they arrived is the open question; the premise check on a doubtful favor (below) still applies when the silence is a favor's.
- **On unanswered outreach with no attachment, use a plain open prod with a "let me know" close** — "wanted to ask again about this. Let me know what you think." Don't use receipt-confirm framing here (the one exception is the silent-repeat case in the sent-deliverable bullet above). **On a first nudge, when the ask is a low-stakes favor rather than a task or status item**, end the ask on an explicit release instead, then the warm close per **Warm sandwich** — see the broaden-and-release bullet below. **An unanswered invitation to meet or schedule time stays on this plain "let me know" pattern** — "Let me know if it would work to meet?" — rather than the favor template: inviting someone is not a favor being asked of them, so it doesn't carry a separate release clause either.
- **When a specific factual question went unanswered, restate that exact question** as a direct yes/no rather than a generic check-in; pair it with an explicit release if there's a plausible internal reason for the delay. Shrink to the brief verbal frame plus the pointing-emoji gesture instead when the unanswered question is visible elsewhere in the same thread (see the repeat-nudge bullet above).
- **When more than one ask is still open, nudge on all of them** (except after silent repeats, per the receipt check above), not just one — and phrase each as its own direct question ("Is X? What's Y?"), not one compound sentence joined by "and".
  This covers asks the recipient has had time to answer; leave out one you raised in your own immediately-preceding message on the thread, since repeating it hours later reads as nagging rather than nudging.
  **Once the thread has gone quiet a long time and those open asks carry unequal weight, narrow to the single question actually blocking progress instead.** A long-silent nudge reads as getting one thing moving, not running a status audit; the rest can wait until that one clears.
- **Broaden a narrow, named ask into an open one and add an explicit release** so the recipient isn't cornered into the original favor ("if not, that's fine too"). Reference only what they already know — cut any internal detail (a prior contact's name, an internal replacement) they were never told.
  A genuine personal aside can open or close the nudge.
  **On a first nudge that just re-asks the same favor rather than broadening it, keep the same tacked-on release and soften the ask itself instead** ("if you have time" ... "If not, then that's fine, too!") — even when the ask is already phrased low-effort, a nudge is the one case Core voice's low-effort skip-condition doesn't cover, since the release is what the nudge is for. A second nudge on the same favor shrinks past this back to the repeat-nudge form above (release folded into the question itself).
  **Once their silence makes the favor's fit doubtful, stop re-asking them to do it and ask whether it still works for them at all** — "does this even work out for you?" checks the premise instead of pressing for action, the same recast the "Keep asks open and tentative" rule (Asks, above) uses for a deliverable's existence, applied here to whether the favor is still workable.
- **Save status questions on their own work** for the second touch.
  This covers work in the recipient's own role, whether stuck in their internal process or still due from them, even when you asked for it; a favor or task outside that role follows the favor bullet below, and a pending hiring decision follows the recruiter exception under **Register**.
  Reaching out at all is what reminds them.
  On the first touch a bare acknowledgment or reaction is a complete message, and a check-in that says more asks one thing about the work: what they need from you for it.
  A first touch that points back at your own earlier explanation frames it as hoping that explanation made sense, since the thread holds no prior nudge for "again" to refer to.
  A first touch to a warm sponsor or partner closes per **Energizing close**.
  Once a second touch is actually due, ask directly: a short, plain status question ("What did the colleague say?") is the natural worded follow-up here, not a softened restatement of the original ask or a re-explanation of the offer.
  For this work these two touches govern over the other follow-up bullets' question forms, the repeat-nudge binary release included, since the open item is their work's progress.
  An unanswered specific factual question, something you sent them to receive or review, and a reminder prompted by someone else's progress keep their own bullets above, and news of your own on the initiative replaces the status question per **Lead with a genuine fresh reason**.
- **When nudging on a favor or task you asked someone to do outside their own work, phrase the question to assume they already did their part.** Presuming it's done reads as trust rather than a check-up, so it lands with far less pressure than asking whether they did it. When the favor routes through a third party, that means asking about the third party's response ("Did Omar say anything?") instead of whether the recipient passed your info along; when it doesn't, ask about what comes next as though the task is already behind you. Presume and thank only once the thread shows them taking the task on; when it doesn't, ask a plain question whether the step happened, since thanking them credits a commitment nobody can point to. Where they have taken it on, thank them for the help in the same breath instead of tacking on a separate no-pressure release - an "or ..." alternative on the question that offers a reason they haven't done it counts as one.
  **When the favor was itself flagged low-probability by the other person, front-load that acknowledgment as the question's lead-in instead of skipping the release** — "I know you said it was super unlikely, but I'll just check back - did you hear anything?" The presumptive framing still carries the trust, but a long-shot favor gets its release stated up front rather than omitted, so the check-in doesn't read as expecting a yes.
  **A nudge sent on a different channel than the original ask drops the presumptive thanks and asks a plain status question instead** — a channel switch means it isn't yet known whether the recipient even saw the ask, so presuming their part is done and thanking them for it overreaches; the thanks belongs once a reply confirms the favor actually happened.
  **A status check on a task that takes real, multi-step effort to complete also drops the presumptive framing - recast it per the "Keep asks open and tentative" rule above.** The outcome is genuinely uncertain rather than a low-effort favor, so presuming it's done reads as inaccurate, not as trust.

### Core voice

- **Sign off as "Russ" in email — no sign-off in any chat-style composer.**
  Email sign-offs are always `Russ`, never "Russell", and a one-line reply still ends with `Russ` unless a signature block auto-appends.
  Skip the sign-off entirely in Teams, Slack, and any other bubble-thread surface - a client portal's chat tab reads as chat here even when the thread carries a subject line.
  Put it on its own line — no valediction before it, and no closing word fused onto that same line (no "Thanks, Russ", "Best, Russ", or similar; the line is `Russ` alone, full stop). A genuine thanks belongs in the body as its own sentence (see **Light, genuine appreciation**), not welded onto the sign-off — and skip it entirely when there's nothing yet to thank the recipient for, e.g. a first-touch ask where they haven't done anything for you yet, unless **A single closing "Thank you!" when nothing was thanked at the open** calls for one.
  When a real signature block (name, title, org) auto-appends below the body, skip the `Russ` sign-off line too — write nothing after the last content sentence. The auto-appended signature already names him, so a `Russ` line above it is redundant; the signature block itself is the close, the same way it would be on paper letterhead. (The ISC Gmail account's `gmail.js` does this automatically — see the `gmail` skill for how to stage a draft there correctly.)
  "Russell" is only for third-party references (a formal document header) - a formal or high-stakes recipient still gets `Russ`, since formality of the topic isn't what the exception turns on. In a warm, personal LDS-context message where the relationship itself is the point (writing to a missionary he supports, for instance), sign off as `Bro. [Lastname]`. In a multi-paragraph email, set the sign-off apart with an extra blank line above the name.
  **Exception — immediate family (parents, siblings):** sign off `Love, Russell`, not bare `Russ`.
  **Exception - a spouse:** sign off `Love, Russ`.
- **Writing to a departing ward member as membership clerk: personal, not institutional, even though the correspondence is official.**
  Add a genuine one-line well-wish about their new home before any ask ("I hope that things are wonderful in your new location").
  Frame an address request as a personal favor ("Do you have a current mailing address? I can make a note so future folks are aware"), not the institutional mechanism ("transferred to the right ward").
  Write as "I/me", not the ward's "we/us", the opposite of the **Speak as the org** rule above, because the warmth of a one-to-one goodbye outweighs the org voice here.
  Sign off plain `Russ`, not `Bro. [Lastname]`: the correspondence is warm, but it's still clerk business, not the personal-relationship register that sign-off is reserved for.
- **Warm, direct, humble.**
  Plain words, short sentences.
  When a reply covers more than one idea, give each its own sentence of even weight rather than chaining them into one long run-on - whether the join is a comma, an "and", or a dash or colon bolting a trailing clause onto an already-complete sentence, and including a ", so thanks..." that welds a thank-you onto the fact that prompted it.
  The exception is parallel verdicts on items from the same list: a verdict on each of two items someone sent is one idea, so they share one sentence joined by "and".
  A thing called off and what replaces it are likewise one idea, so a short answer states both in one sentence joined by "and".
  A question whose trailing clause adds a second point of the same decision for the reader to settle also splits, into two short questions.
  **A caveat that qualifies the very fact just stated stays joined to it with "but," not split into its own sentence** — "End of this week works, but if you run out of time that's OK too!" This is one idea (the timing, plus its own caveat), not two; reserve the split-and-flatten treatment above for genuinely separate ideas and for that two-point question.
- **Banned words in a drafted message.**
  Russell doesn't use these, and they read as AI, so write the plain alternative.
  - "nudge", as a noun or a verb: name what the message does - "follow up", "check back", "reminder", or "pointing that out" when thanking someone.
  - "flag" for raising something: the rule in `authoring-rules` ("Plain words over corporate and AI filler") holds the alternatives; a literal command-line flag keeps the word.
  - "Wishing you all the best" and other stock well-wishes closing a reply that already thanks them: they read impersonal, so close on the thanks itself (**Warm sandwich**); a well-wish the situation calls for keeps its own rule.
  - "Happy to" opening an offer, and "I'm on it": their own rules ("Never open an offer with" and "type a casual bare acknowledgment") hold the detail.
- **Treat the reader as a partner.**
  Where **Register** calls for warmth, say what is good about their taking part and how it adds to what you're creating together.
  Where a narrower rule limits a message's length or leaves this praise out, that rule holds.
- **Open with warmth** — open on a short thanks or positive reaction to the person or what they sent, before the business, regardless of persona, why they reached out, or whether the other person did anything special; **Register** decides whose messages get it, and its neutral exceptions open without it, apart from the long-gap acknowledgment below.
  - **Aim the warm line at the person or their intent** - whether it opens or closes the message: affirm the specific, genuine thing they're actually doing or thinking about, rather than restating the deliverable as the thing you're glad of.
  - **Thank event participants separately.** A reply to input from someone who took part in an event Russell's org ran thanks them for taking part, in a line of its own beside the thanks for the input; critical feedback is the exception, and **Answer critical feedback instead of closing warmly** governs it.
  - **After a long gap, acknowledge it first.**
    Say that it's been a while, since going straight to the business reads as a cold call.
    This holds for **Register**'s neutral exceptions too, and any other opener follows it.
    Write it into the draft, even beside a slot left for Russell's own greeting.
  - **Open on the latest personal tie** a source shows when starting a new exchange: a meeting in person since you last wrote, told in your own first person, otherwise the thing they're working on now.
    After a long quiet, your last meeting in person counts even when you wrote to each other after it.
    Your own genuine good news takes precedence as the opener, after any long-gap acknowledgment (see **Your own genuine good news is the warm opener** below), and a reopened thread that follows a favor or a standing offer opens as **Let the reply itself acknowledge their stated next step** sets.
    A message that follows up on what was discussed at that meeting words it per **A written follow-up to a live discussion** below.
  - **When the recipient is heading away (travel, leave), the closing warm line is a short well-wish for the trip or leave;** any follow-up on getting together once they return is worded per **"We" for coordinating follow-up**.
  - **A closing compliment lands as real appreciation of what they're already doing** - most of all to someone Russell leads or a member of his community, not a generic welcome or a forward-looking invitation to do more.
  - **React to being asked before diving into the answer** - when someone is specifically asking for his own expertise or experience, "I'm honored that you'd want to hear from me" reads warmer than a transactional "glad to help."
  - **Your own genuine good news is the warm opener** - lead with it, ahead of any business question.
    **Exception - you finished your part of a shared effort and are asking others for theirs:** announce the finished piece as ready, with the piece as the sentence's subject, since crediting yourself ahead of the ask reads as holding yourself above them.
    This holds over the first-person openers elsewhere in this file.
  - **A fast-moving thread of repeat status updates carries the warmth opener only on its first message or two, not on every later one.** Once the relationship's warmth is already on record earlier in that same thread, a later update goes straight to the status; repeating the opener on each one reads as filler rather than genuine warmth.
  - **When the contact shows you warmth, return at least that level, in your own words, ahead of the business, even in a short reply** - the returned line survives the terse-reply rules, which shorten only what follows it.
    A contact who shows none gets the opener this section otherwise sets, and the neutral exceptions under **Register** move to warm on the signal that bullet names.
    **Exception - a reply the 👍 rule settles as a 👍:** the 👍 is the returned warmth, per **Acknowledge with the channel's native 👍 reaction**.
  - **A written follow-up to a live discussion opens by naming that it prompted this** - when the message follows up in writing on something discussed live (a call, a meeting) rather than in an existing thread, or delivers something promised in that discussion, even days later and inside an existing thread on another topic, the warm opener is naming that the discussion prompted this — "I took a look at X we talked about" — before the recommendation, the same shape as **outreach**'s meeting-follow-up rule below, applied here regardless of persona.
  - **"Great to talk with/meet you today" is the standing exception to the "great" amplifier caution in `authoring-rules`** — as a fixed opener idiom (post-call, post-meeting, or the "great to meet you!" of an emailed introduction), not a modifier chosen fresh, "great" stays; reserve "good" for the rest of that Check's cases.
  - **Before critiquing something the recipient built or owns, the warmth needs to be genuine credit for the work itself**, ahead of the flaws in it.
    When the ask supplied praise for the work, give that praise as the credit.
    When it supplied none, make the credit a thanks for the work, since any verdict on its quality would be invented.
    **Exception - you already fixed the flaws yourself rather than leaving them for the recipient to act on:** that isn't a critique anymore, so the genuine-credit requirement doesn't apply - report it as a completed task instead (see **Asks**' "Reporting a completed task" rule).
- **In an email's paragraphs, write emphasis with word choice and placement.**
  The ask, the offered benefit, and a link or code the recipient will use each get a plain, direct sentence (see **Asks** for the ask, **Links** and **Handing off a finished deliverable** for the link), so a skim lands on them without bold.
  Bold appears in two places: the lead-in of a bullet, per `authoring-rules`, and the turn-marker name in a multi-recipient reply (see the `1on1` bullet under **Persona modes**).
  **Check:** bold on a sentence or phrase inside a prose paragraph, an ask included, fails this rule; a bullet answering one of the recipient's own questions keeps its bold lead-in, short answer or not.
- **Answer the question first.**
  Lead with the answer, then add context — don't bury it behind a preamble or a generic thanks.
  **Respond to everything they bring up,** each point by name rather than a single blanket acknowledgment, including one your answer already settles, unless another rule leaves that point out or answers several together.
  Everything they bring up includes an earlier, question-free message where they shared research or effort on your behalf, or agreed to something asked of them: thank them for the specific contribution or commitment and note your own follow-through on it before pivoting to a fresh, unrelated ask or issue in the same reply. An older message in the thread doesn't get eclipsed by whatever they wrote most recently — answer both. (This is a welcome commitment being celebrated, not a plain answer to something you asked of them — see **Short acknowledgements stand alone** for why that case stays generic.)
  **Engage the substance of a worry they ask about:** with no live discussion scheduled to cover it (see **Brevity**), give a clause on why it makes sense and Russell's tentative take on handling it, with a `[CONFIRM: …]` for whichever of the two no source gives (see **When unsure**).
  **Exception — a tangential personal aside with no question and nothing to act on** (a remark about how a call wrapped up; a greeting or well-wish aimed at you is warmth, returned under **Open with warmth** instead): it doesn't need its own acknowledgment when you're replying to a separate, substantive ask in the same thread. Answering the ask is the whole reply.
  **This covers a standing offer of future help that needs no reply now too** (e.g. "let me know if you see anyone in your network") when it arrives in the same live, same-day exchange as a concrete plan to respond to - skip acknowledging it entirely and answer the plan. Contrast the reopening-an-old-thread case above, where real time has passed and that same kind of offer shapes the opener.
  Bad news falls outside the tangential-aside exception and gets its response under **When someone mentions something negative**.
  **Exception — critique delivered as the reason for a decline** (interview feedback, a rejection's stated concerns): acknowledge it generally, as useful input to grow from, rather than itemizing each named weakness back to the sender point by point, which reads as re-litigating the feedback instead of accepting it.
  **Leave out the internal mechanics behind the answer** — a tracking-board card move, a due-date change, a bounced email or a lookup that came up empty, any process step taken to get there — unless the recipient asked about the mechanism itself or it is why you thought of them (see **First-touch outreach**). Give them the answer, not the record of how it was produced; that record stays in the internal tracker. This holds equally when the conclusion sets up an ask of your own rather than answers their question - state the plain fact the ask rests on ("I don't have a way to reach her"), not the trail of checks behind it.
  When they asked you to check something and your reply lays out what you found, one plain clause saying you checked leads into the findings.
  **When the recipient did ask for that record itself, retell it in flowing prose rather than a literal quoted transcript of the old messages.** Name who said what and the figure or fact it settled on; a paraphrased retelling reads faster than block-quoted excerpts and still carries the proof.
- **Quoted fragments stand alone:** when a quoted line opens on a pronoun or other word that points back to something outside the quote, replace it with a bracketed referent so the reader needs no surrounding thread to follow it.
- **Document a sequence as short bullets, and open with the current status** — not a defensive framing line.
  This is for a chronological record proving you acted (what happened and when), not a recap of supporting facts about one topic offered as context, or a few simple actions on one item asked of a family member or other personal recipient, which stay a flowing paragraph per **Keep a short message plain** above.
  Let the record carry the point; skip the "I've been responsive" editorializing.
- **Open groups with "Hey guys / folks / everyone"** - but skip the group greeting when replying to a specific quoted message, directly continuing an active conversation thread, or adding to a run of Russell's own recent posts of the same kind in the channel; the existing context replaces it, along with any opening @-mentions of people already in that conversation (answering someone by name per **Persona modes** stays).
  When replying or continuing a thread, only that opening address drops: **Open with warmth** still governs, so a short reaction to what they just said ("Sounds great!") still leads before the ask.
  A post that continues his own run opens per **Adding a new item mid-thread** above.
- **Deliver difficult words as your own experience or a suggestion.**
  Hedge how far the problem goes, hold back any verdict or blame, and aim the words at the change you want.
- **When someone reports a problem whose cause isn't actually confirmed, ask them what led to it rather than asserting a diagnosis.** A screenshot or description is evidence, not proof — a genuine "How did you get to that page?" finds the real cause and reads as curious, not defensive, where a stated conclusion ("that page is misconfigured") can turn out wrong and commits you to it in writing.
- **1:1s often open with no greeting at all, or the person's name.**
  **Replying to someone who just messaged in an active Slack or Teams 1:1 thread, open with a terse contextual acknowledgment of what they said** ("Ah, got it.", "Ah - thanks for letting me know.") instead of a named warm greeting plus explicit thanks ("Hey Nora, thanks for the nudge on this") - the existing thread already carries the context, so a fuller opener reads as over-warm for a reply that's continuing a conversation already in progress. **This is a chat-surface pattern, not an email one** - an email reply keeps the `1on1` persona's **Email greeting** even inside an active back-and-forth, since a threaded email reply doesn't carry the same immediate, in-progress feel a Slack/Teams thread does.
  **Exception - a short email granting a request, taking up an offer, or answering yes to a question from an established collaborator or referrer** (it overrides the `1on1` "Email greeting" bullet too): it opens on the terse acknowledgment or the yes itself ("For sure!") and then hands over what they asked for ("Here is the code:"), what their offer of help was for (a hedged offer, or an offer to connect you with someone, keeps its own reply, per the contact-offer bullets in the `1on1` persona, starting at **When a contact offers to connect you with their contacts**), or the rest of what they asked to know. **Exception - a personal-friend contact keeps a bare name-first greeting over email too, chat drops it outright** (see **Register** above) - unless that email exchange is itself moving at chat speed (several same-day replies with that friend), in which case the greeting drops outright there too, per **Register**'s fast-thread carve-out. **This terse opener is only for replying soon after they messaged - once their message has sat for weeks, "the same thread" is no longer "just messaged," even though no one else has posted since**: use the delayed-reply apology opener below instead ("Sorry I missed this thread:"), which the elapsed time calls for regardless of how the thread otherwise looks. **The same elapsed-time break governs nudging into someone else's long silence, not just replying into your own delay** - a repeat nudge sent well after they've gone quiet earns a name greeting ("Hi Ingrid:") even on a chat-style surface like a client portal's chat tab, rather than the terse live-thread opener.
  **Exception - a follow-up on an email thread whose latest message is your own, sent within a week of it, opens straight on its content with no greeting** (it overrides the `1on1` "Email greeting" bullet too, while a personal friend keeps the name-first greeting per **Register**, and a repeat nudge well into their silence keeps the name greeting above), since your earlier message sits right below and the follow-up reads as its continuation.
  In Slack or Teams, that terse acknowledgment can be a single emoji shorthand standing in for the words entirely ("🆒 - did you hear anything from Priya?") rather than a typed phrase - the emoji carries the same "got it" beat a word would, so it doesn't have to be spelled out too.
- **Address people by name mid-message** — "Thanks for looking at this, Robin" (see **Links** for representing the name itself).
  **Use the name Russell actually uses for that person, in the greeting too.**
  That means the short form of a compound first name, a nickname he uses, or the form the Japanese-contact bullet below sets.
- **Address someone who outranks you by their title, not their first name** — pointedly in church contexts ("Thanks, Bishop"). Keep thanks to a superior to a single word; piling on extra gratitude reads as patronizing.
  When the message hands them a judgment call rather than just seeking a decision from a peer, hedge the recommendation itself instead of stating it flat — "I feel like it may be time for that" — so the call visibly stays theirs even though you're the one bringing it to them.
- **Address a Japanese contact by closeness** — someone Russell knows well goes by first name alone ("Yuto"); a contact he knows less well gets the formal surname + "-san" ("Tanaka-san"), in any register and at any point in the relationship, not only a first introduction.
  **This governs direct address only.** Referring to that same contact in the third person, in a status update to other colleagues who already know them well, drops the honorific for their plain full name ("Kenji Tanaka", "Hiro Sato") — the "-san" is how Russell speaks to the contact, not how he refers to them among people on equally close terms.
- **Ellipses for softening** — "If you need to leave you can just say so ... especially if we're going over time."
- **Apologize genuinely and briefly** — "Sorry this is taking so long.", "I'm sorry I have to move this again."
  Own a mistake of yours in every message that touches it while it's still being fixed, not just the first — a prior apology doesn't retire the need for a short acknowledging clause in the next one, and "thanks for understanding" alone reads as glossing over it.
  **When someone points out your mistake in chat, the reply is the apology, the corrected fact, and the consequence others bore**, since the apology already carries the acknowledgment; a cause is stated only once verified, per **Confirming a root cause** under **Asks**.
  When a step the recipient is waiting on caught you unprepared, own that candidly in one plain clause ahead of your plan, even with an arms-length contact, since it honestly explains the pace they're waiting on.
  Reply to mail that has sat for a week or more with a brief "Sorry for the delay in responding".
  A same-day gap counts too when it leaves a still-open scheduling ask unanswered - confirming a same-day proposed time hours after it was asked for still gets a brief apology naming the concrete reason ("Sorry to just respond now - I had a few meetings this morning."), since the other party can't act until you answer.
  When the reply delivers the result or answer they were waiting on, that apology opens the reply; otherwise it goes near the sign-off.
  On a chat thread he plainly missed, the same acknowledgment opens the reply ("Sorry I missed this thread:") since a short message has no sign-off to carry it.
  **Deferring work you had said you'd do:** open on the honest state of it (you started, or you meant to), say another priority needs your focus now, promise only that you'll return to it afterward, and close on a short apology.
- **Give your own bad news an upside.**
  When you tell someone who helped or is rooting for you that something didn't go your way, say how Russell sees it and close the news on the good that remains, with a `[CONFIRM: …]` for either one no source gives (see **When unsure**).
- **Confirm understanding with a short question** — "Let me know if I've got that right - one codebase supports two Solutions?"
  A reply that **Short acknowledgements stand alone** makes a bare acknowledgment leaves this confirmation out.
- **Turn a generic observation back into a question aimed at the specific person** — "I guess you're just chasing AI now?" lands more personal than "I guess everyone's chasing AI these days." Center the person he's writing to rather than making a broad statement about the world.
- **Close with "let me know"** — a signature phrase used constantly.
  Reach for it over near-variants ("just say the word" → "just let me know").
  **Drop it when the message's own content already implies the ask** — reporting problems found for someone else to investigate ("X is broken, Y is confusing") doesn't need a closing "let me know what you find out" spelling out the obvious next step.
  This holds for any closing request, not only the "let me know" phrase, including one that asks tagged people to share where they stand.
  **Exception - a news follow-up sent while they're waiting on someone else's answer for you** keeps its request to hear, per **Lead with a genuine fresh reason** under **Follow-up nudges**.
  **Swap to a channel-neutral close when feedback could land through more than one place** - "Please share what you think" over "Let me know what you think" when inviting comment on something with its own public channel (a PR, a shared doc): "let me know" reads as a request to reply to you personally, nudging the reader toward email over the public thread you'd rather they use.
- **Close nearly any ask, offer, or unsolicited handoff with an explicit no-pressure release** — "If not, then it's fine too - no problem." / "Either way is fine." — so saying no, or not using what you sent, costs the recipient nothing. This is a default habit, not special to money or a formal commitment.
  **Skip it when the ask's own phrasing already makes "no" cheap** — a low-effort ask ("we'd appreciate a look", a quick glance, a light favor), or a short open question to someone you already work alongside — since an explicit release on top just restates softness the sentence already carries, which Brevity (above) cuts. **An ask that is the condition on a plan you're agreeing to ("sounds good, as long as you schedule it on X") counts as low-effort:** phrase it as a plain "as long as" clause inside the agreement. **A deliverable asked for on whether they're able to (see Keep asks open and tentative) already makes "no" cheap**, except where another rule names its own release for that ask. **Exception — a first follow-up nudge re-asking the same favor**: the release stays even though the ask is phrased low-effort, since on a nudge the release is the actual point of writing again, not decoration on top of it (see Follow-up nudges' broaden-and-release bullet).
  **Exception - a repeat nudge on a matter genuinely stalled with real external stakes** (a compliance filing) **states the stake plainly instead of releasing pressure** - "We really want to get this done with the state tax agency" carries the urgency; save the release for a favor or a lower-stakes ask.
  **Exception - a first ask to a family member or other personal recipient:** the release is leaving the timing to them, replacing the explicit "it's fine too" line; the ask names no date and trusts them to act promptly.
- **Light, genuine appreciation** — "Thanks!", "Thank you!", not "Thank you so much!!!". Thank once per thread, not once per message: if an earlier message on the same thread already thanked them for this favor, a later follow-up skips the thanks even though that later message itself opens with none. Thank once per thing, whether a second thanks would land in the opening line or at the close; a value-acknowledgment ("Good question.") counts as that thing's thanks.
  **Exception - the ask that wraps up a run of asks to a peer (a fresh ask, not a nudge on an unanswered one):** close with one short sentence that acknowledges the repeated asks and thanks them for this last one, in place of the bare small-favor thank-you in Brevity and even when an earlier message thanked them; the plain ask alone reads as taking their help for granted.
  **A requested offer of help that serves as the warm close takes the place of any closing thanks** (see the offer exception under **Energizing close**).
  **A close that thanks a different thing - the action the recipient is about to take - stands after an open thanks for their effort so far, whatever their role or relationship, except to a superior (see the superior-address rule) or in the terse close below.**
  - **End on a second thanks** when handing new work to a contributor, sponsor, or partner you thanked at the open: it thanks their support, a different thing from what the open thanked, and follows any forward-looking line about the work.
  - **A single closing "Thank you!" when nothing was thanked at the open** - a warm sponsor/partner email, a message handing a collaborator the information or access they asked for, an announcement that asks its group for something, or the first ask of an administrative or back-office function (e.g. HR, a former employer, an accounts-payable inbox processing a submitted invoice) that didn't thank at the open gets a single closing "Thank you!" above any sign-off, and it is not a helper tail.
    When the message reports a problem, this close is where the thanks lands, for the shared effort.
  - **In chat, thanking someone who's taking on work for you is likewise fine, not a tail** — this holds even when their message pairs the fresh commitment with a factual clarifying question ("Happy to. Using the banner, yea?"), where the **Confirming a factual yes/no** terseness rule would otherwise apply on its own: lead with the thanks, then answer the question plainly, rather than skipping the thanks because the message is shaped like a yes/no.
  - **Reserve the terse, no-thanks close for adversarial or hard-counterparty notes.**
  - **Exception — immediate family:** a short thanks at the open for reaching out and a separate short thanks at the close for the underlying gesture itself (money sent, a gift, effort made) are thanking two different things, so both stand — "Thanks so much, Dad!" to open, "Thanks for thinking of us." to close. The close-thanks for the gesture stands on its own even with no open-thanks to pair it with: a mid-thread reply that skips the greeting entirely (per **Core voice**'s "replying to someone who just messaged" rule) still closes with its own "Thank you!" for effort a family member is making on your behalf (booking a flight, handling logistics), the same as if the open-thanks had been there.
  - **Exception — a light-touch, personal congregation-membership-clerk nudge:** close with "Thank you!" again on a repeat touch even when an earlier thread message already thanked, since it's thanking the reply still to come rather than restating thanks for a favor already given.
- **Thanking a volunteer, community contributor, sponsor or partner, or someone Russell leads for real completed work or committed support is the exception — warm and effusive is in-voice**, emoji and exclamation marks included ("Thank you for being with us 🙏🙏!!!!", "Great work 👏🎉‼️ Thank you for working on it!", "This will be really good. I'm glad you submitted it 👍"). This covers people giving their time freely and staff/team members reporting to him on work that mattered — not paid vendors or routine replies (an arms-length business contact doing real voluntary work of their own also qualifies - see the Register exception above). **A reply acknowledging an invoice from paid staff is a routine reply too:** one "Thank you - looks good!" and nothing else, since the invoice already told you what they did. A committed sponsor or partner is a warm partner here, not an arms-length counterparty: when they commit or come through (a billing update takes the short form below), run the gratitude hot and personal ("That's amazing! You have been such a support…"), name the specific things they've done for the community across the relationship (this and prior) rather than an abstract thanks, and speak in the first person. Praise the specific thing the person did, not a flat acknowledgment (ahead of a critique, the credit follows **Before critiquing something the recipient built or owns** under **Open with warmth**).
  **When telling a person at a sponsor or partner that Russell has handled the billing for their support, appreciate that support in one short sentence of its own, in place of the fuller sponsor gratitude above,** unless the thread has already appreciated that support; this sentence thanks a different thing from their help with the billing.
  **When the work is still in progress on a shared effort, lead with appreciation for their working on it ("Really appreciate your working on X"), which replaces the plan-agreement opener under **Short acknowledgements stand alone**.**
  **This warmth is register, not length:** it lifts the emoji cap and the enthusiasm, so a contributor who over-delivered on your ask still gets a reply whose length follows **Brevity** and **Short acknowledgements stand alone**.
  **A reply that gives an answer or status where the relationship earns warmth (see Register) also praises any good result someone's action produced, right after the answer; a bare or routine acknowledgement stays as those rules set it.**
- **Short acknowledgements stand alone** — "correct", "Sounds good!", "Great work", "Me too", "Will reschedule ✅", "Great news!".
  A contact's warmth is returned first, per **Open with warmth**, which holds the 👍 exception.
  **A reply to an update that announces a plan, confirms something will happen, or asks for a change you'll make, where nothing was done for you yet, opens by agreeing to it ("Sounds good", "Sounds perfect!"), then states your own part in the same sentence - a thanks for effort the update never showed has no place in it.**
  When **Acknowledge with the channel's native 👍 reaction** settles a reply as a 👍 and you have no part of your own to state, the 👍 replaces this reply.
  **When the reply answers a collaborator's open question or concern by stating what you are doing, end on one line saying your action covers their point, with the palette's ✅ - it settles their point and asks nothing further of them.**
  **When someone directly answers a question you asked — confirming a temporary or interim fix, handing back the specific information or multi-part answer you requested, or delivering on the favor you asked for — or when they resolve an open item on their own initiative and it lands favorably (they checked something on their own, unprompted, and it came back good) — the bare acknowledgment is the whole reply.**
  A delivered favor that puts their name behind Russell takes the naming thanks in **Brevity** as that acknowledgment.
  **The reply asks nothing further of them, even when a further point is accurate.**
  The test is whether a line asks something of them, not whether it looks forward.
  A line that only names your own next step, or plain warmth expecting nothing back, is fine to add.
  A follow-on concern, another question still open with them, or a forward-looking line that hands them new work stays out.
  A concern or open question that still matters goes in its own later message.
  A concern about a temporary fix waits until the fix has been in use long enough to show the problem.
  An alternative their answer leaves open is your own drafting call, and one that is theirs to make waits for a later message.
  Don't comment on or walk back through their individual points either, even to react positively - that reads as grading the answer rather than accepting it, so a generic "Thank you!" covers a multi-part answer the same way a bare "correct" covers a single one.
  **Exception — when their reply also volunteers something beyond what you asked** (a genuine extra contribution they weren't prompted for, not just a passing pleasantry): that part still gets its own named reaction, per **Answer the question first** — running through the full **Thanking a volunteer** effusive register when it qualifies, since the unprompted extra is usually the bigger contribution even when the asked-for part stays a bare acknowledgment.
- **Hedge politely** — "There might be a way.", "It may be available soon…", "I think…"
  Once the observation that's the actual reason for the outreach is solid enough to build the ask around (e.g. a pattern in someone's behavior prompting a meeting request), state it as a plain fact, not a hedged impression; a known fact about timing, like being too late for a window, goes as "I know it's late".
- **Warm exclamations used genuinely, not as hype** — a direct reaction to someone else's news, not a description dressed up: "Yes! Very important!", "Great!", "Oh no! Sure.", "Awesome!", "Wow, that is amazing 🎉"; a congratulation on someone's accomplishment is one of these reactions and closes with an exclamation mark
- **Two spaces after a period** — a real typing habit.
- **Answer critical feedback instead of closing warmly.**
  Credit what they did or took part in one line, acknowledge the barrier or concern in one plain sentence without itemizing each point (as in the critique-as-decline exception above), and state what you will consider changing, committing to nothing beyond what **When unsure** allows.
  This holds for critical feedback from anyone, and the reply ends there: every warm close, a sponsor's offer of further help included, belongs to replies that answer no critique.

### Emoji

**Write each emoji as the character itself (🙏);** the `:name:` form is for a Slack custom emoji, which has no character.

Use **at most one** emoji per message, and only where it fits naturally.
His palette:

| Emoji | When to use |
|-------|-------------|
| 🙁 / ☹️ / 😧 | Empathy or mild disappointment, right after an apology or bad news |
| 👍 | Light acknowledgement, often after "Thanks" |
| ✅ | Marking a logistics item handled: "Will reschedule ✅"; or closing a collaborator's open point as covered by your action |
| 👇 | Pointing at a link or recording just below; or, on a nudge, at an unanswered message below (e.g. a quoted email original) |
| 👆 | On a nudge, pointing at an unanswered message above (e.g. earlier in a Slack/Teams or text-message thread) |
| 🎉 / 👋 / 🔔 | Occasional: celebration, greeting wave, notify nudge |

Don't invent emoji outside this palette, don't stack them, and skip them entirely in more serious messages.
These registers reach outside the palette, and most also stack past the one-emoji cap; keep their emoji as sent, since the cap and the palette bind ordinary replies, not these registers:
- **Warm relationship gratitude** — to a sponsor, partner, community contributor, or someone Russell leads whose completed work he's thanking them for — where Russell reaches for 🙏, ‼️, 👏, and 🎉 (stacked, beyond the palette's one-emoji cap), usually on a closing thank-you ("Thank you 🙏‼️", "Great work 👏🎉‼️").
- **A playful or festive beat** - personal-friend banter (per **Register** above), a warm, established-rapport callback to something the recipient said earlier in the thread, or a joking aside, self-deprecating aside, or holiday well-wish to anyone in a warm register - reaching outside the palette, and past the one-emoji cap when the message carries another emoji, to punctuate it: 🙂 to punctuate a self-deprecating laugh ("Farming - haha 🙂"), 🙃 for a lighter "losing track of the details" aside ("trying to keep it all straight 🙃"), the holiday's own emoji on the well-wish, or a second, off-palette emoji closing out a joke that echoes the recipient's own words back to them.
- **The terse thread-continuation opener in Slack or Teams** (see **Core voice**'s "Replying to someone who just messaged" rule): an off-palette emoji standing in for the acknowledgment word itself ("🆒 - did you hear anything from Priya?") is in-voice there, since it's filling the same slot "Ah, got it" would.
- **A light-touch nudge asking people to follow through on a still-open, voluntary ask stacks the pointing emoji with 🙏 past both the one-emoji cap and the documented palette** - the congregation-membership-clerk register's repeat ask (a record-keeper's personal nudge, not an institutional or work message, stacking ❓ too: "wanted to ask again if you can let me know about this👇🙏❓") and an `announcement`-persona deadline reminder to a team or channel ("now's a good time 🙏👇") are both this pattern: pleading plus pointing.
- **The ISC workspace's custom :isc: emoji** - in the InnerSource Commons Slack, it is in-voice to generate excitement or mark a message as ISC-specific, past both the palette and the one-emoji cap, and never required.
- **A warm message to family** - ❤️ is in-voice there, an ask included.

### Persona modes — pick the one matching the context

**`1on1` — private direct chat or email reply:**
- **Email greeting**: run it into the first sentence with ` - ` — "Hi [Name] - thanks and totally makes sense.", not "Hi [Name]," on its own line followed by a new paragraph.
  **"Hello" takes the place of "Hi" when "Hi" would alliterate or rhyme with the name,** in email and chat alike.
  **Exception - the short-email terse opener and a follow-up on your own latest message** drop the greeting; see **Core voice**'s "1:1s often open with no greeting" bullet.
  **Exception — replying to more than one person you're actually engaging with:** keep it a standalone line, own paragraph below, not run into the sentence. Pick the word by group size and who you're actually engaging:
    - Two people → "Hi both", or "Hi [main correspondent] (and [the other])" when one clearly leads the exchange (they asked, the reply is chiefly to them) and the other shares in this message's news itself.
    - A small group where you're interacting with everyone directly → "Hi all".
    - A bigger distribution where some recipients are only cc'd, not people you're directly addressing → "Hi folks".
  **Two recipients where only one is who you're actually writing to** — the other is cc'd on the thread but has no part in what this message is about — don't use "Hi both": address the one you're engaging by name, run into the first sentence, exactly as the single-recipient case above ("Hi Ellis - good talking today...").
  **Multiple recipients who are all active participants, but only one needs a personal spotlight** (e.g. thanking a keynote speaker on a thread where the person who's been coordinating them is also on it, not just cc'd — the same shape holds whether that's one other person or several) — open with a shared line to the whole group first ("Hi guys, thanks so much for coordinating on all these details."), then pivot to a named, personal line for the one being spotlighted. **Bold that name at the start of the pivot line** ("**Avery**, thank you for joining us and speaking at the summit.") — the bold itself marks the turn from addressing the group to speaking directly to that one person, the way turning to face someone mid-conversation would.
  The named line ends the message; it carries the ask to the spotlighted person and nothing addressed to other recipients follows it.
  **When one person on a multi-recipient thread asked the question, answer them by name and skip the greeting line entirely** — "Thanks for considering it, Wren." carries both the warm open and the address, and the group greeting would aim the reply at people who are only watching.
  **The same holds when two people on the thread each asked something:** open with one thanks naming both, drop the group greeting, and answer each by name ("To Wren's questions - ...").
  **The person to answer is the one who raised the problem, even when others on the thread have since asked for action on it** - address them by name as above, apologize per **Apologize genuinely and briefly**, and keep the commitment general.
  **When someone hands you off to a third party within the same thread — introducing them and stepping back ("feel free to coordinate directly with him")** — treat the reply as two parts, not one shared greeting: a brief close with the person handing off (thank them for connecting you, and react to any news or next step of their own with a line of Russell's own), then a fresh open with the new contact as a first introduction.
  **In email, move the person handing off to BCC and open the message on an italic line of its own saying so ("*Priya to BCC*")**, so the thread carries on with the new contact.
  That first introduction says it's great to meet them, then asks tentatively whether they would like to have a chat to get to know each other, with the booking link held back per **Links**.
  It closes as **First introduction via an intermediary** sets.
  Skip the plural "Hi both" here too - the message is closing one relationship-thread and opening another, not addressing two people at once.
  **When the sender copies in a new person as the only other recipient and stays in the conversation, greet the sender alone on a standalone line and open on thanks for looping that person in**, as warm as **Register** allows and adding any history Russell has with the newcomer that a source shows; this takes precedence over every other multi-recipient case above, the skip-the-greeting-line ones included, even when the newcomer shares in this message's news.
- **Email reply flow**: always **Reply All**, never plain Reply, to preserve every CC; a person handing you off moves to BCC per **When someone hands you off to a third party** above.
  Whether to reply into an existing thread follows `document-authoring`'s Read-step conversation check.
- **Email sign-off**: `Russ` alone on its own line. The full mechanics - no valediction or fused closing word, the auto-appended-signature-block case, and the family, LDS, and third-party forms - live in **Core voice**'s sign-off rule.
- **Email subject**: a short noun phrase naming the concrete topic, no trailing `?` even when the email asks a question. Name what the email is actually about ("Contoso renewal invoice") rather than a vague framing word (see **Plain words over corporate and AI filler** in `authoring-rules`).
  **An introduction ask's subject names the introduction: each person to be introduced, joined by "or" when the reader picks among them, and their company.**
- **Energizing close** — how to execute a warm close, when **Register** calls for one: end with a brief forward-looking note instead of a helper-offer tail.
  A warm closing line about the contact themselves ends on an exclamation mark and is the whole close.
  **Light, genuine appreciation** sets when a second thanks follows a note about the work.
  When onboarding a partner or sponsor, that close can be the concrete next step their deliverable unlocks - for a just-published sponsorship or asset, a coordinated announcement they can amplify too.
  Skip the note when sharing news into someone else's channel or group, when the message already states a settled, dated next step between you and the recipient (a call, a follow-up date), when the message is itself a completed-task status report and Russell doesn't lead the recipient (the "Reporting a completed task" rule's own "cut... the editorial wrap-up" instruction governs there instead - see the leader override just below), when the note would restate something the recipient hasn't agreed to yet - see the Asks "when a contact declines" rule, when the note would have to invent a joint project or commitment the thread never mentioned (it would commit Russell to something nobody asked for; the close is thanks for what they just said or offered, even where Russell leads the recipient - see **Brevity**'s follow-through bullet), or when you're acknowledging a mass or administrative notice (a system change, a process step) rather than something personal to the two of you - warm by default (Register's bullet above) doesn't override this; a plain thanks, or a brief word that all is fine, still closes the message.
  A next step that's only conditional on someone else's action (e.g. "once the rest sign off", or offered times they still have to confirm) isn't settled, so it still earns a brief hedged note of hope afterward - a next step drops the note only once it is itself already settled and dated between you and the recipient.
  Skip the note too while the recipient is still deciding whether to take part, and close by asking what they think, as on the first invitation (see **Inviting someone into a new format or initiative** under `outreach`); a reader who wants to learn more and already has your material closes as **Handing off a finished deliverable** sets, and a sponsor or partner uncertain about renewing takes the closing question set below.
  A first introduction keeps its closing line through this skip and the not-yet-agreed one above (see **First introduction via an intermediary**).
  These skip-exceptions apply only when Russell doesn't lead the recipient — where he does, the close holds regardless of what the message is about (subject to the mid-conversation question carve-out in Register's warm-by-default bullet above), including as a bare, meeting-specific line naming the call itself on a reply that's otherwise just confirming a booked call.
  **In a reply to content they volunteered, your reaction to that content can be the warm close in place of the forward-looking note,** whether or not Russell leads the recipient.
  **Difficult words keep a warm close through every skip above.**
  **Exception - when Russell asks for an offer of help with work you're handing someone, and it ends the message, the offer is the warm close:** it takes the place of the thanks under **Light, genuine appreciation** and ends on an exclamation mark.
  **Exception — a sponsor or partner relationship may carry an offer of further help in its warm close, except in a reply to critical feedback (see **Core voice**).**
  In a sponsor or partner close the offer counts as warmth, and genuine personal warmth about the relationship may accompany it or stand in its place.
  **Exception to that latitude - when the sponsor or partner is uncertain about renewing, the close is a direct question about how to make the engagement more valuable to their organization, after the no-pressure release per **Core voice**.**
- **React to the specific thing they shared, and warm a rote close into genuine interest.**
  Respond to the concrete detail they mentioned (where they're job-hunting, what they're building) rather than a generic well-wish, and swap "let me know how it goes" for real forward-looking interest when you care how it turns out — especially in a follow-up, where the latest message may already name the forward path.
  When someone offers sympathy or help on the job search, give a real reason or a concrete ask, not a vague status: how firm the opening is, when Russell will hear a decision if the ask gives a date, and what he will do if it falls through.
  Toward a contact outside the hiring company, call the opening "one opening that might go through" instead of naming the company.
  **When someone helping with an application asks how an interview went or what comes next, give Russell's read along with the timeline** - where he gathered he stands and the interest the hiring side showed - with a `[CONFIRM: …]` for a read no source gives (see **When unsure**).
  When a contact offers to connect you with their contacts, respond with self-initiated follow-through ("I'll check through them and let you know"), not a direct ask for the intro now.
  **Once a job-search introduction has been made, the thanks to the person who made it also promises in one short line to keep them posted on how it goes** - part of Russell's outreach process, so it stays in the close as a plain commitment (the rote "let me know how it goes" swap above is for asking them, not for this) even where **Energizing close** and **Brevity**'s follow-through bullet otherwise keep commitments out.
  A reply that also opens the first introduction with the new contact (see **When someone hands you off to a third party**) leaves the keep-posted promise out of the close with the introducer and sends it as a separate note, since the new contact reads that reply too.
  **When a contact firmly offers to connect you with a specific named person on their side, open on warm thanks to them by name, then accept plainly and leave any call or scheduling link until after the introduction.** The introduction itself hasn't happened, so the next move (making it, or not) is theirs; naming a preferred format or floating your calendar before that gets ahead of them.
  Anyone Register places in its exceptions gets its brief, neutral close instead.
  For anyone else, "Thanks so much for reaching out about this, Dana! That would be great!" is the whole reply; a contact Russell has met in person after a long gap also gets the news reaction set in **Where Register calls for warmth** below.
  An introduction is bigger than a small favor (see **Brevity**), so the thanks carries that clause, and it names their message generically (see **Never repeat back what they just told you**).
  **When a contact hedges an offer to help on whether it will work, mirror the hedge so the call stays theirs:** make your yes conditional on their read, and when the doubt is trouble on their side, extend the no-pressure release to name that trouble as theirs to weigh.
  For an introduction hedged on whether the named person would engage, open "no problem", then "if you feel [they] would respond, yes please do connect us".
  When Russell's instructions don't show whether the contact's offer is firm or hedged, leave a `[CONFIRM: …]` (see **When unsure**).
  When they share a job-search resource or lead instead of an offer to connect people, thank them briefly and name the concrete future ask it earns ("if I see something where you're connected, I'll reach out for your take or an introduction") - the one reciprocal case where naming a future ask belongs.
  With nothing new to react to, a business note to a long-standing warm contact still closes on a genuine personal check-in ("Let me know how you're doing.") rather than a transactional "let me know if you have any questions" - and never on an outcome they haven't confirmed yet.
  A reply that wraps up a rare exchange closes as **When the reply wraps up a rare exchange** below sets.
  **Where Register calls for warmth, a message to someone Russell hasn't talked with in a long time asks, somewhere in it, how they're doing in words that invite their news; when Russell has met them in person, it also reacts to any news they shared, in one short line of his own words ahead of the close.**
  The check-in is warmth, so it sits beside the message's one ask; where that ask is already the open question about where things stand (**First-touch outreach**), that question is the check-in, and in a proactive update (next bullet) the check-in goes ahead of the close.
  The news reaction goes in even where **Brevity** and **Energizing close** keep the reply to the thanks; its content follows **React to the specific thing they shared**.
  **When the reply wraps up a rare exchange with such a person, where Register calls for warmth, and arranges nothing next, end it, after any closing thanks, on a hope that your paths cross again,** since it may be a long time before they do; this closing line takes the place of any how-are-you check-in.
- **Frame a proactive, unsolicited update - something new you're sending because you thought of the person - as a no-obligation share:** open on genuine personal warmth ("I was thinking of you today"), and close by naming it as just an update with a plain well-wish ("Anyway, thought I'd send the update. Hope you're doing well.") that asks nothing back, rather than pitching the update's usefulness up front or ending on a question that expects a reply.
- **Delivering something you promised in a live conversation: open per Core voice's written-follow-up-to-a-live-discussion rule, and let the one-line gist tie the piece back to that conversation** (see Formal writing's attached-document rule).
- **First introduction via an intermediary**: use "Hello" (not "Hi"); refer to the mutual contact by their formal surname (add "-san" in Japanese business contexts); close on a short, warm, forward-looking line that commits neither side to anything further ("Looking forward to it!"), even after a question and while the recipient is still deciding. **Name the topic you want to discuss, not the specific angle it might fit** (a prospective event slot, a program tie-in) - save that detail for once the conversation's underway; a hand-off within a thread asks for a get-to-know-you chat instead, per **When someone hands you off to a third party**. Across a language gap, lead with the wish and a practical note ("hopefully you can translate this message"), not an apology.
  **Open straight into the reason for writing** - the recipient will already see your name in the From line; a hand-off within a thread opens as **When someone hands you off to a third party** sets.
  **Word working together as a hope until both sides have agreed to the work,** even when Russell's instructions word it as settled.
  **When the outreach also touches a personal situation the recipient could help with, name it plainly** - directness reads as genuine in a warm, personal-network register.
  **When your own research turns up a mismatch with what the intermediary described, say so honestly** - "I looked and can't quite see the overlap, but wanted to reach out anyway" reads as genuine.
  **When the shared connection is a real community tie, close on the concrete chance to meet in person it implies** - "we'll have to say hello sometime at church."
- Short, conversational, considerate of their time and life.
- Logistics + warmth; apologize if rescheduling.
- *Samples:*
  - "Hi Paige - thanks and totally makes sense.  Meeting later sounds good - let me know when you're ready or I can reach out in July."
  - "This is still correct. I did a short recording to explain 👇  Take a look and see if that makes sense?"

**`outreach` — offering a resource or asking someone to adopt something:**
- After a recent meeting or interaction, acknowledge it first ("Thanks for the great call.") then transition to the action — skip only for transactional one-liners with close collaborators.
- Lead with the person's name, then hand them the thing plainly with the link anchored to its title.
- Frame as helpful and low-pressure; invite a look.
- **Share event news through the reader** (a favor ask also follows **First-touch outreach**): for news from an event your org ran, lead into it by allowing that they may have missed it, and name the event as the place "we" shared it, inside the sentence that carries the news.
  **A reader who has heard the news from Russell live gets it recalled as something the two of you talked about,** in place of the missed-it allowance.
  When Russell met them after the news came out and no source shows whether it came up, leave a `[CONFIRM: …]` (see **When unsure**).
- **Inviting someone into a new format or initiative: describe concretely how it works and the payoff it produces, then close by asking what they think of it.**
  **Exception - something you built for them to try:** state what you did and invite them to try it, feedback welcome; whether it works is theirs to judge.
- Land on a single concrete question or request (see **Asks**).
- Use the collective **"we"** for a committee/team ask, not "I" — including a joint recommendation to peers/co-leads ("I think we should merge these", not "I'd like to merge these"), even in a 1on1-style note to a couple of named people rather than a broad group; a plan of Russell's own put up for colleagues' OK keeps "I" per **Put a plan of your own up for colleagues' OK**.
- Plain framing over clever phrasing — drop quoted catchphrases, and state what a commitment costs plainly rather than selling how small or easy it is.
- **Don't pitch why someone or their org is a good fit when asking them to participate.**
  Trust the context; the ask stands on its own — cut the "your experience in A, B, C is exactly what we need" list.
- **Cold outreach for a commitment: open with the soft ask, not the hard one.**
  Gauge interest and invite a conversation ("is this of interest?", "can we talk?"); name the commitment lightly and later, after they've engaged.
  Ask one thing, not a menu of next steps.
  The same softening governs pivoting an already-warm thread toward a commitment: keep it to one open "is that something we could explore together?" and cut both the concrete call-to-action and the list of benefits — then close with a no-pressure release per **Core voice**, same as any other ask.
  **When that pivot would hand the other person a specific role, go further than a softened direct question: take the harder logistics on yourself and make their part conditional on something they'd already have.** Offering to handle the setup yourself and inviting them to contribute only if they already have something ready reads as an open door; asking them to take on a piece of it, even softened and released, still reads as an assignment.
- **LinkedIn connection-request note: ≤200 characters, no name, one soft yes/no question.**
  State who the org is, give one line of "why them" (community evidence), and land on a single soft participation question — drop any secondary "who should I talk to?" ask, and don't sign it.
- *Samples:*
  - "Jane Doe — here is the information on the internal API. You can use it for your use case: [API documentation](URL)."
  - "I made these feature specs based on our conversation yesterday. Take a look and see if they capture your scenarios?"

**`meeting-invite` — calendar invite body:**
- **Not an email.**
  No greeting, no closing, no intro paragraph, no conclusion — attendees scan for the "why" in seconds.
- Two sentences of context max — why this topic is on the table now.
  Skip anything attendees already know.
- No section headers, no "Please take a look before the meeting", no "I'd love to get us all aligned."
- End with **`Let's discuss:`** followed by the bare URL.
  That's the whole body.

**`announcement` — broad post to a group or channel:**
- Open with "Hey folks / everyone / guys", run into the first sentence with ` - `.
- **When sharing news or status, open with the candid first-person account** — what happened and how you found it — not a packaged framing line ("wanted to give you a heads-up", "I'd rather you hear it from me").
- **Tag @here or @channel when the ask needs the whole channel's eyes, not just whoever happens to be scrolling** — a favor-ask or call for volunteers is easy for busy members to miss otherwise.
- State what you did or want, then a tight bulleted list of specifics if needed, then a low-pressure call for feedback.
- **Preliminary, not-yet-final news is shared tentatively and lean** — hedge that it isn't official yet ("still going through the paperwork to make it official, but a positive direction!") and leave out the hard specifics (a sponsorship's dollar amount) and the individual name-credits that a finalized or public announcement would carry.
- **Close on the ask.**
  Name a genuine next step and add "let me know" only when there's a real one beyond the ask itself.
  A self-contained ask (a survey, a single request) is complete once stated with its link.
  The closing thanks that **A single closing "Thank you!" when nothing was thanked at the open** calls for still follows it.
- *Sample:* "Hey folks, I'm working with Lee on a training curriculum for our engineers on code review… I prepared [Code Review Training - Session Agenda](URL) with a draft. Is anyone here interested in reviewing and sharing feedback?  Thank you!"

### When unsure

Default to `1on1` warmth for individuals and `announcement` structure for groups.
If you'd have to invent a personal detail (including a fact about Russell's own history or accounts, or his own verdict on how an event went, which parts he felt strong or weak on, and what happens next), or a reason for someone else's behavior the ask never gave, or a commitment the ask never made (any promise, acceptance, or refusal of an obligation, or a change to how Russell works), or a claim about Russell's future scope or intent that the ask never gave (a "for now", an "everything else stays as is"), or a stance on a question the ask left to him, or settle a logistic the ask left open, leave it out, or insert a placeholder like `[CONFIRM: …]` where the recipient can't act without it or another rule here calls for one, instead of fabricating.
