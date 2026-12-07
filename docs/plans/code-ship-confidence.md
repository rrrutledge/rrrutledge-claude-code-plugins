# Ship confidence for code

## Why

Send-confidence learns two things from every staged message: what Russell changed, and when he'd send it unchanged.
The first feeds the writing rules; the second turns on auto-send where the evidence supports it.
[PR 1762](https://github.com/rrrutledge/rrrutledge-claude-code-plugins/pull/1762) gives code the first half: a review log per branch and a learning session for each miss Russell finds.
This plan gives code the second half.
A pull request is the code counterpart of a staged draft, and "he'd merge it unchanged" is the counterpart of "he'd send it unchanged".
Merging stays Russell's until the evidence clears the same bar auto-send uses, one kind of change at a time.

## Design

Code joins send-confidence as a second kind of artifact.
It shares the send-confidence folder (code drafts keep their own log file there, so the message readers never see a PR), the outcome sweep, the weekly refit and its ship gate, the auto-send test, and the digest's "sent without you" section.
It adds its own pieces where code differs: when a draft is scored, what counts as feedback, what gets measured, and how it ships.

### The draft: a PR when it opens

The stage gate that logs every staged message (`verify_gate.py`) already holds `gh pr create` until a code review has run.
When it lets the PR through, it scores the PR and logs a `scored` row with message type `code`, keyed by the PR and its head commit.
Each later push is a new revision of the same draft, the way a restaged message supersedes the one before it.

### The outcome: did Russell ask for anything

Russell's feedback on a PR lives in the session chat, almost never on GitHub: 198 of the last 200 merged personal-ai-pod PRs carry no GitHub comment or review.
So the outcome comes from the session transcript, the way a restaged message's feedback does today.

- **Good: shipped with no change asked.**
  The merged head is the scored head, or every commit after it came with no message from him in between (a CI fix, the session's own clean-up).
- **Miss: a change asked before shipping.**
  He asked for any change, however small, a miss was logged against it through PR 1762's `review_miss.py record`, or he closed it for its content.
- **Out of the fit: closed for other reasons.**
  Something else replaced it or the need went away, like a routing discard today.

`ship-plugin` records the outcome at merge, since it runs on his "ship it" and has the session in hand.
The outcome sweep settles every PR merged or closed some other way.

### What gets measured

The judge reads the PR diff, the ask, and a code edition of `uncertainty-aspects.md`.
Four aspects carry over with code wording:

- **Content latitude: how much the ask left open.**
  The share of the change's choices the session made on its own.
- **Stakes: the harm a wrong merge does.**
  What it touches on every run, what it sends or spends, and what it can't take back.
- **Rule coverage: how well the rules settle it.**
  How fully the repo's `CLAUDE.md` and the skills it names settle the change's choices, rated by the pre-PR reviewer the way `writing-review` rates messages.
- **Familiarity: how often this area shipped clean.**
  How many earlier PRs touched the same plugin and merged with no change asked.

A script adds the measurable attributes: lines and files changed, the share of the diff that is prose, whether tests changed, the reviewers' finding count, and whether a design review ran.
The judge labels a kind: `fix`, `feature`, `rule-lesson` (a learning session's PR), `prose`, or `config`.

### The model

The weekly refit fits code in the same run, with its own coefficient set, held-out gate, and per-kind back-test.
A code PR and a message share almost no attributes, so one regression over both would learn nothing across them.
The auto-ship test is the auto-send test, unchanged: the low end of the PR's predicted chance of a good outcome clears 90%, and at least 20 resolved PRs share the attributes that drive that prediction.

### Shipping on its own

When a new PR passes the auto-ship test, the session merges it through `ship-plugin` and logs it `auto-sent`.
The drainer's digest already lists every `auto-sent` row in the log, so the merge reaches Russell there with no new digest code.
To undo a merge, Russell says "undo" on its digest entry; a session opens a revert PR, and the original counts as a miss in the next fit.
`send-confidence.md`'s list of sends that go out on their own gains "a PR that passes the auto-ship test", and `git-workflow`'s merge rule points at that list.

### A head start from past sessions

Past session transcripts already hold the PR opens, Russell's messages, and his "ship it".
A one-time backfill scores the PRs merged over the last few months from them, so the first fit has data the week it lands.

## Build order

Each step lands as its own PR, in this order:

- **A. PR 1762 merges first.**
  Its review log is the miss signal.
- **B. Score at PR open.**
  The code aspects file, the judge, the measurable attributes, and the `scored` row.
- **C. Record outcomes.**
  At `ship-plugin` merge, and in the sweep.
- **D. Backfill past PRs.**
- **E. Fit code weekly.**
  The weekly refit fits it and the weekly report shows it, per kind.
  Auto-ship stays off through this step.
- **F. Turn on auto-ship.**
  The merge on a passing score, the digest entry, and the undo.

## Every requested change is a miss

Any change Russell asks for counts as a miss, however small.
Many PRs already go out with no change asked, so auto-ship earned under that exact standard is the stronger result.
Splitting material from cosmetic changes waits until the exact standard has had its run.
