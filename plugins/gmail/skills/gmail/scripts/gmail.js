// Read / draft / clear personal Gmail (or Google Workspace) mail via the Gmail REST API over OAuth.
//
// Auth: a single OAuth token (shared with filters.js) authorizes every operation - see gmail-oauth.js
// for the client and gmail-auth.js for the one-time sign-in. Secrets are the OAuth client id/secret in
// GMAIL_OAUTH_CLIENT_ID / GMAIL_OAUTH_CLIENT_SECRET; the token caches to ~/.claude/gmail/oauth-token.json
// and auto-refreshes, so this runs silently after the first consent. The account is whatever that token
// authorizes (read from the profile) - no address env var needed.
//
// Multiple accounts: pass --account=<name> to operate on a second mailbox (its own token file - see
// gmail-oauth.js); no flag = the default account. Every run asserts the token still authorizes the mailbox
// it was set up for, so an operation can't land on the wrong account.
//
// Signature: optionally set GMAIL_SIGNATURE_HTML in the environment (an HTML snippet, e.g.
// "Name<br>Title<br><a href=\"...\">...</a>"). When set, --draft-new, --reply, and --reply-all append it to every
// staged draft (after a blank line; before the quoted original on replies) so it isn't retyped by hand.
// The signature is per-account: with --account=<name>, the env var read is GMAIL_SIGNATURE_HTML_<NAME>
// (uppercased) instead, so a second mailbox never inherits the default account's signature - an unset
// per-account var means no signature, which is the right default for staging a draft in someone else's box.
//
// List inbox:    node gmail.js --list-inbox [--top=50] [--json]
//                (inbox, newest-first; --json emits a structured array for scripts)
// List inbox (IMAP): node gmail.js --list-inbox-imap [--top=50] [--json]
//                (same output shape as --list-inbox, but fetched over IMAP with a Google App Password
//                 instead of the Gmail REST API - no Gmail API quota cost. Requires GMAIL_ADDRESS and
//                 GMAIL_APP_PASSWORD in the environment (a 16-char Google App Password; needs 2-Step
//                 Verification on the account and IMAP enabled in Gmail settings). This and the
//                 --show-imap / --auth-imap single-message reads below carry the drainer poller's
//                 recurring traffic - see the drainer plugin's gmail-adapter.py file-header comment for
//                 why that has to stay off the REST quota. The compose/send/draft/archive operations
//                 stay on the REST/OAuth path above, since that's not what's quota-constrained.)
// List sent:     node gmail.js --list-sent [--top=50] [--json]
//                (sent mail, newest-first; same output format as --list-inbox)
// Sent since:    node gmail.js --sent-since=<YYYY-MM-DD> [--json]
//                (every message sent on or after that day, oldest first, with its Message-ID, thread id,
//                 In-Reply-To / References chain, To and Cc addresses, send time, and plain-text body;
//                 read-only - the send-confidence outcome sweep matches staged drafts against it. Runs
//                 over IMAP, so it needs GMAIL_ADDRESS + GMAIL_APP_PASSWORD like --list-inbox-imap and
//                 reads the default account only)
// Search:        node gmail.js --search=<query> [--folder=all|inbox|sent] [--top=50] [--json]
//                (search for messages matching query; --folder defaults to "all" (All Mail - everything
//                 except Spam/Trash); --query is Gmail's own search syntax, matching headers + body;
//                 newest-first; a hit that is an unsent draft is tagged [DRAFT - NOT SENT], isDraft in --json)
// Show one:      node gmail.js --show=<message-id>
//                (<message-id> is the RFC822 Message-ID header, e.g. <abc@mail.gmail.com>; looked up
//                 across All Mail, so it shows whether the message is still in the inbox or archived,
//                 then in Spam and Trash when All Mail has no match;
//                 an "Attachments:" header line names each file attachment when it carries any, and an
//                 "Inline images:" line each image of 10 KB or more the body shows: those are part of the
//                 message, so a reader saves them and looks at them)
// Auth headers:  node gmail.js --auth=<message-id>
//                (emits a JSON object with the message's envelope-authentication headers as Gmail
//                 stamped them - the raw Authentication-Results value(s) and any Received-SPF value(s),
//                 plus the From. This is the SPF/DKIM/DMARC provenance the spoofable From: line can't
//                 give; the drainer's security screen reads it per item. Looked up in All Mail like --show.)
// Show one (IMAP):  node gmail.js --show-imap=<uid>
//                (same text output as --show, fetched over IMAP by the message's INBOX UID - the `uid`
//                 field --list-inbox-imap returns for each item - with a Google App Password instead of
//                 the REST API, so no Gmail API quota cost. INBOX only (that's where the poller's
//                 just-enumerated items live); requires GMAIL_ADDRESS + GMAIL_APP_PASSWORD. Exists for
//                 the drainer's recurring per-item reads.)
// Auth headers (IMAP): node gmail.js --auth-imap=<uid>
//                (same JSON output as --auth, fetched over IMAP by INBOX UID exactly like --show-imap.
//                 Both also carry any List-Unsubscribe value(s), the bulk-mail marker.)
// Thread:        node gmail.js --thread=<threadId> [--json]
//                (every message in one thread, oldest first: Gmail id, Message-ID, from, fromMe, sent
//                 time, isDraft. <threadId> is the hex `threadId` --list-inbox-imap returns per item.
//                 Read-only; the drainer's acknowledgement sweep reads it.)
// List drafts:   node gmail.js --list-drafts [--top=30] [--json]
//                (each draft's subject, recipient, and draft-id)
// Show a draft:  node gmail.js --show-draft=<draft-id> [--out-dir=<dir>]
//                (one draft as it stands in Drafts, edits made in Gmail included: headers, each file it
//                 carries, and the HTML body; --out-dir also saves those files there. Read-only.)
// Save attachments: node gmail.js --save-attachments=<message-id> [--content-only] [--out-dir=<dir>] [--name=<substring>]
//                (downloads every attachment on a message to <dir> (default: cwd); looked up in All Mail
//                 like --show; --content-only saves what --show names, leaving out signature icons;
//                 --name keeps only attachments whose filename contains the substring
//                 (case-insensitive). Prints each saved path + size. Attachments with no filename are named
//                 "attachment-N", with an extension when they are images.)
// Save attachments (IMAP): node gmail.js --save-attachments-imap=<uid> [--out-dir=<dir>] [--name=<substring>]
//                (same as --save-attachments --content-only, fetched over IMAP by INBOX UID like
//                 --show-imap, off the REST quota; the drainer's capture saves each item's attachments
//                 this way.)
// Draft a reply: node gmail.js --reply|--reply-all --message-id=<id> --body-file=reply.md [--attach=a.pdf,b.png] [--inline=s1.png,s2.png] [--no-quote] [--subject="New subject"]
//                (--reply goes to the sender of the message named, threading off it; on your own message, to
//                 its To recipients. --reply-all goes to everyone and threads off the thread's newest
//                 message; --exclude goes only with it.
//                 --subject replaces the default "Re: <original subject>" with the given text, used
//                 verbatim, to start a related topic from an old thread, e.g. "New topic (was: Old
//                 subject)"; the draft still threads on the original message's thread id and headers.)
//                (stages a DRAFT reply in the thread; never sends; replaces any prior draft on the same
//                 thread; prints a draft-id for --send-draft. <id> is looked up across All Mail; --reply-all
//                 then threads off the NEWEST non-draft, non-emoji-reaction message in that message's
//                 thread (it prints which one: subject, sender, send time), so a stale id from a filtered
//                 search is corrected; --exact-message threads off the given id as-is. A reply to the
//                 user's own message keeps its recipients instead of self. --to overrides the computed recipient (for
//                 threading off a no-reply relay whose real correspondent is in Reply-To, e.g. a Google
//                 "shared a file" notification). --exclude=<addr[,addr]> removes those addresses from the
//                 computed To and CC (case-insensitive, matched on the bare address), to reply-all
//                 without someone. --bcc=<addr[,addr]> puts those addresses on BCC and takes them off
//                 To and CC; for an email hand-off, --to=<new contact> --bcc=<introducer>.
//                 --body-file is Markdown - bold, links, lists all work;
//                 HTML tags pass through. Appends GMAIL_SIGNATURE_HTML, if set, after the body and before
//                 the quoted original. --no-quote suppresses the auto-appended quoted original (threading
//                 still set), for an interleaved reply where --body-file supplies its own quote with
//                 responses spliced between the sender's lines.)
// Draft new:     node gmail.js --draft-new --to="a@x,b@y" --subject="..." --body-file=msg.md [--cc=c@z] [--bcc=d@w] [--attach=a.pdf,b.png] [--inline=s1.png,s2.png]
//                (stages a fresh DRAFT; never sends; prints a draft-id. --body-file is Markdown - bold,
//                 links, lists all work; HTML tags pass through. Appends GMAIL_SIGNATURE_HTML, if set,
//                 after the body.)
//                (--attach takes one path or a comma-separated list; files ride along as attachments.
//                 --inline takes image paths the same way but embeds them in the body via cid: references
//                 (rendered after the body text), so they show inline instead of as a file list. Inline
//                 images render at about half the message width by default; --inline-width=<css width>
//                 overrides it. Both flags may be combined. An image in the body file whose source is
//                 a local file - `![alt](photo.jpg)` or `<img src="photo.jpg" width="400">` - is embedded
//                 inline at that spot instead (relative paths resolve against the body file's folder;
//                 wrap a path with spaces in <>). --reply, --reply-all, and --draft-new print one
//                 `attachment: <absolute path>` line per file after the draft-id, an inline image
//                 marked `(inline)`.)
// React:         node gmail.js --react=<message-id> [--emoji=❤️] [--exclude=<addr[,addr]>] [--json]
//                (stages a Gmail emoji reaction as a DRAFT for --send-draft; never sends; default emoji 👍;
//                 --exclude drops recipients; --json prints {draftId, from}. See react() below.)
// Send a draft:  node gmail.js --send-draft --draft-id=<draft-id>
//                (promotes one already-staged draft: sends it, then removes it from Drafts - Gmail files
//                 the sent copy in Sent. The <draft-id> is what --reply / --reply-all / --draft-new printed when it
//                 staged the draft; its last line is `sent-id: <Gmail id>` of the sent message. SENDS REAL MAIL - invoke only as the document-authoring
//                 skill's "When a message sends" allows.)
// Delete a draft: node gmail.js --delete-draft=<draft-id>
//                (discards one staged draft that's no longer wanted - e.g. the outreach it belonged to
//                 was abandoned. Removes it from Drafts entirely; drafts have no other home, so this isn't
//                 recoverable the way --archive is. The <draft-id> is the same id --reply / --reply-all / --draft-new
//                 printed when the draft was staged.)
// Archive one:   node gmail.js --archive=<message-id>
//                (removes the message from the inbox but keeps it in All Mail - the way mail is cleared)
// Auth glance:   node gmail.js --check
//                (signs in and reports the inbox count; non-zero exit on auth failure)

