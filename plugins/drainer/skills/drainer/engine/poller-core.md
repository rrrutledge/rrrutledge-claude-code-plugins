# drainer poller-core - the poller's contract

The drainer runs as **the poller**: one long-running process that holds each source at **zero un-started actionable items**.
Its feed cycle finds and judges new items, and its dispatch loop opens workers for them (see "How the poller runs" below).
Both are deterministic algorithms, so they are implemented as **scripts** - `scripts/run-poller.py`, `scripts/dispatch.py`, `scripts/capacity.py`, `scripts/launch_holds.py`, `scripts/remote_workers.py`, `scripts/judging.py`, `scripts/launching.py`, `scripts/provider_health.py`, `scripts/sessions.py`, `scripts/reconcile.py`, `scripts/keeper.py`, `scripts/pending.py`, `scripts/headless.py`, `scripts/opening.py` - not prose an AI re-derives each run.
This doc is the *contract*: what the script does and where AI is (and isn't) used.
Every other drainer file that describes the poller points here.

## Where AI is used (and where it isn't)

The script owns everything deterministic.
AI is invoked for exactly four judgments, plus the judgment-free sessions in items 5 and 6 of this list and the usage check in "Which account an item runs on" below:

1. **One triage call per new item, once** (a held item's verdict is cached, step 4c) - `judging.py` builds the general-rules brain once per cycle (`engine/triage.md`, the local `context.md`, each provider's AUTO-HANDLE rules - gated against the whole cycle's batch), then sends `claude -p` one call per item with that brain as the system prompt and the single item's payload as the whole user message.
   Full model attention lands on one item at a time instead of splitting across a whole cycle's items, and prompt caching keeps the repeated brain cheap (see `_brain_file` in `headless.py`).
   The first item runs alone (to finish writing the cache); the rest run concurrently, capped at `PARALLEL_CALLS`.
2. **One security-screen call per new item triage didn't already bucket junk, once** (cached like triage, step 4c) - a **separate** `claude -p` pass from triage, its own focused brain (`engine/screen.md` + `context.md`).
   It is kept separate precisely so a classification call carrying four other dimensions can't crowd out the guardrail - the same attention-dilution that drove triage to one-call-per-item.
   Same cache pattern (first alone, rest concurrent) on the background account.
   What it judges, why junk skips it, and what a flag does are in `engine/screen.md`; the fail-closed hold is step 4b below.
3. **The worker session** - each needs-you (or auto-handle) item, or a batch of needs-you items sharing a conversation key ("One conversation, one worker"), opens a headless worker running `engine/worker-core.md` (auto-handle runs the standing rule per `engine/auto-handle.md`).
4. **One session-mode call per pending item, or per `opening.py ask`, while a mode that judges the work is on** - whether the work suits that mode ("While a session mode is on" below).
5. **The delivery call for a routed item** - when a new item belongs to a conversation a live worker already holds, one `claude -p` call carries a code-built note to that worker.
   It makes no judgment: the routing decision is code, and code verifies the send (see "One conversation, one worker" below).
   A delivery call of the same kind carries the wake note to the orphan sessions that get one (`../providers/orphan-sessions-provider.md`, "The wake note").
6. **Mechanical sessions the code fully briefs** - the Teams mark-read batch worker (step 5) and the diagnostic sessions the poller launches when a source or the session scan fails in a way that won't heal on its own (a deploy error, an auth failure its transport couldn't refresh, a failed `claude agents` scan).
   Each gets a code-written prompt and makes no triage judgment; the diagnostic sessions are visible to Russell in the Claude app, so a broken source can reach him before the daily digest does.

Triage's `sender` and `chaser` verdicts are stored on the item's pending entry (step 4c), where the once-a-day acknowledgement sweep in the digest's daily task reads them (`engine/ack-review.md`).

Everything else - enumerate, stable ids, the seen-state check, the room test, capture, spawn, record - is code.
No AI re-implements the loop.

## How the poller runs

`python run-poller.py --repo <project>` is the form the `DrainerKeeper` scheduled task runs, and it starts the poller's long-running process (`scripts/keeper.py`).
The task restarts it on its schedule (`scripts/install-schedule.ps1`) and ignores a start while one is running, so the task is the poller's watchdog: a poller that died or recycled is back by the next start.
The poller holds a single-instance lock (`<runtime_dir>/keeper.lock`), so a second start from any path exits at once.

- **The feed thread** runs `run-poller.py --repo <project> --feed` as a child process: the cycle below, through judging and the fyi/junk handling, ending with every needs-you and auto-handle item written to the pending list, and judged there by any session mode that judges the work.
  Feed cycles never skip: an overrun delays the next one (the spacing and the hung-cycle handling live in `scripts/keeper.py`).
- **The pending list** (`scripts/pending.py`) holds one file per item under `<runtime_dir>/pending/`, the item with its verdicts, until a worker opens for it.
  The feed writes and prunes entries, and `feed_pending` in `run-poller.py` holds the rule, including what a source keeps when its listing fails or it is disabled.
  An entry for an item Russell handled by hand while its source was down may dispatch once; its worker's situational check resolves it quietly (see "Fail-safe").
- **The dispatch loop** (the process's main thread) runs one dispatch pass (step 5) over the whole pending list on a short interval, and at once whenever a feed cycle finishes.
  A starting poller's first pass waits for its first feed cycle to end, up to the limit in `scripts/keeper.py`, so that sessions a restart interrupted can be on the list, ahead of new work, when workers open.
  A dispatch pass is the only code that opens item workers, and an on-demand `--channel` run dispatches through the same pass.
  An item that opens a worker, or is handed to a live one, is recorded seen and leaves the list; a held item stays on it for the next pass.
  Every pass holds the dispatch lock (`<runtime_dir>/dispatch.lock`), so two passes never open workers from two views of the same sessions.
  A keeper pass leaves a slow launch running and goes on; the next keeper pass takes it over and, once it returns, records and counts it as one of its own.
  Until it returns, its in-flight record holds what it claims (`run_launches` in `launch_holds.py` and `DispatchPass` in `dispatch.py`).
- **Recycling.**
  The poller exits on age, on memory, or once a newer drainer version is installed, and the task starts a fresh one; it logs what it does to `<runtime_dir>/keeper.log` (the thresholds and the exit steps live in `scripts/keeper.py`, the version check in `run-poller.py`).
  A launch still running then is cut off, so the new keeper starts on time; its in-flight record holds its items for as long as "Hold by correspondent" says (`serve` in `run-poller.py`).

`--once` runs one feed cycle and then one dispatch pass, for a manual run; `--dry-run` reports what one cycle would do and touches no state.

## What one feed cycle does

`python run-poller.py --repo <project> --feed` (or `--once`, or `--dry-run`)

1. **Read config** from `<project>/drainer-local/config.md`: enabled providers, `runtime_dir`.
   Also reads `target_reviewable` (`DRAINER_TARGET_REVIEWABLE`, default 5), how many sessions to keep waiting for Russell across every computer (step 5).
2. **Reconcile** (`reconcile_unhandled()`) - re-queue any item whose source object is still unhandled with no live worker session on it, for the sources that can report that, so it re-enumerates below.
   See the section after this list for the rule and its guards.
   Then stop any parked worker whose item already finished at its source ("Close a parked worker whose item already finished").
3. **Per provider - maintain, then enumerate everything eligible:** call the provider's `maintain`, then its enumerate (`engine/provider.md`, "Adapter (code)", says which one writes; for outlook-graph, `mail.js --list-inbox --json --top=<ENUMERATE_PAGE_SIZE>` - read+unread, newest-first, no time window).
   There is no per-cycle work cap: every cycle asks every source for everything it currently has to offer (`ENUMERATE_PAGE_SIZE`, a generous constant in `run-poller.py`, bounds only how many rows one API call requests - a technical page size, not a throttle; a backlog bigger than that one page just carries into the next cycle).
   A conversation the provider set aside as never to be read (`ProviderBase.skipped`) goes straight to its CLEAR, with no triage, capture, or digest line.
   Compute each item's stable id and drop any already in seen-state (`ProviderBase.recorded`, `scripts/seen-state.js`).
   Whatever remains is judged this cycle and, if it needs a worker, lands on the pending list; step 5 is what actually limits how much of it gets worked on at once.
4. **Triage** each new item with its own `claude -p` call → bucket (needs-you / auto-handle / fyi / junk) + kind + complexity (simple / complex) + sender (person / automated, the real-person test in `engine/triage.md`).
   Every call this cycle shares one prompt prefix - `engine/triage.md`, the local `context.md`, and each enabled provider's AUTO-HANDLE section (so the model can recognize a standing-rule item; the rules live in the provider docs, surfaced here at triage time) - with only the one item's payload varying per call, so the model spends its full attention on that item instead of a whole cycle's batch at once.
4b. **Screen** each new item - except one step 4 already bucketed junk - with its own separate `claude -p` call (`engine/screen.md` + `context.md`) → `{flagged, reason}`.
    On a flag, the poller applies `engine/screen.md`'s "What a flag does".
    An item whose triage verdict was itself unavailable this cycle is still sent to screen (fail-closed defaults it to screen-needed, not skipped - only a confirmed `junk` verdict skips the call).
    **Fail-closed:** an item whose triage OR (non-skipped) screen call couldn't produce a verdict this cycle is left **unrecorded**, unhandled and off the pending list - held out of dispatch and retried next cycle - so nothing is ever acted on that wasn't screened.
    (Contrast triage's own fail-safe for an item the model silently *skips* inside a working call: that still defaults to needs-you.
    The fail-closed hold is for the call itself being unavailable.)
4c. **Verdict cache.**
    An item already on the pending list whose listing fields are unchanged takes its stored verdicts from its entry, with no text fetch and no cache lookup, however long it has waited.
    An item sent back from another computer keeps them whatever its listing says.
    The entry stores triage's `sender` and `chaser` verdicts alongside the bucket and the screen flag.
    Every other item that comes back to judging (the cases listed above `VerdictCache` in `judging.py`) re-enumerates each cycle, so its triage and screen verdicts are persisted in `<runtime_dir>/judged-verdicts.json`, keyed by item id, and read back instead of re-judged.
    A cached verdict is used only while the text the model saw (the adapter's triage text, subject, sender) is unchanged and the verdict is under 24 hours old; changed content or an expired verdict is judged afresh.
    Only verdicts a model actually returned are cached - an item whose call was unavailable, or whose triage the fail-safe defaulted, is judged again next cycle.
    A cached `flagged` screen verdict forces needs-you exactly as a fresh one does.
    Entries are dropped once their item is recorded seen or their verdicts expire.
    A `--dry-run` reads the cache but never writes it.
4d. **Usage-limit breaker.**
    When the background account refuses a call because it is out of usage (or its login lapsed), the refusal trips a breaker: the cycle launches no further triage or screen calls, and every item without a usable cached verdict is held like any unavailable one.
    The time the account can next serve a call is persisted in `<runtime_dir>/background-backoff.json` - just after the reset time the refusal names for a usage limit (an hour when it names none), half an hour for a lapsed login.
    Until then the AI step is skipped outright while the other sources, and items with cached verdicts, dispatch as normal.
    The first cycle after that time makes one call to probe whether the account is back.
5. **Dispatch** (deterministic) - the feed cycle files fyi and junk items itself and writes needs-you and auto-handle items to the pending list; the dispatch loop's pass then works the list, dropping any item already recorded seen before it decides:
   - **needs-you, first** → if a live worker already holds this item's conversation, hand the item to that worker instead of launching one, and if a paused worker, or a session its worker handed its work to, holds it, hold the item (see "One conversation, one worker" below).
   - **needs-you** → hold this item if its source holds by correspondent and an earlier item with the **same correspondent** is still open (see "Hold by correspondent" below); otherwise, while fewer than `target_reviewable` sessions wait for Russell and a computer has room ("When a computer has room" below): capture to `items/<id>.json`, spawn a **headless worker** (a `claude --bg --remote-control` background session Russell reaches from the Claude app, phone included, or [claude.ai/code](https://claude.ai/code), so a spawn never steals desktop focus) **with an explicit model chosen by complexity** (`worker_model` for simple, `worker_model_complex` for complex - so a worker never inherits a 1M-context session default the account can't use), record its short id in the item's receipt, then record seen **after** the spawn succeeds.
     A session waits for Russell when it is anything in `claude agents --json` not actively busy: a blocked or idle background worker, and equally an interactive session he left sitting idle, because the two are indistinguishable to Russell in the Claude app.
     The count covers every computer.
     The point is that whenever Russell turns his attention there is always something waiting for review, so he is never idle on the AI; while he is busy those waiting workers stay unresolved, so the count stays at the target and few new ones open.
     Otherwise the item stays **unrecorded** on the pending list, and a later pass picks it up (throttle + fail-safe).
     If the `claude agents --json` scan itself fails, the pass fail-CLOSES (opens no new needs-you workers) rather than dispatching unbounded.
   - **auto-handle** → capture + spawn a headless worker too (it needs a browser to act), but the worker runs the standing rule autonomously and clears the source right away, so it resolves fast.
     It waits for a computer with room, however many sessions wait for Russell.
     Auto-handle items take a pass's openings ahead of needs-you items, except while nothing waits for Russell: then needs-you items go first, so he always has something to work on.
     It's recorded with its own `auto-handle` triage, which makes the worker's seed name `engine/auto-handle.md`; the worker runs that branch.
     The digest reports it under "Auto-handled."
   - **Running every launch the pass chose** → the pass decides every item first, then runs the launches it chose in parallel, each its own session; `DispatchPass` in `dispatch.py` and `run_launches` in `launch_holds.py` hold the order, what each launch claims, and what a failed launch leaves pending.
   - **fyi / junk** → capture, add to the digest queue (`seen-state.js queue-add`), record seen, **then archive the source** (the provider's `clear`) so mail that Russell has effectively already dispositioned leaves his inbox at triage instead of sitting there as noise through to the digest.
     The archive runs **last**, after the item is safely queued and recorded, so a failed or absent archive never loses it: an item whose archive fails just stays in the inbox until the digest, which still clears it on review.
     A provider with a reversible-archive CLEAR overrides `clear` in its adapter (gmail, outlook-graph, and Slack via its read-cursor advance); a provider whose CLEAR isn't a plain archive (e.g. outlook-graph-junk, which never queues an item: the poller un-junks misfiled mail into the inbox and the inbox provider takes it from there) or that has no inbox returns `None` and stays in the inbox for the digest to clear.
     Teams fyi and junk are marked read the same cycle by one silent batch worker (`spawn_teams_mark_read` in `launching.py`), since a Teams chat reads as read only after a real open in Teams web.
     The triage-time archive changes only when an fyi/junk item leaves the inbox, not whether Russell reviews it in the digest.
6. **Clear timing.**
   Steps 3, 5 and 6 are the one statement of when the poller clears an item; worker-core §2d holds when the worker does.
   A needs-you item whose adapter implements `clear` (gmail, outlook-graph, Slack) is cleared by the poller itself right after its worker spawns, so the open session is the tracker and the source holds only untriaged items.
   The clear runs **last**, after the spawn returned a session id and the item is recorded seen: a failed clear leaves the item in the source (reconcile re-queues it if the worker dies), and a failed launch never clears an item nobody is working.
   A worker that dies after the clear is resumed by the orphan-sessions provider, the same backstop that covers a worker's early clear (worker-core §2d).
   The worker's own CLEAR for such an item is a harmless no-op.
   For a provider whose adapter has no `clear`, the worker does the CLEAR, per worker-core §2d.

## When a computer has room

A new worker opens only on a computer with room, by the same test on every computer (`openings` in `capacity.py` and `place` in `dispatch.py`).
With no room anywhere, the item waits on the pending list.

- **Its CPU has room**: each new worker adds `SESSION_CPU` to the computer's CPU average, and the total stays within `CPU_LIMIT`.
  The CPU average covers at least the last `MEASURED_OVER` (`load` in `scripts/computers.py`).
- **Its memory has room**: each new worker counts as `SESSION_MEMORY_GB`, and `ROOM_MEMORY_GB` of physical and of commit memory stays free.
- **Its earlier launches have started**: no launch there is unfinished, and no session there is stuck starting (`own_load` in `capacity.py`).

So a pass opens as many workers on each computer as fit, all at once.
Each launch starts its computer's CPU average over, so more open there only after an average that includes it.

A computer with no CPU reading newer than `READINGS_KEPT`, as after a sleep or a restart, has no room until the average is back.
A manual `--once`, or a `--channel` run without `--now`, therefore opens workers only when the poller has been running.

These launches go ahead without the test: a `--max-launches` run, which opens at most the number its caller names; a `--now` run, whose work someone asked for; a hand-over whose note can't be delivered ("One conversation, one worker" below); and the sessions the poller opens for itself ("Where AI is used", item 6).

## Workers on another computer

The config's `computers:` block names the computers Russell's sessions run on, and this poller may open workers on each other one that isn't marked `runs_drainer: true`; with no block, every worker opens here.
One poller decides everything: this one.
It asks another computer over SSH to run the same drainer code at this computer's plugin versions or newer ones (`scripts/computers.py`, `launch-drainer.py --at-version`), and that computer keeps no schedule of its own.

- **One view of every computer.**
  Each dispatch pass first asks every computer for its status: its sessions, the conversations and items they hold, the ones that crashed, its digest queue, its CPU and its free memory.
  The poller saves the answer and adds it to its own scan, so every rule that reads the sessions covers all computers: one worker per conversation, the correspondent hold, reconcile, the duplicate check, and the acknowledgement sweep.
- **Where a new worker opens**: here when this computer has room, else on another one that has.
  Another computer takes no item from its `skip_sources`, none marked `needsThisComputer` (a crashed session, whose history is here), and none that was sent back ("Work sent back from another computer" below).
  An item on a named account opens only where that account can take work ("Which account an item runs on" below).
- **A follow-up finds its worker**, on whichever computer that is, and waits while that computer leaves the pass's status request unanswered or is within a `REFUSED_FOR` wait ("A launch on another computer" below); an item on a named account also waits as "Which account an item runs on" says.
  An item that was sent back waits until no worker on another computer holds its conversation.
- **A launch on another computer** carries the item's files and its acknowledgement ledger entries, and runs in that computer's signed-in desktop: a new worker through the same `spawn_worker`, a crashed session through the same `spawn_resume`.
  Its launch id makes it safe to send twice.
  When the answer is lost, the in-flight record keeps the item held, and later passes send the same request again.
  A launch that failed there leaves its item pending, and unless its account or a crashed session's missing folder was the reason, that computer gets nothing more for `REFUSED_FOR`.
- **A computer that stops answering** keeps the items it held, so nothing opens twice.
  After `computers.OUT_OF_REACH` its sessions stop counting as waiting, and the digest names it.
- **Crashed sessions resume in place**, on the computer that holds their history, once it has room.
  Each feed cycle has every computer bring its list of them up to date, and its status leaves out the ones a session mode or a stopped account holds there.
  A dispatch pass adds the listed ones to its own items, so they take the same turn as this computer's crashed sessions (`order_needs` in `dispatch.py`), and each resume is a launch on another computer, by the rules above.
- **A finished worker over there** ("Close a parked worker whose item already finished") is found here and stopped there, by the same test.
- **Digest entries queued over there** move to this computer's queue, apart from work sent back.
- **Taking a computer out of the block** forgets it, and puts the items it held on the digest queue.
- **The computer that runs the drainer** has the entry marked `runs_drainer: true`, so a past-session search on another computer covers its sessions (`scripts/search_around.py`).

## Keeping every computer's plugins current

The computers update their plugins together, so that they run the same versions.
Each one updates its plugins and its clone of the plugins repo in the background with `ship.py --sync-only` (ship-plugin), started by `computers.update_plugins`.
The same run brings the live Claude config up to date and opens a PR for an edit made straight to a live file (ship-plugin's `config_sync.py`).
The poller's own computer starts an update every `computers.UPDATE_EVERY`.
Each status request tells the other computer when that last happened and when the plugins here last changed (`computers.update_mark`), and that computer starts its own update when either one is new to it.
So a timed update starts on every computer within the same dispatch pass, and a change made here any other way, such as by a ship, reaches the others on the next pass.
A computer that was asleep updates on the first request it answers.
A ship that changes a plugin or the live config, from a computer that has `~/Dev/rrrutledge/personal-ai-pod`, updates every computer itself (`sync_every_computer` in `ship.py`).
Without that folder, a ship from another computer reaches the poller's own computer at the next timed update.

A plugin or clone that failed to update is tried again the next time an update starts.
Each start also reports the errors the update before it left, and this computer's drainer logs them for every computer.

## Work sent back from another computer

`engine/send-back.md`, which the seeds of workers on another computer name, says when such a worker sends its work back.
`scripts/send-back.py` puts each unfinished item the session holds on that worker's computer's digest queue with `sentBack`, the worker's notes, and closes the session.

- **Taking it back**: the next status brings the entry here, and once that session has ended the item is pending again (`save_status`).
  It stays pending until a worker opens on it, whether or not its source still lists it.
- **Opening it**: on this computer alone, ahead of new work (`order_needs`).
  Later items in its conversation, or sharing its correspondent hold ("Hold by correspondent" below), wait behind it.
  Its worker's seed points to the notes, and the item stays as its first worker got it, whatever its source lists now.

## Which account an item runs on

An item's worker runs on the Claude account its source or Trello board names (`docs/extending.md`, "Accounts"), and on the general account when neither names one or nobody has registered the name.
A name registered only on another computer counts on that computer alone, and its usage is not checked before a launch there.
A crashed session resumes on the named account that holds it.
The feed reads the name when it lists the item, and saves it on the item's record as `account`.

- **A stopped account's items wait**: while a registered account is out of usage or signed out on every computer that could open them, they stay on the pending list.
  A pass with such an item asks the account for one tiny call, at most every `ACCOUNT_CHECK_EVERY`, and a refusal is kept in `<account folder>-background-backoff.json` until the account can serve again (`can_serve` in `scripts/headless.py`).
  The digest names an account that is stopped, and the computer when it is another one.
- **Named-account items follow their account.**
  They open on any computer where it can take work, within the limits in "Workers on another computer" above.
  Another computer's status lists the accounts registered there that can.
  Each launch there checks the account again, and fails if the account can't take work there ("A launch on another computer" above).
  A follow-up waits while its account can't take work on its worker's computer.
- **Other calls ignore an item's account:** triage, the screen, and session-mode calls run on the background account, and the one digest and one acknowledgement review cover every account's items.

## While a session mode is on

A session mode whose definition says `judges: work` (session-mgr's `modes` skill) decides which work the AI may bring up on its own while it is on.
The drainer keeps collecting, triaging, and screening, and `scripts/opening.py` is the one gate before a session opens:

- **An item on the pending list** is judged at the end of a feed cycle by the mode's own test, one call per item on the background account.
  An item that fits dispatches as usual.
  One that waits, or that nobody could judge, stays on the pending list, auto-handle items included, and dispatches once the mode ends.
  A follow-up in a conversation whose worker is still open waits the same way.
  Two kinds pass without being judged, because Russell asked for them or the gate already passed them: an orphaned session that started since the mode came on, and a note he sent himself since then, when the mail proves it came from him.
  `scripts/pending.py` and `_verdict` in `scripts/opening.py` hold when a stored verdict still counts.
- **The digest, the acknowledgement review, and the session-scan repair** wait without being judged, and keep their work: the digest's queue carries over, the review's next sweep finds the same people, and the repair's alert comes up again within the hour.
- **A session a scheduled script outside this plugin would open** is judged as it is about to launch (`opening.py ask`).
- **Work someone asked for skips the gate**: an on-demand `--channel` run, and a handoff.
  So do the Teams mark-read batch, which surfaces nothing, and the repair of a source that has stopped being collected.

The keeper also tells the open sessions when a mode on the clock starts, and logs a mode definition it can't use (`announce_modes` in `run-poller.py`).

## Reconcile: completion is read off the source, not off a receipt

Before enumerating, each cycle runs `reconcile_unhandled()` - the one place the poller decides whether dispatched work actually finished.
The rule is a single observable condition:

> An item whose source object is still unhandled, with no live worker session on it (its worker, or a session that worker handed its work to), is not handled.
> Drop its seen key so it re-enumerates.

The success case needs no signal at all: a worker that finished archived the message, so the message is gone from the inbox and its item is excluded automatically.
What is left is work nobody completed, and one condition covers every way that happens - the worker self-terminated, it died, or its archive call silently failed.
Because the reconcile runs ahead of the enumerate, anything it re-queues is listed, judged and back on the pending list in the same cycle.

Three guards keep it from re-queuing work that is fine:

- **the digest queue is excluded** - an fyi/junk item is archived at triage (dispatch step 5) so it's normally already gone from the inbox, and it never had a worker session; an item a computer held when it left the config is the digest's to hand off; excluding the queue is the belt-and-suspenders that keeps even an item whose triage-time archive failed - still sitting in the inbox, awaiting the digest by design - from re-queuing on every cycle
- **a live worker session**, as the rule above defines one (the worker's id is recorded in `seeds/<id>.prompt.txt.session` and matched against the live background sessions in `claude agents --json`), means a worker is open on the item: being worked, or parked for Russell.
  Liveness is the whole test - a live worker is left alone however long it's up, so there is no timeout.
  The one live worker the cycle ends is one whose item already finished at its source ("Close a parked worker whose item already finished").
- **the launch grace** (`orphan_grace_minutes`) covers the window in which a just-dispatched worker hasn't written its `.session` file yet and so briefly looks session-less

Both fail-safes point at reconciling nothing rather than re-queuing live work: a process scan that can't run skips the cycle, and a provider whose inbox listing fails skips that provider (an empty id set would otherwise read as "every item is archived").
`reconciled.json` memoizes the items already proven gone from the inbox, so the scan's per-cycle cost stays flat as seen-state grows; deleting it just makes the next cycle re-derive the set.

**Email, Trello, and physical tasks.**
`still_in_inbox_ids()` is implemented on the gmail, outlook-graph, trello, and physical-task adapters and returns `None` everywhere else, so Slack, Teams, and orphan-sessions are skipped and resurface on their own source's terms.
For Trello the "inbox" is the set of startable cards: a cleared card's Start moves, which changes its id, so only a card whose worker never ran CLEAR stays in the set.
For physical tasks it is the set of tasks still queued on the Physical Tasks calendar.
A source with an inbox deeper than the 500-message listing hides its oldest messages from the check, which costs a missed catch and never causes a wrong re-queue.

**Per-provider isolation + health.**
Each provider's `maintain` and enumerate are wrapped: a failure (expired creds, network/API blip, a helper killed at its time limit, or a missing helper at adapter-load) raises a typed `ProviderError` that the poller catches, so one dead source never aborts the cycle - the others still drain.
Every cycle records each provider's outcome to `<runtime_dir>/provider-health.json` (`consecutive_failures`, `last_error`, `last_error_kind` [`auth` = transient/self-heals, `config` = deploy error, `timeout` = helper killed at its time limit, transient], `last_error_ts`, `last_ok_ts`).
Because the poller is headless, this file is how a silently-dead provider becomes visible: the daily digest reads it and surfaces any provider with a sustained failure streak so Russell knows to refresh the credential.
(Dry-run doesn't write it - it's often run without the live creds.)

**Dry-run** (`--dry-run`) does steps 1–5 for this computer alone and prints a triage report (counts + per-item bucket + intended action, including any held by step 5 or by a session mode) plus the count of items the reconcile would re-queue and of finished workers it would stop, and the writes each source's `maintain` reports, with no spawns, no queueing, no records, no clears, no re-queues, no stops, and no `maintain` writes.
Its listing shows a card that `maintain` would free or move as the card stands now.

## Close a parked worker whose item already finished

Right after the reconcile, `close_finished_workers()` handles the mirror case: a live worker on an item that is already over at its source.
Another session can finish the work a worker was parked on, and that worker then sits open with nothing left to do until Russell finds it.
The cycle stops such a worker with `claude stop`, which keeps its transcript resumable; the orphan-sessions provider leaves a stopped session closed.

A worker is stopped when all three hold:

- **every item it holds has finished at its source**, by its provider's `finished_since()`
- **each item's last change at its source came after the worker's transcript was last written**, by more than `CLOCK_SKEW` - the change came from outside the worker, so a worker that Russell has written to since, or that is still presenting its own finish, stays open.
  A worker that finished its own Trello card did so after Russell confirmed the send (`providers/trello-provider.md`, CLEAR), so when another session changes that card later, stopping the worker cuts off nothing Russell still needs from it.
- **the session is between turns**

Only a source with a terminal state takes part: the poller and the worker clear an email while its work is still open, so an inbox source reports an empty map.
A provider whose check fails is skipped for the cycle, and a session scan that fails stops nothing.

## Hold by correspondent: a source's single-flight lock

Every provider names an item's **correspondent identity** (`correspondent()`, "Correspondent identity" below), and a provider that sets `holds_by_correspondent` also uses that identity as a dispatch lock: one open worker per identity at a time.
Each holding source gives its reason at its adapter's `correspondent()`.
A source that leaves it off shares a worker by conversation alone ("One conversation, one worker" below), so one sender's items in two different threads each get a worker.

At dispatch, before spawning a worker for a needs-you item from a holding source, the poller compares its identity against the identities that currently have an open item.
If one matches, the item is left **unrecorded** on the pending list - the same pattern an item with no room follows - so it waits and re-evaluates on the next pass.

"Currently has an open item" is recomputed **every pass from live state**, never a persisted "waiting" flag - a hold that could get stuck waiting forever (a crashed worker, a bug) would be worse than the problem it solves.
Two stored records cover a worker launched within the last few minutes.
The dispatcher's own launch record (`launch-holds.json`, written by `launch_holds.py`) holds a launched worker's identity when its source holds by correspondent.
While the launch runs, the launch's in-flight record holds it (see "The dispatch loop" above).
A record lapses once nothing can still settle it: `INFLIGHT_MAX` after its launch was last seen running here, and, for a launch on another computer, only when that computer answers or the config drops the computer or the item's source.
After the launch returns, its correspondent claim holds it until the session scan lists the worker, for at most `LAUNCH_HOLD`.
session-mgr's record of which session holds which work holds its conversation as starting for its first few minutes (below).
The signal is the same liveness test `reconcile_unhandled` trusts: an identity is held-open when one of its captured items has a live worker session on it, as the reconcile rule above defines one (`open_correspondents`), plus any identity already dispatched earlier in the same pass (so even two items sharing an identity on the list together don't both spawn - the first claims it, the rest wait).
If a worker dies without clearing, the hold behind it goes false on the next pass, and reconcile re-queues *its* item within one feed cycle - both read the same liveness signal, not a separate flag.
Worst case is one feed cycle's delay, never indefinite starvation.
A live-session scan that fails yields no held-open set, so a hold across passes **fails open** (dispatch proceeds); the same-pass dedup still holds a burst.

## Correspondent identity

**Correspondent identity is per-provider, not always the envelope From address.**
For email it names the person, which the acknowledgement sweep (`scripts/ack_sweep.py`) reads.
For direct email the From address *is* the correspondent, so two messages from the same person share it.
For a **relay** sender the From address does not identify who wrote - Securus/JPay's shared `donotreply@jpay.com` fronts every incarcerated contact, LinkedIn notification mail is from LinkedIn itself - so keying on it would wrongly collapse unrelated people onto one identity.
For a recognized relay the identity is instead the name parsed out of the notification (for Securus, the "Message from: &lt;NAME&gt;" line), namespaced so it can never collide with a real address; when the name can't be extracted the item has **no** identity rather than the shared address, so two different real people are never merged.
The per-relay recognition and extraction live in `provider_base.RELAY_CORRESPONDENTS`; each captured item persists its resolved `correspondent` in `items/<id>.json` so `open_correspondents` can read it back off a live session.
New relays plug in by adding a registry entry.

## One conversation, one worker

A new needs-you item in a conversation a live worker already holds goes to that worker instead of getting its own, since a message arriving after its conversation's worker launched would otherwise start a second worker.
When the conversation's worker closed paused, waiting on other work, the item waits unrecorded on the pending list until that worker is resumed, and stops waiting once the pause is three days old.
When the conversation's worker handed its work to another session, the item waits unrecorded on the pending list while that session runs, since that session is no drainer worker to hand the item to.
When the conversation's worker launched in the last few minutes and may not take a message yet, the item waits unrecorded on the pending list too.
Each provider names the conversation (`conversation_key()`), and each worker's launch names that conversation to session-mgr as its work.
session-mgr keeps the record of which session holds which work and answers who holds a conversation now, following resumes and handoffs (`bg_session.work_holders`).
The drainer's hold policy lives in `sessions.py` (`open_conversations`, `conversation_route`) and in `routed` in `dispatch.py`.
The hand-over itself is session-mgr's too: an item routed to a live worker launches with a note, which goes to that worker, and a note that can't be delivered launches the item's own worker (`bg_session.ensure_session` documents both), so the worst case is a duplicate.

**A batch launches as one worker.**
When a needs-you item launches a worker that claims its conversation, every later pending needs-you item sharing its key launches in that same worker, up to `BATCH_MAX` items, and the rest wait on the pending list.
Each item in the batch is captured, recorded seen, and given a receipt naming the worker, the way a handed-over item is, and the worker's seed lists every item.
A screen-flagged item gets its own worker, and an item held by correspondent waits for the open worker on its identity, as either would alone.
The worker runs a batch by `engine/batch.md`.

A source keys a batch of like items on one conversation and names it through `batch_title()`, which also titles the session.
Forwarding into a named batch's live worker holds a later item back by the batch cap, so one session's context stays bounded, and, for a source that holds by correspondent, by its identity's open worker outside the batch; both holds are at `BATCH_MAX` in `dispatch.py`.
Same work arriving by another source shares no key; the launch-time duplicate check that session-mgr gives every launched session catches it when the running session is in that check's list (`resume-sessions/duplicate-sessions.md`).

## On demand: drain one Slack conversation now

`python run-poller.py --repo <project> --channel=<C> [--now] [--resume-me]` runs enumerate, triage, and screen on one Slack DM or group DM's top level, then a dispatch pass over its items, so an item drained on demand gets the same verdicts, routing, and worker the scheduled poller gives it.
Its dispatch pass holds the same dispatch lock as the scheduled poller's, and holds back whatever a keeper launch still running claims, by that launch's in-flight record (see "The dispatch loop" above).
A session about to post a new top-level message in a Slack DM or group DM runs it first, per the `slack` skill's **Answer before a new message**.
The flags and the `on-demand:` outcome lines are in the script's header.

## Fail-safe (why "process twice" is fine, "miss once" never happens)

- Seen-state is a separate id store, not the read/unread flag - losing it re-processes (safe).
- A seen-id is recorded only **after** dispatch succeeds - an aborted pass loses no item.
- Workers are idempotent: a duplicate worker's situational-check resolves quietly, so two workers on one item need no lock between them.
- Completion is observed on the source, never reported: an item is done because its source object is handled, so a worker that dies, is closed, or fails its own archive call re-queues rather than vanishing.

## Provider-agnostic orchestration
`run-poller.py` reads which providers are enabled from `drainer-local/config.md` and **dynamically loads each one's adapter** from `providers/<name>-adapter.py` (beside its prose `providers/<name>-provider.md`).
An adapter implements `provider_base.ProviderBase` (the hooks are listed in `engine/provider.md`) and is the only place a source's mechanics live (for outlook-graph: `mail.js`, the Graph id scheme, the captured item shape).
The poller's loop (drop-seen, triage, dispatch, record) holds no source or tool name; a provider enabled in config without an adapter file is skipped with a note.
A new source plugs in by adding an adapter, leaving the triage rubric, seen-state, the room test, and the worker flow as they are.
