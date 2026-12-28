// Build the rich_text blocks of a Slack draft from a mrkdwn body, and check the result for leftovers.
// Run the tests: node --test draft-body.test.js
const { styledTextElements } = require('./rich-text-style');

// A public channel id starts with C, a private channel or group with G.
const MENTION_RE = /<(https?:[^|>]+)(?:\|([^>]+))?>|<@([UW][A-Z0-9]+)(?:\|[^>]*)?>|<#([CG][A-Z0-9]+)(?:\|[^>]*)?>|<!(here|channel)>|(```[\s\S]*?```|`[^`\n]+`)/g;

// The block-level mrkdwn: `>>>` quotes everything after it, a run of `>` lines is one quote, and a
// ``` fence is a code block. Whichever starts first wins, so a `>` line inside a fence stays literal,
// as does a fence on a quoted line.
const BLOCK_RE = /^>>>[ \t]?([\s\S]*)|((?:^>(?!>>).*(?:\n|$))+)|```\n?([\s\S]*?)\n?```\n?/gm;

// Split each mrkdwn token into its own element so it survives as a link, user chip, channel chip, or
// @here/@channel broadcast instead of literal `<...>` text. A token written inside code stays text.
function inlineElements(text) {
  const elements = [];
  let last = 0;
  for (const m of text.matchAll(MENTION_RE)) {
    if (m[6]) continue; // code: it stays in the text around it
    if (m.index > last) elements.push(...styledTextElements(text.slice(last, m.index)));
    if (m[3]) elements.push({ type: 'user', user_id: m[3] });
    else if (m[4]) elements.push({ type: 'channel', channel_id: m[4] });
    else if (m[5]) elements.push({ type: 'broadcast', range: m[5] });
    else elements.push(m[2] ? { type: 'link', url: m[1], text: m[2] } : { type: 'link', url: m[1] });
    last = m.index + m[0].length;
  }
  if (last < text.length) elements.push(...styledTextElements(text.slice(last)));
  return elements;
}

// A draft's body is rich_text blocks, not mrkdwn: prose becomes sections, with its *bold*, _italic_,
// ~strike~, and `code` spans as styled text, and quotes and code blocks become elements of their own.
// A code block's text stays as written. A quote or code block leaves off its own trailing line break,
// which is the layout Slack's composer saves.
function richTextBlocks(text) {
  const out = [];
  const add = (type, body, elements = inlineElements(body)) => {
    if (elements.length) out.push({ type, elements });
  };
  let last = 0;
  for (const m of text.matchAll(BLOCK_RE)) {
    add('rich_text_section', text.slice(last, m.index));
    if (m[1] !== undefined) add('rich_text_quote', m[1]);
    else if (m[2] !== undefined) add('rich_text_quote', m[2].replace(/^>[ \t]?/gm, '').replace(/\n$/, ''));
    else if (m[3]) add('rich_text_preformatted', m[3], [{ type: 'text', text: m[3] }]);
    last = m.index + m[0].length;
  }
  add('rich_text_section', text.slice(last));
  return [{ type: 'rich_text', elements: out }];
}

