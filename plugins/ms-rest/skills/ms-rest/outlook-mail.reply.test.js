// Tests for who create-reply goes to - the API is faked, so no network or browser.
// Run: node --test outlook-mail.reply.test.js
const { test } = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');

const who = (address) => ({ EmailAddress: { Address: address } });
const noAddress = { EmailAddress: { Name: 'A group' } };
let from;
let calls;
const answer = (body) => ({ status: 200, body: JSON.stringify(body) });
require('./outlook-core').apiCall = async (method, url, body) => {
  calls.push({ method, url, body });
  if (url.startsWith('/me?')) return answer({ EmailAddress: 'Me@example.com' });
  if (url.includes('ToRecipients')) return answer({ From: who(from), ToRecipients: [who('to@example.com')] });
  if (method === 'PATCH') return answer({ ToRecipients: body.ToRecipients || [who(from)], CcRecipients: [who('cc@example.com')] });
  return answer({ Id: 'draft', Body: { Content: 'quoted' }, ToRecipients: [who(from), who('b@example.com')], CcRecipients: [who('C@example.com'), noAddress] });
};
const { cmdCreateReply } = require('./outlook-mail');

async function run(t, sender, options) {
  from = sender;
  calls = [];
  t.mock.method(fs, 'readFileSync', () => '{"comment": "Hi"}');
  let out = '';
  const write = t.mock.method(process.stdout, 'write', (s) => { out += s; return true; });
  await cmdCreateReply('orig', 'unused.json', options);
  write.mock.restore();
  return { posted: calls.find(c => c.method === 'POST').url, patch: calls.find(c => c.method === 'PATCH').body, out: JSON.parse(out) };
}

test('create-reply goes to everyone and reports the recipients', async (t) => {
  const { posted, patch, out } = await run(t, 'them@example.com', {});
  assert.strictEqual(posted, '/me/messages/orig/createreplyall');
  assert.strictEqual(patch.ToRecipients, undefined);
  assert.deepStrictEqual([out.to, out.cc], [['them@example.com'], ['cc@example.com']]);
});

test('--sender-only goes to the sender, or the To of an own message', async (t) => {
  const theirs = await run(t, 'them@example.com', { senderOnly: true });
  assert.strictEqual(theirs.posted, '/me/messages/orig/createreply');
  assert.strictEqual(theirs.patch.ToRecipients, undefined);
  const own = await run(t, 'me@example.com', { senderOnly: true });
  assert.deepStrictEqual(own.patch.ToRecipients, [who('to@example.com')]);
  assert.deepStrictEqual(own.patch.CcRecipients, []);
});

test('--exclude leaves the named people off a reply-all', async (t) => {
  const { posted, patch } = await run(t, 'them@example.com', { exclude: 'B@example.com, c@example.com' });
  assert.strictEqual(posted, '/me/messages/orig/createreplyall');
  assert.deepStrictEqual([patch.ToRecipients, patch.CcRecipients], [[who('them@example.com')], [noAddress]]);
  await assert.rejects(cmdCreateReply('orig', 'unused.json', { exclude: '' }), /--exclude needs/);
  await assert.rejects(cmdCreateReply('orig', 'unused.json', { exclude: 'b@example.com', senderOnly: true }), /drop --exclude/);
});
