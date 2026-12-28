const { test } = require('node:test');
const assert = require('node:assert');
const { excludeAddresses, replyRecipients } = require('./recipients');

test('removes a bare address case-insensitively', () => {
  assert.strictEqual(excludeAddresses('a@x.com, Daniel@Y.com, c@z.com', 'daniel@y.com'), 'a@x.com, c@z.com');
});

test('matches the address inside a Name <addr> form', () => {
  assert.strictEqual(excludeAddresses('"Smith, Dan" <dan@y.com>, a@x.com', 'DAN@y.com'), 'a@x.com');
});

test('accepts an exclude entry written as Name <addr> and several entries', () => {
  assert.strictEqual(excludeAddresses('a@x.com, b@x.com, c@x.com', 'Bee <b@x.com>, a@x.com'), 'c@x.com');
});

test('empty exclude leaves the list unchanged', () => {
  assert.strictEqual(excludeAddresses('a@x.com, b@x.com', ''), 'a@x.com, b@x.com');
});

test('excluding everyone yields an empty string', () => {
  assert.strictEqual(excludeAddresses('a@x.com', 'a@x.com'), '');
});

const list = (...addresses) => ({ value: addresses.map(address => ({ address })), text: addresses.join(', ') });
const own = new Set(['me@x.com']);
const inbound = { from: list('them@x.com'), to: list('me@x.com', 'b@x.com'), cc: list('c@x.com') };
const sent = { from: list('me@x.com'), to: list('them@x.com'), cc: list('c@x.com') };

test('a reply keeps everyone on the message except the account itself', () => {
  assert.deepStrictEqual(replyRecipients(inbound, { own }), { to: 'them@x.com', cc: 'b@x.com, c@x.com' });
  assert.deepStrictEqual(replyRecipients(sent, { own }), { to: 'them@x.com', cc: 'c@x.com' });
});

test('senderOnly goes to the sender, or to the To of an own message', () => {
  assert.deepStrictEqual(replyRecipients(inbound, { own, senderOnly: true }), { to: 'them@x.com', cc: '' });
  assert.deepStrictEqual(replyRecipients(sent, { own, senderOnly: true }), { to: 'them@x.com', cc: '' });
});

test('exclude and bcc leave people off, and cc adds one', () => {
  assert.deepStrictEqual(replyRecipients(inbound, { own, exclude: 'b@x.com', bcc: 'c@x.com', cc: 'd@x.com' }),
    { to: 'them@x.com', cc: 'd@x.com' });
});

test('a reply follows Reply-To, and a reaction goes to the writer', () => {
  const relayed = { ...inbound, replyTo: list('writer@x.com') };
  assert.strictEqual(replyRecipients(relayed, { own }).to, 'writer@x.com');
  assert.deepStrictEqual(replyRecipients(relayed, { own, reaction: true }), { to: 'them@x.com', cc: 'b@x.com, c@x.com' });
});
