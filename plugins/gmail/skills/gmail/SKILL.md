---
name: gmail
description: "Gmail and Google Workspace mail without a browser. Use to list, read, archive, draft, react, or manage Gmail filters."
---

# Gmail - Personal/Workspace Mail via the Gmail REST API (OAuth)

**A native `mcp__claude_ai_Gmail__*` connector (Claude's built-in Gmail integration) may also be
connected to this same mailbox** - for the ISC account (`russ@innersourcecommons.org`), it is. That
connector has no signature handling and no way to delete a draft it created. **Always draft and reply
through this skill's `gmail.js`, never the native connector** - `GMAIL_SIGNATURE_HTML` places the
signature correctly (after the body, before the quoted original) on every `--reply`/`--reply-all`/`--draft-new`, and
`--delete-draft` cleans up a stray or superseded draft. Reach for the native connector only for
read-only lookups this skill doesn't cover (e.g. `search_threads` across accounts this skill isn't
configured for) - never for staging a draft on an account this skill already serves.

Read and write a Gmail or Google Workspace mailbox through the **Gmail REST API** over **OAuth**. One
sign-in authorizes everything the skill does - reading, archiving, staging and sending drafts, and
managing filters. Built on:

- **`googleapis`** - the Gmail REST client (messages list/get/modify, drafts create/send/delete, labels).
- **`mailparser`** - parses a fetched message's RFC822 source into headers + text/html + attachments.
- **`nodemailer`** (MailComposer) - builds the outgoing RFC822 MIME for drafts (reply and new). No SMTP
  transport: the built MIME is handed to the API as the draft's `raw`.
- **`marked`** - renders the Markdown `--body-file` to HTML.

**Why the REST API:** it exposes threads, labels, and drafts (create/update/delete) as first-class
resources, returns structured JSON, and threads a reply natively. Auth is a single OAuth token, shared
with `filters.js`, that auto-refreshes - nothing to re-enter after the one-time consent.

## Setup (per machine, one-time)

1. **Install deps** (idempotent): `node <skill>/scripts/setup.js` - installs googleapis / mailparser /
   nodemailer / marked / google-auth-library to `~/.claude/gmail/node_modules` so any copy of the script
   resolves them.
2. **Google Cloud OAuth client** - in a Google Cloud project with the **Gmail API** enabled, create an
   OAuth client of type **Desktop app** (a desktop client allows the loopback redirect this flow uses
   without pre-registering a URI). Capture its id/secret into env vars (never a file):
   `GMAIL_OAUTH_CLIENT_ID`, `GMAIL_OAUTH_CLIENT_SECRET`.
3. **One-time sign-in** - `node <skill>/scripts/gmail-auth.js`, driven via **browser-chauffeur**: it
   prints an `AUTH_URL:` line, serves `http://localhost:8710/callback`, and on consent exchanges the code
   and caches the token to `~/.claude/gmail/oauth-token.json` (machine-local). Approve consent as the
   intended account - for ISC that's the Workspace account `russ@innersourcecommons.org`. The consent
   screen grants three scopes at once: `gmail.modify` (read + label), `gmail.compose` (drafts + send),
   and `gmail.settings.basic` (filters). After this, `gmail.js` and `filters.js` both run silently (the
   client auto-refreshes the access token). This is the **default account**; further mailboxes are served
   with `--account` - see **Accounts** below.
4. **Optional signature** - set `GMAIL_SIGNATURE_HTML` to an HTML snippet (e.g.
   `Name<br>Title<br><a href="...">...</a>`) and `--draft-new`/`--reply`/`--reply-all` append it to every staged draft
   automatically. Set it once from whatever your Gmail signature says, and update it by hand if that
   changes. **When `GMAIL_SIGNATURE_HTML` is set, the `--body-file` content must end on its last
   substantive sentence - never add a name/sign-off line of your own (`Russ`, `Thanks, Russ`, etc.).**
   The auto-appended block already names the sender, so a sign-off line above it duplicates the name and
   is the single most common mistake when staging a draft here - check the last line of every
   `--body-file` against this before running `--reply`/`--reply-all`/`--draft-new`.

