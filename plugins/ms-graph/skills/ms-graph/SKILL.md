---
name: ms-graph
description: "Personal Microsoft account mail, calendar, contacts, and OneDrive via Graph. Use for any personal Outlook work."
---

# Microsoft Graph - Personal Outlook Mail & Calendar

**Personal vs work - pick the right skill.** This `ms-graph` skill is Russell's **personal**
Microsoft account (consumer Outlook.com) via MSAL + Graph SDK. For the **work** mailbox use the
**`ms-rest`** plugin (Outlook REST API, session-token sniff) - a corporate MSAL app registration is
ruled out there, so it rides the live Outlook-web token instead. Different auth path, different
mailbox.

Read and write a **personal** Outlook.com mailbox, calendar, and contacts directly through the Microsoft Graph REST API, no browser automation. Built on Microsoft's own libraries:

- **`@azure/msal-node`** - handles auth, the token cache, and silent access-token refresh. It owns the refresh token internally; there is no manual refresh handling.
- **`@microsoft/microsoft-graph-client`** - the official Graph request builder.

**Why delegated, not app-only:** personal (consumer) Microsoft accounts don't support app-only tokens for mail/calendar - only delegated. So a one-time interactive sign-in seeds MSAL's cache, and every later call refreshes silently.

## Setup (per machine)

Claude Code installs the script dependencies automatically from the plugin-root `package.json` and lockfile whenever it installs or updates the plugin.

1. **Set secrets as env vars** (never in a file): `GRAPH_CLIENT_ID`, `GRAPH_CLIENT_SECRET` from the Entra app registration.
2. **Sign in once** via browser-chauffeur: run `node <skill>/scripts/auth.js`, which prints `AUTH_URL: <url>` and serves `http://localhost:8080/callback`. Have browser-chauffeur navigate to the URL and approve consent. MSAL caches tokens to `~/.claude/ms-graph/token-cache.json` (machine-local, not synced). Re-run if the cache is lost or ~90 days elapse.

**Secrets & data stay machine-local.** This plugin (the code) is shared across machines via the marketplace; the account credentials (env vars) and token cache are per-machine, so the personal mailbox is only reachable where you've set them up.

## Entra app registration

A delegated app supporting "personal Microsoft accounts" with redirect URI (Web) `http://localhost:8080/callback` and delegated scopes `Mail.ReadWrite Mail.Send Calendars.ReadWrite MailboxSettings.ReadWrite Contacts.ReadWrite Files.Read Notes.Read User.Read offline_access`.
The `consumers` authority targets the personal mailbox.
Where personal-ai-pod is set up, its daily credential check rotates the client secret itself, and the `graph-client-secret` entry in its `credentials/inventory.yaml` holds the runbook for a failed rotation; elsewhere, recreate the secret in the portal before it expires and update `GRAPH_CLIENT_SECRET`.
When a new scope is added to `SCOPES` in `graph-client.js`, add the matching Microsoft Graph delegated permission in the Entra app registration's API permissions, then re-run `auth.js` - the existing token cache won't carry the new scope until Russell re-consents.

## Scripts

All under `scripts/`:

- **`graph-client.js`** - shared module: `getGraphClient()` (official client, silent-auth) and `getToken()`. Not run directly.
- **`auth.js`** - one-time / ~90-day interactive sign-in (authorization-code flow). Run via browser-chauffeur.
- **`calendar.js`**
  - List upcoming: `node calendar.js --days=14`
  - List calendars: `node calendar.js --list-calendars` (prints `name<TAB>id`)
  - List a named calendar over a date range: `node calendar.js --list --calendar="InnerSource Commons" --start=2026-05-01 --end=2026-05-31 [--tz=] [--json]` (`calendarView` expands recurrences and paginates; `--json` emits a structured array for scripts)
  - Create: `node calendar.js --create --subject="Dentist" --start="2026-06-20T15:00:00" --end="2026-06-20T16:00:00" [--location=] [--body=] [--attendees=a@x,b@y] [--reminder=N]`
  - Update reminder: `node calendar.js --update --subject="Dentist" --reminder=off [--date=YYYY-MM-DD]`
  - Delete by name: `node calendar.js --delete-event --subject="Dentist" --date=2026-06-20` (`--delete-occurrence` takes the same flags for one day of a recurring series)
  - The commands that find an event by `--subject` (`--update`, `--delete-event`, and the `--*-occurrence` commands) search all editable calendars, or just `--calendar="..."`.
    `--date` matches the day an event starts, and `--update` without it sets the reminder on the matches on the next date that has one.
  - Times are `--tz` (default `America/Chicago`). Events have **no** reminder unless `--reminder=N` (minutes before; 0 = at start).
  - Reusable from other scripts: `require('<…>/calendar.js')` exports `getCalendars()`, `getEvents({calendar,start,end,tz})`, `resolveCalendarId()` (CLI is `require.main`-guarded, so requiring it is side-effect-free).
    `getEvents` resolves to `[{ id, date, subject, minutes, start, end, allDay }]`; a recurring meeting comes back once per occurrence, each with its own instance id.
