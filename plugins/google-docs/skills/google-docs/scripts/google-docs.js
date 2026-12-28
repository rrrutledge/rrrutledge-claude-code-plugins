// Read and edit a Google Doc's content via the official `googleapis` Docs v1 client (OAuth path -
// see google-docs-oauth.js). Built for a board-secretary sensitive-docs tracking table, but generic
// to any doc. SKILL.md lists every command and what it does; a function's comment covers how it
// does it where the Docs API makes that non-obvious.
//
// A doc is always fetched with includeTabsContent=true, which moves each tab's body to
// tabs[].documentTab.body (doc.body is then empty), and every range and location in a batchUpdate
// carries the resolved tab's tabId.
//
// Text style: a cell or paragraph write copies the text style of the text it replaces or follows
// onto the new text. The Docs API gives inserted text the style of the paragraph mark (or character)
// it lands next to, and a cell's mark often lacks the run-level style its text carried, so without the copy, new text comes out in the
// mark's style. --bold sets bold on top of the copied style and changes nothing else.
// replaceAllText already keeps the style of the text it replaces, so --replace-all needs no copy.
//
// Plain rows/bullets are inserted as plain text (no hyperlinks) via --append-rows/--set-cell-bullets;
// use --set-cell-link when the cell should show short clickable text instead of a bare URL. One row
// is appended and re-fetched at a time: within a row, cells are filled rightmost-column-first so an
// earlier insertText in the same batchUpdate never shifts the not-yet-filled cells' indices (Docs API
// applies a batch's requests in order, each seeing the previous requests' edits).
//
// Every read/write below goes through the official `googleapis` Docs v1 resource's typed
// documents.get/documents.batchUpdate methods - never a hand-built REST URL. The index-math (finding
// a cell's start/end, clearing a cell down to one empty paragraph, rightmost-first ordering within a
// batch) is inherent to the Docs API's structural editing model itself; no client library abstracts
// that part away, since it's business logic, not transport.

const fs = require('fs');

const { google } = require('googleapis');
const { getAuthedClient } = require('./google-docs-oauth');

const args = Object.fromEntries(
  process.argv.slice(2).map(a => {
    const m = a.match(/^--([^=]+)(?:=(.*))?$/);
    return m ? [m[1], m[2] ?? true] : [a, true];
  })
);

function flattenTabs(tabs, depth = 0, out = []) {
  for (const tab of tabs || []) {
    out.push({ tab, depth });
    flattenTabs(tab.childTabs, depth + 1, out);
  }
  return out;
}

// Fetches the doc with every tab's content and resolves the tab a command acts on: --tab matches a
// tab id first, then a title; no --tab means the first tab.
async function loadDoc(ctx) {
  const res = await ctx.docs.documents.get({ documentId: ctx.docId, includeTabsContent: true });
  const tabs = flattenTabs(res.data.tabs);
  let entry = tabs[0];
  if (ctx.tab) {
    const byTitle = tabs.filter(t => t.tab.tabProperties.title === ctx.tab);
    if (byTitle.length > 1) throw new Error(`${byTitle.length} tabs are titled "${ctx.tab}" - pass a tab id: ${byTitle.map(t => t.tab.tabProperties.tabId).join(', ')}`);
    entry = tabs.find(t => t.tab.tabProperties.tabId === ctx.tab) || byTitle[0];
    if (!entry) throw new Error(`No tab "${ctx.tab}" - tabs: ${tabs.map(t => `${t.tab.tabProperties.tabId} "${t.tab.tabProperties.title}"`).join(', ')}`);
  }
  return {
    revisionId: res.data.revisionId,
    tabs,
    tabId: entry.tab.tabProperties.tabId,
    content: entry.tab.documentTab.body.content,
  };
}

async function batchUpdate(ctx, requests, revisionId) {
  const requestBody = { requests };
  if (revisionId) requestBody.writeControl = { requiredRevisionId: revisionId };
  return ctx.docs.documents.batchUpdate({ documentId: ctx.docId, requestBody });
}

const span = (tabId, startIndex, endIndex) => ({ startIndex, endIndex, tabId });

// Depth-first walk of a StructuralElement list, yielding every `table` element found (so a table
// nested in e.g. a tableOfContents body is still found alongside top-level ones).
function findTables(elements) {
  const out = [];
  for (const el of elements || []) {
    if (el.table) out.push(el);
    if (el.tableOfContents) out.push(...findTables(el.tableOfContents.content));
  }
  return out;
}

