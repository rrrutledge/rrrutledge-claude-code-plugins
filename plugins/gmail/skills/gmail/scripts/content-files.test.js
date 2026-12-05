// Run: node --test content-files.test.js
const { test } = require('node:test');
const assert = require('node:assert');
const { contentFiles, savedNames, headerLines } = require('./content-files');

const att = (filename, contentType, bytes, related) => ({ filename, contentType, content: Buffer.alloc(bytes), related });
const pdf = att('agenda.pdf', 'application/pdf', 2000, false);
const shot = att('image0.png', 'image/png', 748 * 1024, true);
const icon = att('icon.png', 'image/png', 900, true);

test('keeps files and the inline images big enough to be content', () => {
  assert.deepStrictEqual(contentFiles([pdf, shot, icon]), [pdf, shot]);
});

test('lists inline images on their own header line with a line saying to open them', () => {
  const lines = headerLines([pdf, shot, icon], '`save`');
  assert.strictEqual(lines[0], 'Attachments: agenda.pdf (application/pdf)');
  assert.strictEqual(lines[1], 'Inline images: image0.png (image/png, 748 KB)');
  assert.match(lines[2], /^Look at the inline images: .*open each one.*`save`$/);
});

test('a message with only a signature icon has no header lines', () => {
  assert.deepStrictEqual(headerLines([icon], '`save`'), []);
  assert.deepStrictEqual(headerLines(undefined, '`save`'), []);
});

test('repeated and unnamed images get distinct openable names', () => {
  assert.deepStrictEqual(savedNames([shot, shot, att(undefined, 'image/jpeg', 1, true)]),
    ['image0.png', 'image0-2.png', 'attachment-3.jpg']);
});

test('an image named without an image extension gets one, and an inline document is kept', () => {
  assert.deepStrictEqual(savedNames([att('Screen at 10.30', 'image/x-png', 1, true)]), ['Screen at 10.30.png']);
  assert.deepStrictEqual(headerLines([att('notes.pdf', 'application/pdf', 900, true)], '`save`'),
    ['Attachments: notes.pdf (application/pdf)']);
});
