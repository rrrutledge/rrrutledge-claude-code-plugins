---
name: authoring-rules
description: "The writing rubric for any shipped text: code comments, skill prose, READMEs, docs, PR bodies, commit messages, messages. Load when authoring or reviewing."
---

# Authoring rules (shared rubric)

Every rule here is an **artifact rule**: you can tell whether it was followed by reading the finished text, together with the scripts it runs when the text is skill prose, or the exchange it lands in when the text is a message.
That is what makes this set shared.
The writer loads it to compose against; a reviewer loads the same file to check against, so the two can never drift.
These rules are the Draft-step rubric of the three-step flow in `writing-flow` (draft, review, then stage or ship).

Each rule states the behavior, then a **Check** giving the surface forms that usually indicate it was broken, and where those forms are innocent.
The forms are evidence, not the rule: one appearing is not automatically a violation, and a violation that uses none of them is still a violation.

Rules that constrain *how you get there* rather than what lands (draft then revisit, verify line by line, run the overlap search before adding a bullet, re-read the whole file after a removal) are writer-only and live in `writing-flow` and `document-authoring`.
A reviewer holding only the output cannot evaluate them.

Medium-specific rules - register, warmth, asks, links, personas, emoji, sign-offs, nudges - live in `message-rules`, the companion rubric.
They are reviewable, but only for outward messages, so a reviewer loads `message-rules` alongside this file for a message (per its **Situation index**) and this file alone for anything else that ships.

---

## The rules

**Present tense in shipped artifacts; before/after only in change-explanations.**
Where the text lands decides which applies, not how useful the history feels.
- *Ships and stays* (docs, `SKILL.md`, README, code comments, docstrings, config prose): every sentence answers "how does this work today".
- *Explains a change* (chat with Russell, a PR body, a commit message): before/after is the point.

Rationale is in scope; provenance is not.
"Deletes the entry so a later run doesn't re-litigate it" is a why with no history in it.
This bars a second kind of provenance too: the artifact narrating **its own earlier drafts**. The reader has never seen a prior version, so "an earlier draft summed these to $4,250" or "this section previously said" or "now corrected to" describes something invisible to them. A correction lands as the current fact, stated once, as if the text had always read that way - not as a diff against a draft only the author saw.
A change that removes something gets the same treatment: write each touched file as if the removed thing had never existed, describing what this artifact does now in the words that behavior alone would call for.
Removal residue usually carries no history words, so the test is existence rather than parsing: would this sentence, step, label, or reason be written if the removed thing had never been here?
A mention elsewhere that still assumes the removed thing is the drift case of "One concept, one canonical place".
**Check:** does the sentence parse without knowing a previous state - of the system, or of this document? Watch for "used to", "no longer", "instead of the old", "we tried X", "this replaces", "formerly", "previously", "by hand", "what X did before", and the self-referential forms "an earlier/previous draft", "an earlier version", "this used to say", "now corrected/fixed/updated", "we've since revised".
For a change that removes something, also apply the removal test above to every sentence in each touched file, changed or not.
Watch for a step or clause whose only job is to say an action doesn't happen here ("leaves X alone", "doesn't touch X", "skips X"); a statement that another process now owns, handles, or decides what this one dropped; a label, heading, or qualifier that only distinguished the removed sibling (an "X facet" or "X step" name with no sibling beside it, "both", "either", "each of the two", "one PR carrying" where one kind remains); and a reason that defends this artifact against the removed alternative.
Innocent: "used to" as passive voice, where *used* means employed - "the key used to sign the token", "a script used to validate input".
The test is whether the sentence needs a previous state *of the system or of the document itself* to parse.
A boundary that a reader would otherwise get wrong today, stated as this artifact's own scope, is current behavior rather than residue.

**State guidance positively.**
Describe the desired behavior directly; a correction names only what to do, not the rejected alternative alongside it.
A mistake that recurs after the text ships, or one you foresee while writing that the instructions in place leave uncovered, gets a sharper positive instruction; each recurrence is the cue to state the action more clearly again.
For a foreseen case those instructions may already cover, `writing-flow`'s Draft step says when to add words.
A single standalone negative guardrail is a rare last resort, kept for a mistake that survives repeated rounds of sharpening.
A single-valued fact forecloses its alternatives the moment it's named - stating which branch a PR targets already rules out every other branch, so state it once and let it stand alone.
**Check:** a "don't do X, do Y" couplet where "do Y" alone would carry it; a definition that says what something is for and then appends what it is not for ("A is for X; not for Y", "goes on X instead, not here"), where the positive half stands alone; a trailing or parenthetical clause that rules out the alternative after the right thing is named ("by title, never by id", "(the title only; the id stays hidden)"); a prohibition where a recipe would bind better.
Innocent: a standalone guardrail that meets the last-resort condition above; a quoted reading a piece should give its audience set beside the reading to head off, where the contrast is the point being made.

