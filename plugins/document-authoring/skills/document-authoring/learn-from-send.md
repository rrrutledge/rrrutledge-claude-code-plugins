# Learn from the send

Every staged draft Russell sends or discards answers one question: what did the difference between the draft and what he actually sent teach us?
A send teaches something when his edit shows a rule the draft broke, a rule that is missing or unclear, or a rule he now sees differently; the lesson goes into `message-rules`, `authoring-rules`, or this skill's drafting loop.

The drafting session's part is short and mechanical; the learning session, spawned right away while the send is fresh, does the thinking.

## The drafting session's part

This part covers every draft that went through a stage command, per `send-confidence.md`, an unscored one included.
A proposed reaction records its outcome through the script that proposed it instead (`send-confidence.md`, Reactions), and never spawns a learning session, since it has no wording to learn from.
After Russell sends such a draft (he edited it in the app and clicked Send, or said "sent" or "learn from that") or discards it outright:

1. **Read the actually-sent version from the source** - with a fresh tool call every time, from Teams or Slack by reading the chat (the `html` field from `teams-chat.js messages <convId>`, `slack.js --show`), email from the sent item - and write its literal text to a file.
   Never reconstruct that text from anything the session already believes, remembers, or infers, even when a different version seems like the obviously correct one: a plausible guess recorded as the sent text fabricates the diff this whole procedure runs on.
2. **Record the outcome:**

   ```
   python ~/.claude/plugins/cache/*/document-authoring/*/send-confidence/send_confidence.py outcome --body-file <staged body> --sent-file <file> [--recipient "<the sent item's To>"]
   python ~/.claude/plugins/cache/*/document-authoring/*/send-confidence/send_confidence.py outcome --body-file <staged body> --discarded --reason "<text>" [--moot]
   ```

   (run the newest cached copy if several exist).
   `--body-file` finds the draft's scored row by rehashing the staged body against the log.
   `--recipient` names who the sent item went to, read from the same sent item as the text; a reply's stage command carries no addressee, so without it the learning session's title reads "to unknown".
   A Slack recipient given as an id appears in the title as the person's or channel's name, looked up by the command itself.
   The command labels each change itself, as `factual-correction`, `tone-voice`, or `structural-rewrite` (defined in its labelling prompt), logs, for a scored draft, whether the estimate was over- or under-confident, and decides whether the send has anything to teach.
   If it prints that labelling failed, rerun it with `--edit-nature` naming the labels yourself.
3. **Run the spawn command it prints**, exactly as printed, and name the new session by its title in your reply so Russell can find it.
   No printed command means nothing to learn from this send.

**Record `--discarded` when Russell discards a staged draft outright**, with `--reason` naming why in one phrase - except in the replacement case below.

**Skip `--discarded` when you're about to stage a replacement for the same thread and recipient - the facts moved, not the draft.**
Review, mint, and stage the replacement: the gate's score of it auto-supersedes the still-pending original, which correctly records no miss for the original.
Calling `--discarded` on the stale draft first logs an over-confident miss that never happened, by the same mechanical rule that catches a genuinely bad draft.

**Add `--moot` when Russell resolved the matter somewhere other than by sending this draft.**
There's no replacement to stage, so `--discarded` is still the right call; `--moot` tells the command to skip the estimate check that would otherwise log a well-scored draft as over-confident just because it never got the chance to go out.

## The outcome sweep

A draft that never gets an outcome recorded here is settled by the outcome sweep:

```
python ~/.claude/plugins/cache/*/document-authoring/*/send-confidence/send_confidence.py sweep [--dry-run] [--json]
```

It reads Russell's sent Gmail, personal Outlook, and Slack history and matches each pending written draft by thread or recipient, send time, and text similarity.
A match is logged as sent-as-is or edited with its measured edit distance, an earlier revision whose send went to a later one is logged as superseded, and a draft with no match seven days after it was scored is logged as discarded with no reason.
A draft that held a slot for Russell to fill is logged as `unscored` whether it matched a send or aged out with none.
The command prints its match rate: the share of settled drafts that matched a send.

## When a learning session spawns

The outcome command decides this in code: a session spawns when Russell made a voice edit (`tone-voice` or `structural-rewrite`).
Nothing spawns for a draft sent as-is, a factual correction, a discard, or a send whose only changes fill the slots the draft left for Russell.

## The learning session