function getTable(d, tableIndex) {
  const tables = findTables(d.content);
  const tableEl = tables[tableIndex];
  if (!tableEl) throw new Error(`No table at index ${tableIndex} (tab has ${tables.length} table(s))`);
  return tableEl;
}

function getCell(d, tableIndex, rowIndex, colIndex) {
  const row = getTable(d, tableIndex).table.tableRows[rowIndex];
  if (!row) throw new Error(`No row at index ${rowIndex}`);
  const cell = row.tableCells[colIndex];
  if (!cell) throw new Error(`No column at index ${colIndex}`);
  return cell;
}

// A text run's style, minus a hyperlink and the blue underline Docs paints on one, so text styled
// from a linked label comes out as plain text.
function copyableStyle(textStyle) {
  const style = { ...(textStyle || {}) };
  if (style.link) {
    delete style.link;
    delete style.underline;
    delete style.foregroundColor;
  }
  return style;
}

function textRuns(content) {
  const runs = [];
  for (const el of content || []) {
    for (const e of el.paragraph?.elements || []) if (e.textRun && e.textRun.content.trim()) runs.push(e.textRun);
  }
  return runs;
}

// The style new text in a cell takes: the cell's own first text run, else (for a body row) the
// nearest body-row cell with text in the same column, rows above first so a fresh appended row
// matches the row above it. Header row 0 styles itself alone, since a header row is often styled
// apart from the body: an empty header cell takes its own paragraph mark's style, and a body cell
// with no body-row text to copy takes the named-style default.
function cellStyle(table, rowIndex, colIndex) {
  const rows = table.tableRows;
  const order = [rowIndex];
  if (rowIndex > 0) {
    for (let r = rowIndex - 1; r >= 1; r--) order.push(r);
    for (let r = rowIndex + 1; r < rows.length; r++) order.push(r);
  }
  for (const r of order) {
    const run = textRuns(rows[r]?.tableCells[colIndex]?.content)[0];
    if (run) return copyableStyle(run.textStyle);
  }
  if (rowIndex > 0) return {};
  const content = rows[0].tableCells[colIndex].content;
  const mark = content[content.length - 1].paragraph?.elements.at(-1)?.textRun;
  return copyableStyle(mark?.textStyle);
}

// fields '*' sets the range to exactly this style: anything the style leaves out reverts to the
// paragraph's named style, so the new text matches the copied run and carries no stray overrides.
const styleRequest = (range, textStyle) => ({ updateTextStyle: { range, textStyle, fields: '*' } });

async function appendRow(ctx, tableIndex, rowValues) {
  const d = await loadDoc(ctx);
  const tableEl = getTable(d, tableIndex);
  const columnCount = tableEl.table.columns;
  if (rowValues.length !== columnCount) {
    throw new Error(`Row has ${rowValues.length} cells but table has ${columnCount} columns: ${JSON.stringify(rowValues)}`);
  }
  const lastRowIndex = tableEl.table.tableRows.length - 1;

  // 1. Insert one empty row below the current last row.
  await batchUpdate(ctx, [{
    insertTableRow: {
      tableCellLocation: {
        tableStartLocation: { index: tableEl.startIndex, tabId: d.tabId },
        rowIndex: lastRowIndex,
        columnIndex: 0,
      },
      insertBelow: true,
    },
  }]);

  // 2. Re-fetch to find the new (empty) row's real cell start indices.
  const d2 = await loadDoc(ctx);
  const table2 = getTable(d2, tableIndex).table;
  const newRowIndex = table2.tableRows.length - 1;
  const newRow = table2.tableRows[newRowIndex];

  // 3. Fill cells rightmost-first so each insertText's target index is still valid when it runs -
  // an insert only shifts indices strictly after it, and we've already handled everything after the
  // cell we're about to fill. Each cell's style comes from cellStyle.
  const requests = [];
  for (let col = newRow.tableCells.length - 1; col >= 0; col--) {
    const text = String(rowValues[col] ?? '');
    const insertAt = newRow.tableCells[col].content[0].startIndex;
    if (text) requests.push({ insertText: { location: { index: insertAt, tabId: d2.tabId }, text } });
    requests.push(styleRequest(span(d2.tabId, insertAt, insertAt + text.length + 1), cellStyle(table2, newRowIndex, col)));
  }
  await batchUpdate(ctx, requests);
}

