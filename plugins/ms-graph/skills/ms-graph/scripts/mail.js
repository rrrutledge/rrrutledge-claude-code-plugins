// Read / draft / send personal Outlook mail via Microsoft Graph.
//
// List unread:   node mail.js --list-unread [--top=30]
//                (inbox unread, newest-first; one block per message with id + webLink)
// List inbox:    node mail.js --list-inbox [--top=50] [--json]
//                (inbox read+unread, newest-first; count-capped by --top; --json emits a
//                 structured array for scripts, each with a hasAttachments flag)
// List junk:     node mail.js --list-junk [--top=50] [--json]
//                (Junk Email folder, read+unread, newest-first; same shape as --list-inbox)
// List drafts:   node mail.js --list-drafts [--top=30]
//                (drafts folder, most-recently-edited first; same block format with id)
// Search:        node mail.js --search="Okafor" [--top=10] [--folder=sent]
//                (flags any result still sitting in Drafts with a "[DRAFT - NOT SENT]" tag,
//                 so a drafted-but-unsent reply is never mistaken for a sent message. Without
//                 --folder, searches the whole mailbox; --folder=sent scopes to Sent Items -
//                 the send-confidence familiarity count reads a recipient's prior-sent count
//                 this way, e.g. --search="to:name@example.com" --folder=sent.)
// Recent:        node mail.js --recent [--minutes=15]
//                (every message that arrived in the last N minutes, in any folder but Sent Items, newest first, each
//                 with its folder and a [CODE?] tag when the subject reads like a sign-in
//                 code; the arrivals lookup for an emailed sign-in code.)
// Sent since:    node mail.js --sent-since=<YYYY-MM-DD> [--json]
//                (every Sent Items message sent on or after that day, oldest first: id, conversationId,
//                 To and Cc addresses, send time, and the plain-text body; read-only - the
//                 send-confidence outcome sweep matches staged drafts against it)
// Show one:      node mail.js --show=<messageId> [--html]
//                (default emits the body as plain text. --html emits the raw HTML body.content instead
// - the way to recover a newsletter's hosted-PDF link, or its inline/"view in browser"
//                 content, that the plaintext view strips out. Prints a "*** DRAFT - NOT SENT ***"
//                 banner up top when the message is still sitting in Drafts, and an "Attachments:"
//                 header line naming each file attachment when it carries any. An inline image
//                 prints as `[image: <alt text>]` where it sits in the body, and each one of 10 KB or
//                 more is named on an "Inline images:" header line: it is part of the message, so a
//                 reader saves it with --get-attachments and looks at it.)
// Auth headers:  node mail.js --auth=<messageId>
//                (emits a JSON object with the message's envelope-authentication headers as the
//                 receiving system stamped them - the raw Authentication-Results value(s) and any
//                 Received-SPF value(s), plus the From. This is the SPF/DKIM/DMARC provenance the
//                 spoofable From: line can't give; the drainer's security screen reads it per item.
//                 Also carries any List-Unsubscribe value(s), the bulk-mail marker.)
// Thread:        node mail.js --thread=<conversationId> [--json]
//                (every message in the conversation across all folders, oldest first: id, from, fromMe,
//                 sent time, isDraft. Read-only; the drainer's acknowledgement sweep reads it to see
//                 whether Russell already wrote on the thread.)
// Draft a reply: node mail.js --reply|--reply-all --message-id=<id> --body-file=reply.md [--attach=file1.pdf,file2.png] [--exclude=a@x,b@y]
//                (creates a DRAFT reply in the thread; never sends. --reply goes to the message's sender
//                 alone, or to its To recipients when the message is the user's own; --reply-all goes to
//                 everyone on it. --exclude, with --reply-all, drops those addresses
//                 from To and Cc (bare address, case-insensitive), for a reply to only some of the people
//                 that stays in the conversation; prints
//                 `draft-id: <id>`, the full id --send-draft takes, and the draft's `to:` and `cc:`. --body-file is Markdown -
//                 blank-line paragraphs, lists, **bold**, and links all render as HTML; raw HTML
//                 passes through. --attach adds file attachments, same syntax as --draft-new.)
// Draft new:     node mail.js --draft-new --to="a@x,b@y" --subject="..." --body-file=msg.md \
//                  [--cc=c@z] [--attach=file1.pdf,file2.png] [--replace] [--text]
//                (creates a fresh DRAFT to specific recipients; never sends. --body-file is Markdown
//                 (same as a reply). --attach adds file attachments; --replace, once the new draft
//                 is built, deletes the other drafts with the same subject so re-runs don't pile up duplicates; --text
//                 sends the body-file as literal plain text instead of rendering the Markdown.
//                 In --reply, --reply-all, and --draft-new, an image in the body file whose source is a local file -
//                 `![alt](photo.jpg)` or `<img src="photo.jpg" width="400">` - is embedded inline at
//                 that spot (relative paths resolve against the body file's folder; wrap a path with
//                 spaces in <>). All three print one `attachment: <absolute path>` line per --attach file,
//                 and one `attachment: <absolute path> (inline)` line per inline image.)
// Send to self:  node mail.js --send-self --subject="..." --body-file=note.txt
//                (sends a plain-text mail to your own inbox; handy for phone copy-paste)
// Send a draft:  node mail.js --send-draft --message-id=<draftId>
//                (promotes ONE staged draft - from --reply, --reply-all, or --draft-new - to a real send via
//                 Graph's own send action; transmits exactly what's saved in Drafts, then Graph
//                 auto-files the sent copy in Sent Items. Run it only as the document-authoring
//                 skill's "When a message sends" allows.)
// Delete one:    node mail.js --delete=<messageId>
//                (moves the message to Archive - reversible, keeps it searchable, never a permanent purge)
// Not junk:      node mail.js --not-junk=<messageId>
//                (un-junks a message: moves it to Inbox and reports it "not junk" to Microsoft's
//                 filter so future mail from that sender is less likely to be misfiled. Uses the
//                 beta reportMessage action; falls back to a plain move-to-Inbox if that ever fails.)
// Report phish:  node mail.js --report-phish=<messageId>
//                (reports a message to Microsoft as phishing - retrains the filter - and moves it to
//                 Junk Email. Reversible: recoverable from Junk. Beta reportMessage action; falls back
//                 to a plain move-to-Junk if that ever fails.)
// Unsubscribe:   node mail.js --unsubscribe=<messageId>
//                (unsubscribes from a marketing sender via its List-Unsubscribe header - an https
//                 one-click POST when offered, else a GET that may need a confirmation click. A
//                 mailto-only sender is surfaced to send by hand. For mail addressed to the user
//                 alone, never a shared list/group he doesn't own - archive-rule those instead.)
// Get attachments: node mail.js --get-attachments=<messageId> [--content-only] [--out-dir=.tmp]
//                (downloads every file attachment on a message, inline images included, to --out-dir,
//                 default the current directory; prints each saved path. --content-only saves what
//                 --show names: the files and the inline images of 10 KB or more, leaving out signature
//                 icons. Skips non-file attachments, e.g. reference attachments Graph can't materialize
//                 as bytes.)
//
// --- Inbox rules (server-side filters) ---
// List rules:    node mail.js --list-rules [--json]
// Create rule:   node mail.js --create-rule --name="Corporate Subjects" \
//                  --subject-contains="A||B||C" [--body-contains=..] [--from-contains=..] \
//                  [--subject-or-body=..] [--except-from="gmail.com||outlook.com||icloud.com"] \
//                  --move-to=archive [--mark-read] [--delete-msg] [--no-stop]
//                (move-to takes a well-known folder id: 'archive' or 'deleteditems'.
//                 --except-from is the personal-domain fence. Multi-value flags split on `||`.
//                 Rules stop-processing by default; --no-stop disables that.)
// Append phrase: node mail.js --append-rule="Corporate Subjects" --subject-contains="D||E" [--body-contains=..] [--from-contains=..]
//                (adds phrases to an existing rule by id or display name - the "add to bucket" op)
// Delete rule:   node mail.js --delete-rule="<ruleId or name>"

