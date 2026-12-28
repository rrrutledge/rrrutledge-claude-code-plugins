// connectBrowser - Playwright's connectOverCDP, bounded, and on a hang it names
// the tab that caused it.
//
// Races connectOverCDP against a hard timeout (the reason is in SKILL.md
// Resilient Connection).
//
// When the timeout fires, each page and iframe the connect waits on, those the
// browser leaves out of its tab list included, is probed over its own
// WebSocket with a trivial Runtime.evaluate; a tab that cannot answer within
// PROBE_TIMEOUT_MS is the wedged one. The window is wide because a sleeping
// (Edge) or discarded tab takes seconds to wake on its first attach, and a
// narrow one reports it as hung.
//
// A silent tab is usually frozen rather than wedged, and activating it wakes it
// with its page intact, so each silent tab is activated and probed again before
// it counts as hung. A silent page with no address, no history, and no place in
// the tab list has never loaded anything, and is woken by loading about:blank.
// When every silent tab wakes, the woken tabs are reported on stderr and the
// connect is tried once more, for the rest of the budget and at least one window.
// When every tab answered from the start, the connect is slow rather than stuck,
// since the browser sets up its tabs one after another, so the attempt already
// running gets that same wait. Only a tab still silent after waking is reported
// as unresponsive. The thrown error lists it along with the chauffeur.py command
// that closes it and names its owner, names a silent page missing from the tab
// list separately, since that command cannot close it, and points the caller at
// SKILL.md Resilient Connection. Closing is that command's job, so a tab
// staged for the user's final press is closed only when waking fails.

const http = require('http');
const path = require('path');
const { CDPSession, httpJson, withTimeout } = require('./cdp-session');

const CONNECT_TIMEOUT_MS = 30000;
const PROBE_TIMEOUT_MS = 10000;
const WAKE_BUDGET_MS = 30000;
// A connect on a busy machine with about twenty tabs takes over a minute. This
// leaves it that long, and a connect whose tabs all answer still fails inside a
// two-minute command timeout.
const TOTAL_BUDGET_MS = 100000;
const CHAUFFEUR_PY = path.join(__dirname, 'chauffeur.py').replace(/\\/g, '/');

// The calling script's project copy first, as the script itself would resolve
// it, then the shared install.
function loadChromium() {
  const paths = [require.main && require.main.path, process.cwd()].filter(Boolean);
  try { return require(require.resolve('playwright-core', { paths })).chromium; }
  catch { return require(path.join(require('os').homedir(), '.claude', 'browser-chauffeur', 'node_modules', 'playwright-core')).chromium; }
}

// A socket that can't be created (the ws library missing) throws out of here,
// so the caller reports the probe itself as failed.
async function probeTarget(target) {
  const session = new CDPSession(target.webSocketDebuggerUrl);
  try {
    await withTimeout(
      session.ready.then(() => session.send('Runtime.evaluate', { expression: '1', returnByValue: true })),
      PROBE_TIMEOUT_MS,
      'probe timed out',
    );
    return true;
  } catch (e) {
    // A probe that times out marks the tab hung; a refused or closing socket
    // counts as answering, since it tells nothing about the renderer.
    return e.message !== 'probe timed out';
  } finally {
    try { session.close(); } catch { /* already closed */ }
  }
}

// Brings a tab to the front through the browser process, which answers even
// while the tab's renderer is frozen. /json/activate replies in plain text.
function activateTarget(cdpPort, id) {
  return new Promise(resolve => {
    const req = http.get(`http://localhost:${cdpPort}/json/activate/${id}`, { timeout: 5000 }, res => {
      res.resume();
      res.on('error', resolve);
      res.on('close', resolve);
    });
    req.on('timeout', () => req.destroy());
    req.on('error', resolve);
  });
}