// Raw mention tokens or bare Slack ids left in the text elements of saved blocks: a staged draft that
// still shows `<#G0134RBUXHP>` or `U012ABCDE` is broken, not saved. Code holds them on purpose.
const RAW_RE = /<[#@!][^>]*>|\b[CGUW](?=[A-Z]*\d)[A-Z0-9]{8,}\b/g;
function rawTokensIn(blocks) {
  const found = [];
  const walk = (els) => {
    for (const e of els || []) {
      if (e.type === 'text' && !(e.style && e.style.code)) found.push(...(e.text || '').match(RAW_RE) || []);
      else if (e.elements && e.type !== 'rich_text_preformatted') walk(e.elements);
    }
  };
  for (const b of blocks || []) walk(b.elements);
  return found;
}

// The plain text of a draft's rich_text blocks: the listing's text, and the notification text of a
// posted draft. Quotes and code keep their mrkdwn markers, and each starts and ends its own line.
function draftText(blocks) {
  const join = els => (els || []).reduce((out, e) => {
    const s = read(e);
    const isBlock = /^rich_text_(section|quote|preformatted|list)$/.test(e.type);
    return out + (isBlock && out && s && !out.endsWith('\n') ? '\n' : '') + s;
  }, '');
  const read = (e) => {
    if (e.type === 'text') return e.style && e.style.code ? `\`${e.text}\`` : e.text || '';
    if (e.type === 'link') return e.text || e.url || '';
    if (e.type === 'user') return `<@${e.user_id}>`;
    if (e.type === 'channel') return `<#${e.channel_id}>`;
    if (e.type === 'emoji') return `:${e.name}:`;
    if (e.type === 'broadcast') return `<!${e.range}>`;
    if (e.type === 'usergroup') return `<!subteam^${e.usergroup_id}>`;
    if (e.type === 'date') return e.fallback || '';
    const inner = join(e.elements);
    if (e.type === 'rich_text_quote') return inner.replace(/\n+$/, '').replace(/^/gm, '> ');
    if (e.type === 'rich_text_preformatted') return `\`\`\`\n${inner.replace(/\n+$/, '')}\n\`\`\``;
    return inner;
  };
  return join((blocks || []).flatMap(b => b.elements || []));
}

// Slack lists a scheduled message among the drafts, with the time it is due in date_scheduled.
const scheduled = d => Number(d.date_scheduled) > 0;

// The chat.postMessage params that post a staged draft as it is saved: its blocks, its plain text as
// the notification text, and its own conversation, thread, and broadcast setting. Throws for a draft
// that can't be posted: one carrying files (a posted message can't reuse a draft's uploads), one with
// no destination, or an empty one.
function draftPostParams(draft) {
  if ((draft.file_ids || []).length) {
    throw new Error(`--send-draft: draft ${draft.id} carries files, which a posted message can't reuse; Russell sends it from Slack`);
  }
  if (scheduled(draft)) throw new Error(`--send-draft: draft ${draft.id} is a scheduled message; it goes out at its own time`);
  if ((draft.destinations || []).length > 1) throw new Error(`--send-draft: draft ${draft.id} has more than one destination`);
  const dest = (draft.destinations || [])[0];
  if (!dest || !dest.channel_id) throw new Error(`--send-draft: draft ${draft.id} has no destination`);
  const text = draftText(draft.blocks).trim();
  if (!text) throw new Error(`--send-draft: draft ${draft.id} is empty`);
  const params = { channel: dest.channel_id, text, blocks: JSON.stringify(draft.blocks) };
  if (dest.thread_ts) params.thread_ts = dest.thread_ts;
  if (dest.broadcast) params.reply_broadcast = 'true';
  return params;
}

// Find draft `id` among the active drafts, staged for `channel` (and `threadTs`, '' for top level).
// Returns { draft } when it is there; { status: 'stale', current } when it isn't but that conversation
// holds another draft; { status: 'gone' } when the conversation holds none. Throws when the id is
// addressed to another conversation.
function findStagedDraft(drafts, id, channel, threadTs) {
  const at = d => (d.destinations || []).some(x => x.channel_id === channel && (x.thread_ts || '') === threadTs);
  const draft = drafts.find(d => d.id === id);
  if (draft && !at(draft)) {
    throw new Error(`--send-draft: draft ${id} is not addressed to ${channel}${threadTs ? ` thread ${threadTs}` : ''}`);
  }
  if (draft) return { draft };
  const other = drafts.find(d => at(d) && !scheduled(d));
  return other ? { status: 'stale', current: other.id } : { status: 'gone' };
}

module.exports = { richTextBlocks, rawTokensIn, draftText, draftPostParams, findStagedDraft };
