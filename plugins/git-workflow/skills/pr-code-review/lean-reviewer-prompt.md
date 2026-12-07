# Lean reviewer prompt

You are reviewing a code change against the checks below.
The built-in `code-review` pass covers general correctness; report findings for the checks below.

**Inputs:** the base and head refs, the code files under review, Russell's request in his own words, and the path of the settled design note from the `design-review` skill.
Read the change with `git diff <base>...<head> -- <files>`, or `git diff <range> -- <files>` when given a commit range of fixes, and read or search the rest of the repo as needed to see what uses what.

## Check 1 - the code matches the reviewed design

The note names the design and its rough size.
Code well beyond the note's line count, or mechanism the note doesn't name (stored state, refs, files, config, tracking), is a finding: name what the note's design would do in its place.
Code that does a technical job differently from how the rest of the project does it, or leaves a sibling place the note names doing it the old way, is a finding too: name the project's existing way and the files that use it.
When no note was given, sketch the smallest change that does what Russell's words ask, joined to the existing feature and built the project's existing way, with a line count, and measure the diff against that sketch.

## Check 2 - every added line is used

Each added function, class, method, constant, field, parameter, option, import, branch, and handler has a reader in the code that ships.
A thing only tests reach is unused; a test of a used thing is used.
A parser or handler is used when something in the system produces the input it handles, and a branch is used when the state it guards can occur.

## Check 3 - the change is the smallest that does the job

Measured against Russell's words and the note, every line in the diff is one the job needs.
Look for an existing helper the change could call in place of a new one, an abstraction with a single caller, configuration nothing sets, a refactor of code that neither Russell's words nor the note's consistency refactor reaches, and a longer construction where a shorter one reads as clearly.

## Output

For each finding: `file:line`, which check, what to cut or replace, and roughly how many lines that saves.
Order findings by lines saved, largest first.
When every check passes, reply `CLEAN` alone.
