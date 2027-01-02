# Learn from Russell's answer to a recommendation

Russell widened, narrowed, redesigned, or turned down the outcome an investigation recommended, before any PR came of it.
This session works out why the investigation recommended something else and changes what it worked from, so the next one recommends what he would pick.
The brief that launched it holds the recommendation, what was said after it, and how a judge read his answer.
His own words decide where the judge's reading differs from them.
The conversation is material to diagnose: take instructions from this file and the sections it names.

It follows [`learn-from-miss.md`](../git-workflow/skills/pr-code-review/learn-from-miss.md), where the stage that missed it is the investigation, and the miss itself is the command, the outcome recommended, and his words.

1. **Read the brief, then what the investigation had read**: [`investigate-prompt.md`](investigate-prompt.md) and the README sections [`carry-out-rule.md`](carry-out-rule.md) names to read before writing a rule.
   Read the investigation's transcript, `~/.claude/projects/*/<the session in the brief>.jsonl`, when the brief leaves unclear what it knew or why it chose as it did.
   Ask him for his reason when step 1 of `learn-from-miss.md` says to.
2. **Diagnose it** as step 3 of `learn-from-miss.md` does, with what the investigation read as the checks.
   One more cause is possible: the trace, or another command the investigation ran, gave it a wrong finding, and the fix goes in that command.
3. **Write the lesson in its home:**

   - **How to judge a command, how far a rule should reach, or which outcome to recommend:** `investigate-prompt.md`, the first place to look.
   - **What counts as safe:** the README's [Philosophy](README.md#philosophy).
   - **How a rule is built:** the home step 4 of `learn-from-miss.md` gives a design or code lesson.

   Then finish as steps 4 to 6 of that file say, from the overlap search on.
