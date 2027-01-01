---
name: slack
description: "Slack via Web API, no browser. Use to list unread, read, mark read, or send a reviewed message."
---

# Slack — Read/Mark a Workspace via the Web API

Read and clear a Slack workspace directly over the **Slack Web API** with a token call — no browser. Zero
npm dependencies: `slack.js` uses Node's built-in `fetch` (Node 18+).

**This skill reads unread items, advances read cursors, and saves drafts; `--send-draft`, `--send`, and `--react` reach another person.**
Composing a reply is the **`message-draft`** skill's `slack` mode: it authors and reviews the body, then stages it with this skill's `--create-draft` and leaves it unsent for Russ to review in his own Slack.
**Sending** below covers when they may run.

## Auth

`slack.js` calls the Web API with a token, sent as a Bearer header plus a companion `d` session cookie.
The cookie is required for a browser-issued `xoxc` user token (which is `invalid_auth` without it) and for
the `client.*` endpoints; a bot/app token that doesn't need a cookie can set it to any non-empty value. A
user token is what lets the poller read unread DMs and mentions the way the account-holder sees them.

Set three environment variables (never in a file):

- **`SLACK_BOT_TOKEN`** — the Slack API token (for a personal user token, the `xoxc-` value).
- **`SLACK_COOKIE_D`** — the `d` session cookie value (the `xoxd-…` companion to an `xoxc` token).
  On a device-bound browser session the stored value is `<d>; dbd=<dbd>`, everything that follows `d=` in the Cookie header.
- **`SLACK_TEAM_ID`** — the workspace's team id.

**Secrets stay machine-local.**
The plugin code is shared via the marketplace; the token/cookie are per-machine, so the workspace is only reachable where you've set them.

For first setup of a browser-issued pair, the token is `localStorage.localConfig_v2.teams[<teamId>].token` and the cookies are under DevTools → Application → Cookies.
An error containing `auto-refresh did not fix it` names what to do in parentheses.

## Scripts

Under `scripts/` (run with `node`):

