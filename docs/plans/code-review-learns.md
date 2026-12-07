# Code review that catches what Russell catches

## What happened on PR 1748

The [over-built PR](https://github.com/rrrutledge/rrrutledge-claude-code-plugins/pull/1748) added 315 lines; the [replacement](https://github.com/rrrutledge/rrrutledge-claude-code-plugins/pull/1754) added 51.
`pr-code-review` runs two passes each round: a correctness pass (the built-in `code-review` skill) and a lean pass (`lean-reviewer-prompt.md`, which looks for code the change doesn't need).
The session ran three lean rounds and two correctness rounds.
All three lean rounds returned CLEAN.

The lean reviewer saw only the author's solution, never Russell's request.
Each round's purpose statement described the design itself, for example "deletes every collected lesson branch from origin and holds a conflicting one in a local ref".
Measured against that, every line was needed.

Each correctness fix then grew the design.
Every one was a bug inside the local-ref bookkeeping, and each fix added more bookkeeping.
Nothing in the loop asked whether the bookkeeping should exist.

The design itself came from the handoff brief, which turned Russell's words ("those other branches should just be deleted ... what else are we going to do with them around?") into two hard constraints he never stated: nothing stays on origin after the daily run, and no lesson is ever lost.

## Change 1 - a design review before any code

Today nothing reviews the design before coding starts; the PR 1748 session went from the brief straight to code.
A new `design-review` skill in `git-workflow` runs before the session writes a line of code.
It loads at the moment a session cuts a branch for code work, which `git-workflow` already covers, and its reviewer runs from a new `design-reviewer-prompt.md`:

1. **The session writes a short design note.**
   Russell's request quoted in his own words from the chat or the handoff, the design in a few sentences, a rough line count, and every constraint the design serves, each marked with where it came from.
2. **A cold reviewer sketches its own design.**
   It reads Russell's words alone, writes the smallest change it would make, with a line count, and only then reads the note.
3. **The reviewer compares the two.**
   A design several times the sketch's size, or one that adds stored state, refs, files, or tracking the sketch has no use for, is a finding that names the smaller design.
   A constraint Russell never stated that drives extra code is a finding too.
4. **The session settles the findings before coding.**
   It takes the smaller design, or keeps its own with a reason in the note.
   A constraint Russell never stated goes to him as one short question that quotes the brief's wording of it, before the code that would serve it exists.

The note costs a few lines for a small change, and its line count is the yardstick the lean pass measures the code against (Change 2).

## Change 2 - the lean pass checks the code against the reviewed design

The lean reviewer gets Russell's words and the reviewed design note in place of a purpose the author writes at review time.
A new first check compares the diff to the note: code well beyond the note's line count, or mechanism the note doesn't name, is a finding.
The two existing checks in `lean-reviewer-prompt.md` (every added line is used; the change is the smallest that does the job) follow it unchanged.

## Change 3 - fixes that grow the design reopen it

In the pre-PR loop, a correctness finding whose fix adds code to mechanism the PR itself adds (rather than code already on main) sends the change back to the design review, with the finding attached.
When the design review then finds a smaller design, the session restarts the branch from main on that design and drops the earlier commits.

## Change 4 - every miss Russell finds improves the review

The test for what counts is "Russell found it and the review did not", whatever kind of finding it is: size, design, a bug, naming, a missing test.
This mirrors the send-confidence loop (`learn-from-send.md`), where every message Russell edits before sending launches a learning session that updates the message rubric.

| Step | Who |
|---|---|
| Notice that Russell's comment on a PR, in chat or on GitHub, names something the review passed | the session that gets the comment |
| Write the brief: PR link, diff size, PR body, Russell's words verbatim, the design note, the design review and each code review round with what each returned, the originating session's transcript path | script (`review_miss.py record`) |
| Print the spawn command for a learning session, the same launcher `send_confidence.py` uses | script |
| Diagnose which pass should have caught it, and whether the reviewer read past a check, the checks had a gap, or the reviewer got the wrong inputs | learning session |
| Fold the lesson into the reviewer prompt or the `pr-code-review` steps, run the writing review on that prose, open one PR | learning session |

The brief needs each review round's output, which nothing keeps today.
So `design-review` and `pr-code-review` each gain one step: after each review, the session saves the reviewer's reply with `review_miss.py log`, keyed by branch, and `design-review` saves the note the same way.

A lesson lands in one of three homes:

- **A check a reviewer should apply** goes into that reviewer's prompt: `design-reviewer-prompt.md` for a design miss, and `lean-reviewer-prompt.md` for anything in the code, correctness lessons included, since the built-in `code-review` skill takes no edits.
- **A gap in the process** (what the reviewer is handed, when a round reruns) goes into the `design-review` or `pr-code-review` `SKILL.md`, whichever runs the step.
- **A brief that hardened Russell's words into constraints** gets its fix in the handoff-writing guidance, `handoffs.md`, through a PR on its mirror in personal-ai-pod's `global/` folder.

The success signal matches that loop's: over time, Russell's PR comments stop finding things the review passed.

## Decided

- **Russell reviews no designs.** The design review is a cold reviewer; Russell hears only a constraint he never stated.
- **A brief at fault gets fixed too**, in `handoffs.md` as above.
- **Moving `handoffs.md` into a plugin skill** is a separate change: a plugin reaches every machine with the marketplace installed, the work computer included.
