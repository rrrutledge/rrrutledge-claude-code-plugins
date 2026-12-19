// Tests for who a reply goes to in mail.js - no network calls.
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

test('a reply goes to everyone, and --sender-only to the sender, or the To of an own message', async (t) => {
  const fs = require('node:fs');
  const { args } = require('./mail');
  t.mock.method(fs, 'readFileSync', () => 'Hi');
  const calls = [];
  const patches = [];
  let from = 'them@example.com';
  const client = { api: (url) => ({
    select: () => ({ get: async () => (url === '/me' ? { mail: 'Me@example.com' } : { from: who(from), toRecipients: [who('to@example.com')] }) }),
    post: async () => { calls.push(url); return { id: 'draft' }; },
    patch: async (p) => { patches.push(p); return { toRecipients: [who('them@example.com')], ccRecipients: [who('cc@example.com')] }; },
  }) };
  const printed = [];
  t.mock.method(console, 'log', (line) => printed.push(line));
  delete args.exclude;
  await reply(client);
  assert.ok(printed.includes('to: them@example.com') && printed.includes('cc: cc@example.com'));
  args['reply-all'] = true;
  await reply(client);
  args['sender-only'] = true;
  await assert.rejects(reply(client), /drop --reply-all and --exclude/);
  delete args['reply-all'];
  await reply(client);
  from = 'me@example.com';
  await reply(client);
  assert.deepStrictEqual(calls.map(u => u.split('/').pop()), ['createReplyAll', 'createReplyAll', 'createReply', 'createReply']);
  assert.strictEqual(patches[2].toRecipients, undefined);
  assert.deepStrictEqual(addresses(patches[3].toRecipients), ['to@example.com']);
  assert.deepStrictEqual(patches[3].ccRecipients, []);
  args.exclude = 'other@example.com';
  await assert.rejects(reply(client), /drop --reply-all and --exclude/);
});
