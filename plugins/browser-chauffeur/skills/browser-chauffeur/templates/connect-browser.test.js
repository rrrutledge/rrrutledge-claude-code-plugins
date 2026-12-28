const assert = require('node:assert');
const fs = require('fs');
const http = require('http');
const os = require('os');
const path = require('path');
const { after, beforeEach, test } = require('node:test');

const { wsServer: WebSocketServer } = (() => {
  try { return require('playwright-core/lib/utilsBundle'); }
  catch { return require(path.join(os.homedir(), '.claude', 'browser-chauffeur', 'node_modules', 'playwright-core', 'lib', 'utilsBundle')); }
})();

// The connect waits in tens of seconds, so its timers run 20 times faster here.
const SPEEDUP = 20;
const realSetTimeout = global.setTimeout;
global.setTimeout = (fn, ms, ...args) => realSetTimeout(fn, ms >= 1000 ? ms / SPEEDUP : ms, ...args);

// connect-browser loads playwright-core from the working directory first, so
// this stand-in takes the place of the real one.
const scratch = fs.mkdtempSync(path.join(os.tmpdir(), 'connect-test-'));
const stubDir = path.join(scratch, 'node_modules', 'playwright-core');
fs.mkdirSync(stubDir, { recursive: true });
fs.writeFileSync(path.join(stubDir, 'index.js'), 'exports.chromium = { connectOverCDP: (...args) => global.connectStub(...args) };');
process.chdir(scratch);

const { connectBrowser } = require('./connect-browser');

// A browser's debugging endpoint. Each page: { id, url, history, listed, silent,
// wakesOn }, where wakesOn is the act that gets a silent page answering.
let pages, acts, stderr, attachAnswers;
const wake = (page, act) => {
  acts.push(`${act} ${page.id}`);
  if (page.wakesOn === act) page.silent = false;
};
const server = http.createServer((req, res) => {
  const { port } = server.address();
  const activated = req.url.match(/^\/json\/activate\/(.+)/);
  if (activated) {
    wake(pages.find(p => p.id === activated[1]), 'activate');
    return res.end('Target activated');
  }
  res.end(JSON.stringify(req.url === '/json/version'
    ? { webSocketDebuggerUrl: `ws://localhost:${port}/devtools/browser/x` }
    : pages.filter(p => p.listed).map(p => ({
      id: p.id, type: 'page', title: '', url: p.url, webSocketDebuggerUrl: `ws://localhost:${port}/devtools/page/${p.id}`,
    }))));
});
new WebSocketServer({ server }).on('connection', (ws, req) => {
  const page = pages.find(p => req.url === `/devtools/page/${p.id}`);
  ws.on('message', data => {
    const { id, method } = JSON.parse(data);
    const reply = result => ws.send(JSON.stringify({ id, result }));
    if (method === 'Target.setAutoAttach') {
      if (!attachAnswers) return;
      for (const p of pages) {
        ws.send(JSON.stringify({ method: 'Target.attachedToTarget', params: { targetInfo: { targetId: p.id, type: 'page', title: '', url: p.url } } }));
      }
      reply({});
    } else if (method === 'Page.getNavigationHistory') {
      reply({ entries: page.history.map(url => ({ url })) });
    } else if (method === 'Page.navigate') {
      wake(page, 'navigate');
      reply({});
    } else if (!page.silent) {
      reply({ result: { value: 1 } });
    }
  });
});

const realError = console.error;
beforeEach(() => {
  acts = [];
  stderr = '';
  attachAnswers = true;
  console.error = text => { stderr += text; };
});
after(() => {
  console.error = realError;
  process.chdir(os.tmpdir());
  fs.rmSync(scratch, { recursive: true, force: true });
  server.closeAllConnections();
  server.close();
});

const BROWSER = { close: async () => {} };
const ordinary = () => ({ id: 'TAB', url: 'https://example.com/', history: ['https://example.com/'], listed: true });

// Connects to a browser holding these pages. An attempt lands only when no page
// is silent as it starts, as Playwright's does.
async function connectTo(...open) {
  pages = [ordinary(), ...open];
  global.connectStub = () => (pages.some(p => p.silent) ? new Promise(() => {}) : Promise.resolve(BROWSER));
  if (!server.listening) await new Promise(r => server.listen(0, 'localhost', r));
  return connectBrowser(String(server.address().port));
}

test('an unlisted page that never loaded anything is sent to about:blank and the connect lands', async () => {
  const browser = await connectTo({ id: 'HIDDEN', url: '', history: [''], silent: true, wakesOn: 'navigate' });
  assert.equal(browser, BROWSER);
  assert.deepEqual(acts, ['navigate HIDDEN', 'activate TAB']);
  assert.match(stderr, /Woke silent tab\(s\).*\n.*\(no address\) \[HIDDEN\]/);
});

test('an unlisted page with history is activated and keeps its page', async () => {
  const browser = await connectTo({ id: 'RESTORED', url: '', history: ['https://example.org/'], silent: true, wakesOn: 'activate' });
  assert.equal(browser, BROWSER);
  assert.deepEqual(acts, ['activate RESTORED', 'activate TAB']);
});

test('a listed page with no address is activated, since a popup may still be about to load', async () => {
  await connectTo({ id: 'POPUP', url: '', history: [''], listed: true, silent: true, wakesOn: 'activate' });
  assert.deepEqual(acts, ['activate POPUP', 'activate TAB']);
});

test('an unlisted page that stays silent is named, apart from the tabs --hung-tabs can close', async () => {
  const hidden = { id: 'HIDDEN', url: '', history: [''], silent: true };
  await assert.rejects(connectTo(hidden), e => {
    assert.match(e.message, /missing from the browser's tab list.*\n.*\(no address\) \[HIDDEN\]/);
    assert.doesNotMatch(e.message, /--hung-tabs HIDDEN|answered the probe/);
    return true;
  });
  await assert.rejects(connectTo(hidden, { ...ordinary(), id: 'WEDGED', silent: true }), /--hung-tabs WEDGED\n.*missing from[^]*\[HIDDEN\]/);
});

test('a browser too slow to report hidden pages still has its silent tabs woken', async () => {
  attachAnswers = false;
  await connectTo({ ...ordinary(), id: 'ASLEEP', silent: true, wakesOn: 'activate' });
  assert.deepEqual(acts, ['activate ASLEEP', 'activate TAB']);
});

test('a slow connect with every tab answering gets more time instead of failing', async () => {
  pages = [ordinary()];
  let attempts = 0;
  global.connectStub = () => { attempts++; return new Promise(r => realSetTimeout(r, 66000 / SPEEDUP, BROWSER)); };
  assert.equal(await connectBrowser(String(server.address().port)), BROWSER);
  assert.equal(attempts, 1);
  assert.deepEqual(acts, []);
});