**Secrets stay machine-local.** The plugin code is shared via the marketplace; `GMAIL_OAUTH_CLIENT_ID` /
`GMAIL_OAUTH_CLIENT_SECRET` / `GMAIL_SIGNATURE_HTML` are per-machine, and the cached token lives only on
the machine that signed in - so the mailbox is only reachable (and signed the same way) where you've set
them up.

**A second, narrower credential pair - `GMAIL_ADDRESS` / `GMAIL_APP_PASSWORD` - backs one IMAP-only listing
path used by the drainer's poller.** (See the drainer plugin's `gmail-adapter.py` file-header comment for
why REST alone won't do.) `--list-inbox-imap` (below) runs that recurring scan over IMAP with a Google App
Password instead, which carries no comparable quota - every other operation (compose, send, draft, archive,
single-message fetch, interactive `--list-inbox`) stays on the REST/OAuth path and is unaffected. Set up a
Google App Password (Google Account → Security → 2-Step Verification → App Passwords; requires 2SV enabled
on the account) only if you want the drainer's polling to run over IMAP - everything else in this skill
works with just the OAuth setup above.

## Accounts

`--account=<name>` on any `gmail.js`/`filters.js` command acts on another signed-in mailbox instead of the default one.
The repo that uses this skill records which account names exist and whose mailbox each one is.
Add an account with `node <skill>/scripts/gmail-auth.js --account=<name> --expect-email=<address>`.
A named account reads its own `GMAIL_OAUTH_CLIENT_ID_<NAME>` / `GMAIL_OAUTH_CLIENT_SECRET_<NAME>` and `GMAIL_SIGNATURE_HTML_<NAME>`, where `<NAME>` is the account name in uppercase with hyphens as underscores (`--account=work-2` reads `GMAIL_OAUTH_CLIENT_ID_WORK_2`).
Without its own client pair it uses the shared `GMAIL_OAUTH_CLIENT_ID` / `GMAIL_OAUTH_CLIENT_SECRET`, and without its own signature its drafts carry none.

## Scripts

Under `scripts/` (run with `node`):

