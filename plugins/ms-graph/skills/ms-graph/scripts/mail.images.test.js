// Tests for the images a message shows in mail.js's --show and --get-attachments, against a fake Graph
// client - no network calls. Run: node --test mail.images.test.js
const { test } = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const os = require('os');
const path = require('path');

const { show, getAttachments, args } = require('./mail');

const bytes = Buffer.alloc(20 * 1024, 1);
const file = (name, size) => ({ '@odata.type': '#microsoft.graph.fileAttachment', name, contentType: 'image/png',
  isInline: true, size, contentBytes: bytes.toString('base64') });
const attachments = [file('image0.png', bytes.length), file('icon.png', 500)];
const message = { subject: 's', body: { content: '<p>Yes.</p><img src="cid:abc" alt="image0.png">' }, hasAttachments: false };
const client = { api: (url) => ({
  select() { return this; },
  get: async () => url.endsWith('/attachments') ? { value: attachments } : message,
}) };

async function run(fn, flags) {
  Object.assign(args, flags);
  const out = [];
  const log = console.log;
  console.log = (line) => out.push(line);
  try { await fn(client); } finally { console.log = log; }
  return out.join('\n');
}

test('--show names an inline image on a message Graph flags as having no attachments', async () => {
  const out = await run(show, { show: 'm1' });
  assert.match(out, /^Inline images: image0\.png \(image\/png, 20 KB\)$/m);
  assert.match(out, /\[image: image0\.png\]/);
  assert.doesNotMatch(out, /icon\.png/);
});

test('--get-attachments --content-only saves the shown image and leaves the icon', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'mail-images-'));
  await run(getAttachments, { 'get-attachments': 'm1', 'content-only': true, 'out-dir': dir });
  assert.deepStrictEqual(fs.readdirSync(dir), ['image0.png']);
});
