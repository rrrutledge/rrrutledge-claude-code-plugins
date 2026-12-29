// withRedactions - hide sensitive values from a screenshot under a black box
// with a gray "redacted" label (a plain black box where the word doesn't fit).
//
//   await withRedactions(page, [{ text: '00012345' }, { selector: '.balance' }],
//     () => capturePhoneSections(page, '.tmp/account', { selector: 'form' }));
//
// The third argument is any screenshot call; its result is returned. The page
// is restored afterwards, whether or not the capture succeeds.
//
// Targets:
//   { text }     - every occurrence within a text node of the main document,
//                  boxing just that part; any run of whitespace matches any
//                  whitespace. A form control showing it is swapped for a copy
//                  of its value with that part boxed, and an <svg> drawing it
//                  is boxed whole.
//   { selector } - every match, boxed whole. An <option> boxes its <select>,
//                  anything in an <svg> boxes the <svg>, and a table row or
//                  section boxes its cells.
//
// It throws, and nothing is captured, when a target has no visible match. It
// throws after the capture when the page re-rendered so that a value may show;
// that image must not be sent.
//
// text does not find a value split across text nodes, inside shadow DOM or an
// iframe, or drawn by CSS, and a date or time field holds its value in another
// form than the screen shows, so target it with a selector. Read every image
// before sending it.
//
// The hidden content leaves the layout (display: none, or out of its text node)
// and a stand-in of its size takes its place, so nothing it would paint can
// show: a <bc-redaction> box, a <bc-value> copy for a form control, or a <td>
// for a table cell. The custom element names keep page CSS off the first two.

