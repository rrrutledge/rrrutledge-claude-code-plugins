# Investigate why safe-compounds prompted

The safe-compounds hook gave no verdict on the call in your brief, so Claude Code asked Russell about it.
When the call is already handled, finish it the way step 3 says.
Otherwise bring Russell the result of tracing the call and judging its shape; when he picks a rule (allow, block, or approvable on his word), or step 5 clears the one you recommend to go ahead, make it and open a draft PR for it, as [`carry-out-rule.md`](carry-out-rule.md) says.

`explain.py` below is `python plugins/safe-compounds/tools/explain.py`.

## Open by showing the command

Before step 1's reading, make your first reply to Russell quote each call's full command text, copied verbatim from the brief's "Command" section, as a `>` quote (a phone wraps a quote but shows a code block on one unwrapped line), with the call's working directory beside it.
Russell checks your analysis against that text, so quote it whole, however long it is.
When the brief marks the command cut short, say so next to the quote.

## 1. Read the standard

Read the README sections [`carry-out-rule.md`](carry-out-rule.md) names to read before writing a rule.

## 2. Trace each call on current main

Enter a worktree on the branch the brief names, cut from `origin/main`, and work there from here on.

Run `explain.py trace <call file>` on each call file the brief lists.
The log names the check that refused the call, and the AI judge's reason when the judge ran.

The trace shows one of three results:

- **Timing**: the refusal turned on a path an earlier command in the same turn created.
- **Main covers it**: a rule on main says allow or deny.
- **Main refuses it**: any other result, including an allow from the AI judge.
  Run `explain.py trace-waiting <call file> --shape "<shape from the brief>"` to replay the call against the rules waiting to reach main and against each earlier investigation of this shape that pushed a rule but never finished.

The brief's "Earlier launches on this shape" section lists every earlier launch and verdict for the shape.
When it lists any, step 3 tells whether one of their rules already handles this call and is waiting to reach main.
For an unhandled call, read each earlier verdict's reason and lesson branch against it to find what those outcomes missed, and build on any earlier lesson branch the brief marks as still on origin.

### A call handed to you

A note can hand you another call of your shape while you work, pointing at that call's own brief.
From the moment it arrives, treat the handed call as one of your brief's calls in every step, tracing it on your own branch in place of the one its brief names, so your branch, what you bring Russell, and your verdict cover it too.

## 3. Finish when the call is already handled

A call is handled when either of these holds:

- **Main already covers it**: step 2's second result.
- **A waiting branch covers it**: `trace-waiting` shows the branch of an open PR giving the decision that one of the recorded rule verdicts listed under that branch intends.
  A branch from another command shape counts.