const fs = require('fs');
const path = require('path');
const { marked } = require('marked');
// Markdown reads any run of blank lines as one paragraph break. Each blank line past the first renders as
// a <br>, so spacing the author wrote, such as above a sign-off name, survives. The data-blank mark
// tells toText which breaks to keep when it collapses the newlines that stacked tags leave.
marked.use({ extensions: [{ name: 'space', renderer: t => '<br data-blank>'.repeat(Math.max(0, t.raw.split('\n').length - 3)) }] });
const { getGraphClient } = require('./graph-client');
const { contentFiles, savedNames, headerLines } = require('./content-files');

// Outlook's own compose editor stamps newly-typed text with Calibri 12pt black. An HTML body posted
// via the API with no font-family renders in the client's fallback font instead (often a serif), so
// if Russell types alongside it, his edits visibly mismatch the drafted text. A style on <body> alone
// doesn't survive - Outlook re-normalizes the whole draft the moment it's opened for editing, and that
// pass drops an inherited body-level font from the existing paragraphs (confirmed: it stamped a
// Russell-typed addition with explicit Calibri while leaving the pre-existing paragraphs unstyled).
// Match Outlook's own per-paragraph convention instead - the same margin + font style it stamps on
// text as you type - so the styling reads as Outlook's own and survives that normalization pass.
// Lists, table cells and headings carry text outside any <p> (a Markdown list renders as bare <li>
// elements), so they are stamped too: lists and cells get the font without paragraph margins, and
// headings get the family and color while keeping their own size. The "already styled" check is per
// tag: raw HTML that wants its own font sets it on each of these tags, since a container's is overridden.
const HEADING_STYLE = 'font-family:Calibri,Helvetica,sans-serif; color:rgb(0,0,0)';
const TEXT_STYLE = `${HEADING_STYLE}; font-size:12pt`;
const DEFAULT_FONT_STYLE = `margin-top:1em; margin-bottom:1em; ${TEXT_STYLE}`;
function withDefaultFont(html) {
  let styled = html.replace(/<(p|ul|ol|li|td|th|h[1-6])(\s[^>]*)?>/gi, (m, tag, attrs) => {
    attrs = attrs || '';
    if (/style\s*=/i.test(attrs)) return m; // already styled - leave it
    const name = tag.toLowerCase();
    const style = name === 'p' ? DEFAULT_FONT_STYLE : name.startsWith('h') ? HEADING_STYLE : TEXT_STYLE;
    return `<${tag}${attrs} style="${style}">`;
  });
  // A bare fragment gets a wrapping <p>; a <p> cannot contain a list, table or heading, so those stand alone.
  if (!/<(p|ul|ol|table|h[1-6])[\s>]/i.test(styled)) styled = `<p style="${DEFAULT_FONT_STYLE}">${styled}</p>`;
  return styled;
}

// A --body-file is authored as Markdown (matching the gmail skill), so blank-line-separated
// paragraphs, `1.`/`-` lists, **bold**, and [links](url) render as structured HTML with their line
// breaks intact instead of collapsing into one run-on block. Raw HTML in the file passes through,
// with the default font stamped on its unstyled text blocks (see withDefaultFont). `--text` (draft-new)
// bypasses this to send the file as literal plain text.
// Returns { html, inline }: inline is the inline-image attachments the html references (see inlineImages).
// A Markdown image path's backslashes become forward slashes first: Markdown reads a backslash before
// punctuation as an escape and drops it, so a Windows path like `C:\repo\.tmp\a.jpg` would otherwise
// lose the separator before `.tmp`.
function renderBody(md, baseDir = '.') {
  const slashed = md.replace(/(!\[[^\]\n]*\]\(\s*<?)([^)>\n]+)/g, (m, open, dest) => open + dest.replace(/\\/g, '/'));
  return inlineImages(withDefaultFont(marked.parse(slashed.trimEnd())), baseDir);
}

// The image types mail clients show inline; any other file type arrives as a broken picture.
const IMAGE_TYPES = { '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.gif': 'image/gif',
  '.webp': 'image/webp', '.bmp': 'image/bmp' };

// An image in the body file whose source is a local file - Markdown `![alt](photo.jpg)` or raw
// `<img src="photo.jpg" width="400">` - becomes an inline attachment shown at that spot in the message.
// Its src is rewritten to `cid:<id>` and the file is attached as a Graph fileAttachment with isInline
// and the matching contentId. A relative
// path resolves against the body file's folder. A source with a scheme (https:, cid:, data:) or a
// protocol-relative `//host` is left alone. An image with no style of its own gets max-width:100% and
// height:auto so a full-size phone photo fits the reading pane without stretching.
// marked percent-encodes the src (a space becomes %20), so it is decoded before use.
function inlineImages(html, baseDir) {
  const byPath = new Map();
  const out = html.replace(/<img\b[^>]*>/gi, (tag) => {
    const m = tag.match(/\ssrc\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))/i);
    const raw = m && (m[1] ?? m[2] ?? m[3]);
    if (!m || /^([a-z][a-z0-9+.-]+:|\/\/)/i.test(raw)) return tag;
    let src = raw.replace(/&amp;/g, '&');
    try { src = decodeURI(src); } catch { /* keep as written */ }
    const file = path.resolve(baseDir, src);
    if (!fs.existsSync(file)) throw new Error(`inline image not found: ${file} (from src="${raw}" in the body file)`);
    const contentType = IMAGE_TYPES[path.extname(file).toLowerCase()];
    if (!contentType) throw new Error(`inline image must be ${Object.keys(IMAGE_TYPES).join(' ')}: ${file}`);
    if (!byPath.has(file)) {
      byPath.set(file, {
        '@odata.type': '#microsoft.graph.fileAttachment',
        name: path.basename(file),
        contentType,
        contentBytes: fs.readFileSync(file).toString('base64'),
        isInline: true,
        contentId: `inline${byPath.size + 1}-${path.basename(file).replace(/[^A-Za-z0-9.]/g, '_')}`,
      });
    }
    const rewritten = tag.replace(m[0], ` src="cid:${byPath.get(file).contentId}"`);
    return /\sstyle\s*=/i.test(rewritten) ? rewritten : rewritten.replace(/^<img\b/i, '<img style="max-width:100%; height:auto"');
  });
  return { html: out, inline: [...byPath.entries()].map(([file, attachment]) => ({ file, attachment })) };
}

