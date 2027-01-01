# config-edit provider - an edit made straight to a live Claude config file, waiting for Russell's decision

Each item is one open PR on a `live-edit/` branch, made by the config sync (`config_sync.py` in the `ship-plugin` skill's `scripts/`).
The edit is in use on the computer the PR's title names.
Merging the PR sends the edit to every computer, and closing it puts main's version back.
Russell hears about these PRs only in a session, so this session is how he finds out.
Implements `../engine/provider.md`. id prefix: `config-edit-`.

## Config (`drainer-local/config.md` → `providers.config-edit`)
None: `config-edit: {}` turns it on.

## AUTH-GLANCE
`gh auth status`.
A lapsed sign-in is Russell's to renew with `gh auth login`.

## CAPTURE
`items/<id>.json`: `{ "id","source":"config-edit","triage":"needs-you","kind":"work","subject","received","url","messageId","ts" }`.
`subject` is the PR's title, `url` its address, and `messageId` its number.

## SITUATIONAL-CHECK
`gh pr view <url> --json state,title,body,files,commits,mergeable`, then `gh pr diff <url>`.
A PR that is already merged or closed is finished: close per worker-core's "Close silently".

## The work
Settling this PR is the session's one deliverable, so it happens here.

1. **Tell Russell what changed.**
   Say which computer and which files, what the edit makes Claude do differently, and when it was made.
   Show the changed lines when they are few.
2. **Recommend merging or closing, and ask him which.**
   He can also ask for a change to the edit.
3. **Read the PR again right before you act on his answer.**
   The sync adds later edits to the same PR, so when it holds more than he has seen, show him the new part and ask again.
4. **Carry out his answer.**
   - **Merge:** run the `ship-plugin` skill on the PR.
   - **Close:** do CLEAR's close.
   - **Change it:** hand the change off per worker-core §3, as a commit on the PR's branch, then return to step 1.
     The commit is made in a clone other than `~/claude-config`, whose local edit branch is the sync's record of what the live files hold.

## CLEAR
The item is cleared once its PR is merged or closed, which waits for Russell's answer.
A session that stands down for another one, or whose step a mode parks, leaves the PR open and closes with `close-session.py --pause`: a paused session holds the PR, so no second one opens on it.

To close:
1. `gh pr close <number> --delete-branch -R <owner/repo>`.
   `-R` keeps the local edit branch, which the sync needs to take the edit back out.
2. Run the `ship-plugin` skill's `ship.py --sync-only` on the computer the PR's title names, adding `--host <host>` when that is another computer.
   The host is that computer's `host` in the `computers:` block of `drainer-local/config.md`.
3. Tell Russell the edit is out once the sync finishes without an `ERR` line.
   When the computer can't be reached, tell him the edit comes out there at its next background sync.

## JUNK-LEARNING
N/A - every item is an edit to Russell's own config.

## DRAFT-MODE
N/A - nothing here is a message to anyone.
