// Test for --sent-since in mail.js, against a fake Graph client - no network calls.
// Run: node --test mail.sent.test.js
const { test } = require('node:test');
const assert = require('node:assert');

process.argv.push('--sent-since=2026-01-01', '--json');
const { sentSince } = require('./mail');

test('the listing marks each inline image in the text and keeps other bracketed words', async (t) => {
  const listing = { value: [
    { id: 'a', body: { content: 'Hi [soon]\n[The lake]\n[cid:logo1]' } },
    { id: 'b', body: { content: 'No pictures' } },
  ] };
  const html = '<p>Hi [soon]</p><img src="cid:abc" alt="The lake"><img src="cid:logo1">';
  const fetched = [];
  const client = { api: (url) => ({
    header() { return this; }, filter() { return this; }, orderby() { return this; }, select() { return this; },
    top() { return this; },
    get: async () => {
      if (!url.startsWith('/me/messages/')) return listing;
      fetched.push(url);
      return { body: { content: html } };
    },
  }) };
  const log = t.mock.method(console, 'log', () => {});
  await sentSince(client);
  assert.deepStrictEqual(JSON.parse(log.mock.calls[0].arguments[0]).map(m => m.text),
    ['Hi [soon]\n[image: The lake]\n[image: logo1]', 'No pictures']);
  assert.deepStrictEqual(fetched, ['/me/messages/a']);
});
