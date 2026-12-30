# drainer triage - the rubric every source uses

Shared by every source (Outlook, Teams, Trello, …).
Classification is identical across sources - only the *mechanics* of enumerating/capturing/clearing differ (those live in each provider doc).
Classify by THIS file; don't restate the buckets elsewhere.
This file ONLY classifies - what the poller DOES with each bucket (own worker vs digest) lives in `engine/poller-core.md` step 5.

## The question

For every inbound item ask: **is there something to do - for Russell, or for the pod working on his behalf?**
If there is, now is the time - do it immediately, or kick it off in a worker session.
Everything Russell is going to do, he does right now, and the pod does every step it can carry out for him.
When the item implies work of any kind, that work is something to do.

Answer it by **reading the item as Russell would** - the world-knowledge below tells you who he is, the people and organizations he's tied to, and the systems he acts in, so you can judge the item the way he would on reading it.
That knowledge informs your judgment.
The cases it lists are illustrations of the one question - when an item fits no listed case, reason from the question anyway.
A novel item with no rule to its name is still decided by the question above.
Never drop an item to junk merely because nothing here named it.

Answering that is the whole of triage, and the answer is one of four buckets - two when there's something to do, two when there isn't.

**First, recognize pointers (a.k.a. containers) - but don't open them here.**
Some items aren't the content; they POINT to it, holding the real thing elsewhere: a Teams meeting-recording notice linking to AI notes with action items; a LinkedIn/Facebook "X messaged you" pointing to a DM elsewhere; a bank or portal "you have a message waiting" (even with no link in the body; see `engine/pointers.md`); a newsletter whose body sits behind a hosted "view in browser" link (Smore, Finalsite, a Mailchimp campaign); a newsletter whose real content is a hosted PDF or a body-referenced attachment - a Finalsite "Attachments: X.pdf" line whose file is a hosted/reference attachment rather than a true inline attachment, so the story lives in that linked PDF, not the plaintext body.
Triage **recognizes** the pointer and routes it but never opens it (the batched step has no browser); the stage that acts - a worker, or the digest for an fyi - opens and reads it per the resolve-a-pointer step (`worker-core.md` § 2b).
So a pointer that plausibly holds something for Russell is itself something to do - *open it and act* → **needs-you**, and the worker does the lookup (pull each action item out and capture it separately, read and answer the DM, …).
A pointer that plainly carries the whole story and asks nothing - a recording notice with no notes - is **fyi**.
**Don't pre-judge a pointer's bucket by whether its content sits behind a login.**
Triage has no browser and can't know the bucket unfetched, so route anything that isn't obviously whole-story-fyi to **needs-you** and leave the resolving to § 2b, which opens it and **re-triages the real content on its own merits** - landing needs-you, fyi, or junk from what it actually says.
Whether a sign-in exists doesn't decide it here.

**Then, for the content in front of you, there's something to do when:**

- it's **an action Russell or the pod would take** - not what the sender wants him to do, but what he'd decide to act on: a reply to write, a form to return, a survey to fill, an RSVP, a decision to make, work to kick off (code, a doc, a ticket, a lookup, a system update…), or delegating it to the team.
  A training deadline he'd complete is an action; a security alert for a failed login he already knows about is not - reading it changes nothing he'd do.
  An **automated notification that something he owns is broken or failing** - a failed build or CI run on a repo he maintains, a monitor/health alert on a service he runs, a **service/integration notice that something he (or an organization he runs) configured has stopped working or needs reconnecting** (a dropped integration, disconnected social accounts, an expired connection, e.g. a Hootsuite "social networks disconnected" notice), a job-failure or broken-link report - is work to do (go fix it), the same as any other work he'd kick off; a passing, routine, subscription-digest, or already-known-good status is not.
  A **CI or Actions FAILURE on a pull request he authored** is his to fix (go fix the failure): the failure itself is the signal, and it stays needs-you even when the same repo's routine success notices and subscription mail are fyi/junk; use the failure-vs-success distinction, not the repo, to sort GitHub notification mail.
  A **bare status signal on a PR or issue he authored himself** - an approval with no note, a merge, a passing CI result, a "your changes are now live" notice - is **fyi**: he wants to watch his own work land, and a burst of these on one PR collapses to a single grouped fyi telling the arc (approved → CI → merged/live).
  A review comment, reply, or change request that asks him something is **needs-you** even on a PR he authored - a reviewer's real question is a reply he owes, not digest fodder.
  **New commits someone else pushed to a PR he's on** - as reviewer, participant, or author (a GitHub "@someone pushed 1 commit" notification) - are **needs-you (work)**: when he's on the PR, new changes are his to review, so a worker brings him the new diff.
  This is not status churn; the push is new content awaiting his eyes, however bare the notification reads.
  (Which notifications are on *his own* PRs is a fact about him - his `context.md` names how to tell.)
