// Phone-readable screenshots of a long page, one image per section.
//
// A single full-page screenshot of a long form is unreadable on a phone: the
// image is as wide as the desktop window (often ~1900px), so the phone shrinks
// it to a fifth of its size and body text lands at ~3px, and a chat server
// that caps image height (8000px is common) shrinks a tall one further still.
// Zooming doesn't help, because the detail was never captured.
//
// This helper instead:
//   - lays the page out at a phone-like width (default 480 CSS px) at 2x
//     device pixels, so the page's own responsive layout applies and text is
//     captured sharp - a 960px-wide image shown across a ~390pt phone screen
//     puts 14px text at ~11pt;
//   - hides position: fixed / sticky elements, so a pinned header, logo bar,
//     or cookie banner never sits on top of a field;
//   - cuts the page into sections no taller than `maxHeight` CSS px, placing
//     each cut in a gap between content (never through a field or a line of
//     text) and, where one falls in the lower half of the window, just above a
//     heading, so each image tends to be one form section;
//   - restores the page's own width, device scale, and hidden elements after.
//
// RECOMMENDED USAGE: Import instead of copying:
//
//   const { capturePhoneSections } = require('browser-chauffeur-helpers');
//
//   const paths = await capturePhoneSections(page, '.tmp/staged-form');
//   // -> ['.tmp/staged-form-1.png', '.tmp/staged-form-2.png', ...]
//
// Options:
//   width     (default 480)  - layout width in CSS px.
//   scale     (default 2)    - device pixels per CSS px in the saved image.
//   maxHeight (default 1400) - tallest section in CSS px (2800px image at 2x).
//   selector  (optional)     - capture only the vertical span of the first
//                              element matching it (e.g. 'form'), instead of
//                              the whole page.

const fs = require('fs');
const { hideFixedAndStickyElements } = require('./fullpage-screenshot');

async function waitForLayoutStable(page, { maxAttempts = 20, pollMs = 150 } = {}) {
  let previous = -1;
  for (let attempt = 0; attempt < maxAttempts; attempt++) {
    await page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));
    const height = await page.evaluate(() => document.documentElement.scrollHeight);
    if (height === previous) return;
    previous = height;
    await new Promise(r => setTimeout(r, pollMs));
  }
}

// Returns the span to capture and the occupied content bands inside it, in
// document coordinates. A band is a merged run of visible leaf boxes (form
// controls, images, and any element holding its own text), so a gap between
// bands is a line no field or text crosses.
async function measureLayout(page, selector) {
  return page.evaluate((sel) => {
    const docTop = (r) => r.top + window.scrollY;
    let top = 0;
    let bottom = document.documentElement.scrollHeight;
    if (sel) {
      const root = document.querySelector(sel);
      if (!root) throw new Error(`capturePhoneSections: no element matches ${sel}`);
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
      if (r.width === 0 || r.height === 0) continue;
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
  }, selector || null);
}

// A label usually sits closer to its own field than to the field above it, so
// cutting only in gaps at least this tall (CSS px) keeps a label with its field.
const MIN_SECTION_GAP = 16;

// Picks section boundaries: each cut lands mid-gap between bands, preferring
// the gap just above a heading in the lower half of the window, otherwise the
// last gap of at least MIN_SECTION_GAP that fits, otherwise the last gap that
// fits. With no gap in the window (one huge block), it cuts at maxHeight.
function planSections({ top, bottom, bands, headings }, maxHeight) {
  const gaps = [];
  for (let i = 1; i < bands.length; i++) {
    if (bands[i][0] > bands[i - 1][1]) {
      gaps.push({ cut: Math.round((bands[i - 1][1] + bands[i][0]) / 2), next: bands[i][0], size: bands[i][0] - bands[i - 1][1] });
    }
  }
  const headingStarts = new Set(headings.map(Math.round));

  const sections = [];
  let start = top;
  while (start < bottom) {
    const limit = start + maxHeight;
    if (limit >= bottom) {
      sections.push([start, bottom]);
      break;
    }
    const fitting = gaps.filter(g => g.cut > start + maxHeight / 4 && g.cut <= limit);
    const beforeHeading = fitting.filter(g => g.cut > start + maxHeight / 2 && headingStarts.has(Math.round(g.next)));
    const wide = fitting.filter(g => g.size >= MIN_SECTION_GAP);
    const pick = beforeHeading[beforeHeading.length - 1] || wide[wide.length - 1] || fitting[fitting.length - 1];
    const end = pick ? pick.cut : limit;
    sections.push([start, end]);
    start = end;
  }
  return sections;
}

async function capturePhoneSections(page, outPrefix, opts = {}) {
  const { width = 480, scale = 2, maxHeight = 1400, selector } = opts;
  const cdp = await page.context().newCDPSession(page);
  const viewport = page.viewportSize();
  const scroll = await page.evaluate(() => ({ x: window.scrollX, y: window.scrollY }));
  let restoreFixed = null;
  const paths = [];
  try {
    await cdp.send('Emulation.setDeviceMetricsOverride', { width, height: 900, deviceScaleFactor: scale, mobile: false });
    await waitForLayoutStable(page);
    restoreFixed = await hideFixedAndStickyElements(page);
    await waitForLayoutStable(page);

    const sections = planSections(await measureLayout(page, selector), maxHeight);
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
    if (restoreFixed) await restoreFixed();
    await cdp.send('Emulation.clearDeviceMetricsOverride');
    await cdp.detach();
    // Clearing the override (and detaching the session) also drops
    // Playwright's own viewport emulation on a page from a context with
    // `viewport` set. Playwright skips re-sending an override it believes is
    // unchanged, so step the height by 1px and back to make it re-apply. A
    // page reached over connectOverCDP has no emulated viewport and needs none.
    if (viewport) {
      await page.setViewportSize({ width: viewport.width, height: viewport.height + 1 });
      await page.setViewportSize(viewport);
    }
    await page.evaluate(({ x, y }) => window.scrollTo(x, y), scroll);
  }
  return paths;
}

module.exports = { capturePhoneSections };
