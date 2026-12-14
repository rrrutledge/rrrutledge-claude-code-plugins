# safe-compounds: check any prompted call against what Russell just asked for

## The question

Can the hook, before any prompt, look at what the call does and check the conversation for whether Russell just asked for it, or does each kind of command need its own entry?

## Short answer

A general check works, and command-by-command entries stay as an optional speed-up.
It holds up only with a few guardrails, because without a per-command entry the hook knows less about what the call touches.
The guardrails below are what make it safe to run on any call.

## How it works today

The check runs only for the kinds of call listed in `transcript_approvable.json`: PR and MR comments, reviews, a handful of GitHub and GitLab deletes, and unsubscribe requests.
Each entry tells the hook exactly where in the command the target sits (the repo, the PR number, the label), so a script can confirm that target was named in the conversation before one AI call reads Russell's words.
A call outside the list prompts, however clearly he asked for it.

## The general check

When a call is about to prompt and has no entry, the hook runs the general check.
It approves the call only when every step below passes, and prompts otherwise.

1. **Russell spoke this turn.**
   The current turn holds a message he typed himself, read the same way as today (his own words, outside a launch brief or pasted text).
   A turn with no message from him prompts without an AI call, so background sessions working alone cost nothing extra.
2. **The hook can see everything the call does.**
   The command is plain text with nothing bash would fill in (no variables or wildcards), and it is the only part of the command line that would prompt.
   Every file the call reads (a query file, a body file, a script it runs) is a `.tmp` text file of at most 4000 characters, and its text goes to the AI with the call.
   An MCP call's input is already all visible.
3. **The call is outside the held-back classes.**
   Anything touching credentials, payments, force pushes, and sends of messages to other people prompts every time.
   The script catches the forms it can recognize (credential folders, known send scripts and MCP send tools, push with force), and the AI is told to refuse the rest.
4. **Every name and id the call uses was seen earlier in the session.**
   For an opaque id (a long code mixing letters and digits, or a long number), the script finds it earlier in the transcript: in Russell's or Claude's text, or in the output of an earlier tool call.
   An id that appears nowhere earlier prompts, since nothing ties it to anything Russell saw.
   The AI gets each id with the earlier output it came from, so it can tell which issue, PR, or message the id belongs to.
   A repo, host, or address the call names must appear in the conversation itself, as today.
5. **Russell's own words name the action and what it acts on.**
   One Sonnet call reads the call, its files, the earlier output behind its ids, the lead-up, and Russell's current-turn messages, and answers either with the exact words of his that ask for it, or with why it can't find any.
   The script confirms those words appear in one of his messages this turn.
   His own words carry the action and the target, so a plain "yes, do it" answering Claude's proposal prompts on this path (decision 1).
6. **Once per turn.**
   One message authorizes one run of that exact call; a second identical call in the same turn prompts.

A call that has an entry keeps today's path, where a "yes" to a matching proposal passes for the non-destructive kinds.

## The call that raised this

`gh api graphql -F query=@.tmp/finos-delete-edits.graphql` runs four `deleteUserContentEdit` mutations, each on an opaque id like `UCE_lAHOE_Xqf88...`.

- **Step 2 passes.**
  The query file is in `.tmp` and short, so the AI reads all four mutations.
- **Step 4 passes when the ids came from an earlier query.**
  The session listed the issue's edit history before deleting from it, so each id sits in that earlier output, beside the issue it belongs to.
- **Step 5 passes when Russell's message names it.**
  "Yes, delete those four old edits on the FINOS issue" names the action and the target; "yes" alone prompts.
- **Decision 2 settles whether it runs at all.**
  Deleting edit history is permanent, and the hook's current rule keeps every delete behind a prompt until Russell opts that kind in.

## Turning it on

The check ships in shadow mode, behind a setting in the safe-compounds config file, off until he sets it.
In shadow mode it makes its decision, records it beside the call, and prompts as usual.
After a week, a script lists every call it would have approved, with the words it quoted, for Russell to read.
He turns it on with that setting once that list holds nothing he would have refused.

`tools/judge_eval.py --judge transcript` also gains labeled general cases (ids from earlier output, a proposal answered with a bare "yes", a request to a different target, a held-back send), and the count of calls it approves that should have prompted stays at 0.

## Cost and speed

Each call that reaches step 5 costs one Sonnet request and adds a few seconds before the prompt appears when the AI finds no request.
Steps 1 through 4 are script checks and add no AI cost, so most prompts in background sessions skip the AI call at step 1.
A call that still prompts gets the same investigation it gets today.

## What changes

- **The approval check** gains the general path above, used for a call with no entry.
- **The hook** asks the check about every call it is about to prompt for, so the general path reaches calls of every kind.
- **The README's "Calls you ask for"** describes both paths and the config key.
- **Tests and eval cases** cover each step's pass and fail.

## Decisions for Russell

1. **The bar on the general path.**
   Recommended: his own words must name the action and the target for every call on this path, since a script can't tell a delete from a comment for a command it has no entry for.
   The alternative lets the AI judge which calls are destructive and accept a bare "yes" for the rest, which leans on the AI for the decision that matters most.
2. **Deletes on the general path.**
   Recommended: a delete runs on the general path under the step-5 bar, so a call like the FINOS one runs when his message names the delete and what it removes.
   The alternative keeps every delete prompting unless it has its own entry.
3. **Shadow week.**
   Recommended: one week in shadow mode, then the review of what it would have approved.

## Outside this plan

Read-only GraphQL queries loaded from a `.tmp` file (`gh api graphql` and `glab api graphql` with no mutation) only read, so they belong in the ordinary allow rules.
That is a separate small change, awaiting Russell's yes or no.
