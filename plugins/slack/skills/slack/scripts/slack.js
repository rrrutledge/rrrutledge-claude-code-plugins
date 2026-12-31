// Read / mark-read a Slack workspace via the Slack Web API.
//
// Auth: set SLACK_BOT_TOKEN to a Slack API token, SLACK_COOKIE_D to the companion cookie value
// (required when the token type needs it — e.g. a browser `xoxc` token is invalid_auth without it; a
// bot/app token that doesn't need a cookie can set it to any non-empty value), and SLACK_TEAM_ID to the
// workspace's team id. No npm deps of its own — uses Node's built-in fetch (Node 18+) — though on
// an auth error it shells out to the sibling `slack-token-refresh.js` to self-heal (see `call()`), and
// THAT script needs browser-chauffeur's install; steady-state calls never take that path.
//
// Auth glance:   node slack.js --check
//                (calls auth.test; prints the signed-in user/team; non-zero exit on auth failure)
// List unread:   node slack.js --list-unread [--top=50] [--json] [--skip-posts=<JSON array>]
//                (unread DMs + group DMs + @-mentions + channel unreads + unread subscribed-thread
//                 replies, newest-first; muting a channel/DM skips its plain unreads and @-mentions, but
//                 a thread you're actually a participant in (replied to, or mentioned in) still surfaces
//                 even when its channel is muted — same distinction Slack's own Threads panel makes,
//                 since muting silences ambient channel noise but doesn't unsubscribe you from a thread
//                 you're personally on; --json emits a structured array. Message text includes
//                 bot attachment/block content when `text` is empty (GitHub app posts etc.). Each item also carries `unread`:
//                 the FULL span of unread messages since the last read cursor, oldest-first, each with
//                 from/received/text — so a conversation that accreted several distinct asks between
//                 reads exposes every one, not only its newest message. Each item also carries
//                 `knownContact`: true when the DM/group DM/thread's history already has a message from
//                 you — channel items always get false, since a per-sender lookup there is too costly —
//                 and `fromBot`: true when the newest unread message came from a bot user or an app.
//                 --skip-posts takes ["<user id>:<text prefix>", ...]: an unread message by that user whose
//                 raw text starts with the prefix is left out of every item. A conversation holding only
//                 such messages is, under --json, a bare {channel, ts, threadTs, skipped: true}
//                 entry, so the caller can mark it read)
// Show one:      node slack.js --show --channel=<C> --ts=<ts> [--thread-ts=<tts>] [--json]
//                (the message text + a chat.getPermalink url; pass --thread-ts for a threaded reply)
// Save files:    node slack.js --save-files --channel=<C> --ts=<ts> [--thread-ts=<tts>] --out-dir=<dir> [--json]
//                (downloads every file the message carries into <dir>, so a posted screenshot can be
//                 opened and looked at; prints each saved path, or why a file wasn't saved. Read-only on Slack)
// History:       node slack.js --history --channel=<C> [--thread-ts=<tts> | --with-threads] [--limit=50] [--json]
//                (recent messages, oldest first — a whole thread when --thread-ts is given, else the
//                 channel/DM/group-DM timeline; use this before deciding a move so you see anything
//                 posted after the one message a captured item happens to link to, including your own
//                 follow-up; each --json entry's `isMe` marks a message you posted, and each message
//                 lists its reactions, yours marked. --with-threads puts every reply of each timeline
//                 message under it)
// Sent since:    node slack.js --sent-since=<YYYY-MM-DD> [--json]
//                (every message you posted on or after that day, oldest first, from search.messages
//                 `from:me`: channel, ts, threadTs, sent time, and the raw mrkdwn text as posted. Read-only;
//                 the send-confidence outcome sweep matches staged drafts against it. Search indexing lags
//                 a post by a few seconds, so a just-sent message can be missing for a moment)
// Search:        node slack.js --search=<query> [--top=20] [--top-level] [--json]
//                (search.messages across every DM, group DM, and channel you can read, newest first:
//                 channel, sender, sent time, text, and permalink. Takes Slack's search syntax, so a
//                 person's name, a company, or an identifier finds a heads-up wherever it was posted.
//                 --top-level keeps the hits posted at a conversation's top level, dropping thread
//                 replies, and reads up to 5 pages to fill --top. Read-only)
// Every read command above prints message text with its mention chips rendered as names (chips.js);
// --sent-since and --list-drafts keep the raw mrkdwn, since each is matched against staged draft bodies.
// Resolve name:  node slack.js --resolve-name=<U|W|S|D|C|G id> [--json]
//                (the person's or channel's display name for an id, or a usergroup's @handle; a DM
//                 resolves to the other member;
//                 prints the id unchanged when the lookup fails. Read-only)
// Read cursor:   node slack.js --read-cursor --channel=<C> [--thread-ts=<tts>] [--json]
//                (your last_read ts on the conversation, plus on the thread when --thread-ts is given;
//                 read-only)
// React:        node slack.js --react --channel=<C> --ts=<ts> --emoji=<name>
//                (reactions.add; emoji name without colons, e.g. "thumbsup", "+1", "tada". Run it only
//                 as "Sending" in the skill's SKILL.md allows.)
// Unreact:      node slack.js --unreact --channel=<C> --ts=<ts> --emoji=<name>
//                (reactions.remove; undoes a --react with the same emoji)
// Mark read:     node slack.js --mark --channel=<C> --ts=<ts> [--thread-ts=<tts>]
//                (conversations.mark up to <ts>, or subscriptions.thread.mark when --thread-ts is given —
//                 the conversation/thread's "gone"; reversible, never deletes)
// Send (REAL):   node slack.js --send --channel=<C> --body-file=<file> [--thread-ts=<tts> [--broadcast]] [--file=<path>[,<path>...]]
//                (chat.postMessage of the reviewed body in <file> as the signed-in user, then prints the
//                 sent message's permalink. The body is Slack mrkdwn — a link is `<url|anchor text>`. This
//                 post reaches another person: gated by the writing-review receipt on <file>, and run
//                 only as "Sending" in the skill's SKILL.md allows.
//                 With --file=<path>, uploads that local file instead of posting plain text: files.
//                 getUploadURLExternal, POST the bytes to the returned URL, then files.completeUploadExternal
//                 with the --body-file text as initial_comment - same gate, same "Sending" rule.
//                 A comma-separated --file=a.png,b.png uploads each file's bytes, then one
//                 completeUploadExternal call posts the body and every file as a single message.
//                 --broadcast (thread replies only, not with --file) ticks "Also send to <channel>":
//                 chat.postMessage with reply_broadcast=true.
//                 A plain-text send marks the conversation read up to the sent message. --keep-unread
//                 instead leaves it as unread as it was: it reads the read cursors before and after the
//                 post and puts back any the post moved. --json prints {channel, ts, permalink, cursor}.)
// List drafts:   node slack.js --list-drafts [--channel=<C>] [--thread-ts=<tts>] [--json]
//                (drafts.list, paginated, keeping only active drafts - not sent, not deleted - and, with
//                 --channel, only those addressed to that conversation (plus --thread-ts for one thread).
//                 This is the server's own draft list, the one Russell's Slack apps sync from, so it is
//                 where a staged draft's saved text is read back.
//                 Each draft lists its attached files by name, via files.info. --json also carries each
//                 draft's rich_text `blocks`, which hold the link URLs and styles `text` leaves out)
// Create draft:  node slack.js --create-draft --channel=<C> --body-file=<file> [--thread-ts=<tts> [--broadcast]] [--replace] [--file=<path>[,<path>...]]
//                (drafts.create of the reviewed body as an unsent draft in that conversation - it reaches
//                 no one, and shows under Drafts & sent in Russell's own Slack for him to review and send.
//                 Links written as Slack mrkdwn `<url|anchor text>` become real links, and `<@U...>`,
//                 `<#C...>` (a private channel is `<#G...>`), `<!here>`, `<!channel>` become real mentions, and mrkdwn styles, quotes,
//                 and code blocks render as rich text (see draft-body.js and rich-text-style.js). Gated
//                 by the writing-review receipt on <file>, the same as --send.
//                 --broadcast stages the thread reply with "Also send to <channel>" ticked. Slack allows
//                 one draft per conversation and one per thread, so a second create fails with
//                 attached_draft_exists unless --replace deletes the existing draft first.
//                 --file attaches local files: each is uploaded with no channel, so it is shared nowhere,
//                 and the draft carries the file ids until Russell sends it. Prints one
//                 `attachment: <absolute path>` line per attached file after the saved line)
// Delete draft:  node slack.js --delete-draft=<draft id>
//                (drafts.delete of one unsent draft, found via --list-drafts; it never reaches anyone)
// Send draft (REAL): node slack.js --send-draft=<draft id> --channel=<C> [--thread-ts=<tts>] [--keep-unread] [--json]
//                (chat.postMessage of the staged draft's saved blocks, Russell's edits in Slack included, to
//                 the draft's own conversation, thread, and broadcast setting, then drafts.delete so no
//                 sendable copy is left. The draft was gated by writing-review when --create-draft staged
//                 it, like gmail.js/mail.js --send-draft, and runs only as "Sending" in SKILL.md allows.
//                 --channel/--thread-ts name the target it was staged for; a draft addressed elsewhere is
//                 refused. An id no longer active exits 2, posting nothing: gone, or stale with the
//                 conversation's current draft id. A draft carrying files is refused. --keep-unread as for --send. --json prints {status, draftId,
//                 draftDeleted, text, channel, ts, permalink, cursor}, where text is the plain text posted)
// Find DM:       node slack.js --find-dm=<name substring> [--json]
//                (users.list matched against real name, then conversations.open per match to resolve the
//                 1:1 DM channel id — conversations.open only opens/returns the existing DM, it never
//                 sends anything; use the returned channel id with --history to read a named contact's
//                 DM before --list-unread would show anything, e.g. a reply Russell already read)
// Open DM:       node slack.js --open-dm=<user ID> [--existing] [--json]   (--existing only looks one up)
//                (conversations.open for a Slack user ID directly, for when you already have the ID and
//                 --find-dm's name-substring search would be the wrong tool — e.g. resolving 47 known
//                 member IDs from a roster rather than searching by name one at a time)
// Find channel:  node slack.js --find-channel=<name fragment> [--json]
//                (users.conversations, paginated: every public channel, private channel, and group DM you
//                 belong to whose name contains the fragment, with its id and whether it is private.
//                 Read-only; the channel-name counterpart to --find-dm)
// Find by domain: node slack.js --find-by-domain=<email domain> [--json]
//                (users.list filtered on profile.email ending in @<domain> — surfaces an existing
//                 member who already works at a company, a warm path into a cold outreach target
//                 instead of a generic company inbox)

