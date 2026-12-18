// Test for the recipient filter behind --reply --exclude in mail.js - no network calls.
// Run: node --test mail.exclude.test.js
const { test } = require('node:test');
const assert = require('node:assert');
process.argv.push('--reply', '--message-id=orig', '--body-file=unused.md', '--exclude');
const { withoutAddresses, reply } = require('./mail');

const who = (address) => ({ emailAddress: { address, name: address } });
const recipients = [who('Other@Example.com'), who('self-forward@example.org'), who('keep@example.com')];
const addresses = (list) => list.map(r => r.emailAddress.address);

test('--exclude drops the named addresses, matching the bare address case-insensitively', () => {
  assert.deepStrictEqual(addresses(withoutAddresses(recipients, 'other@example.com, self-forward@example.org')),
    ['keep@example.com']);
});

test('an empty --exclude keeps every recipient', () => {
  assert.deepStrictEqual(addresses(withoutAddresses(recipients, '')), addresses(recipients));
});

test('a valueless --exclude fails before any draft is made', async () => {
  const client = { api: () => { throw new Error('no Graph call expected'); } };
  await assert.rejects(reply(client), /--exclude needs/);
});

test('--reply replies to all, and --sender-only makes it a plain reply', async (t) => {
  const fs = require('node:fs');
  const { args } = require('./mail');
  t.mock.method(fs, 'readFileSync', () => 'Hi');
  const calls = [];
  let from = 'them@example.com';
  const client = { api: (url) => ({
    select: () => ({ get: async () => (url === '/me' ? { mail: 'Me@example.com' } : { from: who(from) }) }),
    post: async () => { calls.push(url); return { id: 'draft' }; },
    patch: async () => {},
  }) };
  delete args.exclude;
  await reply(client);
  args['sender-only'] = true;
  await reply(client);
  assert.deepStrictEqual(calls, ['/me/messages/orig/createReplyAll', '/me/messages/orig/createReply']);
  from = 'me@example.com';
  await assert.rejects(reply(client), /your own/);
  args.exclude = 'other@example.com';
  await assert.rejects(reply(client), /pass one/);
  assert.strictEqual(calls.length, 2);
});
