// Turn Slack mrkdwn style spans (*bold*, _italic_, ~strike~) in plain text into rich_text `text` elements
// carrying a `style`, and each `:name:` shortcode into an `emoji` element, which the composer shows as
// the emoji where a text element would show the colons. Run the tests: node --test rich-text-style.test.js

// Alternatives are tried left to right at each position, so a code span or bare URL is consumed whole
// (its asterisks, underscores, and colons stay literal) before a style marker or shortcode can start
// inside it. A style span opens and closes on a non-space character and is not flanked by a word
// character or the same marker, which leaves a lone `*`, `snake_case_words`, and `2 * 3 * 4` as literal
// text. A shortcode has a letter in its name (or is one of Slack's numeric names); a run of them is not
// preceded by a letter, digit, or colon, nor followed by a letter or digit, which leaves `10:30:45`,
// `key:value:pair`, and `std::vector::iterator` literal. A skin-toned emoji stays literal too.
const SHORTCODE = ':(?!skin-tone-)(?:[+-]1|100|1234|[a-z0-9_+\'-]*[a-z][a-z0-9_+\'-]*):';
const STYLE_RE = new RegExp([
  '(```[\\s\\S]*?```|`[^`\\n]*`)',
  '(https?:\\/\\/\\S+)',
  '(?<![\\w*])\\*(?=\\S)([^*\\n]*[^*\\s])\\*(?![\\w*])',
  '(?<![\\w_])_(?=\\S)([^_\\n]*[^_\\s])_(?![\\w_])',
  '(?<![\\w~])~(?=\\S)([^~\\n]*[^~\\s])~(?![\\w~])',
  `(?<![A-Za-z0-9:])((?:${SHORTCODE})+)(?![A-Za-z0-9]|:skin-tone-)`,
].join('|'), 'g');

function styledTextElements(text, style) {
  const elements = [];
  let last = 0;
  const pushText = (end) => {
    if (end > last) elements.push({ type: 'text', text: text.slice(last, end), ...(style && { style }) });
  };
  for (const m of text.matchAll(STYLE_RE)) {
    const marker = m[3] !== undefined ? 'bold' : m[4] !== undefined ? 'italic' : m[5] !== undefined ? 'strike' : null;
    if (!marker && !m[6]) continue; // a code span or bare URL: leave it inside the surrounding plain text
    pushText(m.index);
    if (m[6]) elements.push(...m[6].match(/[^:]+/g).map((name) => ({ type: 'emoji', name })));
    else elements.push(...styledTextElements(m[3] ?? m[4] ?? m[5], { ...style, [marker]: true }));
    last = m.index + m[0].length;
  }
  pushText(text.length);
  return elements;
}

module.exports = { styledTextElements };
