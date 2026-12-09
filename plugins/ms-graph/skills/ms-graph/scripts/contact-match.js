// Pure matching for contacts.js --search: no network calls.
// A query matches a contact when every word of the query is found, case-insensitively, as a
// substring of one of the contact's searchable fields: display name, given name, middle name,
// surname, company, or any email address. Words may match different fields, so "Scott Smith"
// finds a contact stored as givenName "Scott" / surname "Smith" or as displayName "Smith, Scott".

function searchableFields(contact) {
  return [
    contact.displayName,
    contact.givenName,
    contact.middleName,
    contact.surname,
    contact.companyName,
    ...(contact.emailAddresses || []).map(e => e.address),
  ].filter(Boolean).map(s => s.toLowerCase());
}

function matchesQuery(contact, query) {
  const words = String(query).toLowerCase().split(/[\s,]+/).filter(Boolean);
  if (!words.length) return false;
  const fields = searchableFields(contact);
  return words.every(w => fields.some(f => f.includes(w)));
}

module.exports = { matchesQuery, searchableFields };
