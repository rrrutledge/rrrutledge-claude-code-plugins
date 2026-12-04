// Which of a parsed message's attachments are part of what it says - every file attachment, plus the
// inline images its body shows - and the names they are listed and saved under.
const path = require('path');
const { uniqueNames } = require('./draft-view');

// An inline image under this size is a signature icon or a tracking pixel.
const MIN_INLINE_IMAGE_BYTES = 10 * 1024;

const isImage = (a) => /^image\//i.test(a.contentType || '') || /\.(png|jpe?g|gif|webp|bmp|heic|tiff?)$/i.test(a.filename || '');
// mailparser marks a part `related` when a multipart/related body references it.
const isShownImage = (a) => !!a.related && isImage(a) && a.content.length >= MIN_INLINE_IMAGE_BYTES;
const contentFiles = (attachments) => (attachments || []).filter(a => !a.related || isShownImage(a));

// One file name per attachment, in order. A sender controls the name, so any directory part and the
// characters Windows forbids are stripped; an unnamed image gets an extension so a reader can open it.
function savedNames(attachments) {
  return uniqueNames(attachments.map((a, i) => {
    const name = path.basename(String(a.filename || '').replace(/\\/g, '/')).replace(/[<>:"|?*\x00-\x1f]/g, '_')
      .replace(/^\.+$/, '') || `attachment-${i + 1}`;
    const subtype = (String(a.contentType || '').match(/^image\/([a-z]+)/i) || [])[1];
    return subtype && !path.extname(name) ? `${name}.${subtype.toLowerCase().replace('jpeg', 'jpg')}` : name;
  }));
}

// The --show header lines for a message's attachments: `Attachments:` for the files, `Inline images:` for
// the images the body shows, and a line telling the reader to look at those. The drainer's email adapters
// parse all three, so keep their shape in step with provider_base.py.
function headerLines(attachments, saveCommand) {
  const files = contentFiles(attachments);
  const names = savedNames(files);
  const entry = (a, i, size) => `${names[i]} (${a.contentType || 'unknown type'}${size ? `, ${Math.round(a.content.length / 1024)} KB` : ''})`;
  const attached = files.map((a, i) => a.related ? null : entry(a, i, false)).filter(Boolean);
  const shown = files.map((a, i) => a.related ? entry(a, i, true) : null).filter(Boolean);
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
