// Tests for who create-reply-all and create-reply go to - the API is faked, so no network or browser.
// Run: node --test outlook-mail.reply.test.js
const { test } = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');

const who = (address) => ({ EmailAddress: { Address: address } });
const noAddress = { EmailAddress: { Name: 'A group' } };
let calls;
const answer = (body) => ({ status: 200, body: JSON.stringify(body) });
require('./outlook-core').apiCall = async (method, url, body) => {
  calls.push({ method, url, body });
  if (method === 'PATCH') return answer({ ToRecipients: body.ToRecipients || [who('them@example.com')], CcRecipients: [who('cc@example.com')] });
  return answer({ Id: 'draft', Body: { Content: 'quoted' }, ToRecipients: [who('them@example.com'), who('b@example.com')], CcRecipients: [who('C@example.com'), noAddress] });
};
const { cmdCreateReply } = require('./outlook-mail');

async function run(t, options) {
  calls = [];
  t.mock.method(fs, 'readFileSync', () => '{"comment": "Hi"}');
  let out = '';
  const write = t.mock.method(process.stdout, 'write', (s) => { out += s; return true; });
  await cmdCreateReply('orig', 'unused.json', options);
  write.mock.restore();
  return { posted: calls.find(c => c.method === 'POST').url, patch: calls.find(c => c.method === 'PATCH').body, out: JSON.parse(out) };
}

test('create-reply-all goes to everyone, create-reply to the sender, and the draft\'s recipients are reported', async (t) => {
  const all = await run(t, { all: true });
  assert.strictEqual(all.posted, '/me/messages/orig/createreplyall');
  assert.strictEqual(all.patch.ToRecipients, undefined);
  assert.deepStrictEqual([all.out.to, all.out.cc], [['them@example.com'], ['cc@example.com']]);
  assert.strictEqual((await run(t, { all: false })).posted, '/me/messages/orig/createreply');
});

test('--exclude leaves the named people off a reply-all', async (t) => {
  const { patch } = await run(t, { all: true, exclude: 'B@example.com, c@example.com' });
  assert.deepStrictEqual([patch.ToRecipients, patch.CcRecipients], [[who('them@example.com')], [noAddress]]);
  await assert.rejects(cmdCreateReply('orig', 'unused.json', { all: true, exclude: '' }), /--exclude needs/);
  await assert.rejects(cmdCreateReply('orig', 'unused.json', { all: false, exclude: 'b@example.com' }), /narrows a create-reply-all/);
});
