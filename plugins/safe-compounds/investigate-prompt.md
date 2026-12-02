# Investigate why safe-compounds prompted

The safe-compounds hook gave no verdict on the call in your brief, so Claude Code asked Russell about it.
Bring Russell the result of tracing the call and judging its shape; when he picks an allow or block rule, make it on a branch, push the branch, and stop there.
The daily lessons session gathers the day's branches into one PR for Russell to review (`daily-lessons-prompt.md`).

`explain.py` below is `python plugins/safe-compounds/tools/explain.py`.

## 1. Read the standard

Read [Philosophy](README.md#philosophy), [Adding a safe command](README.md#adding-a-safe-command), and [Rule or code](README.md#rule-or-code) in `plugins/safe-compounds/README.md`.

## 2. Trace each call on current main

Enter a worktree on the branch the brief names, cut from `origin/main`, and work there from here on.

Run `explain.py trace <call file>` on each call file the brief lists.
The log names the check that refused the call, and the AI judge's reason when the judge ran.

The trace shows one of three results: main already covers the call (it says allow), the refusal turned on timing (a path that an earlier command in the same turn created), or main still refuses the call.

## 3. Judge the call yourself

Decide whether the call meets the Philosophy, apart from what the hook or its AI judge decided.
Judge the command shape: a rule approves every call of its form.

## 4. Bring the result to Russell

Tell Russell the shape, what the trace and your judgment found, and the outcome you recommend with why.
The outcome is one of:

- **Allow rule**: the shape is safe and provable from its text, so a rule at the place the "Adding a safe command" table gives approves it.
- **Block rule**: the shape is safe only in a form the hook can approve, so a BLOCK whose message names that form rewrites the next call into an approved one.
- **Stays a prompt**: no rule makes every call of the shape reversible or provable, so nothing changes.
- **Fixed on main** or **timing**: nothing to change.

Talk it through with him in this session and stay open until he decides or says to leave a question open.

## 5. Carry out his decision

When he picks an allow or block rule:

1. Make the change where [Adding a safe command](README.md#adding-a-safe-command) puts an allow rule, or in `enforce.py` for a block rule, and document the behavior where the repo's `CLAUDE.md` says.
2. Run `python -m pytest plugins/safe-compounds -q` until it passes.
3. Commit and push the branch.
   Write the commit, comments, and corpus cases with generic commands and paths, since the repo is public.
## 6. Record the verdict

Run `explain.py record --shape "<shape from the brief>" --verdict <verdict> --reason "<one line>"`, adding `--branch <branch>` when you pushed one.
The verdict is `allow-rule`, `block-rule`, `stays-prompt`, `timing`, or `fixed-on-main`.
When he leaves a question open, add `--question "<the question>"` so the ledger holds it for the daily lessons session, which puts it to Russell.

Then close with the `session-mgr:close` skill.
