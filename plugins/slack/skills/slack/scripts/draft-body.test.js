const { test } = require('node:test');
const assert = require('node:assert');
const { richTextBlocks, rawTokensIn, draftText, draftPostParams, findStagedDraft } = require('./draft-body');

const section = (text) => richTextBlocks(text)[0].elements[0].elements;

test('a public channel mention becomes a channel element', () => {
  assert.deepStrictEqual(section('in <#C0123ABCD>'), [
    { type: 'text', text: 'in ' }, { type: 'channel', channel_id: 'C0123ABCD' },
  ]);
});

test('a private channel mention becomes a channel element', () => {
  assert.deepStrictEqual(section('in the <#G0134RBUXHP> channel'), [
    { type: 'text', text: 'in the ' }, { type: 'channel', channel_id: 'G0134RBUXHP' }, { type: 'text', text: ' channel' },
  ]);
});

test('a parsed body has no raw tokens', () => {
  assert.deepStrictEqual(rawTokensIn(richTextBlocks('hi <@U0123ABCD> see <#G0134RBUXHP>')), []);
});

test('literal tokens left in text are reported', () => {
  const blocks = [{ type: 'rich_text', elements: [{ type: 'rich_text_section', elements: [
    { type: 'text', text: 'in the <#G0134RBUXHP> channel' }, { type: 'text', text: ' and U0123ABCDE' },
  ] }] }];
  assert.deepStrictEqual(rawTokensIn(blocks), ['<#G0134RBUXHP>', 'U0123ABCDE']);
});

test('ordinary words are not reported', () => {
  assert.deepStrictEqual(rawTokensIn(richTextBlocks('HELLO WORLD, see CONFERENCES soon')), []);
});

const draft = (over = {}) => ({
  id: 'Dr1', blocks: richTextBlocks('Thanks <@U0123ABCD>, see <https://x.test|the doc>'),
  destinations: [{ channel_id: 'C1' }], ...over,
});

test('a draft posts its saved blocks to its own conversation', () => {
  const p = draftPostParams(draft());
  assert.strictEqual(p.channel, 'C1');
  assert.deepStrictEqual(JSON.parse(p.blocks), draft().blocks);
  assert.strictEqual(p.text, 'Thanks <@U0123ABCD>, see the doc');
  assert.ok(!('thread_ts' in p) && !('reply_broadcast' in p));
});

test('a thread draft posts in its thread, broadcast when it was staged that way', () => {
  const p = draftPostParams(draft({ destinations: [{ channel_id: 'C1', thread_ts: '1.5', broadcast: true }] }));
  assert.strictEqual(p.thread_ts, '1.5');
  assert.strictEqual(p.reply_broadcast, 'true');
});

test('a draft with files, no destination, or no text is refused', () => {
  assert.throws(() => draftPostParams(draft({ file_ids: ['F1'] })), /carries files/);
  assert.throws(() => draftPostParams(draft({ destinations: [] })), /no destination/);
  assert.throws(() => draftPostParams(draft({ blocks: richTextBlocks('   ') })), /empty/);
  assert.throws(() => draftPostParams(draft({ date_scheduled: 1797000000 })), /scheduled/);
  assert.throws(() => draftPostParams(draft({ destinations: [{ channel_id: 'C1' }, { channel_id: 'C2' }] })), /more than one/);
});

test('a scheduled message is never named as the current draft', () => {
  assert.deepStrictEqual(findStagedDraft([draft({ id: 'Dr4', date_scheduled: 1797000000 })], 'Dr1', 'C1', ''), { status: 'gone' });
});

test('a staged draft is found only in the conversation it was staged for', () => {
  const top = draft();
  const reply = draft({ id: 'Dr2', destinations: [{ channel_id: 'C1', thread_ts: '1.5' }] });
  assert.strictEqual(findStagedDraft([top, reply], 'Dr1', 'C1', '').draft, top);
  assert.strictEqual(findStagedDraft([top, reply], 'Dr2', 'C1', '1.5').draft, reply);
  assert.throws(() => findStagedDraft([top], 'Dr1', 'C9', ''), /not addressed to C9/);
  assert.throws(() => findStagedDraft([top], 'Dr1', 'C1', '1.5'), /not addressed/);
});

test('a missing draft is stale when the conversation holds another, else gone', () => {
  const restaged = draft({ id: 'Dr3' });
  assert.deepStrictEqual(findStagedDraft([restaged], 'Dr1', 'C1', ''), { status: 'stale', current: 'Dr3' });
  assert.deepStrictEqual(findStagedDraft([restaged], 'Dr1', 'C2', ''), { status: 'gone' });
});

test('an @here draft keeps its broadcast in the posted text', () => {
  assert.strictEqual(draftPostParams(draft({ blocks: richTextBlocks('<!here> deploy is done') })).text, '<!here> deploy is done');
  assert.strictEqual(draftPostParams(draft({ blocks: richTextBlocks('<!channel>') })).text, '<!channel>');
});

test('draftText reads a link as its anchor text', () => {
  assert.strictEqual(draftText(richTextBlocks('<https://x.test|here>')), 'here');
});
