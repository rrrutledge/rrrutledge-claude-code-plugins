---
name: writing-review
description: "Cold review of prose against Russell's rules. Use after writing or editing any prose, before handing it over, or to check a diff or doc for voice and style."
---

# Writing review

Runs prose through at most two review-and-revise rounds against the shared rubric in `authoring-rules`.
This is the counterpart to code review: same posture, different rubric.

## Why this exists as a separate agent

A writer holds two things at once - the rule and the goal it conflicts with.
The goal is active and the rule is passive, so under pressure the goal wins.
A docstring author working on "explain why this script exists" writes "in place of the snippets it used to author fresh into `.tmp/`" while holding a rule against exactly that, because the rule is not what they are thinking about.

A reviewer has no competing goal.
Reviewing is the whole job, so there is nothing for the rule to lose to.
This is the same reason code review catches what the author read past.

**Dispatch the reviewer as a subagent, always.**
Running the check inline, in the session that wrote the prose, reproduces the exact blindness the review exists to correct.
The reviewer must come to the text cold.

**Dispatch it as this plugin's `document-authoring:reviewer` agent, with the `model` parameter left off.**
The agent's definition picks the model, and a `model` on the call overrides it.
It starts without any `CLAUDE.md` or the skill list, which keeps each review cheap, so the brief names every file it needs.
Name a `CLAUDE.md` in the brief only when step 1 below collects it.

## When to run it

This is the **Review** step of `writing-flow`, the cold pass every piece of writing runs before it stages or ships.

- After authoring or editing any shipped prose, before handing the work to Russell.
- When asked to check a branch, a PR, or a diff.
- When asked to review an existing document on its own terms.

Which mode each case collects - diff or whole-document - is "How to run it" step 1's call, not this list's.

## How to run it

