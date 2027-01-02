# Send-confidence as its own plugin

## What a message and a pull request share

A pull request isn't a document.
What it shares with a message is that both are **drafts**: work a session has prepared that waits on your answer.
A recommended rule is a draft too, and the code already uses the word.

Send-confidence does the same things for every draft:

1. It measures the draft when it is ready.
2. It estimates the chance you'd leave it as it is.
3. It lets the draft go ahead without you when the track record for drafts like it is strong enough.
4. It records what you did with it.
5. It refits its estimate each week from those records.
6. If you undo a draft that went ahead, it counts a miss and takes back what it can.
   A Slack reaction comes off, and a merged pull request gets a pull request that reverts it.
   An email can't be unsent, so there only the miss is recorded.

None of that is about writing, so it moves to its own plugin, and document-authoring keeps the writing.

## The name

The plugin is called **send-confidence**.
The log folder, its settings, and the weekly report already carry the name, so they all stay where they are.

## What goes where

The work splits across four plugins:

- **The new send-confidence plugin** holds the six steps above, their logs, and the page that explains them.
- **Document-authoring** keeps the writing rules, the writing review, the review gate, and the sessions that learn from your edits to a message.
  The gate already sees each message staged and each pull request opened, and it hands them to send-confidence.
  The writing review is the only step that rates how fully the writing rules settle a message's choices, so that rating scale moves into it.
- **Git-workflow** keeps the sessions that learn from a pull request you changed or turned down.
- **Drainer** keeps proposing and adding reactions, and the daily "Sent without you" list.

## One place to add a kind

There are three kinds of draft:

- **Messages** are what you say to someone, in words or as a reaction.
  Both can answer the same incoming message, so they are two forms of one kind, and the session drafting the answer chooses between them.
- **Pull requests** are changes to code, rules, or docs.
- **Rule recommendations** say what to do about a command that stopped to ask your permission.
  The "Safe-compounds decision loop: build stage 1" session is adding this kind now.

Today the shared code asks "is this a reaction?" or "is this a pull request?" in about 20 places across six files.
Pull requests also have their own copies of three things messages do: scoring a new draft, recording its outcome, and the weekly refit.
The weekly report keeps a second list of kinds in personal-ai-pod.

Under the plan there is one way to score, one way to record an outcome, and one refit, and each kind is one entry in one table.
The entry holds everything that differs for that kind: its log, how to measure a draft, how to read what you did with it, how to send it and take it back, its own steps in the refit, and which plugin learns from a miss.
The weekly report reads its log names from that table and keeps only its own wording.

Messages have two forms because words and a reaction are measured, sent, and taken back differently.
The messages entry holds the code for each.

Every pull request is measured, merged, and reverted the same way, so pull requests have one form.
They differ in how often you accept them as they are, so they come in **groups**, each with a track record of its own.
Two groups, both changes to safe-compounds, can already merge without you once their own record is strong enough:

- **A rule you had already accepted**, when the pull request still makes that rule.
- **A pull request from one message**, where you sent its session a single message after its opening instructions.
  One that adds a rule running an irreversible command on your word always waits for you.

Every pull request is also labelled a fix, a feature, a rule or lesson, documentation, or settings.
For a pull request outside those two groups, the weekly refit can use that label, and the area of the code it touches, to estimate the chance you'd accept it.

Messages have groups too, such as reactions on Slack.
A new group is one row in a list, as it is today.
Something becomes a new form or kind only when it has to be measured, sent, or undone differently.

## Build order

The build starts once two pull requests that edit the same files have merged:

- **[2424](https://github.com/rrrutledge/rrrutledge-claude-code-plugins/pull/2424)** adds rule recommendations.
- **The one that follows 2424** learns from rule recommendations you turned down or undid, and its session is starting on it now.

The build itself is six pull requests, in the five steps below.
You merge each one, and sessions do the rest.

1. **Sort the code by kind, where it is now.**
   Two pull requests with no change in what anything does: first the table and the shared scoring and outcome code, then the single refit.
   The first also gives these plugins one shared way to find each other's files, by looking them up in Claude Code's list of installed plugins.
   That lookup checks the new plugin first and the old code location in document-authoring second.
   From this step on, the plugin sync updates send-confidence first.
   The new plugin joins the marketplace as an empty shell.
2. **Get both computers ready.**
   A session installs the empty plugin on each computer, because the plugin sync updates only plugins a computer already has.
   One personal-ai-pod pull request turns the plugin on in your shared settings, and has the weekly report check both locations in the same order.
   It also deletes `build-voice-baseline.py`, which calls a function that no longer exists and whose output nothing reads.
3. **Move the code.**
   One pull request, mostly renames, that also points document-authoring, drainer, git-workflow, ship-plugin, and safe-compounds at the new plugin alone.
   It merges once both computers show the plugin installed.
4. **Stop the weekly report checking the old code location.**
   One small personal-ai-pod pull request, after both computers have the move.
5. **Record a swap as a swap.**
   When a session proposes a reaction and you answer in words instead, the log today records that you declined the reaction, and nothing ties it to your reply.
   One pull request makes the log note which reply took the declined reaction's place, so send-confidence can learn when you'd choose words.
   It works the same way when a session drafts words and you choose a reaction.

The first four steps leave about 100 fewer lines than today, by a rough estimate, and step 5 adds some back.

## While old and new run side by side

A computer that is on gets the move within about 15 minutes of the merge, and one that is off gets it after it is next turned on.
A session already open can stay on the old version until it reloads or closes, so a few may run the old code for longer.
As long as both computers' updates succeed, that is safe however long it lasts:

- **The logs need no migration or summary.**
  The move keeps their format, folder, and settings, so the new plugin reads the whole history where it is.
  Step 5 adds one field to new entries, and older entries stay as they are.
- **Both versions share the same logs.**
  Each computer writes only its own files.
  Old and new sessions mark a draft as already picked up for scoring in the same way, so each draft is scored once.
- **The weekly report works throughout.**
  It finds the code in either place, so the move doesn't have to fit around the report's schedule.
- **The update leaves almost no gap.**
  The new send-confidence arrives first, while document-authoring still has its own copy of the code.
  The other plugins use the new copy of the code right away, even before they update, because step 1 has them look in the new plugin first.
  The one exception is a session already following the earlier instructions for merging a pull request, which point at the old code location: its pull request waits for you.
- **A failed update is the remaining risk.**
  If send-confidence fails to update on a computer and document-authoring succeeds, then until the next sync tries again, messages in words go unscored there, and no reaction or pull request goes ahead without you.
  A session could also push further changes to a pull request without waiting for your reply, which it normally has to do.
- **Older daily lists name the old undo command.**
  If you ask to take something back from a list made before the move, the session you ask has to look up the new command in the new plugin.

To back out, revert the move; the weekly report still finds the old code location until step 4.

## How we'll know it worked

Each stage of the build has its own check:

- **After step 1 and the move:** the tests pass, and every past draft in a copy of the real logs gets the same score, and the same decision on whether it goes ahead without you, as the code gives before the build.
  A dry run of the refit also gives the same result.
- **Before the move merges:** a trial sync in a scratch folder updates the plugins one at a time, and the code is found after every update.
- **Once both computers have the move:** the next message in words, reaction, and pull request on each one get a score.
  A search of this repo and personal-ai-pod finds the old path only in the weekly report's check of the old code location.
- **After step 4:** rebuilding the last weekly report gives the same numbers.
- **After step 5:** after a test swap in each direction, the log shows which words or reaction replaced the draft, and every older entry reads as it did before.
