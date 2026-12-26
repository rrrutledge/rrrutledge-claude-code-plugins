const assert = require('node:assert');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { after, beforeEach, test } = require('node:test');

// Point the shared state at a throwaway directory.
const scratch = fs.mkdtempSync(path.join(os.tmpdir(), 'pacing-test-'));
process.env.HOME = process.env.USERPROFILE = scratch;
after(() => fs.rmSync(scratch, { recursive: true, force: true }));

const PACING_DIR = path.join(scratch, '.claude', 'browser-chauffeur', 'pacing');
const REFUSED = path.join(PACING_DIR, 'amazon.com.refused.json');
const PLAIN = 'Mozilla/5.0 Edg/158.0.0.0';
const LABELED = `${PLAIN} Agent/TestAgent`;

// A fresh module per test, as each script run gets, with no wait between loads.
let pacing;
beforeEach(() => {
  fs.rmSync(PACING_DIR, { recursive: true, force: true });
  for (const f of ['./site-pacing', './sites.json']) delete require.cache[require.resolve(f)];
  require('./sites.json')['amazon.com'].gapMs = 1;
  pacing = require('./site-pacing');
});

// A page whose loads land on `landing` (or the address asked for) showing `text`.
function makePage(userAgent, { landing, text = 'Your Orders' } = {}) {
  let url = 'about:blank';
  const loads = [];
  const listeners = [];
  const session = answers => async () => ({ send: async m => answers[m], detach: async () => {} });
  const browser = { newBrowserCDPSession: session({ 'Browser.getVersion': { userAgent } }) };
  const context = { browser: () => browser, newCDPSession: session({ 'Runtime.evaluate': { result: { value: text } } }) };
  const load = async to => { loads.push(to); url = landing || to; };
  return {
    loads,
    click: async to => { await load(to); listeners.forEach(fn => fn()); await new Promise(r => setImmediate(r)); },
    url: () => url,
    on: (event, fn) => event === 'domcontentloaded' && listeners.push(fn),
    context: () => context,
    goto: load,
    reload: () => load(url),
    goBack: () => load(url),
    goForward: () => load(url),
  };
}

const PRODUCT = 'https://www.amazon.com/dp/B000000000';

test('an unlabeled browser is refused before anything loads', async () => {
  const page = pacing.pacePage(makePage(PLAIN));
  await assert.rejects(page.goto(PRODUCT), /UNLABELED BROWSER.*--site amazon\.com/s);
  assert.deepStrictEqual(page.loads, []);
});

test('an unlabeled browser still loads other sites and the excepted subdomain', async () => {
  const page = pacing.pacePage(makePage(PLAIN));
  await page.goto('https://example.com/');
  await page.goto('https://docs.aws.amazon.com/s3/');
  await page.goto('https://notamazon.com/');
  assert.strictEqual(page.loads.length, 3);
});

test('a labeled browser loads the site', async () => {
  const page = pacing.pacePage(makePage(LABELED));
  await page.goto(PRODUCT);
  assert.deepStrictEqual(page.loads, [PRODUCT]);
});

for (const [how, options] of [
  ['its address', { landing: 'https://www.amazon.com/checkpoint/continue?token=x' }],
  ['its words', { text: 'Books\nCheck the box to continue.\nI am human' }],
]) {
  test(`a human check known by ${how} ends this run and leaves other runs alone`, async () => {
    const page = pacing.pacePage(makePage(LABELED, options));
    await assert.rejects(page.goto(PRODUCT), /HUMAN CHECK/);
    await assert.rejects(page.reload(), /HUMAN CHECK/);
    await assert.rejects(pacing.waitForSiteSlot(PRODUCT), /HUMAN CHECK/);
    assert.strictEqual(page.loads.length, 1);
    assert.ok(!fs.existsSync(REFUSED));
  });
}

test('a human check a click lands on is reported and stops the next load', async t => {
  const reported = t.mock.method(console, 'error', () => {});
  const page = pacing.pacePage(makePage(LABELED, { text: 'Check the box to continue.' }));
  await page.click(PRODUCT);
  assert.match(reported.mock.calls[0].arguments[0], /HUMAN CHECK/);
  await assert.rejects(page.goto(PRODUCT), /HUMAN CHECK/);
  assert.strictEqual(page.loads.length, 1);
});

test('a refusal stops every session until its file is deleted', async () => {
  const page = pacing.pacePage(makePage(LABELED, { text: 'Unauthorized AI Agent detected' }));
  await assert.rejects(page.goto(PRODUCT), /SITE REFUSED AGENTS/);

  delete require.cache[require.resolve('./site-pacing')];
  const otherRun = require('./site-pacing');
  const other = otherRun.pacePage(makePage(LABELED));
  await assert.rejects(other.goto(PRODUCT), /SITE REFUSED AGENTS/);
  assert.deepStrictEqual(other.loads, []);

  fs.unlinkSync(REFUSED);
  await other.goto(PRODUCT);
  assert.deepStrictEqual(other.loads, [PRODUCT]);
});

test('loads stay the gap apart', async () => {
  require('./sites.json')['amazon.com'].gapMs = 300;
  const page = pacing.pacePage(makePage(LABELED));
  const started = Date.now();
  await page.goto(PRODUCT);
  await page.goto(PRODUCT);
  assert.ok(Date.now() - started >= 290);
});
