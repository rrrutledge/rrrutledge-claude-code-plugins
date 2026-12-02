# Investigate why safe-compounds prompted

The safe-compounds hook gave no verdict on the call in your brief, so Claude Code asked Russell about it.
Find out whether a code change would have let the hook decide, and make that change on a branch.
Push the branch and stop there; the daily lessons session gathers the day's branches into one PR for Russell to review (`daily-lessons-prompt.md`).

`explain.py` below is `python plugins/safe-compounds/tools/explain.py`.

## 1. Read the standard

Read [Philosophy](README.md#philosophy), [Adding a safe command](README.md#adding-a-safe-command), and [Rule or code](README.md#rule-or-code) in `plugins/safe-compounds/README.md`.

## 2. Trace each call on current main

Enter a worktree on the branch the brief names, cut from `origin/main`, and work there from here on.

Run `explain.py trace <call file>` on each call file the brief lists.
The log names the check that refused the call, and the AI judge's reason when the judge ran.

When the trace says allow, main already covers the call: record `fixed-on-main` (step 5) and stop.
When the refusal turned on timing (a path that an earlier command in the same turn created), record `timing` and stop.

## 3. Judge the call yourself

Decide whether the call meets the Philosophy, apart from what the hook or its AI judge decided.
Judge the command shape: a rule approves every call of its form.

## 4. Make the fix

Pick one:

- **Allow rule for a provable shape**: the shape is safe and provable from its text.
  Put it where the "Adding a safe command" table says its form belongs.
- **Block rule redirecting to approvable form**: the shape is safe only in a form the hook can approve.
  Add a BLOCK whose message tells the agent to use that form, so the next call of the shape is rewritten and approved.
- **Discuss with Russell**: the shape looks irreversible, or its safety can't be proven from its text.
  Make no change and decide nothing yourself.
  Tell Russell the shape, why it looks unsafe, and what would make it approvable (for example, that the paths it deletes are scratch files), then talk it through with him in this session.
  Stay open until he decides.
  Record `stays-prompt` only when he says the shape stays a prompt; when he picks an allow or block rule, make it as below.

For an allow or block rule:

1. Make the change where [Adding a safe command](README.md#adding-a-safe-command) puts an allow rule, or in `enforce.py` for a block rule, and document the behavior where the repo's `CLAUDE.md` says.
2. Run `python -m pytest plugins/safe-compounds -q` until it passes.
3. Commit and push the branch.
   Write the commit, comments, and corpus cases with generic commands and paths, since the repo is public.

## 5. Record the verdict

Run `explain.py record --shape "<shape from the brief>" --verdict <verdict> --reason "<one line>"`, adding `--branch <branch>` when you pushed one.
The verdict is `allow-rule`, `block-rule`, `stays-prompt`, `timing`, or `fixed-on-main`.
When the fix turns on something only Russell can settle, add `--question "<the question>"` so the ledger holds it for the daily lessons session, which puts it to Russell.

Then close with the `session-mgr:close` skill.
