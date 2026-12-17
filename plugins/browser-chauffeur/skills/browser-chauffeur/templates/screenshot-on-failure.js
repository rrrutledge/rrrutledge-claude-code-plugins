// Screenshot-on-failure - call from catch blocks so each failed attempt
// produces a screenshot for debugging. The screenshots help diagnose whether the failure
// was a login page, an overlay, a CAPTCHA, or something else.
//
// RECOMMENDED USAGE: Import this module instead of copying:
//
//   const { screenshotOnFailure } = require('browser-chauffeur-helpers');
//
// This ensures all scripts automatically get improvements when this module
// is updated.
//
// The browser is shared with other sessions, so only this script's own tabs are
// captured: each one it took with openTab or findTab, and their popups, one file
// per tab. A caller can name the tabs instead by passing { pages: () => [page] }.

const fs = require('fs');
const { drivenPages } = require('./tab-registry');

async function screenshotOnFailure(context, label) {
  // A real BrowserContext has newPage; a { pages } wrapper names its own tabs.
  const pages = typeof context.newPage === 'function'
    ? context.pages().filter(page => drivenPages.has(page))
    : context.pages();
  if (pages.length === 0) {
    console.log('  No diagnostic screenshot: no tab from openTab or findTab is open (none taken, or closed or disconnected)');
    return;
  }
  fs.mkdirSync('.tmp', { recursive: true });
  const stem = `.tmp/diag-${label}-${Date.now()}`;
  for (const [i, page] of pages.entries()) {
    const screenshotPath = `${stem}${i ? `-${i + 1}` : ''}.png`;
    // A failed capture is logged, never thrown: the caller is already handling an error.
    await page.screenshot({ path: screenshotPath }).then(
      () => console.log(`  Diagnostic screenshot: ${screenshotPath}`),
      e => console.log(`  No diagnostic screenshot: ${e.message}`));
  }
}

module.exports = { screenshotOnFailure };
