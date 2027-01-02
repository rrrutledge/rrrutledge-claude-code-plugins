# Contributing

Bug reports, ideas, and pull requests are welcome.
[GOVERNANCE.md](GOVERNANCE.md) says who decides what gets in.

## Before you start

These plugins come out of daily work, mostly on Windows, and some of them assume that setup.
Reports and fixes from macOS and Linux are useful.

For a bug or a small fix, go straight to a pull request if you like.
For a new plugin, a new feature, or a change in how something behaves, [open an issue](https://github.com/rrrutledge/rrrutledge-claude-code-plugins/issues/new/choose) first, so we can agree on it before you spend the time.

Issues are public.
Leave tokens, email addresses, and private message content out of logs and screenshots.

## Make a change

1. Fork the repo and create a branch from `main`.
2. Read [CLAUDE.md](CLAUDE.md).
   It holds the engineering rules, for people and for AI assistants alike.
   The main one: behavior that can be fully specified in advance goes in a script, and the model is left the judgment calls.
3. For safe-compounds, read [its README](plugins/safe-compounds/README.md) too.
4. Run the tests for what you touched.
5. Open a pull request against `main`.

Each plugin lives in `plugins/<name>/`, with its manifest in `.claude-plugin/plugin.json`.
A new plugin also needs an entry in [`.claude-plugin/marketplace.json`](.claude-plugin/marketplace.json) and a row in the [README](README.md#plugins).

## Tests

Python tests use pytest, and JavaScript tests use Node's built-in runner:

```
python -m pytest plugins/<name>
node --test path/to/file.test.js
```

For safe-compounds, [its README](plugins/safe-compounds/README.md#tests) says which tests to run on your machine and leaves the full suite to CI.

JavaScript tests sit beside the code they cover, and some plugins need `npm install` in the folder that holds their `package.json`.
CI tests safe-compounds, session-mgr's `session_records.py`, the version-bump script, and the credential reader, including the plugins' copies of it.
For any other plugin, run its tests yourself and say in the pull request what you ran.

## Versions

[CLAUDE.md](CLAUDE.md#contributing) says when to bump a plugin's version yourself.

## The pull request

Describe what happened before and what happens now, and how you tested it.
Keep it to one change.

Contributions are released under the repo's [MIT license](LICENSE).
