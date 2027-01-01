"""orphan-sessions poller adapter - crash-recovered Claude Code sessions.

A thin ProviderBase wrapper, same shape as every other drainer provider, but around
something session-mgr already owns rather than an external service: the live-session
registry, the SessionStart/SessionEnd hooks that maintain it, and the crash-detection logic
in find-orphans.py. This adapter locates and shells out to the newest INSTALLED session-mgr
plugin's find-orphans.py (the same version-pinned resolver pattern the drainer's
close-session.py already uses to reach session-mgr's end-session.py) rather than
re-implementing any registry/liveness logic here.

Unlike every other source, this one has no draft/reply/CLEAR cycle - resuming the session
itself, in the background, IS the whole action. See orphan-sessions-provider.md for the (empty)
worker-facing contract, launching.py for the dedicated spawn_resume() path, and run-poller.py for the
deterministic pre-triage bypass (this source never reaches the AI triage call).

id scheme: `orphan-<session_id>-<slug(ended_at or started_at)>` - see stable_id() for why that
stamp (not just session_id) is baked into the id. No body file - capture() writes only
`<id>.json`.
"""
import json
import os
import sys
from datetime import datetime, timezone

_SCRIPTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)
from provider_base import (  # noqa: E402
    account_names, bg_session, NODE_TIMEOUT_SECONDS, NO_WINDOW, ProviderBase, ProviderError, orphan_session_name, run_subprocess_bounded, slug)

# The scan waits on `claude agents` once per account and on respawn/stop calls of up to 60s each,
# so its own bounds exceed any short limit; this covers them.
SCAN_TIMEOUT_SECONDS = NODE_TIMEOUT_SECONDS

_REL_FIND_ORPHANS = os.path.join("skills", "resume-sessions", "scripts", "find-orphans.py")


def _parse_version(name):
    try:
        return tuple(int(p) for p in name.split("."))
    except ValueError:
        return (0, 0, 0)


def _find_orphans_script():
    """Locate the newest INSTALLED session-mgr plugin's find-orphans.py - same version-sort
    resolver pattern as the drainer's close-session.py, so this adapter is never tied to a
    floating working-clone branch of session-mgr. Falls back to the working-clone path when
    no installed copy exists yet (a fresh dev machine)."""
    base = os.path.expanduser(os.path.join(
        "~", ".claude", "plugins", "cache", "rrrutledge-claude-code-plugins", "session-mgr"))
    if os.path.isdir(base):
        for version in sorted(os.listdir(base), key=_parse_version, reverse=True):
            candidate = os.path.join(base, version, _REL_FIND_ORPHANS)
            if os.path.isfile(candidate):
                return candidate
    # From plugins/drainer/skills/drainer/providers up to plugins/, then into session-mgr.
    fallback = os.path.abspath(os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "..",
        "session-mgr", _REL_FIND_ORPHANS))
    if os.path.isfile(fallback):
        return fallback
    raise ProviderError(
        "Could not locate session-mgr's find-orphans.py (no installed copy and no "
        "working-clone fallback).", kind="config")


class Provider(ProviderBase):
    name = "orphan-sessions"
    always_needs_you = "resume"  # an orphaned session unconditionally needs resuming

    def enumerate(self, limit):
        script = _find_orphans_script()
        try:
            result = run_subprocess_bounded(
                [sys.executable, script], timeout=SCAN_TIMEOUT_SECONDS, creationflags=NO_WINDOW)
        except OSError as e:
            raise ProviderError(f"orphan-sessions: failed running find-orphans.py: {e}",
                                kind="auth")
        if getattr(result, "timed_out", False):
            raise ProviderError(
                f"orphan-sessions: find-orphans.py timed out after {SCAN_TIMEOUT_SECONDS}s",
                kind="timeout")
        if result.returncode != 0:
            raise ProviderError(
                f"orphan-sessions: find-orphans.py exited {result.returncode}: "
                f"{result.stderr.strip()[:300]}", kind="auth")
        try:
            orphans = json.loads(result.stdout or "[]")
        except ValueError as e:
            raise ProviderError(f"orphan-sessions: find-orphans.py returned invalid JSON: {e}",
                                kind="auth")
        items = []
        for o in orphans[:limit]:
            items.append({
                "session_id": o.get("session_id"),
                "cwd": o.get("cwd"),
                "started_at": o.get("started_at"),
                "ended_at": o.get("ended_at"),
                "waiting": o.get("waiting"),
                "noAnswerFrom": o.get("no_answer_from"),
                "needsThisComputer": True,  # its history is here; another computer resumes its own
                # Orders orphans against each other (most recently ended first) and decides
                # which ones are recent enough to lead the needs-you queue - see order_needs
                # in dispatch.py. One whose wait got no answer carries no time, which reads as recent: it
                # is newly an orphan, however long ago it paused.
                "received": "" if o.get("no_answer_from") else o.get("ended_at") or o.get("started_at") or "",
            })
        return items

    def stable_id(self, item):
        # Baking a timestamp into the id (not just session_id) means a session already
        # auto-resumed once, that later ends AGAIN, gets a fresh id the second time, so it
        # resurfaces as a new item instead of staying permanently seen after the first resume.
        # A session found through its job record carries ended_at - when the service last touched the
        # job, which advances each time the session ends again. Any other session carries only started_at,
        # which SessionStart advances when the resume re-registers it. Same idiom the trello
        # adapter uses baking a card's go-live date into its id.
        stamp = slug(item.get("ended_at") or item.get("started_at"), 32) or "unknown"
        return f"orphan-{item.get('session_id')}-{stamp}"

    def account_for(self, item):
        """The named account already holding the session, where its resume stays."""
        return bg_session.session_account(item["session_id"]) if account_names() else None

    def triage_text(self, item):
        """The session's own name, for a mode's check (opening.py): triage never runs on this source."""
        return orphan_session_name(item.get("session_id")) or ""

    def capture(self, item, iid, runtime_dir):
        items_dir = os.path.join(runtime_dir, "items")
        os.makedirs(items_dir, exist_ok=True)
        record = {
            "id": iid,
            "source": self.name,
            "triage": item.get("_bucket", "needs-you"),
            "kind": item.get("_kind", "resume"),
            "triageReason": item.get("_triageReason"),
            "session_id": item.get("session_id"),
            "cwd": item.get("cwd"),
            "started_at": item.get("started_at"),
            "ended_at": item.get("ended_at"),
            "ts": datetime.now(timezone.utc).isoformat(),
        }
        json_file = os.path.join(items_dir, f"{iid}.json")
        with open(json_file, "w", encoding="utf-8") as f:
            json.dump(record, f, indent=2)
        return json_file