async function deleteRows(ctx, tableIndex, rowIndices) {
  // One deletion per batchUpdate call, re-fetching in between. A single batch with many
  // deleteTableRow requests was observed to silently drop the last request (the highest original
  // row index went undeleted with no error) - re-fetching each time costs more round-trips but is
  // the same safe pattern appendRow already uses, and it's been reliable where the batched form wasn't.
  const sorted = [...rowIndices].sort((a, b) => b - a);
  for (const rowIndex of sorted) {
    const d = await loadDoc(ctx);
    const tableEl = getTable(d, tableIndex);
    await batchUpdate(ctx, [{
      deleteTableRow: {
        tableCellLocation: {
          tableStartLocation: { index: tableEl.startIndex, tabId: d.tabId },
          rowIndex,
          columnIndex: 0,
        },
      },
    }]);
  }
}

// Clears a cell down to the one trailing paragraph mark a cell must keep, then replaces its content
// with `text` in the style of the text it replaces, then runs any extra requests built from the new
// text's range. The style covers the cell's paragraph mark too, so text typed into the cell later
// matches.
async function rewriteCell(ctx, tableIndex, rowIndex, colIndex, text, extra = () => []) {
  const d = await loadDoc(ctx);
  const cell = getCell(d, tableIndex, rowIndex, colIndex);
  const style = cellStyle(getTable(d, tableIndex).table, rowIndex, colIndex);
  const startIndex = cell.content[0].startIndex;
  const endIndex = cell.content[cell.content.length - 1].endIndex;
  const clear = endIndex - startIndex > 1;
  if (clear) {
    await batchUpdate(ctx, [{ deleteContentRange: { range: span(d.tabId, startIndex, endIndex - 1) } }], d.revisionId);
  }
  await batchUpdate(ctx, [
    { insertText: { location: { index: startIndex, tabId: d.tabId }, text } },
    styleRequest(span(d.tabId, startIndex, startIndex + text.length + 1), style),
    ...extra(span(d.tabId, startIndex, startIndex + text.length)),
  ], clear ? undefined : d.revisionId);
}

async function setCellBullets(ctx, tableIndex, rowIndex, colIndex, items) {
  // Text placed right before the cell's one remaining (empty) paragraph's newline turns that newline
  // into the last item's terminator, rather than leaving a trailing empty paragraph after it. The
  // bullet range takes in that final mark so an empty last item is bulleted too.
  await rewriteCell(ctx, tableIndex, rowIndex, colIndex, items.join('\n'), range => [{
    createParagraphBullets: { range: { ...range, endIndex: range.endIndex + 1 }, bulletPreset: 'BULLET_DISC_CIRCLE_SQUARE' },
  }]);
}

async function setCellLink(ctx, tableIndex, rowIndex, colIndex, text, url) {
  // Strip any bullet the paragraph carried from a prior --set-cell-bullets call - a single-line
  // link cell should never render as a one-item bulleted list.
  await rewriteCell(ctx, tableIndex, rowIndex, colIndex, text, range => [
    { updateTextStyle: { range, textStyle: { link: { url } }, fields: 'link' } },
    { deleteParagraphBullets: { range } },
  ]);
}

async function setCellText(ctx, tableIndex, rowIndex, colIndex, text, bold) {
  await rewriteCell(ctx, tableIndex, rowIndex, colIndex, text, range => (bold
    ? [{ updateTextStyle: { range, textStyle: { bold: true }, fields: 'bold' } }]
    : []));
}

const LINK_FIELDS = ['link', 'underline', 'foregroundColor'];
const STYLE_FIELDS = ['bold', 'italic', 'strikethrough', 'smallCaps', 'fontSize', 'weightedFontFamily', 'backgroundColor', 'baselineOffset', ...LINK_FIELDS];

// Sets every text run in each target cell, paragraph marks included, to the text style of the first
// text run in the same row's `fromCol` cell. A linked run keeps its link and the link's underline and
// color. Rows whose source cell has no text are skipped and returned, since there is no style there
// to copy. Repairs a cell whose text drifted from its neighbors' style.
async function copyCellStyle(ctx, tableIndex, colIndex, fromCol, rowIndices) {
  const d = await loadDoc(ctx);
  const table = getTable(d, tableIndex).table;
  const rows = rowIndices || table.tableRows.map((_, r) => r);
  const requests = [];
  const skipped = [];
  for (const r of rows) {
    const source = textRuns(getCell(d, tableIndex, r, fromCol).content)[0];
    if (!source) { skipped.push(r); continue; }
    const style = copyableStyle(source.textStyle);
    for (const el of getCell(d, tableIndex, r, colIndex).content) {
      for (const e of el.paragraph?.elements || []) {
        if (!e.textRun) continue;
        const fields = e.textRun.textStyle?.link ? STYLE_FIELDS.filter(f => !LINK_FIELDS.includes(f)) : STYLE_FIELDS;
        requests.push({ updateTextStyle: { range: span(d.tabId, e.startIndex, e.endIndex), textStyle: style, fields: fields.join(',') } });
      }
    }
  }
  if (requests.length) await batchUpdate(ctx, requests, d.revisionId);
  return { restyled: rows.length - skipped.length, skipped };
}