const fs = require('fs');
const path = require('path');
const os = require('os');

// Resolve deps from a stable per-user location so this script works regardless of which plugin copy
// (cache vs marketplace clone) runs it. Seed it once with setup.js. Mirrors ms-graph's graph-client.js.
module.paths.push(path.join(os.homedir(), '.claude', 'gmail', 'node_modules'));

const { google } = require('googleapis');
const { simpleParser } = require('mailparser');
const { marked } = require('marked');
const { renderBody, slashImagePaths, embedLocalImages } = require('./markdown-body');
const { DRAFT_BANNER, renderDraft } = require('./draft-view');
const { contentFiles, savedNames, headerLines } = require('./content-files');
const MailComposer = require('nodemailer/lib/mail-composer');
const addressparser = require('nodemailer/lib/addressparser');
const { withImap, exitIfStillRunningAfter } = require('./imap-client');
const { getAuthedClient, assertAccountEmail, signInCommand, ACCOUNT_NAME } = require('./gmail-oauth');
const { excludeAddresses } = require('./recipients');
const { isDraft, isReaction, pickLatest, unfoldThreadHeaders, isSingleEmoji } = require('./threading');
const { pickTextPart, partAsMime } = require('./body-part');
const { credential } = require('./credential-env');

const USER_ID = 'me';
let gmail; // the Gmail API client, built in main() after auth so a sign-in error is reported cleanly.

// Gmail's own compose editor defaults newly-typed text to Arial/sans-serif at "small" size unless the
// user has picked a different default under Settings > General > Default text style. An HTML body sent
// with no font-family renders in the client's fallback font instead, so if the recipient (or Russell
// himself, editing before send) types alongside it, the two visibly mismatch. A single wrapping <div>
// is fragile against a rich-text editor's own normalize-on-open pass (confirmed for Outlook: it drops
// an inherited wrapper style from existing paragraphs while stamping newly-typed text with its own
// explicit font) - style each paragraph directly instead, so the font is baked into content Gmail's
// editor would otherwise treat as already "finished."
const DEFAULT_FONT_STYLE = 'font-family:Arial,Helvetica,sans-serif; font-size:small; color:rgb(0,0,0)';
function withDefaultFont(html) {
  // List items are styled too: a Markdown list renders as bare <li> elements outside any <p>.
  let styled = html.replace(/<(p|li)(\s[^>]*)?>/gi, (m, tag, attrs) => {
    attrs = attrs || '';
    if (/style\s*=/i.test(attrs)) return m; // already styled - leave it
    return `<${tag}${attrs} style="${DEFAULT_FONT_STYLE}">`;
  });
  if (!/<p[\s>]/i.test(styled)) styled = `<p style="${DEFAULT_FONT_STYLE}">${styled}</p>`;
  return styled;
}

const args = Object.fromEntries(
  process.argv.slice(2).map(a => {
    const m = a.match(/^--([^=]+)(?:=(.*))?$/);
    return m ? [m[1], m[2] ?? true] : [a, true];
  })
);

function withSignature(html) {
  // Per-account signature: the default account reads GMAIL_SIGNATURE_HTML; a named account reads
  // GMAIL_SIGNATURE_HTML_<NAME> (uppercased, hyphens → underscores) so it never inherits the default's
  // signature. An unset var means no signature appended.
  const envVar = ACCOUNT_NAME
    ? `GMAIL_SIGNATURE_HTML_${ACCOUNT_NAME.toUpperCase().replace(/-/g, '_')}`
    : 'GMAIL_SIGNATURE_HTML';
  const sig = process.env[envVar];
  return sig ? `${html}<br><br>${sig}` : html;
}