// TOKEN/COOKIE are `let`, not `const` — refreshCreds() below reassigns them in place after a successful
// auto-refresh, so every call after the first retry (in THIS process) uses the fresh pair too. The pair is
// read registry-first, so a pair another process refreshed since this one's session started is used as is.
const { credential } = require('./credential-env');
let TOKEN = credential('SLACK_BOT_TOKEN');
let COOKIE = credential('SLACK_COOKIE_D');
const TEAM = credential('SLACK_TEAM_ID');

const args = Object.fromEntries(
  process.argv.slice(2).map(a => {
    const m = a.match(/^--([^=]+)(?:=(.*))?$/);
    return m ? [m[1], m[2] ?? true] : [a, true];
  })
);

function requireAuth() {
  if (!TOKEN || !COOKIE) {
    throw new Error('Not signed in: set SLACK_BOT_TOKEN and SLACK_COOKIE_D (the `d` session cookie) in the environment.');
  }
}

// The xoxc token + `d` cookie pair rotates periodically (usually just the cookie, not the token), and on
// a device-bound session the cookie value expires about every 30 minutes; every call then fails with one
// of AUTH_ERRORS until a fresh pair is read. The call layer handles that itself: take a pair another call
// or process already refreshed, else re-derive one from the persistent, already-logged-in
// browser-chauffeur browser (the sibling `slack-token-refresh.js` - a plain, deterministic script, no AI
// involved), and retry. This covers every command that funnels through `call()`. It can only READ a
// session that's already authenticated there; if that browser has logged out, the error says to sign in.
const AUTH_ERRORS = new Set(['invalid_auth', 'dbsc_cookie_invalid']);
const SIGN_IN = 'sign in to Slack again in the persistent browser';
let refreshFailure = null;  // why this process's refresh failed; it isn't tried again

// Take the stored pair when its cookie differs from the one Slack just rejected.
function adoptStored(rejected) {
  const cookie = credential('SLACK_COOKIE_D');
  if (!cookie || cookie === rejected) return false;
  COOKIE = cookie;
  TOKEN = credential('SLACK_BOT_TOKEN') || TOKEN;
  return true;
}

// null once TOKEN/COOKIE hold a freshly read pair, else why they don't.
function refreshCreds() {
  if (!TEAM) return 'SLACK_TEAM_ID is unset';
  const { execFileSync } = require('child_process');
  const path = require('path');
  try {
    const out = execFileSync(
      'node', [path.join(__dirname, 'slack-token-refresh.js'), `--team=${TEAM}`],
      // Room for connectBrowser to recover a stalled connect and still read the page.
      { encoding: 'utf8', timeout: 150000, stdio: ['ignore', 'pipe', 'pipe'] });
    const result = JSON.parse(out.trim());
    if (result.status !== 'ok' || !result.token || !result.cookie) return SIGN_IN;
    TOKEN = result.token;
    COOKIE = result.cookie;
    persistToRegistry({ SLACK_BOT_TOKEN: TOKEN, SLACK_COOKIE_D: COOKIE });
    return null;
  } catch (e) {
    // Only the script's own `ERROR:` line goes in the message, since its stdout carries the pair.
    const line = String(e.stderr || '').split('\n').find(l => l.startsWith('ERROR:'));
    return `the refresh script failed${line ? `: ${line.slice(7, 200).trim()}` : ''}`;
  }
}

// Push the fresh pair into HKCU\Environment (Windows User-scope env vars) so the NEXT process to run
// this script - a fresh `pythonw` the drainer's scheduled task launches every 5 minutes, a worker
// session, a manual run - picks it up too, without waiting for a human to open a new terminal. Built-in
// `reg.exe`, not an npm package, so this script's own "no npm deps" story stays true even after this.
// Windows-only by design (this only ever runs on Russell's personal machine); a no-op elsewhere. Never
// logs either value - `stdio: 'ignore'` on the child, nothing printed here either way.
function persistToRegistry(values) {
  if (process.platform !== 'win32') return;
  const { execFileSync } = require('child_process');
  for (const [name, value] of Object.entries(values)) {
    try {
      execFileSync('reg', ['add', 'HKCU\\Environment', '/v', name, '/d', value, '/f'], { stdio: 'ignore' });
    } catch { /* best-effort - the in-process value above still applies for the rest of this run */ }
  }
}

// One Slack Web API call. The token goes in the Authorization header; the companion `d` cookie rides
// along in the Cookie header (most api/ paths and all client.* paths reject a browser xoxc token alone).
async function call(method, params = {}, tried = {}) {
  const sent = COOKIE;
  const body = new URLSearchParams(params).toString();
  const res = await fetch(`https://slack.com/api/${method}`, {
    method: 'POST',
    headers: {
      'Authorization': `Bearer ${TOKEN}`,
      'Cookie': `d=${COOKIE}`,
      'Content-Type': 'application/x-www-form-urlencoded; charset=utf-8',
    },
    body,
  });
  const json = await res.json();
  if (!json.ok) {
    if (AUTH_ERRORS.has(json.error)) {
      if (!tried.refreshed) {
        if (!tried.adopted && (COOKIE !== sent || adoptStored(sent))) {
          return call(method, params, { adopted: true });
        }
        refreshFailure = refreshFailure || refreshCreds();
        if (!refreshFailure) return call(method, params, { adopted: true, refreshed: true });
      }
      if (tried.refreshed) refreshFailure = SIGN_IN;  // a fresh pair was rejected too: stop refreshing
      // The exact wording here is a load-bearing signal - the drainer's slack-adapter.py greps for
      // "auto-refresh did not fix it" to tell "already tried and failed, escalate to Russell now" apart
      // from an ordinary transient auth blip. Keep this string and that match in sync if either changes.
      throw new Error(`${method} failed: ${json.error} - auto-refresh did not fix it (${refreshFailure || SIGN_IN})`);
    }
    throw new Error(`${method} failed: ${json.error || 'unknown'}`);
  }
  return json;
}

const { renderChips } = require('./chips');
const { withThreads, reactionsOf, reactionLine } = require('./history-view');

const clean = (s) => (s || '').replace(/\s+/g, ' ').trim();
const tsToIso = (ts) => new Date(parseFloat(ts) * 1000).toISOString();
const newer = (a, b) => parseFloat(a) > parseFloat(b || '0');

