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

## Change 1 - a design check in the lean pass

The lean reviewer gets Russell's request in his own words, quoted from the chat or the handoff, and the author's one-line purpose beside it.
A new first check runs before the reviewer reads the diff:

- **Sketch the smallest design first.** From Russell's words alone, the reviewer writes the smallest change that does the job, with a rough line count.
- **Compare the diff to the sketch.** A diff several times the sketch's size, or one that adds persistent state, refs, files, or bookkeeping the sketch has no use for, is a finding: it names the sketch and the lines it saves.
- **Name constraints Russell never stated.** A requirement in the purpose or the brief that drives extra code and that Russell never stated is a finding to put to him, quoted, before the code that serves it ships.

The two existing checks in `lean-reviewer-prompt.md` (every added line is used; the change is the smallest that does the job) follow the new one unchanged.

## Change 2 - fixes that grow the design reopen it

In the pre-PR loop, a correctness finding whose fix adds code to mechanism the PR itself adds (rather than code already on main) sends the change back to the design check, with the finding attached.
When the design check then finds a smaller design, the session restarts the branch from main on that design and drops the earlier commits.

## Change 3 - every miss Russell finds improves the review

The test for what counts is "Russell found it and the review did not", whatever kind of finding it is: size, design, a bug, naming, a missing test.
This mirrors the send-confidence loop (`learn-from-send.md`), where every message Russell edits before sending launches a learning session that updates the message rubric.

| Step | Who |
|---|---|
| Notice that Russell's comment on a PR, in chat or on GitHub, names something the review passed | the session that gets the comment |
| Write the brief: PR link, diff size, PR body, Russell's words verbatim, the review rounds and what each returned, the originating session's transcript path | script (`review_miss.py record`) |
| Print the spawn command for a learning session, the same launcher `send_confidence.py` uses | script |
| Diagnose which pass should have caught it, and whether the reviewer read past a check, the checks had a gap, or the reviewer got the wrong inputs | learning session |
| Fold the lesson into the reviewer prompt or the `pr-code-review` steps, run the writing review on that prose, open one PR | learning session |

The brief needs each review round's output, which nothing keeps today.
So `pr-code-review` gains one step: after each round, the session saves the reviewer's reply with `review_miss.py log`, keyed by branch.

A lesson lands in one of two homes:

- **A check a reviewer should apply** goes into `lean-reviewer-prompt.md`, which becomes the home for every check the skill owns, correctness lessons included, since the built-in `code-review` skill takes no edits.
- **A gap in the process** (what the reviewer is handed, when a round reruns) goes into `pr-code-review/SKILL.md`.

The success signal matches that loop's: over time, Russell's PR comments stop finding things the review passed.

## Open question

Should the learning session also fix the handoff-writing guidance in `handoffs.md` when the root cause is a brief that hardened Russell's words into constraints, as here?
That file lives in OneDrive, outside this repo, so its fix would be a direct edit rather than a PR.
