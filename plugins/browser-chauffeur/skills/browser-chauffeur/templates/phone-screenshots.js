// Phone-readable screenshots of a long page, one image per section.
//
// A single full-page screenshot of a long form is unreadable on a phone: the
// image is as wide as the desktop window (often ~1900px), so the phone shrinks
// it to a fifth of its size and body text lands at ~3px, and a chat server
// that caps image height (8000px is common) shrinks a tall one further still.
// Zooming doesn't help, because the detail was never captured.
//
// This helper instead:
//   - lays the page out at a phone-like width (480 CSS px) at 2x device
//     pixels, so the page's own responsive layout applies and text is
//     captured sharp - a 960px-wide image shown across a ~390pt phone screen
//     puts 14px text at ~11pt;
//   - hides position: fixed / sticky elements, so a pinned header, logo bar,
//     or cookie banner never sits on top of a field - except a dialog, which
//     may hold the form itself;
//   - cuts the page into sections no taller than 1400 CSS px, placing each
//     cut in a gap between content (never through a field or a line of text)
//     and, where one falls in the lower half of the window, just above a
//     heading, so each image tends to be one form section;
//   - restores the page's own width, device scale, and hidden elements after.
//
// It captures the main document only: a form inside an iframe or inside an
// inner scrolling pane is cut off, so point the page at the iframe's src or
// capture such a pane another way. A form in a fixed dialog on a scrolled page
// may also come out offset.
//
// Each run first deletes the images an earlier run left at the same prefix.
//
// RECOMMENDED USAGE: Import instead of copying:
//
//   const { capturePhoneSections } = require('browser-chauffeur-helpers');
//
//   const paths = await capturePhoneSections(page, '.tmp/staged-form', { selector: 'form' });
//   // -> ['.tmp/staged-form-1.png', '.tmp/staged-form-2.png', ...]
//
// Options:
//   selector (optional) - capture only the vertical span of the element
//                         matching it that holds the most form controls (so
//                         'form' finds the page's main form over a search box),
//                         instead of the whole page.

const fs = require('fs');
const path = require('path');
const { hideFixedAndStickyElements } = require('./fullpage-screenshot');

const WIDTH = 480;
const SCALE = 2;
const MAX_HEIGHT = 1400;
const CONTROLS = 'input, select, textarea';
const DIALOGS = 'dialog, [role="dialog"], [aria-modal="true"]';

// A label usually sits closer to its own field than to the field above it, so
// cutting only in gaps at least this tall (CSS px) keeps a label with its field.
const MIN_SECTION_GAP = 16;

async function waitForLayoutStable(page) {
  let previous = -1;
  for (let attempt = 0; attempt < 20; attempt++) {
    await page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));
    const height = await page.evaluate(() => document.documentElement.scrollHeight);
    if (height === previous) return;
    previous = height;
    await new Promise(r => setTimeout(r, 150));
  }
}

// Returns the span to capture and the occupied content bands inside it, in
// document coordinates. A band is a merged run of visible leaf boxes (form
// controls, images, and any element holding its own text), so a gap between
// bands is a line no field or text crosses. A box taller than a section (a
// background image, a container with a stray text node) is left out, since it
// would merge everything beside it into one band with no gap to cut in.
async function measureLayout(page, selector) {
  return page.evaluate(({ sel, controls, maxHeight }) => {
    const docTop = (r) => r.top + window.scrollY;
    let top = 0;
    let bottom = document.documentElement.scrollHeight;
    if (sel) {
      const matches = [...document.querySelectorAll(sel)];
      if (!matches.length) throw new Error(`capturePhoneSections: no element matches ${sel}`);
      const root = matches.reduce((best, el) =>
        el.querySelectorAll(controls).length > best.querySelectorAll(controls).length ? el : best);
      const r = root.getBoundingClientRect();
      top = Math.max(0, Math.floor(docTop(r)));
      bottom = Math.ceil(docTop(r) + r.height);
    }

    const LEAF_TAGS = new Set(['INPUT', 'SELECT', 'TEXTAREA', 'BUTTON', 'IMG', 'SVG', 'CANVAS', 'VIDEO', 'IFRAME', 'LABEL']);
    const HEADING = /^(H[1-6]|LEGEND)$/;
    const boxes = [];
    const headings = [];
    for (const el of document.querySelectorAll('body *')) {
      const ownText = [...el.childNodes].some(n => n.nodeType === Node.TEXT_NODE && n.textContent.trim());
      const isHeading = HEADING.test(el.tagName);
      if (!ownText && !isHeading && !LEAF_TAGS.has(el.tagName.toUpperCase())) continue;
      const r = el.getBoundingClientRect();
      if (r.width <= 1 || r.height <= 1 || r.height > maxHeight) continue;
      const style = getComputedStyle(el);
      if (style.visibility === 'hidden' || style.display === 'none') continue;
      const box = [docTop(r), docTop(r) + r.height];
      if (box[1] <= top || box[0] >= bottom) continue;
      boxes.push(box);
      if (isHeading) headings.push(box[0]);
    }

    boxes.sort((a, b) => a[0] - b[0]);
    const bands = [];
    for (const [s, e] of boxes) {
      const last = bands[bands.length - 1];
      if (last && s <= last[1] + 2) last[1] = Math.max(last[1], e);
      else bands.push([s, e]);
    }
    return { top, bottom, bands, headings };
  }, { sel: selector || null, controls: CONTROLS, maxHeight: MAX_HEIGHT });
}

