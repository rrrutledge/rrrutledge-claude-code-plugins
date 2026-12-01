# safe-compounds: fewer prompts, every prompt investigated, one lessons PR a day

## Recommendation

One build, in this session, of three parts:

1. **The hook's AI judge decides by the README's Philosophy**, the standard `explain-approval` already uses, so safe calls stop reaching you.
   This is `plan/safe-compounds-ai-judge`, taken over from "safe-compounds: improve the AI fallback", which has been told to stand down.
2. **Every call the hook still hands to you starts an investigation session at once**, with no cap.
   It finds the fix (an allow rule, or a block rule that steers future commands of that shape into a form the hook approves) and pushes it to a lesson branch, with no PR.
3. **Once a day, a worker session opens one PR** with every lesson from that day: the investigations' fixes and the rules learned from the AI judge's calls.
   It stays open so you can ask about it.

`/safe-compounds:explain-approval` is deleted; its judgment steps become the investigation session's instructions.

## Why the hook says unsafe when `explain-approval` says safe

The two use different standards.

- **`explain-approval`** judges against the README's Philosophy: a call is fine when it is read-only, or when its effect is surely reversible, and opening a PR or a draft merge request is named as reversible.
- **The hook's judge** (`judge_command` in `commands.py`) calls a command dangerous when it "publishes, deploys, or sends data to a remote service", when the program is unfamiliar, and when it is unsure.
  By that standard, every write to a remote API is dangerous, including the reversible ones.

The AI-judge plan measured the gap on a month of your real commands: today's judge refuses 74 of 459 commands the Philosophy calls safe.
With the Philosophy written into its prompt, on Haiku at medium effort, it refuses 4, and still approves none of 96 dangerous ones.
The `glab api -X POST .../merge_requests` prompt at 10:17 AM Central on Dec 1 is one of the 74.

## Part 1: the judge uses the Philosophy

As written in `docs/plans/safe-compounds-ai-judge.md` on `plan/safe-compounds-ai-judge`:

1. The Philosophy standard text lives once in `commands.py`, and both the command judge and the script judge (`scripts.py`) use it.
2. The command judge runs on Haiku at medium effort.
3. The judge's one-line reason goes into each journal entry and the debug log; parts 2 and 3 read it.
4. `tools/judge_eval.py` runs a labeled case file through the judge with real AI calls; the adversarial set ships in the repo, and the November replay set (private paths) stays local in that plan's `.tmp/`.
5. The README says the judge applies the Philosophy and records its reason.

The P2 prompt and its scores are in that plan; the build re-runs the eval before the PR opens.

## Part 2: an investigation for every deferred call

### The hook starts it

The hook already knows the moment it gives up on a call: every path that ends in `defer()`.
At that point it:

1. Appends the call to a local queue (`~/.claude/safe-compounds-prompts.jsonl`) with why it deferred: which segment, which check refused it, and the judge's verdict and reason when the judge ran.
2. Starts the launcher as a detached process and exits, so the prompt appears as fast as it does now.

Any failure in the new code is logged and the call still defers to you; this path never allows or blocks a call.
Under the test suite the launch is off (pytest sets an environment variable), since the tests run the hook thousands of times.

### The launcher (script, no tokens)

For each queued call it:

1. Keys the call by shape: tool name, program, and first subcommand for Bash (`glab api -X POST`); tool name for MCP and other tools; tool and folder class for Write and Edit.
2. Skips a shape already under investigation or already in the ledger, so a burst of the same command starts one session, not twenty.
3. Skips a call that one of your `settings.json` allow rules approves after the hook defers, since that call never prompts you.
4. Launches every other shape at once through session-mgr's `spawn-session.py --model sonnet --prompt-file <brief>`, the brief holding the call, its defer reason, and other calls of the same shape.

The launch runs only with `"auto_explain": true` in `safe-compounds-config.json`, because the repo is public and other people install safe-compounds without session-mgr.

### The investigation session (judgment)

