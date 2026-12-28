const { test } = require('node:test');
const assert = require('node:assert');
const { renderDraft, uniqueNames } = require('./draft-view');

test('numbers a repeated file name so each file is saved', () => {
  assert.deepStrictEqual(uniqueNames(['image.png', 'Image.png', 'notes', 'notes']), ['image.png', 'Image-2.png', 'notes', 'notes-2']);
});

const draft = {
  subject: 'Re: Workshop agenda',
  to: { text: 'sam@example.com' },
  html: '<p>See the <a href="https://example.com/agenda">agenda</a>.</p><img src="cid:ii_one">',
  attachments: [
    { filename: 'room.png', contentType: 'image/png', related: true, cid: 'ii_one' },
    { filename: 'agenda.pdf', contentType: 'application/pdf' },
  ],
};

test('lists each file the draft carries, an inline image with its cid', () => {
  const out = renderDraft(draft);
  assert.match(out, /^inline image: room\.png \(image\/png\) cid:ii_one$/m);
  assert.match(out, /^attachment: agenda\.pdf \(application\/pdf\)$/m);
});

test('opens by saying the draft is unsent', () => {
  assert.ok(renderDraft(draft).startsWith('*** DRAFT - NOT SENT ***\nSubject: '));
});

test('prints the HTML body, links and image references included', () => {
  assert.ok(renderDraft(draft).endsWith('\n\n' + draft.html));
});

test('a draft with its image removed lists no file for it', () => {
  const out = renderDraft({ subject: 'Hi', to: { text: 'sam@example.com' }, html: '<p>Hi</p>', attachments: [] });
  assert.doesNotMatch(out, /inline image:|attachment:|^Cc:/m);
});

test('falls back to the plain text of a body with no HTML', () => {
  assert.ok(renderDraft({ text: 'plain words' }).endsWith('\nplain words'));
});
