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
// `past` lists the addresses the tab asked for before pacePage gets it, `via` those
// it asks for on the way, and `blocked` fails the load as the browser's block does.
function makePage(userAgent, { landing, text = 'Your Orders', past = [], via = [], blocked } = {}) {
  let url = 'about:blank';
  const loads = [];
  const listeners = { domcontentloaded: [], request: [] };
  const mainFrame = {};
  const session = answers => async () => ({ send: async m => answers[m], detach: async () => {} });
  const browser = { newBrowserCDPSession: session({ 'Browser.getVersion': { userAgent } }) };
  const context = { browser: () => browser, newCDPSession: session({ 'Runtime.evaluate': { result: { value: text } } }) };
  const made = (to, { navigation = true, frame = mainFrame } = {}) =>
    ({ url: () => to, isNavigationRequest: () => navigation, frame: () => frame });
  const request = (to, options) => listeners.request.forEach(fn => fn(made(to, options)));
  const load = async to => {
    loads.push(to);
    for (const hop of [to, ...via]) request(hop);
    if (blocked) throw new Error('net::ERR_NAME_NOT_RESOLVED');
    url = landing || to;
  };
  return {
    loads,
    request,
    requests: async () => past.map(to => made(to)),
    click: async to => { await load(to); listeners.domcontentloaded.forEach(fn => fn()); await new Promise(r => setImmediate(r)); },
    url: () => url,
    mainFrame: () => mainFrame,
    on: (event, fn) => listeners[event].push(fn),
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

for (const url of ['https://www.linkedin.com/in/someone', 'https://linkedin.com./feed', 'https://lnkd.in/abc']) {
  test(`${url} is refused before anything loads, in any browser`, async () => {
    for (const userAgent of [PLAIN, LABELED]) {
      const page = pacing.pacePage(makePage(userAgent));
      await assert.rejects(page.goto(url), /SITE BANS AUTOMATION/);
      await assert.rejects(pacing.waitForSiteSlot(url), /SITE BANS AUTOMATION/);
      assert.deepStrictEqual(page.loads, []);
    }
  });
}

test('a redirect to a banned site says why it failed', async t => {
  t.mock.method(console, 'error', () => {});
  const page = pacing.pacePage(makePage(PLAIN, { via: ['https://www.linkedin.com./jobs/1'], blocked: true }));
  await assert.rejects(page.goto('https://example.com/out'), /SITE BANS AUTOMATION: linkedin\.com/);
});

test('a page that loads and then sends the tab to a banned site by script says why', async t => {
  t.mock.method(console, 'error', () => {});
  const page = pacing.pacePage(makePage(PLAIN, { landing: 'chrome-error://chromewebdata/', via: ['https://www.linkedin.com/jobs/1'] }));
  await assert.rejects(page.goto('https://example.com/out'), /SITE BANS AUTOMATION: linkedin\.com/);
});

test('a load that fails for its own reason keeps its own error', async t => {
  t.mock.method(console, 'error', () => {});
  const page = pacing.pacePage(makePage(PLAIN, { blocked: true }));
  page.request('https://www.linkedin.com/in/someone');  // an earlier click, already reported
  await assert.rejects(page.goto('https://example.com/'), /ERR_NAME_NOT_RESOLVED/);
});

test('a click that heads for a banned site is reported', t => {
  const reported = t.mock.method(console, 'error', () => {});
  const page = pacing.pacePage(makePage(PLAIN));
  page.request('https://www.linkedin.com/in/someone');
  assert.match(reported.mock.calls[0].arguments[0], /SITE BANS AUTOMATION: linkedin\.com/);
});

test('a popup that set out for a banned site before it could be watched is reported', async t => {
  const reported = t.mock.method(console, 'error', () => {});
  pacing.pacePage(makePage(PLAIN, { past: ['https://example.com/out', 'https://www.linkedin.com/in/someone'] }));
  await new Promise(r => setImmediate(r));
  assert.match(reported.mock.calls[0].arguments[0], /SITE BANS AUTOMATION: linkedin\.com/);
});

test('a banned site embedded in a page, and a lookalike, load in silence', async t => {
  const reported = t.mock.method(console, 'error', () => {});
  const page = pacing.pacePage(makePage(PLAIN));
  page.request('https://px.ads.linkedin.com/collect', { navigation: false });
  page.request('https://www.linkedin.com/embed/feed', { frame: {} });
  await page.goto('https://notlinkedin.com/');
  assert.strictEqual(page.loads.length, 1);
  assert.strictEqual(reported.mock.callCount(), 0);
});

test('loads stay the gap apart', async () => {
  require('./sites.json')['amazon.com'].gapMs = 300;
  const page = pacing.pacePage(makePage(LABELED));
  const started = Date.now();
  await page.goto(PRODUCT);
  await page.goto(PRODUCT);
  assert.ok(Date.now() - started >= 290);
});