const paragraphText = p => p.elements.map(e => (e.textRun ? e.textRun.content : '')).join('');

// Flattens a body into paragraph records (element, start/end index, text, and the content list - tab
// body or table cell - holding it with its position there), descending into table cells. `where`
// labels table cells so the reader can print which cell a paragraph sits in.
function collectParagraphs(content, out, where) {
  let tableNo = 0;
  for (const [i, el] of (content || []).entries()) {
    if (el.paragraph) {
      out.push({ el, list: content, i, start: el.startIndex, end: el.endIndex, text: paragraphText(el.paragraph), where });
    } else if (el.table) {
      const t = tableNo++;
      el.table.tableRows.forEach((row, r) => row.tableCells.forEach((cell, c) => {
        collectParagraphs(cell.content, out, `table ${t} row ${r} col ${c}`);
      }));
    }
  }
  return out;
}

// The first paragraph starting with `match`, with `following` holding it and every paragraph after
// it in reading order.
function findParagraph(d, match) {
  const paras = collectParagraphs(d.content, [], null);
  const n = paras.findIndex(p => p.text.startsWith(match));
  if (n < 0) throw new Error(`No paragraph starts with: ${match}`);
  return { ...paras[n], following: paras.slice(n) };
}

function listTabs(d) {
  return d.tabs.map(({ tab, depth }) => `${'  '.repeat(depth)}${tab.tabProperties.tabId}  ${tab.tabProperties.title}`).join('\n');
}

async function readDoc(ctx) {
  const d = await loadDoc(ctx);
  const lines = [`revisionId: ${d.revisionId}`];
  if (d.tabs.length > 1) lines.push(`tab: ${d.tabId} (doc has ${d.tabs.length} tabs - --list-tabs)`);
  for (const p of collectParagraphs(d.content, [], null)) {
    const text = p.text.replace(/\n$/, '');
    lines.push(p.where ? `[${p.where}] ${text}` : text);
  }
  return lines.join('\n');
}

function describeStyle(s) {
  const parts = [];
  if (s.weightedFontFamily) parts.push(s.weightedFontFamily.fontFamily);
  if (s.fontSize) parts.push(`${s.fontSize.magnitude}${s.fontSize.unit === 'PT' ? 'pt' : s.fontSize.unit}`);
  for (const flag of ['bold', 'italic', 'underline', 'strikethrough', 'smallCaps']) if (s[flag]) parts.push(flag);
  const rgb = s.foregroundColor?.color?.rgbColor;
  if (rgb) parts.push('#' + ['red', 'green', 'blue'].map(k => Math.round((rgb[k] || 0) * 255).toString(16).padStart(2, '0')).join(''));
  if (s.link) parts.push(`link ${s.link.url || s.link.headingId || s.link.bookmarkId || ''}`.trim());
  return parts.length ? parts.join(', ') : 'named-style default';
}

function describeParagraph(el) {
  const lines = [`  ${el.paragraph.paragraphStyle.namedStyleType}${el.paragraph.bullet ? ', bulleted' : ''}`];
  for (const e of el.paragraph.elements) {
    if (!e.textRun) continue;
    const t = e.textRun.content === '\n' ? '(paragraph mark)' : JSON.stringify(e.textRun.content.replace(/\n$/, '').slice(0, 40));
    lines.push(`    ${t}  ${describeStyle(e.textRun.textStyle || {})}`);
  }
  return lines.join('\n');
}

// Prints the paragraph and text-run styles of table cells (one cell, a whole row, or a whole column)
// or of --count paragraphs starting at the one --match finds, so a write can be checked against its
// neighbors. A style the API leaves unset prints as "named-style default".
async function showStyle(ctx, tableIndex, rowIndex, colIndex, match, count) {
  const d = await loadDoc(ctx);
  const out = [];
  if (match) {
    for (const p of findParagraph(d, match).following.slice(0, count)) out.push(`${p.where ? `[${p.where}]` : '[body]'}\n${describeParagraph(p.el)}`);
    return out.join('\n');
  }
  const table = getTable(d, tableIndex).table;
  table.tableRows.forEach((row, r) => row.tableCells.forEach((cell, c) => {
    if ((rowIndex !== null && r !== rowIndex) || (colIndex !== null && c !== colIndex)) return;
    out.push(`[table ${tableIndex} row ${r} col ${c}]`);
    for (const el of cell.content) if (el.paragraph) out.push(describeParagraph(el));
  }));
  if (!out.length) throw new Error(`No cell at row ${rowIndex ?? 'any'}, col ${colIndex ?? 'any'} in table ${tableIndex}`);
  return out.join('\n');
}

