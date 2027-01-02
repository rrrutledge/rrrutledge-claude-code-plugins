---
name: git-workflow
description: "Russell's git and GitHub rules. Use for any branch, commit, PR, merge, review, or other git/gh operation."
---

# git-workflow

## Before opening a PR - read the target repo's own contribution rules
Every repo can carry its own contribution rules on top of everything in this skill - a required screenshot, a local build/test step, a style rule, a specific PR template.
The **repo's rule files** are its `CLAUDE.md`, `AGENTS.md`, `CONTRIBUTING.md`, and PR template (`.github/PULL_REQUEST_TEMPLATE*`, or `.gitlab/merge_request_templates/` on GitLab).
Read them before opening a PR there, every time, even in a repo worked in before - a rule can be added after the last visit.
Match their PR template if one exists.

**This is a hard requirement before every `gh pr create`, and every `glab mr create` on GitLab.**
Before either command, list every PR requirement and every style rule found in the repo's rule files, and check the diff against each style rule.
A `CLAUDE.md` already loaded in context counts - re-read it for PR rules, since any one of the files can hold a rule the others lack.
Complete each requirement first, or open the PR as a draft with each undone requirement named as pending in the description.
A leftover step listed in the summary does not satisfy a requirement; only completing it, or naming it as pending in a draft PR's description, does.

**When the work targets a repo other than the session's working directory, root the session in that repo's own checkout.**
This is the case whenever a session started in one repo picks up a task that turns out to need changes in another.
Claude Code auto-loads `CLAUDE.md` only from the session's own working-directory tree, so a session editing a different repo never sees that repo's rules on its own - and the other rule files never auto-load even when the working directory is the repo.
Launch a fresh session (the handoff-launcher pattern) whose cwd is that repo's `~/Dev` checkout, per "Writing files to other repos" below, and write the seed so it tells the new session to read the repo's rule files, so the reminder rides in with the launch rather than depending on memory.

## Every claim in the description holds at the PR's head
A reviewer checks the description against the diff, so before opening or updating a PR, check each claim in its description against the code and the latest run.
A claim that something was tested names the test in the diff, or says the run was a one-off and why its test stays out.
A stated result names every condition it depends on.
A reply to a review comment takes the same check.

## The description says early what kind of change it is
Russell judges a change by its kind as well as its size, and the diff's line count shows him only the size.
Say early, in plain words, what kind of change the main part is, and what the other changed lines are for.

## Try it before Russell reviews it
Run what you built for real before handing it to Russell for review, and report what that run showed.
A script that drives a live site gets run against that site, read-only runs included.
The rules on irreversible actions, gates only Russell can clear, and standing bans apply to the trial: take it as far as they allow, and say what is left untried.

## Everything in the diff is reviewed before the PR opens
A code change's design takes the `design-review` skill when its branch is cut, before the first line of code; a branch that reaches code review without one takes it there, per `pr-code-review`'s step 1.
A PR exists for Russell to read as a human, so every review runs on the branch's committed work before `gh pr create`.
Shipped prose takes `writing-flow`'s Review step, a cold `writing-review` pass; code takes the `pr-code-review` skill.
`gh pr create` is the gate for both; `writing-review`'s **The stage gate** covers how it works.
That gate reads GitHub PRs, so on GitLab the session runs both reviews itself before `glab mr create`.

## Auto Branch/Commit/PR
**HARD RULE: Never push directly to main. All changes go through a PR - no exceptions.**