const args = Object.fromEntries(
  process.argv.slice(2).map(a => {
    const m = a.match(/^--([^=]+)(?:=(.*))?$/);
    return m ? [m[1], m[2] ?? true] : [a, true];
  })
);

const addr = (r) => r?.emailAddress ? `${r.emailAddress.name || ''} <${r.emailAddress.address}>` : '?';
const strip = (html) => (html || '')
  .replace(/<style[\s\S]*?<\/style>/gi, '').replace(/<[^>]+>/g, ' ')
  .replace(/&nbsp;/g, ' ').replace(/\s+/g, ' ').trim();

// Multi-line plain-text view of an HTML body for --show: block boundaries (paragraphs, line breaks,
// list items, table rows, headings, quoted-reply blocks) become newlines so a reader can see how the
// message is paragraphed. Runs of blank lines collapse to one, apart from the ones renderBody marked.
const toText = (html) => (html || '')
  .replace(/<style[\s\S]*?<\/style>/gi, '')
  .replace(/<br data-blank[^>]*>/gi, '\0')
  .replace(/<br\s*\/?>/gi, '\n')
  .replace(/<img\b[^>]*\ssrc\s*=\s*"cid:([^"]*)"[^>]*>/gi, (tag, cid) =>
    `[image: ${(tag.match(/\salt\s*=\s*"([^"]+)"/i) || [])[1] || cid}]`)
  .replace(/<\/(p|h[1-6]|blockquote|table)>/gi, '\n\n')
  .replace(/<\/(div|li|tr|ul|ol)>/gi, '\n')
  .replace(/<(hr)\b[^>]*>/gi, '\n')
  .replace(/<[^>]+>/g, '')
  .replace(/&nbsp;/g, ' ').replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>')
  .replace(/&quot;/g, '"').replace(/&#0*39;/g, "'")
  .replace(/\r/g, '')
  .replace(/[ \t]+/g, ' ').replace(/ ?\n ?/g, '\n')
  .replace(/\n{3,}/g, '\n\n').replace(/\0/g, '\n').trim();

async function listUnread(client) {
  const data = await client.api('/me/mailFolders/inbox/messages')
    .filter('isRead eq false')
    .orderby('receivedDateTime desc')
    .top(parseInt(args.top || '30', 10))
    .select('id,conversationId,subject,from,toRecipients,receivedDateTime,bodyPreview,webLink')
    .get();
  const msgs = data.value || [];
  if (!msgs.length) { console.log('No unread messages.'); return; }
  console.log(`${msgs.length} unread message(s), newest first:`);
  for (const m of msgs) {
    console.log(`\n--- ${m.receivedDateTime?.slice(0, 16)}  |  ${m.subject}`);
    console.log(`    from: ${addr(m.from)}`);
    console.log(`    id:   ${m.id}`);
    console.log(`    link: ${m.webLink}`);
    console.log(`    > ${(m.bodyPreview || '').replace(/\s+/g, ' ').slice(0, 200)}`);
  }
}

async function listInbox(client) {
  // Count-capped by --top (default 50); newest-first, no time window - the keeper drains the
  // whole inbox a batch at a time across cycles.
  const data = await client.api('/me/mailFolders/inbox/messages')
    .orderby('receivedDateTime desc')
    .top(parseInt(args.top || '50', 10))
    .select('id,conversationId,subject,from,toRecipients,ccRecipients,receivedDateTime,bodyPreview,webLink,isRead,hasAttachments')
    .get();
  const msgs = data.value || [];
  if (args.json) {
    // The mailbox owner's own address, so a consumer can tell a message he sent from inbound mail. On any
    // lookup failure myAddr stays empty → fromMe/toMe are false.
    let myAddr = '';
    try {
      myAddr = await myAddress(client);
    } catch { /* leave myAddr empty */ }
    // hasAttachments is Graph's own flag: true when the message carries a file attachment, false when its
    // only attachments are inline images (a signature logo), so it marks a message that delivers a file.
    console.log(JSON.stringify(msgs.map(m => ({
      id: m.id, conversationId: m.conversationId, subject: m.subject,
      from: addr(m.from), fromAddress: m.from?.emailAddress?.address || '',
      fromMe: !!myAddr && (m.from?.emailAddress?.address || '').toLowerCase() === myAddr,
      toMe: !!myAddr && (m.toRecipients || []).some(r => (r.emailAddress?.address || '').toLowerCase() === myAddr),
      recipients: [...(m.toRecipients || []), ...(m.ccRecipients || [])].map(r => r.emailAddress?.address || ''),
      received: m.receivedDateTime, isRead: m.isRead, webLink: m.webLink,
      hasAttachments: !!m.hasAttachments,
      preview: (m.bodyPreview || '').replace(/\s+/g, ' ').slice(0, 300),
    })), null, 2));
    return;
  }
  if (!msgs.length) { console.log('No inbox messages.'); return; }
  console.log(`${msgs.length} inbox message(s) (newest first):`);
  for (const m of msgs) {
    console.log(`\n--- ${m.receivedDateTime?.slice(0, 16)}  |  ${m.isRead ? 'read ' : 'UNREAD'} | ${m.subject}`);
    console.log(`    from: ${addr(m.from)}`);
    console.log(`    id:   ${m.id}`);
    console.log(`    link: ${m.webLink}`);
    console.log(`    > ${(m.bodyPreview || '').replace(/\s+/g, ' ').slice(0, 200)}`);
  }
}

async function listJunk(client) {
  // Same shape as listInbox, reading the Junk Email folder instead - kept as a separate function
  // (not a shared helper) so each stays a simple, self-contained read of its own well-known folder.
  const data = await client.api('/me/mailFolders/junkemail/messages')
    .orderby('receivedDateTime desc')
    .top(parseInt(args.top || '50', 10))
    .select('id,conversationId,subject,from,toRecipients,receivedDateTime,bodyPreview,webLink,isRead')
    .get();
  const msgs = data.value || [];
  if (args.json) {
    // The mailbox owner's own address, so a consumer can tell a message he sent from inbound mail. On any
    // lookup failure myAddr stays empty → fromMe/toMe are false.
    let myAddr = '';
    try {
      myAddr = await myAddress(client);
    } catch { /* leave myAddr empty */ }
    console.log(JSON.stringify(msgs.map(m => ({
      id: m.id, conversationId: m.conversationId, subject: m.subject,
      from: addr(m.from), fromAddress: m.from?.emailAddress?.address || '',
      fromMe: !!myAddr && (m.from?.emailAddress?.address || '').toLowerCase() === myAddr,
      toMe: !!myAddr && (m.toRecipients || []).some(r => (r.emailAddress?.address || '').toLowerCase() === myAddr),
      received: m.receivedDateTime, isRead: m.isRead, webLink: m.webLink,
      preview: (m.bodyPreview || '').replace(/\s+/g, ' ').slice(0, 300),
    })), null, 2));
    return;
  }
  if (!msgs.length) { console.log('No junk messages.'); return; }
  console.log(`${msgs.length} junk message(s) (newest first):`);
  for (const m of msgs) {
    console.log(`\n--- ${m.receivedDateTime?.slice(0, 16)}  |  ${m.isRead ? 'read ' : 'UNREAD'} | ${m.subject}`);
    console.log(`    from: ${addr(m.from)}`);
    console.log(`    id:   ${m.id}`);
    console.log(`    link: ${m.webLink}`);
    console.log(`    > ${(m.bodyPreview || '').replace(/\s+/g, ' ').slice(0, 200)}`);
  }
}

async function del(client) {
  await client.api(`/me/messages/${args.delete}/move`).post({ destinationId: 'archive' });
  console.log(`Moved to Archive (id ${String(args.delete).slice(0, 20)}...). Reversible, and searchable later.`);
}

async function notJunk(client) {
  const id = args['not-junk'];
  try {
    // Beta-only: the stable markAsNotJunk action was retired Dec 2025. reportMessage is Microsoft's
    // documented replacement - it both moves the message to Inbox and retrains the junk filter.
    await client.api(`/me/messages/${id}/reportMessage`).version('beta')
      .post({ IsMessageMoveRequested: true, ReportAction: 'notJunk' });
    console.log(`Reported "not junk" and moved to Inbox (id ${String(id).slice(0, 20)}...).`);
  } catch (e) {
    // Beta endpoints can change without notice; degrade to "still un-junks the message" rather
    // than a hard failure.
    await client.api(`/me/messages/${id}/move`).post({ destinationId: 'inbox' });
    console.log(`reportMessage (beta) failed [${e.message}] - fell back to a plain move to Inbox `
      + `(id ${String(id).slice(0, 20)}...). Filter was not retrained.`);
  }
}

async function reportPhish(client) {
  const id = args['report-phish'];
  // The beta reportMessage action notJunk uses, in the other direction: report the message to Microsoft
  // (retraining the filter) and, with IsMessageMoveRequested, move it out of the inbox to Junk Email.
  // Reversible - the message stays recoverable from Junk. Personal Outlook.com accepts ReportAction
  // 'junk' but not 'phishing', so try 'phishing' first (work/enterprise), fall back to 'junk', and only
  // then to a plain move that at least gets it out of the inbox.
  for (const action of ['phishing', 'junk']) {
    try {
      await client.api(`/me/messages/${id}/reportMessage`).version('beta')
        .post({ IsMessageMoveRequested: true, ReportAction: action });
      console.log(`Reported ${action} and moved to Junk Email (id ${String(id).slice(0, 20)}...).`);
      return;
    } catch (e) {
      if (action === 'junk') {
        await client.api(`/me/messages/${id}/move`).post({ destinationId: 'junkemail' });
        console.log(`reportMessage (beta) failed [${e.message}] - fell back to a plain move to Junk `
          + `Email (id ${String(id).slice(0, 20)}...). Filter was not retrained.`);
      }
    }
  }
}

async function unsubscribe(client) {
  // Unsubscribe from a marketing sender using its RFC 2369 List-Unsubscribe header (and RFC 8058
  // one-click where offered). Reserve this for mail addressed to the user alone - a shared list or
  // group he doesn't own should get a his-side archive rule instead, never an unsubscribe that drops
  // other people. Prefer an https one-click POST; fall back to a GET (which may need a confirmation
  // click on the landing page); a mailto-only sender is surfaced for the user to send himself, since
  // this tool never sends mail.
  const id = args['unsubscribe'];
  const msg = await client.api(`/me/messages/${id}`)
    .select('subject,internetMessageHeaders').get();
  const headers = msg.internetMessageHeaders || [];
  const get = name => (headers.find(h => h.name.toLowerCase() === name) || {}).value || '';
  const lu = get('list-unsubscribe');
  const lup = get('list-unsubscribe-post');
  console.log(`Subject: ${msg.subject}`);
  if (!lu) { console.log('No List-Unsubscribe header - use the sender footer link by hand.'); return; }
  const urls = [...lu.matchAll(/<([^>]+)>/g)].map(m => m[1]);
  const https = urls.find(u => /^https?:/i.test(u));
  const mailto = urls.find(u => /^mailto:/i.test(u));
  if (https && /one-click/i.test(lup)) {
    const r = await fetch(https, { method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      body: 'List-Unsubscribe=One-Click' });
    console.log(`One-click POST -> ${https}\n  HTTP ${r.status} ${r.statusText}`);
  } else if (https) {
    const r = await fetch(https, { method: 'GET', headers: { 'User-Agent': 'Mozilla/5.0' } });
    console.log(`GET -> ${https}\n  HTTP ${r.status} ${r.statusText} (may need a confirmation click)`);
  } else if (mailto) {
    console.log(`Only a mailto unsubscribe is offered - send it yourself: ${mailto}`);
  }
}

async function getAttachments(client) {
  const id = args['get-attachments'];
  const outDir = args['out-dir'] || '.';
  fs.mkdirSync(outDir, { recursive: true });
  const data = await client.api(`/me/messages/${id}/attachments`).get();
  const atts = args['content-only'] ? contentFiles(data.value || []) : data.value || [];
  if (!atts.length) { console.log('No attachments on this message.'); return []; }
  const names = savedNames(atts);
  const saved = [];
  for (const [i, a] of atts.entries()) {
    if (a['@odata.type'] !== '#microsoft.graph.fileAttachment' || !a.contentBytes) {
      console.log(`Skipped (not a downloadable file attachment): ${a.name} [${a['@odata.type']}]`);
      continue;
    }
    const outPath = path.join(outDir, names[i]);
    fs.writeFileSync(outPath, Buffer.from(a.contentBytes, 'base64'));
    saved.push(outPath);
    console.log(`Saved: ${outPath} (${a.contentType || 'unknown type'}, ${a.size} bytes)`);
  }
  return saved;
}

// Subject words that mark a message as carrying a sign-in code. The match only tags a line; every arrival
// in the window is printed, since a site can phrase its code mail any way. The match reads the subject alone,
// because ordinary mail (a failed CI pipeline, an ad) mentions "code" in its body often enough that a body match would tag most arrivals.
// The words name the code itself rather than the sign-in, since a sign-in alert ("New sign-in to your account") carries no code.
const CODE_WORDS = /pass ?code|one[- ]time|\bcode\b|verif|\botp\b/i;

// Graph $search ranks by relevance and can't be ordered, so this uses $filter, which can; the ordered
// property leads the filter, as Graph requires.
async function recent(client) {
  const minutes = Math.max(parseInt(args.minutes, 10) || 15, 1);
  const since = new Date(Date.now() - minutes * 60000).toISOString().replace(/\.\d+Z$/, 'Z');
  const sent = (await client.api('/me/mailFolders/sentitems').select('id').get()).id;
  const data = await client.api('/me/messages')
    .filter(`receivedDateTime ge ${since} and isDraft eq false and parentFolderId ne '${sent}'`)
    .orderby('receivedDateTime desc')
    .top(50)
    .select('id,subject,from,receivedDateTime,parentFolderId')
    .get();
  const msgs = data.value || [];
  if (!msgs.length) { console.log(`Nothing arrived in the last ${minutes} minutes, in any folder.`); return; }
  const capped = data['@odata.nextLink'] ? ' (the newest 50; more arrived)' : '';
  console.log(`${msgs.length} message(s) from the last ${minutes} minutes${capped}, any folder, newest first:`);
  const folderIds = [...new Set(msgs.map(m => m.parentFolderId))];
  const folders = new Map(await Promise.all(folderIds.map(id => client.api(`/me/mailFolders/${id}`)
    .select('displayName').get().then(f => [id, f.displayName], () => [id, '?']))));
  for (const m of msgs) {
    const at = new Date(m.receivedDateTime).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit', timeZoneName: 'short' });
    const tag = CODE_WORDS.test(m.subject || '') ? '[CODE?] ' : '';
    console.log(`\n--- ${at}  |  ${tag}${m.subject || '(no subject)'}  [${folders.get(m.parentFolderId)}]`);
    console.log(`    from: ${addr(m.from)}`);
    console.log(`    id:   ${m.id}`);
  }
}

// Well-known folder ids --folder accepts (only the ones a caller has needed so far).
const SEARCH_FOLDERS = { sent: 'sentitems', inbox: 'inbox', drafts: 'drafts', junk: 'junkemail' };

async function search(client) {
  const folder = args.folder ? SEARCH_FOLDERS[args.folder] : null;
  if (args.folder && !folder) throw new Error(`--search --folder must be one of: ${Object.keys(SEARCH_FOLDERS).join(', ')}`);
  const base = folder ? `/me/mailFolders/${folder}/messages` : '/me/messages';
  const data = await client.api(base)
    .search(`"${args.search}"`)
    .top(parseInt(args.top || '10', 10))
    .select('id,conversationId,subject,from,toRecipients,ccRecipients,receivedDateTime,bodyPreview,isDraft')
    .get();
  const msgs = data.value || [];
  if (!msgs.length) { console.log('No messages found.'); return; }
  for (const m of msgs) {
    const draftTag = m.isDraft ? '[DRAFT - NOT SENT] ' : '';
    console.log(`\n--- ${draftTag}${m.receivedDateTime?.slice(0, 16)}  |  ${m.subject}`);
    console.log(`    from: ${addr(m.from)}`);
    console.log(`    to:   ${(m.toRecipients || []).map(addr).join(', ')}`);
    if ((m.ccRecipients || []).length) console.log(`    cc:   ${m.ccRecipients.map(addr).join(', ')}`);
    console.log(`    id:   ${m.id}`);
    console.log(`    > ${(m.bodyPreview || '').replace(/\s+/g, ' ').slice(0, 200)}`);
  }
}

// The `Attachments:` / `Inline images:` header lines --show prints. Metadata only, so it never downloads
// the bytes; --get-attachments does that.
async function attachmentLines(client, id) {
  const data = await client.api(`/me/messages/${id}/attachments`).select('name,contentType,isInline,size').get();
  return headerLines(data.value || [], "`node mail.js --get-attachments=<this message's id> --content-only --out-dir=<dir>`");
}

async function show(client) {
  const m = await client.api(`/me/messages/${args.show}`)
    .select('subject,from,toRecipients,ccRecipients,receivedDateTime,body,isDraft,hasAttachments').get();
  if (m.isDraft) console.log('*** DRAFT - NOT SENT ***');
  console.log(`Subject: ${m.subject}`);
  console.log(`From: ${addr(m.from)}`);
  console.log(`To: ${(m.toRecipients || []).map(addr).join(', ')}`);
  if ((m.ccRecipients || []).length) console.log(`Cc: ${m.ccRecipients.map(addr).join(', ')}`);
  // Graph's hasAttachments is false when a message's only attachments are inline, so a `cid:` reference in
  // the body is what marks a message that shows one.
  if (m.hasAttachments || /cid:/i.test(m.body?.content || '')) {
    for (const line of await attachmentLines(client, args.show)) console.log(line);
  }
  if (args.html) { console.log('\n' + (m.body?.content || '')); return; }
  console.log('\n' + toText(m.body?.content));
}

async function auth(client) {
  // The envelope-authentication headers the receiving system stamped onto the message, as JSON for the
  // drainer's security screen. Authentication-Results carries the SPF/DKIM/DMARC verdicts (and the
  // domains that actually authenticated); Received-SPF carries the SPF check on its own. Both can appear
  // more than once (each relay adds its own), so every instance is returned. internetMessageHeaders is
  // the same header source --unsubscribe already reads. Interpretation lives in the drainer's Python
  // adapters, so this just exposes the raw values. X-Forwarded-For is the header Gmail stamps on a
  // message its forwarding filter auto-forwarded here, naming the mailbox it was forwarded from; with
  // the RFC822 Message-ID, it lets the drainer find that mailbox's copy of the same message.
  const m = await client.api(`/me/messages/${args.auth}`)
    .select('from,internetMessageId,internetMessageHeaders').get();
  const headers = m.internetMessageHeaders || [];
  const all = (name) => headers
    .filter(h => (h.name || '').toLowerCase() === name)
    .map(h => h.value).filter(Boolean);
  console.log(JSON.stringify({
    from: addr(m.from),
    fromAddress: m.from?.emailAddress?.address || '',
    authenticationResults: all('authentication-results'),
    receivedSpf: all('received-spf'),
    listUnsubscribe: all('list-unsubscribe'),
    internetMessageId: m.internetMessageId || '',
    forwardedFor: all('x-forwarded-for'),
  }, null, 2));
}

async function listDrafts(client) {
  const data = await client.api('/me/mailFolders/drafts/messages')
    .orderby('lastModifiedDateTime desc')
    .top(parseInt(args.top || '30', 10))
    .select('id,subject,toRecipients,lastModifiedDateTime,bodyPreview')
    .get();
  const msgs = data.value || [];
  if (!msgs.length) { console.log('No drafts.'); return; }
  console.log(`${msgs.length} draft(s), most-recently-edited first:`);
  for (const m of msgs) {
    console.log(`\n--- ${m.lastModifiedDateTime?.slice(0, 16)}  |  ${m.subject}`);
    console.log(`    to: ${(m.toRecipients || []).map(addr).join(', ')}`);
    console.log(`    id: ${m.id}`);
    console.log(`    > ${(m.bodyPreview || '').replace(/\s+/g, ' ').slice(0, 200)}`);
  }
}

// The file paths in an --attach value (path, comma-separated string, or array).
function attachPaths(attach) {
  return Array.isArray(attach)
    ? attach
    : (attach ? String(attach).split(',').map(s => s.trim()).filter(Boolean) : []);
}

// Reusable: turn an --attach value into Graph fileAttachment objects.
function buildAttachments(attach) {
  return attachPaths(attach).map(p => ({
    '@odata.type': '#microsoft.graph.fileAttachment',
    name: path.basename(p),
    contentBytes: fs.readFileSync(p).toString('base64'),
  }));
}

// Add fileAttachments to a new draft. Graph rejects a request body over about 4 MB, so a file whose
// base64 form passes 3 MiB (a full-size phone photo) goes up through an upload session in 3.75 MiB
// chunks instead of one POST. If any attachment fails, the half-built draft is deleted (to Deleted
// Items) so Drafts never holds a copy missing its files, and the error is rethrown.
const UPLOAD_LIMIT = 3 * 1024 * 1024;
const CHUNK = 12 * 320 * 1024; // upload-session chunks must be multiples of 320 KiB
async function addAttachments(client, messageId, attachments) {
  try {
    for (const a of attachments) await addAttachment(client, messageId, a);
  } catch (e) {
    await client.api(`/me/messages/${messageId}`).delete().catch(() => {});
    throw e;
  }
}
async function addAttachment(client, messageId, a) {
  if (a.contentBytes.length <= UPLOAD_LIMIT) return client.api(`/me/messages/${messageId}/attachments`).post(a);
  const bytes = Buffer.from(a.contentBytes, 'base64');
  const session = await client.api(`/me/messages/${messageId}/attachments/createUploadSession`).post({
    AttachmentItem: { attachmentType: 'file', name: a.name, size: bytes.length, contentType: a.contentType,
      isInline: !!a.isInline, contentId: a.contentId },
  });
  for (let start = 0; start < bytes.length; start += CHUNK) {
    const chunk = bytes.subarray(start, start + CHUNK);
    const r = await fetch(session.uploadUrl, { method: 'PUT', body: chunk, headers: {
      'Content-Type': 'application/octet-stream',
      'Content-Range': `bytes ${start}-${start + chunk.length - 1}/${bytes.length}`,
    } });
    if (!r.ok) throw new Error(`upload of ${a.name} failed: HTTP ${r.status} ${await r.text()}`);
  }
}

// One `attachment: <absolute path>` line per file a staged draft carries, --attach files and inline
// body images alike (an inline one marked `(inline)`), so the session presenting the draft can send
// each file to Russell's device without re-deriving the list.
function printAttachmentLines(attach, inline) {
  for (const p of new Set(attachPaths(attach).map(p => path.resolve(p)))) console.log(`attachment: ${p}`);
  for (const { file } of inline) console.log(`attachment: ${file} (inline)`);
}

// A recipient list without the addresses in `exclude` (comma-separated), matched on the bare address,
// case-insensitive.
function withoutAddresses(recipients, exclude) {
  const drop = new Set(String(exclude || '').split(',').map(a => a.trim().toLowerCase()).filter(Boolean));
  return (recipients || []).filter(r => !drop.has((r.emailAddress?.address || '').toLowerCase()));
}

// The signed-in mailbox's own address, lower-cased.
async function myAddress(client) {
  const me = await client.api('/me').select('mail,userPrincipalName').get();
  return (me.mail || me.userPrincipalName || '').toLowerCase();
}

async function reply(client) {
  if (!args['message-id'] || !args['body-file']) {
    throw new Error('--reply and --reply-all require --message-id and --body-file');
  }
  // A valueless --exclude would drop nobody and leave on the draft the person it was meant to drop.
  if (args.exclude !== undefined && (typeof args.exclude !== 'string' || !args.exclude.trim())) {
    throw new Error('--exclude needs =<addr[,addr]>');
  }
  const all = !!args['reply-all'];
  if (all && args.reply) throw new Error('--reply and --reply-all each choose the recipients; pass one');
  if (!all && args.exclude !== undefined) throw new Error('--exclude narrows a --reply-all');
  const raw = fs.readFileSync(args['body-file'], 'utf8');
  const { html, inline } = renderBody(raw, path.dirname(args['body-file']));
  const attachments = [...buildAttachments(args.attach), ...inline.map(i => i.attachment)];
  // Graph's createReply on the user's own message addresses the user, so that reply takes the
  // message's To recipients instead, as mail apps do.
  let ownTo;
  if (!all) {
    const orig = await client.api(`/me/messages/${args['message-id']}`).select('from,toRecipients').get();
    if ((orig.from?.emailAddress?.address || '').toLowerCase() === await myAddress(client)) ownTo = orig.toRecipients;
  }
  const create = all ? 'createReplyAll' : 'createReply';
  const draft = await client.api(`/me/messages/${args['message-id']}/${create}`).post({});
  const quoted = draft.body?.content || '';
  const patch = { body: { contentType: 'html', content: html + quoted } };
  if (ownTo) Object.assign(patch, { toRecipients: ownTo, ccRecipients: [] });
  // --exclude narrows the reply-all on the draft itself, so the reply stays in the conversation.
  if (args.exclude !== undefined) {
    patch.toRecipients = withoutAddresses(draft.toRecipients, args.exclude);
    patch.ccRecipients = withoutAddresses(draft.ccRecipients, args.exclude);
  }
  const saved = await client.api(`/me/messages/${draft.id}`).patch(patch);
  await addAttachments(client, draft.id, attachments);
  const list = (recipients) => (recipients || []).map(r => r.emailAddress.address).join(', ') || '(none)';
  const extra = attachments.length ? ` with ${attachments.length} attachment(s)` : '';
  console.log(`Draft reply created in thread${extra} (id ${draft.id.slice(0, 20)}...). Review in Outlook Drafts.`);
  console.log(`draft-id: ${draft.id}`);
  console.log(`to: ${list(saved.toRecipients)}`);
  console.log(`cc: ${list(saved.ccRecipients)}`);
  printAttachmentLines(args.attach, inline);
}

async function thread(client) {
  // Every message in one conversation, across all folders (inbox, sent, archive, drafts), oldest first.
  // The drainer's acknowledgement sweep reads this to tell whether Russell already wrote on the thread
  // after a message arrived, and whether a draft is already staged on it.
  const id = String(args.thread).replace(/'/g, "''");
  const data = await client.api('/me/messages')
    .filter(`conversationId eq '${id}'`)
    .select('id,from,sentDateTime,receivedDateTime,isDraft')
    .top(100)
    .get();
  let myAddr = '';
  try {
    myAddr = await myAddress(client);
  } catch { /* leave myAddr empty */ }
  const out = (data.value || []).map(m => ({
    id: m.id,
    from: addr(m.from),
    fromMe: !!myAddr && (m.from?.emailAddress?.address || '').toLowerCase() === myAddr,
    sent: m.sentDateTime || m.receivedDateTime,
    isDraft: !!m.isDraft,
  })).sort((a, b) => String(a.sent).localeCompare(String(b.sent)));
  if (args.json) { console.log(JSON.stringify(out, null, 2)); return; }
  for (const m of out) console.log(`${m.sent?.slice(0, 16)}  ${m.isDraft ? '[DRAFT] ' : ''}${m.from}`);
}

// Graph's text conversion writes an inline image as a bare `[<alt>]` or `[cid:<id>]`, which reads as
// typed words. The HTML body names the images, so each one's text form becomes `[image: <label>]`,
// as --show prints it.
async function markImages(client, id, text) {
  if (!text.includes('[')) return text;
  const html = (await client.api(`/me/messages/${id}`).select('body').get()).body?.content;
  for (const [marker, label] of toText(html).matchAll(/\[image: ([^\]]*)\]/g)) {
    text = text.split(`[${label}]`).join(marker).split(`[cid:${label}]`).join(marker);
  }
  return text;
}

async function sentSince(client) {
  // Every message in Sent Items sent on or after a day, oldest first, with its body as plain text and its
  // quoted original still attached. Read-only; the send-confidence outcome sweep matches staged drafts
  // against it.
  const day = String(args['sent-since']);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day)) throw new Error('--sent-since takes a YYYY-MM-DD day');
  const addrs = (list) => (list || []).map(r => (r.emailAddress?.address || '').toLowerCase()).filter(Boolean);
  const out = [];
  let page = await client.api('/me/mailFolders/sentitems/messages')
    .header('Prefer', 'outlook.body-content-type="text"')
    .filter(`sentDateTime ge ${day}T00:00:00Z`)
    .orderby('sentDateTime asc')
    .select('id,conversationId,toRecipients,ccRecipients,sentDateTime,body')
    .top(100)
    .get();
  for (;;) {
    for (const m of page.value || []) {
      out.push({
        id: m.id, conversationId: m.conversationId, to: addrs(m.toRecipients), cc: addrs(m.ccRecipients),
        sent: m.sentDateTime, text: await markImages(client, m.id, m.body?.content || ''),
      });
    }
    if (!page['@odata.nextLink']) break;
    page = await client.api(page['@odata.nextLink']).header('Prefer', 'outlook.body-content-type="text"').get();
  }
  if (args.json) { console.log(JSON.stringify(out, null, 2)); return; }
  console.log(`${out.length} message(s) sent since ${day}, oldest first:`);
  for (const m of out) console.log(`\n--- ${m.sent?.slice(0, 16)} | to ${m.to.join(', ')}\n    id: ${m.id}`);
}

