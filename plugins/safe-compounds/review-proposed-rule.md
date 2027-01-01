# Review a proposed rule

The rule proposer (`tools/sync_learned.py`) wrote a rule from commands the AI judged safe, and opened a PR for it.
Check the rule, bring it to Russell with one recommendation, and carry out his answer.

`explain.py` below is `python plugins/safe-compounds/tools/explain.py`.

## 1. Find the PR

Run `gh pr list --head <the brief's branch> --state all --json number,url,state,commits`, and take the PR that holds the brief's commit.
Any other is an earlier proposal for the same program.

- **Open:** go on.
- **Merged:** run the `ship-plugin` skill on it, then close with the `session-mgr:close` skill.
- **Closed:** ask Russell whether to drop the rule for good, which takes a PR that merges as step 4's **Drop**, or only to delete the branch, after which the same rule can be proposed again.
- **No PR, and origin has the branch:** open the PR from it, with its commit message as title and body.
- **No PR and no branch:** the run stopped before proposing anything, so close.

## 2. Check the rule yourself

Enter a worktree on the PR's branch.
Once `git branch --show-current` names that branch, merge `origin/main` into it locally, so you test the rule as main would hold it.

Read [Philosophy](README.md#philosophy), then look for a command the rule approves that is dangerous.
The proposer's own check can miss one, so judge the whole program yourself as [Adding a safe command](README.md#adding-a-safe-command) says, above all the options that load code, name a config file or another program, or write somewhere.
Trace each suspect with `explain.py trace <call file>`, a JSON file in `.tmp/` holding `tool_name`, `tool_input`, `cwd`, and `session_id`, to see whether the rule approves it.

Run the program's example commands as [Tests](README.md#tests) says, and read the PR's `safe-compounds-test` check once it finishes.

## 3. Bring it to Russell

Keep the PR as it is until he answers, and put any change you want in the recommendation.
Make this your first message to him, all in one:

- **The commands that led to it:** each one from the brief, quoted as [Open by showing the command](investigate-prompt.md#open-by-showing-the-command) says.
- **The rule:** what it would approve from now on, and what still prompts.
- **Your recommendation and why:** keep it, change it to a rule you spell out, or drop it.
- **The PR link,** ending in `/changes`.
- **One question:** whether to go ahead with your recommendation, saying that a yes also merges the PR.

Stay open until he decides.

## 4. Carry out his answer

- **Keep:** push step 2's merge if it made one, since `ship-plugin` needs the worktree and the PR on the same commit, then go on to step 5.
- **Change:** make the change on the branch, with an `ALLOW` or `PROMPT` case in `tests/rule_cases.json` for each form it moves, and update the PR's title and body.
- **Drop:** take the rule and its `ALLOW` cases off the branch, leaving a `PROMPT` case for each form he doesn't want approved, and retitle the PR `safe-compounds: keep <program> prompting`.

Keep `tests/rule_cases.json` sorted by `id`.
For a change or a drop, run the tests again, run the reviews the `git-workflow` skill requires, and push it all as one commit.
Write the commit, cases, and PR text in the generic terms [Carry out his decision](investigate-prompt.md#6-carry-out-his-decision) asks for.
When the reviews change what he agreed to, tell him and wait for his answer.

## 5. Record and ship

1. Run `explain.py record --shape "<shape from the brief>" --verdict <verdict> --reason "<one line>" --branch <branch>`, with `allow-rule` for a rule kept or changed and `stays-prompt` for one dropped.
2. Run the `ship-plugin` skill on the PR, then close with the `session-mgr:close` skill.