It follows `investigate-prompt.md`, the judgment steps moved out of `explain-approval`:

1. Judges the call against the Philosophy, apart from what the hook decided.
2. Picks the fix:
   - **an allow rule**, from the README's "Adding a safe command" table, when the call is safe and provable;
   - **a block rule with a corrective message**, when the call is safe only in a form the hook can approve, so the agent rewrites future calls of that shape into that form;
   - **none**, when the call genuinely needs you (irreversible, or unprovable), or the defer was a timing artifact.
3. For a fix: writes it with a corpus case in `tests/corpus_def.py`, runs the tests, and pushes it to its own branch `safe-compounds-lesson/<shape>`, with no PR.
4. Records the verdict in the ledger (`~/.claude/safe-compounds-explained.jsonl`): shape, verdict, reason, branch, and any question it couldn't settle without you.
5. Closes.

It can start while the dialog is still open, so it can't know whether you approved.
A fix for a call you denied shows up in the daily PR, where you drop it.

## Part 3: one lessons PR a day, from a worker session

A scheduled task runs `tools/daily_lessons.py` once a day (6:00 PM Central unless you pick a time).
The script does the mechanical part:

1. Cuts `safe-compounds-lessons/<date>` from main.
2. Merges each lesson branch pushed since the last run, in order; a branch that conflicts is left for the session.
3. Runs `sync_learned`'s proposal step on the day's journal, committing its rules to the same branch.
   `sync_learned` no longer runs at session end, and the rolling `safe-compounds-learned` PR (#1644) is carried into the first daily PR and closed.
4. Launches the worker session with a brief listing the day's lessons, the conflicting branches, the ledger's verdicts, and its open questions.

The worker session:

1. Resolves the conflicts, runs the tests, and opens one draft PR: one section per lesson, its reason, and generic example commands (the queue holds private paths, and the repo is public).
2. Lists the shapes that stay a prompt, with why, and the questions the investigations left for you.
3. Stays open for your questions; when you say ship it, it runs `ship-plugin`.

## Every step, classified

| Step | Script or session |
|---|---|
| Record the deferred call and why | Script (hook) |
| Start the launcher | Script (hook) |
| Shape key, in-flight and ledger skip, allow-rule skip, launch | Script (launcher) |
| Judge against the Philosophy, pick the fix | Session (investigation) |
| Write the fix and its corpus case, act on the test result | Session (investigation) |
| Push the lesson branch, record the ledger entry | Script the investigation calls |
| Cut the day's branch, merge lesson branches, run `sync_learned` | Script (daily) |
| Resolve conflicts, write the PR, answer your questions | Session (daily worker) |
| Re-run the judge eval before part 1's PR | Script (`judge_eval.py`) |

## What else this touches

- **"safe-compounds: improve the AI fallback"**: told to stand down and to send any notes not in its plan; part 1 builds its plan as written.
- **"Safe"** (`glab api` and `gh api` branches, #1649 and #1650): when they merge, those calls stop deferring; until then a `glab api` investigation may propose the same fix, which the daily worker drops in favor of the open PR.
- **"safe-compounds: redirect hides the real command"**: changes what the hook judges for a redirection; no overlap.
- **Tools outside the hook's matcher** (`WebFetch`, `Skill`, `Read` outside `.claude/`): they prompt without the hook running, so nothing investigates them.
  When one bothers you, ask any session to follow `investigate-prompt.md` on it; that is the one job `explain-approval` did that this doesn't automate.

## Cost

- **Hook**: a file append and a detached process start, on defers only.
- **Launcher and daily script**: no tokens, apart from `sync_learned`'s one AI call a day.
- **Investigations**: one Sonnet session per new shape, roughly 100K to 200K tokens each, mostly cached reads.
  The count falls on its own: part 1 removes most defers, and each shape is investigated once.
- **Daily worker**: one Sonnet session a day.

## Build order

Four PRs, built one after another in this session: part 1 (fewest prompts soonest), part 2, part 3, then deleting `explain-approval`.
