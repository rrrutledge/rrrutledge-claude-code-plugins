---
name: pr-code-review
description: "Code review before a PR opens. Use before any PR whose diff changes code, or when the review gate denies one."
---

# PR code review

This is the code half of the pre-PR review `git-workflow` requires ("Everything in the diff is reviewed before the PR opens"); `writing-review` is the prose half.
`writing-review`'s **The stage gate** covers the gate that enforces both; the files it lists as `code:` are this skill's.
Which files count as code is the gate script's own test (`classify_changed_file`): hand-written program logic, leaving out data, config, lockfiles, and generated output.
Every size of code change takes the review; a small diff makes a small review.

The steps below call the gate script `<gate>`; invoke the `writing-review` skill, whose mint step (How to run it, step 6) gives the script's path.
Pass every `<gate>` call the same `--base` and `--head` the PR will use.
`<review_miss>` is `python "<this skill's folder>/scripts/review_miss.py"`; the record it keeps of each pass is what the learning session reads when a reviewer finds a miss.

## How to run it

1. Commit the work, then list what the gate would deny: `python <gate> pending`.
   The `code:` lines are this review's files; `prose:` lines go to `writing-review`.
   When `design-review` has settled no note that covers this branch, run it now, however small the diff, and bring the code to the design it settles before step 2.
2. **Correctness pass.**
   Dispatch a fresh `general-purpose` subagent on `model: sonnet`, since `code-review` runs on the model of whoever invokes it.
   Its brief: invoke the `code-review` skill with the Skill tool, with `medium <the PR's head branch>` as the arguments, and reply with the skill's findings exactly as it returned them.
   Log its reply with `<review_miss> log --kind correctness --agent <the subagent's id>`.
3. **Lean pass.**
   Dispatch a fresh `git-workflow:code-reviewer` subagent with `lean-reviewer-prompt.md`, giving it the base and head refs, the `code:` files, Russell's request in his own words, the path of the design note `design-review` settled, and the absolute path of `design-review/design-reviewer-prompt.md`.
   The brief holds just these, for the reason in `design-review`'s step 3.
   The reviewer must come to the diff cold, for the same reason `writing-review` gives for its own reviewer.
   Log its reply with `<review_miss> log --kind lean --agent <the subagent's id>`.
4. Apply the findings you accept from both passes, run the repo's build and tests (the commands the repo's rule files name, per `git-workflow`), and commit once they pass.
   These commits stay local until squashed per `git-workflow`'s "Each round of review feedback".
   A failure from a fix is a new finding for this round: fix it the same way before committing.
   **A finding whose fix adds code to mechanism this branch itself adds reopens the design.**
   Run `design-review` again with the finding added to the note; when it settles on a simpler or smaller design, cut a fresh branch from main and run `design-review` there on that design before building it.
   The fresh branch gets its own two rounds, starting at step 1.
5. Review the fixes: run steps 2 and 3 again, each with a fresh reviewer.
   A first round that leaves the code unchanged goes straight to step 7.
   The lean reviewer gets the fix commits alone, as the range from the last reviewed commit to the head; the correctness pass reviews the whole branch again, since `code-review` takes a branch target.
6. The review is two rounds at most: steps 2 and 3, then step 5.
   Apply the second round's findings you accept as in step 4, and go straight to step 7.
   Rejecting a finding follows `writing-review`'s **Standing to disagree**.
   A finding that is a **missed requirement** (`design-reviewer-prompt.md`'s Step 3) is settled per `design-review`'s step 4.
7. Mint the code receipt on every file the gate still lists, those the fixes touched included: `python <gate> mint --kind code --pending`.
   Then open the PR.

The PR body carries one line per finding you rejected and why.

## When a reviewer finds what the review passed

Anything Russell or another reviewer raises about a PR's design, code, docs, or description, in chat or on the PR, is a miss when this review and `design-review` passed it, whatever kind of finding it is, an optional suggestion included.
Each miss improves the next plan and PR.
For Russell's comment, run these steps when he makes it, except one that turns down a GitHub PR, where closing it with `gh pr close` starts the session; for another reviewer's comments, run them once the comments are answered, with the commits pushed and the replies posted, so the learning session reads the comments and their answers together:

1. Write the comments verbatim to a `.tmp/` file, each with who wrote it and the file and line it sits on.
2. Run `<review_miss> record --pr <the PR's URL> --feedback-file <file>`, which starts the learning session, and name that session by its title in your reply.

The learning session follows `learn-from-miss.md`.

To tell Russell how each model's reviews are doing, or whether a change to the checks helped, run `<review_miss> count`, with `--since` and the change's date for the second.