The session runs rooted in the plugins repo clone, from the brief the outcome command wrote: why it spawned, each labelled change, what the estimate thought (every factor, the judge's rationales and claims, and the reviewer's rule coverage with the spots it found the rules didn't settle), the draft and the sent text in full, and the diff.
An unscored draft's brief carries the reviewer's coverage and spots as its whole estimate.

1. **Read the brief, the draft, and the sent text.**
2. **Diagnose each change by asking which rule governed that choice.**
   What Russell wrote into a slot the draft left for him, and the punctuation he put before it, is his to write and teaches nothing.
   - **A clear rule the draft broke** - the reviewer missed it, so the lesson is sharper rule wording a reviewer can't read past.
     A removed sentence the brief's claims list marks UNSUPPORTED is this case exactly: the drafter invented it, against the Write step's evidence rule, and the estimate had already flagged it.
   - **The rules were silent or ambiguous on it** - a rule gap to fill.
     A change that lands on a spot the reviewer listed as unsettled is this case exactly.
   - **The draft followed a clear rule, and his edit goes against it in a way that would hold for the next message like it** - revise the rule, per `writing-flow`'s Draft step.
   - **The rules were fine, and the edit was a one-off call about the situation** - nothing to write; when every change lands here, report per step 5 and close.
3. **Write each rule change.**
   Distill the underlying **rule**, not the transcript.
   It almost always belongs in `message-rules` (the message artifact rubric); a rule about *how you compose* rather than what lands belongs in `document-authoring`'s drafting loop instead.
   **Run the overlap search from `writing-flow`'s Draft step before writing a word of new text - this is the step most often skipped, and skipping it is what produces a duplicate bullet.**
   Here it covers the whole `message-rules` folder, the core `SKILL.md` and every file in `situations/`, with register keywords among the search terms; grep the folder, then read only the files the search lands in.
   The closest existing bullet is very often sitting in a sibling persona or another situation file.
   **A new rule goes in the situation file for the kind of message it applies to, and into the core only when it binds every kind of message.**
   A rule for a kind of message no situation file covers goes in the closest one, with its row in the core's **Situation index** widened to name it.
   Search `authoring-rules` too when the instinct is medium-independent.
   Folding into a bullet here means expanding its scope, sharpening its language, adding a sub-case, or generalizing it to a cross-persona Core-voice bullet when the instinct is universal.
   A generic existing bullet that technically covers the edit still leaves the specific pattern unnamed enough to go unapplied, so fold in or sharpen a bullet even when a broader rule already brushes against the same case.
   Add a new top-level bullet **only** once that whole-file search has genuinely come up empty.
   **State the rule crisply as a single imperative bullet: a bold lead phrase plus one sentence, no before/after quote.**
   Add a short pointer only when the rule is genuinely unclear without one, written as a description of the situation with invented names and details so whoever drafts a later message under the rule chooses its wording; default to none.
   The goal is fewer, broader, crisper rules.
4. **Open one PR carrying the rule changes.**
   Branch from `main` in the clone, never editing the installed snapshot under `~/.claude/plugins/`, which is thrown away on the next plugin update.
   Before opening the PR, run the `writing-review` loop on every changed prose file - a fresh reviewer that reads the *whole* file, confirming the new text isn't already covered elsewhere and obeys the rules in step 3 - then mint each file's receipt, since `gh pr create` is gated on it.
   **This repo is public, so no real correspondence reaches it - not the files, the branch name, the commit messages, or the PR body.**
   The draft, the sent text, the diff, the recipient, and any name, amount, or org detail from the exchange stay in the local brief and this terminal session.
   The PR body describes each change as the pattern it captures, then states the brief's file name (its draft id) so Russell can trace the PR back to the send locally.
   Also state, for each rule added or changed, the overlap search's outcome ("folded into `<bullet>` in `<section>`" or "searched every section and persona - no overlap, new bullet").
   A session that finds the process itself at fault fixes the process instead.
5. **Report in one line** what was learned and changed, with the PR link.
   A revised rule is also shown per `writing-flow`'s Draft step.
   A session that found nothing to learn reports that finding in one line instead, and closes itself in the same turn via `session-mgr:close`, because Russell trusts the diagnosis.
   When every change is a slot fill, it closes that way with no report.
   The terminal session is where Russell sees the draft and sent text side by side, so quote them here when the change needs them to make sense.
   Every report includes the brief's Redline section: one merged text with removed words struck through and added words in bold italics, so Russell reads what changed in one pass and judges the PR against it.
   The redline carries real correspondence, so it stays in the reply and out of the PR.

## Convergence

The goal is convergence: over time, Russell's edits should become information-only.
A send whose only differences are factual corrections spawns nothing, and that is the success signal.
