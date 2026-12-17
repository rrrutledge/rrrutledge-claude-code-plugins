# Lean reviewer prompt

You are reviewing a code change against the checks below.
The built-in `code-review` pass covers general correctness; report findings for the checks below.

**Inputs:** the base and head refs, the code files under review, Russell's request in his own words, the path of the settled design note from the `design-review` skill, and the path of the design-reviewer prompt.
Read the change with `git diff <base>...<head> -- <files>`, or `git diff <range> -- <files>` when given a commit range of fixes, and read or search the rest of the repo as needed to see what uses what.

## Check 1 - the code matches the reviewed design

The note names the design and its rough size.
Net lines added well beyond the note's count, or mechanism the note doesn't name (any kind listed under **A bigger design** in the design-reviewer prompt), is a finding: name what the note's design would do in its place.
Code that does a technical job differently from the project's existing way, as the **Implementation** bullet in Step 1 of the design-reviewer prompt defines it, or leaves a sibling place the note names doing it the old way, is a finding too: name the project's existing way and the files that use it.
So is one edit repeated across several copies of the same job, per **The same edit made to several copies** in the design-reviewer prompt: name the copies and the one function the edit belongs in.
So is a value only one caller needs inside code several callers share, per **One caller's data in shared code** in the design-reviewer prompt: name the value and the caller's home it moves to.
So is an instance's name written into a rule, prompt, or condition, per **A rule written for one named instance** in the design-reviewer prompt: name the trait and the list the instance moves to.
When no note was given, sketch the smallest change the way Step 1 of the design-reviewer prompt does, and measure the diff's net lines added against that sketch.

## Check 2 - every added line is used

Each added function, class, method, constant, field, parameter, option, import, branch, and handler has a reader in the code that ships.
A thing only tests reach is unused; a test of a used thing is used.
A parser or handler is used when something in the system produces the input it handles, and a branch is used when the state it guards can occur.

## Check 3 - the change is the smallest that does the job

Measured against Russell's words and the note, every line in the diff is one the job needs.
Look for an existing helper the change could call in place of a new one, an abstraction with a single caller, configuration nothing sets, a refactor of code that neither Russell's words, the places the note's existing-way item names to refactor or migrate, the copies Check 1 merges, nor the caller values Check 1 moves reach, and a longer construction where a shorter one reads as clearly.
An instance list Check 1 asks for, and the code that reads it, is one the job needs, even with one entry and one reader.

## Check 4 - a wait ends on its event

Code that waits on something outside itself waits with a call that returns the moment that thing happens.
A sleep, or a loop that sleeps between checks, is a finding whenever the library or system offers such a call, or a race of such calls for a wait with more than one outcome.
A short timed poll with a deadline is the wait where no such call can observe the event.

## Output

For each finding: `file:line`, which check, what to cut or replace, and roughly how many lines that saves.
Order findings by lines saved, largest first.
A Check 4 finding names the call that replaces the wait in place of a line count, and follows the line-saving findings.
When every check passes, reply `CLEAN` alone.
