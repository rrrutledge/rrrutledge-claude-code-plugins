# Carry out a rule

A safe-compounds rule is approved, or cleared to go ahead by `explain.py recommend`: an allow rule, a block rule, or an entry approvable on Russell's word.
Take it from there to a merged or dropped PR.

`explain.py` below is `python plugins/safe-compounds/tools/explain.py`.
Before writing the rule, read [Philosophy](README.md#philosophy), [Adding a safe command](README.md#adding-a-safe-command), and [Rule or code](README.md#rule-or-code) in `plugins/safe-compounds/README.md`.
Work in a worktree on the branch your brief names, cut from `origin/main`.
When you took over an earlier investigation's unfinished branch, work in a worktree on that branch.

## Make the rule

1. Run the `design-review` skill on the approved rule, before writing any of it.
   The rule it settles on, with Russell's answers to its questions, is the one the steps below build.
   When it leaves no rule worth keeping, tell him why and go to "Record the verdict" to record `stays-prompt`; for a rule cleared by `recommend`, wait for his decision first.
2. Make the change where [Adding a safe command](README.md#adding-a-safe-command) puts an allow rule or a block rule, or in `transcript_approvable.json` for approvable on his word, and document the behavior where the repo's `CLAUDE.md` says.
3. Run the local tests [Tests](README.md#tests) names until they pass.
4. Commit on the branch.
   Write the commit, comments, corpus cases, and PR text with generic commands and paths, since the repo is public.
5. Run the reviews the `git-workflow` skill requires before a PR opens: `pr-code-review` for the code and `writing-review` for the prose.
   Read the rule against [Philosophy](README.md#philosophy) as well: narrow an allow rule until every form it approves is read-only or surely reversible.
   An entry approvable on his word covers an irreversible call by design.
   Run the local tests again, commit what the review changed, squash what isn't pushed yet into one commit, and push.
   When these checks leave no rule worth keeping, do as item 1 says for that.

## Record the verdict

Record it before the PR opens, since the PR is scored as it opens and the score reads this record.

Run `explain.py record --shape "<shape from the brief>" --verdict <verdict> --reason "<one line>"`, adding `--branch <branch>` when you pushed one.
The verdict is `allow-rule`, `block-rule`, `transcript-rule` (approvable on his word), `stays-prompt`, `timing`, or `covered`.
When he leaves a question open, add `--question "<the question>"`, so a later investigation of this shape sees it in its brief.
For `stays-prompt`, add `--covers "<the pattern>"` when he agreed to a covers pattern (the "Stays a prompt" outcome in [`investigate-prompt.md`](investigate-prompt.md#5-bring-the-result-to-russell) defines it).

When the verdict is `stays-prompt` or `timing`, close with the `session-mgr:close` skill.

## Open the PR, then ship it or stay open on it

Open a draft PR from the branch to main, titled `safe-compounds: <what the rule now allows or blocks>`, or keep the open one `gh pr list --head <branch>` shows.
Its body says what the rule allows or blocks, why that is safe, and an example command.

Run the `auto-merge` command from the `git-workflow` skill's **Auto Branch/Commit/PR**, and handle its output as that section says.
Once the ship is finished, close with the `session-mgr:close` skill.
On `WAITS`, wait for the `safe-compounds-test` run to go green as [Tests](README.md#tests) says, then say with the PR link (`/changes`) why it waits and what the reviews changed from the rule you started with.
When `recommend` cleared the rule and he has said nothing since, this message is where he first decides, so open it with the command in the format [`investigate-prompt.md`](investigate-prompt.md)'s "Open by showing the command" gives and the rule you recommended, and say he has not been asked about it yet.
When the output has a `DIFFERS FROM THE RULE RECOMMENDED` line, put what differs first in the PR body with `gh pr edit`, and first in your message, or right after the command and the rule you recommended when the message opens with those.
The line comes from a private conversation, so word it for the PR yourself, as item 4 of [Make the rule](#make-the-rule) says.
Answer his questions and push each round of changes as a new commit, waiting for green again before you ask him to look.
When he says ship it, run the `ship-plugin` skill, then close with the `session-mgr:close` skill.
When he drops the rule:

1. Run `gh pr close <n> --delete-branch -R <owner/repo>` (`-R` keeps `gh` from switching this worktree's branch).
2. Run `python plugins/document-authoring/send-confidence/code_confidence.py undo --url <PR url>`.
3. Run `explain.py record --shape "<shape from the brief>" --verdict stays-prompt --reason "<why he dropped it>"`, so later calls of the shape see his decision.
4. Close with the `session-mgr:close` skill.
