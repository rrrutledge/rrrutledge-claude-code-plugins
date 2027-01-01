---
name: document-authoring
description: "Russell's drafting, staging, and send process. Use for any document or message with links or formatted prose, and before sending any message to another person."
---

# Document Authoring Style (Russell's preferences)

Apply this whenever authoring or editing a document or message in Russell's name.

This skill is the **writer's process**: how you get to a finished message - the drafting loop, staging, sending, and learning from the send.
The rules for what the finished message must *be* live in two rubrics it reads:

**REQUIRED BACKGROUND - load both first:**
- `authoring-rules` - the medium-independent rules that bind every artifact Russell's name goes on, code comments and docstrings included. It is the rubric a writing reviewer checks against.
- `message-rules` - the message-specific artifact rules: register, warmth, asks, links, personas, emoji, sign-offs, and nudges. It is the second rubric the reviewer checks an outward message against.

The split mirrors the cover-letter writer/reviewer pattern: the two rubrics are what the writer composes toward and the reviewer checks; this skill is the generative and process side that never restates them.
Compose against what those two files say; this skill covers only the loop that gets a draft there, staged, sent, and learned from.

## The drafting loop: Read → Write → Verify → Stage → Learn (mandatory)

This is the message-shaped detail of the three-step spine in `writing-flow` (Draft → Review → Stage): load that first for the overall map, then follow the message-specific steps here.
Every message in Russell's name — a Jira comment, an email, a Teams post, a PR — runs through these steps, in order.
Skipping a step is what leaks the patterns these rules ban: reading once then composing "in the voice" is not enough.

1. **Read** — before writing a word, read `message-rules` per its **Situation index**.
   Compose against what you just read, not from memory, and name the situations you read when you dispatch the reviewer in Verify.
   **Then check the conversation the message lands in: the channel's recent posts, the thread, and past emails or DMs with the person.**
   Open the last exchange with them however old it is, since it can show a meeting in person that its date alone leaves out.
   When the message is part of a conversation already under way there, on the same topic - even if it isn't a direct response, and even when the most recent message is one Russell sent himself - word it from where that conversation stands: continue a run of Russell's own posts and build on a tie or exchange already on record.
   When it's unrelated to what's there, write it as a new message that stands on its own: a new channel post, or a new email thread.
   **When a trip, leave, or holiday well-wish could apply, search Russell's recent messages to the person on every thread and channel for one already sent,** and tell the reviewer in Verify what you found.
   Two checks are worth holding from the start, since they're the ones most often missed: a first message courting someone who doesn't know Russell yet follows **A first contact builds trust first** (`message-rules`' `situations/outreach-and-introductions.md`), its close included, and first-touch outreach to someone who does opens with the *soft* ask (gauge interest, invite a conversation) and names any hard commitment only lightly and later — **a scheduling link is a hard ask**, so a first-touch message that names an event or program links to the event/program itself, lets a reply be the next step, and holds the calendar link as `message-rules`' `situations/scheduling.md` sets; never restate a link, date, or detail already shared upthread; land on one ask where the message has one; close with "let me/us know", except where **A first contact builds trust first** or **First introduction via an intermediary** (`situations/outreach-and-introductions.md`) sets the close. And **every named event, program, or document gets its link on first mention, every single time** — including a card or ticket on an internal tracking board when the reader can open it themselves.
2. **Write** — draft the message.
   Choose its channel first, per **Email or Slack beats a text message or LinkedIn** and **After two messages in a row go unanswered**, both in the Stage step.
   When the message is a follow-up on an open ask that stays on its channel, look for news of your own on the initiative before drafting a question, per `message-rules`' **Follow-up nudges** (`situations/follow-ups.md`).
   **Before drafting a follow-up or a request for work, check it against the definition of a nudge in the `drainer` plugin's `skills/drainer/engine/worker-core.md` (under "`business_days.py` picks the day of every nudge"), and give a nudge the day that plugin's `engine/nudge-dates.md` gives.**
   When the Read step finds the message is part of a conversation already under way, anchor it there so the history stays together: in Teams, use Reply on a message in that topic; in email, reply into the existing thread on that subject.
   **When one template is filled for many recipients, or a reply Russell already sent to someone else is reused as one, run the Read step's conversation check for each person before filling the template, to resolve their form of address and latest personal tie, and word each reply to what that person's own message says.**
   Beyond that check, look at his calendar for a meeting in person and the transcript of any recent meeting with them.
   Apply `message-rules`' **Open with warmth** to the tie you find, and ask him about a person whose form of address no prior message settles.
   **State only what the thread, the ask, or a source you actually read establishes, a reaction or verdict about the recipient or a third party, what either of them said or did, and the terms of what's on offer included, even as the natural line to fill a gap.** When the draft would point to what an email or document says, open the source first.
   A routing choice or other logistic the ask left open follows `message-rules`' **When unsure**.
   **Finish whatever can be finished now before drafting, so the reply carries the result.**
   A task to do, a thing to check, and a choice to think over all count, down to a step only moments from finishing.
   A choice only Russell can make goes to him before you draft.
   A draft that offers to do one of these later shows the work is still open.
   The exception is an ack from the `drainer` plugin's `engine/ack-review.md`, which goes out while the work waits in the queue.
   **Check that every time-bound statement will still hold when Russell sends.**
   A staged draft can wait hours for him, so test the plan, offer, or deadline it names against the earliest plausible send time, and when the moment it was about may already have passed, say so in the hand-over.
3. **Verify** — dispatch the `writing-review` skill on your actual draft text, marked as an outward message so the reviewer checks it against both `authoring-rules` and `message-rules`.
   **Give the reviewer Russell's answer to a question of yours as plain fact,** since a reviewer told of your doubt asks the message to resolve it for a recipient who never had it.
   This step is a cold, independent check, not a self-walk - for why a separate dispatched reviewer is required rather than a re-read of the rules, see `writing-review`.
   Revise and re-review per `writing-review`'s **How to run it**, which sets the round limit.
   When the loop ends, mint the review receipt on the exact body file you'll stage (see `writing-review`'s **The stage gate**): the mail-staging commands are gated and refuse a draft that has no fresh receipt for its content, which is what makes this step contractual rather than a documented "should."
   For an outward message, pass the reviewer's rule coverage and uncertain spots on that mint, per `send-confidence.md`; the gate scores the draft when it's staged.
   **This step applies every time this skill is used to draft or edit a message, in every caller** — a provider doc or another skill that says "invoke document-authoring" gets Verify as part of that, with no separate reminder needed at the call site.
