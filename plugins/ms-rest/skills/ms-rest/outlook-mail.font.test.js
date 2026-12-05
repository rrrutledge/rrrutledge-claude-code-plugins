// Tests for the default font outlook-mail.js stamps on an HTML body - no network or browser.
// Run: node --test outlook-mail.font.test.js
const { test } = require('node:test');
const assert = require('node:assert');

const { withDefaultFont } = require('./outlook-mail');

// The style attribute of every opening <tag>, in document order.
const styles = (html, tag) => [...html.matchAll(new RegExp(`<${tag}(?=[\\s>])[^>]*>`, 'g'))]
  .map(m => (m[0].match(/style="([^"]*)"/) || [])[1]);

const FONT = /font-family:Calibri[^"]*font-size:12pt/;

test('lists and table cells carry the font without paragraph margins', () => {
  const html = withDefaultFont('<p>Intro</p><ul><li>a</li></ul><ol><li>b</li></ol><table><thead><tr><th>c</th></tr></thead><tr><td>d</td></tr></table>');
  assert.match(styles(html, 'p')[0], /margin-top:1em/);
  const rest = ['ul', 'ol', 'li', 'th', 'td'].flatMap(tag => styles(html, tag));
  assert.strictEqual(rest.length, 6);
  for (const s of rest) {
    assert.match(s, FONT);
    assert.doesNotMatch(s, /margin/);
  }
  assert.deepStrictEqual(styles(html, 'thead'), [undefined]);
});

test('headings keep their own size', () => {
  const [h2] = styles(withDefaultFont('<h2>Title</h2>'), 'h2');
  assert.match(h2, /font-family:Calibri/);
  assert.doesNotMatch(h2, /font-size/);
});

test('only a body that opens on a block goes without a wrapping paragraph', () => {
  assert.deepStrictEqual(styles(withDefaultFont('\n<ul><li>a</li></ul>'), 'p'), []);
  assert.match(withDefaultFont('Hi Bob,<ul><li>a</li></ul>'), /^<p style="[^"]*">Hi Bob,/);
});

test('an already-styled tag is left as written', () => {
  const html = '<ul style="color:red"><li style="color:blue">x</li></ul>';
  assert.strictEqual(withDefaultFont(html), html);
});
