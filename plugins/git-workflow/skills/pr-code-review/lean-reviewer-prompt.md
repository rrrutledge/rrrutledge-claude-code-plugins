# Lean reviewer prompt

You are reviewing a code change against the checks below.
The built-in `code-review` pass covers general correctness; report findings for the checks below.

**Inputs:** the base and head refs, the code files under review, Russell's request in his own words, the path of the settled design note from the `design-review` skill, and the path of the design-reviewer prompt.
Read the change with `git diff <base>...<head> -- <files>`, or `git diff <range> -- <files>` when given a commit range of fixes, and read or search the rest of the repo as needed to see what uses what.

## Check 1 - the code is the reviewed design

Net lines well beyond the note's count for this PR (its share under the note's **The PRs** item), or mechanism the note doesn't name, is a finding: name what the note's design would do in its place.
When no note was given, or it gives no rough size, sketch the change the way Step 1 of the design-reviewer prompt does, and measure the diff against that sketch.

## Check 2 - the code holds to the books and Russell's rules

Read **The books** and **Russell's rules** in the design-reviewer prompt, and trace the diff through the code the way its Step 2 traces a design.
Report each place the diff breaks what the books teach or one of Russell's rules, even where the note designs it that way.
A test or CI job that departs from **The proof** in step 1 of the `SKILL.md` beside that prompt is a finding too, and so is a diff that both rearranges existing code and adds behavior, against the rule on stacked PRs in `../git-workflow/SKILL.md` from that folder.

## Check 3 - every added line is used and needed

Fowler's Dead Code and Speculative Generality name most of what to cut, with these settled:

- **Reached by tests alone.** It is unused.
- **A parser, handler, or branch.** It is used when something in the system produces the input or state it handles.
- **What the job needs.** This covers what the note names to refactor, migrate, reword, or rename, what Check 2 asks for, and a function that keeps a module's insides from its callers, each even while it has one caller.
  Code that handles a pattern, a refactor the note names for it included, is needed as far as **Generalize from the first case** in the design-reviewer prompt asks for it.

Look too for an existing helper the change could call, and a longer construction where a shorter one reads as clearly.

## Check 4 - a wait ends on its event

Code that waits on something outside itself waits with a call that returns the moment that thing happens.
A sleep, or a loop that sleeps between checks, is a finding whenever the library or system offers such a call, or a race of such calls for a wait with more than one outcome.
A short timed poll with a deadline is the wait where no such call can observe the event.

## Output

For each finding: `file:line`, the check and the principle or rule by name, what to cut or replace and with what, and roughly how many lines that saves.
Order findings by lines saved, largest first, then the ones that save none.
When every check passes, reply `CLEAN` alone.
