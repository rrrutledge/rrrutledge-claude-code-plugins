"""slack poller adapter - a Slack workspace via the slack skill's slack.js (Web API).

All slack mechanics live HERE, alongside the prose contract in `slack-provider.md`: locating slack.js,
the `--list-unread --json` enumerate, the `<channel>:<ts>` id scheme, and the captured item shape. The
poller (`scripts/run-poller.py`) loads this adapter dynamically and drives it through the `ProviderBase`
interface - it contains no Slack specifics.

This is the API sibling of `gmail-adapter.py` / `outlook-graph-adapter.py`: same operations, a
different transport. slack.js talks the Slack Web API with a personal xoxc token + xoxd `d` cookie from
the environment (SLACK_BOT_TOKEN / SLACK_COOKIE_D / SLACK_TEAM_ID).

**Self-heal on auth errors lives in slack.js itself, not here.** That xoxc/cookie pair rotates
periodically (usually just the cookie, not the token); `slack.js`'s `call()` retries on `invalid_auth`
or `dbsc_cookie_invalid` with a fresh pair read from the persistent, already-logged-in
browser-chauffeur browser (the sibling `slack-token-refresh.js` - a plain, deterministic script, no AI
involved) before giving up, and persists the fresh pair to the Windows registry so the next process
(the poller's next feed cycle, a worker session, a manual run) picks it up too. This adapter never
drives that recovery itself - putting it in `slack.js`'s own call layer means EVERY command that funnels
through it (list-unread, show, mark, react, send, ...) self-heals, not just this adapter's `enumerate`.

What this adapter DOES do is tell "already tried and failed" apart from an ordinary transient auth blip,
so only the former earns an immediate diagnostic session instead of waiting for the daily digest -
see `_UNRECOVERABLE_MARKER` and the `kind="auth-unrecoverable"` it raises below, and
provider_health.py's `AUTH_FAILURE_ALERT_THRESHOLD` / `AUTH_FAILURE_ALERT_COOLDOWN_SECONDS`.
"""
import json
import os
import re
import shlex
import shutil
import sys
import textwrap
from datetime import datetime, timezone

# scripts/ is on sys.path (the poller inserts it); fall back to a relative add when run standalone.
_SCRIPTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)
from provider_base import (ProviderBase, ProviderError, run_node, find_skill_script, attachments_section,  # noqa: E402
                           BROWSER_SIGN_IN_TIMEOUT_SECONDS)

# slack.js's exact wording (see its `call()`) when ITS OWN internal auto-refresh already ran and still
# didn't clear the auth error - the strong signal that a human is needed now, not just another cycle's
# ordinary auth retry. Keep this string and slack.js's in sync if either changes.
_UNRECOVERABLE_MARKER = "auto-refresh did not fix it"


def _author_id(user_id):
    """The author's mention token after their name, so the id a worker tags in a reply is the sender's."""
    return f" <@{user_id}>" if user_id else ""


def _indented(text):
    """Indent every line of a message's text so it can't pass for a header or attachment line."""
    return textwrap.indent(text, "  ", lambda _: True)


def _attachment_lines(files, saved, save_cmd):
    """One body line per file a message carried, right after its text, so a worker sees which message
    posted it. A saved file points at its local copy (also listed under `## Attachments`). A file whose
    download or save run failed names the command that retries it, with the permalink as a fallback; a
    file slack.js can never save (deleted, external, a clip, a canvas, too large, unwritable) names why and
    the permalink. `saved` is the per-file result of `_save_files` for this message, matched to `files` by
    file id, since the save run re-reads the message and its files can have changed since enumerate."""
    if not files:
        return ""
    by_id = {r["id"]: r for r in saved if r.get("id")}
    lines = []
    for i, f in enumerate(files):
        label = f"[Attachment: {f.get('name') or '(unnamed)'} ({f.get('mimetype') or ''})]"
        if by_id and f.get("id"):
            result = by_id.get(f["id"], {"error": "no longer on the message"})
        else:
            result = saved[i] if i < len(saved) else {}
        why = result.get("error") or "saving failed"
        if result.get("saved"):
            lines.append(f"{label} saved: {result['saved']}")
        elif why.startswith(("saving failed", "download", "could not write")):
            lines.append(f"{label} not saved ({why}) - save it with `{save_cmd}` and open it before judging or "
                         f"answering, or open {f.get('permalink', '')}")
        else:
            lines.append(f"{label} not saved ({why}) - open {f.get('permalink', '')}")
    return "\n" + "\n".join(lines)


