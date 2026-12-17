const assert = require('node:assert');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { after, test } = require('node:test');

// Point the tab registry and the .tmp output at a throwaway directory.
const scratch = fs.mkdtempSync(path.join(os.tmpdir(), 'diag-test-'));
process.env.HOME = process.env.USERPROFILE = scratch;
process.chdir(scratch);
after(() => {
  process.chdir(os.tmpdir());
  fs.rmSync(scratch, { recursive: true, force: true });
});

const { openTab, closeTab } = require('./tab-registry');
const { screenshotOnFailure } = require('./screenshot-on-failure');

let nextId = 0;

// A shared browser context that already holds another session's tab.
function sharedContext() {
  const shots = [];
  const open = [];
  const context = {
    pages: () => [...open],
    newPage: async () => makePage(`mine${++nextId}`),
    newCDPSession: async () => ({
      send: async () => ({ targetInfo: { targetId: `A${++nextId}` } }),
      detach: async () => {},
    }),
  };
  function makePage(name) {
    const handlers = {};
    const page = {
      name,
      url: () => 'about:blank',
      goto: async () => {},
      reload: async () => {},
      goBack: async () => {},
      goForward: async () => {},
      context: () => context,
      on: (event, handler) => { handlers[event] = handler; },
      emit: (event, value) => handlers[event]?.(value),
      close: async () => { open.splice(open.indexOf(page), 1); },
      screenshot: async () => { shots.push(name); },
    };
    open.push(page);
    return page;
  }
  makePage('foreign');
  return { context, shots, makePage };
}

test('captures the script\'s own tab, not the first tab in the browser', async () => {
  const { context, shots } = sharedContext();
  const page = await openTab(context);
  await screenshotOnFailure(context, 'own');
  assert.deepStrictEqual(shots, [page.name]);
  await closeTab(page);
});

test('captures a popup along with its opener', async () => {
  const { context, shots, makePage } = sharedContext();
  const page = await openTab(context);
  const popup = makePage('popup');
  await page.emit('popup', popup);
  await screenshotOnFailure(context, 'popup');
  assert.deepStrictEqual(shots, [page.name, 'popup']);
  await closeTab(popup);
  await closeTab(page);
});

test('takes nothing when the only tab open is another session\'s', async () => {
  const { context, shots } = sharedContext();
  await closeTab(await openTab(context));
  await screenshotOnFailure(context, 'closed');
  assert.deepStrictEqual(shots, []);
});

test('captures the tabs a { pages } wrapper names', async () => {
  const { shots, makePage } = sharedContext();
  const page = makePage('named');
  await screenshotOnFailure({ pages: () => [page] }, 'named');
  assert.deepStrictEqual(shots, ['named']);
});