// Reusable: create a draft message (never sends). Returns the created draft.
//   createDraft(client, { to, subject, body, cc, attach, replace, contentType, baseDir })
//   - attach: a path or comma-separated string or array of paths -> file attachments
//   - replace: once the new draft is complete, delete the other drafts with the same subject (avoids
//     duplicates); a draft that fails to build leaves the old one in place
//   - baseDir: the folder a relative inline-image path in the body resolves against (default cwd)
//   The returned draft carries `inline`: [{ file, attachment }] for each inline body image.
async function createDraft(client, { to, subject, body = '', cc, attach, replace = false, contentType = 'html', baseDir = '.' } = {}) {
  if (!to || !subject) throw new Error('createDraft requires { to, subject }');
  client = client || await getGraphClient();
  const { html: finalBody, inline } = contentType === 'html' ? renderBody(body, baseDir) : { html: body, inline: [] };
  const attachments = [...buildAttachments(attach), ...inline.map(i => i.attachment)];
  const recip = (s) => String(s).split(',').map(a => ({ emailAddress: { address: a.trim() } }));
  const message = { subject, body: { contentType, content: finalBody }, toRecipients: recip(to) };
  if (cc) message.ccRecipients = recip(cc);
  const draft = await client.api('/me/messages').post(message);
  await addAttachments(client, draft.id, attachments);
  if (replace) {
    const existing = await client.api('/me/mailFolders/drafts/messages')
      .filter(`subject eq '${String(subject).replace(/'/g, "''")}'`)
      .select('id,subject').top(20).get();
    for (const m of existing.value || []) if (m.id !== draft.id) await client.api(`/me/messages/${m.id}`).delete();
  }
  return { ...draft, inline };
}

