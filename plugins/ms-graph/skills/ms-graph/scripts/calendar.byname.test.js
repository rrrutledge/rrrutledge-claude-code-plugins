// Tests for calendar.js's by-name commands - a mocked Graph client, no network calls.
// Run: node --test calendar.byname.test.js
const { test } = require('node:test');
const assert = require('node:assert');
const Module = require('node:module');
const path = require('node:path');

const CALENDARS = [
  { id: 'main', name: 'Calendar', canEdit: true },
  { id: 'tasks', name: 'Physical Tasks', canEdit: true },
  { id: 'holidays', name: 'Holidays', canEdit: false },
];

// Runs the CLI in-process with `args`, against events / series keyed by calendar id, and resolves
// to { code, output, deleted, patched }.
async function run(args, { events = {}, series = {}, instances = {} } = {}) {
  const deleted = [];
  const patched = [];
  const client = {
    api(url) {
      const chain = {
        select: () => chain, top: () => chain, query: () => chain,
        header: () => chain, orderby: () => chain, filter: () => chain,
        async get() {
          if (url === '/me/calendars') return { value: CALENDARS };
          let m = url.match(/^\/me\/calendars\/([^/]+)\/(calendarView|events)$/);
          if (m) return { value: (m[2] === 'events' ? series : events)[m[1]] || [] };
          m = url.match(/^\/me\/events\/([^/]+)\/instances$/);
          return { value: (m && instances[m[1]]) || [] };
        },
        async delete() { deleted.push(url.split('/').pop()); },
        async patch() { patched.push(url.split('/').pop()); },
      };
      return chain;
    },
  };

  const output = [];
  const script = path.join(__dirname, 'calendar.js');
  const saved = { argv: process.argv, load: Module._load, exit: process.exit, log: console.log, error: console.error };
  let code = 0;
  try {
    process.argv = ['node', script, ...args];
    Module._load = function (request, ...rest) {
      if (request === './graph-client') return { getGraphClient: async () => client };
      return saved.load.call(this, request, ...rest);
    };
    process.exit = c => { code = c; };
    console.log = console.error = (...a) => output.push(a.join(' '));
    delete require.cache[script];
    Module._load(script, null, true);
    await new Promise(setImmediate);
  } finally {
    Object.assign(process, { argv: saved.argv, exit: saved.exit });
    Module._load = saved.load;
    console.log = saved.log;
    console.error = saved.error;
  }
  return { code, output: output.join('\n'), deleted, patched };
}

const event = (id, when, subject = 'Dodge balls') => ({
  id, subject, start: { dateTime: `${when}:00.0000000` }, end: { dateTime: `${when}:00.0000000` },
});

const DELETE = ['--delete-event', '--subject=Dodge balls', '--date=2026-12-12'];

test('delete-event finds an event on a non-default calendar', async () => {
  const r = await run(DELETE, { events: { tasks: [event('t1', '2026-12-12T00:00')] } });
  assert.deepStrictEqual(r.deleted, ['t1']);
  assert.match(r.output, /from "Physical Tasks"/);
});

test('delete-event leaves the neighbouring days alone', async () => {
  const r = await run(DELETE, {
    events: { main: [event('before', '2026-12-11T20:00'), event('on', '2026-12-12T23:30'), event('after', '2026-12-13T00:00')] },
  });
  assert.deepStrictEqual(r.deleted, ['on']);
});

test('a miss says not found, names the editable calendars, and exits 1', async () => {
  const r = await run(DELETE);
  assert.strictEqual(r.code, 1);
  assert.match(r.output, /not found on 2026-12-12 \(looked on: Calendar, Physical Tasks\)/);
});

test('--calendar searches only that calendar', async () => {
  const r = await run([...DELETE, '--calendar=Calendar'], { events: { tasks: [event('t1', '2026-12-12T00:00')] } });
  assert.strictEqual(r.code, 1);
  assert.deepStrictEqual(r.deleted, []);
  assert.match(r.output, /looked on: Calendar\)/);
});

test('matches on two calendars delete nothing', async () => {
  const r = await run(DELETE, {
    events: { main: [event('m1', '2026-12-12T09:00')], tasks: [event('t1', '2026-12-12T00:00')] },
  });
  assert.strictEqual(r.code, 1);
  assert.deepStrictEqual(r.deleted, []);
  assert.match(r.output, /more than one calendar \(Calendar, Physical Tasks\)/);
});

test('delete-occurrence finds a series on a non-default calendar, on the asked day only', async () => {
  const r = await run(['--delete-occurrence', '--subject=Dodge balls', '--date=2026-12-12'], {
    series: { tasks: [{ id: 's1', subject: 'Dodge balls' }] },
    instances: { s1: [event('o11', '2026-12-11T19:00'), event('o12', '2026-12-12T19:00')] },
  });
  assert.deepStrictEqual(r.deleted, ['o12']);
});

test('delete-occurrence with no occurrence that day exits 1 with not found', async () => {
  const r = await run(['--delete-occurrence', '--subject=Dodge balls', '--date=2026-12-12'], {
    series: { main: [{ id: 's1', subject: 'Dodge balls' }] },
  });
  assert.strictEqual(r.code, 1);
  assert.match(r.output, /not found on 2026-12-12/);
});

const UPDATE = ['--update', '--subject=Dodge balls', '--reminder=off'];
const inDays = n => `${new Date(Date.now() + n * 86400000).toISOString().slice(0, 10)}T12:00`;

test('update without --date skips an ended event and changes only the next date', async () => {
  const r = await run(UPDATE, {
    events: { main: [event('ended', inDays(-1)), event('next', inDays(2)), event('later', inDays(9))] },
  });
  assert.deepStrictEqual(r.patched, ['next']);
});

test('update without --date includes an event under way since before today', async () => {
  const running = { ...event('running', inDays(-2)), end: { dateTime: `${inDays(1)}:00.0000000` } };
  const r = await run(UPDATE, { events: { main: [running, event('later', inDays(9))] } });
  assert.deepStrictEqual(r.patched, ['running']);
});

test('an unpadded --date is rejected, not reported as a miss', async () => {
  const r = await run(['--delete-event', '--subject=Dodge balls', '--date=2026-9-4']);
  assert.strictEqual(r.code, 1);
  assert.match(r.output, /--date must be YYYY-MM-DD/);
});

test('update without --date changes nothing when two calendars match on different dates', async () => {
  const r = await run(UPDATE, { events: { main: [event('m1', inDays(9))], tasks: [event('t1', inDays(2))] } });
  assert.strictEqual(r.code, 1);
  assert.deepStrictEqual(r.patched, []);
});