// Everything in the browser's tab list, plus each page missing from it that a
// connect still attaches to and waits on, marked `unlisted`. Playwright finds its
// pages through the same browser-level auto-attach. The list is read second, so a
// page that opens in between counts as listed. When the browser is too slow to
// report its attached pages, the tab list stands alone.
async function listTargets(cdpPort) {
  const attached = [];
  let browser;
  try {
    const { webSocketDebuggerUrl } = await httpJson(`http://localhost:${cdpPort}/json/version`);
    browser = new CDPSession(webSocketDebuggerUrl);
    browser.on(m => { if (m.method === 'Target.attachedToTarget') attached.push(m.params.targetInfo); });
    // Every open target's attach event arrives ahead of this reply.
    await withTimeout(
      browser.ready.then(() => browser.send('Target.setAutoAttach', { autoAttach: true, waitForDebuggerOnStart: false, flatten: true })),
      PROBE_TIMEOUT_MS,
      'listing timed out',
    );
  } catch { /* the tab list below still names the ordinary tabs */
  } finally {
    if (browser) browser.close();
  }
  const listed = await httpJson(`http://localhost:${cdpPort}/json`);
  const ids = new Set(listed.map(t => t.id));
  const unlisted = attached
    .filter(t => t.type === 'page' && !ids.has(t.targetId))
    .map(({ targetId, type, title, url }) => ({
      id: targetId, type, title, url, unlisted: true,
      webSocketDebuggerUrl: `ws://localhost:${cdpPort}/devtools/page/${targetId}`,
    }));
  return [...listed, ...unlisted];
}

// Loads about:blank in a page that has no history to lose, and says whether it
// did. The browser process answers both calls while the page itself is silent.
async function loadBlank(target) {
  const session = new CDPSession(target.webSocketDebuggerUrl);
  const load = async () => {
    await session.ready;
    const { entries } = await session.send('Page.getNavigationHistory');
    if (entries.some(e => e.url)) return false;
    await session.send('Page.navigate', { url: 'about:blank' });
    return true;
  };
  try {
    return await withTimeout(load(), PROBE_TIMEOUT_MS, 'load timed out');
  } catch {
    return false;
  } finally {
    session.close();
  }
}

// Every page and out-of-process iframe that fails to answer a trivial evaluate
// in time, split by whether it was open before the connect began. The stalled
// connect auto-attaches with waitForDebuggerOnStart, so a target created since
// can sit paused rather than hung; those are named apart and left out of the
// owner lookup. An unlisted page counts as older, since a page the connect opens
// is listed. Each silent older target is woken, by loadBlank where that applies
// and otherwise by activating the tab that holds it, one at a time so it is in
// front while it is probed again: `woken` answered then, `hung` still did not.
async function findHungTargets(cdpPort, knownIds) {
  const all = await listTargets(cdpPort);
  const byId = new Map(all.map(t => [t.id, t]));
  const targets = all.filter(t => (t.type === 'page' || t.type === 'iframe') && t.webSocketDebuggerUrl);
  const alive = await Promise.all(targets.map(probeTarget));
  const silent = targets.filter((_, i) => !alive[i]);
  const isOld = t => t.unlisted || !knownIds || knownIds.has(t.id);
  const silentOld = silent.filter(isOld);

  const tabOf = t => {
    while (t.type === 'iframe' && byId.has(t.parentId)) t = byId.get(t.parentId);
    return t.id;
  };
  // Waking shares one budget, so a failing connect still reports well inside
  // a two-minute command timeout; a tab the budget never reached stays hung.
  const deadline = Date.now() + WAKE_BUDGET_MS;
  const woken = [], hung = [];
  for (const t of silentOld) {
    if (Date.now() >= deadline) { hung.push(t); continue; }
    const blanked = t.unlisted && !t.url && await loadBlank(t);
    if (!blanked) await activateTarget(cdpPort, tabOf(t));
    (await probeTarget(t) ? woken : hung).push(t);
  }
  // /json lists the most recently active page first; it goes back in front,
  // so waking a tab doesn't hide the page the user is looking at.
  const front = all.find(t => t.type === 'page');
  if (front && silentOld.length) await activateTarget(cdpPort, front.id);
  return { woken, hung, opened: silent.filter(t => !isOld(t)) };
}