- **`gmail.js`**
  - Auth glance: `node gmail.js --check` (signs in, reports inbox count; non-zero exit on auth failure)
  - List inbox: `node gmail.js --list-inbox [--top=50] [--json]` (newest-first; `--json` emits a
    structured array for scripts - each item has the RFC822 Message-ID as `id`, plus `uid` (Gmail's
    internal message id), `threadId` (the hex id `--thread` takes), `subject`, `from`, `fromAddress`,
    `fromMe`, `toMe`, `received`, `isRead`, `isDraft`)
  - List inbox via IMAP: `node gmail.js --list-inbox-imap [--top=50] [--json]` (identical output shape to
    `--list-inbox` above, fetched over IMAP instead of REST - see the credential-pair note above for why.
    Reach for it yourself only if you're deliberately avoiding the REST quota for a bulk listing.)
  - List sent: `node gmail.js --list-sent [--top=50] [--json]` (sent mail, newest-first; same output
    format as `--list-inbox`)
  - Sent since: `node gmail.js --sent-since=<YYYY-MM-DD> [--json]` (every message sent on or after that
    day, oldest first, with its Message-ID, thread id, In-Reply-To / References chain, recipients, and
    plain-text body; runs over IMAP with the same credential pair as `--list-inbox-imap`, default account
    only; read by the send-confidence outcome sweep)
  - Search: `node gmail.js --search=<query> [--folder=all|inbox|sent] [--top=50] [--json]` (`--query` is
    Gmail's own search syntax - matches headers + body; `--folder` defaults to `all` (All Mail, covering
    both inbox and sent); results newest-first. Use this to check whether a reply was sent to a contact
    before concluding a thread is unresponded.)
    A result can be an unsent draft (`isDraft: true` in `--json`), which carries `fromMe: true` and a date, as sent mail does.
    Confirm a reply was sent by finding it in a message that has `isDraft: false`.
    Both sign-in-code lookups (browser-chauffeur **Email-delivered MFA codes**) start from `in:anywhere -in:sent -in:drafts newer_than:1h`, which reaches Spam as well as All Mail: alone for the arrivals list, or with the site's name as words appended for the name search.
  - Show one: `node gmail.js --show=<message-id>` (`<message-id>` is the Message-ID header, with the
    angle brackets, e.g. `<abc@mail.gmail.com>`)
  - Save attachments: `node gmail.js --save-attachments=<message-id> [--content-only] [--out-dir=<dir>] [--name=<substring>]`
    (writes each attachment to `<dir>`, default cwd, and prints one `Saved <path>` line per file;
    `--content-only` saves what `--show` names, leaving out signature icons; `--name` keeps only filenames
    containing the substring; works with `--account=<name>`)
  - Envelope-auth headers: `node gmail.js --auth=<message-id>` (JSON with the message's
    `Authentication-Results` and `Received-SPF` values - the SPF/DKIM/DMARC provenance Gmail stamped on
    arrival, which the `From:` line can't give; read by the drainer's security screen; also any
    `List-Unsubscribe` values, the bulk-mail marker)
  - Thread: `node gmail.js --thread=<threadId> [--json]` (every message in one thread, oldest first, with
    `fromMe`, the send time, and `isDraft`; `<threadId>` is the hex `threadId` the listings return.
    Read by the drainer's acknowledgement sweep)
  - List drafts: `node gmail.js --list-drafts [--top=30]` (each with its `draft-id`)
  - Show a draft: `node gmail.js --show-draft=<draft-id> [--out-dir=<dir>]` - the draft as it stands in Drafts, edits made in Gmail included: headers, each inline image and attachment, and the HTML body.
    `--out-dir` saves those files there.
  - Draft reply (never sends): `node gmail.js --reply-all --message-id=<id> --body-file=reply.md`
    (stages a threaded draft with In-Reply-To/References set + the quoted original).
    The reply goes to everyone on the message, and `--reply` is the same command.
    For a message meant for the sender alone, use `--reply --sender-only`: it goes to the sender of the message `<id>` names (its `Reply-To` when it has one), threading off that message.
    Each reply prints the draft's `to:` and `cc:`.
    `<id>` is looked up across **All Mail**, and a reply to everyone then resolves that message's thread and threads
    off the **newest non-draft, non-emoji-reaction message in it**, printing which one it chose (subject,
    sender, send time in Central). A search shows only the messages that match it, so a
    correspondent-filtered `--search` hides later replies (including the user's own); that
    `<id>` comes from `--thread=<threadId>` (oldest first, newest last) or from this resolution. Read the printed "threading off" line before reviewing the
    draft. `--exact-message` threads off the given id as-is.
    When the chosen message is the user's own, the reply keeps its recipients (To/CC)
    instead of addressing back to the user (`--sender-only` keeps its To alone).
    Gmail emoji-reaction emails (a bare 👍/❤️ sent via Gmail's in-app reaction feature) are skipped
    automatically: Gmail shows them blank when opened, so a reply threaded off one looks empty.
  - **`--body-file` is Markdown** - write the body in Markdown (`**bold**`, `[text](url)`, paragraphs,
    lists) and the script converts it to HTML via `marked`. HTML tags in the source pass through
    unchanged. The draft carries that HTML as its body, so a `[text](url)` link reaches the reader as
    a clickable anchor - write links that way, on descriptive text. The draft also carries a
    plain-text alternative, derived from the HTML, for text-only clients, with each link's URL kept as
    `text (url)`.
    A table needs a header row, a separator row (`|---|---|--:|`), and a pipe at both ends of every row.
    Loose `a | b | c` lines render as run-on text, and the script warns on stderr when it sees them.
    Every rendered table gets black grid lines (1px solid #000 on the table and each header and data cell, with cell padding) added as inline styles, because Gmail ignores stylesheets.
    A plain Markdown table in the body file is enough; hand-written inline borders are unnecessary.
    **If `GMAIL_SIGNATURE_HTML` is set (see Setup step 4), stop at the last content
    sentence - no sign-off line.**
  - **`--no-quote` (with `--reply` / `--reply-all`)** - suppress the auto-appended quoted original while keeping the
    thread's In-Reply-To/References headers. Use it for an **interleaved reply**: the `--body-file`
    supplies its own quote (the sender's text in styled `<blockquote>`s) with responses spliced between
    their points, instead of a single clean quote at the bottom. Without it, a reply always appends
    the full quoted original.
  - **`--subject="<text>"` (with `--reply` / `--reply-all`)** - set the reply's subject to the given text; the default is `Re: <original subject>`.
    Use it when the reply starts a related topic that the original subject no longer describes, in the form `--subject="<new topic> (was: <original subject>)"`.
  - **Images placed in the body (with `--reply` / `--reply-all` / `--draft-new`)** - write `![alt](photo.jpg)` in the body file where the picture belongs, and it is embedded in the message body at that spot.
    A relative path resolves against the body file's folder, and a path with spaces goes in angle brackets, `![alt](<my photo.jpg>)`.
    For a set width, write raw HTML instead: `<img src="photo.jpg" width="400" alt="...">`.
  - **`--inline=<img[,img]>` (with `--reply` / `--reply-all` / `--draft-new`)** - embed image files in the message body via `cid:` references, placed after the body text, so they render inline rather than as a bottom-of-message attachment.
    Images render at about half the message width by default; add `--inline-width=<css width>` (any CSS width) when a screenshot needs more room to be readable.
    `--inline` combines with `--attach` for regular files.
    **Default to `--inline` for illustrative screenshots** - a screenshot that illustrates or proves a point the body text is making belongs next to that point.
  - **`--to=<addr>` (with `--reply` / `--reply-all`)** - override the computed recipient, for threading a reply off a no-reply relay whose real correspondent is in `Reply-To` (e.g. a Google "shared a file" notification) so the reply reaches the person, not the no-reply box.
  - **`--exclude=<addr[,addr]>` (with `--reply` / `--reply-all`)** - remove those addresses from the computed To and CC, so the reply leaves those people off.
    Matching is case-insensitive and uses the bare address, ignoring any display name.
  - **`--bcc=<addr[,addr]>` (with `--reply` / `--reply-all` / `--draft-new`)** - put those addresses on BCC.
    On a reply they also come off the computed To and CC.
    For the email hand-off in `document-authoring:message-rules`' **When someone hands you off to a third party** (`situations/outreach-and-introductions.md`), pass `--to=<new contact> --bcc=<introducer>`.
  - Draft new (never sends): `node gmail.js --draft-new --to="a@x,b@y" --subject="..." --body-file=msg.md [--cc=c@z] [--bcc=d@w]`
    (`--reply`, `--reply-all`, and `--draft-new` each print a `draft-id:` line - the staged draft's id. That id
    is what `--send-draft` and `--delete-draft` take. A reply also replaces any prior draft on the same
    thread, so after a reply the thread carries only that one draft.
    Each staged file prints an `attachment: <path>` line, an inline image marked `(inline)`.
    The reply presenting a draft with `--attach` files or inline images sends those files to Russ, per `document-authoring:writing-flow`'s **Stage** step.)
  - React to a message (never sends): `node gmail.js --react=<message-id> [--emoji=❤️] [--exclude=<addr[,addr]>] [--json]`
    stages a Gmail emoji reaction to that message as a draft and prints its `draft-id`, which `--send-draft` takes.
    To react, follow `document-authoring`'s `send-confidence.md`, **Reactions**, which says when to run this command directly.
    The emoji defaults to 👍.
    When to acknowledge with a reaction is `message-rules`' **Acknowledge with the channel's native 👍 reaction** rule.
    A Gmail recipient sees it as the same "👍 1" chip on their message that Gmail's own reaction button produces.
    Outlook shows the fallback, a normal email with a large emoji, "`<name>` reacted via Gmail", and the quoted original.
    In the sending account's own Gmail the thread shows that same fallback as a separate message, because Gmail folds only reactions made in its own UI into the emoji chip there.
    It reacts to the exact message given and goes to its sender plus its other To and Cc recipients (`--exclude` drops some).
    A reaction draft goes out through `--send-draft` alone, because Gmail's compose window rebuilds the message on Send and drops the reaction part.
    Staging it leaves any other draft on the thread alone, but a later reply on that thread replaces the staged reaction, so send the reaction before staging a reply.
  - Send a staged draft (REAL SEND): `node gmail.js --send-draft --draft-id=<draft-id>`
    (sends that one draft and removes it from Drafts; Gmail files the copy in Sent).
    Run it only as **Sending** below allows.
  - Archive one (reversible): `node gmail.js --archive=<message-id>` (removes the message from the inbox,
    keeps it in **All Mail** - the way mail is cleared: handled and out of the inbox, never discarded)
  - Delete a draft: `node gmail.js --delete-draft=<draft-id>` (discards a staged draft that's no
    longer wanted - e.g. the outreach it belonged to was abandoned. Takes the same `draft-id` that
    `--reply`/`--reply-all`/`--draft-new` printed when it was staged. Drafts have no other home, so this isn't
    recoverable the way `--archive` is - only delete a draft once its underlying card/thread is truly
    closed out, not as a routine cleanup step.)

## Sending

Whether a staged draft may go out is `document-authoring:document-authoring`'s **When a message sends**; load that skill before sending.
To send one:

1. Re-show Russ the exact draft text that will go out (or confirm he just saw it).
2. Run `node gmail.js --send-draft --draft-id=<draft-id>` with the id from the latest staging of the draft he approved, since a reply replaces prior drafts on the thread.

## Filter management

Managing Gmail **filters** runs through the same OAuth token, using the `gmail.settings.basic` scope
granted at sign-in. This makes Gmail a peer of Outlook, whose rules are managed programmatically through
`ms-graph`'s `mail.js`.

Use the **`mail-filters`** skill to choose *what* a filter should match (the phrase-selection craft and
the master `-from:` fence); use these commands to *create* it.

### Commands - `filters.js`

- **List filters:** `node filters.js --list-filters [--json]` - every filter with its `criteria.query`
  and action; `--json` emits the raw array (each item carries its `id`).
- **Create a filter:**
  `node filters.js --create-filter --query='subject:("A" OR "B") -from:(gmail.com OR outlook.com)' --archive [--mark-read]` -
  `--query` is the raw Gmail search, so OR-lists and the `-from:` fence work verbatim. `--archive`
  removes the `INBOX` label (Skip the Inbox); `--mark-read` also removes `UNREAD`; `--trash` routes to
  Trash instead. `--name` is an optional human label for output only.
- **Append a phrase to a bucket:**
  `node filters.js --append-filter=<id> --add-subject='"C" OR "D"'` (splices inside the `subject:(…)`
  group), `--add-body='"E"'` (splices inside the leading `(…)` group), or `--add='"F"'` (appends
  ` OR "F"` at top level). This is the everyday "add to the right bucket" op.
- **Delete a filter:** `node filters.js --delete-filter=<id>` - reversible: re-create it with
  `--create-filter`. It does not touch mail the filter already archived.

**Gmail filters are anonymous** - identified server-side by `id` + criteria, never a name; read the id
from `--list-filters`. And they **can't be edited in place**, so `--append-filter` reads the query,
splices the addition, **deletes** the old filter, and **creates** a new one - meaning the **id changes**.
The command reports the new id.

## Auth-error handling

`--check` is the cheap glance. An `insufficient permission` / `invalid_grant` / "Not signed in" error
means the cached token lacks the needed scopes (e.g. after a scope change) or the refresh token was
revoked or expired - re-run the one-time sign-in: `node scripts/gmail-auth.js` via browser-chauffeur.
If Google declines to return a refresh token, revoke prior access at
`https://myaccount.google.com/permissions` first, then re-run so a fresh one is issued.

## Notes

- The load-bearing identifier for a **message** is the **Message-ID header** (`id` in `--json`): pass it
  to `--show`, `--auth`, `--save-attachments`, `--reply`, `--reply-all`, `--react`, and `--archive`. It's resolved to Gmail's internal id via an
  `rfc822msgid:` search across All Mail, so it works whether the message is in the inbox, archived, or
  sent.
- The load-bearing identifier for a **draft** is the **draft-id** that `--reply` / `--reply-all` / `--react` / `--draft-new` / `--list-drafts` print:
  pass it to `--show-draft`, `--send-draft`, and `--delete-draft`.
- Drafts (`--reply` / `--reply-all` / `--react` / `--draft-new`) land in **Drafts**.
  They go out through `--send-draft` (see **Sending**), or Russ reviews and sends a reply or new draft in Gmail himself.