async function draftNew(client) {
  if (!args.to || !args.subject || !args['body-file']) {
    throw new Error('--draft-new requires --to, --subject, and --body-file');
  }
  const body = fs.readFileSync(args['body-file'], 'utf8');
  const draft = await createDraft(client, {
    to: args.to, subject: args.subject, body, cc: args.cc,
    attach: args.attach, replace: !!args.replace, contentType: args.text ? 'text' : 'html',
    baseDir: path.dirname(args['body-file']),
  });
  const extra = args.attach || draft.inline.length ? ' with attachment' : '';
  console.log(`Draft created to ${args.to} (id ${draft.id.slice(0, 20)}...)${extra}. Review in Outlook Drafts; never sent.`);
  printAttachmentLines(args.attach, draft.inline);
}

async function sendDraft(client) {
  // Promotes ONE staged draft to a real send via Graph's own /send action on the message - it
  // transmits the draft's saved recipients/body exactly as staged, then Graph auto-files the sent
  // copy in Sent Items and removes it from Drafts. When it may run is the document-authoring
  // skill's "When a message sends".
  const id = args['message-id'];
  if (!id || id === true) throw new Error('--send-draft requires --message-id (the draft id printed when it was staged)');
  await client.api(`/me/messages/${id}/send`).post({});
  console.log(`Sent (id ${String(id).slice(0, 20)}...). Moved from Drafts to Sent Items.`);
}

