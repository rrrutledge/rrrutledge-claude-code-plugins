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
   - **A gap in the checks.** No check covers it; write one.
   - **The wrong inputs.** The sources were sound, and the step that built the reviewer's input from them built it wrong.
     Fix that step.
   - **A brief that hardened Russell's words into constraints.** The handoff turned what he said into requirements he never stated.
     That fix goes into the handoff-writing guidance, `handoffs.md`, through a PR on its mirror in personal-ai-pod's `global/` folder; launch a session rooted in that repo for it, per `git-workflow`'s rule on other repos.
   - **A one-off call no check should make.** Report that in one line and close via `session-mgr:close`.
4. **Write the lesson in its home:**
   - **A check:** `design-review/design-reviewer-prompt.md` for a design miss, `pr-code-review/lean-reviewer-prompt.md` for anything in the code, correctness lessons included.
   - **A process step:** the `SKILL.md` of the skill that runs the step.
   Run `writing-flow`'s overlap search first, and state the general condition that catches this kind of miss.
5. **Open one PR** with the change, after the `writing-review` pass on every changed prose file.
   Its body opens with what Russell reacted to, since he judges the new check against it and may no longer remember the PR: his words quoted verbatim, the PR he commented on as a link with a sentence on what it does, and the excerpt from its diff his words point at.
   Then it names the stage that missed it, the diagnosis, and the brief's file name.
6. **Report** what changed, with the PR link, after the same three things the PR body opens with.
