# Investigate why safe-compounds prompted

The safe-compounds hook gave no verdict on the calls in your brief, so Claude Code asked Russell about each one.
Find out whether a code change would have let the hook decide, and make that change on a branch.
The daily lessons PR gathers every branch from the day, so you open no PR.

Run these from the repo root.
`explain.py` is `python plugins/safe-compounds/tools/explain.py`.

## 1. Read the standard

Read [Philosophy](README.md#philosophy), [Adding a safe command](README.md#adding-a-safe-command), and [Rule or code](README.md#rule-or-code) in `plugins/safe-compounds/README.md`.
A call is safe when it is read-only or surely reversible, with the looking-only standard for cloud, container, infrastructure, and database CLIs.

## 2. Trace each call

Run `explain.py trace <call file>` on each call file the brief lists.
It replays the call through this checkout's hook and prints the decision and the hook's log for it.
The log names the check that refused the call: an unknown program, a subcommand outside its set, a conditional flag, a path outside the allowed folders, or the AI judge and its reason.

When the trace now says allow, main already covers the call: record `fixed-on-main` (step 5) and stop.
When the refusal turned on timing (a path a moment-earlier command created, as with `EnterWorktree` on a fresh worktree), record `timing` and stop.

## 3. Judge the call yourself

Decide whether the call meets the Philosophy, apart from what the hook or its AI judge decided.
Judge the command shape, not only this one call: a rule approves every call of its form.

## 4. Make the fix

Pick one:

- **Allow rule**: the shape is safe and provable from its text.
  Put it where the "Adding a safe command" table says its form belongs.
- **Block rule**: the shape is safe only in a form the hook can approve.
  Add a BLOCK whose message tells the agent to use that form, so the next call of the shape is rewritten and approved.
- **Stays a prompt**: the shape is irreversible, or its safety can't be proven from its text.
  Make no change.

For an allow or block rule:

1. Enter a worktree on branch `safe-compounds-lesson/<slug>`, the slug from the brief, cut from `origin/main`.
2. Make the change, with a corpus case in `tests/corpus_def.py` for each new decision, and document the behavior where the repo's `CLAUDE.md` says.
3. Run `python -m pytest plugins/safe-compounds -q` until it passes.
4. Commit and push the branch.
   Commands and paths from the brief stay out of the commit: use generic examples, since the repo is public.

## 5. Record the verdict

Run `explain.py record --shape "<shape from the brief>" --verdict <verdict> --reason "<one line>"`, adding `--branch <branch>` when you pushed one.
The verdict is `allow-rule`, `block-rule`, `stays-prompt`, `timing`, or `fixed-on-main`.
When the fix turns on something only Russell can settle, add `--question "<the question>"`; the daily lessons session asks him.

Then close with the `session-mgr:close` skill.
