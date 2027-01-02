// Per-site rules for page loads: how far apart they are, whether the browser
// must say it is an agent, which pages mean the site wants the agent to stop,
// and which sites no automation may load at all.
//
// THE LIST: sites.json, keyed by domain and matched with its subdomains.
// chauffeur.py reads it too. Every field is optional:
//   gapMs              - minimum ms between page loads
//   requiresAgentLabel - the site's terms ask an agent to name itself in the
//                        user agent, so only the browser chauffeur.py launches
//                        with --site may load it
//   bansAutomation     - loading the site with automation can cost the user
//                        their account, so no browser chauffeur.py launches
//                        can reach it
//   except             - subdomains the entry leaves alone
//   checks, refusals   - {paths, text} that recognize the site's human check,
//                        and its page telling an agent to stay out; a path
//                        matches as a prefix, a text as a phrase on the page
//                        in any letter case
//
// PACING: a paced site answers a burst of back-to-back page loads with a human
// check, while a single page view passes. Each paced site has one slot file
// shared by every Claude session. A load reserves the next free slot under a
// short lock and waits until it comes up, so loads from all sessions together
// stay at least the gap apart: the site sees one combined stream.
//
// STOPPING: a check or refusal ends the run. The goto that met it throws, and
// so does every later load of that site in the same script. A refusal is also
// recorded for every session, since the site asked the agent itself to stay
// out; deleting the file named in the error lifts it.
//
// BANNED SITES: a load of one throws before it starts. A redirect or a click
// shows where it leads only as the tab sets out for it, and then fails as a name
// that doesn't resolve, which reads like an outage; so the reason is printed,
// and a covered load throws it in place of that error.
//
// WHAT IS COVERED: page.goto, reload, goBack and goForward on every tab openTab
// opens, findTab returns, or a popup of either spawns. A load a click starts
// can't be held back once the click lands, so a script awaits
// waitForSiteSlot(url) before a click that loads a page on a listed site. That
// load is inspected as it arrives, and the next covered load throws.
//
// LAYOUT: ~/.claude/browser-chauffeur/pacing/<site>.json holds {next}, the
// earliest time (ms) the next load may start; <site>.refused.json holds {url},
// the page that refused.

const fs = require('fs');
const os = require('os');
const path = require('path');
const { evalIn, withTimeout } = require('./cdp-session');
const SITES = require('./sites.json');

const PACING_DIR = path.join(os.homedir(), '.claude', 'browser-chauffeur', 'pacing');
const LOCK_STALE_MS = 5000;
const MAX_AHEAD_MS = 2 * 60 * 60 * 1000;
const INSPECT_TIMEOUT_MS = 10000;

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
const within = (host, domain) => host === domain || host.endsWith(`.${domain}`);

function listedSite(url) {
  let host;
  try {
    host = new URL(url).hostname.replace(/\.$/, '');
  } catch {
    return null;
  }
  return Object.keys(SITES).find(site =>
    within(host, site) && !(SITES[site].except || []).some(d => within(host, d))) || null;
}

const bannedMessage = site => `SITE BANS AUTOMATION: ${site} suspends accounts for automated use, so no browser a session drives may load it. ` +
  'Give the user the link to open in their own browser.';

// Sites this script has to stop loading, with the reason.
const halted = new Map();

function throwIfHalted(site) {
  if (SITES[site].bansAutomation) throw new Error(bannedMessage(site));
  if (halted.has(site)) throw new Error(halted.get(site));
  const file = path.join(PACING_DIR, `${site}.refused.json`);
  if (fs.existsSync(file)) {
    const { url } = JSON.parse(fs.readFileSync(file, 'utf8'));
    throw new Error(`SITE REFUSED AGENTS: ${site} told an agent to stay out, at ${url}, so no session loads it. ` +
      `Only the user can lift this, by having ${file} deleted.`);
  }
}

// Reserve the next load slot for url's site and wait for it; a site that is
// not paced returns at once, unless it bans automation. The slot file is read
// and advanced under a lock directory. A lock older than LOCK_STALE_MS belongs
// to a process that died inside the few-millisecond critical section, so it is
// broken; past that same deadline the reservation runs unlocked, since a pacing
// failure must never stop a script. A ban, a check, or a refusal does stop it, and throws.
async function waitForSiteSlot(url) {
  const site = listedSite(url);
  if (!site) return;
  throwIfHalted(site);
  const { gapMs } = SITES[site];
  if (!gapMs) return;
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
      fs.writeFileSync(file, JSON.stringify({ next: slot + gapMs }));
    } finally {
      if (locked) try { fs.rmdirSync(lock); } catch { /* already broken as stale */ }
    }
  } catch {
    return;
  }
  if (slot > Date.now()) await sleep(slot - Date.now());
  throwIfHalted(site);
}