// nodemailer's MailComposer auto-generates a plain-text alternative when a mail object carries only
// `html`, and that auto-generated part has been observed to silently drop whole paragraphs on a body
// containing a deeply nested quoted history (the common Outlook-style "From:/Date:/To:" chain embedded
// as literal HTML inside a <blockquote>) - the HTML part staged correctly, but `--show` and any other
// reader of `parsed.text` saw a truncated message. Deriving text explicitly from the same html string
// this function already built removes the mismatch: both MIME parts trace back to one source.
// A link keeps its URL in the text part as "text (url)", so a plain-text reader can still follow it;
// a list item keeps a "- " marker so the list still reads as one.
function htmlToPlainText(html) {
  return (html || '')
    .replace(/<(script|style)[\s\S]*?<\/\1>/gi, '')
    .replace(/<a\s[^>]*href\s*=\s*["']([^"']+)["'][^>]*>([\s\S]*?)<\/a>/gi, (m, href, inner) => {
      const label = inner.replace(/<[^>]+>/g, '').trim();
      return !label || label === href || /^mailto:/i.test(href) ? (label || href) : `${label} (${href})`;
    })
    .replace(/<img\b[^>]*\ssrc\s*=\s*["']cid:([^"']*)["'][^>]*>/gi, (tag, cid) =>
      `[image: ${(tag.match(/\salt\s*=\s*"([^"]+)"/i) || [])[1] || cid}]`)
    .replace(/<li(\s[^>]*)?>/gi, '- ')
    .replace(/<br\s*\/?>/gi, '\n')
    .replace(/<\/(p|div|blockquote|li|h[1-6])>/gi, '\n')
    .replace(/<[^>]+>/g, '')
    .replace(/&nbsp;/gi, ' ')
    .replace(/&amp;/gi, '&')
    .replace(/&lt;/gi, '<')
    .replace(/&gt;/gi, '>')
    .replace(/&quot;/gi, '"')
    .replace(/&#39;/gi, "'")
    .replace(/[ \t]+\n/g, '\n')
    .replace(/\n{3,}/g, '\n\n')
    .trim();
}

const addr = (a) => a ? `${a.name || ''} <${a.address}>`.trim() : '?';
const fromList = (arr) => (arr || []).map(addr).join(', ');
const stripId = (id) => String(id || '').replace(/^<|>$/g, '');
const clean = (s) => (s || '').replace(/\s+/g, ' ').trim();

// Decode RFC2047 encoded-words (=?charset?B/Q?text?=) that appear in raw header values (Subject, display
// names). The metadata fetch returns headers as raw strings, so encoded non-ASCII names arrive as
// =?UTF-8?...?= and must be decoded to render as the sender wrote them. Adjacent encoded words separated
// only by whitespace join with no space between (per the RFC). Unknown charsets fall back to UTF-8.
function decodeMimeWords(str) {
  if (!str || str.indexOf('=?') === -1) return str || '';
  const joined = str.replace(/\?=\s+=\?/g, '?==?');
  return joined.replace(/=\?([^?]+)\?([bBqQ])\?([^?]*)\?=/g, (m, charset, enc, text) => {
    try {
      let buf;
      if (enc.toUpperCase() === 'B') {
        buf = Buffer.from(text, 'base64');
      } else {
        const bytes = text.replace(/_/g, ' ').replace(/=([0-9A-Fa-f]{2})/g, (mm, h) => String.fromCharCode(parseInt(h, 16)));
        buf = Buffer.from(bytes, 'binary');
      }
      const cs = charset.toLowerCase();
      const nodeCs = /utf-?8/.test(cs) ? 'utf8'
        : /(iso-8859-1|latin1|windows-1252)/.test(cs) ? 'latin1'
        : /us-ascii|ascii/.test(cs) ? 'ascii' : 'utf8';
      return buf.toString(nodeCs);
    } catch { return m; }
  });
}

// A Gmail message.payload.headers array -> { lowercased-name: [values] }.
function indexHeaders(headers) {
  const idx = {};
  for (const h of headers || []) {
    const k = (h.name || '').toLowerCase();
    (idx[k] = idx[k] || []).push(h.value || '');
  }
  return idx;
}
const hdr = (idx, name) => (idx[name] || [])[0] || '';
const hdrAll = (idx, name) => (idx[name] || []).join(', ');
const parseAddrs = (value) => addressparser(value || '').map(a => ({ name: decodeMimeWords(a.name || ''), address: a.address || '' }));

// The account's own address, read once from the profile and cached. Drives fromMe/toMe.
let _account = null;
async function account() {
  if (_account !== null) return _account;
  const r = await gmail.users.getProfile({ userId: USER_ID });
  _account = (r.data.emailAddress || '').toLowerCase();
  return _account;
}

// Resolve an RFC822 Message-ID header to Gmail's internal message id (or null). Searches All Mail (every
// label except Spam/Trash), so it finds a message whether it's in the inbox, archived, or sent; a `scope`
// of 'in:anywhere' widens it to Spam and Trash.
async function findMessageId(messageId, scope = '') {
  const q = `${scope} rfc822msgid:${stripId(messageId)}`.trim();
  const r = await gmail.users.messages.list({ userId: USER_ID, q, maxResults: 5 });
  const msgs = r.data.messages || [];
  return msgs.length ? msgs[0].id : null;
}

// Fetch one message's raw RFC822 and parse it - reused by every path that needs the full body, headers,
// or attachments (--show, --auth, --reply, --save-attachments). Also returns the message's threadId and
// labels so callers that need them (reply threading) don't refetch.
async function getParsed(gmailId) {
  const r = await gmail.users.messages.get({ userId: USER_ID, id: gmailId, format: 'raw' });
  const parsed = await simpleParser(Buffer.from(r.data.raw, 'base64url'));
  return { parsed, threadId: r.data.threadId, labelIds: r.data.labelIds || [], internalDate: r.data.internalDate };
}

// Bounded-concurrency map - the enumerate/search/list-drafts paths fetch per-message metadata, and a
// small pool keeps that fast without tripping Gmail's per-user rate limits. Preserves input order.
async function mapLimit(items, limit, fn) {
  const out = new Array(items.length);
  let i = 0;
  async function worker() {
    while (i < items.length) {
      const cur = i++;
      out[cur] = await fn(items[cur], cur);
    }
  }
  await Promise.all(Array.from({ length: Math.min(limit, items.length) || 0 }, worker));
  return out;
}

const META_HEADERS = ['From', 'To', 'Cc', 'Subject', 'Date', 'Message-ID'];

// One envelope-level item (the --json / listing shape) from a message id, using a metadata fetch (no
// body) so listings stay cheap. `acct` is the account address for the fromMe/toMe flags.
async function metaItem(gmailId, acct) {
  const r = await gmail.users.messages.get({
    userId: USER_ID, id: gmailId, format: 'metadata', metadataHeaders: META_HEADERS,
  });
  const idx = indexHeaders(r.data.payload && r.data.payload.headers);
  const fromAddrs = parseAddrs(hdr(idx, 'from'));
  const toAddrs = parseAddrs(hdrAll(idx, 'to'));
  const dateHdr = hdr(idx, 'date');
  const d = dateHdr ? new Date(dateHdr) : null;
  const received = d && !isNaN(d.getTime()) ? d.toISOString()
    : r.data.internalDate ? new Date(Number(r.data.internalDate)).toISOString()
    : new Date().toISOString();
  const labelIds = r.data.labelIds || [];
  return {
    id: hdr(idx, 'message-id') || `gmail-${gmailId}`,
    uid: gmailId,
    threadId: r.data.threadId || '',
    subject: decodeMimeWords(hdr(idx, 'subject')) || '(no subject)',
    from: fromList(fromAddrs),
    fromAddress: fromAddrs[0] ? fromAddrs[0].address : '',
    fromMe: !!(fromAddrs[0] && (fromAddrs[0].address || '').toLowerCase() === acct),
    toMe: toAddrs.some(a => (a.address || '').toLowerCase() === acct),
    received,
    isRead: !labelIds.includes('UNREAD'),
    isDraft: isDraft(r.data),
  };
}

const draftTag = (m) => m.isDraft ? '[DRAFT - NOT SENT] ' : '';

function printListing(items, header) {
  console.log(header);
  for (const m of items) {
    console.log(`\n--- ${m.received.slice(0, 16)}  |  ${m.isRead ? 'read ' : 'UNREAD'} | ${draftTag(m)}${m.subject}`);
    console.log(`    from: ${m.from}`);
    console.log(`    id:   ${m.id}`);
  }
}

async function listFolder(labelId, name) {
  const top = parseInt(args.top || '50', 10);
  const acct = await account();
  const r = await gmail.users.messages.list({ userId: USER_ID, labelIds: [labelId], maxResults: top });
  const ids = (r.data.messages || []).map(m => m.id);
  if (!ids.length) { if (args.json) console.log('[]'); else console.log(`No messages in ${name}.`); return; }
  const out = await mapLimit(ids, 15, id => metaItem(id, acct)); // messages.list is already newest-first
  if (args.json) { console.log(JSON.stringify(out, null, 2)); return; }
  printListing(out, `${out.length} message(s) in ${name} (newest first):`);
}

// One place that runs an IMAP operation against Gmail with the app-password creds, shared by every IMAP
// path the drainer poller uses (the --list-inbox-imap enumeration and the --show-imap / --auth-imap
// per-item reads) so they run over one transport, not several. GMAIL_ADDRESS / GMAIL_APP_PASSWORD stand in
// for the OAuth profile the REST paths read the account from. The connection's lifecycle and failure
// handling live in imap-client.js.
function withGmailImap(fn) {
  const user = process.env.GMAIL_ADDRESS;
  const pass = credential('GMAIL_APP_PASSWORD');
  if (!user || !pass) {
    throw new Error('IMAP operations require GMAIL_ADDRESS and GMAIL_APP_PASSWORD in the environment.');
  }
  return withImap({ host: 'imap.gmail.com', port: 993, secure: true, auth: { user, pass } }, fn);
}

// IMAP counterpart to listFolder() above - same output shape (id/uid/subject/from/fromAddress/fromMe/
// toMe/received/isRead/isDraft), fetched via imapflow with a Google App Password instead of the REST API, so
// the drainer poller's recurring enumeration doesn't touch the Gmail API quota (see this file's header
// comment for why). Envelope + flags only, no body fetch, to keep it cheap. GMAIL_ADDRESS stands in for
// the account() lookup above since there's no OAuth profile to read the address from over IMAP.
async function listInboxImap() {
  const top = parseInt(args.top || '50', 10);
  const acct = (process.env.GMAIL_ADDRESS || '').toLowerCase();
  const out = [];
  await withGmailImap(async c => {
    const lock = await c.getMailboxLock('INBOX');
    try {
      const total = c.mailbox.exists;
      if (total) {
        const start = Math.max(1, total - top + 1);
        for await (const m of c.fetch(`${start}:*`, { envelope: true, flags: true, internalDate: true, threadId: true })) {
          const e = m.envelope || {};
          const d = e.date || m.internalDate || new Date();
          out.push({
            id: e.messageId || `seq-${m.seq}`,
            uid: m.uid,
            // Gmail's X-GM-THRID arrives in decimal; the REST API names the same thread in hex.
            threadId: m.threadId ? BigInt(m.threadId).toString(16) : '',
            subject: e.subject || '(no subject)',
            from: fromList(e.from),
            fromAddress: e.from && e.from[0] ? e.from[0].address : '',
            fromMe: !!(e.from && e.from[0]) && (e.from[0].address || '').toLowerCase() === acct,
            toMe: (e.to || []).some(a => (a.address || '').toLowerCase() === acct),
            received: d.toISOString ? d.toISOString() : String(d),
            isRead: m.flags ? m.flags.has('\\Seen') : false,
            isDraft: m.flags ? m.flags.has('\\Draft') : false,
          });
        }
        out.reverse(); // fetch() walks the sequence range oldest-first; REST's --list-inbox is newest-first.
      }
    } finally { lock.release(); }
  });
  if (args.json) { console.log(JSON.stringify(out, null, 2)); return; }
  printListing(out, `${out.length} message(s) in INBOX (newest first, via IMAP):`);
}

// Fetch and parse one INBOX message by its IMAP UID (the `uid` --list-inbox-imap returns for each item) -
// the read counterpart to getParsed's REST fetch. Returns the mailparser `parsed` object, identical in
// shape to getParsed's because both parse the same raw RFC822, so the show/auth renderers below don't care
// which transport fetched the bytes. Returns null when the UID isn't in the INBOX. INBOX-only by design:
// the poller's per-item reads always run against items it just enumerated from the INBOX.
async function fetchImap(uid) {
  return withGmailImap(async c => {
    const lock = await c.getMailboxLock('INBOX');
    try {
      const msg = await c.fetchOne(String(uid), { source: true }, { uid: true });
      if (!msg || !msg.source) return null;
      return await simpleParser(msg.source);
    } finally { lock.release(); }
  });
}

async function search() {
  const query = String(args.search);
  const top = parseInt(args.top || '50', 10);
  const folderArg = String(args.folder || 'all').toLowerCase();
  const labelIds = folderArg === 'inbox' ? ['INBOX'] : folderArg === 'sent' ? ['SENT'] : null;
  const where = folderArg === 'inbox' ? 'INBOX' : folderArg === 'sent' ? 'Sent Mail' : 'All Mail';
  const acct = await account();
  const params = { userId: USER_ID, q: query, maxResults: top };
  if (labelIds) params.labelIds = labelIds;
  const r = await gmail.users.messages.list(params);
  const ids = (r.data.messages || []).map(m => m.id);
  if (!ids.length) {
    if (args.json) console.log('[]'); else console.log(`No messages found matching "${query}" in ${where}.`);
    return;
  }
  const out = await mapLimit(ids, 15, id => metaItem(id, acct)); // already newest-first
  if (args.json) { console.log(JSON.stringify(out, null, 2)); return; }
  printListing(out, `${out.length} message(s) matching "${query}" in ${where} (newest first):`);
}

// The --show text dump (Subject/From/To/[Cc]/Date header lines, a blank line, then the body with its
// quoted chain intact) from a parsed message. Factored out so the REST --show and the IMAP --show-imap
// emit the same output from the same parsed object, apart from `saveFlag`, which names the transport's
// own save command in the inline-images line. An unsent draft opens with DRAFT_BANNER.
function renderShow(parsed, saveFlag, draft = false) {
  const lines = [
    ...(draft ? [DRAFT_BANNER] : []),
    `Subject: ${parsed.subject || ''}`,
    `From: ${parsed.from ? parsed.from.text : ''}`,
    `To: ${parsed.to ? parsed.to.text : ''}`,
  ];
  if (parsed.cc) lines.push(`Cc: ${parsed.cc.text}`);
  lines.push(`Date: ${parsed.date ? parsed.date.toISOString() : ''}`);
  const account = ACCOUNT_NAME ? ` --account=${ACCOUNT_NAME}` : '';
  lines.push(...headerLines(parsed.attachments, `\`node gmail.js ${saveFlag}${account} --out-dir=<dir>\``));
  // An HTML-only message renders as its plain text: the drainer's triage reads only a leading excerpt
  // of this body, and an HTML body's leading excerpt is all <style>.
  lines.push('\n' + (parsed.text || htmlToPlainText(parsed.html) || '(no body)'));
  return lines.join('\n');
}

// The --auth JSON object - the envelope-authentication headers Gmail stamped onto the message - from a
// parsed message. Authentication-Results carries the SPF/DKIM/DMARC verdicts (and the domains that
// actually authenticated); Received-SPF carries the SPF check on its own. Both can appear more than once
// (each relay adds its own), so headerLines is read directly to keep every instance - the value is the
// header line with its "Name:" prefix stripped. Interpretation lives in the drainer's Python adapters, so
// this just exposes the raw values. Factored out so REST --auth and IMAP --auth-imap emit the same object.
function renderAuth(parsed) {
  const headerValues = (name) => (parsed.headerLines || [])
    .filter(h => h.key === name)
    .map(h => h.line.replace(/^[^:]*:\s*/, '').trim())
    .filter(Boolean);
  return {
    from: parsed.from ? parsed.from.text : '',
    fromAddress: parsed.from && parsed.from.value && parsed.from.value[0] ? parsed.from.value[0].address : '',
    authenticationResults: headerValues('authentication-results'),
    receivedSpf: headerValues('received-spf'),
    listUnsubscribe: headerValues('list-unsubscribe'),
  };
}

// Every message in one thread, oldest first: Gmail id, From, whether the account owner sent it, the send
// time, and whether it is a still-unsent draft. The drainer's acknowledgement sweep reads this to tell
// whether Russell already wrote on the thread after a message arrived. <threadId> is the hex thread id
// --list-inbox-imap returns.
async function thread() {
  const acct = await account();
  const r = await gmail.users.threads.get({
    userId: USER_ID, id: String(args.thread), format: 'metadata', metadataHeaders: ['From', 'Message-ID'],
  });
  const out = (r.data.messages || []).map(m => {
    const idx = indexHeaders(m.payload && m.payload.headers);
    const fromAddrs = parseAddrs(hdr(idx, 'from'));
    return {
      uid: m.id,
      id: hdr(idx, 'message-id'),
      from: fromList(fromAddrs),
      fromMe: !!(fromAddrs[0] && (fromAddrs[0].address || '').toLowerCase() === acct),
      sent: m.internalDate ? new Date(Number(m.internalDate)).toISOString() : '',
      isDraft: isDraft(m),
    };
  });
  if (args.json) { console.log(JSON.stringify(out, null, 2)); return; }
  for (const m of out) console.log(`${m.sent.slice(0, 16)}  ${draftTag(m)}${m.from}`);
}

// Every message sent on or after a day, oldest first, with what a matcher needs to pair it with the draft
// it came from: Message-ID, Gmail thread id, the In-Reply-To / References chain, To and Cc addresses, the
// send time, and the plain-text body with its quoted original still attached. Read-only; the
// send-confidence outcome sweep reads it. It reads every body in the window, so it runs over IMAP like
// the poller's reads, off the REST quota a bulk body fetch would exhaust.
//
// It downloads each message's text part alone and leaves attachments on the server: a few weeks of sent
// mail with screenshots and PDFs attached runs to hundreds of megabytes, minutes of transfer over one
// connection where any Gmail stall would fail the whole read. A dropped connection is retried from the
// start with a growing pause, since a rerun of the text-only read costs seconds.
const SENT_SINCE_RETRY_DELAYS_MS = [5 * 1000, 20 * 1000];

async function sentSince() {
  const day = String(args['sent-since']);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day)) throw new Error('--sent-since takes a YYYY-MM-DD day');
  for (let attempt = 0; ; attempt++) {
    try {
      const sent = await readSentSince(day);
      sent.sort((a, b) => a.sent.localeCompare(b.sent));
      if (args.json) { console.log(JSON.stringify(sent, null, 2)); return; }
      console.log(`${sent.length} message(s) sent since ${day}, oldest first:`);
      for (const m of sent) console.log(`\n--- ${m.sent.slice(0, 16)} | to ${m.to.join(', ')}\n    id: ${m.id}`);
      return;
    } catch (e) {
      if (attempt >= SENT_SINCE_RETRY_DELAYS_MS.length || /GMAIL_APP_PASSWORD|no Sent mailbox/.test(e.message)) throw e;
      console.error(`Sent-mail read failed (${e.message}); retrying in ${SENT_SINCE_RETRY_DELAYS_MS[attempt] / 1000}s.`);
      await new Promise(resolve => setTimeout(resolve, SENT_SINCE_RETRY_DELAYS_MS[attempt]));
    }
  }
}

