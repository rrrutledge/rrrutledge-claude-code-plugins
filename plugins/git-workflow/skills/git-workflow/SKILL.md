---
name: git-workflow
description: Russell's git/GitHub workflow rules - branching from main, when PRs merge, closing PRs and branch cleanup, code review timing, repo deletion, gh CLI usage, PR link formatting. Use whenever creating a branch/commit/PR, merging, closing, or reviewing a PR, or doing any other git/gh operation.
---

# git-workflow

## Before opening a PR - read the target repo's own CLAUDE.md and CONTRIBUTING.md
Every repo can carry its own contribution rules on top of everything in this skill - a required screenshot, a local build/test step, a specific PR template.
Read that repo's own `CLAUDE.md`, `CONTRIBUTING.md`, and any `.github/PULL_REQUEST_TEMPLATE*` before opening a PR there, every time, even in a repo worked in before - a rule can be added after the last visit.
Match their PR template if one exists.

**This is a hard gate, and `gh pr create` is the gate.**
Before any `gh pr create`, list every PR requirement found in the files read above.
A `CLAUDE.md` already loaded in context counts - re-read it for PR rules, since any of the three files can hold a requirement the other two lack.
Complete each requirement first, or open the PR as a draft with each undone requirement named as pending in the description.
A leftover step listed in the summary does not satisfy a requirement; only completing it, or naming it as pending in a draft PR's description, does.

**When the work targets a repo other than the session's working directory, root the session in that repo's own checkout.**
This is the case whenever a session started in one repo picks up a task that turns out to need changes in another.
Claude Code auto-loads `CLAUDE.md` only from the session's own working-directory tree, so a session editing a different repo never sees that repo's rules on its own - and `CONTRIBUTING.md` and the PR template never auto-load even when the working directory is the repo.
Launch a fresh session (the handoff-launcher pattern) whose cwd is that repo's local checkout - its `~/Dev` clone, or one made per "Writing files to other repos" below - and write the seed so it tells the new session to read that repo's `CONTRIBUTING.md` and any `.github/PULL_REQUEST_TEMPLATE*`, so the reminder rides in with the launch rather than depending on memory.

## Everything in the diff is reviewed before the PR opens
A PR exists for Russell to read as a human, so every review runs on the branch's committed work before `gh pr create`.
Shipped prose takes `writing-flow`'s Review step, a cold `writing-review` pass; code takes the `pr-code-review` skill.
`gh pr create` is the gate for both; `writing-review`'s **The stage gate** covers how it works.

## Auto Branch/Commit/PR
**HARD RULE: Never push directly to main. All changes go through a PR - no exceptions.**

**Russell decides when every PR merges** - by doing it himself or by saying to.
Create the branch/commit/PR, hand Russell the link, and wait.
Drive the work right up to "PR is open and green," then stop.
If review surfaces changes, push follow-up commits to the same branch.

**Each round of review feedback gets its own commit - never amend or squash rounds together, and don't force-push across them.**
When Russell reviews a PR and asks for changes, make that round's changes a new commit and push it normally, so he can review just that round's diff instead of re-reading the whole PR each time.
**Never force-push - fix pushed work with a new commit on top.**
History cleanliness doesn't matter, so a mistake in pushed work gets a follow-up commit (a corrective commit or a revert) pushed normally, not an amend or rebase followed by `--force`.
Amending is fine only for your own most-recent commit before it has been pushed.
The safe-compounds hook blocks every force push (`--force`, `-f`, `--force-with-lease`, `+ref`) with this same instruction.

**Closing a PR without merging it (superseded, duplicate, abandoned experiment): use `gh pr close <n> --delete-branch` as one command.**
GitHub's repo-level "auto-delete branch on merge" setting only fires on merge, never on close, so a closed PR's branch needs explicit cleanup.
`gh pr close --delete-branch` deletes it via the GitHub API as part of the close and is already on the trusted `gh pr` allowlist regardless of flags - it never prompts for approval.
A separate `git push origin --delete <branch>` (or `git push origin :<branch>`) after the fact is also auto-approved when the branch is not main/master/the default branch and still exists locally, because pushing the local branch again undoes it.
A delete of a branch with no local copy still prompts.

When Russell asks for a further review on a PR that is already open, run `pr-code-review` on its branch and push the fixes as follow-up commits to the same branch.

**Always branch new work from main.**
Before creating a branch, check `git status` - if HEAD is not on main, create a worktree from main.
Branching from a feature branch silently inherits its unmerged commits into the new PR.

```bash
git worktree add .claude/worktrees/<name> -b <branch-name> main
```

**At the end of every turn where you've made file changes, proactively check for uncommitted work:**

