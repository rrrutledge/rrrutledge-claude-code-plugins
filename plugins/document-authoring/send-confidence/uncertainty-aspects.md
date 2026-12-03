# The aspects of uncertainty

Send-confidence estimates how likely a drafted message is to need a change before Russell sends it.
This file describes every aspect that makes a message uncertain, each with a rating scale a model rates, and closes with Kind, the reply-type label the judge assigns alongside them.
The scoring judge reads the whole file for every draft, and the writing reviewer reads its Rule coverage section.

Every aspect here describes the situation a draft is in, never whether the draft follows a writing rule.
Catching a broken rule is the reviewer's job, so a draft that breaks a clear rule is a review finding, not a sign of uncertainty.

Nothing here names a person, an organization, or quotes a real message.

## Rule coverage

How completely and unambiguously the writing rules settle the wording, tone, and structure choices this text makes.
The writing reviewer rates it from the text alone, after reviewing the text against those rules.
Rate what the rules settle, not whether the text complies: a choice the rules clearly settle counts as settled even when the text got it wrong, because that is a finding.

- 5 - every choice the text makes is settled by a clear rule.
- 4 - a minor choice falls where the rules are silent, and any reasonable reading lands in the same place.
- 3 - one choice that matters falls where the rules are silent or can be read more than one way.
- 2 - several choices that matter are unsettled.
- 1 - most of the text's choices are unsettled, as with a kind of message the rules don't address at all.

## Content latitude

How much of *what to say* the ask left for the writer to decide or find.
Latitude grows with every piece of content the writer had to supply itself: an answer or decision the draft makes on Russell's behalf, a fact or option it looked up rather than being handed in the ask or the inputs, anything it chose to add that the ask didn't call for, and which of several supplied facts it chose to keep or drop when the ask didn't say which ones mattered.

On a multi-person thread, which message and which person the reply answers is also content the writer chose when the ask didn't name them, and a thread with several voices rates 4 or higher.

A dictated decision does not settle the framing: when the message declines or redirects something in front of a group, how it acknowledges the other side, how firmly it states the reason, and how it phrases the alternative are all the writer's choices, so that rates 4 or higher even when every fact is supplied.

A message that hands someone a task also carries latitude in the purpose and plan behind it: when the ask names only the deliverable, the writer chooses the audience, the reasoning, and the sequence of steps, and correct supplied facts do not settle them, so that rates 4 or higher.

A long message covering several separate topics or asks also carries latitude: its structure, order, and which details to keep are all the writer's choices, and a complicated subject rates 4 or higher even when every fact is supplied.

- 1 - Russell handed over the actual wording.
- 2 - the intent and every piece of content are explicit; only the wording is open.
- 3 - the intent is clear, but some content had to be worked out, looked up, or chosen.
- 4 - a goal with several plausible approaches, or the draft decides something Russell hasn't decided.
- 5 - open-ended ("handle this").

## Fact support

Whether every factual claim in the draft is backed by the ask or the inputs.
A claim is a name, date, number, link, commitment, or statement of fact, and it is supported only when the ask or the inputs state it; a claim the draft inferred or invented is unsupported.
Check each claim's tense or status separately from the fact itself: stating a completed thing as upcoming, or a pending thing as done, is unsupported even when the underlying fact is backed.

The judge lists every claim and marks each supported or unsupported; code counts the claims and the unsupported claims, and the model reads the unsupported count.
An unsupported commitment the recipient would act on counts as three claims, since acting on it costs more than a wrong plain statement.

## Stakes

How much rides on this message landing exactly right, which makes Russell read it closely whatever the rules say.
Stakes come from the situation, not the length: a two-line message can carry the highest stakes.
A message touching money with a sponsor, funder, or other partner stacks three signals at once (money, an outside party, a relationship that matters) and rates 5 however well the text reads.

The signals of stakes:
- money, or a financial or accounting explanation, above all to an outside party;
- Russell being evaluated, as in a job search or a role;
- a commitment put in writing;
- pushback, conflict, declining, or bad news;
- a recipient who is visibly upset or emotional;
- an outside party, where the message speaks for Russell or an organization he represents;
- a relationship that matters to him.

- 1 - routine logistics or an acknowledgement, with no signal present.
- 2 - a plain informational reply, where getting a detail slightly off would cost nothing.
- 3 - one signal present in a mild form, or light tact needed.
- 4 - one signal clearly present.
- 5 - several signals together, or one in its sharpest form.

## Familiarity

How established Russell's voice already is with this recipient.
Code measures it from the number of other sessions that staged a draft to the same recipient, on a log curve that saturates at 20.
A stage that names no recipient (a reply carries its thread, not its addressee) leaves familiarity unmeasured.

A high count assumes an established register, so it misses warmth risk: one especially warm or appreciative reply to a familiar recipient can still need a heavier rewrite than the count predicts.

## Voice

Whose voice the message speaks in: Russell's personal life (family, friends, his own job search), or Russell speaking for the organization he leads.
Code reads it from the mailbox or workspace the draft is staged in.
Personal drafts have needed a change more often than the organization's.

## Unfilled placeholder

Whether the draft still holds a bracketed slot left for Russell to fill.
Code finds it in the draft text (`PLACEHOLDER_RE` in `send_confidence.py`).

## Kind

The type of reply the draft is, labelled from the draft and the ask.
Pick the one label that fits the draft's main purpose:

- scheduling - proposing or confirming times, or booking something.
- thanks-ack - thanks, or a bare acknowledgement.
- info-request - asking the recipient for something.
- decline - saying no, or turning something down.
- nudge - a follow-up on something unanswered.
- substantive-reply - anything that actually answers, explains, or decides.
