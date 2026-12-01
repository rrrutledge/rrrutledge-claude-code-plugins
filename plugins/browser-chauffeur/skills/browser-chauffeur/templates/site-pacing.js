// Site pacing - spaces out page loads on sites that answer a burst of them with
// a human-verification check.
//
// WHY: a paced site answers a burst of back-to-back page loads with a human
// check, while a single page view passes. The check blocks the session until
// the user clears it by hand, and the checkpoint tab it leaves tends to hang
// and stall every session's connect.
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
const MAX_AHEAD_MS = 15 * 60 * 1000;

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

function pacedSite(url) {
  let host;
  try {
    host = new URL(url).hostname;
  } catch {
    return null;
  }
  return Object.keys(PACED_SITES).find(site => host === site || host.endsWith(`.${site}`)) || null;
}

// Reserve the next load slot for url's site and wait for it; a site that is
// not paced returns at once. The slot file is read and advanced under a lock
// directory. A lock older than LOCK_STALE_MS belongs to a process that died
// inside the few-millisecond critical section, so it is broken; past that same
// deadline the reservation runs unlocked, since pacing is a courtesy to the
// site and must never stop a script.
async function waitForSiteSlot(url) {
  const site = pacedSite(url);
  if (!site) return;
  const file = path.join(PACING_DIR, `${site}.json`);
  const lock = `${file}.lock`;
  let slot;
  try {
    fs.mkdirSync(PACING_DIR, { recursive: true });
    const deadline = Date.now() + LOCK_STALE_MS;
    let locked = false;
    while (!locked && Date.now() <= deadline) {
      try {
        fs.mkdirSync(lock);
        locked = true;
      } catch {
        // Taken, or on Windows still being removed by its last holder.
        try {
          if (Date.now() - fs.statSync(lock).mtimeMs > LOCK_STALE_MS) fs.rmdirSync(lock);
        } catch { /* released meanwhile */ }
        await sleep(20);
      }
    }
    try {
      let next = 0;
      try {
        next = Number(JSON.parse(fs.readFileSync(file, 'utf8')).next) || 0;
      } catch { /* first load, or unreadable */ }
      // A slot further ahead than any real queue reaches comes from a clock
      // step back or a corrupt file, so it restarts from now rather than
      // stalling every load on the site.
      if (next > Date.now() + MAX_AHEAD_MS) next = 0;
      slot = Math.max(Date.now(), next);
      fs.writeFileSync(file, JSON.stringify({ next: slot + PACED_SITES[site] }));
    } finally {
      if (locked) try { fs.rmdirSync(lock); } catch { /* already broken as stale */ }
    }
  } catch {
    return;
  }
  if (slot > Date.now()) await sleep(slot - Date.now());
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
  wrap('goto', args => {
    try { return new URL(args[0], page.url()).href; } catch { return args[0]; }
  });
  for (const name of ['reload', 'goBack', 'goForward']) wrap(name, () => page.url());
  return page;
}

module.exports = { pacePage, waitForSiteSlot };