async function sendSelf(client) {
  if (!args.subject || !args['body-file']) {
    throw new Error('--send-self requires --subject and --body-file');
  }
  const me_addr = await myAddress(client);
  const content = fs.readFileSync(args['body-file'], 'utf8');
  await client.api('/me/sendMail').post({
    message: {
      subject: args.subject,
      body: { contentType: 'text', content },
      toRecipients: [{ emailAddress: { address: me_addr } }],
    },
    saveToSentItems: true,
  });
  console.log(`Sent to self (${me_addr}): "${args.subject}"`);
}

// --- Inbox rules (server-side filters) ---
// Multi-value fields are split on `||`, so a whole bucket goes in one flag:
//   --subject-contains="One Time Passcode||Your shipment was delivered||Accepted:"
const splitList = (v) => (v && v !== true)
  ? String(v).split('||').map(s => s.trim()).filter(Boolean) : undefined;

async function listRules(client) {
  const data = await client.api('/me/mailFolders/inbox/messageRules').get();
  const rules = data.value || [];
  if (args.json) { console.log(JSON.stringify(rules, null, 2)); return; }
  if (!rules.length) { console.log('No inbox rules.'); return; }
  console.log(`${rules.length} inbox rule(s), in run order:`);
  for (const r of rules) {
    console.log(`\n--- [${r.sequence}] ${r.displayName}${r.isEnabled ? '' : '  (disabled)'}`);
    console.log(`    id:     ${r.id}`);
    if (r.conditions) console.log(`    when:   ${JSON.stringify(r.conditions)}`);
    if (r.exceptions) console.log(`    except: ${JSON.stringify(r.exceptions)}`);
    if (r.actions) console.log(`    do:     ${JSON.stringify(r.actions)}`);
  }
}

