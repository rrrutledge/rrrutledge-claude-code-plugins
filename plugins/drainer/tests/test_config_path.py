"""Where the drainer reads its config: `drainer-local/config.md`, else `.claude/drainer.local.md`."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "skills", "drainer", "scripts"))

from drainer_config import read_config  # noqa: E402
from provider_base import ProviderBase, config_path  # noqa: E402

failures = []


def check(label, got, want):
    if got == want:
        print(f"  ok   {label}")
    else:
        failures.append(label)
        print(f"  FAIL {label}: got {got!r}, want {want!r}")


def write(repo, parts, provider):
    path = os.path.join(repo, *parts)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"---\nproviders:\n  {provider}:\n    account: {provider}-account\n---\n")
    return path


NEW = ("drainer-local", "config.md")
OLD = (".claude", "drainer.local.md")


def read(repo):
    provider = ProviderBase()
    names = read_config(repo)["providers"]
    block = provider._config_block(repo, names[0]) if names else ""
    return names, block.strip()


with tempfile.TemporaryDirectory() as repo:
    check("neither file: the new path is named", config_path(repo), os.path.join(repo, *NEW))
    check("neither file: nothing is configured", read(repo), ([], ""))
    old = write(repo, OLD, "teams")
    check("old file only: it is the config", config_path(repo), old)
    check("old file only: both readers read it", read(repo), (["teams"], "account: teams-account"))
    new = write(repo, NEW, "slack")
    check("both files: the new one wins", config_path(repo), new)
    check("both files: both readers read the new one", read(repo), (["slack"], "account: slack-account"))
    os.remove(old)
    check("new file only: both readers read it", read(repo), (["slack"], "account: slack-account"))

print(f"{len(failures)} check(s) FAILED" if failures else "all checks passed")
sys.exit(1 if failures else 0)