// One pass over the Sent mailbox: headers and body structure for every message in a single fetch, then the
// chosen text part of each, one fetch per distinct part number (Gmail fails a whole FETCH that names a part
// some message lacks, so messages are grouped by the part they need).
async function readSentSince(day) {
  const since = new Date(`${day}T00:00:00Z`);
  const addrs = (list) => (list || []).map(a => (a.address || '').toLowerCase()).filter(Boolean);
  const sent = [];
  await withGmailImap(async c => {
    const box = (await c.list()).find(b => b.specialUse === '\\Sent');
    if (!box) throw new Error('no Sent mailbox found over IMAP');
    const lock = await c.getMailboxLock(box.path);
    try {
      const uids = await c.search({ since }, { uid: true });
      if (!uids || !uids.length) return;
      const byPart = new Map();
      const query = { envelope: true, bodyStructure: true, internalDate: true, threadId: true, headers: ['references', 'in-reply-to'] };
      for await (const m of c.fetch(uids, query, { uid: true })) {
        const e = m.envelope || {};
        const when = m.internalDate || e.date;
        if (!when || when < since) continue; // IMAP SINCE is day-granular in server time
        const hdrs = await simpleParser(m.headers || '');
        const item = {
          id: e.messageId || `uid-${m.uid}`,
          threadId: m.threadId ? BigInt(m.threadId).toString(16) : '',
          inReplyTo: hdrs.inReplyTo || e.inReplyTo || '', references: hdrs.references ? [].concat(hdrs.references) : [],
          to: addrs(e.to), cc: addrs(e.cc),
          sent: new Date(when).toISOString(), text: '',
        };
        sent.push(item);
        const picked = pickTextPart(m.bodyStructure);
        if (!picked) continue;
        if (!byPart.has(picked.part)) byPart.set(picked.part, new Map());
        byPart.get(picked.part).set(String(m.uid), { item, picked });
      }
      for (const [part, wanted] of byPart) {
        for await (const m of c.fetch([...wanted.keys()], { bodyParts: [part] }, { uid: true })) {
          const entry = wanted.get(String(m.uid));
          const raw = m.bodyParts && (m.bodyParts.get(part) || [...m.bodyParts.values()][0]);
          if (!entry || !raw) continue;
          const parsed = await simpleParser(partAsMime(entry.picked, raw));
          entry.item.text = entry.picked.type === 'text/plain' ? parsed.text || '' : htmlToPlainText(parsed.html || '');
        }
      }
    } finally { lock.release(); }
  });
  return sent;
}