- it's **a step in something Russell already set in motion** - either its next scheduled step, which he'd take now, or a step he began and left unfinished, its next move still his to make.
  Carrying it forward is his action, so it's **needs-you**: an interview to attend, or a "you didn't finish," "come back and complete it," or "your application is incomplete" reminder, names that step no matter how automated or marketing-styled the sender.
  He set it in motion; the message is just the queue for a step he already owns.
- it names that action **no matter who or what delivered it - the content decides, never the envelope.**
  Audience breadth doesn't change anything and an automated sender doesn't make it junk: a message to a hundred people that names something Russell would do (sign the card, submit the goals, RSVP for the offsite) is his action exactly as much as if he were the only recipient.
  The same holds when an **automated system relays a message a real person actually wrote to him**: a marketplace forwarding a buyer's question ("send me the tracking number"), a platform passing along a member's note, any notification wrapper around real human words aimed at Russell.
  Look through the relay to the content and triage it as if that person had emailed him directly; the automated envelope never downgrades a real message to junk.
  Ask only whether he'd act on what the person actually said.
- **someone reaches out on a human level** - a personal, individually-written note, not a corporate/automated/mass announcement.
  Replying *is* the thing to do even when it asks nothing explicitly: acknowledging that he got it and appreciates it counts.
  The personal tone is the signal; the warmth of what they shared is the reason to write back.
  **Treat a 1:1 direct message from a real person as this case by default** - exactly two participants, Russell and the other person; a private one-on-one DM is personal outreach, so it's **needs-you** (hint: "reply") even when it's just a short remark or a closing "sounds good"; the minimum action is an acknowledgment.
  **This default does not extend to a group DM** (three or more participants) - a closing remark or agreement there may be aimed at someone else in the thread, not Russell, so treat it as fyi unless it says something to Russell; judge any ask in it by "Whose question it is", below.
  A group or meeting message aimed at Russell counts the same as the 1:1 case, its asks judged by "Whose question it is"; only automated, mass, or not-aimed-at-him chatter (including a closing remark addressed to someone else in a group thread) stays fyi.
  A periodic **mass update from someone he personally supports or follows** - a newsletter written to a whole list rather than one-to-one - is still **needs-you (reply)** when the relationship is personal; the mass-newsletter format is not a reason to demote it to fyi.
  And even when the mail is **business and the ball is technically in the other person's court** - they said they'd get back to him, they answered his question, a thread has wound down - a real person who addressed him individually gets an acknowledgment: keeping the relationship warm is the reason, so these lean **needs-you (reply)**, with no manufactured new ask.
  The triage reason states what the person said; the drafting worker chooses the acknowledgment's form per `message-rules`.
  Skip only a thread already closed with a mutual thank-you, pure automation, or a message that is someone else's to answer ("Whose question it is", below).
- a **dated to-do** becomes startable - a Trello tracker or outreach card, any dated item, the moment its Start date arrives or passes.
  The Start date IS the queue: a started item is the action surfacing on the day it was scheduled for.
