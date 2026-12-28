// Run: node --test message-files.test.js
const { test } = require('node:test');
const assert = require('node:assert');
const { unsavable, savedName } = require('./message-files');

const hosted = (name, mimetype, size = 1000) =>
  ({ name, mimetype, size, mode: 'hosted', url_private_download: 'https://files.slack.com/x' });

test('a hosted file within the size limit can be saved', () => {
  assert.strictEqual(unsavable(hosted('shot.png', 'image/png')), '');
});

test('deleted, external, linkless, and oversized files are named with the reason', () => {
  assert.strictEqual(unsavable({ mode: 'tombstone' }), 'deleted');
  assert.strictEqual(unsavable({ ...hosted('doc', 'application/pdf'), is_external: true }), 'stored outside Slack');
  assert.strictEqual(unsavable({ name: 'a.png', mode: 'hosted' }), 'no download link');
  assert.match(unsavable(hosted('scan.pdf', 'application/pdf', 200 * 1024 * 1024)), /^larger than 25 MB$/);
});

test('repeated and unnamed files get distinct names, also against files already saved', () => {
  const taken = new Set(['image.png']);
  assert.deepStrictEqual(
    [hosted('image.png', 'image/png'), hosted('IMAGE.png', 'image/png'), hosted(undefined, 'image/jpeg')]
      .map((f, i) => savedName(f, i, taken)),
    ['image-2.png', 'IMAGE-3.png', 'file-3.jpg']);
});

test('a sender-supplied path or forbidden character never leaves the save folder', () => {
  const taken = new Set();
  assert.strictEqual(savedName(hosted('..\\..\\evil.png', 'image/png'), 0, taken), 'evil.png');
  assert.strictEqual(savedName(hosted('a:b?.pdf', 'application/pdf'), 1, taken), 'a_b_.pdf');
  assert.strictEqual(savedName(hosted('..', 'application/pdf'), 2, taken), 'file-3');
  assert.strictEqual(savedName(hosted('NUL', 'application/pdf'), 3, taken), 'NUL_');
  assert.strictEqual(savedName(hosted('com1.pdf', 'application/pdf'), 4, taken), 'com1_.pdf');
  assert.strictEqual(savedName(hosted('shot.png. ', 'image/png'), 5, taken), 'shot.png');
});

test('a video or audio clip, a canvas, and a post are left for the permalink', () => {
  assert.strictEqual(unsavable(hosted('clip.mov', 'video/quicktime')), 'a video or audio clip');
  assert.strictEqual(unsavable({ ...hosted('Plan', 'application/vnd.slack-docs'), mode: 'quip' }), 'a Slack canvas or post');
});

test('a long name is cut to 100 characters, keeping its extension', () => {
  const name = savedName(hosted(`${'x'.repeat(250)}.png`, 'image/png'), 0, new Set());
  assert.strictEqual(name.length, 100);
  assert.ok(name.endsWith('.png'));
});

test('an image named without an image extension gets one', () => {
  assert.strictEqual(savedName(hosted('Screenshot 10.30', 'image/png'), 0, new Set()), 'Screenshot 10.30.png');
});
