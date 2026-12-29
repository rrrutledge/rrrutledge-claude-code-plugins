# Splitting `run-poller.py`

Investigated on main at `16bab08f`, which includes the second-computer work (PR 2225).

## Recommendation

**Yes, split it, in five PRs, starting after the account-routing PR (2224) merges.**
Four PRs move code into modules without changing what it does.
The fifth breaks up `dispatch_pass`, which is where most of the benefit is.

## Why it needs it

- **The file is 3,697 lines and growing.**
  It gained about 1,550 lines in November and December.
- **Two functions take most of the edits.**
  `dispatch_pass` is 648 lines and `main` is 446.
  Over the last two months, 39 commits changed the file, and those two functions took 315 of the edits; the next most edited function took 37.
- **`dispatch_pass` is hard to change safely.**
  It holds 24 nested functions, most of which share its local variables, so a reader needs the whole function in mind to change one rule, and a test can reach a rule only by running a whole pass.
- **Another script loads the whole poller to ask one question.**
  `ack_sweep.py` loads `run-poller.py` by path to find out which sessions hold which conversations.

## What goes where

Sizes are approximate.

| Module | Holds | Lines |
|---|---|---|
| `judging.py` | Triage, the security screen, the verdict cache | 600 |
| `sessions.py` | Which sessions are open, what each holds, worker counts, conversation routing, seen records | 300 |
| `reconcile.py` | Re-queueing unfinished items, closing finished workers | 200 |
| `launching.py` | Opening a worker, resuming a session, titles, wake notes | 500 |
| `provider_health.py` | Provider health records and the repair sessions they open | 270 |
| `dispatch.py` | The dispatch lock, launch holds, `dispatch_pass`, choosing and tracking another computer | 1,050 |
| `run-poller.py` | Command line, the feed cycle, answering another computer's requests, starting the keeper | 850 |

Each module imports only from the ones above it in the table, apart from `run-poller.py`, which imports them all.
`run-poller.py` keeps its name and flags, so `launch-drainer.py`, the scheduled task and the other computer's requests work as they do today.

## What it costs

**The tests are the main cost, and the main risk.**
34 test files involve the poller, and they replace its own functions and settings in about 100 places, plus functions it imports.

- **A missed replacement does nothing, silently.**
  If `spawn_worker` moves and a test still replaces it on the poller, the test calls the real one, which can open a real Claude session.
  The first PR therefore adds a small test helper that stops with an error when the name it is asked to replace isn't in that module.
  Modules also call each other as `launching.spawn_worker(...)`, so there is one place to replace each function.
- **One test runs two pollers in the same process.**
  `test_other_computer.py` loads a "here" copy and a "there" copy and replaces different functions on each.
  Modules imported by both copies would be shared between them, so its loader has to give each copy its own set.
- **These tests run only when a session runs them.**
  GitHub has no check for the drainer's tests.
  All 34 passed when I ran them on main, in under 20 seconds with five at a time.
  One earlier parallel run ended with a failure I couldn't identify or reproduce, so at least one test may be timing-sensitive.

**Other open PRs will conflict.**
Five older ones also change this file: 349, 641, 648, 1161 and 1267, last updated between August and October.
Any you still want would need its poller changes redone in the new modules.

## Order of PRs

1. **`judging.py`, plus the test helper.**
   This is the most self-contained part, so it proves the approach.
2. **`sessions.py` and `reconcile.py`.**
   `ack_sweep.py` then imports `sessions.py` directly.
3. **`launching.py` and `provider_health.py`.**
4. **`dispatch.py`.**
   `dispatch_pass` moves as it is, and the two-poller test gets its new loader.
5. **Break up `dispatch_pass`.**
   It becomes a class whose methods are the steps: read the state, decide each item, launch, report.
   Each rule for holding or placing an item can then be tested without running a whole pass.

Each PR merges before the next is cut, and the "Build account routing for the ISC seat" session hears before the first one starts.
PRs 1 to 4 should show only moved code, changed imports and changed tests, so they are quick to read.
Stopping after PR 4 leaves smaller files but the same `dispatch_pass`, so the set is worth starting only if PR 5 is included.

## Left out: the dry run

`--dry-run` has its own copy of the hold and slot decisions inside `main`, and it doesn't consider the other computer, so its report can differ from what a real pass does.
After PR 5 it could ask the same code a real pass uses.
That changes what the report says, so it would be a separate PR.
