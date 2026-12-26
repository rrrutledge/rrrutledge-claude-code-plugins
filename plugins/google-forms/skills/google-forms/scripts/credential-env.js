// Read a credential from its one home, the User environment in the registry, at call time.
//
// Vendored: the canonical copy is scripts/credential-env/credential-env.js in
// rrrutledge-claude-code-plugins, and every other copy is byte-identical to it (a repo test checks).
// Change the canonical copy, then copy it over each vendored one.
//
// A process inherits its environment when it starts, so a session launched before a credential rotated
// holds the old value. The registry (HKCU\Environment) always holds the current one, so a read goes there
// first and falls back to the inherited value when there is no registry (off Windows) or no non-empty
// value in it. Nothing is cached: each call sees a value rotated a moment ago.
//
//   const { credential } = require('./credential-env');
//   const token = credential('TRELLO_TOKEN');

const { execFileSync } = require('child_process');

// The value on `reg query`'s output line for `name`: the name, the type, then the value, separated by
// runs of four spaces. undefined when the line is missing or the value is empty.
function parseRegQuery(output, name) {
  for (const line of output.split(/\r?\n/)) {
    const m = line.match(/^\s+(\S+)\s{4}(REG_\w+)\s{4}(.*)$/);
    if (m && m[1].toUpperCase() === name.toUpperCase() && /^REG_(EXPAND_)?SZ$/.test(m[2])) {
      return m[3].trim() || undefined;
    }
  }
  return undefined;
}

function registryValue(name) {
  if (process.platform !== 'win32') return undefined;
  try {
    const out = execFileSync('reg', ['query', 'HKCU\\Environment', '/v', name],
      { encoding: 'utf8', windowsHide: true, stdio: ['ignore', 'pipe', 'ignore'] });
    return parseRegQuery(out, name);
  } catch {
    return undefined;
  }
}

// The current value of credential `name`, or undefined when neither the registry nor the inherited
// environment holds one.
function credential(name) {
  return registryValue(name) || process.env[name] || undefined;
}

module.exports = { credential, parseRegQuery };
