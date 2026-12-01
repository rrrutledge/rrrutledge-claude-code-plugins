# safe-compounds: explain every prompt without being asked

## Recommendation

Record every permission dialog the moment it appears, with a `PermissionRequest` hook that writes the exact tool call to a local queue and decides nothing.
A script then does all the mechanical work on that queue: it reads the session transcript to learn whether you approved or denied each call, re-runs the call through the current hook to drop what a merged fix already covers, traces which check refused it, groups calls by command shape, and skips shapes already diagnosed.
Only what is left reaches a Claude session, one Sonnet session per batch, capped at one running at a time and four a day.
That session does the two steps that need judgment, safety against the README's Philosophy and the rule that would allow it, and puts every proposed rule in one rolling draft PR.
Its verdict on each shape goes into a local ledger, so a shape is diagnosed once, not every time it prompts.

You stop screenshotting and running `/safe-compounds:explain-approval`; you review a PR of finished diagnoses instead.

## Q1. The signal: which call prompted, and what you answered

**The call: `PermissionRequest`.**
Claude Code runs this hook event exactly when it is about to show a permission dialog, after `PreToolUse` gave no decision and no settings rule matched.
Its input carries `session_id`, `transcript_path`, `tool_name`, and `tool_input`, which is the exact call you are being asked about.
It fires before you act, and it fires only for calls that actually reach a dialog, so it records prompts you had to answer and nothing else.
A hook that prints nothing leaves the dialog unchanged.

Two other places looked plausible and are worse:

- **`~/.claude/hook-debug.log`** carries no session or call id, logs no defer line for most non-Bash tools, and the test suite writes its fake commands into the same file (the 10:15 and 10:19 AM Central entries on Dec 1 are pytest runs).
  It can't tell a real prompt from a test, or join a prompt to its answer.
- **The `permission_prompt` Notification** fires only after a dialog has waited about six seconds and carries no tool name or input.

**The answer: the transcript.**
No hook fires when you click No: `PermissionDenied` covers only the auto-mode classifier, and `PostToolUse` fires only for calls that ran.
The session transcript records both outcomes on the call's `tool_result`:

- **Approved**: an ordinary tool result.
- **Denied**: an error result reading "The user doesn't want to proceed with this tool use", followed by anything you typed as the reason (confirmed in this repo's transcripts from Nov 30).
- **No result yet**: the dialog is still open, or the session ended with it open.

So capture happens at the dialog and the outcome is read later, from the transcript, by the triage script.
Matching works by tool name plus the exact input, because `PermissionRequest` carries no `tool_use_id`; the transcript's `tool_use` block gives the id that ties the call to its result.

## Q2. Where the trigger lives and how it launches

### Capture

A `PermissionRequest` entry in safe-compounds' `hooks.json`, with no matcher so every tool is covered, runs a small capture script.
It appends one line to `~/.claude/safe-compounds-prompts.jsonl` (time, session id, transcript path, cwd, tool name, input cut to 2,000 characters), prints nothing, and exits 0 inside a catch-all.
A failure anywhere in it leaves the dialog exactly as it would have been: the call is never allowed or blocked by this path.
It imports nothing from the hook library, so it adds only Python's start-up time to a dialog you were going to wait on anyway.

It then starts the triage script detached when no triage has started in the last 30 minutes (a stamp file), and returns.

### Triage (script, no tokens)

`tools/explain_queue.py` waits 10 minutes before reading the queue, so a burst of prompts lands in one batch.
Then, for each queued call:

1. **Resolve the outcome** from the transcript: approved, denied (with your typed reason), or no result.
   A call with no result stays queued; after 24 hours it is marked unanswered.
2. **Replay it** through the installed hook in-process with the AI calls off.
   A call the current code now allows is dropped, so a merged fix (the `glab api` and `gh api` branches, the AI-judge prompt) quiets this pipeline on its own.
3. **Trace the refusal**: which segment failed and which check refused it, in the vocabulary `explain-approval`'s step 2 uses (unknown program, subcommand not in its set, a conditional flag, a path outside the allowed folders, an AI verdict and its reason, or `rewrite_for_judging` unsure).
   This needs the hook to report its refusal reason through a return value or a log sink the replay can read, instead of only the debug log.
4. **Key by shape**: tool name, program, and first subcommand for Bash (`glab api -X POST`); tool name for MCP and other tools; tool and folder class for Write and Edit.
5. **Filter**: drop shapes the ledger already holds, and flag a shape whose program names an open safe-compounds PR (`gh pr list`), so the session links it instead of proposing a second fix.
   Denied shapes go straight to the ledger without a session (Q4).
   Calls for tools outside the hook's matcher (`WebFetch`, `Skill`, `Read` outside `.claude/`) are counted, not diagnosed, so you can see if one tool dominates.
6. **Batch and launch**: write up to 8 shapes, most-prompted first, to a brief in the repo's `.tmp/`, with each shape's example calls, counts, outcomes, and trace.
   Launch with session-mgr's `spawn-session.py --prompt-file <brief> --model sonnet --title "safe-compounds: explain <n> prompts"` when no diagnosis session is running (its `.session` receipt) and fewer than four ran today.
   Anything over the cap stays queued for the next run.

**Opt-in and dependency.**
The repo is public and other people install safe-compounds without session-mgr.
The launch runs only with `"auto_explain": true` in `safe-compounds-config.json`; without it, or when `spawn-session.py` can't be found, triage writes the brief and stops.

## Q3. What the launched session does, and where it reports

The brief points the session at `explain-approval`'s judgment steps, which move into a shared file both paths read: the slash command for a one-off, the batch session for the queue.
Steps 1 and 2 of today's command (identify the tool, trace the decision path) become the triage script's trace, which the manual command also runs, so a manual explain spends fewer tokens too.

For each shape, the session:

1. **Judges safety** against the two-part test in the README's Philosophy, independent of the hook's own verdict.
2. **Decides** one of: a rule from the "Adding a safe command" table, a timing artifact with nothing to fix, or stays a prompt (and why it resists proof).
3. **For a rule**: adds it with a corpus case in `tests/corpus_def.py`, runs the tests, and commits it to the rolling `safe-compounds-explained` branch, one commit per shape, so you can drop one by reverting it.
   The PR body lists each rule with its reason; like `sync_learned`, it carries generic example commands, never a raw command from the queue, since the queue holds private paths.
4. **Records every verdict** in the ledger (`~/.claude/safe-compounds-explained.jsonl`): shape, verdict, one-line reason, PR link.
   The ledger is what keeps a "stays a prompt" shape from being re-diagnosed tomorrow.

Its closing report names the PR and lists the stays-a-prompt verdicts, which you read from the session list on your phone or computer.
When a batch produces no rule, no PR changes, and the report alone carries the verdicts.

**Why one rolling PR, not a PR per shape.**
At four batches a day, a PR per shape would be many small PRs a day; one draft PR gives you one place to review, the same way `safe-compounds-learned` works.
The cost is that a rule you want sooner waits for the rest; you can cherry-pick one into its own PR when that matters.
This is the open decision below.

## Q4. Approved and denied prompts

- **Approved**: you judged it worth running, so it gets the full diagnosis and, when it passes Philosophy, a rule.
- **Denied**: you said no, so no rule is ever proposed from it.
  Triage records it in the ledger as "denied, keeps prompting" with any reason you typed, and launches nothing.
  A shape you approved once and denied once goes to the session marked mixed, and the session leaves it a prompt unless the denial reason shows it was about the agent's choice rather than the command (say, the wrong repo).
- **Unanswered** (the dialog sat open, or the session ended): diagnosed like an approval but labeled, since you never ruled on it.

## Q5. Cost per prompt

- **Capture**: no tokens; one Python start per dialog.
- **Triage**: no tokens; it runs at most every 30 minutes.
- **Diagnosis**: one Sonnet session per batch of up to 8 shapes.
  The brief arrives pre-traced, so the session reads the README, the shared judgment steps, and the source files for its shapes, not the whole hook; expect roughly 100K to 200K tokens per batch, most of it cached reads.
  At the caps that is at most four sessions a day, and fewer once the backlog drains, because each shape is diagnosed once.

What keeps it cheap, in order of effect:

1. **Dedupe by shape plus the ledger**: hundreds of prompts a day collapse to a handful of new shapes.
   The AI-judge plan counted 2,726 prompted commands in November, from far fewer distinct shapes.
2. **Replay before launch**: whatever the peer fixes land drops out with no session.
3. **Denied shapes never launch.**
4. **The trace is code**, so the session spends tokens only on judgment and the diff.
5. **Sonnet**, per `handoffs.md`: the brief resolves the investigation, leaving bounded work.

## Every step, classified

| Step | Script or session |
|---|---|
| Capture the call at the dialog | Script (capture hook) |
| Read the outcome from the transcript | Script (triage) |
| Replay through the current hook, drop what now passes | Script |
| Trace which check refused it | Script |
| Shape key, dedupe, ledger filter, open-PR flag | Script |
| Denied shape into the ledger | Script |
| Batch, rate-limit, write brief, launch | Script |
| Judge safety against Philosophy | Session |
| Choose the mechanism, or say why it stays a prompt | Session |
| Write the rule and its corpus case | Session |
| Run the tests | Session runs the command; pass or fail decides the next step |
| Commit to the rolling branch, open or update the draft PR | Script the session calls (the branch and PR mechanics mirror `sync_learned`'s) |
| Record the verdict in the ledger | Script the session calls with shape, verdict, reason, link |
| Closing report | Session |

## Where this touches the other safe-compounds work

- **"safe-compounds: improve the AI fallback"** (`plan/safe-compounds-ai-judge`): its step 3 records the judge's reason in the journal and the log.
  The trace in triage step 3 wants that same reason, so the two should share one way of surfacing it; whichever lands second reuses the first.
  When its new prompt ships, many current prompts stop, and replay drops them here with no session.
- **"Safe"** (`safe-compounds-gh-api-method`, `safe-compounds-glab-api`): the 10:17 AM Central `glab api -X POST .../merge_requests` prompt on Dec 1 is the kind of shape this pipeline would carry; with those branches open, triage flags `glab` as covered by an open PR, and once they merge, replay drops it.
- **`sync_learned` and `safe-compounds-learned`**: a different source (AI-judged SAFE commands, never a dialog you answered) but the same target files (`trust.py`, `commands.py`, `tool_rules.json`).
  Two rolling branches can conflict there; each restarts from main after the other merges, as `prepare_branch` already does.
  Denied shapes could later also stop `sync_learned` proposing their program, which this plan leaves out.
- **"safe-compounds: redirect hides the real command"** (`worktree-redirect-hides-command`): changes what the hook judges for a redirection, so it changes traces, not this design.

## Build order

Three PRs, each usable alone:

1. **Capture and a daily count.**
   The `PermissionRequest` hook, outcome resolution, and a `--report` mode printing prompts by shape and outcome.
   No launches; a few days of this shows the real volume before any tokens are spent.
2. **Trace and the shared judgment steps.**
   The hook's refusal reason made readable, the replay and trace, and `explain-approval` reading the trace instead of re-deriving it.
3. **Batch, ledger, launch.**
   The caps, the opt-in config key, the rolling branch, and the session's prompt file.

## Open decision

One rolling draft PR for all proposed rules (recommended), or one draft PR per batch?
