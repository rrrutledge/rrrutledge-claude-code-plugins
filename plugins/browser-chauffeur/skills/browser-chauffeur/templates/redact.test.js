const assert = require('node:assert');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { after, before, beforeEach, test } = require('node:test');

function playwright(subpath = '') {
  try {
    return require(`playwright-core${subpath}`);
  } catch {
    return require(path.join(os.homedir(), '.claude', 'browser-chauffeur', 'node_modules', `playwright-core${subpath}`));
  }
}
const { chromium } = playwright();
const { PNG } = playwright('/lib/utilsBundle');

const { withRedactions } = require('./redact');
const { capturePhoneSections } = require('./phone-screenshots');

const PAGE = `<!doctype html><meta name="viewport" content="width=device-width"><style>
  body { font: 16px sans-serif; margin: 20px }
  span, b { color: red !important }
  .tile::before { content: "12-3456" }
</style>
<h1 id="name">Checking 00012345 (main)</h1>
<p>Balance <b id="balance">$9,876.54</b></p>
<p><i id="tiny" style="font-size:9px">7</i></p>
<p><input id="field" value="4111 2222 3333 4444" style="width:100%"></p>
<p id="spaced">ref 88&nbsp;77 and AB CD EF</p>
<p><select id="list" size="3"><option>first</option><option>acct 6666</option></select></p>
<table style="width:900px"><tr id="row"><td>label</td><td class="cell">cell-value</td></tr></table>
<div style="display:none" class="menu">menu 00012345</div>
<svg width="200" height="30"><text class="chart" x="0" y="20">chart 5555</text></svg>
<div class="tile">tile</div>`;

let browser;
let page;
before(async () => {
  browser = await chromium.launch({ channel: 'msedge' });
  page = await browser.newPage();
});
after(() => browser.close());
beforeEach(() => page.setContent(PAGE));

const html = () => page.evaluate(() => document.body.innerHTML);

// What the page shows during a capture.
const look = () => page.evaluate(() => ({
  text: document.body.innerText,
  boxes: [...document.querySelectorAll('bc-redaction, td[style]')].map(box => {
    const r = box.getBoundingClientRect();
    return { label: box.textContent, width: r.width, height: r.height };
  }),
}));

async function during(targets) {
  let seen;
  await withRedactions(page, targets, async () => { seen = await look(); });
  return seen;
}

test('boxes a whole element with a labeled black box', async () => {
  const { text, boxes } = await during([{ selector: '#balance' }]);
  assert.ok(!text.includes('9,876'));
  assert.deepStrictEqual(boxes.map(b => b.label), ['redacted']);
});

test('paints only black and the gray label over the value', async () => {
  const shot = await withRedactions(page, [{ selector: '#balance' }],
    () => page.locator('bc-redaction').screenshot());
  const { data } = PNG.sync.read(shot);
  let black = 0;
  let red = 0;
  for (let i = 0; i < data.length; i += 4) {
    const [r, g, b] = data.subarray(i, i + 3);
    if (r < 10 && g < 10 && b < 10) black++;
    if (r > 200 && g < 80 && b < 80) red++;
  }
  assert.strictEqual(red, 0);
  assert.ok(black > data.length / 8);
});

test('boxes part of a text and leaves the rest readable', async () => {
  const { text } = await during([{ text: '00012345' }]);
  assert.match(text, /Checking\s+redacted\s+\(main\)/);
});

test('draws a plain box when the word does not fit', async () => {
  const [box] = (await during([{ selector: '#tiny' }])).boxes;
  assert.strictEqual(box.label, '');
  assert.ok(box.width > 1 && box.height > 1);
});

test('boxes part of a form field and keeps the rest of its value', async () => {
  const { text } = await during([{ text: '4111 2222 3333' }]);
  assert.ok(!text.includes('3333'));
  assert.ok(text.includes('4444'));
});

test('matches a non-breaking space, a listbox row, and an svg', async () => {
  const { text } = await during([{ text: '88 77' }, { text: '6666' }, { text: '5555' }]);
  assert.ok(!/88|77|6666|5555/.test(text));
  assert.ok(text.includes('first'));
});

test('merges overlapping targets, and counts a value inside a boxed element', async () => {
  const { text } = await during([{ text: 'AB CD' }, { text: 'CD EF' }, { selector: '#field' }, { text: '3333' }]);
  assert.ok(!/AB|EF|3333/.test(text));
});

test('boxes table cells, an option, and an element inside an svg', async () => {
  const { text } = await during([{ selector: '#row' }, { selector: 'option' }, { selector: '.chart' }]);
  assert.ok(!/cell-value|first|6666|chart 5555/.test(text));
});