- **`mail.js`**
  - List unread: `node mail.js --list-unread [--top=30]` (inbox unread, newest-first; one block per message with id + webLink)
  - List inbox (read+unread): `node mail.js --list-inbox [--top=50] [--json]` (inbox items regardless of read state, newest-first, count-capped by `--top`; `--json` emits a structured array for scripts)
  - Search: `node mail.js --search="Okafor" [--top=10]` (flags any hit still sitting in Drafts with `[DRAFT - NOT SENT]`)
  - Recent arrivals, every folder but Sent Items: `node mail.js --recent [--minutes=15]` (newest first, each with its folder and a `[CODE?]` tag on a subject that reads like a sign-in code).
    This is the arrivals lookup for an emailed sign-in code; `--search` with the site's name as words is the other (browser-chauffeur **Email-delivered MFA codes**).
  - Show one: `node mail.js --show=<messageId>` (prints a `*** DRAFT - NOT SENT ***` banner up top if the message is still a draft).
    The body prints as plain text with paragraph, line, list, and quoted-reply boundaries kept as line breaks.
    Add `--html` for the raw HTML when paragraph structure matters and the plain-text view is in doubt.
  - Save attachments and inline images: `node mail.js --get-attachments=<messageId> [--content-only] [--out-dir=<dir>]` (`--content-only` saves what `--show` names, leaving out signature icons)
  - Envelope-auth headers: `node mail.js --auth=<messageId>` (JSON with the message's `Authentication-Results` and `Received-SPF` values - the SPF/DKIM/DMARC provenance the receiving system stamped on arrival, which the `From:` line can't give; read by the drainer's security screen; also any `List-Unsubscribe` values, the bulk-mail marker, and any `X-Forwarded-For` values, the marker of a message a mailbox forwarded here)
  - Sent since: `node mail.js --sent-since=<YYYY-MM-DD> [--json]` (every Sent Items message sent on or after that day, oldest first, with its conversationId, recipients, and plain-text body; read by the send-confidence outcome sweep)
  - Thread: `node mail.js --thread=<conversationId> [--json]` (every message in the conversation across all folders, oldest first, with `fromMe`, the send time, and `isDraft`; read by the drainer's acknowledgement sweep)
  - Draft reply (never sends): `node mail.js --reply-all --message-id=<id> --body-file=reply.md [--attach=file1.pdf,file2.png] [--exclude=a@x,b@y]` (`--reply-all` goes to everyone on the message, and `--exclude` drops some of them; `--reply` goes to its sender alone, or to its To recipients when the message is the user's own; each prints the draft's `to:` and `cc:`)
  - Draft new to recipients (never sends): `node mail.js --draft-new --to="a@x,b@y" --subject="..." --body-file=msg.html [--cc=c@z] [--attach=file1.pdf,file2.png] [--replace] [--text]` (`--attach` adds file attachments; `--replace`, once the new draft is built, deletes the other drafts with the same subject, so re-runs don't pile up duplicates; `--text` treats the body-file as plain text instead of HTML)
    **Inline images** (`--reply`, `--reply-all`, and `--draft-new`): write `![alt](photo.jpg)` in the body file where the picture belongs, and it is embedded in the message body at that spot.
    A relative path resolves against the body file's folder, and a path with spaces goes in angle brackets, `![alt](<my photo.jpg>)`.
    For a set width, write raw HTML instead: `<img src="photo.jpg" width="400" alt="...">`.
    Each inline image prints an `attachment: <path> (inline)` line.
    The reply presenting a draft with `--attach` files or inline images sends those files to Russell, per `document-authoring:writing-flow`'s **Stage** step.
  - Send to self: `node mail.js --send-self --subject="..." --body-file=note.txt`
  - Send a staged draft: `node mail.js --send-draft --message-id=<draftId>` (promotes a draft from `--reply`/`--reply-all`/`--draft-new` to a real send via Graph's own send action, transmitting exactly what's saved in Drafts; load `document-authoring:document-authoring` and run it only as its **When a message sends** allows)
  - Delete one (reversible): `node mail.js --delete=<messageId>` (moves to Deleted Items, never a permanent purge)
  - Reusable from other scripts: `require('<…>/mail.js')` exports `createDraft(client, {to, subject, body, cc, attach, replace, contentType, baseDir})` (CLI is `require.main`-guarded).
    Pass `baseDir` when the body places inline images by relative path.
  - **Inbox rules** (server-side filters):
    - List: `node mail.js --list-rules [--json]` (full, untruncated conditions/exceptions/actions - the API returns every phrase, unlike the OWA UI which caps the visible list)
    - Create: `node mail.js --create-rule --name="Corporate Subjects" --subject-contains="A||B||C" [--body-contains=] [--from-contains=] [--subject-or-body=] [--except-from="gmail.com||outlook.com||icloud.com"] --move-to=archive [--mark-read] [--delete-msg] [--no-stop]` (multi-value flags split on `||`; `--move-to` takes a well-known folder id like `archive`; `--except-from` is the personal-domain fence; sequence is auto-assigned to the end)
    - Append phrases to a bucket: `node mail.js --append-rule="<id or name>" --subject-contains="D||E" [--body-contains=] [--from-contains=]`
    - Delete: `node mail.js --delete-rule="<id or name>"`
- **`contacts.js`**
  - List: `node contacts.js --list [--top=50]` (first N contacts, alphabetical by display name)
  - Search: `node contacts.js --search="Jamie"` (matches name, company, or email)
  - Create: `node contacts.js --create --name="Jamie Lin" [--email=a@x] [--phone=555-1234] [--company=Acme] [--job-title=Director]`
- **`drive.js`** (personal OneDrive; needs the `Files.Read` scope)
  - Web deep link: `node drive.js weburl "Claude/job-applications/Contoso"` (prints the item's `webUrl` - a one-click `onedrive.live.com` link that opens the file or folder in the browser)
  - List a folder: `node drive.js list "Claude/job-applications"` (prints each child's name and `webUrl`; path defaults to the drive root). Paths are relative to the OneDrive root.
- **`onenote.js`** (personal OneNote, read-only; needs the `Notes.Read` scope)
  - List notebooks: `node onenote.js notebooks` (name and id)
  - List a notebook's sections: `node onenote.js sections "Russell's Notebook"` (name or id; a name matches case-insensitively on a substring and must resolve to one notebook)
  - List a section's pages: `node onenote.js pages "Gift ideas"` (section name or id)
  - Find pages by title: `node onenote.js find "gift"` (every page whose title contains the text, across all notebooks)
  - Print one page: `node onenote.js page <pageId>` (plain text with list and paragraph breaks kept; each link prints as `text (url)`)

## Auth-error handling (do without being asked)

Access tokens auto-refresh via MSAL. If a call fails with "Not signed in" or an auth error, re-run the one-time `auth.js` sign-in via browser-chauffeur, then retry. Never surface a token error to the user - fix it and continue.

## Notes

- `$search` and `$orderby` can't be combined on `/me/messages` - search returns relevance order; don't add `orderby`.
- Draft replies (`--reply`, `--reply-all`) land in **Drafts**, where the user reviews and sends them; `--send-draft` (under **Scripts**) sends one from here.
- `--search` and `--show` both select `isDraft` and tag a still-drafted message, so a session checking on an exchange can't mistake an unsent draft for a message that actually went out.
- `--send-self` is the reliable "transfer text to my phone" path (arrives in Outlook mobile) when a self-chat isn't available.
