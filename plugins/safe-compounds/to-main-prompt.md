# Take a waiting safe-compounds rule to main now

A rule Russell chose is on a lesson branch, waiting for the daily lessons run to gather it.
A second call it handles has prompted him before that run, so the rule goes to main now in a draft PR of its own.
Your brief names the branch, the worktree it is checked out in, whether merging main into it conflicts, the shape that prompted again, and the rule verdicts recorded on the branch.

## 1. Ready the branch

Work in the worktree the brief names.
When the brief says merging main conflicts, merge `origin/main` and resolve each conflict so the rule and main both survive.
Run `python -m pytest plugins/safe-compounds -q` until it passes, then push with `git push origin HEAD:<branch>`.

## 2. Review it

Run the reviews the `git-workflow` skill requires before a PR opens: `pr-code-review` for the code and `writing-review` for the prose.
The investigation session wrote this code unreviewed, so read the rule against [Philosophy](README.md#philosophy) as well.
When the rule approves a form that is neither read-only nor surely reversible, open no PR.
Run `python plugins/safe-compounds/tools/explain.py record --shape "<shape from the brief>" --verdict to-main-declined --reason "<one line>" --branch <branch>`, so later calls of the shape reach Russell, and tell him why in this session.

## 3. Open the PR

Open one draft PR from the branch to main, titled `safe-compounds: <what the rule now allows or blocks>`.
Write its body as one lesson section, the way `daily-lessons-prompt.md` step 3 describes, and add that the rule skipped the daily lessons PR because a second call it handles prompted before the daily run gathered it.
Then stay open as that prompt's step 4 describes.
When Russell closes the PR without merging it, run the `to-main-declined` record from step 2 with his reason.
