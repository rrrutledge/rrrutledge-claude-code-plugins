// The first line of any full print of an unsent draft.
const DRAFT_BANNER = '*** DRAFT - NOT SENT ***';

// The --show-draft text of one staged draft, from its parsed MIME: the banner and header lines, one
// `attachment:` / `inline image:` line per file it carries now, then the body as HTML. HTML keeps the
// links and the `cid:` image references, so an edit made in Gmail is visible as it stands.
function renderDraft(parsed) {
  const lines = [
    DRAFT_BANNER,
    `Subject: ${parsed.subject || ''}`,
    `From: ${parsed.from ? parsed.from.text : ''}`,
    `To: ${parsed.to ? parsed.to.text : ''}`,
  ];
  if (parsed.cc) lines.push(`Cc: ${parsed.cc.text}`);
  if (parsed.bcc) lines.push(`Bcc: ${parsed.bcc.text}`);
  (parsed.attachments || []).forEach((a, i) => {
    const kind = a.related ? 'inline image' : 'attachment';
    const cid = a.related && a.cid ? ` cid:${a.cid}` : '';
    lines.push(`${kind}: ${a.filename || `attachment-${i + 1}`} (${a.contentType || 'unknown type'})${cid}`);
  });
  lines.push('\n' + (parsed.html || parsed.text || '(no body)'));
  return lines.join('\n');
}

// File names for one save, a repeat numbered before its extension: images pasted into Gmail are
// often all `image.png`.
function uniqueNames(names) {
  const taken = new Set();
  return names.map((name) => {
    const dot = name.lastIndexOf('.');
    const [stem, ext] = dot > 0 ? [name.slice(0, dot), name.slice(dot)] : [name, ''];
    let candidate = name;
    for (let n = 2; taken.has(candidate.toLowerCase()); n++) candidate = `${stem}-${n}${ext}`;
    taken.add(candidate.toLowerCase());
    return candidate;
  });
}

module.exports = { DRAFT_BANNER, renderDraft, uniqueNames };
