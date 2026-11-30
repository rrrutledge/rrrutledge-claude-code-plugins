# orphan-sessions provider - crash-recovered and retired Claude Code sessions (recent ones first)

A provider for sessions the live-session registry confirms need resuming and aren't currently running: a session interrupted by a crash or forced restart (which never fires `SessionEnd`), or a session Russell started by hand in a terminal whose tab closed abruptly with the window/tab X (which fires `SessionEnd` with reason `"other"`, and the registry hook keeps rather than deregisters, because the entry carries a `host_pid` marking it as a hand-started terminal session that Russell parked and wants back).
It also covers a background session the background service retired for idling (or for low memory) without anyone closing it, found through the service's own job records even after the service drops it from `claude agents` and its registry entry is gone.
That includes one retired as blocked - waiting on Russell's answer - which `claude agents` keeps listing offline with no process behind it.
A deliberate end - `/exit`, `/clear`, an executed `claude stop` or `claude rm`, or the `session-mgr:close` self-close - deregisters or stops the session instead, so it is not resumed.
`find-orphans.py`'s docstring holds the full detection rules, including the wake backoff for a session Russell keeps leaving untouched, and the skip for a job whose transcript the retention cleanup deleted.
Implements `../engine/provider.md`'s adapter contract; classify by `../engine/triage.md` - though in practice this source skips AI triage entirely (see below).
id prefix: `orphan-`.

## Not like the other sources: no worker, no CLEAR, no draft

Every other provider's needs-you item opens a **fresh** worker session that reads `../engine/worker-core.md` and drafts a reply.
This source is different: resuming the session (via `run-poller.py`'s dedicated `spawn_resume()`, which reopens it as a background session with `claude --bg --resume <session_id>` in the session's own original `cwd`) IS the entire action.
The resumed session carries the full history under a new session id, and the launcher drops the old id from session-mgr's live-session registry so it never reads as crashed again.
A retired background session is woken in place instead (see `spawn_bg` in session-mgr's `bg_session.py`).
Orphans take needs-you worker slots like any other item, so a backlog of them comes back a few at a time as the waiting pile drops below `target_reviewable` rather than all at once.
An orphan that ended within the last week goes ahead of every other source; an older one waits behind every other needs-you item (`order_needs` in `run-poller.py`).
A resume that returns no session id stays unrecorded and pending, and the next dispatch pass tries again.
The resumed session keeps the orphan's original name, read back from the orphan's transcript (its last custom title, else its AI-generated title), so several resumed sessions stay distinguishable and a second crash still reads the same name; a session with no recorded name is titled `Resume: <directory>`.
Russell continues in his own resumed conversation from there - there is nothing for a worker to read, act on, or clear, because the item is Russell's own interrupted work.
Because of this, the sections below that a normal provider's worker would use are N/A rather than omitted (per `../engine/provider.md`'s "MUST define" contract) - the sections still exist so it's clear each was considered.

## AUTH-GLANCE

N/A - no external account to sign into.
The registry (`~/.claude/session-mgr/live-sessions.json`) and the live-session list (`claude agents --json`) this source reads are local to the machine.

## Triage: by rule, except a retired session labeled done

A crashed session, and a retired background session labeled `working` or `blocked`, is `needs-you` by rule, with no AI triage call (`run-poller.py`'s pre-triage rules hold the list of sources triaged this way).

A retired session labeled `done` gets one AI judgment instead, because the service sets that label from the tail of the last message alone, so a session still waiting on Russell can read `done`.
`find-orphans.py` reports each one with its first message and last few messages, and the poller judges every such session in the cycle in one batched call (`judge_orphans` in `run-poller.py`):

- **Finished:** recorded seen and left alone.
  The item id carries the job's last update, so the session is judged again only after it runs again.
- **Waiting on Russell:** `needs-you` with kind `announce`.
  Dispatch wakes it in place, and a later dispatch pass, once the session is reachable, sends it a note asking it to restate what it needs and end its message with a line `blocked: <what it needs from Russell>`.
  That line makes the service label the turn `blocked`, which sends Russell's phone notification, so the re-announced session is its own tracker and no card is opened.
- **No verdict** (the call failed, the background account is out of usage, or the reply skipped it): held off the pending list and judged next cycle.

A note that never lands within 30 minutes of the wake is dropped; the session is judged again after its next retirement.
Once the note lands, `find-orphans.py` leaves the session alone until a new message reaches it, so a session Russell doesn't answer is never woken and re-noted in a loop.

## CAPTURE (needs-you)

`items/<id>.json`: `{"id","source":"orphan-sessions","triage":"needs-you","kind":"resume" | "announce",` `"triageReason","session_id","cwd","started_at","ended_at","state","ts":"<ISO now>"}`.
`state` is a retired job's label; `triageReason` on an `announce` item is the judge's one line on what the session needs from Russell.
`ended_at` is a retired background session's retirement time (null otherwise); the item id is built from it when present, else from `started_at`, so each later retirement of the same session is a new item.
No body file - there's nothing to display beyond the session's own `cwd` and when it ended; the resumed session carries its own full history once reopened.

## CLEAR

N/A - there is no source-side state to advance or mark read.
Dispatch (successfully launching the resumed session) is recorded as seen the same fail-safe-after-dispatch way every other source's needs-you item is; there is no separate CLEAR step because there is no separate source state pointing back at this item once the session is open.

## JUNK-LEARNING

N/A - an orphaned session is never junk; there's no inbound noise to teach a filter against.

## DRAFT-MODE

N/A - this source never drafts anything.
Resuming reopens Russell's own prior conversation; whatever he does inside it (including any drafting) is that resumed session's own business, unrelated to this provider.
