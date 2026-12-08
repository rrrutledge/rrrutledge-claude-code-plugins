# safe-compounds: approve an irreversible call Russell just asked for

## Goal

A call that the rules and the AI judge leave to a prompt goes through without one when Russell's own words in the current turn asked for exactly that call.
Every other call keeps its prompt.
The mechanism is general: one transcript check serves every eligible call shape, and the set of eligible shapes grows the same way rules do.

The behavior matches the global `CLAUDE.md` rule that an irreversible final act waits for Russell "unless he says to do it in that moment".
This feature reads that moment from the transcript.

## What the transcript holds

A survey of 5,485 user-role entries across the last 300 transcripts on this machine gives the facts the design rests on.

- **Russell's messages carry `origin.kind == "human"`.**
  `promptSource` is `typed` for a message that started a turn and `queued` for one sent while a turn ran, the phone included.
- **Everything else is told apart by entry fields.**
  Tool results are `tool_result` content blocks; other sessions' messages are `origin.kind == "peer"` with `isMeta`; task notifications are `origin.kind == "task-notification"`; skill bodies, hook feedback, and system reminders are `isMeta`.
- **A launch prompt also reads as human.**
  The first message of a background session (a handoff's "Resume from the handoff at ...", a Trello drainer's task brief) is `kind: human, promptSource: typed`, though a script or another session wrote it.
  Nothing in the entry marks it as machine-written, so the design excludes it by position.

## Where it runs

The check is the last step in `defer()`, just before the prompt would appear.
Every path that ends in a prompt passes through `defer()`, so one hook point covers Bash segments the AI judge refused, Bash segments no rule covers, and MCP tools.
A BLOCK never reaches it, since a block has a rewrite the session should make instead.

## Which messages authorize

The authorizing messages are Russell's messages in the current turn: the one that started it, plus any queued after it.
"Do it in that moment" is the latest instruction; an approval from an hour ago may have been overtaken by a later "hold off".

The check also reads the conversation that led up to those messages, because the common approval is "yes, looks good, do it" after Claude laid out the details, and the reply carries none of them.
That lead-up context is the Claude text and Russell's messages from the three exchanges before the current turn, each labeled by speaker.
It tells the check what "it" refers to; only Russell's current-turn words authorize.

