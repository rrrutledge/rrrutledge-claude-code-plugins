---
name: teams
description: Read and send Microsoft Teams chats and watched-team channels via the Teams internal REST services - fast, no DOM hydration. Use to list unread DMs / group chats / meeting chats / watched-team channels, read a conversation's recent messages, or send a message when document-authoring's send rule allows. Tokens are sniffed once from the live Teams web session (CDP). Mark-read and reply drafting are browser-driven (drainer worker + message-draft skill).
---

# Teams - Read & send in chats and watched-team channels via the internal REST services

Work a Teams account directly over the **Teams internal services that Teams web itself uses** (on the
`teams.cloud.microsoft` origin) - listing unread conversations and reading a chat's messages become
single ~1 s HTTP calls, with no 20–30 s browser hydrate and no opening each conversation. This is the
read transport for the drainer **teams** provider.

**This skill reads and sends; clearing and drafting live elsewhere.**
`send` posts a message to another person, and **Sending** below covers when it may run.
Marking a conversation read is **browser-driven** (the drainer worker opens it in Teams web via browser-chauffeur - the authoritative `isRead` flips only on a real open, not via any replayable HTTP call).
Composing a reply is the **`message-draft`** skill's `teams` mode (browser, draft-only).

## Auth

`teams-chat.js` calls two Teams internal services, each with its own bearer token:

- **chatsvcagg** (`aud=chatsvcagg.teams.microsoft.com`) - the chat **aggregator**; source of truth for
  per-chat `isRead` / `isMuted`, member names, and last-message preview (DMs, group chats, meeting chats).
- **chatsvc / IC3** (`aud=ic3.teams.office.com`) - lists the watched team's channels, and reads and
  sends a conversation's messages.

Both tokens are **sniffed over CDP** (port 9222) from the live Teams web session and cached together at
`~/.claude/drainer/teams-ic3-token.json` with their real JWT expiries; the script auto-re-sniffs on
expiry or any 401. The one-time sniff needs `playwright` (the drainer adapter exports
`NODE_PATH=<repo>/node_modules` so it resolves); once cached, reads run with no browser.

**Why not Microsoft Graph:** the new Teams 2.0 web build (`teams.cloud.microsoft`) never calls
`graph.microsoft.com` for chat - a live sniff presents no graph token - so `/me/chats` is unreachable.
These internal services are what Teams web actually hits.

## Config (environment variables)

Defaults suit Russell's setup; override for another account/team:

- **`DRAINER_TEAMS_WATCHED_TEAM_ID`** - the watched team's space id (only this team's channels surface;
  every other team's channels are intentionally ignored as noise).
- **`DRAINER_TEAMS_WATCHED_TEAM_NAME`** - display name for that team.
- **`DRAINER_SELF_NAME`** - your display name (used to label 1:1 / group chats by the other member[s]).

## Scripts

Under `scripts/` (run with `node`):

- **`teams-chat.js`**
  - Auth glance: `node teams-chat.js token [--force]` - ensure/refresh the cached tokens; prints
    `Tokens OK ✅` with expiries (non-zero exit on a missing-token sniff failure).
  - List unread: `node teams-chat.js enumerate --unread [--top 40]` - unread **chats** (DMs, group
    chats, meeting chats) from the aggregator's authoritative `isRead`, plus unread **channels of the
    one watched team**, newest-first. `--json` is implicit (always JSON). Each item carries `id` (the
    conversation id - `messages`/CLEAR need it), `type` (`dm|group|channel|meeting`), `label`, `unread`,
    `muted`, `fromMe`, `lastMessage` {`id`,`from`,`time`,`preview`}, `lastMessageId`, `deepLink`.
  - Read one: `node teams-chat.js messages <convId> [--top 20]` - recent messages newest-first; each has
    `id`, `from`, `time`, `messageType`, `text` (plain), `html`, `deepLink` (per-message Teams link).
  - Send (REAL SEND): `node teams-chat.js send <convId> --body-file <file> [--html]` - posts the file's
    text to the conversation and prints the new message's `id` and `time`.
    A plain body goes out as written, line breaks kept.
    `--html` posts the file as raw HTML, which is how a message carries an `<a href="...">` link.
    A message with an @-mention goes out from the composer, because `send` posts no mention data.
    Run it only as **Sending** below allows.

## Sending

Whether a message may go out is `document-authoring:document-authoring`'s **When a message sends**; load that skill before sending.
`send` posts the file it is handed, and the writing-review gate blocks a `--body-file` whose bytes have no fresh receipt.

**The terminal preview is the review surface for a direct send, and it shows a body that has passed `writing-review`.**
Before printing it:

1. Put the message in a file: the one `message-draft`'s `teams` mode staged from, or an `--html` version of it when the message carries links.
2. Dispatch `writing-review` on that file and apply its findings until it converges.
   Mint its receipt unless a fresh receipt for those exact bytes already exists from staging.
3. Print the exact message in the terminal.

When Russ says to send, run `send` on that file with the conversation id from the captured item or `enumerate`.
When he wants changes, he edits the composer draft and sends it in Teams himself.

## Notes

- **Unread is the aggregator's `isRead`, not the IC3 consumptionhorizon.** A chat can have its horizon
  caught up yet still be unread; chat unread comes only from the aggregator. Watched-team channels (which
  expose no clean aggregator `isRead`) use the new-message-past-read-horizon heuristic.
- When a conversation has more than one unread message, read its full unread history with
  `messages <convId> --top <unread>` before triaging - the `lastMessage.preview` is only the final message.
- **Mark-read is browser-driven** (drainer worker). Replies are staged through the
  `message-draft` skill's `teams` mode (Shift+Enter for newlines; never a bare Enter, which sends).
