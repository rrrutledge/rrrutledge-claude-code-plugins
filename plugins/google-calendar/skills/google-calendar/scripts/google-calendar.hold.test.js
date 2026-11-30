// Tests for google-calendar.js's holdRefusal (which events --delete-hold may delete).
// A pure function (no Calendar calls), so it runs offline. Run: node --test google-calendar.hold.test.js
const { test } = require('node:test');
const assert = require('node:assert');

const { holdRefusal } = require('./google-calendar');

const hold = { summary: 'HOLD: call option', organizer: { self: true } };

test('accepts a solo, one-off "HOLD:" event the account organizes', () => {
  assert.strictEqual(holdRefusal(hold), null);
});

test('refuses an event whose title does not start "HOLD:"', () => {
  assert.strictEqual(holdRefusal({ ...hold, summary: 'Dentist' }), 'title does not start "HOLD:"');
  assert.strictEqual(holdRefusal({ organizer: { self: true } }), 'title does not start "HOLD:"');
});

test('accepts an event whose only attendee is the account itself', () => {
  assert.strictEqual(holdRefusal({ ...hold, attendees: [{ self: true }] }), null);
});

test('refuses an event organized by someone else', () => {
  assert.strictEqual(holdRefusal({ ...hold, organizer: { email: 'a@example.com' } }), 'organized by someone else');
  assert.strictEqual(holdRefusal({ summary: 'HOLD: no organizer' }), 'organized by someone else');
});

test('refuses an event with a guest', () => {
  const attendees = [{ self: true }, { email: 'a@example.com' }];
  assert.strictEqual(holdRefusal({ ...hold, attendees }), 'has guests');
});

test('refuses a recurring series and a single occurrence of one', () => {
  assert.strictEqual(holdRefusal({ ...hold, recurrence: ['RRULE:FREQ=WEEKLY'] }), 'recurring');
  assert.strictEqual(holdRefusal({ ...hold, recurringEventId: 'abc123' }), 'recurring');
});