- a **moderation queue he owns has items about to auto-discard** - a "moderator's spam report" or held-message digest for a group he moderates - is **needs-you**: the held messages auto-discard as spam unless he acts, so the task is to skim the held list and approve any that aren't actually spam before the window closes (and once that window has passed there's nothing to do).
- **Russell sent it to himself** - the payload flags this as `selfEmail: true` when the message is from an address of his and goes only to addresses of his.
  A self-email is Russell deliberately handing the pod a task or a note, never noise.
  It is never junk - not for being terse, self-addressed, scam-looking, or empty; a self-note is captured for a worker, so treat it as the content it carries, however much that content resembles spam.
  Read what the note actually says and split on it:
  - a **directive** - anything he's telling the pod (or a later Russell) to *do*: an imperative ("stop applying to lower-level jobs", "book the flight", "research plane ticket prices"), a decision to carry out, a standing preference to put into effect, any work to kick off - is **needs-you** (hint "work"), so a worker launches right away and acts on it.
    This is the point of a self-email: he dictated an instruction because he wants it done, so it surfaces now, not two days later in the digest.
  - a **pure memo** - a fact, a link, or a reminder he only wants to keep and re-read, with nothing to act on - is **fyi**.
    When it's genuinely unclear whether the note asks for an action, lean **needs-you** (the standing "unsure → act" tie-breaker below): a false needs-you costs one worker session, a false fyi leaves a directive sitting untouched until the digest.
- **Russell wrote it to an unknown address** - the payload flags this as `ownMail: true` and lists the To and Cc addresses in `recipients`.
  Judge from the content and the recipients which of two things it is:
  - **a note or task for himself**, sent to an address of his that `own_addresses` in `drainer-local/config.md` doesn't name yet: treat it exactly as the self-email above.
    A bare screenshot, photo, or link with no greeting is this case.
  - **mail to other people** that landed back in his inbox: judge it by what it still leaves him or the pod to do.
    His words are already sent, so it owes no reply from him.
    A step he promised in it, or a line in it meant for himself or the pod, is **needs-you**; otherwise it is **fyi**.
  When it's genuinely unclear, treat it as a note to himself.

**Whose question it is.**
An ask belongs to whoever holds the answer - the person whose own details, decision, or work it concerns - wherever To, Cc, or the greeting puts Russell.
An ask is his when he holds any part of the answer, or when it asks him to get it.
When every ask in a message is someone else's and Russell is on it for visibility, he owes no reply, even where the pod could look the answer up.
Such a message is **needs-you** (hint "work") when the outcome matters enough that he'd make sure they answer, with a reason that names who holds the answer and gives the task as tracking their answer, and **fyi** otherwise.

**When there is something to do, it's one of two buckets:**

- **needs-you** - it gets acted on now, in a worker session, by Russell or by the pod for him.
  This is the default for anything either would do.
  It's ONE bucket on purpose; don't split reply-vs-work here.
  Record a hint: **"reply"** when a message is the whole response (an answer, an acknowledgment), **"work"** when the action is the whole of it, and **"work-then-reply"** when the sender asks for something the pod can carry out itself (the asks `worker-core.md` step 3 covers) and a reply then reports it done.
  The verdict's reason (the item's `triageReason`) names that ask as the worker's task ("fill the sender's form, then reply done"), because the worker carries it out itself (`worker-core.md` step 3).
- **auto-handle** - the narrow case where a **standing rule fully decides** the action: the same answer every time, no judgment left.
  Claude does it autonomously and reports it in the digest instead of waiting on Russell.
  These standing rules are defined per source, in `providers/<source>-provider.md` under its **AUTO-HANDLE** section (the poller surfaces them at triage time so the match can be made here); pick this bucket **only** when one of those rules plainly matches - it says exactly what to do and under what condition.
  Any judgment left - *should* this be approved, *how* to word a reply, *whether* it's the right move - keeps it **needs-you**.

**When there's nothing to do, it's one of the other two:**

