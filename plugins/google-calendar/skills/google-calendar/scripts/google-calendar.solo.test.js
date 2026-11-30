// Tests for google-calendar.js's soloRefusal (which events --delete-solo may delete).
// A pure function (no Calendar calls), so it runs offline. Run: node --test google-calendar.solo.test.js
const { test } = require('node:test');
const assert = require('node:assert');

const { soloRefusal } = require('./google-calendar');

const solo = { summary: 'Dentist', organizer: { self: true } };

test('accepts an event the account organizes with no attendees', () => {
  assert.strictEqual(soloRefusal(solo), null);
});

test('accepts an event whose only attendee is the account itself', () => {
  assert.strictEqual(soloRefusal({ ...solo, attendees: [{ self: true }] }), null);
});

test('accepts a recurring series and a single occurrence of one', () => {
  assert.strictEqual(soloRefusal({ ...solo, recurrence: ['RRULE:FREQ=WEEKLY'] }), null);
  assert.strictEqual(soloRefusal({ ...solo, recurringEventId: 'abc123' }), null);
});

test('refuses an event organized by someone else', () => {
  assert.strictEqual(soloRefusal({ ...solo, organizer: { email: 'a@example.com' } }), 'organized by someone else');
  assert.strictEqual(soloRefusal({ summary: 'no organizer' }), 'organized by someone else');
});

test('refuses an event with a guest', () => {
  const attendees = [{ self: true }, { email: 'a@example.com' }];
  assert.strictEqual(soloRefusal({ ...solo, attendees }), 'has guests');
});