// Slack drops an image/file's metadata into a `files` array on the message object — a screenshot or
// document attached alongside (or instead of) text. Surface just enough that a caller knows one exists
// and where to look: name, a mime/file type, and the permalink a human can open. The bytes are fetched
// only by --save-files, when a reader is about to look at them.
// Slack builds a file's permalink as /files/<viewer id>/<file id>/..., so as served it carries the
// signed-in user's own id whoever posted the file. The link resolves by file id, so the owner's id goes
// in that segment, and every id this script prints names the person it belongs to.
const fileMeta = (files) => (files || []).map(f => ({
  id: f.id || '',
  name: f.name || f.title || '(unnamed)',
  mimetype: f.mimetype || f.filetype || '',
  permalink: f.user ? (f.permalink || '').replace(/\/files\/[UW][A-Z0-9]+\//, `/files/${f.user}/`) : f.permalink || '',
}));

// ---- name/info resolution (cached within one run) ----
const userCache = new Map();
async function userInfo(id) {
  if (userCache.has(id)) return userCache.get(id);
  try {
    const r = await call('users.info', { user: id });
    const u = r.user || {};
    const info = { name: u.real_name || (u.profile && u.profile.real_name) || u.name || id,
                   isBot: !!u.is_bot || id === 'USLACKBOT' };
    userCache.set(id, info);
    return info;
  } catch (e) {
    // Fall back to the id. A rate-limited lookup stays uncached so a later message retries it; any
    // other failure (a bot id, a deleted or external user) is cached, since retrying can't fix it.
    const info = { name: id, isBot: false };
    if (!/ratelimited/.test(e.message)) userCache.set(id, info);
    return info;
  }
}
async function userName(id) {
  if (!id) return '?';
  return (await userInfo(id)).name;
}

// Whether a message came from a bot user or an app integration rather than a person: the message's own
// bot/app markers, else the author's users.info is_bot flag.
async function fromBot(m) {
  if (m.bot_id || m.app_id || m.bot_profile || m.subtype === 'bot_message') return true;
  return m.user ? (await userInfo(m.user)).isBot : false;
}

const convCache = new Map();
async function convInfo(channel) {
  if (convCache.has(channel)) return convCache.get(channel);
  let info = {};
  try { info = (await call('conversations.info', { channel })).channel || {}; } catch { /* ignore */ }
  convCache.set(channel, info);
  return info;
}

// The one place a conversation's name is resolved: the other person for a DM, the slug for a group DM or
// channel, and the raw id only when nothing else resolves. `kind` says which, so callers pick their own
// decoration (see convDisplayName) without re-deriving the lookup.
async function convName(channel, info) {
  if (info.is_im && info.user) return { kind: 'im', name: await userName(info.user) };
  if (info.is_mpim) return { kind: 'mpim', name: info.name || '' };
  if (info.name) return { kind: 'channel', name: info.name };
  return { kind: 'id', name: channel };
}

// The label used in item subjects: @person for a DM, mpdm:<name> for a group DM, #name for a channel.
async function convDisplayName(channel, info) {
  const { kind, name } = await convName(channel, info);
  if (kind === 'im') return `@${name}`;
  if (kind === 'mpim') return name ? `mpdm:${name}` : 'group DM';
  if (kind === 'channel') return `#${name}`;
  return name;
}

// The set of channel/DM ids the user has muted. Slack stores this per-conversation under
// all_notifications_prefs.channels[id].muted; the legacy comma-string `muted_channels` pref is empty on
// modern accounts. A muted conversation should never surface as a drainer item — muting IS the stop.
async function mutedSet() {
  try {
    const prefs = (await call('users.prefs.get')).prefs || {};
    let anp = prefs.all_notifications_prefs;
    if (typeof anp === 'string') anp = JSON.parse(anp);
    const chans = (anp && anp.channels) || {};
    const muted = new Set(Object.keys(chans).filter(id => chans[id] && chans[id].muted === true));
    // Fold in the legacy pref too, if present.
    for (const id of String(prefs.muted_channels || '').split(',').filter(Boolean)) muted.add(id);
    return muted;
  } catch {
    return new Set();  // fail-open: better to surface than to silently drop everything
  }
}

// The usergroups' handles by id, disabled groups included, fetched once per run on the first usergroup
// chip. The pending fetch is what's cached, so messages rendered side by side all wait on the one list;
// a failed fetch is dropped so the next chip retries, and meanwhile chips fall back to their label.
let groupHandles = null;
async function usergroupHandle(id) {
  groupHandles ??= call('usergroups.list', { include_disabled: 'true' })
    .then(r => new Map((r.usergroups || []).map(g => [g.id, g.handle])))
    .catch(() => { groupHandles = null; return new Map(); });
  return (await groupHandles).get(id) || null;
}

// The lookups chips.js renders mention chips with; each returns null when Slack knows nothing more.
const chipResolvers = {
  user: async (id) => { const n = await userName(id); return n === id ? null : n; },
  channel: async (id) => {
    const r = await convName(id, await convInfo(id));
    return r.kind === 'channel' ? r.name : null;
  },
  usergroup: usergroupHandle,
};

// Render every mention chip in message text as the name Slack shows (see chips.js), keeping the
// message's line breaks.
async function renderText(text) {
  return (await renderChips(text, chipResolvers)).trim();
}

// Bot/app posts (the GitHub app, CI, forms) usually carry an empty `text` and put the readable content
// in `attachments` (pretext/title/text, else the plain-text fallback) and `blocks` (section/context
// text). Flatten those to plain lines so a caller sees what the post says.
const blockText = (t) => (t && (t.text || '')) || '';
function attachmentLines(m) {
  return (m.attachments || []).map(a => {
    const parts = [a.pretext, a.title, a.text].map(clean).filter(Boolean);
    if (!parts.length) parts.push(clean(a.fallback));
    return parts.filter(Boolean).join(' - ');
  }).filter(Boolean);
}
function blockLines(m) {
  const lines = [];
  for (const b of m.blocks || []) {
    if (b.type === 'section') {
      if (b.text) lines.push(blockText(b.text));
      for (const f of b.fields || []) lines.push(blockText(f));
    } else if (b.type === 'context') {
      const els = (b.elements || []).map(blockText).filter(Boolean);
      if (els.length) lines.push(els.join(' '));
    } else if (b.type === 'header') {
      if (b.text) lines.push(blockText(b.text));
    }
  }
  return lines.map(clean).filter(Boolean);
}

// The readable text of a message: its `text`, plus attachment content, and block content when `text` is
// empty (on a normal message the blocks just restate `text`, so they're only a fallback). Slack's
// `<url|label>` link markup is reduced to the label.
async function messageText(m) {
  const base = await renderText(m.text);
  const lines = attachmentLines(m);
  if (!base) lines.push(...blockLines(m));
  const extra = await Promise.all(lines.map(renderText));
  const flat = clean(base);
  const joined = [base, ...extra.filter(l => l !== flat)].filter(Boolean).join('\n');
  return joined.replace(/<([^|>]+)\|([^>]+)>/g, '$2').replace(/<(https?:[^>]+)>/g, '$1');
}

// Build a short joined preview from up to 5 messages (oldest-first), rendered and trimmed.
async function previewText(msgs) {
  return clean((await Promise.all(msgs.slice(0, 5).reverse().map(messageText))).join(' / ')).slice(0, 600);
}

// Build the full unread span (oldest-first) for an item body: every unread message kept whole, with its
// author and time. Where `preview` joins and truncates a handful of messages into one snippet, this keeps
// each message separate so a conversation that accreted several distinct asks between reads exposes every
// one. msgs arrive newest-first (as unreadMessages sorts them); the body reads oldest-first.
async function unreadSpan(msgs) {
  const out = [];
  for (const m of msgs.slice().reverse()) {
    const entry = { ts: m.ts, from: await userName(m.user), fromId: m.user, received: tsToIso(m.ts), text: await messageText(m) };
    if (m.files && m.files.length) entry.files = fileMeta(m.files);
    out.push(entry);
  }
  return out;
}

const skipPosts = JSON.parse(args['skip-posts'] || '[]').map((entry) => {
  const at = entry.indexOf(':');
  return { user: entry.slice(0, at), prefix: entry.slice(at + 1) };
});
const isSkipped = (m) => skipPosts.some(s => m.user === s.user && (m.text || '').startsWith(s.prefix));

// The unread messages among `messages`, newest first: newer than the read cursor and someone else's.
// Those matching a --skip-posts entry are left out, unless they are all there is: then `skipped` is true.
function unreadOf(messages, lastRead, myId) {
  const unread = messages
    .filter(m => m.ts && newer(m.ts, lastRead) && m.user && m.user !== myId)
    .sort((a, b) => parseFloat(b.ts) - parseFloat(a.ts));
  const kept = unread.filter(m => !isSkipped(m));
  return kept.length || !unread.length ? { msgs: kept } : { msgs: unread, skipped: true };
}

// The entry for a conversation or thread holding nothing but skipped posts, keyed to the newest.
function skippedItem(channel, ts, threadTs = '') {
  return { channel, ts, threadTs, skipped: true };
}

// Unread top-level messages in one conversation: recent history filtered to ts > last_read, excluding our
// own and pure system join/leave noise. (Passing oldest=last_read is unreliable — some conversations
// carry a last_read value Slack rejects with invalid_ts_oldest — so we filter client-side.)
async function unreadMessages(channel, lastRead, myId, limit = 30) {
  const r = await call('conversations.history', { channel, limit: String(limit) });
  const said = (r.messages || [])
    .filter(m => !m.subtype || m.subtype === 'thread_broadcast' || m.subtype === 'me_message');
  return unreadOf(said, lastRead, myId);
}

// Whether Russell has ever posted in this conversation/thread before — a signal the junk gate
// downstream uses, since a message from a known contact is never junk (a first-ever message from
// a stranger still can be). Checked with its own history fetch, separate from the unread window,
// so it still finds an old exchange the 30-message unread window wouldn't reach. Fails closed
// (false = treat as a stranger) on any API error, since that's already the safe default here.
async function hasMeMessage(channel, me, threadTs) {
  try {
    const r = threadTs
      ? await call('conversations.replies', { channel, ts: threadTs, limit: '100' })
      : await call('conversations.history', { channel, limit: '100' });
    return (r.messages || []).some(m => m.user === me);
  } catch {
    return false;
  }
}

async function listUnread() {
  const me = (await call('auth.test')).user_id;
  const muted = await mutedSet();
  const counts = await call('client.counts');
  const items = [];

  // DMs (im) and group DMs (mpim): one item per conversation, keyed to the latest unread message.
  for (const kind of ['ims', 'mpims']) {
    for (const c of counts[kind] || []) {
      if (!c.has_unreads || muted.has(c.id)) continue;
      const { msgs, skipped } = await unreadMessages(c.id, c.last_read, me);
      if (!msgs.length) continue;
      const latest = msgs[0];
      if (skipped) {
        items.push(skippedItem(c.id, latest.ts));
        continue;
      }
      const info = await convInfo(c.id);
      const from = await userName(latest.user);
      const subject = kind === 'ims' ? `DM from ${from}` : `Group DM (${info.name || 'group'})`;
      const channelName = await convDisplayName(c.id, info);
      items.push({
        id: `${c.id}:${latest.ts}`, channel: c.id, channelType: kind === 'ims' ? 'im' : 'mpim',
        ts: latest.ts, threadTs: '', from, fromId: latest.user, subject, channelName,
        received: tsToIso(latest.ts), isRead: false, unreadCount: msgs.length,
        preview: await previewText(msgs), unread: await unreadSpan(msgs),
        knownContact: await hasMeMessage(c.id, me), fromBot: await fromBot(latest),
      });
    }
  }

  // Channels with unread activity: one item per channel, keyed to the latest unread top-level message, its
  // span holding every unread message no --skip-posts entry matches, @-mentions of me included. The channel's top-level timeline is one
  // conversation, so a mention rides in it rather than becoming its own item; the subject says when the
  // span mentions me, the way a thread item's does, and the item's sender is whoever mentioned me last,
  // since that is who is asking. `mention_count` also opens the channel, so a mention whose has_unreads
  // flag lags still surfaces; a stale badge whose mention is older than last_read finds no unread message
  // and adds nothing.
  for (const c of counts.channels || []) {
    if (muted.has(c.id) || (!c.has_unreads && !(c.mention_count > 0))) continue;
    const { msgs, skipped } = await unreadMessages(c.id, c.last_read, me);
    if (!msgs.length) continue;
    if (skipped) {
      items.push(skippedItem(c.id, msgs[0].ts));
      continue;
    }
    const info = await convInfo(c.id);
    const chName = await convDisplayName(c.id, info);
    const mention = msgs.find(m => (m.text || '').includes(`<@${me}>`));
    const latest = msgs[0];
    const sender = mention || latest;
    items.push({
      id: `${c.id}:${latest.ts}`, channel: c.id, channelType: 'channel',
      ts: latest.ts, threadTs: '', from: await userName(sender.user), fromId: sender.user,
      subject: mention ? `@mention in ${chName}` : `Unread in ${chName}`,
      channelName: chName, received: tsToIso(latest.ts), isRead: false, unreadCount: msgs.length,
      // The preview (what triage reads) always carries the mention, even when newer chatter buries it.
      preview: await previewText(!mention || msgs.slice(0, 5).includes(mention) ? msgs : [...msgs.slice(0, 4), mention]),
      unread: await unreadSpan(msgs),
      knownContact: false, fromBot: await fromBot(sender),
    });
  }

  // Subscribed threads with unread replies: one item per thread, keyed to the latest unread reply. A
  // thread carries its OWN read cursor (root_msg.last_read) separate from the channel's, so thread
  // replies never appear in conversations.history above — they're enumerated here.
  // Deliberately NOT muted-filtered: `subscriptions.thread.getView` only returns threads you replied to
  // or were mentioned in, so muting the parent channel (ambient noise) doesn't apply — Slack's own
  // Threads panel surfaces these the same way, mute or not.
  try {
    const view = await call('subscriptions.thread.getView', { limit: '50' });
    for (const t of view.threads || []) {
      const root = t.root_msg || {};
      const channel = root.channel;
      if (!channel) continue;
      if (!newer(root.latest_reply, root.last_read)) continue;  // no unread replies
      const { msgs: unread, skipped } = unreadOf(t.unread_replies || [], root.last_read, me);
      if (!unread.length) continue;
      const latest = unread[0];
      if (skipped) {
        items.push(skippedItem(channel, latest.ts, root.thread_ts || root.ts));
        continue;
      }
      const info = await convInfo(channel);
      const chName = await convDisplayName(channel, info);
      const from = await userName(latest.user);
      const mentioned = unread.some(m => (m.text || '').includes(`<@${me}>`));
      const threadTs = root.thread_ts || root.ts;
      items.push({
        id: `${channel}:${latest.ts}`, channel, channelType: 'thread',
        ts: latest.ts, threadTs, from, fromId: latest.user,
        subject: mentioned ? `@mention in thread in ${chName}` : `Thread reply in ${chName}`,
        channelName: chName, received: tsToIso(latest.ts), isRead: false, unreadCount: unread.length,
        preview: await previewText(unread), unread: await unreadSpan(unread),
        knownContact: await hasMeMessage(channel, me, threadTs), fromBot: await fromBot(latest),
      });
    }
  } catch { /* threads view unavailable — DMs/mentions still enumerate */ }

  items.sort((a, b) => parseFloat(b.ts) - parseFloat(a.ts));
  const top = parseInt(args.top || '50', 10);
  const out = items.filter(it => args.json || !it.skipped).slice(0, top);

  if (args.json) { console.log(JSON.stringify(out, null, 2)); return; }
  if (!out.length) { console.log('No unread DMs, mentions, channel messages, or thread replies.'); return; }
  console.log(`${out.length} unread item(s) (newest first):`);
  for (const it of out) {
    console.log(`\n--- ${it.received.slice(0, 16)}  |  ${it.subject}`);
    console.log(`    from: ${it.from}  (${it.channelName})`);
    console.log(`    id:   ${it.id}${it.threadTs ? `  thread:${it.threadTs}` : ''}`);
    console.log(`    text: ${it.preview.slice(0, 160)}`);
  }
}

// Fetch one message — from the thread (conversations.replies) when --thread-ts is given, else the
// channel timeline (conversations.history). A threaded reply is not reliably returned by history.
async function fetchOne(channel, ts, threadTs) {
  if (threadTs && threadTs !== ts) {
    // Bounded to the one reply, so a reply past the first page of a long thread is still found.
    const r = await call('conversations.replies',
      { channel, ts: threadTs, oldest: ts, latest: ts, inclusive: 'true', limit: '2' });
    return (r.messages || []).find(m => m.ts === ts) || null;
  }
  const r = await call('conversations.history',
    { channel, latest: ts, oldest: ts, inclusive: 'true', limit: '1' });
  return (r.messages || [])[0] || null;
}

async function show() {
  if (!args.channel || !args.ts) throw new Error('--show requires --channel and --ts');
  const m = await fetchOne(args.channel, args.ts, args['thread-ts']);
  if (!m) { console.log('Message not found.'); return; }
  const from = await userName(m.user);
  const text = await messageText(m);
  const files = fileMeta(m.files);
  let isMe = false;
  try { isMe = !!m.user && m.user === (await call('auth.test')).user_id; } catch { /* the marker is optional */ }
  let permalink = '';
  try { permalink = (await call('chat.getPermalink', { channel: args.channel, message_ts: args.ts })).permalink || ''; }
  catch { /* permalink optional */ }
  if (args.json) {
    console.log(JSON.stringify({ channel: args.channel, ts: args.ts, threadTs: args['thread-ts'] || '',
      from, fromId: m.user, isMe, received: tsToIso(args.ts), text, permalink,
      ...(files.length ? { files } : {}) }, null, 2));
    return;
  }
  console.log(`From: ${from}${isMe ? ' (you)' : m.user ? ` <@${m.user}>` : ''}`);
  console.log(`When: ${tsToIso(args.ts)}`);
  if (permalink) console.log(`Link: ${permalink}`);
  console.log(`\n${text || '(no text)'}`);
  for (const f of files) console.log(`\n[Attachment: ${f.name} (${f.mimetype})] ${f.permalink}`);
  if (files.length) {
    const thread = args['thread-ts'] ? ` --thread-ts=${args['thread-ts']}` : '';
    console.log('\nThe files are part of the message: open each image before judging or answering it. Save them with '
      + `\`node slack.js --save-files --channel=${args.channel} --ts=${args.ts}${thread} --out-dir=<dir>\``);
  }
}

// Save the files one message carries into --out-dir, so a reader can open a posted screenshot rather
// than judge the message by its words alone. The bytes come from each file's url_private_download with the
// same token and cookie as every API call. Prints one line per file (saved path, or why it wasn't saved);
// --json prints [{id, name, mimetype, saved}] or [{id, name, mimetype, error}]. Each download gets 30s. Exits non-zero when a download or
// write failed; a file that can't be saved by its nature (see message-files.js) is reported, not failed. Names already in --out-dir are left alone, so the files of several messages can share it.
async function saveFiles() {
  if (!args.channel || !args.ts || !args['out-dir'] || args['out-dir'] === true) {
    throw new Error('--save-files requires --channel, --ts, and --out-dir');
  }
  const fs = require('fs');
  const path = require('path');
  const { MAX_SAVE_BYTES, unsavable, savedName } = require('./message-files');
  const m = await fetchOne(args.channel, args.ts, args['thread-ts']);
  if (!m) throw new Error('Message not found.');
  const outDir = path.resolve(String(args['out-dir']));
  fs.mkdirSync(outDir, { recursive: true });
  const taken = new Set(fs.readdirSync(outDir).map(n => n.toLowerCase()));
  const out = [];
  for (const [i, f] of (m.files || []).entries()) {
    const { id, name, mimetype } = fileMeta([f])[0];
    let error = unsavable(f);
    if (!error) {
      try {
        const res = await fetch(f.url_private_download, { headers: { Authorization: `Bearer ${TOKEN}`, Cookie: `d=${COOKIE}` },
          signal: AbortSignal.timeout(30000) });
        const type = res.headers.get('content-type') || '';
        // A sign-in page comes back as HTML with a 200, so a file that isn't HTML itself never accepts one.
        if (!res.ok) error = `download failed: HTTP ${res.status}`;
        else if (/text\/html/i.test(type) && !/html/i.test(`${mimetype} ${f.filetype || ''}`)) error = 'download returned a sign-in page';
        else if (Number(res.headers.get('content-length')) > MAX_SAVE_BYTES) error = `larger than ${MAX_SAVE_BYTES / 1024 / 1024} MB`;
        else {
          const bytes = Buffer.from(await res.arrayBuffer());
          const saved = path.join(outDir, savedName(f, i, taken));
          try {
            fs.writeFileSync(saved, bytes);
            out.push({ id, name, mimetype, saved });
            continue;
          } catch (e) {
            error = `could not write the file: ${e.message}`;
          }
        }
      } catch (e) {
        error = `download failed: ${e.message}`;
      }
      // A file unsavable() turns away is a fact about the file; a failed download or write is a failure.
      process.exitCode = 1;
    }
    out.push({ id, name, mimetype, error });
  }
  if (args.json) { console.log(JSON.stringify(out, null, 2)); return; }
  if (!out.length) { console.log('The message carries no files.'); return; }
  for (const r of out) console.log(r.saved ? `saved: ${r.saved}` : `not saved: ${r.name} (${r.mimetype}) - ${r.error}`);
}

// Recent messages, oldest first: a whole thread (conversations.replies) when --thread-ts is given,
// else the channel/DM/group-DM timeline (conversations.history). Unlike --show, this surfaces
// everything around a captured message — including a reply posted after capture, in either direction —
// so a situational check never mistakes one linked message for the whole conversation.
async function history() {
  if (!args.channel) throw new Error('--history requires --channel');
  const limit = String(args.limit || '50');
  let msgs;
  if (args['thread-ts']) {
    const r = await call('conversations.replies', { channel: args.channel, ts: args['thread-ts'], limit });
    msgs = r.messages || [];
  } else {
    const r = await call('conversations.history', { channel: args.channel, limit });
    msgs = (r.messages || []).slice().reverse();
    if (args['with-threads']) msgs = await withThreads(call, args.channel, msgs);
  }
  const me = (await call('auth.test')).user_id;
  const out = [];
  for (const m of msgs) {
    const entry = {
      ts: m.ts, threadTs: m.thread_ts || '', replyCount: m.reply_count || 0,
      from: await userName(m.user || m.bot_id), fromId: m.user, isMe: !!m.user && m.user === me,
      received: tsToIso(m.ts), text: await messageText(m),
    };
    if (m.files && m.files.length) entry.files = fileMeta(m.files);
    if (m.reactions) entry.reactions = reactionsOf(m, me);
    out.push(entry);
  }
  if (args.json) { console.log(JSON.stringify(out, null, 2)); return; }
  if (!out.length) { console.log('No messages.'); return; }
  console.log(`${out.length} message(s), oldest first${args['with-threads'] ? ', each thread together at its parent' : ''}:`);
  for (const m of out) {
    console.log(`\n--- ${m.received.slice(0, 16)} | ${m.from}${m.isMe ? ' (you)' : m.fromId ? ` <@${m.fromId}>` : ''} (ts=${m.ts}` +
      `${m.threadTs ? `, thread=${m.threadTs}` : ''}${m.replyCount ? `, replies=${m.replyCount}` : ''})`);
    // Every body line is indented so message text can't pass for a header or attachment line.
    console.log((m.text || '(no text)').replace(/^/gm, '  '));
    for (const f of m.files || []) console.log(`[Attachment: ${f.name} (${f.mimetype})] ${f.permalink}`);
    if (m.reactions) console.log(reactionLine(m.reactions));
  }
}

// A search hit's thread root rides only on its permalink (`?thread_ts=`), not on the match object.
const permalinkThreadTs = (permalink) => {
  const m = /[?&]thread_ts=([0-9.]+)/.exec(permalink || '');
  return m ? m[1] : '';
};

async function sentSince() {
  const day = String(args['sent-since']);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day)) throw new Error('--sent-since takes a YYYY-MM-DD day');
  // `after:` is exclusive, so the day before makes the given day inclusive.
  const after = new Date(Date.parse(`${day}T00:00:00Z`) - 86400000).toISOString().slice(0, 10);
  const out = [];
  for (let page = 1, pages = 1; page <= pages; page++) {
    const r = await call('search.messages', {
      query: `from:me after:${after}`, sort: 'timestamp', sort_dir: 'asc', count: '100', page: String(page),
    });
    const m = r.messages || {};
    pages = (m.paging && m.paging.pages) || 1;
    for (const hit of m.matches || []) {
      out.push({
        channel: (hit.channel && hit.channel.id) || '', ts: hit.ts,
        threadTs: permalinkThreadTs(hit.permalink), sent: tsToIso(hit.ts), text: hit.text || '',
      });
    }
  }
  if (args.json) { console.log(JSON.stringify(out, null, 2)); return; }
  console.log(`${out.length} message(s) sent since ${day}, oldest first:`);
  for (const m of out) {
    console.log(`\n--- ${m.sent.slice(0, 16)} | ${m.channel} (ts=${m.ts}${m.threadTs ? `, thread=${m.threadTs}` : ''})`);
    console.log(clean(m.text) || '(no text)');
  }
}

