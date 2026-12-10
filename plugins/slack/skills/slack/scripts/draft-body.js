// Build the rich_text blocks of a Slack draft from a mrkdwn body, and check the result for leftovers.
// Run the tests: node --test draft-body.test.js
const { styledTextElements } = require('./rich-text-style');

// A public channel id starts with C, a private channel or group with G.
const MENTION_RE = /<(https?:[^|>]+)(?:\|([^>]+))?>|<@([UW][A-Z0-9]+)(?:\|[^>]*)?>|<#([CG][A-Z0-9]+)(?:\|[^>]*)?>|<!(here|channel)>/g;

// A draft's body is rich_text blocks, not mrkdwn: split each mrkdwn token into its own element so it
// survives as a link, user chip, channel chip, or @here/@channel broadcast instead of literal `<...>`
// text. The plain text between tokens carries its *bold*, _italic_, and ~strike~ spans as styled text.
function richTextBlocks(text) {
  const elements = [];
  let last = 0;
  for (const m of text.matchAll(MENTION_RE)) {
    if (m.index > last) elements.push(...styledTextElements(text.slice(last, m.index)));
    if (m[3]) elements.push({ type: 'user', user_id: m[3] });
    else if (m[4]) elements.push({ type: 'channel', channel_id: m[4] });
    else if (m[5]) elements.push({ type: 'broadcast', range: m[5] });
    else elements.push(m[2] ? { type: 'link', url: m[1], text: m[2] } : { type: 'link', url: m[1] });
    last = m.index + m[0].length;
  }
  if (last < text.length) elements.push(...styledTextElements(text.slice(last)));
  return [{ type: 'rich_text', elements: [{ type: 'rich_text_section', elements }] }];
}

// Raw mention tokens or bare Slack ids left in the text elements of saved blocks: a staged draft that
// still shows `<#G0134RBUXHP>` or `U012ABCDE` is broken, not saved.
const RAW_RE = /<[#@!][^>]*>|\b[CGUW](?=[A-Z]*\d)[A-Z0-9]{8,}\b/g;
function rawTokensIn(blocks) {
  const found = [];
  const walk = (els) => {
    for (const e of els || []) {
      if (e.type === 'text') found.push(...(e.text || '').match(RAW_RE) || []);
      else if (e.elements) walk(e.elements);
    }
  };
  for (const b of blocks || []) walk(b.elements);
  return found;
}

// The plain text of a draft's rich_text blocks: the listing's text, and the notification text of a
// posted draft.
function draftText(blocks) {
  const out = [];
  const walk = (els) => {
    for (const e of els || []) {
      if (e.type === 'text') out.push(e.text || '');
      else if (e.type === 'link') out.push(e.text || e.url || '');
      else if (e.type === 'user') out.push(`<@${e.user_id}>`);
      else if (e.type === 'channel') out.push(`<#${e.channel_id}>`);
      else if (e.type === 'emoji') out.push(`:${e.name}:`);
      else if (e.type === 'broadcast') out.push(`<!${e.range}>`);
      else if (e.type === 'usergroup') out.push(`<!subteam^${e.usergroup_id}>`);
      else if (e.type === 'date') out.push(e.fallback || '');
      else if (e.elements) walk(e.elements);
    }
  };
  for (const b of blocks || []) walk(b.elements);
  return out.join('');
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