- **`slack.js`**
  - Auth glance: `node slack.js --check` (calls `auth.test`; prints the signed-in user/team; non-zero
    exit on auth failure)
  - List unread: `node slack.js --list-unread [--top=50] [--json]` - unread **DMs**, **group DMs**, **unread channel messages (one item per channel, @-mentions of you included)**, and **unread replies in subscribed threads**, newest-first.
    **Muted conversations are skipped** (muting is the user's "stop").
    `--skip-posts='["<user id>:<text prefix>"]'` also leaves out that user's messages starting with the prefix; under `--json`, a conversation holding only those is a bare entry with `skipped: true`.
    `--json` emits a structured array; each item other than a `skipped` one carries `id` (`<channel>:<ts>`), `channel`, `channelType` (`im`/`mpim`/`channel`/`thread`), `ts`, `threadTs` (set for thread items), `from`, `fromId`, `subject`, `channelName`, `received` (ISO), `preview`, `unreadCount`.
    Channel items: `subject` is `"@mention in #name"` when the unread messages mention you, with `from` the last person who mentioned you, else `"Unread in #name"`.
  - Show one: `node slack.js --show --channel=<C> --ts=<ts> [--thread-ts=<tts>] [--json]` — the message
    text plus a `chat.getPermalink` url. Pass `--thread-ts` to read a threaded reply. `--json` emits
    `{channel,ts,threadTs,from,fromId,isMe,received,text,permalink,files}`, with `isMe` as in History.
    Each file the message carries prints as an `[Attachment: <name> (<mimetype>)] <permalink>` line after its text, and a closing line gives the `--save-files` command that saves them.
  - Save files: `node slack.js --save-files --channel=<C> --ts=<ts> [--thread-ts=<tts>] --out-dir=<dir> [--json]` - downloads every file the message carries into `<dir>` and prints each saved path, or why a file wasn't saved.
    Open each saved image before judging or answering the message, reading it inside a subagent so the image stays out of the session's context.
  - Sent since: `node slack.js --sent-since=<YYYY-MM-DD> [--json]` - every message you posted on or
    after that day, oldest first, from `search.messages` `from:me`: channel, ts, threadTs, send time, and
    the raw mrkdwn text.
    Read by the send-confidence outcome sweep.
  - Search: `node slack.js --search=<query> [--top=20] [--top-level] [--json]` - `search.messages` across every DM, group DM, and channel you can read, newest first.
    Takes Slack's search syntax.
    `--top-level` keeps the hits posted at a conversation's top level.
  - **Mentions in what these commands print.**
    Run `--resolve-name=<id>` on a raw chip like `<@U040TBXNFJT>` before saying who it is, and when that also returns only the id, report the id as unknown.
  - History: `node slack.js --history --channel=<C> [--thread-ts=<tts> | --with-threads] [--limit=50] [--json]` — recent
    messages, oldest first: a whole thread (`conversations.replies`) when `--thread-ts` is given, else
    the channel/DM/group-DM timeline (`conversations.history`). Use this for a situational check — a
    captured item's `url`/`ts` points at one message, not the whole conversation, so pull the history
    around it to see anything posted after capture, in either direction (the contact's reply, or your
    own follow-up). `--json` emits an array of `{ts,threadTs,replyCount,from,fromId,isMe,received,text,files}`,
    where `isMe` marks a message you posted.
    Each message's files print as Show one's `[Attachment: …]` lines.
    Each message lists its reactions, yours marked (`reactions` in `--json`, as `{name,mine}`).
    `--with-threads` puts every reply of each timeline message under it.
  - Read cursor: `node slack.js --read-cursor --channel=<C> [--thread-ts=<tts>] [--json]` - your `last_read`
    ts on the conversation, plus on the thread when `--thread-ts` is given.
    Read-only.
  - React: `node slack.js --react --channel=<C> --ts=<ts> --emoji=<name>` - `reactions.add`; emoji name without colons.
    Reversible with `--unreact`.
    It reaches another person, so run it only as **Sending** below allows.
  - Unreact: `node slack.js --unreact --channel=<C> --ts=<ts> --emoji=<name>` - `reactions.remove`; takes off the reaction `--react` added.
  - Mark read: `node slack.js --mark --channel=<C> --ts=<ts> [--thread-ts=<tts>]` — `conversations.mark`
    up to `<ts>`, or `subscriptions.thread.mark` when `--thread-ts` is given (the conversation/thread's
    "gone"; reversible — re-reading re-surfaces it, never deletes).
  - Send (REAL SEND): `node slack.js --send --channel=<C> --body-file=<file> [--thread-ts=<tts> [--broadcast]] [--file=<path>[,<path>...]]` -
    `chat.postMessage` of the reviewed body as the signed-in user (or, with `--file`, the upload-and-caption
    flow below), then prints the sent message's permalink.
    Pass `--thread-ts` to reply inside a thread; omit it to post a top-level message (a DM, group DM, or channel message).
    The body is **Slack mrkdwn**: a link is `<url|anchor text>` and a mention is `<@U…>`.
    `--body-file` (never an inline body) is what lets the writing-review gate read and receipt the exact bytes that go out.
    Run it only as **Sending** below allows.
    **Mentions:** a person's mention id is the `fromId` of a message they wrote (printed as `<@U…>` after their name by `--show` and `--history`), or the user id `--find-dm` prints after their name.
    A channel's id comes from `--find-channel`.
    Add `--file=<path>` to attach local files, comma-separated for several (`--file=a.png,b.png`).
    It uploads each file via `files.getUploadURLExternal`, then one `files.completeUploadExternal` call posts
    them all as a single message with the `--body-file` text as the caption.
    Same gate, same **Sending** rule - `--file` only changes how the reviewed body reaches Slack.
    Add `--broadcast` to a `--thread-ts` reply to tick "Also send to #channel" (`reply_broadcast=true`).
    It does not combine with `--file`.
    A plain-text send marks the conversation read up to the sent message.
    Add `--keep-unread` to leave it exactly as unread as it was: the send reads the read cursors before and
    after the post and puts back any the post moved, so a reply leaves the person's still-unhandled message unread.
    When the message went out but a cursor couldn't be put back, it exits 3: tell Russ the conversation may now read as read.
    `--json` prints `{channel,ts,permalink,cursor}`, where `cursor` reports the before/after values and what was restored.
  - List drafts: `node slack.js --list-drafts [--channel=<C>] [--thread-ts=<tts>] [--json]` - the active
    (unsent, undeleted) drafts on Slack's server, optionally only those addressed to one conversation or thread.
    This server list is what the user's own Slack syncs from, so it is where a staged draft's text is read back.
    `--json` also carries each draft's rich_text `blocks`, with the link URLs and styles the `text` leaves out.
    Each draft lists its attached files by name (`files` in `--json`, `[Attachment: ...]` lines otherwise).
  - Create a draft: `node slack.js --create-draft --channel=<C> --body-file=<file> [--thread-ts=<tts> [--broadcast]] [--replace] [--file=<path>[,<path>...]]` -
    saves the reviewed body as an unsent draft in that conversation, under **Drafts & sent** for Russ to
    review.
    It reaches no one.
    The Send mrkdwn (`<url|anchor text>`, `<@U…>`) becomes real links and mentions; `<#C…>`, `<#G…>` (a private channel or group), `<!here>`, and `<!channel>` do too.
    The staged draft shows the channel name.
    After saving, `--create-draft` re-reads the draft and, when any raw `<#…>`, `<@…>`, or bare channel/user id is still in its text outside code, deletes it and fails instead of reporting success; `--list-drafts` flags such a draft with a `!! RAW` line (`rawTokens` in `--json`).
    `*bold*`, `_italic_`, `~strike~`, `` `code` ``, and `:name:` emoji (custom ones included) render in the draft.
    So do `>` quote lines, `>>>`, and ``` code blocks.
    The writing-review gate requires a receipt on `--body-file`, the same as any other stage.
    Add `--broadcast` to a `--thread-ts` draft to stage the reply with "Also send to #channel" ticked; `--list-drafts` shows it as `+channel` (`broadcast: true` in `--json`).
    Slack keeps one draft per conversation and one per thread, so a second create fails with `attached_draft_exists`.
    Pass `--replace` to delete the existing draft and stage the new one in its place.
    Add `--file=<path>` to attach local files to the draft, comma-separated for several.
    The files stay private to Russ until he sends the draft.
    The draft shows the files under **Drafts & sent** and in the conversation's composer.
    The reply presenting the draft sends those files to Russell, per `document-authoring:writing-flow`'s **Stage** step.
  - Delete a draft: `node slack.js --delete-draft=<draft id>` - removes one unsent draft found via `--list-drafts`.
    It reaches no one.
  - Send a draft (REAL SEND): `node slack.js --send-draft=<draft id> --channel=<C> [--thread-ts=<tts>] [--keep-unread] [--json]` - posts the staged draft as it stands, Russ's edits in Slack included, to the draft's own conversation, thread, and broadcast setting, then deletes the draft.
    `--channel` and `--thread-ts` are the target it was staged for; a draft addressed anywhere else is refused.
    The draft was gated when `--create-draft` staged it, so this command takes no body file, like `gmail.js --send-draft`.
    An id no longer active exits 2 and posts nothing: `gone` when the conversation holds no draft, `stale` with the `current` draft id when it holds another one.
    It also refuses a scheduled message, a draft with more than one destination, and a draft carrying files.
    `--keep-unread` works as for Send.
    `--json` prints Send's fields plus `status`, `draftDeleted`, and `text`, the plain text posted.
    Run it only as **Sending** below allows.
  - Open a DM by user ID: `node slack.js --open-dm=<user ID> [--existing] [--json]` - `conversations.open` on a Slack
    user ID you already have, printing the DM channel id.
    `--existing` only looks up a DM that is already there, and prints an empty id when there is none.
    Use `--open-dm` over `--find-dm` when you're resolving a batch of known member IDs rather than searching by name.
  - Resolve an id to a name: `node slack.js --resolve-name=<user, usergroup, DM, channel, or group DM id> [--json]` - prints the person's name (a DM gives the other member), the usergroup's `@handle`, or the channel's name, and the id itself when Slack has nothing more.
    For a conversation, `--json` adds its `kind`: `im`, `mpim` (a group DM), `channel`, or `id` when Slack can't say.
  - Find a channel by name: `node slack.js --find-channel=<name fragment> [--json]` - lists every public channel, private channel, and group DM you belong to whose name contains the fragment, each with its id, its name, and whether it is private.
    A group DM's name is Slack's `mpdm-<username>--<username>-1` slug, so find one by a single member's Slack username.
    When several match, read each one's `--history` to pick the right one.

## How it works (Web API endpoints)

- `auth.test` — identity (`--check`, and to learn your own `user_id` for mention detection).
- `users.prefs.get` — the muted-conversation set (`all_notifications_prefs.channels[id].muted`), so muted
  conversations are excluded from `--list-unread`.
- `client.counts` — the unread/mention badge counts across all DMs, group DMs, and channels in one call
  (a Slack **client** endpoint; it needs the `d` cookie).
- `conversations.history` — the unread top-level messages in a conversation since its `last_read`.
- `subscriptions.thread.getView` — subscribed threads with unread replies (each thread keeps its own
  `last_read`, separate from the channel's, so thread replies aren't in `conversations.history`).
- `conversations.replies` — the messages of one thread (for `--show`/`--mark` on a threaded reply).
- `conversations.info` / `users.info` — resolve channel names and sender real-names (cached per run).
- `chat.getPermalink` — a stable web link to one message (the captured item's `url`, and the link `--send`
  and `--send-draft` print for the message just posted).
- `chat.postMessage` - post one message as the signed-in user (`--send`'s reviewed body, or `--send-draft`'s saved draft `blocks`; needs the `d` cookie; `reply_broadcast` for `--broadcast`).
- `files.getUploadURLExternal` / `files.completeUploadExternal` - reserve an upload slot per file, then post
  the uploaded files into the conversation with the reviewed body as their caption (`--send --file=<path>[,<path>...]`).
- `drafts.list` / `drafts.create` / `drafts.delete` - read the server-side draft list, save an unsent draft,
  and delete one (`--list-drafts`, `--create-draft`, `--delete-draft`, `--create-draft --replace`, `--send-draft`).
- `files.info` - name each file a listed draft carries (`--list-drafts`).
- `files.delete` - remove the files a `--create-draft --file` run uploaded when that draft then fails to save.
- `conversations.list` - find a DM that is already open (`--open-dm --existing`).
- `conversations.open` - open or find the existing 1:1 DM for a known user ID (`--open-dm`; also used
  internally by `--find-dm` once it's matched a name to a user).
- `users.conversations` - backs `--find-channel`.
- `conversations.mark` / `subscriptions.thread.mark` — advance the conversation / thread read cursor (CLEAR).

## Answer before a new message

Before a new message goes out, Russell answers whatever is already waiting on him in the conversation the message joins.
This covers a message that starts something new in a DM or group DM, and a channel message addressed to named people, at the top level or in a thread; a reply to the waiting message is itself that answer.

First find the conversation the new message joins.
A post straight into a channel, DM, or group DM joins its top level, the messages posted there before it.
A post in a thread joins that thread.
The top level and each thread are separate conversations, so a message waiting in one leaves a new post in another free to go.

Then the test is the same for either: whether that conversation holds a message, from anyone in it, that calls for Russell's response and that he has yet to answer, read or unread.
Run the check below before authoring the new message.

**A new top-level message in a DM or group DM** starts by draining that conversation's top level now:

    python ~/.claude/drainer/launch-drainer.py --mode poller --repo <drainer project> --channel=<C> --now --resume-me

`--repo` is the project the scheduled DrainerKeeper task drains: the `--repo` value in the output of `schtasks //query //tn DrainerKeeper //xml`.
On a computer with no such task, it is `C:/Users/russe/Dev/rrrutledge/personal-ai-pod`.
Run it in the background, since it can wait several minutes for a running dispatch pass to finish.
When it exits, act on its `on-demand:` line:

- **The drain has nothing for Russell:** the line reads "nothing to drain" or files the item as fyi or junk, so check the history, below.
- **A worker was launched:** the line reads "launched", and that worker resumes this session once its item is done.
  Close this session paused in the same turn, per session-mgr's `resume-on-completion.md`; a "warning" line beside it means the Stop hook won't enforce the pause, so close paused all the same.
- **An open worker holds it:** the line reads "held behind open worker", and that worker already has what is waiting on Russell in this conversation.
  Hand it the resume instruction by the existing-peer path in `resume-on-completion.md`, using the session id the line names, then close paused.
- **A paused worker holds it:** the line reads "held behind paused worker", and that worker closed paused with earlier messages in this conversation unfinished.
  Tell Russell that worker by its title from `claude agents`, with the id beside it, and ask whether to resume it or send the new message anyway.
- **Held or failed for another reason, or no `on-demand:` line at all:** the line or the error names the reason.
  Rerun the command a few minutes later, and tell Russell when a rerun gives the same reason.

**The history check** runs for every new message.
After a drain, it runs once the drain is done, whether the drain had nothing for Russell or a worker has just resumed this session.
Read the conversation the message joins:

- **The top level:** run `--history --with-threads --limit=100` on the channel or DM and read its top-level messages, and each one's thread for Russell's reply to it.
  Also run `--search --top-level --top=100` for the recent messages there of each person the new message is for, to catch one of theirs older than the 100 timeline messages `--history` returned; read the thread of each such hit with `--history --thread-ts=<its ts>` for Russell's reply.
  A top-level message is answered by a later top-level message from Russell or his reply in its thread.
- **A thread:** run `--history --thread-ts=<the thread's root ts> --limit=1000` and read the whole thread.
  A message in it is answered by a later reply from Russell in that thread.

A reaction from Russell answers a message where that is all it calls for.
When a message that calls for his response is unanswered, draft the answer to it first, per `message-draft`'s `slack` mode, and show it to Russell.
Author the new message once he has sent that answer.
When nothing in the conversation is waiting on him, author the new message now.

## Sending

Whether a message or reaction may go out is `document-authoring:document-authoring`'s **When a message sends**; load that skill before sending.
A message goes out from its staged draft:

1. Resolve the target: a DM channel via `--find-dm` (by name) or `--open-dm` (by user ID), a channel via `--find-channel` (by name), or the `channel` (+ `thread-ts`) from the captured item.
2. Stage the body there through `message-draft`'s `slack` mode, keeping the draft id it prints.
3. When Russ says to send, run `--send-draft=<draft id>` with that target's `--channel` and `--thread-ts`, and report the permalink.
   When it reports the draft gone, he already sent or deleted it, so read the conversation's history to see which.
   When it reports it stale, the conversation holds a newer draft: read that one back and show it to him before sending it.
   When it warns the draft is still in Slack, delete it with `--delete-draft` so it can't go out twice.
   When it refuses the draft, tell Russ its error and that the draft is waiting for him in Slack.

A message with `--file` attachments, which `--send-draft` refuses, goes out through `--send`, a direct send that follows `document-authoring`'s **Direct sends**.

## Notes

- The load-bearing identifier is **`<channel>:<ts>`** (the `id` in `--json`): a Slack `ts` is unique per
  message. Pass the `channel`/`ts` (and `threadTs` for a thread item) to `--show` and `--mark`.
- An **item** is one conversation, as listed under `--list-unread` above.