// Deletes `count` consecutive paragraphs, starting at the one whose text starts with `match`, newlines
// included. The Docs API refuses to delete the last paragraph mark of a body or cell and the mark
// right before a table, so when the run ends a body/cell or sits right before a table, the range
// instead runs from the previous paragraph's mark to just before the run's last mark: the previous
// paragraph then ends with that last mark. When two paragraphs merge, the API keeps the first one's
// named style, bullet, and text style. With no previous paragraph to merge into, the run's text is cleared and one empty paragraph stays.
async function deleteParagraphs(ctx, match, count) {
  const d = await loadDoc(ctx);
  const { list, i } = findParagraph(d, match);
  const run = list.slice(i, i + count);
  const stop = run.findIndex(el => !el.paragraph);
  if (run.length < count || stop >= 0) {
    throw new Error(`Only ${stop >= 0 ? stop : run.length} paragraph(s) run from the match to the next table or the end - lower --count`);
  }
  const start = run[0].startIndex;
  const end = run[run.length - 1].endIndex;
  const next = list[i + count];
  const prev = list[i - 1];
  let range = span(d.tabId, start, end);
  let note = '';
  if (!next || !next.paragraph) {
    if (prev?.paragraph) {
      range = span(d.tabId, prev.endIndex - 1, end - 1);
    } else {
      range = span(d.tabId, start, end - 1);
      note = ' (no paragraph before it to merge into, so one empty paragraph remains)';
    }
  }
  if (range.endIndex <= range.startIndex) throw new Error('The matched paragraph is the only, empty one in its body or cell - nothing to delete');
  await batchUpdate(ctx, [{ deleteContentRange: { range } }], d.revisionId);
  return run.map(el => paragraphText(el.paragraph).replace(/\n$/, '')).concat(note);
}

// Inserts at the end of the matched paragraph and gives the new text that paragraph's last text
// run's style (a new paragraph started by a leading newline inherits the paragraph style itself).
async function insertAfterParagraph(ctx, match, text) {
  const d = await loadDoc(ctx);
  const para = findParagraph(d, match);
  const runs = textRuns([para.el]);
  const at = para.end - 1;
  const requests = [{ insertText: { location: { index: at, tabId: d.tabId }, text } }];
  if (runs.length) requests.push(styleRequest(span(d.tabId, at, at + text.length), copyableStyle(runs[runs.length - 1].textStyle)));
  await batchUpdate(ctx, requests, d.revisionId);
}

const ALIGN = { left: 'START', right: 'END', center: 'CENTER' };
const CELL_STYLE_FIELDS = ['backgroundColor', 'borderLeft', 'borderRight', 'borderTop', 'borderBottom', 'paddingLeft', 'paddingRight', 'paddingTop', 'paddingBottom', 'contentAlignment'];
const PARA_STYLE_FIELDS = ['alignment', 'lineSpacing', 'spaceAbove', 'spaceBelow'];
const ROW_STYLE_FIELDS = ['minRowHeight', 'preventOverflow'];

const pick = (obj, fields) => Object.fromEntries(fields.filter(f => obj?.[f] !== undefined).map(f => [f, obj[f]]));

// What a new table copies from an existing one: the header row's and a body row's cell style, row
// style, and each column's first paragraph style (column 0's past the source's last column), the
// header's first text run style and each body column's (falling back to any body cell), whether the
// header row repeats on each page, and the column widths. With no table to copy, the header is bold
// and nothing else is set.
function tableTemplate(source) {
  if (!source) return null;
  const rows = source.tableRows;
  const firstRun = cell => textRuns(cell.content)[0];
  const body = rows.slice(1);
  const anyBodyRun = body.flatMap(r => r.tableCells).map(firstRun).find(Boolean);
  const sample = r => ({
    cell: pick(r.tableCells[0].tableCellStyle, CELL_STYLE_FIELDS),
    row: pick(r.tableRowStyle, ROW_STYLE_FIELDS),
    para: c => pick((r.tableCells[c] || r.tableCells[0]).content[0].paragraph?.paragraphStyle, PARA_STYLE_FIELDS),
  });
  return {
    header: { ...sample(rows[0]), text: copyableStyle(rows[0].tableCells.map(firstRun).find(Boolean)?.textStyle) },
    body: body.length ? sample(body[0]) : { cell: {}, row: {}, para: () => ({}) },
    bodyText: col => copyableStyle((body.map(r => r.tableCells[col] && firstRun(r.tableCells[col])).find(Boolean) || anyBodyRun)?.textStyle),
    pinHeader: !!rows[0].tableRowStyle?.tableHeader,
    widths: source.tableStyle?.tableColumnProperties || [],
  };
}

