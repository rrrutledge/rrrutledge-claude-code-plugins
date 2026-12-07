---
name: design-review
description: "Cold review of a code change's design before any code. Use when cutting a branch for code work, before the first line is written."
---

# Design review

A cold reviewer checks the design against Russell's own words before any code exists, so an over-built design costs a few sentences to fix.
It runs for every code change bound for a PR; `pr-code-review` later measures the code against the note this review settles.

`<review_miss>` below is `python "<this skill's folder>/../pr-code-review/scripts/review_miss.py"`.

## How to run it

1. **Write the design note** to `.tmp/design-note-<branch>.md`:
   - **Russell's words.** His request quoted verbatim from the chat, or from the handoff's quote of him.
   - **The design.** What the change does, in a few sentences; two sentences carry a small change.
   - **Rough size.** Lines of code the change adds.
   - **Constraints and their source.** Every requirement the design serves, each marked with where it came from: Russell's words, the brief, or the session's own inference.
2. **Log the note:** `<review_miss> log --kind design-note --file <note>`.
3. **Dispatch a fresh subagent** with `design-reviewer-prompt.md`, giving it Russell's words and the note's path, and log its reply with `<review_miss> log --kind design-review --file <reply file>`.
4. **Settle each finding before writing code.**
   Take the smaller design, or keep the note's design and add the reason to the note.
   A constraint Russell never stated that drives extra code goes to him as one short question quoting the brief's wording of it; the design waits on his answer.
   When the note changed, log it again.

The settled note is what `pr-code-review`'s lean pass measures the code against.
