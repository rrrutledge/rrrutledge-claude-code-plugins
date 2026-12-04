// Run: node --test message-files.test.js
const { test } = require('node:test');
const assert = require('node:assert');
const { isImage, unsavable, savedName } = require('./message-files');

const hosted = (name, mimetype, size = 1000) =>
  ({ name, mimetype, size, mode: 'hosted', url_private_download: 'https://files.slack.com/x' });

test('a hosted file within the size limit can be saved', () => {
  assert.strictEqual(unsavable(hosted('shot.png', 'image/png')), '');
});

test('deleted, external, linkless, and oversized files are named with the reason', () => {
  assert.strictEqual(unsavable({ mode: 'tombstone' }), 'deleted');
  assert.strictEqual(unsavable({ ...hosted('doc', 'application/pdf'), is_external: true }), 'stored outside Slack');
  assert.strictEqual(unsavable({ name: 'a.png', mode: 'hosted' }), 'no download link');
  assert.match(unsavable(hosted('clip.mp4', 'video/mp4', 200 * 1024 * 1024)), /^larger than 25 MB$/);
});

test('an image is known by its type or its name', () => {
  assert.ok(isImage({ mimetype: 'image/jpeg' }));
  assert.ok(isImage({ name: 'photo.HEIC' }));
  assert.ok(!isImage({ name: 'notes.pdf', mimetype: 'application/pdf' }));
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
});

test('an image named without an image extension gets one', () => {
  assert.strictEqual(savedName(hosted('Screenshot 10.30', 'image/png'), 0, new Set()), 'Screenshot 10.30.png');
});
