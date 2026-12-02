---
name: google-docs
description: Read/write Google Docs content (table rows, paragraphs, hyperlinks, tabs) via the Docs API - no browser. Read any tab of a doc as text, list its tabs, insert text after a paragraph, replace text, delete whole paragraphs, append or delete table rows, set a cell to plain text, a bulleted list, or a short clickable hyperlink, and print the text style of cells or paragraphs to check a write, and insert a new table styled like the doc's others. Reuses the gmail plugin's OAuth client with a separate token scoped to the documents API. Use when editing a Google Doc's content programmatically instead of pasting by hand or driving a browser.
---

# Google Docs - Programmatic Content Edits via the Docs API

Edit a Google Doc's content through the Docs API's `batchUpdate` endpoint, using Google's own official Node client library (`googleapis`) rather than hand-built REST calls: `scripts/google-docs.js`.
Built for appending rows to a tracking table, but generic to any Google Doc.

Reuses the same Google Cloud OAuth "Desktop app" client the `gmail` plugin's filter path already registered (`GMAIL_OAUTH_CLIENT_ID` / `GMAIL_OAUTH_CLIENT_SECRET`) - one OAuth client, many scopes.
This path requests `https://www.googleapis.com/auth/documents`, a scope the gmail client's cached token was never consented for, so it keeps its own token cache (`~/.claude/google-docs/oauth-token.json`) separate from `~/.claude/gmail/oauth-token.json`.

## Setup (per machine, one-time)

Claude Code installs the script dependencies (`googleapis`, `google-auth-library`) automatically from the plugin-root `package.json` and lockfile whenever it installs or updates the plugin.

1. **Enable the Docs API** on the Cloud project the OAuth client belongs to: `console.cloud.google.com/apis/library/docs.googleapis.com`, select the project, click Enable.
2. **One-time sign-in** - `node scripts/google-docs-auth.js`, driven via **browser-chauffeur**: it prints an `AUTH_URL:` line, serves `http://localhost:8711/callback`, and on consent exchanges the code and caches the token to `~/.claude/google-docs/oauth-token.json` (machine-local).
   Approve consent as the intended Google account.
   The account owner completes this consent step themselves (granting a new scope to an app is their call) - browser-chauffeur opens the URL, they click Allow.
   After this, `google-docs.js` runs silently (the client auto-refreshes the access token).

**Secrets stay machine-local**, like the gmail OAuth path - the Docs API is reachable only where `GMAIL_OAUTH_CLIENT_ID` / `GMAIL_OAUTH_CLIENT_SECRET` are set and this token is cached.

## Commands - `google-docs.js`

Every command takes `--doc-id=<id>` (the doc id from its URL, `docs.google.com/document/d/<id>/edit`) and an optional `--tab=<tab id or title>`; without `--tab`, a command acts on the doc's first tab, except as `--replace-all` notes.
Table commands take an optional `--table-index=0` (which table in the tab, when it has more than one; default the first).
`--insert-after`, `--insert-table-after`, `--delete-paragraph`, `--copy-cell-style`, and the three `--set-cell-*` commands reject the batch when someone edits the doc between the command's own fetch and its write - re-run the command.

**Reading**

- **List the doc's tabs:** `node google-docs.js --list-tabs --doc-id=<id>`
  Prints one line per tab, `<tab id>  <title>`, with child tabs indented under their parent.
- **Read a tab as text:** `node google-docs.js --read --doc-id=<id> [--tab=<id or title>]`
  Prints one line per paragraph; table cells print as `[table T row R col C] text`.
  A doc with more than one tab also prints which tab was read.
- **Show text style:** `node google-docs.js --show-style --doc-id=<id> --row-index=<n> --col-index=<n>`, or `--match="paragraph starts with" [--count=N]`
  For table cells, pass the row, the column, or both: a row alone prints every cell in that row, a column alone every cell in that column.
  Prints each paragraph's named style and bullet, then each text run's font, size, bold/italic/underline, color, and link; a run with no override prints `named-style default`.

**Paragraph writes**

