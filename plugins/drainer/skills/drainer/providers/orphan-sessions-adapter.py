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
worker-facing contract, and run-poller.py for the dedicated spawn_resume() dispatch path and the
deterministic pre-triage bypass (this source never reaches the AI triage call).

id scheme: `orphan-<session_id>-<slug(ended_at or started_at)>` - see stable_id() for why that
stamp (not just session_id) is baked into the id. No body file - capture() writes only
`<id>.json`.

A session Russell left untouched since its last wake comes back with `card` set, and card() puts it on
a Trello card instead of waking it again: the board and list are the `card_board` / `card_list` keys of
this provider's block in `.claude/drainer.local.md`.
"""
import importlib.util
import json
import os
import re
import sys
from datetime import datetime, timezone

_SCRIPTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)
from provider_base import (  # noqa: E402
    NODE_TIMEOUT_SECONDS, NO_WINDOW, ProviderBase, ProviderError, find_skill_script, run_subprocess_bounded,
    slug)

# The card fields find-orphans adds to a session it reports for a card instead of a wake.
_CARD_FIELDS = ("card", "turns", "short_id", "name", "detail", "result", "last_message")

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


def _config_block(text, name):
    """The lines under `  <name>:` in drainer.local.md's providers block, up to the next provider key."""
    out, inside = [], False
    for line in text.splitlines():
        if re.match(rf"^  {re.escape(name)}\s*:", line):
            inside = True
        elif inside and re.match(r"^ {0,2}\S", line):
            break
        elif inside:
            out.append(line)
    return "\n".join(out)


def card_text(item):
    """(name, description) for a new card about the unfinished session `item`."""
    folder = os.path.basename((item.get("cwd") or "").rstrip("/\\"))
    name = item.get("name") or f"Session in {folder}"
    lines = ["A Claude session is still waiting on you.",
             "The drainer woke it once and it went quiet again with no reply from you, so it is here instead.", ""]
    if item.get("detail"):
        lines.append(f"Waiting on: {item['detail']}")
    if item.get("result"):
        lines.append(f"Last status: {item['result']}")
    if item.get("last_message"):
        lines += ["", "Its last message:", "", *("> " + ln for ln in item["last_message"].splitlines()), ""]
    lines += [f"Session: {name} (short id {item.get('short_id')})",
              f"Folder: {item.get('cwd')}",
              f"To pick it up: `claude attach {item.get('short_id')}`, or `claude --resume {item['session_id']}` "
              "from that folder.",
              "Close the session when the work is done, so it stops coming back."]
    return f"Unfinished session: {name}", "\n".join(lines)


class Provider(ProviderBase):
    name = "orphan-sessions"

    def __init__(self):
        self.card_board = self.card_list = None
        self._trello = None

    def configure(self, cfg):
        """Read card_board / card_list from this provider's block in `.claude/drainer.local.md`."""
        try:
            with open(os.path.join(cfg.get("repo") or "", ".claude", "drainer.local.md"), encoding="utf-8") as f:
                block = _config_block(f.read(), self.name)
        except OSError:
            return
        for key in ("card_board", "card_list"):
            m = re.search(rf"""^\s*{key}\s*:\s*(?:"([^"]*)"|'([^']*)'|([^#]*?))\s*(?:#.*)?$""", block, re.MULTILINE)
            if m:
                setattr(self, key, next(g for g in m.groups() if g is not None).strip() or None)

    def can_card(self):
        """True when a board and list are configured for new cards."""
        return bool(self.card_board and self.card_list)

    def _trello_utils(self):
        if self._trello is None:
            path = find_skill_script(__file__, "trello", os.path.join("scripts", "trello_utils.py"))
            if not path:
                raise ProviderError("orphan-sessions: the trello plugin's trello_utils.py was not found.",
                                    kind="config")
            spec = importlib.util.spec_from_file_location("trello_utils", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            self._trello = module
        return self._trello

    def _open_card(self, trello, card_id, session):
        """True when `card_id` is an open card on an open, non-terminal list, so the queue can still
        surface it; False when Trello says it is gone or it is finished. Any other failure raises."""
        try:
            card = trello.trello_request("GET", f"/cards/{card_id}", session, params={
                "fields": "closed", "list": "true", "list_fields": "name,closed"})
        except Exception as e:
            if getattr(e, "code", None) in (400, 404):
                return False
            raise
        lst = card.get("list") or {}
        return not (card.get("closed") or lst.get("closed") or trello._is_terminal_list(lst.get("name")))

    def card(self, item, card_id=None):
        """Put the unfinished session `item` on Trello: `card_id` while it is still an open card in play gets
        its Start moved to now, so it comes up again, and a dated comment; otherwise a new card goes on
        card_board / card_list. Returns (card id, link). Raises ProviderError when no board is configured
        or Trello refuses."""
        name, desc = card_text(item)
        now = datetime.now(timezone.utc)
        start = now.strftime("%Y-%m-%dT%H:%M:%S.000Z")
        try:
            trello = self._trello_utils()
            session = trello.get_trello_session()
            if card_id and self._open_card(trello, card_id, session):
                # Start first: a failure after the comment would repost it on the retry.
                card = trello.update_card(card_id, {"start": start}, session)
                stamp = now.astimezone().strftime("%Y-%m-%d %H:%M %Z")
                trello.add_comment(card_id, f"{stamp}: {desc}", session)
            else:
                if not self.can_card():
                    raise ProviderError("orphan-sessions: set card_board and card_list under orphan-sessions in "
                                        ".claude/drainer.local.md to card unfinished sessions.", kind="config")
                lists = trello.get_board_lists(self.card_board, session)
                target = next((lst for lst in lists if lst["name"] == self.card_list), None)
                if not target:
                    raise ProviderError(f"orphan-sessions: board {self.card_board} has no list named "
                                        f"{self.card_list}.", kind="config")
                card = trello.create_card(target["id"], {"title": name, "description": desc, "start": start}, session)
        except ProviderError:
            raise
        except Exception as e:
            raise ProviderError(f"orphan-sessions: carding {item.get('session_id')} failed: {e}", kind="auth")
        return card["id"], card.get("shortUrl") or card.get("url")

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
                # Orders orphans against each other (most recently ended first) and decides
                # which ones are recent enough to lead the needs-you queue - see order_needs
                # in run-poller.py.
                "received": o.get("ended_at") or o.get("started_at") or "",
                **{k: o[k] for k in _CARD_FIELDS if k in o},
            })
        return items

    def stable_id(self, item):
        # Baking a timestamp into the id (not just session_id) means a session already
        # auto-resumed once, that later ends AGAIN, gets a fresh id the second time, so it
        # resurfaces as a new item instead of staying permanently seen after the first resume.
        # A background session the service retired carries ended_at - its retirement time, which
        # advances each time the service retires it again. Any other session carries only started_at,
        # which SessionStart advances when the resume re-registers it. Same idiom the trello
        # adapter uses baking a card's go-live date into its id.
        stamp = slug(item.get("ended_at") or item.get("started_at"), 32) or "unknown"
        return f"orphan-{item.get('session_id')}-{stamp}"

    def capture(self, item, iid, runtime_dir):
        items_dir = os.path.join(runtime_dir, "items")
        os.makedirs(items_dir, exist_ok=True)
        record = {
            "id": iid,
            "source": self.name,
            "triage": item.get("_bucket", "needs-you"),
            "kind": "card" if item.get("card") else item.get("_kind", "resume"),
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
