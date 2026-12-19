const { test } = require('node:test');
const assert = require('node:assert');
const { styledTextElements } = require('./rich-text-style');

const plain = (text) => ({ type: 'text', text });
const styled = (text, style) => ({ type: 'text', text, style: { [style]: true } });

test('bold, italic, and strike spans become styled elements', () => {
  assert.deepStrictEqual(styledTextElements('a *b* c _d_ e ~f~ g'), [
    plain('a '), styled('b', 'bold'), plain(' c '), styled('d', 'italic'), plain(' e '), styled('f', 'strike'), plain(' g'),
  ]);
});

test('a span at the start and end of the text', () => {
  assert.deepStrictEqual(styledTextElements('*all bold*'), [styled('all bold', 'bold')]);
});

test('a lone asterisk and spaced asterisks stay literal', () => {
  assert.deepStrictEqual(styledTextElements('2 * 3 * 4 and a * b'), [plain('2 * 3 * 4 and a * b')]);
});

test('snake_case words stay literal', () => {
  assert.deepStrictEqual(styledTextElements('use my_var_name and other_thing here'), [plain('use my_var_name and other_thing here')]);
});

test('markers inside a URL stay literal', () => {
  assert.deepStrictEqual(styledTextElements('see https://x.com/a_b_c/*d* now'), [plain('see https://x.com/a_b_c/*d* now')]);
});

test('a code span becomes code-styled text with its markers literal', () => {
  assert.deepStrictEqual(styledTextElements('run `*glob* _x_` then *go*'), [
    plain('run '), styled('*glob* _x_', 'code'), plain(' then '), styled('go', 'bold'),
  ]);
});

const emoji = (name) => ({ type: 'emoji', name });

test('a shortcode becomes an emoji element, custom and +1 names included', () => {
  assert.deepStrictEqual(styledTextElements('thanks :pray:.  :isc::+1:'), [
    plain('thanks '), emoji('pray'), plain('.  '), emoji('isc'), emoji('+1'),
  ]);
});

test('a shortcode inside a styled span keeps the style on the words around it', () => {
  assert.deepStrictEqual(styledTextElements('*great :tada: work*'), [
    styled('great ', 'bold'), emoji('tada'), styled(' work', 'bold'),
  ]);
});

test('a numeric shortcode name converts', () => {
  assert.deepStrictEqual(styledTextElements(':100:'), [emoji('100')]);
});

test('times, colon-joined words, code, URLs, and skin-toned emoji stay literal', () => {
  const text = 'at 10:30:45, key:value:pair, std::vector::iterator, ```\n[:alpha:]\n```, '
    + 'https://x.com/:pray: and :pray::skin-tone-3:';
  assert.deepStrictEqual(styledTextElements(text), [plain(text)]);
});

test('a span does not cross a newline', () => {
  assert.deepStrictEqual(styledTextElements('*a\nb*'), [plain('*a\nb*')]);
});
