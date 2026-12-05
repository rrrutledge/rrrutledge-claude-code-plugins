// Which of a Slack message's files can be saved, and the names they are saved under. A screenshot posted
// as the whole answer is part of what the message says, so `--save-files` fetches the bytes for a reader
// to open; this module holds the decisions that need no network.
const path = require('path');

// Larger than this is a video or an archive, not something a reader looks at to judge a message.
const MAX_SAVE_BYTES = 25 * 1024 * 1024;

const IMAGE_NAME = /\.(png|jpe?g|gif|webp|bmp|heic|heif|avif|tiff?)$/i;

// Why a file can't be saved, or '' when it can: a deleted file, a link to another service, a canvas or
// post (Slack serves it as a web page), a video or audio clip, and a file too large to look at have no
// bytes a reader can look at from disk.
function unsavable(f) {
  if (!f || f.mode === 'tombstone') return 'deleted';
  if (f.is_external || f.mode === 'external') return 'stored outside Slack';
  if (['quip', 'canvas', 'post', 'docs'].includes(f.mode)) return 'a Slack canvas or post';
  if (!f.url_private_download) return 'no download link';
  if (/^(video|audio)\//i.test(f.mimetype || '')) return 'a video or audio clip';
  if (f.size > MAX_SAVE_BYTES) return `larger than ${MAX_SAVE_BYTES / 1024 / 1024} MB`;
  return '';
}

// The name one file is saved under, unique against the names already `taken` (lowercased, and updated
// here). A sender controls the name, so any directory part and the characters Windows forbids are
// stripped, as are the trailing dots and spaces Windows drops, and a device name (CON, NUL, COM1) gets a
// `_`; an image whose name lacks an image extension gets one, so a reader can open it.
function savedName(f, index, taken) {
  let name = path.posix.basename(String(f.name || f.title || '').replace(/\\/g, '/'))
    .replace(/[<>:"|?*\x00-\x1f]/g, '_').replace(/[. ]+$/, '') || `file-${index + 1}`;
  name = name.replace(/^(con|prn|aux|nul|com\d|lpt\d)(\.|$)/i, '$1_$2');
  const type = (String(f.mimetype || '').match(/^image\/(?:x-)?(png|jpe?g|gif|webp|bmp|heic|heif|avif|tiff)/i) || [])[1];
  if (type && !IMAGE_NAME.test(name)) name = `${name}.${type.toLowerCase().replace('jpeg', 'jpg')}`;
  const dot = name.lastIndexOf('.');
  let [stem, ext] = dot > 0 ? [name.slice(0, dot), name.slice(dot)] : [name, ''];
  // A long name under the drainer's items folder can pass the Windows path limit.
  if (name.length > 100) { stem = stem.slice(0, 100 - Math.min(ext.length, 20)); ext = ext.slice(0, 20); name = stem + ext; }
  let candidate = name;
  for (let n = 2; taken.has(candidate.toLowerCase()); n++) candidate = `${stem}-${n}${ext}`;
  taken.add(candidate.toLowerCase());
  return candidate;
}

module.exports = { MAX_SAVE_BYTES, unsavable, savedName };