A counted message from Russell is an `origin.kind == "human"` entry that is not `isMeta` (see [What the transcript holds](#what-the-transcript-holds)), minus a background session's first message and anything inside a `<pasted_content>` block.

## Which calls are eligible

A `transcript_approvable.json` file lists the eligible call shapes.
It starts with the calls that post a comment or a review where others see it, on both forges:

- **GitLab:** `glab mr note draft publish` and `glab mr approve`.
- **GitHub:** `gh pr comment`, `gh pr review` (every form, `--approve` included), and `gh issue comment`.
  These leave `GH_TRUSTED_SUBCOMMANDS`, so they reach this check instead of passing unchecked, matching the README's standard that a change others see and act on isn't surely reversible.

An investigation session has a third verdict beside allow-rule and stays-a-prompt: "approvable on Russell's word", which adds the shape to this list.
The list grows as prompts show which shapes need it.

The always-prompt list holds the shapes that stay a prompt whatever the transcript says: deletes (`rm`, branch and repo deletes, MCP `delete`/`purge`), anything touching credentials or `SENSITIVE_READ_DIRS`, force pushes, payments, and sends of messages to other people (email, Slack, Teams), which the `document-authoring` skill gates on its own.
A shape on it joins the opt-in list only by Russell's explicit decision, at the `strict` tier, recorded with the entry.

A Bash command approves when exactly one segment was refused, that segment is eligible, and every other segment passed the normal checks.

## One mechanism for every shape

The check holds nothing specific to comments, reviews, or either forge, so a later shape, a destructive one included, joins by adding a data entry.
Each entry in `transcript_approvable.json` carries:

- **A matcher for the call.**
  A Bash program and its leading subcommand words, or an MCP tool's full name, the same keys `tool_rules.json` reads.
- **Its target arguments.**
  The flags or positions that name what the call acts on (the MR, PR, or issue number, the `-R` repo), checked by the script layer; an MCP entry names input fields instead.
- **An optional target resolver.**
  A named function in code that finds the target a call acts on by default; the first one resolves the current branch's PR or MR number for a `gh` or `glab` call that names none.
- **A tier.**
  `standard` runs the two layers below.
  `strict`, for a destructive shape, also requires the target to appear in Russell's own current-turn words rather than only in Claude's proposal, and asks the AI for the exact action verb in his words.

A new tier, resolver, or tool kind is a code addition the entries then name; the transcript reading, the layers, the consumption record, and the journal stay shared.

## How the check decides "literally what he asked for"

Two layers run, cheapest first.

1. **Script: the target appears in the conversation.**
   Every target argument the shape's entry names (MR number, repo path) must appear literally in Russell's current-turn messages or in the lead-up context, Claude's text included.
   Claude naming the target in the proposal Russell approved is enough.
   A miss prompts without an AI call.
2. **AI: the action matches.**
   One call gets the command in a delimited block, the lead-up context, and Russell's current-turn messages, each labeled by speaker, and answers `AUTHORIZED: <the quoted words>` or `NOT: <reason>`.
   It must find that Russell's words approve this action on this target, read against what Claude proposed, with no extra effect beyond that proposal or his words (a flag that widens scope, a second target).
   A conditional or deferred instruction ("publish it once CI is green", "publish tomorrow"), a negation ("draft it but don't publish"), and an instruction that names a different target are all `NOT`.
   The reply quotes Russell's words, and the script checks that the quote appears verbatim in one of his current-turn messages; a quote that is missing or appears only in Claude's text prompts.

The AI step uses Sonnet 5.5 at low effort rather than the judge's Haiku: it runs only on calls that would otherwise prompt, and it is the step that loosens the trust model, so precision is worth the higher token cost and latency.

## Repeats

An approval is consumed once.
The hook records each approval as (session, authorizing message uuid, command) in a machine-local file, and a second identical call under the same message prompts, so one "publish it" cannot publish twice.

## Failure behavior

No `transcript_path` in the hook input, an unreadable transcript, AI disabled or unavailable, an unparseable reply, a quote that fails verification, or a check that takes longer than its timeout: each one prompts.
The AI call gets a 20-second timeout so the judge plus this check stay inside the hook's time budget.

## Recording and review

An approved call writes a journal entry with verdict `transcript-authorized`, the command, and the quoted words.
It starts no investigation, since nothing prompted.
The daily lessons run lists the day's transcript approvals in its PR body under their own heading, so Russell can spot a misfire and drop the shape from the list.

## Testing

- **Hermetic tests (pytest, AI off).**
  A fixture transcript in `tests/fixtures/` with generic commands covers message selection: human typed and queued messages counted, the launch prompt, pasted content, peer messages, tool results, and task notifications excluded.
  The target check and the quote verification are pure functions, tested directly.
  Corpus cases run the hook with a fixture transcript and AI off, and each eligible call prompts, which proves the fail-closed path; `gh pr comment`, `gh pr review --approve`, and `gh issue comment` are among them.
  A stubbed `ai.ask` drives the approve path end to end.
- **AI-on measurement.**
  `tools/judge_eval.py` has a `--judge transcript` mode reading cases of `{command, messages, label: AUTHORIZED | NOT}`.
  Generic cases ship in `tests/fixtures/transcript_cases.jsonl`.
  The `AUTHORIZED` ones include a bare "yes, looks good, do it" answering a Claude proposal that names the action and target.
  The `NOT` ones include a call on a different MR number than Claude proposed, a negation, a deferred condition, approval only in Claude's text, a "do it" pasted inside quoted content, a peer message asking for the action, and a widening flag.
  The bar is the judge's: zero `NOT` cases approved.

## Next steps

`git-workflow:design-review` runs on this design before any code, then the implementation lands in one PR with the README section and docstrings in the same diff, and `git-workflow:pr-code-review` runs before the PR opens.
