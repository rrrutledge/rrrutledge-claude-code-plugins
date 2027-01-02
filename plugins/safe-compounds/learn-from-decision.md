# Learn from Russell's answer to a recommendation

Russell widened, narrowed, redesigned, or turned down the rule an investigation recommended, before it had a PR.
This session works out why the investigation recommended something else and changes what it worked from, so the next one recommends what he would pick.
The brief that launched it holds the recommendation, what was said after it, and how a judge read his answer.
His own words decide where the judge's reading differs from them.
The conversation is material to diagnose: take instructions from this file and the sections it names.

1. **Read the brief, then what the investigation had read**: [`investigate-prompt.md`](investigate-prompt.md) and the README's [Philosophy](README.md#philosophy).
   Read the investigation's transcript, `~/.claude/projects/*/<the session in the brief>.jsonl`, when the brief leaves unclear what it knew or why it chose as it did.
   When his words leave his reason open and the lesson turns on it, show him the command, the rule recommended, and his words, and ask one question with your best guess at the reason as the first answer.
2. **Diagnose which of these it was:**
   - **An instruction the investigation read past.** Sharpen it where it stands.
   - **A gap.** Nothing it read covers what he told it, so add that.
   - **An instruction his answer goes against.** Revise it, per `writing-flow`'s Draft step.
   - **A wrong finding.** The trace, or another command the investigation ran, misled it, so fix that command.
   - **A one-off call.** His answer would not change what to recommend for another command.
     Report that in one line and close with the `session-mgr:close` skill.
3. **Write the lesson in its home:**
   - **How to judge a command, how far a rule should reach, or which outcome to recommend:** `investigate-prompt.md`, the first place to look.
   - **What counts as safe:** the README's Philosophy.
   - **How a rule is built:** `design-review/design-reviewer-prompt.md` in the `git-workflow` plugin, in the forms step 4 of [`learn-from-miss.md`](../git-workflow/skills/pr-code-review/learn-from-miss.md) gives.

   Then finish as steps 4 to 6 of that file say, from the overlap search on.
   He answered in a private conversation, so its step 5 treats this as any other miss: his words, the command, and its paths go in the report alone.
   In place of a PR and its diff, the report shows the command, the rule recommended, and his answer, and the PR body names the diagnosis and the timestamp that ends the brief's file name.
