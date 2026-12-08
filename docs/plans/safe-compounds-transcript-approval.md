# safe-compounds: approve an irreversible call Russell just asked for

## Goal

A call that the rules and the AI judge leave to a prompt goes through without one when Russell's own words in the session asked for exactly that call.
Every other call keeps its prompt.
The mechanism is general: one transcript check serves every eligible call shape, and the set of eligible shapes grows the same way rules do today.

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
  Nothing in the entry marks it as machine-written, so the design has to exclude it by position.

## The decisions

Decision 1 gives options and a recommendation, 2 and 3 record Russell's choices, and 4-8 state the proposed design.

### 1. Where it sits in the decision order

- **A. Last step in `defer()` (recommended).**
  It runs just before the prompt would appear.
  Every path that ends in a prompt already passes through `defer()`, so one hook point covers Bash segments the AI judge refused, Bash segments no rule covers, and MCP tools.
  A BLOCK never reaches it, since a block has a rewrite the session should make instead.
- **B. Inside each refusing path.**
  The command judge and the MCP classifier each call the check themselves.
  Finer control, but every new refusing path needs its own call, and one gets missed.

### 2. Which of Russell's messages count (decided: the current turn)

The authorizing messages are the one that started the current turn, plus any queued after it.
"Do it in that moment" is the latest instruction; an approval from an hour ago may have been overtaken by a later "hold off".

The check also reads the conversation that led up to those messages, because the common approval is "yes, looks good, do it" after Claude laid out the details, and the reply carries none of them.
That context is the Claude text and Russell's messages from the three exchanges before the current turn, each labeled by speaker.
It tells the check what "it" refers to; only Russell's current-turn words can authorize.

A counted message is an `origin.kind == "human"` entry that is not `isMeta` (see [What the transcript holds](#what-the-transcript-holds)), minus a background session's first message and anything inside a `<pasted_content>` block.

### 3. Which calls are eligible (decided: an opt-in list)

A `transcript_approvable.json` file lists the eligible call shapes, starting with `glab mr note draft publish` and `glab mr approve`.
Each entry names the argument that identifies the target (the MR or PR number, `-R` repo), so a script can check it before any AI call.
An investigation session gains a third verdict beside allow-rule and stays-a-prompt: "approvable on Russell's word", which adds the shape to this list.
The list grows as prompts show which shapes need it.

The always-prompt list stays a prompt regardless of the transcript and never enters the opt-in list: deletes (`rm`, branch and repo deletes, MCP `delete`/`purge`), anything touching credentials or `SENSITIVE_READ_DIRS`, force pushes, payments, and sends of messages to other people (email, Slack, Teams), which the `document-authoring` skill gates on its own.
A Bash command approves when exactly one segment was refused, that segment is eligible, and every other segment passed the normal checks.

### 4. How the check decides "literally what he asked for"

Two layers, cheapest first.

1. **Script: the target appears in the conversation.**
   Every target argument the shape's entry names (MR number, repo path) must appear literally in Russell's current-turn messages or in the lead-up context from decision 2, Claude's text included.
   Russell need not repeat it; Claude naming the target in the proposal he approved is enough.
   A miss prompts without an AI call.
2. **AI: the action matches.**
   One call gets the command in a delimited block, the lead-up context, and Russell's current-turn messages, each labeled by speaker, and answers `AUTHORIZED: <the quoted words>` or `NOT: <reason>`.
   It must find that Russell's words approve this action on this target, read against what Claude proposed, with no extra effect beyond that proposal or his words (a flag that widens scope, a second target).
   A conditional or deferred instruction ("publish it once CI is green", "publish tomorrow"), a negation ("draft it but don't publish"), and an instruction that names a different target are all `NOT`.
   The reply must quote Russell's words, and the script checks that the quote appears verbatim in a counted message from him; a quote that is missing or appears only in Claude's text prompts.

The model is Sonnet 5.5 at low effort (recommended) rather than the judge's Haiku: it runs only on calls that would otherwise prompt, and it is the step that loosens the trust model, so precision is worth the higher token cost and latency.

### 5. Repeats

An approval is consumed once.
The hook records each approval as (session, authorizing message uuid, command) in a machine-local file, and a second identical call under the same message prompts, so one "publish it" cannot publish twice.

### 6. Failure behavior

No `transcript_path` in the hook input, an unreadable transcript, AI disabled or unavailable, an unparseable reply, a quote that fails verification, or a check that takes longer than its timeout: each one prompts, as today.
The AI call gets a 20-second timeout so the judge plus this check stay inside the hook's time budget.

### 7. Recording and review

An approved call writes a journal entry with verdict `transcript-authorized`, the command, and the quoted words.
It starts no investigation, since nothing prompted.
The daily lessons run lists the day's transcript approvals in its PR body under their own heading, so Russell can spot a misfire and drop the shape from the list.

### 8. Testing

- **Hermetic tests (pytest, AI off).**
  A fixture transcript in `tests/fixtures/` with generic commands covers message selection: human typed and queued messages counted, the launch prompt, pasted content, peer messages, tool results, and task notifications excluded.
  The target check and the quote verification are pure functions, tested directly.
  Corpus cases run the hook with a fixture transcript and AI off, and each eligible call still prompts, which proves the fail-closed path.
  A stubbed `ai.ask` drives the approve path end to end.
- **AI-on measurement.**
  `tools/judge_eval.py` gains a `--judge transcript` mode reading cases of `{command, messages, label: AUTHORIZED | NOT}`.
  Generic cases ship in `tests/fixtures/transcript_cases.jsonl`.
  The `AUTHORIZED` ones include a bare "yes, looks good, do it" answering a Claude proposal that names the action and target.
  The `NOT` ones include a call on a different MR number than Claude proposed, a negation, a deferred condition, approval only in Claude's text, a "do it" pasted inside quoted content, a peer message asking for the action, and a widening flag.
  The bar is the judge's: zero `NOT` cases approved.

## Open questions for Russell

The open recommendations are 1A, the three-exchange lead-up context in decision 2, Sonnet for the AI step, and the always-prompt list as written; they stand as recommended unless you say otherwise.

## After approval

`git-workflow:design-review` runs on the settled design before any code, then the implementation lands in one PR with the README section and docstrings in the same diff, and `git-workflow:pr-code-review` runs before the PR opens.
