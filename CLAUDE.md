# rrrutledge-claude-code-plugins

This repo contains Claude Code plugins, the most actively maintained of which is
**safe-compounds** - a `PreToolUse` hook that auto-approves Bash commands it can prove
are safe.

## Engineering principle: deterministic logic goes in Python

Wherever a plugin's behavior can be fully specified in advance, write it as a Python script,
not prose an AI re-derives each run or a PowerShell one-liner. A script is cheaper, faster,
and testable; AI judgment is reserved for the steps that genuinely need it (see the
drainer's `poller-core.md` for the canonical split between what's code and what's a single
batched AI call per cycle).

**Classify every step before writing a skill's markdown.**
When authoring, moving, or editing a skill, list each step it performs and mark it script or Claude session, by the test in the `authoring-rules` rule "Skill prose carries only the steps that need the running Claude session".
The classification covers every step, including steps carried over unchanged from an existing skill and steps the request or brief never mentions.
A brief that names some steps as scriptable has given a sample, and that test sets the boundary.

**Code that searches for session records calls session-mgr's `session_records.find`.**
Its docstring lists the kinds of session record, and a new kind is a new entry there.
The few files that search themselves, such as code that acts on a session where it runs, are listed with their reasons in `plugins/session-mgr/tests/test_session_records.py`.

---

## Contributing

**Patch version bumps happen automatically on merge - don't bump for an ordinary fix.**
A workflow (`.github/workflows/version-bump.yml`, `scripts/auto_bump_version.py`) runs on push to `main` and patch-bumps any plugin whose files changed since its version last changed.

**A minor or major bump is still your call, made in the PR.**
When a change is a new feature or a breaking change rather than a fix, bump the `version` field in that plugin's `.claude-plugin/plugin.json` yourself (e.g. `1.3.14` → `1.4.0`) in the same PR - the auto-bump only ever increments the patch digit, and it counts changes from your bump onward, so a manual bump you make is never double-bumped.

---

## safe-compounds

Before changing safe-compounds, read [`plugins/safe-compounds/README.md`](plugins/safe-compounds/README.md): its philosophy, the three decisions, configuration, where to add a new safe command, and where each module's rules are written down.

Document a safe-compounds rule where it is implemented - in the code's docstring or comment, or in the table entry that holds it - so the description changes in the same diff as the behavior.
The README changes when something in the list above does.
