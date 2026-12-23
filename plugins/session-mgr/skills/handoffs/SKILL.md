---
name: handoffs
description: "Use before writing or launching a handoff, resetting a session, or choosing a reset lever."
---

# Handoffs and the session-reset cost lens

## The cost lens: four levers for resetting a session

Per-turn cost tracks the current context size, because the whole context is re-read every turn and that cache-read dominates the bill.
Context only grows within a session and only falls on a reset, so "I already have the context loaded" names the very thing that makes continuing expensive - a tax re-paid each turn, not a saving carried forward.
Weigh a reset on cost, not just capability: the question under every reset is how much of this session's loaded context the next chunk of work actually needs.

Four levers, by how completely each drops the loaded context:
- **Subagent** - runs a heavy one-off read or investigation in an isolated context and returns only the distilled result, so the main cache never bloats.
  Pre-emptive: it stops the prefix from ever growing.
  It costs the subagent's detailed reasoning, so phrase the delegation narrowly.
- **Handoff / fresh session** - throws everything away except the seed you write, so the new session starts near zero.
  Best when the next work is a different task or a fresh phase that a short seed captures.
  You author the seed by hand, so anything left out is gone.
- **`/compact`** - summarizes the conversation in place and continues the same session with a smaller prefix.
  Best when the same task continues but the context is bloated with dead references or failed tries.
  The summary is lossy and one-way; steer it with `/compact <instructions>`.
- **`/clear`** - wipes the session with no summary carried forward.
  Rarely the best tool, since a fresh session is cleaner and keeps a seed.

Reach for one of these at a phase boundary - a deliverable shipping, a phase changing, or a long idle wait coming up - rather than carrying a bloated context onward, since those are the moments a reset pays for itself.
Russell's session-lifecycle hook (`~/OneDrive/Claude/scripts/session-lifecycle.py`, wired in his `settings.json`) makes the check automatic, at the moment input arrives, since an incoming message that takes the work in a new direction is the natural break.
Once a session's context reaches 200K tokens, every turn opens with a one-line call on the incoming message: a new line of work, or a new step along the same one, hands off with the message in the brief, and a refinement that still needs the loaded detail carries on.
Past 400K the call is made: hand off this turn, after handling any result the session was waiting on; when a short brief can't carry the remaining work, ask Russell to type `/compact <what to keep>` instead.

Two rules make the choice concrete:
1. **Is the state the next work needs cleanly expressible in a short seed?** If yes, hand off - the reset is total and the seed is cheap.
   If it is a big fuzzy working state on the same task, compact instead, since a summary preserves that where a seed would lose fidelity.
2. **Can the heavy read be foreseen before it pollutes the prefix?** If yes, delegate it to a subagent so it never enters the main context.
   A subagent's result stays available as normal context where a compact summary is unrecoverable, so prefer the subagent for foreseeable one-off work.

**A chained session inherits this same discipline.** A handoff starts fresh but grows just as large if it runs unbounded, so the new session compacts at its own phase boundaries and re-hands-off when it crosses into a different task.

## Blocked on another in-flight session -> spawn the blocker now, resume when it's done

When a session's remaining work is blocked on a **specific other session finishing**, don't sit open waiting.
The test, and when it fires, is `resume-on-completion.md`'s "When this pattern applies" (linked below).
Launch a session to do the blocking work right now with `--resume-me`, so the launcher writes this session's resume command into its brief; when that work is genuinely done (Russell has confirmed/submitted/merged it), that session runs the resume command and the blocked session comes back with full history to finish the rest.
The session doing the blocking work is usually one this session spawns for it; it can also be one already running that work, per the variants in `resume-on-completion.md`.
An idle session clutters Russell's session list and, for a drainer worker, holds one of the limited drain slots for nothing - which is exactly what this avoids.
Full pattern, both delivery cases, and the safety reasoning: `${CLAUDE_PLUGIN_ROOT}/skills/resume-sessions/resume-on-completion.md`.
Splitting one job across several worker sessions that report back to a coordinator is the `session-mgr:coordinate-workers` skill.
This is only for an identifiable session to resume against.
When the blocker is a third party, park the rest on a tracker card and close, per `${CLAUDE_PLUGIN_ROOT}/skills/resume-sessions/third-party-wait.md`.

## Choosing the model when creating or launching a handoff

Select the model based on the residual work the handoff leaves, not the raw task.
Name it by family alias (`opus`, `sonnet`): Claude Code resolves the alias to the newest model in that family, so every launch moves up with a new release on its own.

**Opus** (`opus`) - use when the next session will implement across multiple files or touch unfamiliar areas, debug or investigate with unclear scope, make architecture or design decisions, or hold significant cross-file context simultaneously.
Already reports a 1M context window on its own - no `[1m]` suffix needed.

