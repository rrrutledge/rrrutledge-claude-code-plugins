// The --show-draft text of one staged draft, from its parsed MIME: the header lines, one
// `attachment:` / `inline image:` line per file it carries now, then the body as HTML. HTML keeps the
// links and the `cid:` image references, so an edit made in Gmail is visible as it stands.
function renderDraft(parsed) {
  const addresses = (list) => (list ? list.text : '');
  const lines = [
    `Subject: ${parsed.subject || ''}`,
    `To: ${addresses(parsed.to)}`,
  ];
  if (parsed.cc) lines.push(`Cc: ${addresses(parsed.cc)}`);
  if (parsed.bcc) lines.push(`Bcc: ${addresses(parsed.bcc)}`);
  (parsed.attachments || []).forEach((a, i) => {
    const kind = a.related ? 'inline image' : 'attachment';
    const cid = a.related && a.cid ? ` cid:${a.cid}` : '';
    lines.push(`${kind}: ${a.filename || `attachment-${i + 1}`} (${a.contentType || 'unknown type'})${cid}`);
  });
  lines.push('\n' + (parsed.html || parsed.text || '(no body)'));
  return lines.join('\n');
}

module.exports = { renderDraft };
