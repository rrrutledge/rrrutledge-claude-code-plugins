const { test } = require('node:test');
const assert = require('node:assert');
const { renderChips } = require('./chips');

const resolvers = {
  user: async (id) => ({ U040TBXNFJT: 'Addie Cobb', U01UF8JNY5R: 'Jeff Bailey' })[id] || null,
  channel: async (id) => ({ C08DBR454UB: 'board-and-ed-only' })[id] || null,
  usergroup: async (id) => ({ S0BOARD: 'board' })[id] || null,
};
const render = (text) => renderChips(text, resolvers);

test('a user chip becomes the person\'s name', async () => {
  assert.strictEqual(
    await render('Yes - <@U040TBXNFJT> said at the last meeting'),
    'Yes - @Addie Cobb said at the last meeting');
});

test('a labeled user chip uses the looked-up name over a stale label', async () => {
  assert.strictEqual(await render('<@U040TBXNFJT|addie> and <@U01UF8JNY5R>'), '@Addie Cobb and @Jeff Bailey');
});

test('a user id Slack cannot resolve falls back to its label, else stays raw', async () => {
  assert.strictEqual(await render('<@U999|someone>'), '@someone');
  assert.strictEqual(await render('ask <@U999> today'), 'ask <@U999> today');
});

test('channel chips become #name, labeled or not', async () => {
  assert.strictEqual(await render('see <#C08DBR454UB> and <#C08DBR454UB|board-and-ed-only>'),
    'see #board-and-ed-only and #board-and-ed-only');
  assert.strictEqual(await render('<#C777|general>'), '#general');
});

test('usergroup chips become @handle', async () => {
  assert.strictEqual(await render('<!subteam^S0BOARD> and <!subteam^S0OTHER|@ops>'), '@board and @ops');
  assert.strictEqual(await render('<!subteam^S0NONE>'), '<!subteam^S0NONE>');
});

test('broadcast and date chips', async () => {
  assert.strictEqual(await render('<!here> <!channel> <!everyone|@everyone>'), '@here @channel @everyone');
  assert.strictEqual(await render('due <!date^1392734382^{date_pretty} at {time}|Feb 18, 2014>'), 'due Feb 18, 2014');
});

test('links and plain angle text are left for the caller', async () => {
  assert.strictEqual(await render('<https://x.test|x> a < b'), '<https://x.test|x> a < b');
});

test('a resolver that throws counts as unresolved', async () => {
  const boom = { user: async () => { throw new Error('down'); }, channel: async () => null, usergroup: async () => null };
  assert.strictEqual(await renderChips('<@U1|al> <@U2>', boom), '@al <@U2>');
});
