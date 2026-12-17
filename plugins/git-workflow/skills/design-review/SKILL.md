---
name: design-review
description: "Cold review of a code change's design before any code. Use when cutting a branch for code work, before the first line is written."
---

# Design review

A cold reviewer checks the design against Russell's own words, the project's existing features, and its existing way of doing things before any code exists, so an over-built design costs a few sentences to fix.
`pr-code-review` later measures the code against the note this review settles.

`<review_miss>` below is `python "<this skill's folder>/../pr-code-review/scripts/review_miss.py"`.

## How to run it

Run each step with the work's branch checked out, since the log is kept per branch.
A refactor stack (`git-workflow`) takes one design review, run on the refactor's branch, whose note covers both PRs; the behavior PR's code review reads that note.

1. **Write the design note** to `.tmp/design-note-<branch, with each / as ->.md`:
   - **Russell's words.** His request quoted verbatim from the chat, or from the handoff's quote of him.
   - **The person and their goal.** Who uses what the change makes, the moment they use it, what they are trying to get done, and how the design gets them there.
     Mark the goal as Russell's words or the session's inference.
     When his words leave the goal open and the design turns on it, ask him before going on.
   - **The design.** What the change does, in a few sentences; two sentences carry a small change.
   - **Rough size.** Net lines of code the change adds, lines added minus lines removed.
   - **The existing feature.** Any feature that already serves the same or a close need, and how the change joins it as one.
   - **The project's existing way.** How the project already does each technical job the change does, as the **Implementation** bullet in Step 1 of `design-reviewer-prompt.md` defines it, with the files that do it, and every other place the change has to refactor or migrate so the project still does that job one way, and every place holding its own copy of a job the change edits, merged into one function the edit goes in.
   - **The broader pattern.** The answer to the broader-pattern question in Step 1 of `design-reviewer-prompt.md`: the other cases foreseen and where the next one is added, or why none can be.
   - **The reverse and what stays behind.** For each operation the change builds or documents, how someone undoes it, and what a later reader still has to work from once any cleanup the change schedules has run.
     Each is covered in the change or ruled out with a reason.
   - **The proof.** How the change is shown to work, and which tests ship in the diff; a check that others rely on to fail ships with the test that makes it fail.
     Read the test tool's documented limits before planning on it, and name the ones that shape the tests.
   - **Constraints and their source.** Every requirement the design serves, each marked with where it came from: Russell's words, the brief, or the session's own inference.
2. **Log the note:** `<review_miss> log --kind design-note --file <note>`.
3. **Dispatch a fresh subagent** with `design-reviewer-prompt.md`, giving it Russell's words, the note's path, and this file's absolute path, and log its reply with `<review_miss> log --kind design-review --file <reply file>`.
4. **Settle each finding before writing code.**
   Take the smaller design, or keep the note's design and add the reason to the note.
   A **missed requirement** (`design-reviewer-prompt.md`'s Step 2) gets its fix in the design, here and wherever a later review raises one.
   A **design that misses the goal** gets its fix in the design too, once Russell's words or his answer settle the goal; while they leave it open, the question in step 1's **The person and their goal** goes to him first.
   Refactoring, migration, and merging copies that keep the project one consistent whole are part of the design and go ahead without a question, as the first PR of a refactor stack per `git-workflow`.
   Handling a broader pattern, whether the note or the reviewer names it, goes ahead without a question too, inside the change itself.
   A constraint Russell never stated that drives extra code goes to him as one short question quoting the brief's or plan's wording of it; the design waits on his answer.
   When the note changed, log it again.
