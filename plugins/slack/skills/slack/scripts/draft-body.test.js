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

const parts = text => richTextBlocks(text)[0].elements;
const said = e => [e.type.replace('rich_text_', ''), e.elements.map(x => x.text ?? x.type).join('')];

test('a run of > lines is one quote, laid out as the composer saves it', () => {
  assert.deepStrictEqual(parts('intro:\n\n> one\n>\n>two\n\nafter -> 2 > 1').map(said), [
    ['section', 'intro:\n\n'], ['quote', 'one\n\ntwo'], ['section', '\nafter -> 2 > 1'],
  ]);
});

test('links, mentions, emoji, and styles work inside a quote', () => {
  assert.deepStrictEqual(parts('> *hi* <@U0123ABCD> :tada: <https://x.test|doc>')[0].elements, [
    { type: 'text', text: 'hi', style: { bold: true } }, { type: 'text', text: ' ' }, { type: 'user', user_id: 'U0123ABCD' },
    { type: 'text', text: ' ' }, { type: 'emoji', name: 'tada' }, { type: 'text', text: ' ' },
    { type: 'link', url: 'https://x.test', text: 'doc' },
  ]);
});

test('>>> quotes everything after it', () => {
  assert.deepStrictEqual(parts('a\n>>> b\nc\n\nd').map(said), [['section', 'a\n'], ['quote', 'b\nc\n\nd']]);
});

test('a fence is a code block with its text as written', () => {
  const blocks = richTextBlocks('run:\n```\n> *x* <!channel> <@U0123ABCD>\n```\ndone');
  assert.deepStrictEqual(blocks[0].elements.map(said), [
    ['section', 'run:\n'], ['preformatted', '> *x* <!channel> <@U0123ABCD>'], ['section', 'done'],
  ]);
  assert.deepStrictEqual(rawTokensIn(blocks), []);
});

test('a mention inside inline code stays code text', () => {
  const blocks = richTextBlocks('never type `<!channel>` or `C0123ABCDE`');
  assert.deepStrictEqual(blocks[0].elements[0].elements.map(e => [e.text, !!e.style]), [
    ['never type ', false], ['<!channel>', true], [' or ', false], ['C0123ABCDE', true],
  ]);
  assert.deepStrictEqual(rawTokensIn(blocks), []);
});

test('quotes and code read back as the body was written', () => {
  const body = 'intro `x`:\n> one\n> two\n\n```\ncode\n```\nafter';
  assert.strictEqual(draftText(richTextBlocks(body)), body);
  assert.strictEqual(draftPostParams(draft({ blocks: richTextBlocks(body) })).text, body);
});

test('a composer quote with a trailing newline reads back on its own lines', () => {
  const t = text => ({ type: 'text', text });
  const blocks = [{ type: 'rich_text', elements: [
    { type: 'rich_text_quote', elements: [t('q\n')] }, { type: 'rich_text_section', elements: [t('after')] },
  ] }];
  assert.strictEqual(draftText(blocks), '> q\nafter');
});