// Picks section boundaries: each cut lands mid-gap between bands, preferring
// the gap just above a heading in the lower half of the window, otherwise the
// last gap of at least MIN_SECTION_GAP that fits, otherwise the last gap that
// fits. With no gap in the window (one huge block), it cuts at MAX_HEIGHT.
function planSections({ top, bottom, bands, headings }) {
  const gaps = [];
  for (let i = 1; i < bands.length; i++) {
    if (bands[i][0] > bands[i - 1][1]) {
      gaps.push({
        cut: Math.round((bands[i - 1][1] + bands[i][0]) / 2),
        size: bands[i][0] - bands[i - 1][1],
        beforeHeading: headings.some(h => h >= bands[i][0] - 1 && h <= bands[i][0] + 8),
      });
    }
  }

  const sections = [];
  let start = top;
  while (start < bottom) {
    const limit = start + MAX_HEIGHT;
    if (limit >= bottom) {
      sections.push([start, bottom]);
      break;
    }
    const fitting = gaps.filter(g => g.cut > start + MAX_HEIGHT / 4 && g.cut <= limit);
    const beforeHeading = fitting.filter(g => g.cut > start + MAX_HEIGHT / 2 && g.beforeHeading);
    const wide = fitting.filter(g => g.size >= MIN_SECTION_GAP);
    const pick = beforeHeading[beforeHeading.length - 1] || wide[wide.length - 1] || fitting[fitting.length - 1];
    const end = pick ? pick.cut : limit;
    sections.push([start, end]);
    start = end;
  }
  return sections;
}

function clearOldImages(outPrefix) {
  const dir = path.dirname(outPrefix);
  const base = path.basename(outPrefix);
  fs.mkdirSync(dir, { recursive: true });
  for (const name of fs.readdirSync(dir)) {
    if (name.startsWith(`${base}-`) && /^\d+\.png$/.test(name.slice(base.length + 1))) {
      fs.unlinkSync(path.join(dir, name));
    }
  }
}

async function capturePhoneSections(page, outPrefix, opts = {}) {
  clearOldImages(outPrefix);
  const cdp = await page.context().newCDPSession(page);
  const viewport = page.viewportSize();
  const scroll = await page.evaluate(() => ({ x: window.scrollX, y: window.scrollY }));
  let restoreFixed = null;
  const paths = [];
  try {
    await cdp.send('Emulation.setDeviceMetricsOverride', { width: WIDTH, height: 900, deviceScaleFactor: SCALE, mobile: false });
    await waitForLayoutStable(page);
    restoreFixed = await hideFixedAndStickyElements(page, DIALOGS);
    // A style change can take a frame or two to reach the compositor (see
    // waitForPaintStable in fullpage-screenshot.js), and the first section
    // would show the header. Playwright's own page.screenshot re-applies its
    // viewport, so the same check runs here through this CDP session.
    let previous = null;
    for (let attempt = 0; attempt < 5; attempt++) {
      const { data } = await cdp.send('Page.captureScreenshot', { format: 'png' });
      if (data === previous) break;
      previous = data;
      await new Promise(r => setTimeout(r, 150));
    }

    const layout = await measureLayout(page, opts.selector);
    if (layout.bottom <= layout.top) {
      throw new Error(`capturePhoneSections: ${opts.selector || 'the page'} has no height to capture`);
    }
    const sections = planSections(layout);
    // A page with a fixed minimum width overflows the phone width; capture
    // its full width rather than drop the fields past 480px.
    const width = Math.max(WIDTH, await page.evaluate(() => document.documentElement.scrollWidth));
    for (let i = 0; i < sections.length; i++) {
      const [y, end] = sections[i];
      const { data } = await cdp.send('Page.captureScreenshot', {
        format: 'png',
        captureBeyondViewport: true,
        clip: { x: 0, y, width, height: end - y, scale: 1 },
      });
      const outPath = `${outPrefix}-${i + 1}.png`;
      fs.writeFileSync(outPath, Buffer.from(data, 'base64'));
      paths.push(outPath);
    }
  } finally {
    // Each step runs even when an earlier one throws (the page navigated
    // away mid-capture), so the user's tab never stays at phone width, and
    // the capture's own error is the one that surfaces.
    const cleanup = [
      () => restoreFixed && restoreFixed(),
      () => cdp.send('Emulation.clearDeviceMetricsOverride'),
      () => cdp.detach(),
      // Clearing the override (and detaching the session) also drops
      // Playwright's own viewport emulation on a page from a context with
      // `viewport` set. Playwright skips re-sending an override it believes
      // is unchanged, so step the height by 1px and back to make it
      // re-apply. A page reached over connectOverCDP has no emulated
      // viewport and needs none.
      async () => {
        if (!viewport) return;
        await page.setViewportSize({ width: viewport.width, height: viewport.height + 1 });
        await page.setViewportSize(viewport);
      },
      () => page.evaluate(({ x, y }) => window.scrollTo(x, y), scroll),
    ];
    for (const step of cleanup) {
      try { await step(); } catch (err) { console.error(`capturePhoneSections cleanup: ${err.message}`); }
    }
  }
  return paths;
}

module.exports = { capturePhoneSections };