async function show() {
  // A message only in Spam or Trash (a sign-in code Gmail filed as spam) is shown too; All Mail goes first
  // so a live copy wins over a discarded duplicate.
  const gid = await findMessageId(args.show) || await findMessageId(args.show, 'in:anywhere');
  if (!gid) { console.log('Message not found.'); return; }
  const { parsed, labelIds } = await getParsed(gid);
  console.log(renderShow(parsed, "--save-attachments=<this message's id> --content-only", isDraft({ labelIds })));
}

async function showImap() {
  const parsed = await fetchImap(args['show-imap']);
  if (!parsed) throw new Error(`Message with UID ${args['show-imap']} not found in INBOX via IMAP.`);
  console.log(renderShow(parsed, "--save-attachments-imap=<this message's UID>"));
}

async function auth() {
  // Looked up in All Mail like --show; the header extraction and its rationale live in renderAuth.
  const gid = await findMessageId(args.auth);
  if (!gid) { console.log('{}'); return; }
  const { parsed } = await getParsed(gid);
  console.log(JSON.stringify(renderAuth(parsed), null, 2));
}

async function authImap() {
  const parsed = await fetchImap(args['auth-imap']);
  if (!parsed) throw new Error(`Message with UID ${args['auth-imap']} not found in INBOX via IMAP.`);
  console.log(JSON.stringify(renderAuth(parsed), null, 2));
}

async function saveAttachments() {
  // Spam and Trash too, as --show reads them: its inline-images line names this command.
  const gid = await findMessageId(args['save-attachments']) || await findMessageId(args['save-attachments'], 'in:anywhere');
  if (!gid) { console.log('Message not found.'); return; }
  const { parsed } = await getParsed(gid);
  const all = parsed.attachments || [];
  writeAttachments(args['content-only'] ? contentFiles(all) : all);
}

async function saveAttachmentsImap() {
  const parsed = await fetchImap(args['save-attachments-imap']);
  if (!parsed) throw new Error(`Message with UID ${args['save-attachments-imap']} not found in INBOX via IMAP.`);
  writeAttachments(contentFiles(parsed.attachments));
}

// Write attachments to --out-dir, shared by --save-attachments, --save-attachments-imap, and --show-draft
// so all name files the same way. --name matches the sender's file name, which keeps every repeat of one,
// or the name the file is saved under.
function writeAttachments(atts) {
  if (!atts.length) { console.log('Message has no attachments.'); return; }
  const outDir = args['out-dir'] ? String(args['out-dir']) : process.cwd();
  fs.mkdirSync(outDir, { recursive: true });
  const nameFilter = args.name ? String(args.name).toLowerCase() : null;
  const names = savedNames(atts);
  let saved = 0;
  atts.forEach((a, i) => {
    if (nameFilter && ![a.filename, names[i]].some(n => String(n || '').toLowerCase().includes(nameFilter))) return;
    const dest = path.join(outDir, names[i]);
    fs.writeFileSync(dest, a.content);
    saved++;
    console.log(`Saved ${dest} (${a.content.length} bytes, ${a.contentType || 'unknown type'})`);
  });
  if (!saved) console.log(`No attachment name contains "${args.name}".`);
}

async function listDrafts() {
  const top = parseInt(args.top || '30', 10);
  const r = await gmail.users.drafts.list({ userId: USER_ID, maxResults: top });
  const drafts = r.data.drafts || [];
  if (!drafts.length) { console.log(args.json ? '[]' : 'No drafts.'); return; }
  const out = await mapLimit(drafts, 10, async (d) => {
    const g = await gmail.users.drafts.get({ userId: USER_ID, id: d.id, format: 'metadata' });
    const idx = indexHeaders(g.data.message && g.data.message.payload && g.data.message.payload.headers);
    return {
      subject: decodeMimeWords(hdr(idx, 'subject')) || '(no subject)',
      to: fromList(parseAddrs(hdrAll(idx, 'to'))),
      date: hdr(idx, 'date'),
      id: d.id,
      messageId: hdr(idx, 'message-id') || null,
    };
  });
  if (args.json) { console.log(JSON.stringify(out, null, 2)); return; }
  console.log(`${out.length} draft(s):`);
  for (const m of out) console.log(`\n--- ${m.subject}\n    to: ${m.to}\n    draft-id: ${m.id}`);
}

async function showDraft() {
  const draftId = args['show-draft'];
  if (typeof draftId !== 'string') throw new Error('--show-draft requires =<draft-id>');
  let raw;
  try {
    const r = await gmail.users.drafts.get({ userId: USER_ID, id: draftId, format: 'raw' });
    raw = r.data.message.raw;
  } catch (e) {
    const status = e.code || (e.response && e.response.status);
    if (status !== 404) throw e;
    throw new Error(`No draft with id ${draftId} in Drafts (sent or deleted?). Run --list-drafts for the drafts there now.`);
  }
  // skipImageLinks keeps `cid:` references in the HTML; mailparser otherwise inlines each image as data.
  const parsed = await simpleParser(Buffer.from(raw, 'base64url'), { skipImageLinks: true });
  console.log(renderDraft(parsed));
  if (args['out-dir'] && (parsed.attachments || []).length) writeAttachments(parsed.attachments);
}

