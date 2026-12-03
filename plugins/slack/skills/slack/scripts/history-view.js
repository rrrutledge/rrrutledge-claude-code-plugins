// What --history shows beyond each message's text: its reactions, and with --with-threads the
// replies under it.
// Run the tests: node --test history-view.test.js

// Every message of one thread, oldest first. conversations.replies pages from the oldest, so a single
// call would drop a long thread's newest replies.
// A busy channel asks for many threads back to back, so a rate-limited call waits and tries again.
const RETRY_DELAYS_MS = [2000, 10000, 30000];

async function patiently(call, params, delays) {
  for (let attempt = 0; ; attempt++) {
    try {
      return await call('conversations.replies', params);
    } catch (e) {
      if (!/ratelimited/.test(e.message) || attempt >= delays.length) throw e;
      await new Promise(resolve => setTimeout(resolve, delays[attempt]));
    }
  }
}

async function allReplies(call, channel, ts, delays) {
  const out = [];
  let cursor = '';
  do {
    const r = await patiently(call, { channel, ts, limit: '200', ...(cursor ? { cursor } : {}) }, delays);
    out.push(...r.messages || []);
    cursor = (r.response_metadata && r.response_metadata.next_cursor) || '';
  } while (cursor);
  return out;
}

// A timeline (oldest first) with each message's replies right after it. A reply also posted to the
// channel appears once, under its thread.
async function withThreads(call, channel, messages, delays = RETRY_DELAYS_MS) {
  const out = [];
  const seen = new Set();
  for (const m of messages) {
    const thread = m.reply_count ? await allReplies(call, channel, m.ts, delays) : [m];
    for (const t of thread) {
      if (!seen.has(t.ts)) out.push(t);
      seen.add(t.ts);
    }
  }
  return out;
}

// `[{name, mine}]` for one message's reactions.
function reactionsOf(message, me) {
  return (message.reactions || []).map(r => ({ name: r.name, mine: !!me && (r.users || []).includes(me) }));
}

function reactionLine(reactions) {
  return `[Reactions: ${reactions.map(r => `:${r.name}:${r.mine ? ' (you)' : ''}`).join(', ')}]`;
}

module.exports = { withThreads, reactionsOf, reactionLine };