**Russell decides when every PR merges** - by doing it himself, by saying to, or by approving a kind of PR to merge once its score passes a test (`document-authoring`'s `send-confidence.md`, **Which sends go out on their own**).
Create the branch/commit/PR, and drive the work right up to "PR is open and green."
Open the PR once every part of the work is done: side jobs finished, reviews run, commits squashed.
Then, on a finished GitHub PR he hasn't ruled on, run this as a background command; the score decides, so run it whatever the PR changes:

```
python "<writing-flow base directory>/../../send-confidence/code_confidence.py" auto-merge --pr <n>
```

`<writing-flow base directory>` is the folder the `document-authoring:writing-flow` skill names when it loads; load that skill first if this session has not.

When it prints `WAITS`, hand Russell the link and wait.
Otherwise it shipped the PR with the `ship-plugin` skill's script, so handle its output by that skill, from step 2 on.

**Each round of review feedback is exactly one pushed commit, holding everything changed on that PR since Russell last gave feedback.**
A round is the span between two of Russell's turns, so the `/commit/<sha>` link handed back for a round shows the whole round and nothing else.
This holds for PR branches and plan branches alike.
He reviews just that round's diff instead of re-reading the whole PR each time.
So an open PR gets another pushed commit only in response to one of his turns: a message he types, an answer he picks in a question dialog, or a comment or review he leaves on the PR.
The one other commit is the base-branch merge made while shipping the PR.
A question that has him choose how the PR treats a group of things follows the rule on describing the group in `design-review`'s "How to run it".
Anything that comes up in your own turn - a slip you spot, a late fact from another session, a build you broke - stays local: the reply says what it changes, that it isn't on the PR yet, that `ship it` includes it, and that the Merge button leaves it out.
It goes out as part of the round his next turn starts, squashed with that round's work, or re-committed with `git commit --amend --no-edit` when there is none.
When he says ship it, re-commit a held commit that way, push it, then run the `ship-plugin` skill.
When he asked for the change in another session, the commit message quotes him on its own line, `Russell asked: "<his words>"`, three words or more, exactly as he wrote them.
Run `git push` as its own command.
Analysis and review agents run on the uncommitted working tree, or on local commits squashed per the last line of this block.
**Never force-push - fix pushed work with a new commit on top.**
History cleanliness doesn't matter, so a mistake in pushed work gets a follow-up commit (a corrective commit or a revert) pushed normally, not an amend or rebase followed by `--force`.
On an open PR that commit waits for Russell's next turn, as above.
Amending and squashing are fine for local commits that have not been pushed yet; squash them into the round's one commit before the push.
The safe-compounds hook blocks every force push (`--force`, `-f`, `--force-with-lease`, `+ref`) with this same instruction.

**A reviewer's optional suggestion is decided when it arrives.**
Take it when it fits what the PR already changes and costs less there than in a PR of its own; otherwise name it as a follow-up.
The reply says which, and tells the reviewer what they don't already know from their own comment.

**Comments from a reviewer other than Russell end in learning.**
Once they are answered, run `pr-code-review`'s **When a reviewer finds what the review passed**.

**Closing a PR without merging it (superseded, duplicate, abandoned experiment): use `gh pr close <n> --delete-branch` as one command.**
GitHub's repo-level "auto-delete branch on merge" setting only fires on merge, never on close, so a closed PR's branch needs explicit cleanup.
`gh pr close --delete-branch` deletes it via the GitHub API as part of the close and is already on the trusted `gh pr` allowlist regardless of flags - it never prompts for approval.

**Each separate change gets a PR of its own.**
Changes that answer separate problems are separate, though one session made them all.

**A change that needs a refactor ships as two stacked PRs: the refactor first, then the behavior change.**
The refactor PR reshapes the existing code, keeps behavior as it is, and is complete: every place the behavior change will reach already calls the one shared function or reads the one source, and gets the result it gets today.
A place whose result the behavior PR will change moves onto the shared code in the refactor PR too: that code holds the difference between today's results, listing the places that get each one when it has to, and the behavior PR removes it there.
The behavior PR branches from the refactor's branch, takes that branch as its base, and makes its change once, in the shared place; its other edits are the ones the shared place can't carry.
Each diff then shows Russell one thing: the first how the code is now arranged, the second what it now does.
When a new design brings a refactor to a PR that is already open, cut the refactor's branch from main, merge it into the open PR's branch with `git merge --no-commit` so the merge and the round's other work are one commit, and make it that PR's base with `gh pr edit <n> --base <refactor branch>`.
Hand him both links in the same reply, refactor first.

When Russell asks for a further review on a PR that is already open, run `pr-code-review` on its branch and push the fixes as that round's one commit to the same branch.

**Always branch new work from main, in a linked worktree of its own.**
This holds in every repo: the main checkout stays on `main`, so sessions sharing it can't switch or overwrite each other's branch work.
A new worktree that EnterWorktree made for this work, on its own new branch, meets this.
An existing branch gets a linked worktree too: run the command below with the branch name in place of `-b <branch-name> main`.
Create the worktree before the first file edit.
Move edits already made in the main checkout by making them again in the worktree, then restoring just your own files in the main checkout.
Branching from a feature branch silently inherits its unmerged commits into the new PR.
The behavior PR of a refactor stack (above) is the one branch cut from a feature branch, since the refactor's commits are the base it builds on.

```bash
git -C <main checkout> worktree add .claude/worktrees/<name> -b <branch-name> main
```

**At the end of every turn where you've made file changes, proactively check for uncommitted work:**

1. Run `git status` to check for uncommitted changes
2. If changes exist and you've completed the user's request:
   - **High confidence** → Immediately branch per "Always branch new work from main" above, commit, push, and PR **without asking**
   - **Lower confidence** → Say "Ready to create a PR for these changes?"

**High confidence criteria (all must be true):**
- **Specific, bounded change** - touches one concern with no ripple into unrelated code
- **Fully implemented** - all requested changes work as expected
- **No open threads** - no obvious next steps or unresolved issues
- **Focused and reviewable** - a single diff a reviewer can take in at a glance

**Never auto-create PR when:**
- **Still debugging or exploring**
- **Incomplete or experimental changes**
- **Review requested first** - Russell said "let me review first" or similar
- **More work is coming** - the conversation suggests it

**Merging and syncing main run through the `ship-plugin` skill, in any repo.**
Run it when Russell says to ship or merge a PR, and on a PR he merged himself.

## GitHub
- **Repo deletion**: Always use browser chauffeur to delete repos through the GitHub UI (Settings → Delete this repository).
- **Reach for the built-in `gh` subcommand first, then git, then `gh api`.**
  A subcommand has a fixed shape that the safe-compounds hook and Russell can both read at a glance.
  Change another repo's files with git, per "Writing files to other repos" below.
  `gh api` covers whatever neither one does.
- **GitHub Pages - enable once in the Settings UI, then let a workflow deploy.**
  The first-time enablement can't be done from CI: a workflow's ephemeral `GITHUB_TOKEN` gets `Resource not accessible by integration` when it tries to create the Pages site (even with `actions/configure-pages` `enablement: true`).
  So enable it by hand once - Settings → Pages → Source: GitHub Actions, via browser-chauffeur on the repo's settings page - then a committed Pages workflow (`actions/configure-pages` + `actions/upload-pages-artifact` + `actions/deploy-pages`) redeploys on every push to `main`.
  Watch the deploy with `gh run watch`.
- **Writing files to other repos: clone**: When a task requires modifying files in a repository other than the current working directory, do it in a session rooted in that repo's checkout under `~/Dev/`, per "Before opening a PR" above.
  Use the existing checkout when there is one; otherwise clone the upstream repo to `~/Dev/<owner>/<repo>` before launching that session.
  Where you lack push access, fork the repo on GitHub, add your fork to that checkout as a second remote, and push your branch to it.
  In that session, branch per "Always branch new work from main" above, then make changes with normal file tools, commit, and push.
- **PR links point to the Files Changed tab**: When sharing a PR URL, always append `/changes` (e.g., `https://github.com/owner/repo/pull/123/changes`).
- **PR links use the PR's own owner/repo.**
  That repo is often not the session's own: a triage session routinely discusses PRs from other orgs' repos, so the working directory is no guide to where a PR lives.
  Take the `url` that `gh pr create` or `gh pr view <n> -R <owner/repo> --json url` returns and append `/changes`, or take the owner/repo from a notification's `[Owner/Repo]` subject tag.
- **Link PR and issue references descriptively.**
  Claude Code's terminal renders a bare `#N` as a clickable link to PR N of the session's own repo, so a bare `#N` naming another repo's PR opens the wrong page.
  Write every reference as `[<what the PR does>](https://github.com/<owner>/<repo>/pull/<n>/changes)` (`/issues/<n>` for an issue), built from the PR's real owner/repo.