function inlineList() {
  // --inline=<path[,path]> - images embedded in the body via cid: references (see inlineImagesHtml),
  // so they render in-line where the reader is looking rather than as a file list at the bottom. Each
  // gets a stable index-based cid so attachments() and inlineImagesHtml() agree on the same reference.
  //
  // The cid uses Gmail's own `ii_<token>` convention rather than an arbitrary `name@domain`. This matters
  // for the review-then-send-in-the-web-UI path: when someone opens an API-created draft in Gmail's
  // compose editor and clicks Send, Gmail re-serializes the whole message. With an arbitrary cid (and no
  // matching X-Attachment-Id, added in attachments()), that re-serialization blanks the image's
  // Content-ID, demotes it from inline to a plain attachment, and orphans the <img> reference - so the
  // image renders in the draft but is broken in the Sent copy and for the recipient. Matching Gmail's
  // native ii_ + X-Attachment-Id shape makes the editor recognize the part as a real inline image and
  // preserve the cid link through send. Verified empirically against live Sent copies.
  if (!args.inline) return [];
  const paths = String(args.inline).split(',').map(s => s.trim()).filter(Boolean);
  return paths.map((p, i) => ({ path: p, filename: path.basename(p), cid: `ii_gmailskill${i}` }));
}

function inlineImagesHtml() {
  // One <img> per --inline file, referencing its cid attachment, appended after the body text so the
  // images appear in the message body. Each on its own line, at about half the message width by default
  // (a large photo lands at half size; max-width keeps a small screenshot from being stretched past 480px).
  const items = inlineList();
  if (!items.length) return '';
  const size = args['inline-width']
    ? `width:${String(args['inline-width']).replace(/[^0-9a-z.%]/gi, '')};max-width:100%`
    : 'width:50%;max-width:480px';
  return '<br><br>' + items.map(a =>
    `<div style="margin:8px 0"><img src="cid:${a.cid}" alt="${a.filename}" style="${size};height:auto"></div>`
  ).join('');
}

function attachments(bodyImages) {
  // --attach=<path[,path]> - regular file attachments (comma-separated for several). --inline=<path[,path]>
  // - images cid-embedded after the body text; bodyImages - images the body file places itself (see
  // renderBodyFile). All three may be used together.
  const regular = args.attach
    ? String(args.attach).split(',').map(s => s.trim()).filter(Boolean).map(p => ({ filename: path.basename(p), path: p }))
    : [];
  // X-Attachment-Id must equal the Content-ID (the cid) so Gmail's compose editor keeps the image inline
  // when it re-serializes the message on send - see inlineList() for the full rationale.
  const inline = [...inlineList(), ...bodyImages]
    .map(a => ({ ...a, contentDisposition: 'inline', headers: { 'X-Attachment-Id': a.cid } }));
  const all = [...regular, ...inline];
  return all.length ? all : undefined;
}

// One `attachment: <absolute path>` line per file a staged draft carries, an inline image marked
// `(inline)`, so the session presenting the draft can send each file to Russ's device without
// re-deriving the list.
function printAttachmentLines(bodyImages) {
  const inlineByPath = new Map();
  for (const a of attachments(bodyImages) || []) {
    const p = path.resolve(a.path);
    inlineByPath.set(p, inlineByPath.get(p) || !!a.cid);
  }
  for (const [p, inline] of inlineByPath) console.log(`attachment: ${p}${inline ? ' (inline)' : ''}`);
}

// Render the --body-file Markdown to HTML, embedding each local image it places (`![alt](photo.jpg)` or
// `<img src="photo.jpg">`) inline at that spot. A relative image path resolves against the body file's folder.
function renderBodyFile() {
  const md = fs.readFileSync(args['body-file'], 'utf8');
  return embedLocalImages(renderBody(slashImagePaths(md), marked), path.dirname(args['body-file']));
}

// Build the outgoing RFC822 MIME (a Buffer) with MailComposer - transport-independent; the Gmail API
// takes it base64url-encoded as the draft/message `raw`. htmlToPlainText supplies the text alternative;
// In-Reply-To/References thread a reply.
async function buildMime({ to, cc, bcc, subject, html, inReplyTo, references, bodyImages }) {
  const styledHtml = withDefaultFont(html);
  const mail = {
    from: await account(), to, cc, bcc, subject,
    html: styledHtml,
    text: htmlToPlainText(styledHtml),
    attachments: attachments(bodyImages),
    inReplyTo: inReplyTo ? `<${stripId(inReplyTo)}>` : undefined,
    references,
  };
  const node = new MailComposer(mail).compile();
  node.keepBcc = true; // MailComposer leaves Bcc out of the built message; Gmail reads it from the draft.
  return node.build();
}

// Create a draft from built MIME, threading it onto threadId when given so Gmail files it in the same
// conversation. Returns the Gmail draft id (what --send-draft / --delete-draft take).
async function createDraft(rawBuffer, threadId) {
  const message = { raw: rawBuffer.toString('base64url') };
  if (threadId) message.threadId = threadId;
  const r = await gmail.users.drafts.create({ userId: USER_ID, requestBody: { message } });
  return r.data.id;
}

async function dropDraftsInThread(threadId) {
  // Before staging a fresh reply, remove any prior draft on the same thread so only one draft per thread
  // ever exists - kills the "opened the wrong (stale) draft" hazard. drafts.list carries each draft's
  // message.threadId, so matching by thread is a single list call plus a delete per stale draft.
  if (!threadId) return 0;
  const r = await gmail.users.drafts.list({ userId: USER_ID, maxResults: 500 });
  const stale = (r.data.drafts || []).filter(d => d.message && d.message.threadId === threadId);
  for (const d of stale) await gmail.users.drafts.delete({ userId: USER_ID, id: d.id });
  return stale.length;
}

const fromAccount = (orig, own) => !!(orig.from && orig.from.value.some(a => own.has((a.address || '').toLowerCase())));

// Every address of the account: its primary one plus every send-as alias.
async function sendAsAddresses(acct) {
  const sendAs = (await gmail.users.settings.sendAs.list({ userId: USER_ID })).data.sendAs || [];
  return { sendAs, own: new Set([acct, ...sendAs.map(s => (s.sendAsEmail || '').toLowerCase())]) };
}

// The To and CC a reply to `orig` goes to, picked by who wrote it:
// - someone else's message: To = its sender; CC = its other To+CC recipients.
// - our OWN sent message: keep its recipients, so a follow-up goes to the people we wrote to, not back to ourselves.
// Only --reply-all and reactions keep that CC; --reply leaves it empty.
// --to overrides To, --cc adds to CC, --exclude and --bcc drop addresses from both, and CC drops anyone in To.
// A reaction passes reaction=true: it answers the person who wrote the message and the people it went to,
// so Reply-To, --to, --cc, and --bcc are ignored. `own` is every address of the account, left out of CC.
function replyRecipients(orig, acct, { reaction = false, own = new Set([acct]) } = {}) {
  // A group address that is also a send-as alias sends other people's mail as its own From, with the
  // writer in Reply-To, so a Reply-To outside the account marks the message as someone else's.
  const fromSelf = fromAccount(orig, own) &&
    !(orig.replyTo && orig.replyTo.value.some(a => a.address && !own.has(a.address.toLowerCase())));
  // When From is a relay/group address (e.g. a Google "shared a file" notification, or Google Groups'
  // "'X' via <Group>" rewrite of an external sender), the real correspondent is usually in Reply-To -
  // prefer it automatically. --to still overrides both, for the cases a Reply-To doesn't catch.
  const replyTo = !reaction && orig.replyTo && orig.replyTo.text;
  const to = args.to && !reaction
    ? args.to
    : (fromSelf
        // Bare addresses, group members included, so --bcc and --exclude match every one whatever its name holds.
        ? (orig.to ? orig.to.value.flatMap(a => a.group || a).map(a => a.address).filter(Boolean).join(', ') : '')
        : (replyTo || (orig.from ? orig.from.text : '')));
  let ccSource = fromSelf
    ? (orig.cc ? orig.cc.value : [])
    : [...(orig.to ? orig.to.value : []), ...(orig.cc ? orig.cc.value : [])];
  if (!args['reply-all'] && !reaction) ccSource = [];
  const allRecips = ccSource
    .map(a => a.address).filter(a => a && !own.has(a.toLowerCase()));
  const ccList = args.cc && !reaction
    ? [...new Set([args.cc, ...allRecips])].join(', ')
    : allRecips.join(', ');
  const drop = [args.exclude, !reaction && args.bcc].filter(Boolean).join(',');
  const keptTo = excludeAddresses(to, drop);
  return { to: keptTo, cc: excludeAddresses(ccList, [drop, keptTo].filter(Boolean).join(',')) };
}

