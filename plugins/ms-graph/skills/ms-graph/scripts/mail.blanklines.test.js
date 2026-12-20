// Tests for the blank lines mail.js keeps when it renders a body, and shows again with --show, against a
// fake Graph client - no network calls.
// Run: node --test mail.blanklines.test.js
const { test } = require('node:test');
const assert = require('node:assert');

const { createDraft, show, args } = require('./mail');

async function roundTrip(body) {
  let content;
  const post = async (payload) => { content = payload.body.content; return { id: 'd1' }; };
  await createDraft({ api: () => ({ post }) }, { to: 'a@x.test', subject: 's', body });
  const lines = [];
  const log = console.log;
  console.log = (line) => lines.push(line);
  args.show = 'd1';
  try {
    await show({ api: () => ({ select: () => ({ get: async () => ({ body: { content } }) }) }) });
  } finally {
    console.log = log;
  }
  return { html: content, text: lines.at(-1).trim() };
}

test('a second blank line survives in the HTML and the shown text', async () => {
  const { html, text } = await roundTrip('Merry Christmas!\n\n\nRuss\n\n\n');
  assert.strictEqual(html.match(/<br data-blank>/g).length, 1);
  assert.strictEqual(text, 'Merry Christmas!\n\n\nRuss');
});

test('a single blank line stays a plain paragraph break', async () => {
  const { html, text } = await roundTrip('Hi\r\n\r\nRuss\r\n');
  assert.doesNotMatch(html, /<br/);
  assert.strictEqual(text, 'Hi\n\nRuss');
});

test('tags that stack after a list or a quote add no blank line to the shown text', async () => {
  const { text } = await roundTrip('- a\n\n> q\n\nRuss');
  assert.doesNotMatch(text, /\n{3}/);
});
