// Run: node --test auth-retry.test.js
// Runs slack.js with fetch, the refresh script, and `reg` faked, so no network, browser, or registry is touched.
const { test } = require('node:test');
const assert = require('node:assert');
const { spawnSync } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const FAKE = `
const cp = require('child_process');
const real = cp.execFileSync;
const scenario = JSON.parse(process.env.SCENARIO);
let stored = 'old';
let reads = 0;
cp.execFileSync = (file, args, opts) => {
  if (file === 'reg' && args[0] === 'query') {
    if (args[3] !== 'SLACK_COOKIE_D') return '';
    if (reads++ && scenario.otherRefreshed) stored = 'new';
    return '    SLACK_COOKIE_D    REG_SZ    ' + stored + '\\r\\n';
  }
  if (file === 'reg') { if (args[3] === 'SLACK_COOKIE_D') stored = args[5]; return ''; }
  if (String(args[0]).endsWith('slack-token-refresh.js')) {
    process.stderr.write('REFRESH\\n');
    if (scenario.crash) throw Object.assign(new Error('exit 1'), { stderr: 'ERROR: no browser\\n' });
    return JSON.stringify({ status: 'ok', token: 't', cookie: 'new' });
  }
  return real(file, args, opts);
};
global.fetch = async (url, opts) => {
  const good = opts.headers.Cookie === 'd=new' && (scenario.freshWorks || url.endsWith(scenario.onlyWorks));
  return { json: async () => good ? { ok: true, user: 'me', team: 'T' } : { ok: false, error: scenario.error } };
};
`;

function check(scenario, command = '--check') {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'slack-auth-'));
  const fake = path.join(dir, 'fake.js');
  fs.writeFileSync(fake, FAKE);
  const res = spawnSync('node', ['-r', fake, path.join(__dirname, 'slack.js'), command], {
    encoding: 'utf8',
    env: { ...process.env, SCENARIO: JSON.stringify(scenario),
      SLACK_BOT_TOKEN: 't', SLACK_COOKIE_D: 'old', SLACK_TEAM_ID: 'T1' },
  });
  fs.rmSync(dir, { recursive: true, force: true });
  return { code: res.status, err: res.stderr, refreshes: (res.stderr.match(/^REFRESH$/gm) || []).length };
}

for (const error of ['invalid_auth', 'dbsc_cookie_invalid']) {
  test(`${error} refreshes once and retries`, () => {
    const r = check({ error, freshWorks: true });
    assert.strictEqual(r.code, 0, r.err);
    assert.strictEqual(r.refreshes, 1);
  });
}

test('a pair another process already stored is used without a refresh',
  { skip: process.platform !== 'win32' && 'the stored pair lives in the Windows registry' }, () => {
  const r = check({ error: 'dbsc_cookie_invalid', freshWorks: true, otherRefreshed: true });
  assert.strictEqual(r.code, 0, r.err);
  assert.strictEqual(r.refreshes, 0);
});

test('a fresh pair that is still rejected says to sign in, with the marker the drainer matches', () => {
  const r = check({ error: 'dbsc_cookie_invalid', freshWorks: false });
  assert.notStrictEqual(r.code, 0);
  assert.match(r.err, /auto-refresh did not fix it \(sign in to Slack again in the persistent browser\)/);
});

test('a rejected fresh pair stops further refreshes, swallowed failures included', () => {
  const r = check({ error: 'dbsc_cookie_invalid', onlyWorks: 'auth.test' }, '--list-unread');
  assert.notStrictEqual(r.code, 0);
  // One for the expired pair, one when the next method is rejected too, then none for client.counts.
  assert.strictEqual(r.refreshes, 2);
});

test('a crashed refresh names its own error', () => {
  const r = check({ error: 'dbsc_cookie_invalid', crash: true });
  assert.match(r.err, /auto-refresh did not fix it \(the refresh script failed: no browser\)/);
});