// Runs in the page. `verify` checks a finished capture instead of hiding.
// Returns a list of problems.
function redactPage({ targets, verify }) {
  const state = verify ? window.__bcRedactions : (window.__bcRedactions = []);
  if (!state) return ['the page was reloaded during the capture'];
  const texts = targets.map((t, index) => t.text && {
    index,
    pattern: new RegExp(t.text.trim().split(/\s+/).map(s => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('\\s+'), 'g'),
  }).filter(Boolean);
  const found = new Set();

  // Every match of every text target, with overlaps merged.
  function rangesIn(string, seen) {
    const ranges = [];
    for (const { index, pattern } of texts) {
      for (const match of string.matchAll(pattern)) {
        ranges.push([match.index, match.index + match[0].length]);
        if (seen) found.add(index);
      }
    }
    ranges.sort((a, b) => a[0] - b[0]);
    return ranges.reduce((merged, [start, end]) => {
      const last = merged[merged.length - 1];
      if (last && start < last[1]) last[1] = Math.max(last[1], end);
      else merged.push([start, end]);
      return merged;
    }, []);
  }

  const rectOf = (node) => {
    if (node.nodeType === Node.ELEMENT_NODE) return node.getBoundingClientRect();
    const range = document.createRange();
    range.selectNodeContents(node);
    return range.getBoundingClientRect();
  };
  const visible = (node) => {
    let host = node.nodeType === Node.ELEMENT_NODE ? node : node.parentElement;
    while (getComputedStyle(host).display === 'contents') host = host.parentElement;
    const r = rectOf(node);
    return r.width > 1 && r.height > 1 && host.checkVisibility({ opacityProperty: true, visibilityProperty: true });
  };
  const style = (el, rules) => {
    for (const [name, value] of Object.entries(rules)) el.style.setProperty(name, value, 'important');
  };
  const hidden = (node) => state.some(({ el }) => el && el.contains(node));

  function textNodes() {
    const skip = 'script, style, noscript, textarea, select, title, [data-bc-box]';
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    const nodes = [];
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      if (!node.parentElement.closest(skip) && !hidden(node)) nodes.push(node);
    }
    return nodes;
  }

  function shownValue(el) {
    if (el.tagName === 'SELECT') {
      return [...(el.multiple || el.size > 1 ? el.options : el.selectedOptions)].map(o => o.text).join('\n');
    }
    return /^(password|hidden|checkbox|radio|file|image|range|color)$/.test(el.type) ? '' : el.value || el.placeholder || '';
  }
  const controls = () => [...document.querySelectorAll('input, select, textarea')].filter(el => !hidden(el));

  const matchesOf = (selector) => [...document.querySelectorAll(selector)].flatMap(el => {
    if (el.matches('tr, thead, tbody, tfoot')) return [...el.querySelectorAll('td, th')];
    return [el.closest('svg, select') || el];
  }).filter(el => !el.matches('[data-bc-box]'));

  function fill(box, rect) {
    box.setAttribute('data-bc-box', '');
    if (rect.width > 1) style(box, { width: `min(${rect.width}px, 90vw)`, height: `${rect.height}px` });
    const size = rect.height > 1 ? Math.min(12, Math.floor(rect.height * 0.7)) : 12;
    style(box, {
      background: '#000', color: '#aaa', '-webkit-text-fill-color': '#aaa', 'box-sizing': 'border-box', padding: '0',
      border: '0', overflow: 'hidden', 'white-space': 'nowrap', 'text-align': 'center', 'text-indent': '0',
      font: `${Math.max(8, size)}px/${rect.height > 1 ? `${rect.height}px` : 'normal'} sans-serif`,
      'letter-spacing': 'normal', 'text-transform': 'none', 'text-shadow': 'none',
    });
    box.textContent = 'redacted';
    if (size < 6 || box.scrollWidth > box.clientWidth) box.textContent = '';
  }

  // Takes `el` out of the layout and puts a new element in its place.
  function standIn(el, tag) {
    const rect = el.getBoundingClientRect();
    const computed = getComputedStyle(el);
    const cell = computed.display === 'table-cell';
    const box = document.createElement(cell ? 'td' : tag);
    if (cell) Object.assign(box, { colSpan: el.colSpan, rowSpan: el.rowSpan });
    // Computed values, not used ones, so an `auto` margin follows a narrower page.
    const authored = el.computedStyleMap();
    for (const name of ['margin-top', 'margin-right', 'margin-bottom', 'margin-left', 'position', 'top', 'right',
      'bottom', 'left', 'float', 'opacity', 'vertical-align','flex-grow', 'flex-shrink', 'flex-basis', 'align-self',
      'justify-self', 'grid-row-start', 'grid-row-end', 'grid-column-start', 'grid-column-end']) {
      style(box, { [name]: String(authored.get(name)) });
    }
    if (computed.visibility === 'hidden') style(box, { visibility: 'hidden' });
    let display = /^inline/.test(computed.display) ? 'inline-block' : 'block';
    if (cell || computed.display === 'none') display = computed.display;
    style(box, { display });
    const attr = el.getAttribute('style');
    const shown = visible(el);
    el.parentNode.insertBefore(box, el);
    style(el, { display: 'none', transition: 'none' });
    state.push({ el, attr, box, shown });
    return { box, rect, computed };
  }

  // Boxes one range of a text node, leaving the text before it in that node.
  function boxText(node, start, end) {
    const match = node.splitText(start);
    const rest = match.splitText(end - start);
    const rect = rectOf(match);
    const box = document.createElement('bc-redaction');
    style(box, { display: 'inline-block', 'vertical-align': 'text-bottom' });
    match.replaceWith(box);
    fill(box, rect);
    state.push({ node, prefix: node.data, match, rest, box });
  }

  if (verify) {
    const problems = [];
    if (state.some(({ el, box }) => !box.isConnected || (el && getComputedStyle(el).display !== 'none'))) {
      problems.push('the page re-rendered during the capture');
    }
    // With the boxes gone, positional selectors count elements as the page does.
    state.forEach(({ box }) => box.remove());
    state.check(state.observer.takeRecords());
    const shows = (string, node) => rangesIn(string).length && visible(node);
    if (state.added || textNodes().some(n => shows(n.data, n)) || controls().some(el => shows(shownValue(el), el)) ||
      targets.some(t => t.selector && matchesOf(t.selector).some(el => !hidden(el) && visible(el)))) {
      problems.push('an uncovered match appeared during the capture');
    }
    return problems;
  }

  function boxWhole(el) {
    const { box, rect } = standIn(el, 'bc-redaction');
    fill(box, rect);
  }

  // Every selector is resolved before any stand-in shifts positions.
  targets.map(t => (t.selector ? matchesOf(t.selector) : [])).forEach((matches, index) => {
    for (const el of matches) {
      if (hidden(el)) {
        if (state.some(s => s.shown && s.el.contains(el))) found.add(index);
        continue;
      }
      if (visible(el)) found.add(index);
      boxWhole(el);
    }
  });
  // A value inside something a selector already boxed counts as found.
  for (const { el } of state.filter(s => s.shown)) {
    const inner = [el, ...el.querySelectorAll('input, select, textarea')].map(c => (c.value === undefined ? '' : shownValue(c)));
    rangesIn(`${el.textContent}\n${inner.join('\n')}`, true);
  }
  if (texts.length) {
    for (const el of controls()) {
      const value = shownValue(el);
      if (!rangesIn(value, visible(el)).length) continue;
      const { box, rect, computed } = standIn(el, 'bc-value');
      box.textContent = value;
      style(box, {
        width: `min(${rect.width}px, 90vw)`, 'min-height': `${rect.height}px`, 'box-sizing': 'border-box',
        border: '1px solid #888', padding: computed.padding, font: computed.font, 'white-space': 'pre-wrap',
        overflow: 'hidden',
      });
    }
    for (const node of textNodes()) {
      const svg = node.parentElement.closest('svg');
      if (!svg || hidden(svg) || !rangesIn(node.data, visible(node)).length) continue;
      boxWhole(svg);
    }
    for (const node of textNodes()) {
      // Back to front, so earlier offsets stay good.
      for (const [start, end] of rangesIn(node.data, visible(node)).reverse()) boxText(node, start, end);
    }
  }

  // Content the page adds during the capture, such as a phone-width summary, may
  // be gone again by the check, so it is matched as it arrives.
  state.check = (records) => {
    for (const record of records) {
      for (const node of record.type === 'characterData' ? [record.target] : record.addedNodes) {
        const element = node.nodeType === Node.ELEMENT_NODE ? node : node.parentElement;
        if (!node.isConnected || !element || hidden(node) || element.closest('[data-bc-box], bc-value, script, style, noscript')) continue;
        const values = [element, ...element.querySelectorAll('input, select, textarea')]
          .filter(c => c.matches('input, select, textarea')).map(shownValue);
        if (rangesIn(`${node.textContent}\n${values.join('\n')}`).length || targets.some(t => t.selector &&
          node === element && (element.matches(t.selector) || element.querySelector(t.selector)))) {
          state.added = true;
        }
      }
    }
  };
  state.observer = new MutationObserver(state.check);
  state.observer.observe(document.body, { subtree: true, childList: true, characterData: true });

  // A text target is named by position, so its value stays out of logs.
  return targets.map((t, i) => !found.has(i) &&
    `${t.selector ? `selector ${t.selector}` : `text target ${i + 1}`} has no visible match`).filter(Boolean);
}

