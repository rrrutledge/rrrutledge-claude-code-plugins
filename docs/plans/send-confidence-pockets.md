# Send-confidence: a ship gate that keeps auto-send

## Why

Auto-send is the end goal, so the ship gate [back-tests](#back-test-in-the-ship-gate) each kind of message before a model update.
Among drafts Russell sends himself, going out totally unchanged is the biggest aim.
Drafts below the bar may score worse under a new model that is better overall.
A ship gate that compares only average log loss lets a model with a better average take auto-sends away from a kind, so the gate gets a second check.
A weekly research pass will find new attributes to measure.

## Design

Reactions auto-send today, and written drafts are scored against the same bar.

### Outcome buckets

The model's fit, the back-test, the weekly report, and the research pass all sort outcomes the same way.

- **Good outcomes count together.**
  The draft went out unchanged, or with [cosmetic changes](#material-or-cosmetic-changes) only.
  Until [step E](#build-order) lands, a changed draft is good when at most 5% of its characters changed and any emoji is intact.
- **Misses count against the model.**
  Russell made a material change, discarded the draft for its wording, sent it back with feedback, or undid its auto-send.
- **Kept drafts count in the back-test.**
  A draft is kept when it has a good outcome, or it is an auto-sent reaction Russell left in place.

### Material or cosmetic changes

A change is material when it alters what the message says or asks, and cosmetic when the message says and asks the same thing.
A changed reaction emoji is material.

For each written draft that went out changed, a small AI call compares the draft with the sent copy and labels every change.
The labels are recorded with the outcome, including outcomes settled by the outcome sweep, which matches pending drafts to sent messages.
Past changed drafts are judged once from their saved sent copies.

### Reaction fix

The [reaction scoring fix](https://github.com/rrrutledge/rrrutledge-claude-code-plugins/pull/1567) makes a reaction's judged attributes enter at the center in the fit and the scorer.
A reaction has no text, so after the fix an effect learned on written drafts' claim counts will leave its probability alone.

### Back-test in the ship gate

A candidate first clears the overall check: its held-out log loss is no more than 0.01 worse than the live model's.
It is then fitted on all resolved drafts and back-tested before it's written as the live model.

The back-test re-scores past drafts under both the live model and the full-data candidate.
It covers every resolved reaction and every resolved written draft the current judge scored, auto-sent reactions included, each draft body once.
Both models score with today's scorer and the seed stage-time scoring uses, the body's hash, so the live model's verdicts match what it would do on that draft today.

**A candidate ships only when, for each kind of message, it passes at least as many [kept](#outcome-buckets) drafts as the live model.**
Kept drafts the candidate newly passes count toward its number, so the two models may pass different drafts within a kind.
Drafts with no kind label count together as one kind.

A held-back candidate leaves the live model in place.
The run record counts the kept drafts each model passes per kind, and lists each one the live model passes and the candidate fails, with the old and new floors and support.

A shipped model takes the number one above the highest model version on disk, so every version file stays.

### Undoing an auto-sent reaction

An undo takes the reaction off, and the draft counts as a [miss](#outcome-buckets) in the next fit and stops counting as kept.
The live model keeps passing the same drafts until a new model ships.

### Weekly report

The run record and the State of the Pod report show, for each kind and each confirmed cluster, how many resolved drafts the live model passes and how many of those Russell kept, so a kind or cluster that starts clearing the 90% auto-send bar is visible.
The report also shows what the run record holds for the [back-test](#back-test-in-the-ship-gate).
The [floor report PR](https://github.com/rrrutledge/personal-ai-pod/pull/632) adds each top-band draft's floor against the bar to the report.

### Weekly research pass for new attributes

Each State of the Pod run also looks for attributes the model should measure.

1. The report script gathers the week's resolved written drafts in two groups: good outcomes and misses.
2. The State of the Pod session hands both groups, with the list of current attributes, to a subagent.
   The subagent finds traits the good drafts share, the misses mostly lack, and the model leaves unmeasured, output traits included.
3. In its send-confidence walk-through, the session presents each candidate with the count of drafts in each group that show it and a few examples.
4. Russell picks which candidates become attributes, and the session opens a PR for each.
   The next refit fits the new attribute, and the back-test checks that model before it ships.
5. The session records the candidates he turns down, and later runs propose other ones.

## Build order

The steps, in build order:

- **A. Merge the reaction scoring fix.**
  This is the [reaction fix](#reaction-fix) above.
- **B. Add the back-test to the gate.**
  The change covers the refit, its docstring, and `send-confidence.md`.
- **C. Extend the State of the Pod report.**
  The [weekly report](#weekly-report) additions go in the run record first, then in the report in `personal-ai-pod`.
- **D. Add the weekly research pass.**
  The gathering goes in the report script and the walk-through step in the State of the Pod session's prompt, both in `personal-ai-pod`.
- **E. Judge changes as material or cosmetic.**
  It builds on B, and the [judgment](#material-or-cosmetic-changes) takes over the sorting of changed drafts.

A and B land before the refit on the night of Wednesday 2026-12-02, so that refit is back-tested as well as checked on log loss.
