"""config-edit poller adapter - the open PRs that ship-plugin's config_sync.py makes from an edit to a live Claude
config file. Each one is an item until it is merged or closed.

GitHub is asked each cycle, so a PR from any computer is found, whatever became of the run that opened it. The PRs are
in the repo of the project the drainer runs on, the one that also holds the live config.

id scheme: `config-edit-<PR number>`. An edit added to an open PR belongs to the same item.
"""
import json
import os
import sys
from datetime import datetime, timezone

_SCRIPTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)
from provider_base import NO_WINDOW, ProviderBase, ProviderError, run_subprocess_bounded  # noqa: E402

BRANCHES = "live-edit/"  # config_sync.py's BRANCHES
LISTED = 1000  # every open PR in the repo: `gh pr list --head` takes only a whole branch name, and `--search` lags
GH_TIMEOUT_SECONDS = 60


class Provider(ProviderBase):
    name = "config-edit"
    always_needs_you = "work"  # merging or closing one is Russell's decision

    def __init__(self):
        self.repo = None
        self._listing = None  # one listing serves the whole cycle

    def configure(self, cfg):
        self.repo = cfg["repo"]

    def _gh(self, *args):
        try:
            r = run_subprocess_bounded(["gh", *args], timeout=GH_TIMEOUT_SECONDS, creationflags=NO_WINDOW, cwd=self.repo)
        except OSError as e:
            raise ProviderError(f"config-edit: could not run gh: {e}", kind="config")
        if r.returncode != 0:
            raise ProviderError(f"config-edit: gh {args[1]} failed: {r.stderr.strip()[:300]}",
                                kind="timeout" if getattr(r, "timed_out", False) else "auth")
        return json.loads(r.stdout)

    def _open(self):
        if self._listing is None:
            prs = self._gh("pr", "list", "--state", "open", "--limit", str(LISTED),
                           "--json", "number,title,url,createdAt,headRefName,isCrossRepository,body")
            self._listing = [pr for pr in prs  # a fork's branch can carry any name
                             if pr["headRefName"].startswith(BRANCHES) and not pr["isCrossRepository"]]
        return self._listing

    def enumerate(self, limit):
        return [{"number": pr["number"], "subject": pr["title"], "url": pr["url"], "received": pr["createdAt"],
                 "preview": pr["body"]} for pr in self._open()[:limit]]

    def stable_id(self, item):
        return f"{self.name}-{item['number']}"

    def conversation_key(self, item):
        """The PR, so a session that paused on a change Russell asked for keeps it."""
        return f"{self.name}|{item['number']}"

    def still_in_inbox_ids(self):
        return {str(pr["number"]) for pr in self._open()}

    def finished_since(self, records):
        """A merged or closed PR, mapped to when that happened. One that can't be read is left out."""
        still_open, out = self.still_in_inbox_ids(), {}
        for iid, rec in records.items():
            if rec["messageId"] in still_open:
                continue
            try:
                closed = self._gh("pr", "view", rec["messageId"], "--json", "closedAt")["closedAt"]
            except ProviderError as e:
                print(f"  {e}; the session on PR {rec['messageId']} stays open.")
                continue
            if closed:
                out[iid] = datetime.fromisoformat(closed.replace("Z", "+00:00"))
        return out

    def capture(self, item, iid, runtime_dir):
        items_dir = os.path.join(runtime_dir, "items")
        os.makedirs(items_dir, exist_ok=True)
        json_file = os.path.join(items_dir, f"{iid}.json")
        with open(json_file, "w", encoding="utf-8") as f:
            json.dump({
                "id": iid, "source": self.name, "triage": item["_bucket"], "kind": item["_kind"],
                "subject": item["subject"], "received": item["received"], "url": item["url"],
                "messageId": str(item["number"]), "ts": datetime.now(timezone.utc).isoformat(),
            }, f, indent=2)
        return json_file
