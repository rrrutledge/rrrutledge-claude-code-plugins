# orphan-sessions provider - crash-recovered and retired Claude Code sessions (recent ones first)

A provider for sessions the live-session registry confirms need resuming and aren't currently running: a session interrupted by a crash or forced restart (which never fires `SessionEnd`), or a session Russell started by hand in a terminal whose tab closed abruptly with the window/tab X (which fires `SessionEnd` with reason `"other"`, and the registry hook keeps rather than deregisters, because the entry carries a `host_pid` marking it as a hand-started terminal session that Russell parked and wants back).
It also covers a background session the background service retired for idling (or for low memory) without anyone closing it, found through the service's own job records even after the service drops it from `claude agents` and its registry entry is gone.
That includes one retired as blocked - waiting on Russell's answer - which `claude agents` keeps listing offline with no process behind it.
A deliberate end - `/exit`, `/clear`, an executed `claude stop` or `claude rm`, or the `session-mgr:close` self-close - deregisters or stops the session instead, so it is not resumed.
`find-orphans.py`'s docstring holds the full detection rules, including when a session goes on a card instead of a wake.
Implements `../engine/provider.md`'s adapter contract; classify by `../engine/triage.md` - though in practice this source skips AI triage entirely (see below).
id prefix: `orphan-`.

## Not like the other sources: no worker, no CLEAR, no draft

Every other provider's needs-you item opens a **fresh** worker session that reads `../engine/worker-core.md` and drafts a reply.
This source is different: the poller acts on the session itself - resuming it (via `run-poller.py`'s dedicated `spawn_resume()`, which reopens it as a background session with `claude --bg --resume <session_id>` in the session's own original `cwd`), or carding it (below) - and that is the entire action.
The resumed session carries the full history under a new session id, and the launcher drops the old id from session-mgr's live-session registry so it never reads as crashed again.
A retired background session is woken in place instead (see `spawn_bg` in session-mgr's `bg_session.py`).
An orphan `find-orphans.py` marks `card` goes on a Trello card instead of being woken (`card_orphan` in `run-poller.py`, `Provider.card` in the adapter); a new card lands on the `card_board` / `card_list` set in this provider's block of `.claude/drainer.local.md`, and an orphan is woken until both keys are set.
An orphan to resume takes a needs-you worker slot like any other item, so a backlog of them comes back a few at a time as the waiting pile drops below `target_reviewable` rather than all at once; a carded one opens no session and takes no slot.
An orphan that ended within the last week goes ahead of every other source; an older one waits behind every other needs-you item (`order_needs` in `run-poller.py`).
A resume that returns no session id stays unrecorded and pending, and the next dispatch pass tries again.
The resumed session keeps the orphan's original name, read back from the orphan's transcript (its last custom title, else its AI-generated title), so several resumed sessions stay distinguishable and a second crash still reads the same name; a session with no recorded name is titled `Resume: <directory>`.
A resumed orphan continues in Russell's own conversation from there - there is nothing for a worker to read, act on, or clear, because the item is Russell's own interrupted work.
Because of this, the sections below that a normal provider's worker would use are N/A rather than omitted (per `../engine/provider.md`'s "MUST define" contract) - the sections still exist so it's clear each was considered.

## AUTH-GLANCE

N/A - carding uses the Trello account the trello plugin's `trello_utils.py` signs into, and nothing else here signs in.
The registry (`~/.claude/session-mgr/live-sessions.json`) and the live-session list (`claude agents --json`) this source reads are local to the machine.

## Deterministic triage (not an AUTH-GLANCE-adjacent judgment call)

Every enumerated item is unconditionally `needs-you` - an orphaned session always needs Russell, through a resume or a card, no judgment involved.
Every `orphan-sessions` item is needs-you by rule, with no AI triage call (`run-poller.py`'s pre-triage rules hold the list of sources triaged this way).

## CAPTURE (needs-you)

`items/<id>.json`: `{"id","source":"orphan-sessions","triage":"needs-you","kind":"resume"|"card",` `"session_id","cwd","started_at","ended_at","ts":"<ISO now>"}`.
`ended_at` is a retired background session's retirement time (null otherwise); the item id is built from it when present, else from `started_at`, so each later retirement of the same session is a new item.
No body file - there's nothing to display beyond the session's own `cwd` and when it ended.

## CLEAR

N/A - there is no source-side state to advance or mark read.
Dispatch (resuming the session, or carding it) is recorded as seen the same fail-safe-after-dispatch way every other source's needs-you item is; there is no separate CLEAR step because no source state points back at this item once it is dispatched.

## JUNK-LEARNING

N/A - an orphaned session is never junk; there's no inbound noise to teach a filter against.

## DRAFT-MODE

N/A - this source never drafts anything.
Resuming reopens Russell's own prior conversation; whatever he does inside it (including any drafting) is that resumed session's own business, unrelated to this provider.