const describe = ts => ts.map(t => `  - ${t.title || '(untitled)'} ${t.url || '(no address)'} [${t.id}]`).join('\n');

// Playwright's own default timeout would end the attempt at 30 s, while the tabs
// stalling it are still being woken.
const connect = cdpPort => loadChromium().connectOverCDP(`http://localhost:${cdpPort}`, { timeout: TOTAL_BUDGET_MS });

// The first of the attempts to connect within timeoutMs, or null.
async function firstConnected(attempts, timeoutMs = CONNECT_TIMEOUT_MS) {
  try {
    return await withTimeout(Promise.any(attempts), timeoutMs, 'connect timeout');
  } catch (e) {
    if (e instanceof AggregateError) throw e.errors[0];
    if (e.message !== 'connect timeout') throw e;
    return null;
  }
}

async function connectBrowser(cdpPort = '9222') {
  const started = Date.now();
  const knownIds = httpJson(`http://localhost:${cdpPort}/json`)
    .then(ts => new Set(ts.map(t => t.id)), () => null);
  const attempts = [connect(cdpPort)];
  // Any connect other than the one returned would hold the process open.
  const keep = browser => {
    for (const a of attempts) a.then(b => { if (b !== browser) b.close().catch(() => {}); }, () => {});
    return browser;
  };
  let browser = await firstConnected(attempts);
  if (browser) return keep(browser);

  const found = await findHungTargets(cdpPort, await knownIds).catch(() => null);
  if (found && !found.hung.length) {
    if (found.woken.length) {
      console.error(`Woke silent tab(s) that stalled the connect; trying the connect again:\n${describe(found.woken)}`);
      // The first connect may finish now that its tab is awake, or a fresh one
      // may get through where it stays stuck; whichever lands first is kept.
      attempts.push(connect(cdpPort));
    } else {
      console.error('Every tab answers, so the connect is slow rather than stuck; waiting longer for it.');
    }
    browser = await firstConnected(attempts, Math.max(CONNECT_TIMEOUT_MS, TOTAL_BUDGET_MS - (Date.now() - started)));
    if (browser) return keep(browser);
  } else {
    // Waking can let the first connect finish even when another tab stays
    // hung; a connect that already landed is used rather than closed.
    browser = await firstConnected(attempts, 0).catch(() => null);
    if (browser) return keep(browser);
  }
  keep(null);
  const head = `connectOverCDP did not complete within ${Date.now() - started}ms on port ${cdpPort}.`;
  const [closable, unlisted] = [false, true].map(u => found ? found.hung.filter(t => !!t.unlisted === u) : []);
  let finding;
  if (found == null) {
    finding = `The tabs could not be listed or probed.`;
  } else if (found.hung.length) {
    finding = [
      closable.length && `Unresponsive tab(s), still silent after being woken:\n${describe(closable)}\nClose them, and get the message for each one's owner, with:\n` +
        `  python "${CHAUFFEUR_PY}" --hung-tabs ${closable.map(t => t.id).join(' ')}`,
      unlisted.length && `Unresponsive page(s) missing from the browser's tab list, which --hung-tabs cannot close:\n${describe(unlisted)}`,
    ].filter(Boolean).join('\n');
  } else if (found.woken.length) {
    finding = `Woke silent tab(s), but the connect still did not finish:\n${describe(found.woken)}`;
  } else {
    finding = `Every tab open before the connect answered the probe; the browser is likely too slow to finish it, as with many open tabs on a busy machine.`;
  }
  if (found && found.hung.length && found.woken.length) {
    finding += `\nWoken and left open:\n${describe(found.woken)}`;
  }
  if (found && found.opened.length) {
    finding += `\nOpened during the connect and silent, possibly only paused by it:\n${describe(found.opened)}`;
  }
  throw new Error(`${head} ${finding}\nFollow SKILL.md Resilient Connection.`);
}

module.exports = { connectBrowser };
