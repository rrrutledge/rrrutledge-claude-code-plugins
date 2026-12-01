# safe-compounds: fewer prompts, and a PR for every prompt that's left

## Recommendation

Three changes, one goal: you stop approving safe calls by hand, and you stop running `/safe-compounds:explain-approval` yourself.

1. **The hook's AI judge decides by the same standard `explain-approval` uses**, the README's Philosophy.
   This is the "safe-compounds: improve the AI fallback" plan, `plan/safe-compounds-ai-judge`, and that session owns it.
2. **When the hook still hands a call to you, it starts the diagnosis itself**, at that moment, from the code already running.
   A Sonnet session opens a draft PR with the rule that would have allowed it, or records why it stays a prompt.
3. **Every call the AI judge decided goes into the end-of-day digest**, with one rules PR answering "could code have caught this without the AI?"

## Why the hook says unsafe when `explain-approval` says safe

The two use different standards.

- **`explain-approval`** judges against the README's Philosophy: a call is fine when it is read-only, or when its effect is surely reversible, and opening a PR or a draft merge request is named as reversible.
- **The hook's judge** (`judge_command` in `commands.py`) calls a command dangerous when it "publishes, deploys, or sends data to a remote service", when the program is unfamiliar, and when it is unsure.
  By that standard, every write to a remote API is dangerous, including the reversible ones.

The AI-judge plan measured the gap on a month of your real commands: today's judge refuses 74 of 459 commands the Philosophy calls safe.
With the Philosophy written into its prompt, on Haiku at medium effort, it refuses 4, and still approves none of 96 dangerous ones.
The `glab api -X POST .../merge_requests` prompt at 10:17 AM Central on Dec 1 is one of the 74.

That change is the biggest cut in prompts, so it ships first; parts 2 and 3 below handle what it leaves.

## Part 2: a diagnosis started at the defer

### The trigger is the hook itself

The hook already runs on every call and already knows the moment it gives up: every path that ends in `defer()`.
At that point it has the whole call, the session id, and why it deferred, so no second hook is needed.

On a defer, the hook:

1. Appends the call to a local queue (`~/.claude/safe-compounds-prompts.jsonl`) with the reason it deferred: which segment, which check refused it, and the AI verdict and reason when the judge ran.
2. Starts the launcher as a detached process and exits at once, so the prompt appears as fast as it does now.

The defer stays a defer whatever happens: the new code is wrapped so any failure is logged and the call still goes to you, never allowed or blocked by this path.
Under the test suite the launch is switched off (pytest sets an environment variable), since the tests run the hook thousands of times.

Two things the hook can't know at that moment, both accepted:

- **Whether you approve or deny.** The session starts while the dialog is still open.
  A PR for a call you denied is a draft you close.
- **Whether a `settings.json` allow rule approves it after the hook defers.** Those calls never prompt you but still get a diagnosis.
  The launcher skips a call matching one of your allow rules, which it reads from settings.

### The launcher (script, no tokens)

For each queued call it:

1. **Keys the call by shape**: tool name, program, and first subcommand for Bash (`glab api -X POST`); tool name for MCP and other tools; tool and folder class for Write and Edit.
2. **Skips the shape** when it is already in flight, already diagnosed (the ledger below), or named in an open safe-compounds PR, so a burst of the same command starts one session.
3. **Launches** through session-mgr's `spawn-session.py --model sonnet --prompt-file <brief>`, the brief holding the call, its defer reason, and any example calls of the same shape.
   It launches at once while fewer than 2 diagnosis sessions run and fewer than 12 ran today; a shape over a cap waits for the next defer or the daily run.

The launch runs only with `"auto_explain": true` in `safe-compounds-config.json`, because the repo is public and other people install safe-compounds without session-mgr.

### The session (judgment)

It runs `explain-approval`'s judgment, with the tracing already done by the hook:

1. **Judges** the call against the Philosophy, apart from what the hook decided.
2. **Safe and provable**: writes the rule from the README's "Adding a safe command" table with a corpus case, runs the tests, and opens a draft PR through `git-workflow`, one PR per shape, the way you do now by hand.
   The PR shows generic example commands, since the queue holds private paths.
3. **Not safe, or a timing artifact**: no PR; it says why.
4. **Records the verdict** in the ledger (`~/.claude/safe-compounds-explained.jsonl`): shape, verdict, reason, PR link.
   The ledger keeps a shape from being diagnosed twice and feeds the digest.

## Part 3: the AI judge's calls in the end-of-day digest

Every call the AI judge decided is one you never saw, and each is a sign a code rule is missing: a rule is free and certain, while a judge call costs a second and can be wrong.

The pieces already exist:

- The hook writes each AI verdict to `~/.claude/safe-compounds-journal.jsonl`; the AI-judge plan adds the judge's reason to each entry.
- `tools/sync_learned.py` turns the journal into rule proposals in one rolling PR, `safe-compounds-learned` (open now as #1644).

The change is when it runs and where you see it:

1. `sync_learned` runs once a day from the drainer's digest launcher (`run-digest.py`), not at every session end.
2. The digest gets a fixed section, built by code the way "Sent without you" is: calls the judge approved and refused today, grouped by program, each with its reason, and the rules PR link.
3. The section also lists today's Part 2 ledger entries: PRs opened, and shapes that stay a prompt with why.

You review one PR of learned rules a day, and read in one place what the judge decided for you.

## Every step, classified

| Step | Script or session |
|---|---|
| Write the call and its defer reason to the queue | Script (hook) |
| Start the launcher | Script (hook) |
| Shape key, in-flight and ledger and open-PR skip, settings allow-rule skip | Script (launcher) |
| Caps and launch | Script (launcher) |
| Judge against the Philosophy | Session |
| Choose the rule, or say why it stays a prompt | Session |
| Write the rule and its corpus case | Session |
| Run the tests and act on the result | Session |
| Open the draft PR | Session, through `git-workflow` |
| Record the verdict in the ledger | Script the session calls |
| Propose rules from the day's journal | Script (`sync_learned`, one AI call per batch) |
| Build the digest section | Script (digest launcher) |

## Where this meets the other safe-compounds work

- **"safe-compounds: improve the AI fallback"** owns part 1.
  It is a plan with no build branch yet; I've sent it this plan and asked whether it's approved and who builds it.
  The only shared piece is the judge's reason: it adds a `reason` field to each journal entry, and parts 2 and 3 read it there.
- **"Safe"** (`glab api` and `gh api` branches): with those PRs open, the launcher skips `glab api` and `gh api` shapes, and once they merge those calls stop deferring.
- **`safe-compounds-learned` (#1644)**: part 3 changes only when it runs, and the PRs from part 2 edit the same files (`trust.py`, `commands.py`, `tool_rules.json`), so one may need a rebase after another merges.
- **"safe-compounds: redirect hides the real command"**: changes what the hook judges for a redirection; no overlap.

## Cost

- **Hook**: a file append and a detached process start, on defers only.
- **Launcher and digest section**: no tokens.
- **Diagnosis**: one Sonnet session per new shape, roughly 100K to 200K tokens each, mostly cached reads, at most 12 a day.
  The shape skip and the ledger mean the count falls as rules land; part 1 cuts the stream before any of this runs.
- **`sync_learned`**: one AI call a day instead of one per session end.

## Build order

1. Part 1, by the AI-judge session.
2. Part 2: the defer record and launch in the hook, the launcher, the ledger, and the session's prompt file.
3. Part 3: `sync_learned` moved into the digest run, and the digest section.

## Open decision

Caps of 2 running and 12 a day: right, or do you want them looser so every new shape gets its PR the same hour?