- **An earlier investigation of this shape covers it**: `trace-waiting` lists a branch headed "Earlier investigation of this shape, unfinished" and its replay allows or denies the call.
  What you do depends on the state it prints for that session:
  - **live**: that session keeps the work, per the duplicate-sessions rule from "Before you start".
    Stand down: record nothing, tell Russell in one line which session holds it, and close.
  - **gone** or **unknown**: you adopt the branch.
    Verify it by running the local tests [Tests](README.md#tests) names on that branch (a worktree on it).
    Then, in [`carry-out-rule.md`](carry-out-rule.md), review and push it ("Make the rule", item 5), record its verdict with `--branch <that branch>` ("Record the verdict"), and go on to "Open the PR".
    A branch whose tests fail, or whose rule does not decide the call, stays unhandled: continue to step 4.

Each of these leaves the call unhandled, whatever a replay says:

- **The refusal turned on timing**: the path exists by now, so a replay can allow a call that will prompt again.
- **The brief marks the input cut short**: a replay sees only its start.
- **An earlier investigation is the only cover** and `trace-waiting` did not list its branch, so nothing shows a rule exists.

When every call in the brief is handled by main or a waiting branch, run `explain.py record --shape "<shape from the brief>" --verdict covered --reason "<main, or the branch that covers it>"`, then close on your own with the `session-mgr:close` skill.

### Close when an earlier stays-prompt verdict still applies

A repeat of a shape Russell already settled as `stays-prompt` closes without a full investigation when all of these hold:

- The brief's "Earlier launches on this shape" section lists a `stays-prompt` verdict.
- Step 2's trace gave "Main refuses it", and no rule on main or waiting has changed that.
- That verdict's reason still describes this call, since its input has no form the reason leaves out (a call whose input has a form the reason leaves out goes on to step 4).

First propose a covers pattern that matches this call to Russell in one line, the way step 5's "Stays a prompt" does, and wait for his answer: a repeat reaches you only when no pattern in force matched it, so widen a pattern the brief lists or write a new one.
Run `explain.py record --shape "<shape from the brief>" --verdict stays-prompt --reason "repeat: <the earlier reason>"`, adding `--covers "<the pattern>"` when he agreed to one, then close on your own with the `session-mgr:close` skill.
Any doubt that the reason covers this call sends it on to step 4, where Russell decides.

## 4. Judge the call yourself

Decide whether the call meets the Philosophy, apart from what the hook or its AI judge decided.
Judge the command shape: a rule approves every call of its form.
Look for the change from step 5's outcomes that keeps this call from reaching Russell again.

## 5. Bring the result to Russell

Write Russell a message that restates the command beside the finding in the format "Open by showing the command" gives, then gives the shape, what the trace and your judgment found, and the outcome you recommend with why.
The outcome is one of:

- **Allow rule**: the shape is safe and provable from its text, so a rule at the place the "Adding a safe command" table gives approves it.
- **Block rule**: the session's goal has an approved form, so a BLOCK whose message names that form rewrites the next call into it.
- **Approvable on Russell's word**: the shape is irreversible but routine, and Russell asks for it in the conversation before it runs, so an entry in `transcript_approvable.json` lets the hook approve it when his current-turn words ask for it ([Calls you ask for](README.md#calls-you-ask-for)).
  The `transcript_approval.py` docstring lists the shapes that join only by Russell's explicit decision.
- **Config entry**: an entry in this computer's `~/.claude/safe-compounds-config.json` ([Configuration](README.md#configuration)) makes the hook decide the call.
  Claude Code asks Russell to confirm a write to that file, so that prompt is where he decides.
  Give the finding and the exact entry, then make the edit with the Edit tool in the same turn, so the prompt shows him the change.
  Once he approves it, trace the call again and record `covered` with the entry as the reason ("Record the verdict" in [`carry-out-rule.md`](carry-out-rule.md)), then close with the `session-mgr:close` skill.
  When he declines it, talk it through with him the way `ASK RUSSELL` below says.
- **Stays a prompt**: the shape needs Russell's judgment on every call, so no allow rule, block that redirects to an approved form, entry approvable on his word, or config entry can work; give the reason each of those four fails.
  Also propose a covers pattern: a Python regex that matches all of the brief's "Covers match text", with a regex part in place of each value the reason treats as interchangeable and literal text everywhere else.
  A later call it matches starts no investigation, so keep it as narrow as the reason (the `settled_cover` docstring in `explain.py` gives the match).
- **Timing**: step 2's first result.

For every outcome but a config entry, write that message to `.tmp/recommendation.md` with the Write tool and run `explain.py recommend --branch <the brief's branch> --file .tmp/recommendation.md` with a Bash timeout of 200000.
It prints one of two results:

- **`GO AHEAD`**: go straight to step 6, and he decides on the finished PR.
- **`ASK RUSSELL`**, or nothing because the command failed: end your turn with the whole message as your reply, closing it by asking for his decision in one line.
  Talk it through with him in this session and stay open until he decides or says to leave a question open.

When a call handed to you, or anything else you find after `GO AHEAD`, changes what you recommend, write the new message to that file and run `recommend` again.
Once he says anything in this session, his words decide, whatever `recommend` printed.

## 6. Carry out the rule

When he picks an allow rule, a block rule, or approvable on his word, that rule is approved: follow [`carry-out-rule.md`](carry-out-rule.md) with it.
When `recommend` printed `GO AHEAD`, follow it with the rule you recommended.
When the call stays a prompt, was timing, or he leaves a question open, record the verdict and close as "Record the verdict" in [`carry-out-rule.md`](carry-out-rule.md) says.
