const { test } = require('node:test');
const assert = require('node:assert');
const { execFileSync } = require('child_process');
const { credential, parseRegQuery } = require('./credential-env');

const name = `CREDENTIAL_ENV_TEST_${Math.random().toString(16).slice(2, 10).toUpperCase()}`;
const onWindows = process.platform === 'win32';

function setRegistry(value) {
  execFileSync('reg', ['add', 'HKCU\\Environment', '/v', name, '/t', 'REG_SZ', '/d', value, '/f'], { stdio: 'ignore' });
}

function clearRegistry() {
  try { execFileSync('reg', ['delete', 'HKCU\\Environment', '/v', name, '/f'], { stdio: 'ignore' }); } catch {}
}

test('parses the value off reg query output, case-insensitively on the name', () => {
  const out = '\r\nHKEY_CURRENT_USER\\Environment\r\n    Some_Token    REG_SZ    abc def\r\n\r\n';
  assert.strictEqual(parseRegQuery(out, 'SOME_TOKEN'), 'abc def');
});

test('an empty registry value parses as missing', () => {
  assert.strictEqual(parseRegQuery('    SOME_TOKEN    REG_SZ    \r\n', 'SOME_TOKEN'), undefined);
});

test('a non-string registry value parses as missing', () => {
  assert.strictEqual(parseRegQuery('    SOME_TOKEN    REG_DWORD    0x1\r\n', 'SOME_TOKEN'), undefined);
});

test('inherited value when the registry has none', () => {
  process.env[name] = 'inherited';
  try { assert.strictEqual(credential(name), 'inherited'); } finally { delete process.env[name]; }
});

test('undefined when neither holds a value', () => {
  assert.strictEqual(credential(name), undefined);
});

test('registry value wins over inherited, and a rotation is seen on the next call', { skip: !onWindows }, () => {
  process.env[name] = 'stale';
  try {
    setRegistry('first');
    assert.strictEqual(credential(name), 'first');
    setRegistry('second');
    assert.strictEqual(credential(name), 'second');
  } finally {
    delete process.env[name];
    clearRegistry();
  }
});