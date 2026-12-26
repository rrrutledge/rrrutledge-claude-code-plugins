"""The messages that name an npm or yarn form the hook approves. Which calls
block is in the corpus."""
import json

import pytest

from safe_compounds.enforce import enforce_bash

SCRIPTS = {"test": "vitest run", "types": "tsc -b", "lint": "eslint src", "lint:fix": "eslint src --fix"}


@pytest.mark.parametrize("command, named", [
    ("npm exec --prefix pkg -- vitest run a.test.ts 2>&1 | tail -5", "`npm run --silent test --prefix pkg --` in place of `npm ... vitest run`"),
    ("npx --prefix pkg eslint src --fix", "`npm run --silent lint:fix --prefix pkg --`"),
    ("env -C pkg npx tsc -b", "`npm run --silent types --prefix pkg --` in place of `env -C pkg npx ... tsc -b`"),
    ("env -C pkg npm test", "`npm --prefix <folder> ...`"),
    ("env -C pkg yarn test", "`yarn --cwd <folder> ...`"),
    ("cd pkg && npm test", "npm --prefix pkg test"),
])
def test_message_names_the_approved_form(command, named, tmp_path, monkeypatch):
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "package.json").write_text(json.dumps({"scripts": SCRIPTS}), encoding="utf-8")
    monkeypatch.setenv("CLAUDE_CWD", str(tmp_path))
    assert named in (enforce_bash(command) or "")
