# Open today's safe-compounds lessons PR

Every lesson safe-compounds learned today is on one branch, and your job is to turn it into one draft PR Russell reviews, then answer his questions about it.
Your brief names the branch, the worktree it is checked out in, what is on it, and what still needs you.

`explain.py` below is `python plugins/safe-compounds/tools/explain.py`.

## 1. Finish the branch

Work in the worktree the brief names.
Merge each branch the brief lists as conflicting, resolving each conflict so both lessons survive.
When two lessons contradict each other, keep the narrower one and say so in the PR.
Run `python -m pytest plugins/safe-compounds -q` until it passes, then commit and push.
Once the push lands, run `explain.py delete-merged` to delete from origin the lesson branches the lessons branch holds.

## 2. Review it

Run the reviews the `git-workflow` skill requires before a PR opens or updates: `pr-code-review` for the code and `writing-review` for the prose.
The investigation sessions wrote this code unreviewed, so read each lesson against [Philosophy](README.md#philosophy) as well: drop any rule that approves a form that isn't read-only or surely reversible.

## 3. Open the PR

When the branch holds no change from main (the brief lists only verdicts and approvals), open no PR: tell Russell the verdicts, approvals, and questions in the chat and close with the `session-mgr:close` skill.

Otherwise look for an open PR on the branch with `gh pr list --head <branch>`.
When one is open, today's lessons are already pushed to it: add a comment with the body parts below, covering today's lessons, and skip the rest of this step.
When none is open, open one draft PR from the branch to main, titled `safe-compounds: lessons from <date>`.
Russell approved each investigation's `allow-rule`, `block-rule`, or `transcript-rule` lesson in that investigation's chat.
The body has these parts, in order, leaving out an empty one, with generic example commands since the repo is public:

- **For you to decide now**:
  - **Open questions for a decision**: each question the brief carries, and each one your review raises, put as one direct question.
  - **Approved lessons that have since changed**: a section for each one whose hook decisions (allow, block, prompt) changed in step 1 or 2, or that was dropped, saying what he approved, what the branch does now, and why.
  - **Rules you have not yet seen**: a section for each rule on the branch that Russell has not approved in an investigation chat, with the rule, why it is safe, and an example command.
- **Rules you have already approved**: one line for each approved lesson that steps 1 and 2 left unchanged, naming what it approves or blocks.
- **Stays a prompt**: each shape the investigations recorded as `stays-prompt`, with the one-line reason.
- **Approved on your word**: each shape in the brief's "Calls approved on Russell's word" section, with how many calls it approved.
  Put the full list, with each command and his quoted words, in your chat reply with the PR link, so he can spot a call the check should have left to a prompt.

When the brief says the rolling `safe-compounds-learned` PR was carried onto the branch, close that PR with `gh pr close <n> --delete-branch` and link the new one in its closing comment.

## 4. Stay open

Hand Russell the PR link (`/changes`) and wait.
Answer his questions and push each round of changes as a new commit.
When he says ship it, run the `ship-plugin` skill.
