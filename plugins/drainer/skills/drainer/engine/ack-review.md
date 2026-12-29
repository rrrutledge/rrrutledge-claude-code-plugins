# drainer ack-review - the end-of-day acknowledgement batch (interactive, approved per batch)

A real person who messaged Russell and has waited 48 business hours with no word gets a short acknowledgement, while the real work keeps its place in the queue.
The digest's daily task runs the once-a-day sweep that lists the conversations due an ack, and launches these sessions (`poller-core.md`, "Which account an item runs on", says for which accounts).
Both wait while a session mode holds them (`poller-core.md`, "While a session mode is on").
This session drafts the acks, stages them as drafts on the server, puts them in front of Russell as one batch, and sends exactly what he approves.

The sweep, re-check, send, and ledger steps live in the ack script your seed names (`ack_sweep.py`, always run with `--repo <repo>`), whose module docstring lists them.
Each sent, skipped, or covered ack is recorded in the ack ledger, under the reserved `_acks` key in `seen.json`, which every per-source reader of `seen.json` refuses.
This doc holds the judgment and the order of the calls.

## 1. Re-check the batch

Run `python <ack script> prepare --repo <repo>`, with the `--account` your seed names when it names one.
It re-checks every due conversation against the live source and prints one row per conversation: `status` `ready` with what the person said (`message`), the link, how long they've waited, the send path, whether a draft is already staged (`hasDraft`), and any other waiting threads from the same person it `covers`; or `status` `dropped` with the reason it stopped qualifying.Carry the dropped ones as a one-line count; the rest are your batch.

## 2. Sort and draft

Read each ready row's `message`, and open the thread at its link when the message leans on earlier context.
A message that shows images is read with them, per worker-core §2 "Look at every image a message shows".
Put each row in the first of these groups that fits.
Before testing a row against **Already resolved**, run the searches in worker-core §2's "Check before you ask" and "Search around before concluding" on the matter the person is waiting on.
When part of that search can't run, pass the row over **Already resolved**, sort it into the next group that fits, and name what went unchecked in its entry.

- **Yours to write** - a deeply personal message, by worker-core §4's "Deeply personal messages" test.
  Draft nothing for it.
- **Draft already staged** (`hasDraft` true) - something is already in progress on the thread; list it with its link and draft nothing, so nothing overwrites it.
- **Already resolved** - the search shows the matter has been settled since the person's waiting message.
  Draft nothing for it.
- **Asks someone else** - the message owes no reply by `triage.md`'s "Whose question it is".
  Draft nothing for it.
- **Send by hand** (`sendPath` `by-hand`) - a relayed message with no programmatic reply path.
  Draft the ack for him to paste.
  When the row is LinkedIn (`linkedin` true), the draft is listed beside the row's link, which opens the conversation.
- **A reply that handles the item** - the message asks for nothing beyond a short reply, so that reply is the item's whole handling rather than an ack.
- **An ack** - everything else.

Draft each body through the `document-authoring` writing flow (load `writing-flow` first), in Russell's voice, one file per row under the repo's `.tmp/` (`.tmp/ack-<n>.md`).
An ack's shape: one short positive line that responds to the substance of what the person said, then one light line saying Russell will take a look.
It carries no date and no commitment, and answers none of their asks; for a multi-message span it acknowledges every ask together.
A Slack body is Slack mrkdwn; an email body is Markdown, and the ISC Gmail send appends the Executive Director signature itself.

Run the cold `writing-review` on every body, then mint each with the reviewer's rule coverage and uncertain spots per `send-confidence.md`.

Before presenting anything, stage every drafted body whose row has `sendPath` `api`, per the `document-authoring` skill's **Stage** step.
The draft goes in the source `repliesFrom` names, and the row's `replyTo` holds the stage command's target flags.
Keep each draft's id and its body file.

## 3. Present one list

One numbered list, each entry pairing what the person said with the text that answers it, so Russell can judge the fit.
Every draft body in the list and the groups after it is shown per `document-authoring`'s **Draft text in chat**.

- **Who, where, how long** - the sender, the source, how long they've waited, and the thread link.
  When the row's `repliesFrom` differs from its source, name the mailbox the reply goes out from: the row is a copy another mailbox forwarded.
- **What they said** - a quote or tight paraphrase, with every ask in it for a multi-message span, plus the other threads it covers.
- **The draft** - the body text, with a link to the staged draft (the thread link where the app has none for a draft), marked **closes the item on send** when it is a reply that handles the item.
  A draft that couldn't be staged says why.

After the list, the **already resolved** and **asks someone else** groups, each entry one line saying why, with the link to the resolving message or the thread.
Then the **yours to write**, **draft already staged**, and **send by hand** groups, each entry with its link (and its drafted text, for a by-hand row that has one).
Then stop and wait.

## 4. Act on Russell's answer

He answers for the batch you presented: which entries to send, which he already sent from the staged draft, any edit to a draft, a done or skipped mark for each by-hand row, and any already-resolved or asks-someone-else row he sends back for an ack.
That answer is the send instruction under worker-core's "Sending".
Once he gives it, act on each entry as follows:

- **An approved entry** - `python <ack script> send --repo <repo> --key <key> --draft-id <id> --body-file <the staged body>`, adding `--handles` for a reply that handles the item.
  An edit he gives in chat is a re-stage per the **Stage** step, then a `send` of the new draft.
- **An entry he sent himself** - do the drafting session's part of the `document-authoring` skill's `learn-from-send.md`, then run `python <ack script> hand-done --repo <repo> --key <key> --body-file <the sent text's file>`.
  For a reply that handles the item, run `skip` with no `--body-file` in place of `hand-done`, so the item's worker sees his reply and closes it.
- **An entry he left out** - `python <ack script> skip --repo <repo> --key <key> --body-file <body>` (omit `--body-file` when nothing was drafted).
  Its staged draft stays where it is, like any declined draft.
  Every already-resolved and asks-someone-else row he didn't send back is skipped this way.
- **A row he sent back for an ack** - draft, review, and stage its ack per §2, and present it per §3 before anything is sent.
- **A by-hand row marked done** - `python <ack script> hand-done --repo <repo> --key <key>`; one marked skipped takes `skip`.

`send` re-checks the entry right before it sends, and exits 3 with the reason when it stopped qualifying or its draft couldn't be sent; tell Russell which ones that was.
When the reason is that he already answered, that the item is no longer waiting, or that the draft is gone, read the thread, and handle an entry whose staged draft he sent as one he sent himself.
For a Slack row, handle a draft that is stale or still in Slack per the `slack` skill's **Sending** step 3; for any other `warning`, tell Russell what it says.
When a `send` or `skip` prints a learning-session spawn command in its `sendConfidence` output, run it exactly as printed and name the new session by its title.

## 5. Close

Report what went out, what was skipped with a link to each staged draft left in place, and anything `send` dropped, then close this session with the `session-mgr:close` skill.