// Build a conditions/exceptions/actions rule body from CLI flags.
function ruleBodyFromArgs() {
  const conditions = {};
  const subj = splitList(args['subject-contains']); if (subj) conditions.subjectContains = subj;
  const body = splitList(args['body-contains']); if (body) conditions.bodyContains = body;
  const from = splitList(args['from-contains']); if (from) conditions.senderContains = from;
  const subjOrBody = splitList(args['subject-or-body']); if (subjOrBody) conditions.subjectOrBodyContains = subjOrBody;
  const exceptions = {};
  const exc = splitList(args['except-from']); if (exc) exceptions.senderContains = exc;
  const actions = {};
  if (args['move-to']) actions.moveToFolder = args['move-to']; // well-known id: 'archive', 'deleteditems'
  if (args['mark-read']) actions.markAsRead = true;
  if (args['delete-msg']) actions.delete = true;
  actions.stopProcessingRules = args['no-stop'] ? false : true;
  return { conditions, exceptions, actions };
}

async function createRule(client) {
  if (!args.name) throw new Error('--create-rule requires --name');
  const { conditions, exceptions, actions } = ruleBodyFromArgs();
  if (!conditions.subjectContains && !conditions.bodyContains && !conditions.senderContains && !conditions.subjectOrBodyContains) {
    throw new Error('need a condition: --subject-contains, --body-contains, --subject-or-body, or --from-contains');
  }
  if (!actions.moveToFolder && !actions.markAsRead && !actions.delete) {
    throw new Error('need an action: --move-to=archive, --mark-read, or --delete-msg');
  }
  // Graph requires a positive sequence (run-order position); append after the last rule.
  const existing = await client.api('/me/mailFolders/inbox/messageRules').select('sequence').get();
  const maxSeq = (existing.value || []).reduce((m, r) => Math.max(m, r.sequence || 0), 0);
  const sequence = args.sequence ? parseInt(args.sequence, 10) : maxSeq + 1;
  const rule = { displayName: args.name, sequence, isEnabled: true, conditions, actions };
  if (Object.keys(exceptions).length) rule.exceptions = exceptions;
  const created = await client.api('/me/mailFolders/inbox/messageRules').post(rule);
  console.log(`Created rule "${created.displayName}" (id ${created.id}, sequence ${created.sequence}).`);
}

