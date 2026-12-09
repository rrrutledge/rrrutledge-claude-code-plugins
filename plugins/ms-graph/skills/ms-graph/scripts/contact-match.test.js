// Tests for contact-match.js - pure matching, no network calls.
// Run: node --test contact-match.test.js
const { test } = require('node:test');
const assert = require('node:assert');

const { matchesQuery } = require('./contact-match');

const scott = { displayName: 'Scott Smith', givenName: 'Scott', surname: 'Smith' };

test('matches a last name that is not at the start of the display name', () => {
  assert.ok(matchesQuery(scott, 'smith'));
});

test('matches the full name in either order, with or without a comma', () => {
  assert.ok(matchesQuery(scott, 'Scott Smith'));
  assert.ok(matchesQuery({ displayName: 'Smith, Scott' }, 'Scott Smith'));
  assert.ok(matchesQuery(scott, 'Smith, Scott'));
});

test('matches company, email, and surname-only fields', () => {
  assert.ok(matchesQuery({ displayName: 'Pat', companyName: 'Google Play' }, 'google'));
  assert.ok(matchesQuery({ displayName: 'Pat', emailAddresses: [{ address: 'pat@acme.com' }] }, 'ACME'));
  assert.ok(matchesQuery({ displayName: 'Pat', surname: 'Smithson' }, 'smith'));
});

test('rejects a contact missing any query word', () => {
  assert.ok(!matchesQuery(scott, 'Scott Jones'));
  assert.ok(!matchesQuery({}, 'smith'));
  assert.ok(!matchesQuery(scott, '  '));
});