async function userAgentOf(browser) {
  const session = await browser.newBrowserCDPSession();
  try {
    return (await session.send('Browser.getVersion')).userAgent;
  } finally {
    await session.detach().catch(() => {});
  }
}

async function requireAgentLabel(page, url) {
  const site = listedSite(url);
  if (!site || !SITES[site].requiresAgentLabel) return;
  if (/\bAgent\/\S/.test(await userAgentOf(page.context().browser()))) return;
  throw new Error(`UNLABELED BROWSER: ${site} asks agents to identify themselves, and this browser does not. ` +
    `Get the port of the one that does, and rerun with it:\n` +
    `  python "${path.join(__dirname, 'chauffeur.py').replace(/\\/g, '/')}" --site ${site}`);
}

// Page text over the page's own CDP session: after a reconnect, Playwright's
// page.evaluate can run inside an ad frame instead of the page.
async function pageText(page) {
  const session = await page.context().newCDPSession(page);
  try {
    return await evalIn(session, undefined, 'document.body ? document.body.innerText : ""');
  } finally {
    await session.detach().catch(() => {});
  }
}

// Halt the page's site when the page is its human check or its refusal.
async function inspectPage(page) {
  const url = page.url();
  const site = listedSite(url);
  if (!site) return;
  const { checks, refusals } = SITES[site];
  const { pathname } = new URL(url);
  // An unreadable page leaves the path to decide.
  const text = await withTimeout(pageText(page), INSPECT_TIMEOUT_MS, 'page text timed out').catch(() => '');
  const shows = signs => !!signs && ((signs.paths || []).some(p => pathname.startsWith(p)) ||
    (signs.text || []).some(t => text.toLowerCase().includes(t.toLowerCase())));
  if (shows(refusals)) {
    halted.set(site, `SITE REFUSED AGENTS: ${site} told the agent to stay out, at ${url}`);
    fs.mkdirSync(PACING_DIR, { recursive: true });
    fs.writeFileSync(path.join(PACING_DIR, `${site}.refused.json`), JSON.stringify({ url }));
  } else if (shows(checks)) {
    halted.set(site, `HUMAN CHECK: ${site} asked for a human, so this run loads nothing more there. ` +
      `Follow SKILL.md "A human check on a site that asks agents to identify themselves".`);
  } else {
    return;
  }
  // Printed here because a script whose last step is a click makes no later
  // load to throw from.
  console.error(halted.get(site));
}

const covered = new WeakSet();

// Make page's own navigation methods follow their site's rules. Idempotent.
function pacePage(page) {
  if (covered.has(page)) return page;
  covered.add(page);
  page.on('domcontentloaded', () => { inspectPage(page).catch(() => {}); });
  // The banned site a request takes the tab itself to, redirects included.
  const bannedSiteOf = request => {
    if (!request.isNavigationRequest() || request.frame() !== page.mainFrame()) return null;
    const site = listedSite(request.url());
    return site && SITES[site].bansAutomation ? site : null;
  };
  let bannedSite = null;  // where the load under way was headed
  page.on('request', request => {
    const site = bannedSiteOf(request);
    if (!site) return;
    bannedSite = site;
    console.error(bannedMessage(site));
  });
  // A popup sends its first requests before its opener's 'popup' event hands it
  // here. Playwright before 1.56 has no page.requests, and reports nothing.
  // bannedSite is left alone, since a later load may already be under way.
  (async () => (await page.requests()).map(bannedSiteOf).filter(Boolean)
    .forEach(site => console.error(bannedMessage(site))))().catch(() => {});
  const wrap = (name, urlOf) => {
    const original = page[name].bind(page);
    page[name] = async (...args) => {
      const url = urlOf(args);
      await requireAgentLabel(page, url);
      await waitForSiteSlot(url);
      bannedSite = null;
      let response;
      try {
        response = await original(...args);
      } finally {
        // Replaces the load's own error, or its success when the page it loaded
        // then sent the tab on by script.
        if (bannedSite) throwIfHalted(bannedSite);
      }
      await inspectPage(page);
      const site = listedSite(page.url());
      if (site) throwIfHalted(site);
      return response;
    };
  };
  wrap('goto', args => {
    try { return new URL(args[0], page.url()).href; } catch { return args[0]; }
  });
  for (const name of ['reload', 'goBack', 'goForward']) wrap(name, () => page.url());
  return page;
}

module.exports = { pacePage, waitForSiteSlot };