async function findRule(client, idOrName) {
  const data = await client.api('/me/mailFolders/inbox/messageRules').get();
  return (data.value || []).find(r => r.id === idOrName || r.displayName === idOrName);
}

// Append subject/body/sender phrases to an existing rule's conditions - the "add a phrase to the bucket" op.
async function appendRule(client) {
  const rule = await findRule(client, args['append-rule']);
  if (!rule) throw new Error(`rule not found (by id or name): ${args['append-rule']}`);
  const conditions = rule.conditions || {};
  const addSubj = splitList(args['subject-contains']);
  const addBody = splitList(args['body-contains']);
  const addFrom = splitList(args['from-contains']);
  if (!addSubj && !addBody && !addFrom) throw new Error('--append-rule needs --subject-contains, --body-contains, and/or --from-contains');
  if (addSubj) conditions.subjectContains = [...(conditions.subjectContains || []), ...addSubj];
  if (addBody) conditions.bodyContains = [...(conditions.bodyContains || []), ...addBody];
  if (addFrom) conditions.senderContains = [...(conditions.senderContains || []), ...addFrom];
  await client.api(`/me/mailFolders/inbox/messageRules/${rule.id}`).patch({ conditions });
  console.log(`Appended to "${rule.displayName}": subjectContains=${(conditions.subjectContains || []).length}, bodyContains=${(conditions.bodyContains || []).length}, senderContains=${(conditions.senderContains || []).length}.`);
}

async function deleteRule(client) {
  const id = args['delete-rule'];
  const rule = await findRule(client, id);
  const target = rule ? rule.id : id;
  await client.api(`/me/mailFolders/inbox/messageRules/${target}`).delete();
  console.log(`Deleted rule ${rule ? `"${rule.displayName}"` : id}.`);
}

module.exports = { createDraft, sentSince, show, getAttachments, withoutAddresses, reply, args };

// --- CLI (only when run directly, so `require` of this file is side-effect-free) ---
if (require.main === module) {
  (async () => {
    const client = await getGraphClient();
    if (args['list-unread']) return listUnread(client);
    if (args['list-inbox']) return listInbox(client);
    if (args['list-junk']) return listJunk(client);
    if (args['list-drafts']) return listDrafts(client);
    if (args.search) return search(client);
    if (args.recent) return recent(client);
    if (args['sent-since']) return sentSince(client);
    if (args.show) return show(client);
    if (args.auth) return auth(client);
    if (args.thread) return thread(client);
    if (args.reply || args['reply-all']) return reply(client);
    if (args['draft-new']) return draftNew(client);
    if (args['send-self']) return sendSelf(client);
    if (args['send-draft']) return sendDraft(client);
    if (args.delete) return del(client);
    if (args['not-junk']) return notJunk(client);
    if (args['report-phish']) return reportPhish(client);
    if (args.unsubscribe) return unsubscribe(client);
    if (args['get-attachments']) return getAttachments(client);
    if (args['list-rules']) return listRules(client);
    if (args['create-rule']) return createRule(client);
    if (args['append-rule']) return appendRule(client);
    if (args['delete-rule']) return deleteRule(client);
    throw new Error('Specify --list-unread, --list-inbox, --list-junk, --list-drafts, --search, --recent, --show, --auth, --thread, --reply, --reply-all, --draft-new, --send-self, --send-draft, --delete, --not-junk, --report-phish, --unsubscribe, --get-attachments, --list-rules, --create-rule, --append-rule, or --delete-rule');
  })().catch(e => { console.error('Error:', e.message); process.exit(1); });
}