1. Collect the text under review.
   Default to diff mode - `git diff <base>..<head>` restricted to prose-bearing files - any time the text lives in a file that already existed before this change.
   Reserve whole-document mode - the file itself - for a brand-new file with no `<base>` version to diff against, or an explicit, standalone request to review an existing document for its own sake, unrelated to any specific change.
   Whole-document mode has no "stay on what changed" guardrail: it reviews everything the file contains against the rubric, so picking it for an existing file under active change reopens prose the change never touched.
   When the text is skill prose, also collect the path of every closely-linked doc that `authoring-rules`' "One concept, one canonical place" lists for a skill, `CLAUDE.md` files included, so the reviewer can find each copy of a rule the change touches.
   When the text is any other repo doc or a code comment, collect the path of the repo's `CLAUDE.md` for the same purpose.
   When the text is a PR body, quote in the brief the "Explaining a code change" rule from the global `CLAUDE.md`'s Voice section.
   Collect the current path of every script the skill runs too, for the script test in `authoring-rules`' "Skill prose carries only the steps that need the running Claude session".
   A change that edits a script brings in every skill that runs it (search the repo for the script's file name), whether or not the skill's own prose changed, because behavior moved into a script is what leaves a skill restating it.
2. Skip `.tmp/`, apart from a message or PR body staged there for this review.
   Plans, specs, handoffs, and staged commit messages live there, and they are change-explanations rather than shipped artifacts.
   Different rules apply to them, so reviewing them against this rubric produces false findings.
3. Dispatch the reviewer agent using `reviewer-prompt.md`, giving it the text, the rubric path, and any linked doc and script paths from step 1.
   For an outward message, also give it the recipient's last message and the thread around it, saved to a `.tmp/` file, the `message-rules` core path and the path of each situation file the writer read, from the situations the writer named.
4. Revise against the findings you accept, then dispatch a **fresh** reviewer on the revised text.
   A reviewer that has already seen an earlier draft reads its own prior findings rather than the words in front of it.
   A first review that leaves the text unchanged ends the loop.
5. The fresh reviewer's pass on the revised text is the second and last review.
   Revise against the findings you accept from it, and go straight to step 6.
6. Mint the review receipt on the exact file the gate will check, so it lets the work through:
   `python "${CLAUDE_PLUGIN_ROOT}/hooks/verify_gate.py" mint <file>`.
   For an outward message, mint the body file the stage command passes as `--body-file` / `--json`, adding the final round's rule coverage rating and uncertain spots per `document-authoring`'s `send-confidence.md`; the gate scores the draft from that receipt when it's staged.
   For shipped prose, mint each changed markdown file the PR will carry, so `gh pr create` passes.
   Mint after the loop above has ended, on the text you're keeping; any edit after the mint needs a fresh review and a fresh mint, since the receipt binds to the file's content.

**The loop finishes before Russell sees anything.**
He gets the work, not the findings, and not the rounds it took.

What reaches him depends on how the loop ended:
- **Clean, or every finding fixed** - the work alone.
- **Ended on a disagreement** - the work, plus one line naming the finding and why you rejected it.

## The stage gate

The Verify step is contractual, not advisory: a PreToolUse hook (`hooks/verify_gate.py` in this plugin) blocks the moment a piece of writing would reach Russell until a fresh receipt exists for that exact content.
It guards the two surfaces that reach him - an outward message when a stage command puts it where he sends it, and a PR when it opens for him to read on the Files Changed tab.
On a PR the same gate also holds the diff's code to a code review, and its one block message lists both kinds; the `git-workflow` plugin's `pr-code-review` skill is the code half.
The receipt attests that the review loop ran and ended on this exact text; it never judges the verdict, so the standing-to-disagree rules below still hold - text you reviewed and chose to keep over a finding mints the same way a clean one does.

**Outward messages.**
The gate blocks the mail-staging commands until a receipt exists for the body file's content.
It covers personal Gmail and personal Outlook (`--reply` / `--reply-all` / `--draft-new` / `--send-self`, keyed on `--body-file`), work Outlook (`create-draft` / `create-reply-all` / `create-reply`, keyed on `--json`), Slack (`slack.js --create-draft` / `--send`, keyed on `--body-file`), the Teams send (`teams-chat.js send`, keyed on `--body-file`), and the Teams browser composer (a browser-chauffeur `--cdp-port` run that declares its body via `--body-file`), and it denies the native Gmail connector's compose and send verbs with a redirect to the `gmail` skill's `gmail.js`.
A body with no letters (a bare emoji reaction) carries no prose and is exempt.
The Teams composer types into a web page rather than a command argument, so `message-draft` routes its body through a reviewed `.tmp` file and drives the composer with `--body-file` on the browser-chauffeur run, which is how the gate reaches it; a composer run that declares no body file is a screenshot or a scrape, not a stage, and passes straight through.

**Shipped prose.**
A skill, a README, or a repo doc reaches Russell when a PR opens, so the gate fires on `gh pr create` - the moment the prose lands on the Files Changed tab (a draft PR counts; Russell reviews drafts there).
It does not fire on `gh pr ready` or `gh pr merge`, which act on an already-open PR whose prose he has already seen - those are the time-to-merge step, not a fresh prose-reaches-Russell moment.
The hook computes the PR diff itself and blocks unless every changed markdown file that ships has a fresh writing-review receipt for its current content.
The receipt is a freshness check on the file's current content: the review itself stays diff-scoped per "How to run it" above, and the mint targets the whole file, per step 6.
Markdown under `.tmp/` and a top-level `handoffs/` is exempt - those are change-explanations, not shipped artifacts.
Mint each changed prose file after its review, so `gh pr create` lets the PR through; a learning session's PR step already runs the review, and mints there so it composes with this gate rather than fighting it.

When a stage or PR is blocked, the block message names the exact file(s) and the mint command to run, so the path through the gate is always one command away.

## Standing to disagree

You may reject a finding, and sometimes you should: the rule can be tighter than Russell's actual practice, or keyed on a condition that does not fit this text.

Rewriting to satisfy a finding you believe is wrong is the worse failure.
It degrades the text and it hides the fact that a rule needs adjusting, so the same bad finding returns forever.

The guard runs the other way too.
Revising is work, and "the reviewer is wrong" is the cheapest way out of it.
Before rejecting, state which of the two applies - the rule is tighter than practice, or its condition does not fit here - in one sentence.
A rejection you cannot put in those terms is avoidance, so revise instead.

## Learning from rejected findings

A rejected finding says the rule is tighter than practice or its condition is too narrow.
Both are worth folding back into the rule, but the two sources carry different weight.

**Russell rejects one** - strong signal, act on it.
Distil which of the two it was and revise the rule per `writing-flow`'s Draft step, as a PR against this repo.

**The writer rejects one** - weak signal on its own, because the writer is the party being criticized and has an interest in the finding being wrong. Worth acting on when the same rejection recurs across independent sessions, which no single session can see. Note it in the PR that carries the work, so the pattern is visible later.

`document-authoring`'s `learn-from-send.md` covers outward messages, where a draft-versus-sent diff exists.
Shipped artifacts have no such diff, so a rejected finding is the only correction signal they get.

The goal is convergence, and the success signal is the same shape: over time, the loop should end clean on the first round.

## Scope

`authoring-rules` is the rubric for anything that ships.
When the prose is an outward message, the reviewer loads `message-rules` for its message-specific rules as well, and `reviewer-prompt.md` tells it how.

Rules belong in those two files, never in the prompt and never here.
A rule stated in more than one place drifts, and the copy the reviewer reads is the one that goes stale.
