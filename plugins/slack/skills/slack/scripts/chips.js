// Slack's mention chips in message text, rendered as the names a person sees in the Slack client:
// a user chip `<@U...>` becomes `@Real Name`, a channel chip `<#C...>` becomes `#channel-name`, a
// usergroup chip `<!subteam^S...>` becomes `@group-handle`, and `<!here>`, `<!channel>`, `<!everyone>`
// become `@here`, `@channel`, `@everyone`. A `<!date^...|fallback>` becomes its fallback text.
//
// Every id is looked up with the resolvers the caller passes in, since the chip's own `|label` (when
// Slack sends one) can be a stale handle rather than the person's name. When a lookup finds nothing the
// chip's label stands in, and a chip with neither stays exactly as Slack sent it, raw, so a reader can
// tell an unresolved id from a name. A reader must never name an unresolved id from context; the slack
// skill's SKILL.md says how to resolve one.

const CHIP = /<(@|#|!subteam\^|!)([^|>\s][^|>]*)(?:\|([^>]*))?>/g;
const SPECIAL = new Set(['here', 'channel', 'everyone']);

// resolvers: { user(id), channel(id), usergroup(id) }, each async and returning a name or null.
async function renderChips(text, resolvers) {
  const src = text || '';
  const names = new Map();
  for (const [chip, sigil, id, label] of src.matchAll(CHIP)) {
    if (names.has(chip)) continue;
    names.set(chip, await renderOne(chip, sigil, id, label, resolvers));
  }
  return src.replace(CHIP, (chip) => names.get(chip));
}

async function renderOne(chip, sigil, id, label, r) {
  const lookup = async (fn) => {
    try { return (await fn(id)) || null; } catch { return null; }
  };
  if (sigil === '@') {
    if (!/^[UW]/.test(id)) return chip;
    const name = await lookup(r.user) || label;
    return name ? `@${name.replace(/^@/, '')}` : chip;
  }
  if (sigil === '#') {
    const name = await lookup(r.channel) || label;
    return name ? `#${name.replace(/^#/, '')}` : chip;
  }
  if (sigil === '!subteam^') {
    const handle = await lookup(r.usergroup) || label;
    return handle ? `@${handle.replace(/^@/, '')}` : chip;
  }
  if (SPECIAL.has(id)) return `@${id}`;
  if (id.startsWith('date^')) return label || chip;
  return chip;
}

module.exports = { renderChips };