test('resolves positional selectors before any box shifts them', async () => {
  await page.setContent('<p><b>label</b><b>acct-1</b><b>bal-2</b></p>');
  const { text } = await during([{ selector: 'b:nth-child(2)' }, { selector: 'b:nth-child(3)' }]);
  assert.ok(!/acct-1|bal-2/.test(text));
});

test('rejects a match the page adds and removes during the capture', async () => {
  await assert.rejects(withRedactions(page, [{ text: ' 00012345 ' }], () => page.evaluate(async () => {
    const summary = document.body.appendChild(document.createElement('p'));
    summary.textContent = 'summary 00012345';
    await new Promise(r => setTimeout(r, 0));
    summary.remove();
  })), /do not send/);
});

test('leaves a transparent control unpainted', async () => {
  await page.setContent('<p>pick 9999</p><select style="opacity:0"><option>9999</option></select>');
  await withRedactions(page, [{ text: '9999' }], async () => {
    assert.strictEqual(await page.evaluate(() => getComputedStyle(document.querySelector('bc-value')).opacity), '0');
  });
});

test('does not count a value found only inside a hidden boxed element', async () => {
  await page.setContent('<div class="menu" style="display:none">12345</div><p>12<b>345</b></p>');
  await assert.rejects(during([{ selector: '.menu' }, { text: '12345' }]), /no visible match/);
});

test('keeps an auto margin automatic on the box', async () => {
  await page.setContent('<div style="display:flex"><b style="margin-left:auto">balance</b></div>');
  await withRedactions(page, [{ selector: 'b' }], async () => {
    await page.setViewportSize({ width: 480, height: 700 });
    assert.ok(await page.evaluate(() => document.querySelector('bc-redaction').getBoundingClientRect().right <= 480));
    await page.setViewportSize({ width: 1280, height: 720 });
  });
});

test('draws no box for content the page is not showing', async () => {
  const { boxes } = await during([{ text: '00012345' }]);
  assert.strictEqual(boxes.filter(b => b.width > 0).length, 1);
});

test('hides what CSS generates on a boxed element', async () => {
  await withRedactions(page, [{ selector: '.tile' }], async () => {
    assert.strictEqual(await page.evaluate(() => document.querySelector('.tile').getClientRects().length), 0);
  });
});

test('keeps boxes inside the phone width, in phone screenshots', async () => {
  const prefix = path.join(os.tmpdir(), 'bc-redact-test', 'shot');
  const paths = await withRedactions(page, [{ selector: '#field' }], async () => {
    const saved = await capturePhoneSections(page, prefix);
    await page.setViewportSize({ width: 480, height: 700 });
    assert.ok(await page.evaluate(() => document.querySelector('bc-redaction').getBoundingClientRect().right <= 480));
    await page.setViewportSize({ width: 1280, height: 720 });
    return saved;
  });
  assert.ok(paths.length);
  fs.rmSync(path.dirname(prefix), { recursive: true, force: true });
});

test('captures nothing when a target matches nothing, and keeps the value out of the error', async () => {
  const original = await html();
  let captured = false;
  await assert.rejects(
    withRedactions(page, [{ selector: '#balance' }, { text: 'no-such-value' }], async () => { captured = true; }),
    (e) => /text target 2 has no visible match/.test(e.message) && !e.message.includes('no-such-value'));
  assert.strictEqual(captured, false);
  assert.strictEqual(await html(), original);
  await assert.rejects(during([{ text: 12345 }]), /non-empty/);
});

test('restores the page, including the original text node', async () => {
  const original = await html();
  await page.evaluate(() => { window.held = document.getElementById('name').firstChild; });
  await during([{ text: '0' }, { selector: '#balance' }, { text: '4444' }, { selector: '#row' }]);
  assert.strictEqual(await html(), original);
  assert.ok(await page.evaluate(() => window.held === document.getElementById('name').firstChild &&
    window.held.data === 'Checking 00012345 (main)'));
});

test('restores the page when the capture throws', async () => {
  const original = await html();
  await assert.rejects(withRedactions(page, [{ text: '00012345' }], async () => { throw new Error('boom'); }), /boom/);
  assert.strictEqual(await html(), original);
});

test('rejects a capture the page re-rendered under', async () => {
  await assert.rejects(
    withRedactions(page, [{ text: '00012345' }],
      () => page.evaluate(() => { document.getElementById('balance').textContent = '00012345'; })),
    /do not send/);
});
