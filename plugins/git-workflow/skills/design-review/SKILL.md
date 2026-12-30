---
name: design-review
description: "Cold review of a code change's design before any code. Use when cutting a branch for code work, before the first line is written."
---

# Design review

A cold reviewer checks the design against Russell's own words, the goal they serve, the project's existing features, and its existing way of doing things before any code exists, so an over-built design costs a few sentences to fix.
`pr-code-review` later measures the code against the note this review settles.

`<review_miss>` below is `python "<this skill's folder>/../pr-code-review/scripts/review_miss.py"`.

## How to run it

Run each step with the work's branch checked out, since the log is kept per branch.
A refactor stack (`git-workflow`) takes one design review, whose note covers both PRs; the behavior PR's code review reads that note.
Run it on the refactor's branch, or on the open PR's branch when the refactor joins a PR that is already open.

**Every question that has Russell choose how a change treats a group of things describes the group by what its real members hold.**
Read those members before asking, per the rule on statuses in Step 1 of `design-reviewer-prompt.md`.

1. **Write the design note** to `.tmp/design-note-<branch, with each / as ->.md`:
   - **Russell's words.** His request quoted verbatim from the chat, or from the handoff's quote of him, with his answer to any question this review sends him.
     When his words agree to something a session proposed before any design review, quote the proposal beside them, marked as the session's inference.
   - **The goal, the task, and the problem.** Name the person who uses what the change makes, then these three, which every later item is settled in the context of:
     - **Goal.** What that person wants to see done in their life, or in the real world they work in.
     - **Task.** What they need to complete to move toward the goal, whatever gets built.
     - **Problem.** What gets in their way as they do the task, and each kind of case it happens in today, with what a real case of that kind showed, settled by **A claim that doesn't hold** in Step 2 of `design-reviewer-prompt.md`.

     Mark each one as Russell's words or the session's inference.
     When his words leave one open and the design turns on it, ask him before going on.
   - **The design.** What the change builds to overcome the problem, how completing the task that way moves the person toward the goal, and anywhere it could move them away from it, in a few sentences; two sentences carry a small change.
     Name anything it gets done later than today, or less of, in total or at once, with both figures, settled by the rule on what the project already does for the person in Step 1 of `design-reviewer-prompt.md`.
   - **The extreme cases.** For each part of the design, the extremes it can meet, what the person sees and has to do in each, and what gives way there, settled by the rule on the extreme cases in Step 1 of `design-reviewer-prompt.md`.
   - **The person's steps.** The fewest steps the design can leave the person: each step the change leaves for Russell or whoever uses what it makes, once or on every run, each act in the walk through the task included, with why only that person can do it, settled by the rule on steps in Step 1 of `design-reviewer-prompt.md`; or that it leaves none.
   - **Rough size.** Net lines of code the change adds, lines added minus lines removed.
   - **The existing feature.** Any feature that already serves the same or a close need, and how the change joins it as one.
   - **The project's existing way.** How the project already does each technical job the change does, as the **Implementation** bullet in Step 1 of `design-reviewer-prompt.md` defines it, with the files that do it, and every other place the change has to refactor or migrate so the project still does that job one way, and every place holding its own copy of a job the change edits, merged into one function the edit goes in.
   - **The information it uses.** Each piece of information the change reads or produces that more than one part of the project uses or could produce, or that a system the code runs on or calls settles, with its one source, settled by the rule on sources in Step 1 of `design-reviewer-prompt.md`, and every use the change moves to that source.
   - **The modules.** Each module the change adds or edits, with its one task, the inputs that tell it what to do, and what each other file has to know to use it, beside what that file has to know today, settled by the rule on modules in Step 1 of `design-reviewer-prompt.md`.
     For each thing the change adds to what has to be known, or takes away, count the places that have to know it today and under the design, settled by the rule on the simplest design in the same step.
     Where an operation the change touches has to be carried out differently for each kind of thing, name the one interface every kind sits behind and the single place that adds kinds, settled by the rule on things meant to behave alike in Step 1 of `design-reviewer-prompt.md`.
   - **The PRs.** What each PR holds and its share of the rough size: one PR, or the refactor stack `git-workflow` calls for, naming the existing code the refactor PR rearranges, the one place the behavior PR then makes its change, and every other file the behavior PR edits, with why the shared place can't carry that edit.
   - **The broader pattern.** The answer to the broader-pattern question in Step 1 of `design-reviewer-prompt.md`: the other cases foreseen and where the next one is added, or why none can be.
   - **The names.** Each command, flag, option, setting, or label the change adds or edits, beside the name widely used tools of its kind give that behavior, settled by the rule on names in Step 1 of `design-reviewer-prompt.md`.
     A clash with an existing name is recorded under the next item, per that rule.
   - **The existing rules the request goes against.** Each rule or default in the project that Russell's request goes against, quoted, with the rewording, or the separate exception, that Step 1 of `design-reviewer-prompt.md` calls for.
     Ask him about it per `writing-flow`'s Draft step before going on; a request that itself names the rule and asks for the change is already his answer.
   - **The reverse and what stays behind.** For each operation the change builds or documents, how someone undoes it at each point they may want to, once later work has come to depend on what it made included, and what a later reader still has to work from once any cleanup the change schedules has run.
     Each is covered in the change or ruled out with a reason.
   - **The proof.** How the change is shown to work, in the usual case and in each one under **The extreme cases**, and which tests ship in the diff; a check that others rely on to fail ships with the test that makes it fail.
     In a repo with CI meant to run every test, name the job that runs each of those tests, and have the same diff extend that job to any it would skip.
     In any other repo, running them locally is enough: name the command.
     Add a new CI job only when Russell asks for one, in its own PR, and have it run every test in the repo.
     Read the test tool's documented limits before planning on it, and name the ones that shape the tests.
   - **Constraints and their source.** Every requirement the design serves, each marked with where it came from: Russell's words, the brief, or the session's own inference.