**Sonnet** (`sonnet`) - use when the next session will execute a single well-specified, bounded change, perform a mechanical task with a clear narrow plan already in place, or make a small isolated fix with no exploration required.

A well-scaffolded handoff - root cause already found, exact files/lines listed, caveats and persistence/edge-case traps pre-flagged - collapses an Opus-looking task down to Sonnet tier, because the open-ended investigation is already done on paper.
So when the handoff itself resolves the uncertainty, default to Sonnet even if the underlying change touches an unfamiliar repo.
Reserve Opus for handoffs that still leave genuine investigation, design choices, or cross-file scope open.
Plug the chosen alias into the launcher command below, and include a `model:` line in the handoff document's YAML frontmatter so the choice is visible to anyone opening the doc manually.

**This same judgment applies mid-session as well as at launch, in every session.**
A session that starts on Opus for open-ended design or investigation often crosses into bounded, well-specified mechanical work once the plan is set: implementing an already-reviewed design, iterating on already-specified feedback, applying already-found fixes.
A running session can't hot-swap its own model, so when you notice that boundary, treat it as its own phase-boundary handoff: write a fresh handoff doc capturing the now-resolved plan and any open questions, launch a Sonnet continuation via the launcher below, and close this session with the `session-mgr:close` skill.
Act on this boundary as soon as you notice it: the session-lifecycle hook's check measures context size, so spotting a plan-to-execution boundary in a session still below its threshold is yours to do.

## Auto-launch rule

**Whenever a handoff is ready to resume - one Russell just wrote, or one he points you at - launch it automatically; do NOT ask** (skip only if he's said not to start it yet).
It launches as a background session whose cwd is the relevant repo, pre-loaded with a pointer at the handoff doc.

## Handoff launcher (background session)

Every handoff launches as a headless background session through this plugin's `ensure-session.py`.
The session runs with Remote Control on, so Russell reaches it from the Claude app on his phone, from claude.ai/code, or from any terminal here with `claude attach <short id>`.
**Handoff documents live in `.tmp/`** - never commit them or open a PR for them.
They are temporary session seeds.
Write them to `<REPO_DIR>/.tmp/` and reference them by that path.

**Two steps - the brief lives in its own file, and the launcher writes the one-line seed.**
1. Write the full brief as its own handoff doc at `<REPO_DIR>/.tmp/handoff-<slug>.md`, with the chosen `model:` in its frontmatter.
   It may contain anything (quotes, paths, semicolons, code), because the new session opens it with the Read tool and only its path ever reaches the command line.
   When the brief scopes part of the work by a rule, such as which steps move into a script, state the rule's test rather than a list of the parts it covers.
   The new session treats a list as the boundary and leaves every unlisted part where it found it, while the test reaches parts the brief's author never thought to name.
   Quote Russell's request verbatim, and label any requirement you add beyond his words "Inference:", open for the new session to drop.
   The new session treats every stated requirement as binding, so an unlabeled inference grows the build past what Russell asked for.
   Name the outcome Russell wants and leave the implementation open, since the new session builds the design the brief shows it.
   A brief for building something tells the new session to do the live trial in the `git-workflow` skill's **Try it before Russell reviews it** itself.
2. Run via the Bash tool:
```bash
python "${CLAUDE_PLUGIN_ROOT}/skills/resume-sessions/scripts/ensure-session.py" --title "<SHORT TITLE>" --cwd "<REPO_DIR>" --brief "<REPO_DIR>/.tmp/handoff-<slug>.md" --model opus
```
`--title` names the session in `claude agents`, the `/resume` picker, and the Claude app's session list.
Closing this session deletes its worktree, and the launcher saves only the brief.
For any other worktree file the new session needs, commit and push it, copy it to the main checkout's `.tmp/` and name that path in the brief, or write its content into the brief.
The launcher prints the new session's short id and full guid.
Those ids are for commands; when you tell Russell about the session, name it by its `--title`, since the title is all he sees in the Claude UI.
A drainer worker that already resolves the drainer plugin can call the drainer's `spawn-handoff.py` with the same flags instead; it forwards to the same launcher.

A background session inherits the environment of Russell's `claude daemon`, not the launching shell's, so a value a session needs goes in the User environment in the registry (`HKCU\Environment`), which the launcher reads.
The daemon starts on demand and copies the env of whichever `claude --bg` call started it, often a background session holding the previous daemon's values, so the launcher re-reads the User variables from the registry for that call.
A daemon already running keeps its old copy of a changed value until it restarts (`claude daemon stop --any --keep-workers`; the next launch starts a fresh one).

Choose the follow-up pattern in [launch-patterns.md](launch-patterns.md) before launching, because it is a launch flag: no flag hands off and closes this session (the default), `--keep-open` is a side quest this session carries on past, and `--resume-me` closes paused.
