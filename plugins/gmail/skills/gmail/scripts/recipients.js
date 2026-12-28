// Who a reply or reaction goes to. Run the tests: node --test recipients.test.js

// Split an address-list header on the commas that separate addresses, leaving commas inside a quoted display name alone.
function splitAddresses(list) {
  return (list || '').split(/,(?=(?:[^"]*"[^"]*")*[^"]*$)/).map(s => s.trim()).filter(Boolean);
}

// The bare, lowercased address inside a "Name <addr>" form (or the entry itself when it has no angle brackets).
function bareAddress(entry) {
  const m = entry.match(/<([^>]*)>\s*$/);
  return (m ? m[1] : entry).trim().toLowerCase();
}

// Remove every address in `exclude` (a comma-separated string) from `list` (an address-list string), case-insensitively.
function excludeAddresses(list, exclude) {
  const drop = new Set(splitAddresses(exclude).map(bareAddress));
  if (!drop.size) return list || '';
  return splitAddresses(list).filter(e => !drop.has(bareAddress(e))).join(', ');
}

// Whether a parsed message came from one of the addresses in `own`.
const fromAccount = (orig, own) => !!(orig.from && orig.from.value.some(a => own.has((a.address || '').toLowerCase())));

// The To and CC a reply to `orig` (a parsed message) goes to, picked by who wrote it:
// - someone else's message: To = its sender; CC = its other To+CC recipients.
// - our OWN sent message: keep its recipients, so a follow-up goes to the people we wrote to, not back to ourselves.
// senderOnly leaves out that CC.
// `to` overrides To, `cc` adds to CC, `exclude` and `bcc` drop addresses from both, and CC drops anyone in To.
// A reaction answers the person who wrote the message and the people it went to, so it ignores Reply-To.
// `own` is the Set of every address of the account, left out of CC.
function replyRecipients(orig, { own, to, cc, bcc, exclude, senderOnly = false, reaction = false }) {
  // A group address that is also a send-as alias sends other people's mail as its own From, with the
  // writer in Reply-To, so a Reply-To outside the account marks the message as someone else's.
  const fromSelf = fromAccount(orig, own) &&
    !(orig.replyTo && orig.replyTo.value.some(a => a.address && !own.has(a.address.toLowerCase())));
  // When From is a relay/group address (e.g. a Google "shared a file" notification, or Google Groups'
  // "'X' via <Group>" rewrite of an external sender), the real correspondent is usually in Reply-To -
  // prefer it automatically. `to` still overrides both, for the cases a Reply-To doesn't catch.
  const replyTo = !reaction && orig.replyTo && orig.replyTo.text;
  const toList = to || (fromSelf
    // Bare addresses, group members included, so `bcc` and `exclude` match every one whatever its name holds.
    ? (orig.to ? orig.to.value.flatMap(a => a.group || a).map(a => a.address).filter(Boolean).join(', ') : '')
    : (replyTo || (orig.from ? orig.from.text : '')));
  const origCc = orig.cc ? orig.cc.value : [];
  const others = fromSelf ? origCc : [...(orig.to ? orig.to.value : []), ...origCc];
  const ccSource = senderOnly ? [] : others;
  const allRecips = ccSource.map(a => a.address).filter(a => a && !own.has(a.toLowerCase()));
  const ccList = [...new Set([cc, ...allRecips].filter(Boolean))].join(', ');
  const drop = [exclude, bcc].filter(Boolean).join(',');
  const keptTo = excludeAddresses(toList, drop);
  return { to: keptTo, cc: excludeAddresses(ccList, [drop, keptTo].filter(Boolean).join(',')) };
}

module.exports = { splitAddresses, bareAddress, excludeAddresses, fromAccount, replyRecipients };
