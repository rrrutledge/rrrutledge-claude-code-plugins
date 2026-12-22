/**
 * read-tab.js - print the text of open tabs over each tab's own WebSocket.
 *
 * It reads a tab while connectOverCDP stalls on some other target, and it only
 * reads: the tab is left open and unchanged.
 *
 * Usage:
 *   node read-tab.js --cdp-port=<port> --url-contains=<substring>
 *
 * Prints TAB (title and URL) and the page's text for every page tab whose URL
 * contains the substring. Exits 1 when no tab matches (listing the open tab
 * URLs) or when a matching tab cannot be read.
 */

const { CDPSession, httpJson, evalIn, withTimeout } = require('./cdp-session');

const READ_TIMEOUT_MS = 15000;

const arg = name => (process.argv.find(a => a.startsWith(`--${name}=`)) || '').slice(name.length + 3);

async function readText(target) {
  const session = new CDPSession(target.webSocketDebuggerUrl);
  try {
    return await withTimeout(
      session.ready.then(() => evalIn(session, undefined, 'document.body ? document.body.innerText : ""')),
      READ_TIMEOUT_MS,
      `no answer within ${READ_TIMEOUT_MS}ms`,
    );
  } finally {
    session.close();
  }
}

async function main() {
  const port = arg('cdp-port');
  const part = arg('url-contains');
  if (!port || !part) throw new Error('Usage: node read-tab.js --cdp-port=<port> --url-contains=<substring>');

  const pages = (await httpJson(`http://localhost:${port}/json`)).filter(t => t.type === 'page');
  const matches = pages.filter(t => t.url.includes(part));
  if (!matches.length) {
    console.log(`NO MATCHING TAB. Open tabs:\n${pages.map(t => `  ${t.url}`).join('\n')}`);
    process.exitCode = 1;
  }
  for (const t of matches) {
    console.log(`TAB: ${t.title} ${t.url}`);
    try {
      console.log(await readText(t));
    } catch (e) {
      console.log(`UNREADABLE: ${e.message}`);
      process.exitCode = 1;
    }
  }
}

main().catch(e => {
  console.error(e.message);
  process.exitCode = 1;
});
