// Tests for the default font mail.js's createDraft stamps on a rendered body, against a fake Graph
// client - no network calls.
// Run: node --test mail.font.test.js
const { test } = require('node:test');
const assert = require('node:assert');

const { createDraft } = require('./mail');

async function render(body) {
  const client = { api: () => ({ post: async (payload) => ({ id: 'd1', message: payload }) }) };
  const d = await createDraft(client, { to: 'a@x.test', subject: 's', body });
  return d.message.body.content;
}

// The style attribute of every opening <tag>, in document order.
const styles = (html, tag) => [...html.matchAll(new RegExp(`<${tag}(?=[\\s>])[^>]*>`, 'g'))]
  .map(m => (m[0].match(/style="([^"]*)"/) || [])[1]);

const FONT = /font-family:Calibri[^"]*font-size:12pt/;

test('list items and lists carry the paragraph font without paragraph margins', async () => {
  const html = await render('Intro\n\n- one\n- two\n\n1. three');
  const [p] = styles(html, 'p');
  assert.match(p, /margin-top:1em/);
  assert.match(p, FONT);
  const listStyles = ['ul', 'ol', 'li'].flatMap(tag => styles(html, tag));
  assert.strictEqual(listStyles.length, 5);
  for (const s of listStyles) {
    assert.match(s, FONT);
    assert.doesNotMatch(s, /margin/);
  }
});

test('table cells carry the font and headings keep their own size', async () => {
  const html = await render('## Title\n\n| a |\n|---|\n| b |');
  const cells = [...styles(html, 'th'), ...styles(html, 'td')];
  assert.strictEqual(cells.length, 2);
  for (const s of cells) assert.match(s, FONT);
  const [h2] = styles(html, 'h2');
  assert.match(h2, /font-family:Calibri/);
  assert.doesNotMatch(h2, /font-size/);
  assert.deepStrictEqual(styles(html, 'thead'), [undefined]);
});

test('a list-only body is not wrapped in a paragraph', async () => {
  assert.deepStrictEqual(styles(await render('- one'), 'p'), []);
});

test('an already-styled tag is left as written', async () => {
  const html = await render('<ul style="color:red"><li style="color:blue">x</li></ul>');
  assert.deepStrictEqual([...styles(html, 'ul'), ...styles(html, 'li')], ['color:red', 'color:blue']);
});
