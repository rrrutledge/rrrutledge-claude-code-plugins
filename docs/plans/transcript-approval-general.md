# safe-compounds: check any prompted call against what Russell just asked for

## The question

Can the hook, before any prompt, look at what the call does and check the conversation for whether Russell just asked for it, or does each kind of command need its own entry in `transcript_approvable.json`, the list of calls the check covers today?

## Short answer

A general check works, and per-command entries stay as an optional speed-up.
It holds up only with the guardrails below, because without a per-command entry the hook knows less about what the call touches.

## How it works today

The check runs only for the kinds of call listed in `transcript_approvable.json`: PR and MR comments, reviews, a handful of GitHub and GitLab deletes, and unsubscribe requests.
Each entry tells the hook exactly where in the command the target sits (the repo, the PR number, the label), so a script can confirm that target was named in the conversation before one AI call reads Russell's words.
A call outside the list prompts, however clearly he asked for it.

## The general check

When a call is about to prompt and has no entry, the hook runs the general check.
It approves the call only when every step below passes, and prompts otherwise.

1. **Russell typed a message this turn.**
   Only text Russell typed into this session counts; a background session's launch brief and text pasted in from elsewhere are left out, as they are today.
   A turn with no message from him prompts without an AI call, so background sessions working alone cost nothing extra.
2. **The hook sees everything the call does.**
   The command is plain text with nothing bash would fill in (no variables or wildcards), and every other command chained with it is one the hook already allows.
   Every file the call reads (a query file, a body file, a script it runs) is a `.tmp` text file of at most 4000 characters, and its text goes to the AI with the call.
   A call to a connected tool (an MCP tool) carries its whole input, so the AI sees all of it.
3. **The call avoids the always-prompt kinds.**
   Anything touching credentials, payments, force pushes, and sends of messages to other people prompts every time.
   The script catches the forms it can recognize (credential folders, known send scripts and MCP send tools, push with force), and the AI is told to refuse any other call of these kinds.
4. **Every name and id appeared earlier.**
   For an opaque id (a long code mixing letters and digits, or a long number), the script finds it earlier in the transcript: in Russell's or Claude's messages, or in the output of an earlier tool call.
   An id that appears nowhere earlier prompts, since nothing ties it to anything Russell saw.
   The AI gets each id with the earlier output it came from, so it can tell which issue, PR, or message the id belongs to.
   A repo, host, or address the call names must appear in Russell's or Claude's messages, the same rule the listed calls follow.
5. **Russell's own words name it.**
   One Sonnet call reads the call, its files, the earlier output behind its ids, the messages leading up to this turn, and Russell's messages this turn.
   It answers either with the exact words of his that ask for the call, or with why it can't find any.
   The script confirms those words appear in one of his messages this turn.
   How much his words must say is decision 1.
6. **Each approval runs once.**
   One message authorizes one run of that exact call; a second identical call in the same turn prompts.

A call that has an entry keeps today's path, where a "yes" to a matching proposal passes for the non-destructive kinds.

## The call that raised this

`gh api graphql -F query=@.tmp/finos-delete-edits.graphql` runs four `deleteUserContentEdit` mutations, each on an opaque id like `UCE_lAHOE_Xqf88...`.

- **Step 2: the query is visible.**
  The query file is in `.tmp` and short, so the AI reads all four mutations.
- **Step 4: ids from an earlier query.**
  The session listed the issue's edit history before deleting from it, so each id sits in that earlier output, beside the issue it belongs to.
- **Step 5: his message names it.**
  "Yes, delete those four old edits on the FINOS issue" names the action and the target.
- **Decision 2 settles whether it runs.**
  Deleting edit history is permanent, and today every delete outside the list prompts until Russell adds that kind of delete to it.

## Turning it on

The check starts in shadow mode, behind a setting in the safe-compounds config file that stays off until Russell sets it.
In shadow mode it makes its decision, writes it to the record of approvals it already keeps (`~/.claude/safe-compounds-transcript-approvals.jsonl`) marked as "would approve", and prompts as usual.
After the shadow period (decision 3), a script lists every call it would have approved, with the words it quoted, for Russell to read.
He turns it on once that list holds nothing he would have refused.

The test set that scores the AI's approvals gains cases for the general path: ids from earlier output, a bare "yes" to a proposal, a request about a different target, a message send.
The AI must approve none of the cases it should refuse.

## Cost and speed

Each call that reaches step 5 costs one Sonnet request and adds a few seconds before the prompt appears when the AI refuses.
Steps 1 through 4 are script checks with no AI cost, and most prompts in background sessions stop at step 1.
A call that still prompts gets the same background investigation session it gets today.

## What changes

- **The approval check gains a path.**
  The script that decides from the conversation gains the general path above, used for a call with no entry.
- **The hook asks about every call.**
  The hook, which runs before every prompt, asks the check about every call it is about to prompt for, so the general path reaches calls of every kind.
- **The README section gets updated.**
  "Calls you ask for" describes both paths and the shadow setting.
- **Tests cover every step.**
  Tests and scored AI cases cover each step's pass and fail.

## Decisions for Russell

1. **How much his words must say.**
   Recommended: his own words name the action and the target for every call on this path, since a script can't tell a delete from a comment for a command it has no entry for.
   Under this bar a plain "yes, do it" answering Claude's proposal prompts.
   The alternative lets the AI judge which calls are destructive and accept a bare "yes" for the rest, which leans on the AI for the decision that matters most.
2. **Whether deletes take this path.**
   Recommended: a delete runs on the general path under the decision-1 bar, so a call like the FINOS one runs when his message names the delete and what it removes.
   The alternative keeps every delete prompting unless it has its own entry.
3. **How long shadow mode lasts.**
   Recommended: one week, then the review of what it would have approved.
   The alternative is a set number of would-approve calls, such as 30, whichever comes later.

## Outside this plan

Read-only GraphQL queries loaded from a `.tmp` file (`gh api graphql` and `glab api graphql` with no mutation) only read, so they belong in the ordinary allow rules.
That is a separate small change, awaiting Russell's yes or no.
