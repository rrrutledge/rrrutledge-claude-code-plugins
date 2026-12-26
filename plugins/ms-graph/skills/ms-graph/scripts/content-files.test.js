// Run: node --test content-files.test.js
const { test } = require('node:test');
const assert = require('node:assert');
const { contentFiles, savedNames, headerLines } = require('./content-files');

const pdf = { name: 'agenda.pdf', contentType: 'application/pdf', isInline: false, size: 2000 };
const shot = { name: 'image0.png', contentType: 'image/png', isInline: true, size: 748 * 1024 };
const icon = { name: 'icon.png', contentType: 'image/png', isInline: true, size: 900 };
const octet = { name: 'photo.JPG', contentType: 'application/octet-stream', isInline: true, size: 50 * 1024 };

test('keeps files and the inline images big enough to be content', () => {
  assert.deepStrictEqual(contentFiles([pdf, shot, icon, octet]), [pdf, shot, octet]);
});

test('lists inline images on their own header line with a line saying to open them', () => {
  const lines = headerLines([pdf, shot, icon], '`save`');
  assert.strictEqual(lines[0], 'Attachments: agenda.pdf (application/pdf)');
  assert.strictEqual(lines[1], 'Inline images: image0.png (image/png, 748 KB)');
  assert.match(lines[2], /^Look at the inline images: .*open each one.*`save`$/);
});

test('a message with only a signature icon has no header lines', () => {
  assert.deepStrictEqual(headerLines([icon], '`save`'), []);
});

test('repeated, unnamed, and hostile names become distinct safe file names', () => {
  const names = savedNames([shot, shot, { contentType: 'image/jpeg' }, { name: '..\\..\\x|y\n.png' }]);
  assert.deepStrictEqual(names, ['image0.png', 'image0-2.png', 'attachment-3.jpg', 'x_y_.png']);
});

test('an image named without an image extension gets one, and an inline document is kept', () => {
  assert.deepStrictEqual(savedNames([{ name: 'Screen at 10.30', contentType: 'image/x-png' }]), ['Screen at 10.30.png']);
  const doc = { name: 'notes.pdf', contentType: 'application/pdf', isInline: true, size: 900 };
  assert.deepStrictEqual(headerLines([doc], '`save`'), ['Attachments: notes.pdf (application/pdf)']);
});