class Provider(ProviderBase):
    name = "slack"
    skip_posts = ()  # `providers.slack.skip_posts` entries, set by configure
    _skipped = ()    # the last listing's conversations holding only skipped posts

    def __init__(self):
        self.slackjs = self._find_slack_js()

    @staticmethod
    def _find_slack_js():
        path = find_skill_script(__file__, "slack", os.path.join("scripts", "slack.js"))
        if not path:
            raise ProviderError("Could not locate the slack skill's slack.js for the slack provider.",
                                kind="config")
        return path

    def configure(self, cfg):
        """`providers.slack` in drainer-local/config.md: `skip_posts`, a list of `<user id>:<text prefix>`
        entries whose unread messages never become items."""
        entries = self._list_knob(self._config_block(cfg.get("repo")), "skip_posts")
        bad = [e for e in entries if not all(e.partition(":")[::2])]
        if bad:
            raise ProviderError(f"providers.slack.skip_posts entries must be <user id>:<text prefix>: {bad}",
                                kind="config")
        self.skip_posts = entries

    def skipped(self):
        return list(self._skipped)

    def triage_signal(self, item):
        """Merge the base self-email signal with Slack's own `knownContact` flag, so the model's own
        reasoning (and the one-line `reason` it returns) already reflects that Russell has messaged
        this person/thread before - not just the deterministic post-triage override in judging.py
        that guarantees the outcome either way (see `apply_slack_overrides`)."""
        base = super().triage_signal(item)
        signal = dict(base or {})
        if item.get("knownContact"):
            signal["knownContact"] = True
        # The preview joins the span oldest first and truncates its tail, so the newest message, the one
        # the chaser test judges, can be cut off; hand it over whole.
        unread = item.get("unread") or []
        if len(unread) > 1:
            signal["newestMessage"] = f"{unread[-1].get('from') or '?'}: {unread[-1].get('text') or ''}"
        return signal or None

    def triage_text(self, item):
        """The preview, plus the `Attachments:` line an email's header carries, naming each file the unread
        span carries (engine/triage.md reads an image there as a picture that is part of the message). A
        screenshot sent as the whole answer otherwise reaches triage and the screen as its few words of text
        with no sign of the picture."""
        files = [f for m in (item.get("unread") or []) for f in (m.get("files") or [])]
        names = " | ".join(f"{f.get('name') or '(unnamed)'} ({f.get('mimetype') or 'unknown type'})" for f in files)
        return (item.get("preview") or "") + (f"\nAttachments: {names}" if files else "")

    def _save_files(self, channel, ts, thread_ts, att_dir, count):
        """Download one message's `count` files into att_dir via slack.js --save-files. Returns its per-file
        results ({name, mimetype, saved} or {..., error}). A run with no parseable output (an auth failure, a
        timeout partway through) yields one result per file carrying the run's own error, and points at
        `## Attachments` for any copy it wrote before stopping."""
        res = run_node(self._save_cmd(channel, ts, thread_ts, att_dir) + ["--json"])
        try:
            out = json.loads(res.stdout or "")
            if isinstance(out, list):
                return out
        except ValueError:
            pass
        reason = ((res.stderr or "").strip().splitlines() or ["no output"])[-1][:200]
        return [{"error": f"saving failed: {reason}; any copy saved before it stopped is under ## Attachments"}] * count

    def _save_cmd(self, channel, ts, thread_ts, att_dir):
        cmd = [self.slackjs, "--save-files", f"--channel={channel}", f"--ts={ts}", f"--out-dir={att_dir}"]
        return cmd + ([f"--thread-ts={thread_ts}"] if thread_ts else [])

    def enumerate(self, limit):
        cmd = [self.slackjs, "--list-unread", "--json", f"--top={limit}"]
        if self.skip_posts:
            cmd.append(f"--skip-posts={json.dumps(self.skip_posts)}")
        res = run_node(cmd, timeout=BROWSER_SIGN_IN_TIMEOUT_SECONDS)
        if res.returncode != 0:
            stderr = res.stderr.strip()[:300]
            # slack.js already tried its own internal auto-refresh and it still didn't clear the auth error
            # (see the module docstring) - a stronger signal than an ordinary transient auth blip, worth
            # escalating to Russell immediately rather than waiting for the once-a-day digest.
            kind = "auth-unrecoverable" if _UNRECOVERABLE_MARKER in stderr else "auth"
            raise ProviderError(f"slack enumerate failed (auth/token+cookie?): {stderr}", kind=kind)
        items = json.loads(res.stdout or "[]")
        self._skipped = [it for it in items if it.get("skipped")]
        return [it for it in items if not it.get("skipped")]

    def clear(self, item):
        """Mark a Slack conversation read (the provider CLEAR: advance the read
        cursor via `slack.js --mark`). Reversible and non-destructive - a newer message re-surfaces it.
        Returns True on success, False on failure - see ProviderBase.clear for why the poller can call
        this safely. Runs on fyi/junk items at triage, on needs-you items right after their worker
        spawns, and on `skipped()` entries at listing. The captured item body carries the whole unread span and the open worker session is the
        tracker, so advancing the read cursor here buries no ask: it is the same trade email makes when it
        archives at spawn. Slack marks read in-process over the Web API, so unlike Teams it needs no batch worker."""
        cmd = [self.slackjs, "--mark", f"--channel={item['channel']}", f"--ts={item['ts']}"]
        thread_ts = item.get("threadTs")
        if thread_ts:
            cmd.append(f"--thread-ts={thread_ts}")
        res = run_node(cmd)
        return res.returncode == 0

    # ---- conversations: read a thread, reply into it ----
    # A reply to a DM posts top-level; a reply to a channel item goes in the thread of the person's
    # message, so it never lands in the channel's main timeline.

    @staticmethod
    def _reply_thread(item):
        if item.get("threadTs"):
            return item["threadTs"]
        return item.get("ts") if item.get("channelType") == "channel" else ""

    def thread_state(self, item):
        """The conversation's recent history (Russell's own posts and his reactions marked), any staged
        draft on it, and the item's permalink."""
        channel = item.get("channel")
        hist_cmd = [self.slackjs, "--history", f"--channel={channel}", "--limit=100", "--json"]
        drafts_cmd = [self.slackjs, "--list-drafts", f"--channel={channel}", "--json"]
        post_thread = self._reply_thread(item)
        if item.get("threadTs"):
            hist_cmd.append(f"--thread-ts={item['threadTs']}")
        if post_thread:
            drafts_cmd.append(f"--thread-ts={post_thread}")
        hist_cmds = [hist_cmd]
        if post_thread and not item.get("threadTs"):
            # A channel item: Russell may have answered in the channel or in the thread under the message.
            hist_cmds.append(hist_cmd + [f"--thread-ts={post_thread}"])
        history = []
        for cmd in hist_cmds:
            hist = run_node(cmd)
            if hist.returncode != 0:
                return None
            try:
                history.extend(json.loads(hist.stdout or "[]"))
            except ValueError:
                return None
        drafts = run_node(drafts_cmd)
        if drafts.returncode != 0:
            return None
        try:
            has_draft = bool(json.loads(drafts.stdout or "[]"))
        except ValueError:
            return None
        msgs = [{"fromMe": bool(m.get("isMe")), "sent": m.get("received"), "isDraft": False,
                 "reactedByMe": any(r.get("mine") for r in m.get("reactions") or [])} for m in history]
        link = ""
        show_cmd = [self.slackjs, "--show", f"--channel={channel}", f"--ts={item.get('ts')}", "--json"]
        if item.get("threadTs"):
            show_cmd.append(f"--thread-ts={item['threadTs']}")
        show = run_node(show_cmd)
        if show.returncode == 0:
            try:
                link = json.loads(show.stdout or "{}").get("permalink") or ""
            except ValueError:
                pass
        return {"messages": msgs, "hasDraft": has_draft, "listUnsubscribe": False, "link": link}

    def reply_target(self, item):
        post_thread = self._reply_thread(item)
        return {"channel": item["channel"], **({"thread-ts": post_thread} if post_thread else {})}

    def send_reply(self, item, draft_id):
        """Send the staged draft with --keep-unread, which reads the read cursor before and after the post
        and puts it back if the post moved it, so the item stays unread. Exit 2 is a draft no longer there
        (nothing posted); exit 3 is a post whose read cursor couldn't be put back, so it went out and is
        returned with a warning rather than raised as a failed send."""
        target = [f"--{flag}={value}" for flag, value in self.reply_target(item).items()]
        res = run_node([self.slackjs, f"--send-draft={draft_id}", "--keep-unread", "--json", *target])
        if res.returncode not in (0, 3):
            detail = res.stdout.strip() if res.returncode == 2 else res.stderr.strip()
            raise ProviderError(f"slack draft send failed: {detail[:300]}")
        try:
            sent = json.loads(res.stdout or "{}")
        except ValueError:
            raise ProviderError(f"slack reply sent but its output didn't parse: {res.stdout[:300]}")
        ref = {"channel": sent.get("channel"), "ts": sent.get("ts"), "permalink": sent.get("permalink"),
               "cursor": sent.get("cursor"), "text": sent.get("text") or ""}
        if res.returncode == 3:
            ref["warning"] = "sent, but the read cursor couldn't be put back, so the conversation may now read as read"
        if sent.get("draftDeleted") is False:
            ref["warning"] = "; ".join(filter(None, [ref.get("warning"),
                                                       f"sent, but draft {draft_id} is still in Slack; delete it"]))
        return ref

    def conversation_key(self, item):
        """A thread is one conversation, keyed by its root; a DM, a group DM, or a channel's top-level
        timeline is another, keyed by the channel, since its item moves to the newest message every time
        another one arrives."""
        channel = item.get("channel")
        if not channel:
            return None
        thread = item.get("threadTs")
        return f"{self.name}|{channel}|{thread}" if thread else f"{self.name}|{channel}"

    def stable_id(self, item):
        # <channel>:<ts> is already unique per message (a Slack ts is unique within a channel); slugify
        # to a filesystem-safe id and keep it stable across cycles so seen-state dedups on it.
        #
        # One item per conversation, keyed to its latest ts - deliberately NOT one item per distinct ask.
        # A conversation that accreted several asks between reads (the graphics/logo/case-study/channel/line
        # burst) stays a single item whose body carries the whole unread span (see `capture`), and the
        # worker handles every ask before it closes (worker-core §2/§6). Splitting one conversation into
        # per-ask items would mean guessing task boundaries semantically at poll time (lossy and brittle)
        # and would fragment the read cursor, which advances per conversation, not per message. The
        # capture-the-whole-span approach is the robust path.
        raw = f"{self.name}-{item.get('channel')}-{item.get('ts')}"
        return re.sub(r"[^A-Za-z0-9]+", "-", raw).strip("-")[:72]

    def capture(self, item, iid, runtime_dir):
        items_dir = os.path.join(runtime_dir, "items")
        os.makedirs(items_dir, exist_ok=True)
        body_file = os.path.join(items_dir, f"{iid}.slack.md")
        channel, ts = item["channel"], item["ts"]
        thread_ts = item.get("threadTs") or ""
        show_cmd = [self.slackjs, "--show", f"--channel={channel}", f"--ts={ts}", "--json"]
        if thread_ts:
            show_cmd.append(f"--thread-ts={thread_ts}")
        show = run_node(show_cmd)
        text, permalink, shown_files = item.get("preview", ""), "", []
        if show.returncode == 0:
            try:
                shown = json.loads(show.stdout or "{}")
                text = shown.get("text") or text
                permalink = shown.get("permalink") or ""
                shown_files = shown.get("files") or []
            except ValueError:
                pass
        # Write the FULL unread span into the body, not only the newest message. One DM/channel/thread can
        # accrete several distinct asks between reads, and the poller's clear at spawn (advancing the read
        # cursor to `ts`) drops every still-unread message under it - so the worker must see them all here
        # to handle each one. enumerate already computed this span (same last_read snapshot, no extra API
        # call); fall back to the single shown message when it's absent (older slack.js or a lone message).
        unread = item.get("unread") or []
        # Each message's files are saved beside the body, so a posted screenshot is opened from disk like an
        # emailed one, and listed under `## Attachments` with any text extracted from it.
        # A re-capture of the same item starts from an empty folder, so its files are listed once.
        att_dir = os.path.join(items_dir, f"{iid}.attachments")
        shutil.rmtree(att_dir, ignore_errors=True)
        if not shown_files and len(unread) == 1:
            shown_files = unread[0].get("files") or []

        def file_lines(msg_ts, files):
            if not files:
                return ""
            saved = self._save_files(channel, msg_ts, thread_ts, att_dir, len(files))
            # Workers run commands in Git Bash: forward slashes and POSIX quoting survive it.
            save_cmd = shlex.join(["node"] + [a.replace("\\", "/")
                                              for a in self._save_cmd(channel, msg_ts, thread_ts, att_dir)])
            return _attachment_lines(files, saved, save_cmd)

        if len(unread) > 1:
            parts = [f"**{m.get('from') or item.get('from') or '?'}**{_author_id(m.get('fromId'))} "
                     f"({(m.get('received') or '')[:16].replace('T', ' ')}):\n{_indented(m.get('text', ''))}"
                     f"{file_lines(m.get('ts') or ts, m.get('files'))}"
                     for m in unread]
            body = (f"{len(unread)} unread messages since your last read, oldest first. Group them into "
                    "distinct asks first - several rapid-fire messages on one topic are one ask; different "
                    "topics are separate asks (the timestamps below are a tiebreaker: minutes apart leans "
                    "one ask, hours or days apart leans separate). Then handle each group as its own unit "
                    "(do the work, draft any reply). The conversation is already marked read, so this session "
                    "is its only tracker: the item is not done until every group is completed, staged as a "
                    "draft, or tracked on a follow-up card.\n\n"
                    + "\n\n".join(parts))
        else:
            body = _indented(text) + file_lines(ts, shown_files)
        with open(body_file, "w", encoding="utf-8") as f:
            f.write(f"# {item.get('subject')}\n\nFrom: {item.get('from')}{_author_id(item.get('fromId'))}\n"
                    f"Channel: {item.get('channelName')} ({channel})\nReceived: {item.get('received')}\n"
                    f"Unread messages: {item.get('unreadCount')}\n"
                    f"Link: {permalink}\nMessageRef: {channel}:{ts}\n\n---\n\n{body}\n"
                    f"{attachments_section(att_dir)}")
        # Every attachment across the captured span, flattened - shown_files for the single-message case,
        # each unread message's own files for the multi-message case. Kept on the record for other tooling;
        # the body lines above are what a worker actually reads.
        all_files = list(shown_files) if len(unread) <= 1 else [
            f for m in unread for f in (m.get("files") or [])
        ]
        record = {
            "id": iid, "source": self.name, "triage": item["_bucket"], "kind": item.get("_kind"),
            "triageReason": item.get("_triageReason"),
            "from": item.get("from"), "subject": item.get("subject"), "received": item.get("received"),
            "snippet": item.get("preview"), "url": permalink, "messageId": f"{channel}:{ts}",
            "channel": channel, "ts": ts, "threadTs": thread_ts,
            "unreadCount": item.get("unreadCount"),
            "channelType": item.get("channelType"), "channelName": item.get("channelName"),
            "knownContact": bool(item.get("knownContact")),
            "teamId": os.environ.get("SLACK_TEAM_ID"),
            "bodyFile": body_file,
            "ts_captured": datetime.now(timezone.utc).isoformat(),
        }
        if all_files:
            record["files"] = all_files
        json_file = os.path.join(items_dir, f"{iid}.json")
        with open(json_file, "w", encoding="utf-8") as f:
            json.dump(record, f, indent=2)
        return json_file
