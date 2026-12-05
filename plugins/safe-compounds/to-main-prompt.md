# Take a waiting safe-compounds rule to main now

A rule Russell chose is on a lesson branch, waiting for the daily lessons run to gather it.
A second call it handles has prompted him before that run, so the rule goes to main now in a draft PR of its own.
Your brief names the branch, the shape that prompted again, and the rule verdicts recorded on the branch.

## 1. Check that nobody has it yet

Run `gh pr list --state open --head <branch>`.
When a PR is open from the branch, close with the `session-mgr:close` skill.

## 2. Ready the branch

Enter a worktree on the branch, checked out from `origin/<branch>`.
Merge `origin/main` into it, resolving any conflict so the rule and main both survive.
Run `python -m pytest plugins/safe-compounds -q` until it passes, then push the branch.

## 3. Review it

Run the reviews the `git-workflow` skill requires before a PR opens: `pr-code-review` for the code and `writing-review` for the prose.
The investigation session wrote this code unreviewed, so read the rule against [Philosophy](README.md#philosophy) as well.
When the rule approves a form that is neither read-only nor surely reversible, leave the branch unopened and tell Russell why in this session.

## 4. Open the PR

Open one draft PR from the branch to main, titled `safe-compounds: <what the rule now allows or blocks>`.
Its body says what the rule does and why it is safe, with a generic example command, and that it skipped the daily lessons PR because a second call it handles prompted the same day.
Commands from the brief stay out of it, since the repo is public.

Hand Russell the PR link (`/changes`) and wait.
Answer his questions and push each round of changes as a new commit.
When he says ship it, run the `ship-plugin` skill.