// The account owner's display name, for a From line and the reaction fallback's "<name> reacted via Gmail".
// The send-as setting's name is often blank (Gmail then uses the Google account's name, which the granted
// scopes can't read), so the name on the newest sent message stands in, and the bare address after that.
// `sendAs` is the account's send-as list.
async function senderName(acct, sendAs) {
  const setting = (sendAs.find(s => (s.sendAsEmail || '').toLowerCase() === acct) || {}).displayName;
  if (setting) return setting;
  const sent = await gmail.users.messages.list({ userId: USER_ID, labelIds: ['SENT'], maxResults: 10 });
  for (const m of sent.data.messages || []) {
    const r = await gmail.users.messages.get({ userId: USER_ID, id: m.id, format: 'metadata', metadataHeaders: ['From'] });
    const from = parseAddrs(hdr(indexHeaders(r.data.payload && r.data.payload.headers), 'from'))[0];
    // A message composed through the API carries the bare address as its name; skip those.
    if (from && from.name && !from.name.includes('@') && from.address.toLowerCase() === acct) return from.name;
  }
  return acct;
}

// Stage a Gmail emoji reaction to one message as a draft, for --send-draft to send. A reaction is an
// ordinary threaded reply whose multipart/alternative carries a text/vnd.google.email-reaction+json part
// ({"emoji", "version": 1}) between a plain-text and an HTML fallback - the exact shape Gmail's own
// reaction button sends. How each client shows it is in SKILL.md.
// It reacts to the given message as-is, since the reaction belongs to that message, and leaves any other
// draft on the thread alone, so a reply drafted alongside it survives.
// It refuses the messages Gmail's own UI won't react to - one the account sent, a mailing-list message,
// one the account got only by Bcc, one with more than 20 recipients - since there the fallback email
// would land on everyone - and a message that is itself a reaction.
// It sends from whichever of the account's addresses the message was sent to, as Gmail's own button does.
async function react() {
  if (typeof args.react !== 'string') throw new Error('--react requires =<message-id>');
  const emoji = args.emoji === undefined ? '👍' : String(args.emoji);
  if (!isSingleEmoji(emoji)) throw new Error(`--emoji must be exactly one emoji (got "${emoji}")`);
  const gid = await findMessageId(args.react);
  if (!gid) throw new Error('Message to react to not found in inbox or All Mail.');
  const { parsed: orig, threadId } = await getParsed(gid);
  const acct = await account();
  const { sendAs, own } = await sendAsAddresses(acct);
  if (fromAccount(orig, own)) throw new Error('That message is your own; Gmail reactions go on a message someone else sent.');
  if (!orig.messageId) throw new Error('That message has no Message-ID, so a reaction has nothing to attach to.');
  if (orig.headers.has('list-id')) throw new Error('That message came through a mailing list; Gmail does not take reactions on list mail.');
  const origRecips = [...(orig.to ? orig.to.value : []), ...(orig.cc ? orig.cc.value : [])].map(a => (a.address || '').toLowerCase()).filter(Boolean);
  if (!origRecips.some(a => own.has(a))) throw new Error('This account is not in that message\'s To or Cc (a Bcc or list copy), so Gmail does not take a reaction on it.');
  if (new Set(origRecips).size > 20) throw new Error('That message has more than 20 recipients; Gmail does not take reactions on it.');
  const full = await gmail.users.messages.get({ userId: USER_ID, id: gid, format: 'full' });
  if (isReaction(full.data.payload)) throw new Error('That message is itself an emoji reaction; react to the message it answers instead.');
  const me = origRecips.find(a => own.has(a));
  const name = await senderName(me, sendAs);
  const when = orig.date ? orig.date.toUTCString() : '';
  const origFrom = orig.from ? orig.from.text : '';
  const aboutUrl = 'https://www.google.com/gmail/about/';
  const text = `${emoji}\n\n${name} reacted via Gmail\n<${aboutUrl}>\n\nOn ${when}, ${origFrom} wrote:\n\n` +
    (orig.text || htmlToPlainText(orig.html)).trimEnd().split('\n').map(l => `> ${l}`).join('\n') + '\n';
  const escape = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  const html = `<div><p style="font-size:50px;margin-top:0;margin-bottom:0">${escape(emoji)}</p>` +
    `<p style="margin-top:10px;margin-bottom:0">${escape(name)} reacted via <a href="${aboutUrl}">Gmail</a></p></div>` +
    `<br><div class="gmail_quote"><div dir="ltr" class="gmail_attr">On ${escape(when)}, ${escape(origFrom)} wrote:<br></div>` +
    `<blockquote class="gmail_quote" style="margin:0 0 0 .8ex;border-left:1px #ccc solid;padding-left:1ex">` +
    `${orig.html || escape(orig.text || '').replace(/\n/g, '<br>')}</blockquote></div>`;
  const { to, cc } = replyRecipients(orig, acct, { reaction: true, own });
  if (!to) throw new Error('--exclude removed the message\'s sender; a reaction goes to the person who wrote it.');
  const subject = /^re:/i.test(orig.subject || '') ? orig.subject : `Re: ${orig.subject || ''}`;
  const raw = await new MailComposer({
    from: { name, address: me }, to, cc: cc || undefined, subject,
    inReplyTo: `<${stripId(orig.messageId)}>`,
    references: [orig.references, orig.messageId].flat().filter(Boolean).join(' '),
    alternatives: [
      { contentType: 'text/plain; charset=utf-8', content: text },
      { contentType: 'text/vnd.google.email-reaction+json; charset=utf-8', content: JSON.stringify({ emoji, version: 1 }, null, 2) },
      { contentType: 'text/html; charset=utf-8', content: html },
    ],
  }).compile().build();
  const draftId = await createDraft(unfoldThreadHeaders(raw), threadId);
  if (args.json) { console.log(JSON.stringify({ draftId, from: ((orig.from && orig.from.value[0].address) || '').toLowerCase() })); return; }
  console.log(`Reaction ${emoji} staged in Drafts on "${clean(orig.subject).slice(0, 60)}" from ${origFrom}, to ${[to, cc].filter(Boolean).join(', ')}. Never sent.`);
  console.log(`draft-id: ${draftId}`);
}

