// What --history shows beyond each message's text: its reactions, and with --with-threads the
// replies under it.
// Run the tests: node --test history-view.test.js

// Every message of one thread, oldest first. conversations.replies pages from the oldest, so a single
// call would drop a long thread's newest replies.
async function allReplies(call, channel, ts) {
  const out = [];
  let cursor = '';
  do {
    const r = await call('conversations.replies', { channel, ts, limit: '200', ...(cursor ? { cursor } : {}) });
    out.push(...r.messages || []);
    cursor = (r.response_metadata && r.response_metadata.next_cursor) || '';
  } while (cursor);
  return out;
}

// A timeline (oldest first) with each message's replies right after it. A reply also posted to the
// channel appears once, under its thread.
async function withThreads(call, channel, messages) {
  const out = [];
  const seen = new Set();
  for (const m of messages) {
    const thread = m.reply_count ? await allReplies(call, channel, m.ts) : [m];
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
