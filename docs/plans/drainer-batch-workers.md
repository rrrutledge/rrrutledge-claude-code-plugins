# Plan: one drainer worker per outreach batch

## The problem

On Nov 23-24 Russell sent the InnerSource AI Capture Rate outreach to about twenty prospects.
Each row's Next check-in landed on Dec 1, and the drainer's `sponsorship-sheet` source launched one worker per row, about twenty sessions each staging the same one-line nudge.
Russell wants one session for a batch of related outreach, holding every row that came due together.

## What already exists

The poller already has a rule for "these items belong to one worker": the conversation key.
When a live worker holds an item's conversation, the poller hands the new item to that worker instead of launching another.
A worker already knows how to hold several items: a handed-over item gets its own receipt naming the holder, reconcile treats it as live exactly while the holder is, and the worker runs that item's CLEAR when it finishes it.

The sponsorship adapter gives its items no conversation key today, so every due row launches alone.

Giving the rows a shared key would already collapse twenty sessions into one, but the arrival is clumsy:
- the first row launches a worker, and every other row in the same pass waits out the launch hold (5 minutes)
- the next pass then sends each waiting row to the worker as its own note, one delivery call per row, landing mid-work while the worker is already drafting

So the plan has two parts: the sponsorship adapter names the batch, and the engine launches a batch as one worker seeded with all of it.

## Part 1 - Engine: a batch launches together (rrrutledge-claude-code-plugins)

### Same-pass batch launch
Before, when a needs-you item launched a worker, any other pending item sharing its conversation key waited out the launch hold and then arrived as a separate note.
Now, when an item launches, the dispatch pass sweeps every other pending needs-you item with the same key into that one launch.
Each swept item is captured and gets its own receipt naming the new worker, exactly as a handed-over item does today, and the worker's seed lists every item in the batch.
The batch costs one slot in the worker buffer, since it is one session.

The sweep leaves an item pending, as today, when:
- it is screen-flagged (a flagged item always gets its own worker, as now)
- its correspondent already has an open worker elsewhere (a company due on both its Foundation row and its Capture Rate row still waits for the first worker to finish)

This is generic, so it helps every source with a conversation key: two emails in one thread that land in the same pass now open one worker together, where today they open one worker plus a forwarded note five minutes later.

### Items that come due after the launch
A row that comes due while the batch worker is still open is handed to it by the existing forwarding, unchanged.

### Cap
A batch worker holds at most 25 items, a constant beside the launch hold.
The launch sweep stops at the cap, and forwarding stops once the holder already holds 25.
An item over the cap waits on the pending list, the way an item waits behind a paused holder, until the batch worker ends; then the next pass launches a fresh batch for whatever is left.
That keeps "one session per batch" true for any realistic batch, and bounds a single session's context if a program ever has fifty rows due at once.

### The batch seed and title
The seed says the worker is handling a batch of N items and lists each captured item's path, in place of "handling ONE item".
The session title is the provider's batch title when it gives one (Part 2 gives "Sponsorship: Capture Rate check-ins (Contacted, 20 sponsors)"), else the first item's title plus "(+N more)".
A provider names its batch title through a new optional adapter hook, which falls back to that default.

### Worker-core: working a batch
A new worker-core section, read when the seed names more than one item:
1. Run the situational check for every item before drafting any of them, so the worker knows which rows are plain nudges and which have news.
2. Draft the shared message once, then stage one draft per item, each addressed and personalized from its own row.
3. An item whose check turned up a real reply, or anything else that breaks the pattern, gets its own handling inside the batch, and the final message leads with those, ahead of the routine ones.
   When one needs a long piece of work of its own (an invoice, a portal), the worker hands that one item off through the existing handoff launcher, which keeps the item live under the handoff session.
4. The final message is one table: each item, what the check found, its staged draft's link, and what Russell needs to do.
5. CLEAR each item on its own as Russell confirms it, so a partly sent batch records exactly the rows that went out.

### Partly finished batches
This needs no new mechanism.
Every item keeps its own receipt and its own seen record, so reconcile already judges each one against its own source.
A batch worker that ends with some rows uncleared leaves those rows still due with no live holder, reconcile re-queues them, and the next pass launches them as a new, smaller batch.

## Part 2 - Sponsorship adapter: name the batch (personal-ai-pod, `drainer-local/providers/`)

### What a batch is
A batch is the rows of one **one-time program tab** at the same **outreach Status**: Prospect or Contacted.
The key is `sponsorship-sheet|batch|<tab>|<status>`.

The key leaves out the due date: the Nov 23-24 sends gave two due dates a day apart, and a row due a day earlier belongs with the rest.
Rows group by being pending together at dispatch; the key only says they may share a worker.

These stay individual, with no batch key:
- **Foundation rows** - each renewal is its own relationship on its own term dates.
- **Interested, Committed, and Invoiced rows** - each is a live two-way conversation with its own next step.

A row that leaves Prospect or Contacted (a reply moved it to Interested) leaves the batch on its own the next time it comes due.

### Batch title
"Sponsorship: <Program> check-ins (<Status>, N sponsors)".

### Provider doc
`sponsorship-sheet-provider.md` gains a short "Batches" section stating the rule above and pointing at worker-core's batch section for how the worker runs one.

## Part 3 - Trello outreach: deferred

A set of outreach cards due the same day has the same shape, and Part 1 makes it a one-line opt-in for the trello adapter.
This plan adds no Trello key yet: every card is its own correspondent and its own deliverable today, and no Trello batch has shown up.
When one does, the natural key is the card's initiative plus its list, opted in per initiative through a front-matter line in its `initiatives/<slug>.md`, the way `hold_lists` already works.

## Order and timing

1. Part 1 (engine) in rrrutledge-claude-code-plugins, one PR, with tests for the launch sweep, the cap, and the sweep's skip rules.
2. Part 2 (adapter and provider doc) in personal-ai-pod, one PR, merged after Part 1 ships.

The Capture Rate rows' second follow-up falls about two weeks after today's nudges, around Dec 15, so both parts should ship before then.

## Out of scope

- Today's batch, which the "Consolidate Capture Rate check-ins" session is cleaning up by hand.
- Sending: each staged draft still waits for Russell to send it.