async function reply() {
  if (!args['message-id'] || !args['body-file']) {
    throw new Error('--reply and --reply-all require --message-id and --body-file');
  }
  const all = !!args['reply-all'];
  if (all && args.reply) throw new Error('--reply and --reply-all each choose the recipients; pass one');
  if (!all && args.exclude) throw new Error('--exclude narrows a --reply-all');
  const { html, inline: bodyImages } = renderBodyFile();
  let gid = await findMessageId(args['message-id']);
  if (!gid) throw new Error('Original message not found in inbox or All Mail.');
  const givenGid = gid;
  const given = await getParsed(gid);
  const threadId = given.threadId;
  const acct = await account();
  // Thread off the newest real message in the thread, not the id handed in: a correspondent-filtered search
  // hides later messages (including our own), so the given id is often stale. --exact-message keeps the given id.
  // --reply answers the message named, so it threads off that one.
  if (!args['exact-message'] && all) {
    const t = await gmail.users.threads.get({ userId: USER_ID, id: threadId, format: 'full' });
    const latest = pickLatest(t.data.messages);
    if (latest && latest.id !== gid) {
      gid = latest.id;
      const idx = indexHeaders(latest.payload && latest.payload.headers);
      const sent = new Date(Number(latest.internalDate)).toLocaleString('en-US', { timeZone: 'America/Chicago', dateStyle: 'medium', timeStyle: 'short' });
      console.log(`Given message is not the newest in its thread; threading off the newest instead: "${clean(decodeMimeWords(hdr(idx, 'subject'))).slice(0, 60)}" from ${fromList(parseAddrs(hdr(idx, 'from')))} sent ${sent} Central (${hdr(idx, 'message-id')}). Pass --exact-message to thread off the given id.`);
    } else {
      console.log('Threading off the given message (it is the newest in its thread).');
    }
  }
  const { parsed: orig } = gid === givenGid ? given : await getParsed(gid);

  const when = orig.date ? orig.date.toUTCString() : '';
  const quoted = `<br><br>On ${when}, ${orig.from ? orig.from.text : ''} wrote:<br>` +
    `<blockquote style="margin:0 0 0 .8ex;border-left:1px solid #ccc;padding-left:1ex">` +
    `${orig.html || (orig.text || '').replace(/\n/g, '<br>')}</blockquote>`;
  const refs = [orig.references, orig.messageId].flat().filter(Boolean).join(' ');
  const subject = args.subject ? String(args.subject) : /^re:/i.test(orig.subject || '') ? orig.subject : `Re: ${orig.subject || ''}`;
  // Looked up before any earlier draft is deleted, so a failed lookup loses nothing.
  const { own } = await sendAsAddresses(acct);
  const dropped = await dropDraftsInThread(threadId);
  const { to: toFinal, cc: ccFinal } = replyRecipients(orig, acct, { own });
  const raw = await buildMime({
    to: toFinal, cc: ccFinal || undefined, bcc: args.bcc, subject, html: withSignature(html + inlineImagesHtml()) + (args['no-quote'] ? '' : quoted),
    inReplyTo: orig.messageId, references: refs, bodyImages,
  });
  const draftId = await createDraft(raw, threadId);
  const note = dropped ? ` (replaced ${dropped} prior draft on this thread)` : '';
  console.log(`Draft reply staged in Drafts (re: "${clean(subject).slice(0, 60)}")${note}. Review in Gmail; never sent.`);
  console.log(`draft-id: ${draftId}`);
  printAttachmentLines(bodyImages);
}

async function draftNew() {
  if (!args.to || !args.subject || !args['body-file']) {
    throw new Error('--draft-new requires --to, --subject, and --body-file');
  }
  const { html, inline: bodyImages } = renderBodyFile();
  const raw = await buildMime({ to: args.to, cc: args.cc || undefined, bcc: args.bcc, subject: args.subject, html: withSignature(html + inlineImagesHtml()), bodyImages });
  const draftId = await createDraft(raw, null);
  console.log(`Draft staged in Drafts to ${args.to}. Review in Gmail; never sent.`);
  console.log(`draft-id: ${draftId}`);
  printAttachmentLines(bodyImages);
}

async function sendDraft() {
  // Promote ONE staged draft to a real send: drafts.send transmits it and removes it from Drafts (Gmail
  // files the sent copy in Sent). This is the only path that emits real mail; when it may run is the
  // document-authoring skill's "When a message sends".
  if (!args['draft-id']) throw new Error('--send-draft requires --draft-id (the id printed when the draft was staged)');
  const draftId = String(args['draft-id']);
  let subject = '', rcpt = [];
  try {
    const g = await gmail.users.drafts.get({ userId: USER_ID, id: draftId, format: 'metadata' });
    const idx = indexHeaders(g.data.message && g.data.message.payload && g.data.message.payload.headers);
    subject = decodeMimeWords(hdr(idx, 'subject'));
    rcpt = ['to', 'cc', 'bcc'].flatMap(h => parseAddrs(hdrAll(idx, h))).map(a => a.address).filter(Boolean);
  } catch (e) {
    throw new Error(`No draft with id ${draftId} in Drafts. Re-stage the draft and use the draft-id it prints. (${e.message})`);
  }
  if (!rcpt.length) throw new Error('Draft has no recipients; refusing to send.');
  const sent = await gmail.users.drafts.send({ userId: USER_ID, requestBody: { id: draftId } });
  console.log(`Sent to ${rcpt.join(', ')} (subject: "${clean(subject).slice(0, 60)}"). Draft removed; copy is in Sent.`);
  if (sent.data && sent.data.id) console.log(`sent-id: ${sent.data.id}`);
}

async function deleteDraft() {
  const draftId = String(args['delete-draft']);
  try {
    await gmail.users.drafts.delete({ userId: USER_ID, id: draftId });
    console.log(`Deleted draft ${draftId} from Drafts.`);
  } catch (e) {
    const status = e.code || (e.response && e.response.status);
    if (status === 404) { console.log(`No draft with id ${draftId} in Drafts (already deleted?).`); return; }
    throw e;
  }
}

async function archive() {
  const gid = await findMessageId(args.archive);
  if (!gid) { console.log('Message not found (already cleared?).'); return; }
  // Removing the INBOX label leaves the message in All Mail - Gmail's archive. Unlike Trash there's no
  // 30-day purge timer; the message just leaves the inbox. A no-op if it's already out of the inbox.
  await gmail.users.messages.modify({ userId: USER_ID, id: gid, requestBody: { removeLabelIds: ['INBOX'] } });
  console.log(`Archived (left the inbox, kept in All Mail) id ${stripId(args.archive).slice(0, 40)}.... Find it in All Mail or search.`);
}

async function check() {
  const prof = await gmail.users.getProfile({ userId: USER_ID });
  const lbl = await gmail.users.labels.get({ userId: USER_ID, id: 'INBOX' });
  console.log(`Signed in as ${prof.data.emailAddress}. Inbox has ${lbl.data.messagesTotal} message(s).`);
}

// Surface API/auth failures with an actionable hint. An insufficient-scope or invalid-grant error means
// the cached token predates a scope change (or was revoked) - the fix is re-running the one-time sign-in.
function describeError(e) {
  const data = e.response && e.response.data;
  let msg = e.message;
  if (data && data.error) msg = data.error.message || data.error_description || data.error || msg;
  const blob = `${msg} ${JSON.stringify(data || {})}`;
  if (/insufficient|scope|invalid_grant|unauthorized/i.test(blob) && !msg.includes('gmail-auth.js')) {
    return `${msg} - sign in again, then retry: ${signInCommand()}`;
  }
  return msg;
}

// The IMAP paths run unattended inside the drainer poller, which gives each node call 90 seconds. Ending
// the run a little before that means a stuck run reports its own one-line reason instead of being cut off.
const IMAP_RUN_DEADLINE_MS = 75 * 1000;

(async () => {
  // A valueless one would be ignored, leaving visible a person meant to be hidden or dropped.
  for (const flag of ['bcc', 'exclude']) {
    if ([true, ''].includes(args[flag])) throw new Error(`--${flag} requires =<addr[,addr]>`);
  }
  if (args['list-inbox-imap'] || args['show-imap'] ||args['auth-imap'] || args['save-attachments-imap']) {
    exitIfStillRunningAfter(IMAP_RUN_DEADLINE_MS, 'IMAP operation');
  }
  if (args['list-inbox-imap']) return await listInboxImap(); // IMAP paths below - no REST/OAuth client needed
  if (args['show-imap']) return await showImap();
  if (args['auth-imap']) return await authImap();
  if (args['save-attachments-imap']) return await saveAttachmentsImap();
  if (args['sent-since']) return await sentSince();
  const authClient = getAuthedClient();
  gmail = google.gmail({ version: 'v1', auth: authClient });
  await assertAccountEmail(authClient); // wrong-mailbox guard before any REST operation runs
  if (args['list-inbox']) return await listFolder('INBOX', 'INBOX');
  if (args['list-drafts']) return await listDrafts();
  if (args['show-draft']) return await showDraft();
  if (args['save-attachments']) return await saveAttachments();
  if (args.show) return await show();
  if (args.auth) return await auth();
  if (args.thread) return await thread();
  if (args.reply || args['reply-all']) return await reply();
  if (args.react) return await react();
  if (args['draft-new']) return await draftNew();
  if (args['send-draft']) return await sendDraft();
  if (args['delete-draft']) return await deleteDraft();
  if (args.archive) return await archive();
  if (args['list-sent']) return await listFolder('SENT', 'Sent Mail');
  if (args.search) return await search();
  if (args.check) return await check();
  throw new Error('Specify --list-inbox, --list-inbox-imap, --list-sent, --search, --list-drafts, --show-draft, --save-attachments, --save-attachments-imap, --show, --show-imap, --auth, --auth-imap, --thread, --reply, --reply-all, --react, --draft-new, --send-draft, --delete-draft, --archive, or --check');
})().catch(e => { console.error('Error:', describeError(e)); process.exit(1); });
