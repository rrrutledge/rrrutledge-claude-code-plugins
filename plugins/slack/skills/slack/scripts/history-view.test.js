const { test } = require('node:test');
const assert = require('node:assert');
const { withThreads, reactionsOf, reactionLine } = require('./history-view');

test('puts every page of a thread under its parent, a broadcast reply once', async () => {
  const pages = {
    '': { messages: [{ ts: '1', reply_count: 2 }, { ts: '2' }], response_metadata: { next_cursor: 'next' } },
    next: { messages: [{ ts: '4' }] },
  };
  const call = async (method, params) => pages[params.cursor || ''];
  const out = await withThreads(call, 'C1', [{ ts: '1', reply_count: 2 }, { ts: '3' }, { ts: '4' }]);
  assert.deepStrictEqual(out.map(m => m.ts), ['1', '2', '4', '3']);
});

test('waits out a rate limit and keeps the thread', async () => {
  let calls = 0;
  const call = async () => {
    if (!calls++) throw new Error('conversations.replies failed: ratelimited');
    return { messages: [{ ts: '1' }, { ts: '2' }] };
  };
  const out = await withThreads(call, 'C1', [{ ts: '1', reply_count: 1 }], [0]);
  assert.deepStrictEqual(out.map(m => m.ts), ['1', '2']);
});

test('marks the reactions that are yours', () => {
  const reactions = reactionsOf({ reactions: [{ name: 'eyes', users: ['U1'] }, { name: 'tada', users: ['U2'] }] }, 'U1');
  assert.strictEqual(reactionLine(reactions), '[Reactions: :eyes: (you), :tada:]');
});
