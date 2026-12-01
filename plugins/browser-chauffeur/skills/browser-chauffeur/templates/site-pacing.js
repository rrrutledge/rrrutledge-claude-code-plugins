// Site pacing - spaces out page loads on sites that answer a burst of them with
// a human-verification check.
//
// WHY: every Amazon "I am human" checkpoint seen in November 2026 followed a
// burst of back-to-back page loads (order-history scraping, the same tracking
// page reloaded, add-to-cart and checkout steps repeated); none followed a
// single page view. The check also blocks the session until the user clears it
// by hand, and the checkpoint tab left behind was the tab most often found hung.
//
// HOW: each paced site has one slot file shared by every Claude session. A
// navigation to that site reserves the next free slot under a short lock and
// waits until it comes up, so loads from all sessions together stay at least
// the site's gap apart. Two sessions scraping the same site at once is the case
// this matters most for: the site sees one combined stream, not two.
//
// WHAT IS PACED: page.goto, reload, goBack and goForward on every tab openTab
// opens, findTab returns, or a popup of either spawns. A load a click starts
// can't be held back once the click lands, so a script awaits
// waitForSiteSlot(url) before a click that loads a page on a paced site.
//
// LAYOUT: ~/.claude/browser-chauffeur/pacing/<site>.json holds {next}, the
// earliest time (ms) the next load may start.

const fs = require('fs');
const os = require('os');
const path = require('path');

// Site (matched with its subdomains) -> minimum ms between page loads.
const PACED_SITES = { 'amazon.com': 8000 };

const PACING_DIR = path.join(os.homedir(), '.claude', 'browser-chauffeur', 'pacing');
const LOCK_STALE_MS = 5000;

function pacedSite(url) {
  let host;
  try {
    host = new URL(url).hostname.toLowerCase();
  } catch {
    return null;
  }
  return Object.keys(PACED_SITES).find(site => host === site || host.endsWith(`.${site}`)) || null;
}

function sleepSync(ms) {
  Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);
}

// Run fn holding a lock directory. A lock older than LOCK_STALE_MS belongs to a
// process that died inside the few-millisecond critical section, so it is
// broken. Past the deadline fn runs unlocked: pacing is a courtesy to the site
// and must never stop a script.
function withLock(lockDir, fn) {
  const deadline = Date.now() + LOCK_STALE_MS;
  for (;;) {
    try {
      fs.mkdirSync(lockDir);
      break;
    } catch (e) {
      if (e.code !== 'EEXIST') return fn();
      try {
        if (Date.now() - fs.statSync(lockDir).mtimeMs > LOCK_STALE_MS) fs.rmdirSync(lockDir);
      } catch { /* released meanwhile */ }
      if (Date.now() > deadline) return fn();
      sleepSync(20);
    }
  }
  try {
    return fn();
  } finally {
    try { fs.rmdirSync(lockDir); } catch { /* already broken as stale */ }
  }
}

// Reserve the next load slot for url's site and wait for it. Returns the ms
// waited; 0 for a site that is not paced.
async function waitForSiteSlot(url) {
  const site = pacedSite(url);
  if (!site) return 0;
  const gap = PACED_SITES[site];
  let slot = Date.now();
  try {
    fs.mkdirSync(PACING_DIR, { recursive: true });
    const file = path.join(PACING_DIR, `${site}.json`);
    slot = withLock(`${file}.lock`, () => {
      let next = 0;
      try {
        next = Number(JSON.parse(fs.readFileSync(file, 'utf8')).next) || 0;
      } catch { /* first load, or unreadable */ }
      const at = Math.max(Date.now(), next);
      fs.writeFileSync(file, JSON.stringify({ next: at + gap }));
      return at;
    });
  } catch {
    return 0;
  }
  const wait = slot - Date.now();
  if (wait > 0) await new Promise(resolve => setTimeout(resolve, wait));
  return Math.max(wait, 0);
}

const paced = new WeakSet();

// Make page's own navigation methods wait for their site's slot. Idempotent.
function pacePage(page) {
  if (paced.has(page)) return page;
  paced.add(page);
  const wrap = (name, urlOf) => {
    const original = page[name].bind(page);
    page[name] = async (...args) => {
      await waitForSiteSlot(urlOf(args));
      return original(...args);
    };
  };
  wrap('goto', args => args[0]);
  for (const name of ['reload', 'goBack', 'goForward']) wrap(name, () => page.url());
  return page;
}

module.exports = { pacePage, waitForSiteSlot };