// Runs in the page. Undoes in reverse, so a text node split more than once is
// joined back into the page's own original node, which its framework may hold.
function restorePage() {
  const state = window.__bcRedactions || [];
  delete window.__bcRedactions;
  if (state.observer) state.observer.disconnect();
  for (const { el, attr, node, prefix, match, rest, box } of state.reverse()) {
    if (el) {
      // Set before removing: Chromium can leave style="" behind when the
      // attribute was only ever written through el.style. cssText restores the
      // style on a page whose policy blocks setAttribute.
      el.style.cssText = attr || '';
      el.setAttribute('style', attr || '');
      if (attr == null) el.removeAttribute('style');
    } else {
      // When the page rewrote the node during the capture, its new text stands.
      if (node.data === prefix) node.data += match.data + rest.data;
      rest.remove();
    }
    box.remove();
  }
}

async function withRedactions(page, targets, capture) {
  const usable = (s) => typeof s === 'string' && s.trim() !== '';
  if (!targets.length || targets.some(t => !usable(t.text) && !usable(t.selector))) {
    throw new Error('withRedactions: each target needs a non-empty text or selector string');
  }
  await page.evaluate(restorePage);
  try {
    const problems = await page.evaluate(redactPage, { targets });
    if (problems.length) throw new Error(`withRedactions: nothing captured - ${problems.join('; ')}`);
    const result = await capture();
    const after = await page.evaluate(redactPage, { targets, verify: true });
    if (after.length) throw new Error(`withRedactions: do not send this capture - ${after.join('; ')}`);
    return result;
  } finally {
    await page.evaluate(restorePage).catch(() => {});
  }
}

module.exports = { withRedactions };
