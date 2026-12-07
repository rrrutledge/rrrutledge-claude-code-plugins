# Learn from a review miss

Russell found something in a PR that the design review and the pre-PR code review both passed.
This session works out why and changes the review so the next one catches it.
The brief that launched it holds his words, the PR, and every logged review in order.

1. **Read the brief, then the PR's diff** (`gh pr diff <n> -R <owner/repo>`).
   Read the transcript folders it lists when the logged reviews leave unclear what a reviewer was handed.
2. **Name the stage that should have caught it**: the design note, the design review, the correctness pass, or the lean pass.
   The earliest stage that had what it needed is the one to fix.
3. **Diagnose which of these it was:**
   - **A check the reviewer read past.** The prompt already covers it; sharpen its wording so a reviewer can't miss it.
   - **A gap in the checks.** No check covers it; state the general condition that catches this kind of finding.
   - **The wrong inputs.** The reviewer was handed something that steered it, such as a design note whose constraints came from a brief rather than from Russell.
     Fix the step that builds the input.
   - **A brief that hardened Russell's words into constraints.** The handoff turned what he said into requirements he never stated.
     That fix goes into the handoff-writing guidance, `handoffs.md`, through a PR on its mirror in personal-ai-pod's `global/` folder; launch a session rooted in that repo for it, per `git-workflow`'s rule on other repos.
4. **Write the lesson in its home:**
   - **A check:** `design-review/design-reviewer-prompt.md` for a design miss, `pr-code-review/lean-reviewer-prompt.md` for anything in the code, correctness lessons included.
   - **A process step:** the `SKILL.md` of the skill that runs the step.
   Run `writing-flow`'s overlap search over the skill folder first, fold into an existing check when one is close, and add a new one only when none is.
   State the general condition, not the case: the next miss won't be this PR.
5. **Open one PR** with the change, after the `writing-review` pass on every changed prose file.
   Its body names the miss in a sentence, the stage that missed it, the diagnosis, and the brief's file name.
6. **Report in one line** what changed, with the PR link.
   When the diagnosis is that the miss was a one-off call no check should make, report that in one line and close via `session-mgr:close`.

The success signal: over time, Russell's PR comments stop finding things the review passed.