// Inserts a table after the matched top-level paragraph, then fills and styles it from tableTemplate
// in one batch, last cell first, as appendRow does, so each insert leaves the not-yet-filled cells'
// indices valid. insertTable at the paragraph's own newline splits it there: the paragraph keeps its
// text, the table follows, and the original newline becomes the empty paragraph a table must have
// after it. Column widths copy the source's exactly when the column counts match, otherwise split
// the source's total width evenly when every source column has a fixed width, and otherwise stay
// the API's default.
async function insertTableAfter(ctx, match, rows, styleFrom, align) {
  const columns = Array.isArray(rows) && Array.isArray(rows[0]) ? rows[0].length : 0;
  if (!columns || rows.some(r => !Array.isArray(r) || r.length !== columns)) throw new Error('--rows-file must be a non-empty JSON array of rows of equal length');
  if (align && align.length !== columns) throw new Error(`--align has ${align.length} entries but the table has ${columns} columns`);
  const d = await loadDoc(ctx);
  const para = collectParagraphs(d.content, [], null).find(p => !p.where && p.text.startsWith(match));
  if (!para) throw new Error(`No body paragraph starts with: ${match}`);
  const tables = findTables(d.content);
  if (styleFrom !== null && !tables[styleFrom]) throw new Error(`No table at --style-from-table=${styleFrom} (tab has ${tables.length} table(s))`);
  const template = tableTemplate(tables[styleFrom ?? 0]?.table);

  await batchUpdate(ctx, [{ insertTable: { rows: rows.length, columns, location: { index: para.end - 1, tabId: d.tabId } } }], d.revisionId);
  const tableIndex = await fillTable(ctx, para.end, rows, template, align).catch(e => {
    throw new Error(`${e.message}\nThe table was inserted after the paragraph starting "${match}" but not filled; delete it in the editor before re-running.`);
  });
  const from = styleFrom ?? 0;
  return { tableIndex, styledFrom: template ? (from >= tableIndex ? from + 1 : from) : null };
}

// Fills and styles the empty table that starts at `start`. The empty paragraph after the table keeps
// the matched paragraph's named style and bullet, so a heading or list item there is reset to plain
// body text first, before the cell inserts shift its index.
async function fillTable(ctx, start, rows, template, align) {
  const columns = rows[0].length;
  const d = await loadDoc(ctx);
  const i = d.content.findIndex(e => e.table && e.startIndex === start);
  if (i < 0) throw new Error('Inserted table not found after the matched paragraph');
  const tableEl = d.content[i];
  const after = d.content[i + 1];
  const tableStartLocation = { index: tableEl.startIndex, tabId: d.tabId };
  const requests = [];
  if (after.paragraph.paragraphStyle.namedStyleType !== 'NORMAL_TEXT' || after.paragraph.bullet) {
    const range = span(d.tabId, after.startIndex, after.endIndex);
    requests.push({ updateParagraphStyle: { range, paragraphStyle: { namedStyleType: 'NORMAL_TEXT' }, fields: 'namedStyleType' } }, { deleteParagraphBullets: { range } });
  }
  for (let r = rows.length - 1; r >= 0; r--) {
    for (let c = columns - 1; c >= 0; c--) {
      const text = String(rows[r][c] ?? '');
      const at = tableEl.table.tableRows[r].tableCells[c].content[0].startIndex;
      const range = span(d.tabId, at, at + text.length + 1);
      if (text) requests.push({ insertText: { location: { index: at, tabId: d.tabId }, text } });
      const part = r === 0 ? template?.header : template?.body;
      requests.push(styleRequest(range, !template ? (r === 0 ? { bold: true } : {}) : r === 0 ? template.header.text : template.bodyText(c)));
      const paraStyle = { ...(part?.para(c) || {}) };
      if (align?.[c]) paraStyle.alignment = ALIGN[align[c]];
      if (Object.keys(paraStyle).length) requests.push({ updateParagraphStyle: { range, paragraphStyle: paraStyle, fields: Object.keys(paraStyle).join(',') } });
    }
  }
  if (template) {
    for (const [part, rowIndex, rowSpan] of [[template.header, 0, 1], [template.body, 1, rows.length - 1]]) {
      if (rowSpan < 1) continue;
      const tableRange = { tableCellLocation: { tableStartLocation, rowIndex, columnIndex: 0 }, rowSpan, columnSpan: columns };
      if (Object.keys(part.cell).length) requests.push({ updateTableCellStyle: { tableRange, tableCellStyle: part.cell, fields: Object.keys(part.cell).join(',') } });
      if (Object.keys(part.row).length) {
        const rowIndices = Array.from({ length: rowSpan }, (_, i) => rowIndex + i);
        requests.push({ updateTableRowStyle: { tableStartLocation, rowIndices, tableRowStyle: part.row, fields: Object.keys(part.row).join(',') } });
      }
    }
    if (template.pinHeader && rows.length > 1) requests.push({ pinTableHeaderRows: { tableStartLocation, pinnedHeaderRowsCount: 1 } });
    const { widths } = template;
    const fixed = widths.length > 0 && widths.every(w => w.widthType === 'FIXED_WIDTH' && w.width?.magnitude);
    for (let c = 0; c < columns && (fixed || widths.length === columns); c++) {
      const props = widths.length === columns
        ? pick(widths[c], widths[c].widthType === 'FIXED_WIDTH' ? ['widthType', 'width'] : ['widthType'])
        : { widthType: 'FIXED_WIDTH', width: { magnitude: Math.max(5, Math.round((widths.reduce((s, w) => s + w.width.magnitude, 0) / columns) * 100) / 100), unit: 'PT' } };
      if (props.widthType) requests.push({ updateTableColumnProperties: { tableStartLocation, columnIndices: [c], tableColumnProperties: props, fields: Object.keys(props).join(',') } });
    }
  }
  await batchUpdate(ctx, requests, d.revisionId);
  return findTables(d.content).indexOf(tableEl);
}

