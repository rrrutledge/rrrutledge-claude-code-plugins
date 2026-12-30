---
name: ship-plugin
description: "Merge a PR in any repo and sync the checkout. Use on \"ship it\", \"ship PR <n>\", or \"merge and pull\"."
---

# ship-plugin

Invoking this skill **is** Russell's authorization to merge the PR, mark it ready if it's a draft, and leave the session's worktree to sync the main checkout.

## The goal

The PR is merged and the repo's main checkout on this machine holds the merged result.
For a PR in the plugins repo, a new Claude session on each computer the drainer runs on also loads the change: on this one when the script ends, and on the others once the drainer has them update their plugins.
Two things stand between a merged plugin PR and that outcome.
The plugin cache is version-pinned, so a session keeps loading the cached version until the version number moves and the cache is refreshed.
The version number moves in an auto-bump commit that the repo's workflow pushes to `main` after the merge.

## What the script does

`scripts/ship.py`, under this skill's base directory, runs the whole chain; its docstring lists every step.

The session handles the two calls a script can't make: leaving a worktree through the harness, and resolving a conflict.

## Steps

1. **Run the script.**
   `python "<base directory>/scripts/ship.py" --pr <n>`, or with no `--pr` for the open PR on the current branch.
   Add `--repo <path to a local checkout>` when the PR lives in a repo other than the one holding the session's working directory.
   Add `--admin` only when Russell explicitly says to override branch protection.
   Run it as a background command (`run_in_background`): the merge waits on checks and the version bump, and the cache sync can outlast the shell's foreground timeout, so a foreground run gets moved to the background mid-way.
   The harness notifies you when it exits.
2. **On exit code 3, leave the worktree and rerun.**
   The script has printed `EXIT_WORKTREE` (docstring step 5 says why).
   Call `ExitWorktree` with `action: keep`.
   Then run the `then rerun:` command it printed, which resumes after the merge.
3. **On exit code 1, handle the `ERR` line.**
   A merge conflict is resolved by merging `origin/main` into the branch, fixing the conflicts, and pushing; then rerun.
   Any other `ERR` goes to Russell as printed.
4. **Relay the result.**
   Pass on the script's `PR`, `outcome`, `pulled`, `version`, `live`, and `note` lines.

A PR Russell merged himself still gets its main checkout synced, and for a plugin PR its cache refreshed, by running step 1 on it.
`python "<base directory>/scripts/ship.py" --sync-only` updates this computer's plugins and its clone of the plugins repo alone.
Add `--host <host>` to do it on another of Russell's computers, named as `ssh` names it.
