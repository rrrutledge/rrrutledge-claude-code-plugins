// Which of a message's Graph attachments are part of what it says - every file attachment, plus the inline
// images its body shows - and the names they are listed and saved under.

const path = require('path');

// An inline image under this size is a signature icon or a tracking pixel.
const MIN_INLINE_IMAGE_BYTES = 10 * 1024;

const isImage = (a) => /^image\//i.test(a.contentType || '') || /\.(png|jpe?g|gif|webp|bmp|heic|tiff?)$/i.test(a.name || '');
const isShownImage = (a) => !!a.isInline && isImage(a) && a.size >= MIN_INLINE_IMAGE_BYTES;
const contentFiles = (attachments) => attachments.filter(a => !a.isInline || isShownImage(a));

// One file name per attachment, in order. A sender controls the name, so any directory part and the
// characters Windows forbids are stripped; an unnamed image gets an extension so a reader can open it; a
// repeat (pasted images are often all `image.png`) is numbered before its extension.
function savedNames(attachments) {
  const taken = new Set();
  return attachments.map((a, i) => {
    let name = path.basename(String(a.name || '').replace(/\\/g, '/')).replace(/[<>:"|?*\x00-\x1f]/g, '_')
      .replace(/^\.+$/, '') || `attachment-${i + 1}`;
    const subtype = (String(a.contentType || '').match(/^image\/([a-z]+)/i) || [])[1];
    if (subtype && !path.extname(name)) name += `.${subtype.toLowerCase().replace('jpeg', 'jpg')}`;
    const ext = path.extname(name);
    const stem = name.slice(0, name.length - ext.length);
    let candidate = name;
    for (let n = 2; taken.has(candidate.toLowerCase()); n++) candidate = `${stem}-${n}${ext}`;
    taken.add(candidate.toLowerCase());
    return candidate;
  });
}

// The --show header lines for a message's attachments: `Attachments:` for the files, `Inline images:` for
// the images the body shows, and a line telling the reader to look at those. The drainer's email adapters
// parse all three, so keep their shape in step with provider_base.py.
function headerLines(attachments, saveCommand) {
  const files = contentFiles(attachments);
  const names = savedNames(files);
  const entry = (a, i, size) => `${names[i]} (${a.contentType || 'unknown type'}${size ? `, ${Math.round(a.size / 1024)} KB` : ''})`;
  const attached = files.map((a, i) => a.isInline ? null : entry(a, i, false)).filter(Boolean);
  const shown = files.map((a, i) => a.isInline ? entry(a, i, true) : null).filter(Boolean);
  const lines = [];
  if (attached.length) lines.push(`Attachments: ${attached.join(' | ')}`);
  if (shown.length) {
    lines.push(`Inline images: ${shown.join(' | ')}`);
    lines.push('Look at the inline images: they are part of the message, so open each one before judging or '
      + `answering it. Save them with ${saveCommand}`);
  }
  return lines;
}

module.exports = { MIN_INLINE_IMAGE_BYTES, contentFiles, savedNames, headerLines };