async function replaceAll(ctx, find, replace, matchCase) {
  const req = { containsText: { text: find, matchCase }, replaceText: replace };
  if (ctx.tab) req.tabsCriteria = { tabIds: [(await loadDoc(ctx)).tabId] };
  const res = await batchUpdate(ctx, [{ replaceAllText: req }]);
  return res.data.replies[0].replaceAllText.occurrencesChanged || 0;
}

// A flag that takes a value, or null when absent; a bare flag with no `=value` is an error.
function valueArg(name) {
  if (args[name] === true || args[name] === '') throw new Error(`--${name} needs a value: --${name}=<value>`);
  return args[name] ?? null;
}

function toInt(name, v) {
  if (!/^\d+$/.test(v)) throw new Error(`--${name} must be a whole number, got "${v}"`);
  return parseInt(v, 10);
}

function intArg(name) {
  const v = valueArg(name);
  return v === null ? null : toInt(name, v);
}

function requireCell() {
  if (intArg('row-index') === null) throw new Error('--row-index required');
  if (intArg('col-index') === null) throw new Error('--col-index required');
  return [intArg('row-index'), intArg('col-index')];
}

(async () => {
  if (!args['doc-id']) throw new Error('--doc-id required');
  const ctx = {
    docs: google.docs({ version: 'v1', auth: getAuthedClient() }),
    docId: args['doc-id'],
    tab: valueArg('tab'),
  };
  const tableIndex = intArg('table-index') ?? 0;
  const count = intArg('count') ?? 1;
  if (!(count >= 1)) throw new Error('--count must be a whole number of 1 or more');

  if (args['append-rows']) {
    if (!args['rows-file']) throw new Error('--rows-file required');
    const rows = JSON.parse(fs.readFileSync(args['rows-file'], 'utf8'));
    for (const [i, row] of rows.entries()) {
      await appendRow(ctx, tableIndex, row);
      console.log(`Row ${i + 1}/${rows.length} appended.`);
    }
    console.log('Done.');
  } else if (args['delete-rows']) {
    if (!args['row-indices']) throw new Error('--row-indices required');
    const rowIndices = args['row-indices'].split(',').map(s => parseInt(s.trim(), 10));
    await deleteRows(ctx, tableIndex, rowIndices);
    console.log(`Deleted ${rowIndices.length} row(s).`);
  } else if (args['set-cell-bullets']) {
    const [r, c] = requireCell();
    if (!args['items-file']) throw new Error('--items-file required');
    const items = JSON.parse(fs.readFileSync(args['items-file'], 'utf8'));
    if (!items.length) throw new Error('--items-file holds no items');
    await setCellBullets(ctx, tableIndex, r, c, items);
    console.log(`Set ${items.length} bullet(s) in row ${r}, col ${c}.`);
  } else if (args['set-cell-link']) {
    const [r, c] = requireCell();
    if (!args['text']) throw new Error('--text required');
    if (!args['url']) throw new Error('--url required');
    await setCellLink(ctx, tableIndex, r, c, args['text'], args['url']);
    console.log(`Set link "${args['text']}" in row ${r}, col ${c}.`);
  } else if (args['set-cell-text']) {
    const [r, c] = requireCell();
    if (!args['text']) throw new Error('--text required');
    await setCellText(ctx, tableIndex, r, c, args['text'], !!args['bold']);
    console.log(`Set text "${args['text']}" in row ${r}, col ${c}.`);
  } else if (args['copy-cell-style']) {
    if (intArg('col-index') === null) throw new Error('--col-index required');
    if (intArg('from-col') === null) throw new Error('--from-col required');
    const rows = valueArg('row-index')?.split(',').map(s => toInt('row-index', s.trim())) ?? null;
    const { restyled, skipped } = await copyCellStyle(ctx, tableIndex, intArg('col-index'), intArg('from-col'), rows);
    console.log(`Restyled ${restyled} cell(s) in col ${args['col-index']} to match col ${args['from-col']}.`);
    if (skipped.length) console.log(`Skipped row(s) ${skipped.join(', ')}: the col ${args['from-col']} cell has no text to copy a style from.`);
  } else if (args['show-style']) {
    const match = typeof args['match'] === 'string' ? args['match'] : null;
    if (!match && intArg('row-index') === null && intArg('col-index') === null) throw new Error('--match, --row-index, or --col-index required');
    console.log(await showStyle(ctx, tableIndex, intArg('row-index'), intArg('col-index'), match, count));
  } else if (args['list-tabs']) {
    console.log(listTabs(await loadDoc(ctx)));
  } else if (args['read']) {
    console.log(await readDoc(ctx));
  } else if (args['delete-paragraph']) {
    if (typeof args['match'] !== 'string' || !args['match']) throw new Error('--match required');
    const deleted = await deleteParagraphs(ctx, args['match'], count);
    const note = deleted.pop();
    console.log(`Deleted ${deleted.length} paragraph(s)${note}:\n${deleted.map(t => `  ${t.slice(0, 80)}`).join('\n')}`);
  } else if (args['insert-after']) {
    if (typeof args['match'] !== 'string' || !args['match']) throw new Error('--match required');
    if (typeof args['text'] !== 'string' || !args['text']) throw new Error('--text required');
    await insertAfterParagraph(ctx, args['match'], args['text'].replace(/\\n/g, '\n'));
    console.log(`Inserted after the paragraph starting "${args['match']}".`);
  } else if (args['insert-table-after']) {
    if (typeof args['match'] !== 'string' || !args['match']) throw new Error('--match required');
    if (!args['rows-file']) throw new Error('--rows-file required');
    const rows = JSON.parse(fs.readFileSync(args['rows-file'], 'utf8'));
    const align = valueArg('align') && JSON.parse(args['align']);
    if (align && (!Array.isArray(align) || !align.every(a => a === null || Object.hasOwn(ALIGN, a)))) throw new Error('--align entries must be "left", "right", "center", or null');
    const { tableIndex: t, styledFrom } = await insertTableAfter(ctx, args['match'], rows, intArg('style-from-table'), align);
    console.log(`Inserted a ${rows.length}x${rows[0].length} table (now table ${t}) after the paragraph starting "${args['match']}", ${styledFrom === null ? 'with a bold header (no table to copy a style from)' : `styled from table ${styledFrom}`}.`);
  } else if (args['replace-all']) {
    if (typeof args['find'] !== 'string' || !args['find']) throw new Error('--find required');
    if (args['replace'] === undefined) throw new Error('--replace required (may be empty)');
    const replace = args['replace'] === true ? '' : args['replace'].replace(/\\n/g, '\n');
    const n = await replaceAll(ctx, args['find'], replace, !!args['match-case']);
    console.log(`Replaced ${n} occurrence(s).`);
  } else {
    throw new Error('Nothing to do - pass --read, --list-tabs, --show-style, --insert-after, --insert-table-after, --replace-all, --delete-paragraph, --append-rows, --delete-rows, --set-cell-text, --set-cell-bullets, --set-cell-link, or --copy-cell-style');
  }
})().catch(e => { console.error('Error:', e.message); process.exit(1); });