2. **Log the note:** `<review_miss> log --kind design-note --file <note>`.
3. **Dispatch a fresh `git-workflow:code-reviewer` subagent on `model: sonnet`** with `design-reviewer-prompt.md`, giving it Russell's words with any proposal step 1 quotes beside them, the note's path, and this file's absolute path, and log its reply with `<review_miss> log --kind design-review --agent <the subagent's id>`.
   The agent looks up the `CLAUDE.md` rules it needs on its own, so the brief holds just these.
4. **Settle each finding before writing code.**
   Take whichever design Step 1 of `design-reviewer-prompt.md` ranks ahead, or keep the note's design and add the reason to the note.
   When the settled design, with every fix below in it, would behave differently from a proposal step 1 quotes, it goes to Russell as a question, both behaviors side by side; the design waits on his answer.
   A **missed requirement** (`design-reviewer-prompt.md`'s Step 2) gets its fix in the design, here and wherever a later review raises one.
   A **design that misses the goal** gets its fix in the design too; when the fix turns on a goal, task, or problem his words leave open, step 1's question goes to him first.
   A **loss against today** gets its fix in the design; when every way of doing what he asked carries a loss, it goes to him as a question that puts today's behavior beside the new one.
   When every way of doing what he asked misses the goal, that goes to him as a question too, with what would serve the goal.
   Refactoring, migration, and merging copies that keep the project one consistent whole are part of the design and go ahead without a question, in the PR `git-workflow`'s rule on stacked PRs puts them in.
   Handling a broader pattern, whether the note or the reviewer names it, goes ahead without a question too, inside the change itself, unless it revises an existing rule the request goes against, which takes step 1's question.
   A constraint Russell never stated that drives extra code goes to him as one short question quoting its wording in the brief, plan, or proposal; the design waits on his answer.
   An **exception where the original should change** (`design-reviewer-prompt.md`'s Step 2) goes to him as step 1's question on existing rules; the design waits on his answer.
   When the note changed, settle every step 1 item for the design as it now stands, a design that replaces an earlier one included, and log the note again.