4. **Stage** - a draft that survives verify is staged where Russell reviews it, and **When a message sends**, below, decides whether it goes out from there.
   Put the text where it'll be sent, so he sees it in context, edits inline, and clicks the app's own Send: an email draft through its stage script, a Slack draft or the Teams compose box through `message-draft`, a ticket comment box through `browser-chauffeur`.
   **Every Slack message is saved as a Slack server draft before Russell sees its text, whatever the flow.**
   The one exception is a `slack.js --create-draft` failure that neither a corrected body (the `slack` skill's `--create-draft`) nor Russell signing back in (`message-draft`'s `slack` mode) clears: that message goes to the chat hand-over below, which names the error.
   A GitLab merge-request comment stages as a pending review comment (a draft note), visible only to its author until the review is submitted: `cat <body file> | glab mr note draft create <iid> -R <group/repo>`, with no browser.
   A reaction has its own command, which `send-confidence.md`, **Reactions**, points to; a proposed one is added at once when send-confidence releases it.
   If the UI genuinely can't be driven, show the proposed text in chat for approval instead, in the format **Draft text in chat** gives below.
   **LinkedIn is the standing case of this** - by default, don't draft LinkedIn text at all, since Russell writes these himself; only draft one on his explicit ask, and never automate LinkedIn itself, so it's always handed over in chat rather than staged in the composer. Steps 1-3 (Read, Write, Verify) still run on it in full before it reaches Russell, the same as any other message.
   **Email or Slack beats a text message or LinkedIn.**
   A session can stage an email or Slack draft, see the reply, and follow up.
   Before drafting or proposing a text or LinkedIn message to a person, search for their email address in Russell's personal Outlook (`ms-graph`'s `mail.js --search` and `contacts.js --search`) and in the ISC Gmail (the `gmail` skill's `gmail.js --search`).
   An address often carries fewer names than the person's profile, so when the full name finds none, search the first name with each later name part (a middle, maiden, or last name), then the first name alone.
   Confirm a hit from a shorter name form against what you already know about the person.
   The person has no email address on file once no name form turns up one that is theirs.
   When an address turns up, the message goes by email, a reply to their text or LinkedIn message included, from the mailbox the global `CLAUDE.md`'s **Identity** section names for it, until **After two messages in a row go unanswered**, below, moves it to another channel.
   With no address on file, the message goes by Slack when `slack.js --find-dm`, searched with each two-part name form and confirmed the same way, finds them or an earlier Slack exchange with them is on record, and otherwise by text or LinkedIn.
   **After two messages in a row go unanswered on one channel, follow up on another.**
   This holds for every channel.
   Use the channel the person has been answering on, or failing that any other way of reaching them.
   Each new channel gets the same two messages.
   When every way of reaching them has had its two, propose to Russell that he give up.
   **Draft text in chat sits between two horizontal rules as plain paragraphs**, whether Russell will paste it or it previews a draft staged elsewhere.
   Put a `---` line above the draft and another below it, each with a blank line on both sides, and write the draft between them as plain paragraphs separated by blank lines.
   Russell clicks each link right there in the draft to see where it goes: words that carry a link in the message are written as `[words](URL)`, whatever markup the staged body uses, and a URL the message shows as plain text stays plain text.
   Russell reads these on his phone, where rule-framed plain paragraphs wrap to the screen's width, scroll only up and down, and copy as clean text with no prefix to strip before pasting.
   **Every re-stage starts from the draft as it stands where it's staged.**
   Russell edits a staged draft in place, so read it there first and compare its text, inline images, and attachments with what you staged.
   When it differs, rebuild the body file from the current draft, keeping his wording and leaving out each image and attachment he removed, then run Verify on that file.
   The rebuilt body holds the message text alone, ending before the signature and quoted original the stage command adds, and each image he kept points at its local file.
   When the draft holds formatting or files the stage command can't reproduce, leave it as it is and tell Russell the change to make.

   Read the draft back with:

   - **Gmail:** `gmail.js --show-draft=<draft-id>`.
   - **Personal Outlook:** `mail.js --show=<draft-id> --html`, with the full id from `--list-drafts`.
   - **Work Outlook:** `outlook-mail.js get <draft-id>`.
   - **Slack:** `slack.js --list-drafts --channel=<C> --json`, whose `blocks` hold the links and styles.
   - **GitLab MR comment:** `glab mr note draft list <iid> -R <group/repo>`.
   - **Teams:** the composer, per `message-draft`'s composer invariants.
5. **Learn** - after he sends or discards a draft that went through a stage command, do the drafting session's part of `learn-from-send.md`: read what he actually sent, record the outcome, and run the spawn command it prints.
   The learning session it spawns does the rest, folding any lesson into the rules in one PR.

A draft that reaches Russell should already read as his, because you verified it against the specific rules — not because you intended to.

## When a message sends

This section decides whether anything addressed to another person goes out: an email, a chat message, a comment, a reaction.
A staged message waits for Russell, and by default he sends it himself.
A session sends it in two cases:

- **When Russell says to send.**
  He has reviewed the exact draft this turn, he gives an explicit instruction to send it, and the channel has a programmatic send path (today Gmail through the `gmail` skill's `gmail.js --send-draft`, personal Outlook through `ms-graph`'s `mail.js --send-draft`, work Outlook through `ms-rest`'s `outlook-mail.js send-draft <id> --yes`, Teams through the `teams` skill's `teams-chat.js send`, Slack through the `slack` skill's `slack.js --send-draft` for a staged message, `--send` for a message with files, and `--react` for a reaction, and a GitLab pending review comment through `glab mr note draft publish <iid> -R <group/repo>`, which publishes every pending comment of his on that merge request).
  `gmail.js --send-draft`, `mail.js --send-draft`, and `slack.js --send-draft` send the staged draft as it stands, his edits included, and take no body file.
  For a proposed reaction, his approval, or his pick of another emoji, is that instruction, carried out through the commands `send-confidence.md`, **Reactions**, points to.
  His answer to a batch counts for exactly the entries it names.
  Silence, ambiguous phrasing, and a general go-ahead from earlier in the conversation leave the draft waiting, and an autonomous run has nobody to give that instruction.
- **On a send-confidence release.**
  `send-confidence.md`, **Which sends go out on their own**, names the list of what goes out without him, autonomous runs included.

### Direct sends

A direct send posts the body file it is handed, as `teams-chat.js send` and `slack.js --send` do.
**A direct send follows the whole drafting loop, Stage included.**
Before Russell sees the text:

1. Put the body in a file in the channel's format, reusing the one a draft was staged from when it fits.
2. Run the drafting loop's **Verify** step on that file; a fresh receipt for those exact bytes from staging satisfies it.
3. When the body isn't staged yet, stage it per the drafting loop's **Stage** step, so the draft is in the app before he reads the text.
4. Print the exact message text in the terminal, with the name of the conversation it goes to and where the draft is staged - that is what Russell reads to decide, usually without opening the staged draft.

Two outcomes follow from what he reads there:

- **Looks good:** he says to send it.
  Read the staged draft back first: when it still matches, send that exact body and clear the staged draft, and when he has edited it, leave it for him to send from the app and tell him his edited draft is waiting there.
- **Wants changes:** he edits the staged draft in the app and sends it there himself, so the send is his.
