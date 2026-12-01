// Test for --sent-since in mail.js, against a fake Graph client - no network calls.
// Run: node --test mail.sent.test.js
const { test } = require('node:test');
const assert = require('node:assert');

process.argv.push('--sent-since=2026-01-01', '--json');
const { sentSince } = require('./mail');

test('an HTML body lists as text with its inline image marked, a text body as it is', async (t) => {
  const page = { value: [
    { id: 'a', body: { contentType: 'html', content: '<p>Hi</p><p><img src="cid:abc" alt="The lake"></p>' } },
    { id: 'b', body: { contentType: 'text', content: 'See <https://x.test>' } },
  ] };
  const request = {
    filter() { return this; }, orderby() { return this; }, select() { return this; }, top() { return this; },
    get: async () => page,
  };
  const log = t.mock.method(console, 'log', () => {});
  await sentSince({ api: () => request });
  assert.deepStrictEqual(JSON.parse(log.mock.calls[0].arguments[0]).map(m => m.text),
    ['Hi\n\n[image: The lake]', 'See <https://x.test>']);
});
