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