- **Insert text after a paragraph:** `node google-docs.js --insert-after --doc-id=<id> --match="paragraph starts with" --text="..."`
  Inserts at the end of the first paragraph (table cells included) that starts with `--match`.
  The two characters backslash-n in `--text` become a newline, and a leading `\n` makes a new paragraph that inherits the matched paragraph's bullet.
- **Replace all matching text:** `node google-docs.js --replace-all --doc-id=<id> --find="old" --replace="new" [--match-case]`
  Prints how many occurrences changed; backslash-n in `--replace` becomes a newline.
  With `--tab`, it covers that tab only; without, it covers every tab.
  An empty `--replace` deletes the matched text and leaves its paragraph in place; to remove a whole paragraph, use `--delete-paragraph`.
- **Delete paragraphs:** `node google-docs.js --delete-paragraph --doc-id=<id> --match="paragraph starts with" [--count=N]`
  Deletes the first paragraph of any kind (table cells included) that starts with `--match`, plus the next `N-1` paragraphs after it.
  The run must end before the next table.

**Table writes**

- **Insert a table after a paragraph:** `node google-docs.js --insert-table-after --doc-id=<id> --match="paragraph starts with" --rows-file=<path to JSON> [--style-from-table=<n>] [--align='[null,"right"]']`
  `rows-file` is a JSON array of rows of equal length, first row the header.
  The table goes after the first body paragraph that starts with `--match`, followed by one empty paragraph.
  It copies the style of the tab's table `--style-from-table` (default the first table): header and body cell background, borders, and padding, the header's text style, each column's body text style, cell paragraph spacing, a repeating header row, and the column widths, or the source's total width split evenly when the column counts differ.
  With no table in the tab to copy, the header is bold.
  `--align` holds one entry per column, `"left"`, `"right"`, `"center"`, or `null` for the source's alignment; right-align numeric columns.
  Prints the new table's index, for `--show-style --table-index=<n>`.
- **Append rows to a table:** `node google-docs.js --append-rows --doc-id=<id> --rows-file=<path to JSON>`
  `rows-file` is a JSON array of rows, each row an array of per-column cell strings; row length must match the target table's column count.
- **Delete rows from a table:** `node google-docs.js --delete-rows --doc-id=<id> --row-indices=1,2,3`
  `row-indices` are 0-based table-row positions (row 0 is usually the header).
- **Set a cell to plain text:** `node google-docs.js --set-cell-text --doc-id=<id> --row-index=<n> --col-index=<n> --text="..." [--bold]`
  Replaces the cell's entire content with one line of text in the replaced text's style, weight included; `--bold` makes it bold.
- **Set a cell to a bulleted list:** `node google-docs.js --set-cell-bullets --doc-id=<id> --row-index=<n> --col-index=<n> --items-file=<path to JSON>`
  `items-file` is a JSON array of strings - replaces the cell's entire content with one bulleted paragraph per item.
- **Set a cell to a short hyperlink:** `node google-docs.js --set-cell-link --doc-id=<id> --row-index=<n> --col-index=<n> --text="short label" --url="https://..."`
  Replaces the cell's entire content with one line of clickable hyperlinked text - the short label is what's shown; clicking it opens the URL.
- **Copy a column's style onto another:** `node google-docs.js --copy-cell-style --doc-id=<id> --col-index=<n> --from-col=<n> [--row-index=0,1,2]`
  Gives each cell in column `--col-index` the text style of the cell in the same row at `--from-col`, for every row or only the listed ones; linked text keeps its link, underline, and color, and a row whose source cell is empty is skipped and named.

## Check the style after a write

After a write that changes text in a styled place - a table cell, a heading, or formatted body text - run `--show-style` on the written spot and on a neighbor that should match it - for a cell, a cell in the same row whose style it should share; for a paragraph, the paragraph beside it - and compare font, size, and bold before reporting the edit done.
When a cell differs, repair it with `--copy-cell-style --from-col=<that cell's column>`; when a paragraph differs, tell Russell which paragraph and how its style differs, so he can fix it in the editor.

## Auth-error handling

A `google-docs.js` "Not signed in" error means the one-time sign-in must be (re-)run: `node scripts/google-docs-auth.js` via browser-chauffeur.
If Google declines to return a refresh token, revoke prior access at `https://myaccount.google.com/permissions` first, then re-run so a fresh one is issued.