// A search hit's sender: the person's name, else the Slack handle the hit carries, else the id.
async function searchSender(hit) {
  const name = hit.user ? await userName(hit.user) : '';
  return name && name !== hit.user ? name : hit.username || hit.user || '';
}

const SEARCH_PAGES = 5;

async function search() {
  if (typeof args.search !== 'string' || !args.search.trim()) throw new Error('--search takes a query: --search=<query>');
  const query = args.search;
  const top = Math.max(1, Math.min(parseInt(args.top, 10) || 20, 100));
  // An IM hit's channel `name` is the other member's user id.
  const where = async (c) => (c.is_im ? `a DM with ${await userName(c.name)}` : c.is_mpim ? 'a group DM' : `#${c.name || c.id}`);
  const out = [];
  // --top-level drops replies after each page, so it reads further pages (up to SEARCH_PAGES) to fill `top`.
  const pages = args['top-level'] ? SEARCH_PAGES : 1;
  for (let page = 1; page <= pages && out.length < top; page++) {
    const r = await call('search.messages', { query, sort: 'timestamp', sort_dir: 'desc', count: String(top), page: String(page) });
    const matches = (r.messages || {}).matches || [];
    for (const hit of matches) {
      if (out.length >= top) break;
      const rootTs = permalinkThreadTs(hit.permalink);
      if (args['top-level'] && rootTs && rootTs !== hit.ts) continue;  // a reply; a thread's parent stays
      out.push({
        channel: (hit.channel && hit.channel.id) || '', where: await where(hit.channel || {}),
        ts: hit.ts, threadTs: rootTs,
        from: await searchSender(hit),
        sent: tsToIso(hit.ts), text: await messageText(hit), permalink: hit.permalink || '',
      });
    }
    if (matches.length < top) break;  // the last page
  }
  if (args.json) { console.log(JSON.stringify(out, null, 2)); return; }
  console.log(`${out.length} message(s) matching ${JSON.stringify(query)}, newest first:`);
  for (const m of out) {
    const local = new Date(m.sent).toLocaleString('en-US', { year: 'numeric', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', timeZoneName: 'short' });
    console.log(`\n--- ${local} | ${m.from} in ${m.where} ${m.permalink}`);
    console.log(clean(m.text) || '(no text)');
  }
}

async function react() {
  if (!args.channel || !args.ts || !args.emoji) throw new Error('--react requires --channel, --ts, and --emoji');
  const name = args.emoji.replace(/^:|:$/g, '');
  try {
    await call('reactions.add', { channel: args.channel, timestamp: args.ts, name });
  } catch (e) {
    // Russell may have added the same emoji himself in Slack; the reaction is there either way.
    if (!/already_reacted/.test(e.message)) throw e;
    console.log(`:${name}: was already on message ${args.ts} in ${args.channel}.`);
    return;
  }
  console.log(`Reacted :${name}: on message ${args.ts} in ${args.channel}.`);
}

async function unreact() {
  if (!args.channel || !args.ts || !args.emoji) throw new Error('--unreact requires --channel, --ts, and --emoji');
  const name = args.emoji.replace(/^:|:$/g, '');
  try {
    await call('reactions.remove', { channel: args.channel, timestamp: args.ts, name });
  } catch (e) {
    // Russell may have taken it off himself in Slack; the reaction is gone either way.
    if (!/no_reaction/.test(e.message)) throw e;
    console.log(`:${name}: was already off message ${args.ts} in ${args.channel}.`);
    return;
  }
  console.log(`Removed :${name}: from message ${args.ts} in ${args.channel}.`);
}

// Advance the read cursor to `ts` — subscriptions.thread.mark for a threaded reply, else
// conversations.mark. Shared by --mark and the post-send auto-mark below.
async function markRead(channel, ts, threadTs) {
  if (threadTs) {
    await call('subscriptions.thread.mark', { channel, thread_ts: threadTs, ts, read: '1' });
    return;
  }
  await call('conversations.mark', { channel, ts });
}

// Russell's read cursor (`last_read` ts) on a conversation, or on one thread when threadTs is given; ''
// when Slack reports none. conversations.info carries a channel/DM's cursor for a user token, and the
// parent message conversations.replies returns carries a subscribed thread's.
async function readCursor(channel, threadTs) {
  if (threadTs) {
    const r = await call('conversations.replies', { channel, ts: threadTs, limit: '1' });
    return ((r.messages || [])[0] || {}).last_read || '';
  }
  const info = (await call('conversations.info', { channel })).channel || {};
  return info.last_read || '';
}

// Both cursors a post can touch: the conversation's own, and the thread's when the post is a thread reply.
async function cursors(channel, threadTs) {
  const out = { channel: await readCursor(channel, '') };
  if (threadTs) {
    try { out.thread = await readCursor(channel, threadTs); } catch { out.thread = ''; }
  }
  return out;
}

async function readCursorCmd() {
  if (!args.channel) throw new Error('--read-cursor requires --channel');
  const threadTs = args['thread-ts'] && args['thread-ts'] !== true ? args['thread-ts'] : '';
  const c = await cursors(args.channel, threadTs);
  if (args.json) { console.log(JSON.stringify(c, null, 2)); return; }
  console.log(`channel last_read: ${c.channel || '(none)'}${threadTs ? `\nthread last_read: ${c.thread || '(none)'}` : ''}`);
}

async function mark() {
  if (!args.channel || !args.ts) throw new Error('--mark requires --channel and --ts');
  await markRead(args.channel, args.ts, args['thread-ts']);
  if (args['thread-ts']) {
    console.log(`Marked thread ${args['thread-ts']} in ${args.channel} read up to ${args.ts}. Reversible.`);
    return;
  }
  console.log(`Marked ${args.channel} read up to ${args.ts}. Reversible — re-reading the conversation re-surfaces it.`);
}

// The --file paths, comma-separated; [] when --file is absent.
function filePathsArg(verb) {
  if (!args.file) return [];
  const paths = args.file === true ? [] : String(args.file).split(',').map(p => p.trim()).filter(Boolean);
  if (!paths.length) throw new Error(`${verb}: --file names no files`);
  return paths;
}

// Upload one or more local files to Slack via the current (v2) upload flow: for each file, reserve an
// upload URL sized to it and POST the raw bytes there (multipart/form-data — the one call in this script
// that isn't a plain call() since it hits the reserved upload_url, not api/<method>, and carries a file
// body instead of form params). Then ONE files.completeUploadExternal call with every file id finishes
// the upload. With a channel (--send) it also posts them into the conversation (with
// channel_id/initial_comment/thread_ts, same as chat.postMessage's params), so the body and all the files
// land as a single message. Without one (--create-draft) the files stay private to the uploader, shared
// nowhere, until the draft that carries their ids is sent. Every file is read before anything is
// uploaded, so a bad path fails before Slack sees a byte. Returns every uploaded file id, plus the first
// file entry completeUploadExternal reports (where --send finds the posted message).
async function uploadFiles(verb, filePaths, channel, initialComment, threadTs) {
  const fs = require('fs');
  const path = require('path');
  const loaded = filePaths.map(filePath => {
    try {
      return { data: fs.readFileSync(filePath), filename: path.basename(filePath) };
    } catch {
      throw new Error(`${verb}: cannot read --file ${filePath}`);
    }
  });

  const uploaded = [];
  for (const { data, filename } of loaded) {
    const reserved = await call('files.getUploadURLExternal', { filename, length: String(data.length) });
    const form = new FormData();
    form.append('file', new Blob([data]), filename);
    const uploadRes = await fetch(reserved.upload_url, { method: 'POST', body: form });
    if (!uploadRes.ok) throw new Error(`file upload POST failed for ${filename}: HTTP ${uploadRes.status}`);
    uploaded.push({ id: reserved.file_id, title: filename });
  }

  const completeParams = { files: JSON.stringify(uploaded) };
  if (channel) completeParams.channel_id = channel;
  if (initialComment) completeParams.initial_comment = initialComment;
  if (threadTs) completeParams.thread_ts = threadTs;
  const r = await call('files.completeUploadExternal', completeParams);
  return { ids: uploaded.map(u => u.id), first: (r.files && r.files[0]) || {} };
}

// A freshly-uploaded file's message ts, if Slack's response says where it landed — used only to mark
// the conversation read afterward (best-effort, see below). completeUploadExternal nests share info
// under shares.public/private, keyed by channel id, each an array of share entries with a ts.
function postedTs(fileEntry, channel) {
  const shares = fileEntry.shares || {};
  for (const bucket of [shares.private, shares.public]) {
    const entries = bucket && bucket[channel];
    if (entries && entries.length) return entries[0].ts;
  }
  return null;
}

// REAL SEND — post a reviewed body (optionally with an attached file) to a conversation as the signed-in
// user. When it may run is "Sending" in the skill's SKILL.md.
// The body comes from a file (never an inline arg) so the writing-review gate can read and
// receipt it, the same way the mail staging commands take --body-file. The body is Slack mrkdwn:
// chat.postMessage (and a file's initial_comment) render `<url|text>` as a link and `<@U…>` as a mention.
async function send() {
  if (!args.channel) {
    throw new Error('--send requires --channel (a DM/group/channel/conversation id; resolve a person with --find-dm)');
  }
  const text = readBody('--send');
  if (args.broadcast && !(args['thread-ts'] && args['thread-ts'] !== true)) {
    throw new Error('--broadcast only applies to a thread reply (pass --thread-ts)');
  }
  const filePaths = filePathsArg('--send');
  if (args.broadcast && filePaths.length) {
    throw new Error('--broadcast cannot be combined with --file (file uploads have no also-send-to-channel option)');
  }
  if (args['keep-unread'] && filePaths.length) {
    throw new Error('--keep-unread applies to a plain-text send, not --file');
  }

  if (filePaths.length) {
    const fileEntry = (await uploadFiles('--send', filePaths, args.channel, text, args['thread-ts'])).first;
    const ts = postedTs(fileEntry, args.channel);
    if (ts) {
      try {
        await markRead(args.channel, ts, args['thread-ts']);
      } catch (e) {
        console.error(`Warning: sent, but failed to mark read: ${e.message}`);
      }
    }
    const permalink = fileEntry.permalink || '';
    const noun = filePaths.length === 1 ? 'file' : `${filePaths.length} files`;
    console.log(`Sent ${noun} to ${args.channel}.${permalink ? ` Link: ${permalink}` : ''}`);
    return;
  }

  const params = { channel: args.channel, text };
  if (args['thread-ts']) params.thread_ts = args['thread-ts'];
  if (args.broadcast) params.reply_broadcast = 'true';
  report(await post(params));
}

// REAL SEND of a staged draft: post what the draft holds now, Russell's edits in Slack included, to the
// draft's own destination, then delete the draft so no sendable copy is left. Slack has no API that
// sends a draft, so this posts its saved rich_text blocks the way --send posts a body. --channel (and
// --thread-ts for a thread reply) name the conversation it was staged for, and a draft addressed
// anywhere else is refused, so a mistyped id can't post another conversation's draft. An id no longer
// active exits 2: as gone when that conversation holds no draft (he sent or deleted it), as stale when
// it holds another one (re-staged), naming it. A draft carrying files is refused, since its uploads
// can't be attached to a posted message; Russell sends that one from Slack.
async function sendDraft() {
  const id = args['send-draft'];
  if (!id || id === true) throw new Error('--send-draft requires a draft id (see --list-drafts)');
  if (!args.channel || args.channel === true) throw new Error('--send-draft requires --channel, the conversation the draft was staged for');
  const threadTs = args['thread-ts'] && args['thread-ts'] !== true ? args['thread-ts'] : '';
  const found = findStagedDraft(await activeDrafts(), id, args.channel, threadTs);
  if (!found.draft) {
    process.exitCode = 2;
    if (args.json) { console.log(JSON.stringify({ ...found, draftId: id }, null, 2)); return; }
    console.log(found.status === 'stale'
      ? `Draft ${id} is no longer active, but draft ${found.current} is staged there now. Nothing posted.`
      : `Draft ${id} is gone: it was sent or deleted in Slack. Nothing posted.`);
    return;
  }
  const draft = found.draft;
  const params = draftPostParams(draft);
  const sent = await post(params);
  let draftDeleted = true;
  try {
    await deleteDraftById(draft);
  } catch (e) {
    draftDeleted = false;
    console.error(`Warning: sent, but draft ${id} is still in Slack and could be sent again; delete it with --delete-draft: ${e.message}`);
  }
  report(sent, { status: 'sent', draftId: id, draftDeleted, text: params.text });
}

// Post one message and settle its read cursor; --send and --send-draft both post through here.
// --keep-unread leaves the conversation exactly as unread as it was: it reads the read cursors before
// the post and again after, and puts back any cursor the post moved. The drainer's acknowledgement
// sweep sends with it, because its ack must not mark the person's still-unhandled message read.
async function post(params) {
  const keepUnread = !!args['keep-unread'];
  const before = keepUnread ? await cursors(params.channel, params.thread_ts) : null;
  const r = await call('chat.postMessage', params);
  let cursor = null;
  if (keepUnread) {
    // The message is already out, so a cursor failure here is a warning: throwing would read as a
    // failed send and invite a second one.
    try {
      const after = await cursors(r.channel, params.thread_ts);
      const restored = [];
      for (const which of Object.keys(before)) {
        if (before[which] && after[which] && after[which] !== before[which]) {
          await markRead(r.channel, before[which], which === 'thread' ? params.thread_ts : '');
          restored.push(which);
        }
      }
      cursor = { before, after, restored };
    } catch (e) {
      // Exit 3: sent, but the conversation may now read as read, which a caller has to flag.
      console.error(`Warning: sent, but failed to put the read cursor back: ${e.message}`);
      cursor = { before, error: e.message, restored: [] };
      process.exitCode = 3;
    }
  } else {
    // A post doesn't advance the read cursor the way the Slack client does, so the conversation
    // stays bold forever with our own reply as the only "unread" message. Mark it ourselves —
    // best-effort: the send already succeeded, so a mark failure is a warning, never a retry/fail.
    try {
      await markRead(r.channel, r.ts, params.thread_ts);
    } catch (e) {
      console.error(`Warning: sent, but failed to mark read: ${e.message}`);
    }
  }
  let permalink = '';
  try {
    permalink = (await call('chat.getPermalink', { channel: r.channel, message_ts: r.ts })).permalink || '';
  } catch { /* permalink optional — the send already succeeded */ }
  return { channel: r.channel, ts: r.ts, permalink, cursor };
}

function report({ channel, ts, permalink, cursor }, extra = {}) {
  if (args.json) {
    console.log(JSON.stringify({ ...extra, channel, ts, permalink, ...(cursor ? { cursor } : {}) }, null, 2));
    return;
  }
  console.log(`Sent to ${channel} at ts ${ts}.${permalink ? ` Link: ${permalink}` : ''}`);
  if (cursor && !cursor.error) {
    console.log(cursor.restored.length
      ? `Read cursor moved on send and was put back (${cursor.restored.join(', ')}).`
      : 'Read cursor did not move on send.');
  }
}

// Read a --body-file the same way --send does: normalized newlines, trimmed, never empty.
function readBody(verb) {
  const bodyFile = args['body-file'];
  if (!bodyFile || bodyFile === true) {
    throw new Error(`${verb} requires --body-file (the reviewed message body; the writing-review gate reads it)`);
  }
  let text;
  try {
    text = require('fs').readFileSync(bodyFile, 'utf8').replace(/\r\n/g, '\n').replace(/\r/g, '\n').trim();
  } catch {
    throw new Error(`${verb}: cannot read --body-file ${bodyFile}`);
  }
  if (!text) throw new Error(`${verb}: --body-file ${bodyFile} is empty`);
  return text;
}

const { richTextBlocks, rawTokensIn, draftText, draftPostParams, findStagedDraft } = require('./draft-body');

async function listDrafts() {
  const drafts = await activeDrafts();
  const channel = args.channel && args.channel !== true ? args.channel : '';
  const threadTs = args['thread-ts'] && args['thread-ts'] !== true ? args['thread-ts'] : '';
  const out = drafts
    .filter(d => !channel || (d.destinations || []).some(x =>
      x.channel_id === channel && (!threadTs || x.thread_ts === threadTs)))
    .map(d => ({
      id: d.id,
      destinations: (d.destinations || []).map(x => ({ channel: x.channel_id, threadTs: x.thread_ts || '', broadcast: !!x.broadcast })),
      updated: d.last_updated_ts ? tsToIso(d.last_updated_ts) : '',
      text: draftText(d.blocks),
      blocks: d.blocks,
      rawTokens: rawTokensIn(d.blocks),
      files: d.file_ids,
    }));
  for (const d of out) d.files = await draftFiles(d.files);
  if (args.json) { console.log(JSON.stringify(out, null, 2)); return; }
  if (!out.length) { console.log(channel ? `No active draft in ${channel}${threadTs ? ` thread ${threadTs}` : ''}.` : 'No active drafts.'); return; }
  for (const d of out) {
    const dest = d.destinations.map(x => x.channel + (x.threadTs ? ` thread:${x.threadTs}` : '') + (x.broadcast ? ' +channel' : '')).join(', ');
    console.log(`\n--- ${d.id}  |  ${dest}  |  updated ${d.updated.slice(0, 16)}`);
    console.log(d.text || '(no text)');
    if (d.rawTokens.length) console.log(`!! RAW, not a real mention: ${d.rawTokens.join(', ')}`);
    for (const f of d.files) console.log(`[Attachment: ${f.name}${f.mimetype ? ` (${f.mimetype})` : ''}]`);
  }
}

// A draft carries only its attachments' ids; files.info names each one. A file Slack no longer has
// keeps its id as the name, so the listing still shows that the draft points at it; any other lookup
// failure (auth, scope) fails the listing rather than passing for a missing file. One lookup at a
// time, so a listing of many drafts never bursts into Slack's rate limit.
async function draftFiles(ids) {
  const out = [];
  for (const id of ids || []) {
    try {
      out.push({ id, ...fileMeta([(await call('files.info', { file: id })).file || {}])[0] });
    } catch (e) {
      if (!/file_not_found|file_deleted/.test(e.message)) throw e;
      out.push({ id, name: id, mimetype: '' });
    }
  }
  return out;
}

// Best-effort removal of files this run uploaded for a draft that then failed to save, so a failed
// stage leaves no stray private upload behind.
async function deleteUploads(ids) {
  for (const id of ids) await call('files.delete', { file: id }).catch(() => {});
}

// Every active draft from drafts.list, paginated.
async function activeDrafts() {
  const drafts = [];
  let cursor = '';
  do {
    const r = await call('drafts.list', cursor ? { limit: '100', cursor } : { limit: '100' });
    drafts.push(...(r.drafts || []));
    cursor = (r.response_metadata && r.response_metadata.next_cursor) || '';
  } while (cursor);
  return drafts.filter(d => !d.is_sent && !d.is_deleted);
}

// drafts.delete wants the draft's last_updated_ts plus one second as client_last_updated_ts: the exact
// value is rejected as draft_has_conflict and omitting it as invalid_arguments.
async function deleteDraftById(draft) {
  const clientTs = (parseFloat(draft.last_updated_ts || '0') + 1).toFixed(6);
  await call('drafts.delete', { draft_id: draft.id, client_last_updated_ts: clientTs });
}

async function deleteDraft() {
  const id = args['delete-draft'];
  if (!id || id === true) throw new Error('--delete-draft requires a draft id (see --list-drafts)');
  const draft = (await activeDrafts()).find(d => d.id === id);
  if (!draft) throw new Error(`--delete-draft: no active draft ${id}`);
  await deleteDraftById(draft);
  console.log(`Draft ${id} deleted. It was never sent.`);
}

// Create an unsent draft on the server - reaches no one; Russell sends it himself from his own Slack.
// --broadcast ticks the thread reply's "Also send to <channel>" box; --replace swaps out the existing
// draft (Slack allows one per conversation and one per thread) instead of failing with attached_draft_exists.
async function createDraft() {
  if (!args.channel || args.channel === true) throw new Error('--create-draft requires --channel');
  const text = readBody('--create-draft');
  const destination = { channel_id: args.channel };
  if (args['thread-ts'] && args['thread-ts'] !== true) destination.thread_ts = args['thread-ts'];
  if (args.broadcast) {
    if (!destination.thread_ts) throw new Error('--broadcast only applies to a thread reply (pass --thread-ts)');
    destination.broadcast = true;
  }
  const filePaths = filePathsArg('--create-draft');
  const fileIds = filePaths.length ? (await uploadFiles('--create-draft', filePaths)).ids : [];
  const create = () => call('drafts.create', {
    client_msg_id: require('crypto').randomUUID(),
    blocks: JSON.stringify(richTextBlocks(text)),
    file_ids: JSON.stringify(fileIds),
    destinations: JSON.stringify([destination]),
    is_from_composer: 'false',
  });
  let r;
  try {
    try {
      r = await create();
    } catch (e) {
      if (!args.replace || !e.message.includes('attached_draft_exists')) throw e;
      const stale = (await activeDrafts()).filter(d => (d.destinations || []).some(x =>
        x.channel_id === destination.channel_id && (x.thread_ts || '') === (destination.thread_ts || '')));
      for (const d of stale) await deleteDraftById(d);
      r = await create();
    }
  } catch (e) {
    await deleteUploads(fileIds);
    throw e;
  }
  const id = (r.draft && r.draft.id) || '';
  const saved = (await activeDrafts()).find(d => d.id === id);
  const raw = rawTokensIn((saved || r.draft || {}).blocks);
  if (raw.length) {
    if (saved) {
      await deleteDraftById(saved);
      await deleteUploads(fileIds);
    }
    throw new Error(`--create-draft: the saved draft still shows raw ${raw.join(', ')} instead of a real mention; it was deleted. Fix the token with the person's own id (see the slack skill's Mentions rule under Send).`);
  }
  console.log(`Draft ${id} saved in ${args.channel}${destination.thread_ts ? ` thread ${destination.thread_ts}` : ''}${destination.broadcast ? ' (also sent to channel)' : ''}. Not sent.`);
  for (const p of new Set(filePaths.map(p => require('path').resolve(p)))) console.log(`attachment: ${p}`);
}

async function check() {
  const r = await call('auth.test');
  console.log(`Signed in as ${r.user} (${r.team}, team ${r.team_id}). user_id ${r.user_id}.`);
}

async function findDm() {
  const query = String(args['find-dm'] || '').toLowerCase();
  if (!query) throw new Error('--find-dm requires a name, e.g. --find-dm="Jane Doe"');
  const matches = [];
  let cursor = '';
  do {
    const r = await call('users.list', { limit: '200', cursor });
    for (const u of r.members || []) {
      if (u.deleted || u.is_bot || u.id === 'USLACKBOT') continue;
      const name = u.real_name || (u.profile && u.profile.real_name) || u.name || '';
      if (name.toLowerCase().includes(query)) matches.push({ id: u.id, name });
    }
    cursor = (r.response_metadata && r.response_metadata.next_cursor) || '';
  } while (cursor);
  const out = [];
  for (const u of matches) {
    const r = await call('conversations.open', { users: u.id });
    out.push({ userId: u.id, name: u.name, channel: (r.channel && r.channel.id) || '' });
  }
  if (args.json) { console.log(JSON.stringify(out, null, 2)); return; }
  if (!out.length) { console.log(`No user matching "${args['find-dm']}".`); return; }
  for (const o of out) console.log(`${o.name} (${o.userId}) -> DM channel ${o.channel}`);
}

// The id of the DM already open with a user, or '' when there is none. It reads the DM list because
// conversations.open creates a missing DM even when passed prevent_creation.
async function existingDm(userId) {
  let cursor = '';
  do {
    const r = await call('conversations.list', { types: 'im', limit: '1000', cursor });
    const dm = (r.channels || []).find(c => c.user === userId);
    if (dm) return dm.id;
    cursor = (r.response_metadata && r.response_metadata.next_cursor) || '';
  } while (cursor);
  return '';
}

// Open (or find the existing) 1:1 DM with a known Slack user ID — the ID-based counterpart to --find-dm's
// name-substring search, for when a batch of member IDs is already in hand (e.g. from a roster) and
// searching users.list by name one at a time would be the wrong tool.
async function openDm() {
  const userId = args['open-dm'];
  if (!userId || userId === true) {
    throw new Error('--open-dm requires a Slack user ID, e.g. --open-dm=U0123456');
  }
  const channel = args.existing ? await existingDm(userId)
    : ((await call('conversations.open', { users: userId })).channel || {}).id || '';
  if (args.json) { console.log(JSON.stringify({ userId, channel }, null, 2)); return; }
  console.log(`DM channel with ${userId}: ${channel}`);
}

// A display name for any Slack id: a user id gives the person's name, a DM id gives the other member's
// name, a channel or group DM id gives its name. Read-only; falls back to the id itself when Slack
// knows nothing more, so a caller can always print the result.
async function resolveName() {
  const id = String(args['resolve-name']);
  let name = id;
  let kind;
  if (/^[UW][A-Z0-9]+$/.test(id)) {
    name = await userName(id);
  } else if (/^S[A-Z0-9]+$/.test(id)) {
    const handle = await usergroupHandle(id);
    name = handle ? `@${handle}` : id;
  } else {
    const r = await convName(id, await convInfo(id));
    kind = r.kind;
    name = r.kind === 'channel' ? `#${r.name}` : (r.name || id);
  }
  if (args.json) { console.log(JSON.stringify({ id, name, kind }, null, 2)); return; }
  console.log(name);
}

// Channels Russell is a member of whose name contains a fragment: public and private channels and group
// DMs, from users.conversations (member-only by design), paginated. Read-only.
async function findChannel() {
  const given = args['find-channel'] === true ? '' : args['find-channel'];
  const query = given.trim().toLowerCase().replace(/^[#@]/, '').replace(/\s+/g, '-');
  if (!query) throw new Error('--find-channel requires a name fragment, e.g. --find-channel=treasurer');
  const out = [];
  let cursor = '';
  do {
    const r = await call('users.conversations', {
      types: 'public_channel,private_channel,mpim', exclude_archived: 'true', limit: '200', cursor,
    });
    for (const c of r.channels || []) {
      if ((c.name || '').toLowerCase().includes(query)) {
        out.push({ id: c.id, name: c.name, private: !!c.is_private, groupDm: !!c.is_mpim });
      }
    }
    cursor = (r.response_metadata && r.response_metadata.next_cursor) || '';
  } while (cursor);
  if (args.json) { console.log(JSON.stringify(out, null, 2)); return; }
  if (!out.length) { console.log(`No channel you belong to matches "${given}".`); return; }
  for (const c of out) console.log(`${c.id}  ${c.groupDm ? c.name : `#${c.name}`}  (${c.groupDm ? 'group DM' : c.private ? 'private' : 'public'})`);
}

async function findByDomain() {
  const domain = String(args['find-by-domain'] || '').toLowerCase().replace(/^@/, '');
  if (!domain) throw new Error('--find-by-domain requires an email domain, e.g. --find-by-domain=opentext.com');
  const matches = [];
  let cursor = '';
  do {
    const r = await call('users.list', { limit: '200', cursor });
    for (const u of r.members || []) {
      if (u.deleted || u.is_bot || u.id === 'USLACKBOT') continue;
      const email = ((u.profile && u.profile.email) || '').toLowerCase();
      if (email.endsWith(`@${domain}`)) {
        const name = u.real_name || (u.profile && u.profile.real_name) || u.name || '';
        matches.push({ id: u.id, name, email, title: (u.profile && u.profile.title) || '' });
      }
    }
    cursor = (r.response_metadata && r.response_metadata.next_cursor) || '';
  } while (cursor);
  if (args.json) { console.log(JSON.stringify(matches, null, 2)); return; }
  if (!matches.length) { console.log(`No member with an @${domain} email.`); return; }
  for (const m of matches) console.log(`${m.name} (${m.id}) <${m.email}>${m.title ? ' - ' + m.title : ''}`);
}

(async () => {
  requireAuth();
  if (args.check) return await check();
  if (args['list-unread']) return await listUnread();
  if (args.show) return await show();
  if (args['save-files']) return await saveFiles();
  if (args.history) return await history();
  if (args['sent-since']) return await sentSince();
  if ('search' in args) return await search();
  if (args.react) return await react();
  if (args.unreact) return await unreact();
  if (args.mark) return await mark();
  if (args['read-cursor']) return await readCursorCmd();
  if (args['send-draft']) return await sendDraft();
  if (args.send) return await send();
  if (args['list-drafts']) return await listDrafts();
  if (args['create-draft']) return await createDraft();
  if (args['delete-draft']) return await deleteDraft();
  if (args['find-dm']) return await findDm();
  if (args['open-dm']) return await openDm();
  if ('find-channel' in args) return await findChannel();
  if (args['find-by-domain']) return await findByDomain();
  if (args['resolve-name']) return await resolveName();
  throw new Error('Specify --check, --list-unread, --show, --history, --sent-since, --search, --react, --unreact, --mark, --read-cursor, --send, --send-draft, --list-drafts, --create-draft, --delete-draft, --find-dm, --open-dm, --find-channel, --find-by-domain, or --resolve-name');
})().catch(e => { console.error('Error:', e.message); process.exit(1); });
