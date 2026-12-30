# orphan-sessions provider - crash-recovered and retired Claude Code sessions (recent ones first)

A provider for sessions the live-session registry confirms need resuming and aren't currently running: a session interrupted by a crash or forced restart (which never fires `SessionEnd`), or a session Russell started by hand in a terminal whose tab closed abruptly with the window/tab X (which fires `SessionEnd` with reason `"other"`, and the registry hook keeps rather than deregisters, because the entry carries a `host_pid` marking it as a hand-started terminal session that Russell parked and wants back).
It also covers a background session the background service retired for idling (or for low memory) without anyone closing it, found through the service's own job records even after the service drops it from `claude agents` and its registry entry is gone.
That includes one retired as blocked - waiting on Russell's answer - which `claude agents` keeps listing offline with no process behind it.
It also covers a session that closed paused to wait on another session, once nothing it waits on can still resume it.
Any other deliberate end - `/exit`, `/clear`, an executed `claude stop` or `claude rm`, or the `session-mgr:close` self-close - deregisters or stops the session instead, so it is not resumed.
`find-orphans.py`'s docstring holds the full detection rules, including the skip for a job whose transcript the retention cleanup deleted, and how the scan keeps a live `blocked` or `done` session from being retired for idling.
Implements `../engine/provider.md`'s adapter contract; classify by `../engine/triage.md` - though in practice this source skips AI triage entirely (see below).
id prefix: `orphan-`.

## Not like the other sources: no worker, no CLEAR, no draft

Every other provider's needs-you item opens a **fresh** worker session that reads `../engine/worker-core.md` and drafts a reply.
This source is different: resuming the session (via `launching.py`'s dedicated `spawn_resume()`, which reopens it as a background session in the session's own original `cwd`) IS the entire action, followed, unless it is waiting on Russell, by the wake note (see "The wake note" below).
The resumed session carries the full history under a new session id, and the launcher drops the old id from session-mgr's live-session registry so it never reads as crashed again.
Orphans wait like any other needs-you item (`engine/poller-core.md` step 5), so a backlog of them comes back as there is room.
An orphan that ended within the last week, or whose wait got no answer, goes ahead of every other source; any other waits behind every other needs-you item (`order_needs` in `dispatch.py`).
A resume that returns no session id stays unrecorded and pending, and the next dispatch pass tries again.
The resumed session keeps the orphan's original name, read back from the orphan's transcript (its last custom title, else its AI-generated title), so several resumed sessions stay distinguishable and a second crash still reads the same name; a session with no recorded name is titled `Resume: <directory>`.
Once the session is back, Russell continues in his own resumed conversation - there is nothing for a worker to read, act on, or clear, because the item is Russell's own interrupted work.
Because of this, the sections below that a normal provider's worker would use are N/A rather than omitted (per `../engine/provider.md`'s "MUST define" contract) - the sections still exist so it's clear each was considered.

## AUTH-GLANCE

N/A - no external account to sign into.
The registry (`~/.claude/session-mgr/live-sessions.json`) and the live-session list (`claude agents --json`) this source reads are local to the machine.

## Deterministic triage (not an AUTH-GLANCE-adjacent judgment call)

Every enumerated item is unconditionally `needs-you` - an orphaned session unconditionally needs resuming, no judgment involved.
A session mode can hold the resume until it ends (`../engine/poller-core.md`, "While a session mode is on").
Every `orphan-sessions` item is needs-you by rule, with no AI triage call (`run-poller.py`'s pre-triage rules hold the list of sources triaged this way).

## The wake note

An orphan gets the orphan wake note (`orphan_wake_note` in session-mgr's `bg_session.py`, built around the same before-you-start section every launch prompt carries) from a later dispatch pass once it is reachable.
One waiting on Russell (`waiting` in `find-orphans.py`'s output) comes back exactly as it was, with no note and no model turn, since its last message already says what it needs from him.
The note ends on the outcomes in `ORPHAN_WAKE_OUTCOMES`; a session still waiting on Russell ends on a `blocked:` line, which makes the service label the turn `blocked` and sends Russell's phone notification.
A session with `noAnswerFrom` on its item gets a no-answer note as its resume prompt.
The note's delivery window lives in `deliver_wake_notes` in `launching.py`.

## CAPTURE (needs-you)

`items/<id>.json`: `{"id","source":"orphan-sessions","triage":"needs-you","kind":"resume",` `"session_id","cwd","started_at","ended_at","ts":"<ISO now>"}`.
`ended_at` is when the service last touched the session's job record, or when a session whose wait got no answer paused (null for a session with no job record); the item id is built from it when present, else from `started_at`, so each later end of the same session is a new item.
No body file - there's nothing to display beyond the session's own `cwd` and when it ended; the resumed session carries its own full history once reopened.

## CLEAR

N/A - there is no source-side state to advance or mark read.
Dispatch (successfully launching the resumed session) is recorded as seen the same fail-safe-after-dispatch way every other source's needs-you item is; there is no separate CLEAR step because there is no separate source state pointing back at this item once the session is open.

## JUNK-LEARNING

N/A - an orphaned session is never junk; there's no inbound noise to teach a filter against.

## DRAFT-MODE

N/A - this source never drafts anything.
Resuming reopens Russell's own prior conversation; whatever he does inside it (including any drafting) is that resumed session's own business, unrelated to this provider.