1. Run `git status` to check for uncommitted changes
2. If changes exist and you've completed the user's request:
   - **High confidence** → Immediately create branch, commit, push, and PR **without asking**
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
- **Reach for the built-in `gh` subcommand first, reads included.**
  A subcommand has a fixed, readable shape: the safe-compounds hook pre-approves the common ones (`gh pr`, `gh issue`, `gh run`, `gh repo view`/`edit`/`list`), and Russell can judge any of them at a glance.
  A `gh api` call can reach any endpoint with any method, so the hook approves only reads and a few reversible writes and prompts Russell on the rest, and a prompted `gh api` call is hard for him to judge.
  [`gh api` calls and the commands that replace them](#gh-api-calls-and-the-commands-that-replace-them) below maps the calls sessions make most often.
  When no subcommand covers a write, pick the route that keeps moving: push a GitHub Actions workflow to do the job in CI, toggle the setting in the repo's Settings UI via browser-chauffeur, or clone-and-push for file changes (see below).
  When `gh api` is the only route, use its read (GET) form wherever one exists.
- **GitHub Pages - enable once in the Settings UI, then let a workflow deploy.**
  The first-time enablement can't be done from CI: a workflow's ephemeral `GITHUB_TOKEN` gets `Resource not accessible by integration` when it tries to create the Pages site (even with `actions/configure-pages` `enablement: true`).
  So enable it by hand once - Settings → Pages → Source: GitHub Actions, via browser-chauffeur on the repo's settings page - then a committed Pages workflow (`actions/configure-pages` + `actions/upload-pages-artifact` + `actions/deploy-pages`) redeploys on every push to `main`.
  Watch the deploy with `gh run watch`.
- **Writing files to other repos: clone**: When a task requires modifying files in a repository other than the current working directory, clone (or sparse-checkout) that repo to `.tmp/`, make changes with normal file tools, commit, and push - rather than using `gh api` to PUT file contents directly.
  Check first whether the repo is already checked out under `~/Dev/`; if so, work there directly.
  For a contribution the repo's maintainers will review, see "Before opening a PR" above.
- **PR links point to the Files Changed tab**: When sharing a PR URL, always append `/changes` (e.g., `https://github.com/owner/repo/pull/123/changes`).
- **PR links use the PR's own owner/repo.**
  That repo is often not the session's own: a triage session routinely discusses PRs from other orgs' repos, so the working directory is no guide to where a PR lives.
  Take the `url` that `gh pr create` or `gh pr view <n> -R <owner/repo> --json url` returns and append `/changes`, or take the owner/repo from a notification's `[Owner/Repo]` subject tag.
- **Link PR and issue references descriptively.**
  Claude Code's terminal renders a bare `#N` as a clickable link to PR N of the session's own repo, so a bare `#N` naming another repo's PR opens the wrong page.
  Write every reference as `[<what the PR does>](https://github.com/<owner>/<repo>/pull/<n>/changes)` (`/issues/<n>` for an issue), built from the PR's real owner/repo.

### `gh api` calls and the commands that replace them
Each row is an endpoint sessions have called through `gh api`, paths relative to `repos/<owner>/<repo>` unless they start with `search/` or `orgs/`.

| `gh api` call | Command to run |
|---|---|
| repo root, GET | `gh repo view <owner>/<repo> --json <fields>` |
| repo root, PATCH | `gh repo edit` |
| `contents/<path>`, PUT or DELETE | clone-and-push, per "Writing files to other repos" |
| `git/trees/<ref>`, `commits`, `compare/<a>...<b>` | `git ls-tree -r`, `git log`, `git diff` in a clone |
| `pulls`, GET or POST | `gh pr list`, `gh pr create` |
| `pulls/<n>`, GET or PATCH | `gh pr view <n> --json <fields>`, `gh pr edit <n>` |
| `pulls/<n>/files`, `/commits`, `/reviews`, GET | `gh pr view <n> --json files,commits,reviews`, or `gh pr diff <n> --name-only` |
| `pulls/<n>/reviews`, POST | `gh pr review <n>` |
| `pulls/<n>/merge`, PUT | the `ship-plugin` skill, once Russell says to merge |
| `issues`, POST | `gh issue create` |
| `issues/<n>` and `issues/<n>/comments`, GET | `gh issue view <n> --json <fields>,comments` (`gh pr view` for a PR) |
| `issues/comments/<id>`, DELETE, on your own latest comment | `gh issue comment <n> --delete-last --yes` (`gh pr comment` for a PR) |
| `commits/<sha>/check-runs`, `commits/<sha>/status`, for a PR's head commit | `gh pr checks <n>`, or `gh pr view <n> --json statusCheckRollup` |
| `actions/workflows`, `actions/runs` | `gh workflow list`, `gh run list`, `gh run view` |
| `releases` | `gh release list`, `gh release view` |
| `search/code`, `search/issues` | `gh search code`, `gh search issues`, `gh search prs` |
| `orgs/<org>/repos` | `gh repo list <org>` |

These have no subcommand, so they stay `gh api` reads: a file's contents (`contents/<path>`, GET), a PR's inline review comments (`pulls/<n>/comments`), branch protection, GraphQL queries, and the Pages site.