**Frame in the positive affirmative.**
Describe a subject by what it is and what it did, not by what it lacked or fell short of - "I had to learn it" carries what "I was behind" only concedes, and "it spread because it worked" says positively what "a thing that doesn't work dies" states as the absence of failure.
The affirmative names the action taken or the fact established; the deficit framing describes the same reality as a shortfall, which reads smaller and pulls the eye to what was missing.
What has to wait on something is told as what will happen once it arrives; in an outward message, `message-rules` decides whether that next step is stated at all.
**Check:** a sentence built on a lack or a shortfall - "was behind", "didn't know", "never managed to", "failed to", "couldn't", "hard to do X before Y", "can't yet", "a thing that doesn't work" - where the same point states as an action taken, an action to come, or a fact established.
Innocent: a scar deliberately anchoring a posture, and an honest limitation or gap stated plainly, where recasting it positively would misrepresent it (a cover letter's owned domain-gap, a risk called out to leadership).

**Make the general statement carry it; a wanted example means it's too weak.**
When writing guidance meant to be reasoned from - a classifier rubric, a SKILL.md, an agent prompt, a review checklist, any doc - state the general condition that decides new cases, strongly enough to stand on its own.
Reaching for an example to make the point land is the signal the general statement is too weak: sharpen the statement until it needs none, rather than illustrating it.
The general condition is what catches the next case; a named example only ever covers the one that already came up.
A real, named organization, repo, or person carries this cost even when the general statement is already strong enough to stand alone without any example: the reader applying the rule later brings full runtime judgment to whatever situation is actually in front of them, so naming an actual instance still narrows the rule to the one case that prompted it and goes stale the moment that instance's own practice changes - illustrate with the category of case.
**Check:** an illustrative example offered to clarify or ground a rule - "e.g. X", "such as A, B, C", "for example …", a named sample case - standing in for a stronger general statement; a real, named organization, repo, or person embedded as illustration, present even when the general statement is otherwise strong.
Innocent: the Check lines' own surface-form evidence, which is a reviewer's detection cue rather than guidance being illustrated; a genuinely closed, finite set with no further members possible; and a change-explanation (see above), where naming the actual instance is what lets the reader evaluate the specific decision in front of them.

**Give the reader only the information they lack.**
Build what you tell someone from what is new to them, and leave the rest with them: what their own role or work already tells them, and what they have already said, seen, or been told.
Leave out what they already know even when the request you're drafting from includes it.
**Check:** a sentence telling the reader about their own system, work, or decision, how to do something they know how to do, or a fact an earlier exchange gave them.
Innocent: a reminder of something old enough to have faded, and a restatement another rule calls for.

**No helper tail.**
Stop the moment the point is made.
This is the closing-sentence case of **Give the reader only the information they lack**.
Treat any sentence after the main point as guilty until proven necessary: cut reassurance, offers, hedges, and invitations to react.
An offer or invitation to react routed through the reader to someone else is still a tail even though it reads as answering the reader's own stated offer rather than one you're extending yourself; redirection doesn't exempt it.
A closing nudge to use access or instructions the reader asked for is a tail too; inviting a look at a deliverable they haven't seen stays governed by `message-rules`.
**Check:** watch for a close starting "happy to", "let me know if you'd like", "if you'd rather", "hope this helps", "feel free to", a closing nudge to use what was just handed over; a final paragraph restating what was already said; unrequested reassurance; an offer or invitation addressed past the reader to a third party.
Innocent: a genuinely open decision, asked directly and stopped there.

**Skill prose carries only the steps that need the running Claude session.**
In a `SKILL.md` or other skill instructions, a step whose commands, and every branch on their output, can be written down in advance belongs in a script the skill runs.
A how-to doc or runbook for a repeatable procedure splits its steps by the same test: a script it points to holds the steps whose commands and branches can be written down in advance.
The prose keeps the steps that need judgment, Russell's own action, and the calls to harness tools a script can't make.
A step whose commands and branches can be written down in advance, and that the session has run with no script yet, gets written as a script in that same session.
A script runs the same way on every invocation and spends no tokens doing it, so the skill's behavior stays fixed across runs.
Once a step lives in a script, the skill names the call and the decisions the session makes from what it returns; how the script does its work lives in the script's header comment, its one canonical home.
Test every sentence that describes a script the skill runs: would the session carry out this step just as correctly without the sentence, because the script does it whatever the session knows?
If so, the sentence restates the script, and it goes.
The skill loads into context on every invocation, so a sentence the session never acts on costs tokens each run and buys nothing.
A sentence stays when the session acts on it - choosing an argument, deciding something from an output, or carrying a result to Russell.
**Check:** a numbered step whose body is a CLI command with its flags; consecutive steps that each run a command and branch on its output ("if it reports X, run Y"); a wait or poll described in prose; a fixed command sequence the session runs on every invocation; a sentence describing what a script the skill runs does on its own - what it matches, filters, drops, computes, or falls back to, or an output field the session never acts on; in a how-to doc or runbook, a run of numbered steps that are fixed commands, API calls, or template copies, with no script it points to.
A restatement reads as plain explanation until it sits beside the script, so this check reads the scripts the skill runs alongside the prose.
Innocent: one invocation of the skill's own script with its arguments; a reference list of a CLI's commands the session picks among by judgment; a command inside a step that otherwise needs judgment; a few words naming what a script produces, enough for the session to know what to run and where its output lands; a doc step that needs judgment or Russell's own action.

**A skill description states its trigger, briefly.**
All installed skills' descriptions share one budget in the session's skill listing, and an over-budget listing drops whole descriptions, starting with the least-used skills.
A `description` says what the skill does and when to load it, and the body carries the detail.
Aim for 130 characters; go up to 200 when a session needs more trigger wording to match a request or to tell neighboring skills apart.
**Check:** a frontmatter `description` over 200 characters, one over 130 whose extra length is not trigger wording, or one listing steps, mechanisms, or options that don't help decide whether to load the skill.

**One concept, one canonical place; everywhere else points to it.**
A concept gets a single home that states it in full; other sections of the same document, and closely-linked docs, reference that home rather than restating it.
When you name a canonical source - a registry, a config file, another doc - let the pointer carry it; don't also summarize the content you delegated there.
When a concept the document already covers is asserted again somewhere else - a second full explanation, or a partial re-listing that states the same facts in its own words - unify the two and have one cross-reference the other, so a later change touches one place instead of leaving copies that drift apart.
The test is whether the second mention can drift from the first: a pointer or a recap that defers to the canonical spot can't, an independent restatement can.
The same drift runs the other way too: when the canonical spot itself changes, any other mention elsewhere that assumed the old version is now the copy that's drifted, for the same reason an independent restatement would be, and needs updating to match.
For skill prose, the closely-linked docs are every file in the skill's folder and every file the skill names, plus the always-loaded instruction files: the global `CLAUDE.md` and the `CLAUDE.md` of the repo the skill lives in.
A skill that applies one of their rules points at it, unless the skill ships in a plugin other people install: their sessions load their own `CLAUDE.md` files rather than Russell's, so the skill keeps its own single home for the rule.
A skill states its order once, in one numbered flow or run table, and any recap points back to it; a rule several steps apply has one named home those steps link to.
A checklist, symptom list, or index over a skill's rules is a set of pointers: each entry names its check or symptom, links the rule's home, and carries only what is unique to the entry.
An exception to a rule lives with the rule, so the rule's home states it in its scoped form.
A pointer reaches only a reader that loads its target: when different sessions load different files of one skill, a rule's home is a file every session that applies the rule reads, and the prompt a script writes for a session is skill prose that points there like any other file.
**Check:** the same concept asserted independently in two sections, or across two closely-linked docs, with neither deferring to the other - including two lists or definitions of the same thing whose wording already differs; a sentence naming a source as authoritative for X ("see Y for Z", "Y is the source of truth for Z") followed by an inline restatement of that same X; a file that says it doesn't restate a thing and then restates it; a skill restating a rule from an always-loaded `CLAUDE.md`, or a value a registry file holds, as its own; a checklist or symptom list whose entries restate the rules they index; a skill's order told in more than one view (an intro, a chart, a gates list, step summaries, a closing recap) where the views restate the steps rather than point to them; an absolute rule in one file ("never", "always", "only") with a scoped exception to it in another; a pointer to a home the reading session never loads; a script's prompt string that restates a rule instead of pointing to it; or any mention elsewhere in the document - a cross-reference, a heading pointer, a pronoun, a worked example, a restated detail - that assumed a fact, section, or heading a change just altered or removed.
Innocent: a brief cross-reference or a one-line recap that points to the canonical explanation rather than re-deriving it; naming in a few words what a source covers; quoting one specific value the reader needs right now while pointing to the source for the rest; a skill in a plugin other people install keeping its own home for a rule Russell's `CLAUDE.md` files also state.

**Keep a collaborator's exact wording.**
When incorporating text a named collaborator wrote, use their words as written - it acknowledges the effort they put in.
Change it when you can name a concrete reason, and name that reason when presenting the change.
A gap they left goes back to them to fill, so the copy stays theirs.
**Check:** a collaborator's sentence merged into a document with different wording and no stated reason; copy invented to fill a place their text left empty.
Innocent: trimming or reformatting that leaves their words intact; a change whose reason is named alongside it.

**No em dash.**
Use a spaced hyphen ` - ` instead.
**Check:** the character U+2014 anywhere in authored text.
Innocent: text quoted verbatim from someone else, where changing it would misquote them.

**Anchor every link on descriptive text.**
Write "see the [incident report](URL)", never a bare `https://…` in prose.
**Check:** a bare URL outside a code block.

**Name the specific thing, not the category.**
"token cost" not "cost", "the deploy" not "it".
A noun that comes in kinds takes the word saying which kind when the point depends on it, even where a neighboring sentence implies it.
**Check:** can you point at what each noun refers to without reading around it?

**Say what the work's own names stand for.**
A name or phrase the work uses for its own mechanism means something to whoever has read the code or rules behind it.
A reader who has to decide something from your text gets the behavior in everyday words - what happens, to what, and when - in place of that name, or beside it where it first appears.
**Check:** a term taken from a codebase, skill, or config, or coined while doing the work, that the text leaves unexplained, or explains only by another such term; could a reader who has never opened the work picture one instance of it?
Innocent: a name the reader has used themselves, a product's public name, and text whose reader works inside that code, such as a code comment.

**Say it plainly.**
**Check:** staged oppositions - "it's not just X, it's Y", a wrong or easy path set up only to reject it for the right one, or two balanced clauses held in tension; rule-of-three flourishes; vivid metaphors and set-phrase idioms, a correspondent's idiom restated as your own words included; an amplifier stacked on a noun where the plain noun would do ("great", "such an important") - reserve "great" for a standalone exclamation or genuine singular praise.
Innocent: the quoted contrast of readings that **State guidance positively** allows.
Sentence length and rhythm are drafting judgment rather than a decidable check, so they stay in `document-authoring`.

**State facts without editorializing.**
**Check:** cheerful labels ("the good news is", "you're all set"); unsolicited reassurance, including a consoling frame invented on the writer's behalf about someone else's setback ("the effort wasn't wasted") rather than the writer's own actual reaction; a release from an apology or worry the recipient never voiced ("no apology needed"); hedging something already confirmed ("looks like", "turns out").

**Bold lead-ins on bullets.**
Start each bullet with a bold 4-7 word key phrase, then the detail.
Put an intro sentence above a list, with a blank line before the list.
A list of named people or entities (a per-contact status roster) bolds just the name; let the sentence that follows carry the status.

**Plain words over corporate and AI filler.**
Raise or mention something with "mention", "tell you about", or "let me know".
**Check:** "flag", "flagging", "flagged" used to mean raising or mentioning something, "leverage" as a verb, "streamline", "as per", "kindly", "delve", "furthermore", "moreover", "I wanted to reach out", "I hope this message finds you well", "please don't hesitate to", "I'm excited to share", "honestly" as a hedge opener, "quick" as a softener ("quick question", "a quick find").

**Semantic line breaks in markdown source.**
Within a paragraph or a multi-sentence bullet, start each sentence on a new line.
Rendered output is identical, but a one-sentence edit then touches one line instead of marking the whole paragraph changed in the diff.
**Check:** markdown source only. Never applies to a message composed in a web UI, where there is no source to diff.

**Never reference coffee, alcohol, or drinks.**
Not Russell's own, and not as a suggestion to someone else - pick a neutral alternative or omit.
**Check:** coffee, alcohol, beer, wine, cocktails, or "grabbing a drink" named as Russell's activity or offered to another person.

---

## Where the rules pull against each other

These tensions are real, not drafting mistakes.
Each is resolved by a stated boundary rather than by judgment in the moment, so the writer isn't left arbitrating mid-sentence.

| Tension | Boundary that resolves it |
|---|---|
| "Explain the why" vs present-tense-only | Rationale (why it behaves this way now) is in scope. Provenance (what it replaced) is not, and removal residue offered as rationale counts as provenance, per the present-tense rule's removal test. |
| "Be useful" vs no helper tail | Usefulness goes in the substance. A closing offer adds nothing the reader doesn't have. |
| "Be precise about the failure" vs state guidance positively | Sharpen the positive instruction first, and again on each recurrence; a standalone negative guardrail is a rare last resort for a mistake that survives repeated sharpening. |
| Concrete examples aid clarity vs make the general statement carry it | Strengthen the general statement until it needs no example; a wanted example is the signal it's still too weak. The Check lines' surface-form evidence is a reviewer's detection cue, not an example illustrating guidance. |

When a rule and an active writing goal pull opposite ways, the goal usually wins by default, because the goal is what you're holding in mind while composing.
That is the failure this rubric exists to make checkable, and the reason a reviewer reading cold catches what the author stared past.