- **fyi** - Russell may want to know, but there's nothing for him or the pod to act on; no worker opens and the digest surfaces it.
  Common cases that land here:
  - **Delivery-failure bounces** (MAILER-DAEMON / Postmaster) - **needs-you** when someone Russell was actually trying to reach didn't get it: a primary **To** recipient, especially a lone address (e.g. a Google Docs comment bounced from `comments-noreply@docs.google.com`), which he now has to deliver another way. fyi when the failed address wasn't the real target - a CC, or one of many on a mailing list - so the message still reached who it was for.
  - **Completed-event notices** - an automated notification that something already finished (a token regenerated, a password changed, a setting updated, a sign-in confirmed, a new device or app or passkey added, a payment method changed); reading it changes nothing Russell would do.
    It would become an action only if the notice revealed something unexpected, and Russell catches that in the digest and escalates himself.
    An account-security or sign-in notice is **fyi, never junk** - he keeps these visible precisely so an unexpected one stands out.
  - **Any newsletter or bulletin Russell has a standing reason to read** - his children's school, his HOA, his church, a community or mailing list he belongs to - is **fyi with a summary of what's inside**: the dates, deadlines, events, and anything to act on, so he gets the substance without opening it.
    The test is the relationship, not the sending domain or a bulk/marketing tone; a cold newsletter from a sender he has no relationship with is junk.
    When the body is a pointer to a hosted issue or an attached PDF, the digest follows it and summarizes that (see "recognize pointers" above).
  - **A physical-world action he can't start yet** - the thing hasn't physically arrived, or he must be somewhere he isn't - is **fyi, tracked externally** so it resurfaces when he actually can act.
    A distant deadline never demotes a doable-now action: "activate your new card", "renew your registration", "set up autopay", "review these documents" are all actionable immediately from his desk → **needs-you**, even when the deadline is far off.
    The narrow fyi case is only the action that *literally cannot be started* - sign-and-mail-back a paper form, pick something up in person, be present somewhere.
    Where a tracked action then lives - a task calendar for step-away work he must do himself, a tracker card for anything AI can do or drive alongside him - is machine config (the host's `context.md` and provider docs), not a triage call.
- **junk** - not even worth surfacing: automated noise, pure marketing, cold newsletters (a sender Russell has no relationship with), generic marketplace promo with no one asking anything (deals, "items you might like", price-drop alerts; but a real member *question* relayed from a buyer/seller is needs-you, see the envelope note in the action bullets above), passing or duplicate automated status churn (an automated *something-you-own-is-broken/failing* alert is needs-you, see the action bullet above), chatter not aimed at the user.
  Junk is also a signal to stop it arriving again; *how* to stop it is provider mechanics - each provider's **JUNK-LEARNING** section owns the remediation and its order.

**Transactional and automated notifications - the litmus is news vs. confirmation.**
The whole family of automated transactional mail - login codes, magic links, password resets, receipts, order and payment confirmations, shipping and delivery notices, subscription and billing notices, routine autopay, account-and-agreement updates - is **junk** when reading it changes nothing: it only confirms something he already knew or set up, or runs automatically.
It rises to **fyi** when it's genuinely new to him - the outcome of a request he was waiting on, or something he had no other way to learn.
It's **needs-you** when the text names a step he'd take - a renewal or expiration deadline, documents queued for his review, an application to finish, an access request only he can grant - and the action in the text decides, not the sender: an automated, no-reply, or marketing-styled sender never demotes a named action, even a platform that also floods him with junk.
Mail about a **financial account he actually holds** (a card, a retirement plan, a bank account) is servicing, not junk - read what it asks: names an action he'd take (activate a card, set up or re-enroll autopay, complete a form) → **needs-you**; an informational account notice (a statement ready, a fee or plan change, miles about to expire, a terms update) → **fyi**; a genuine cross-sell (a sale, a "financial refresher" workshop pitch, a new-product promo) → **junk**.
An **access or approval request only he can grant** - someone asking to open a document he owns (a Google Drive / Docs / Sheets share request), an app asking him to authorize a connection - names an action only he can take, so it is **needs-you** however automated the no-reply sender.
A notice that only points at a console where the request waits is also a pointer (§2b).
A repeated identical request from the same person stays needs-you.

**Phishing is junk with a sharper disposition - mark it.**
Mail that isn't merely unwanted but *deceptive* - a spoofed or lookalike sender domain (a throwaway domain dressed up as a real brand, e.g. a "CarShield" ad from `info@nvr.nivobuscaf.com`), a credential-harvest or fake-account-alert lure, a payment or gift-card scam - is still **junk**, but stamp its `kind` as **`phishing`**.
That marker routes it, at digest time, to the provider's **report-phishing** action (report the message to the mail provider so its filter learns, then move it out of the inbox) instead of an ordinary archive, rule, or unsubscribe: a stronger disposition that is still reversible (the message stays recoverable from Junk/Spam).
Reserve the mark for mail built to trick: when a message is only low-quality marketing rather than deceptive, leave it plain junk.

**Check where the message actually points before marking it phishing** - a genuine account step and a lure share the same "verify your email" wording, so the wording alone never decides it.
A "verify your email", "confirm your account", or "finish setting up" notice whose sender and links are the brand's own genuine domain (`stripe.com`, `dashboard.stripe.com`, and the like) is a real account step someone set in motion - **needs-you** (go verify it), per the started-and-left-unfinished case above.
The domain the message resolves to is the tell; reserve the phishing mark for the lookalike or throwaway domain dressed up as that brand.

**Deception is the phishing signal, not money language.**
A genuine payment, transfer, or receipt notice from an established financial-service sender on its own real domain - a bank, a payments platform, a card issuer, a business-banking service - is an ordinary transactional notification: a receipt for a transfer that already happened reports something done and asks nothing, so it lands **fyi** the same as any other completed-event notice, however prominent the amounts, wire-transfer, or payee wording.
The phishing tells are the domain and link checks above.

The provider capability and the digest's report-on-approval handling live in `providers/<source>-provider.md` → REPORT-PHISHING and `engine/digest-core.md` step 3.

**Slack is a partial exception to the provider-capability rule above, and separately overrides junk classification for known contacts.**
See `providers/slack-provider.md` for both.
It also holds READ-IN-CONTEXT, which applies before a Slack item is triaged.

## The real-person test - `sender` on every item

Every verdict also records who wrote the item: **`person`** or **`automated`**.
It feeds the once-a-day 48-hour acknowledgement sweep, which acks only a real person left waiting.

- **person** - a human wrote these words to Russell.
  Judge by who wrote the words: a person's message delivered through a notification relay is `person`, the same way the relay rule above triages it.
- **automated** - a bot, an app, a system notification, a status or transactional notice, or bulk and marketing mail, however personal its tone.

When it's genuinely unclear, use `person`: an extra ack to a machine is cheaper than a real person left waiting with no word.

## The chaser test - `chaser` on every item

Every verdict also records whether the item's newest message moved the conversation forward.
It feeds the 48-hour acknowledgement sweep, which counts the wait from the conversation's newest message that isn't Russell's; a chaser leaves the wait where it was.

- **`chaser: true`** - the newest message carries nothing beyond a request that Russell answer what the conversation already holds.
- **`chaser: false`** - it carries any content of its own that the conversation didn't already hold.
  A message that both nudges and adds something new is `false`.

A Slack item whose preview spans several messages carries its newest one as `newestMessage`; judge that message.
When it's genuinely unclear, use `false`.

## Tie-breakers
- **auto-handle** is never a tie-breaker default: pick it ONLY when a provider AUTO-HANDLE rule clearly matches.
  Any doubt that the rule applies → fall back to **needs-you** (let Russell decide).
  Better to ask once than to auto-act on something that wasn't actually a standing decision.
- Unsure whether there's something to do → treat it as **needs-you** (prefer acting).
  An item whose text you couldn't read (an empty body, or one that is only HTML markup with no readable text) counts as unsure.
  An `Inline images:` line, or an image on the `Attachments:` line, names a picture you can't see that is part of the message.
  When what the sender is saying or asking can't be settled from the text alone, the item counts as unread, so also unsure; when the text carries the whole message, judge by the text.
- Nothing to do, unsure between **fyi** and **junk** → **fyi** (prefer keeping eyes on it).
