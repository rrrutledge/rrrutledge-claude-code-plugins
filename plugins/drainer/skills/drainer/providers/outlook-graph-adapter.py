"""outlook-graph poller adapter - Microsoft Graph mail via the ms-graph skill's mail.js.

All outlook-graph mechanics live HERE, alongside the prose contract in
`outlook-graph-provider.md`: locating mail.js, the `--list-inbox --json` enumerate, the Graph id
scheme, and the captured item shape. The poller (`scripts/run-poller.py`) loads this adapter
dynamically and drives it through the `ProviderBase` interface - it contains no Outlook specifics.
"""
import json
import os
import re
import sys
from datetime import datetime, timezone

# scripts/ is on sys.path (the poller inserts it); fall back to a relative add when run standalone.
_SCRIPTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)
from provider_base import (ProviderBase, ProviderError, run_node, readable_id, tagged_id, find_skill_script,  # noqa: E402
                           node_failure_kind, parse_email_auth, parse_attachments, parse_inline_images,
                           drop_look_line, attachments_section)


class Provider(ProviderBase):
    name = "outlook-graph"
    _shows = None  # message id -> `--show` output, filled by triage_text

    def __init__(self):
        self.mailjs = self._find_mail_js()

    @staticmethod
    def _find_mail_js():
        path = find_skill_script(__file__, "ms-graph", os.path.join("scripts", "mail.js"))
        if not path:
            raise ProviderError("Could not locate ms-graph mail.js for outlook-graph.", kind="config")
        return path

    def enumerate(self, limit):
        res = run_node([self.mailjs, "--list-inbox", "--json", f"--top={limit}"])
        if res.returncode != 0:
            raise ProviderError(f"outlook-graph enumerate failed: {res.stderr.strip()[:300]}",
                                kind=node_failure_kind(res.stderr))
        msgs = json.loads(res.stdout or "[]")
        return [m for m in msgs if not self._own_outbound_reply(m)]

    @staticmethod
    def _own_outbound_reply(m):
        """True for a message Russell sent to other people that surfaced back in his inbox (a reply
        threaded into the conversation, e.g. his "RE: Travel plans" to a family member). That is his own outbound
        side, not inbound mail to triage - dropping it here keeps his replies out of the queue. A genuine
        self-note (he is a recipient, so `toMe` is set) is preserved: it's a task he captured for himself.
        `fromMe`/`toMe` come from mail.js, which resolves the mailbox owner's own address."""
        return bool(m.get("fromMe")) and not bool(m.get("toMe"))

    def still_in_inbox_ids(self):
        res = run_node([self.mailjs, "--list-inbox", "--json", "--top=500"])
        if res.returncode != 0:
            return None
        try:
            msgs = json.loads(res.stdout or "[]")
        except ValueError:
            return None
        return {m["id"] for m in msgs if m.get("id")}

    def screen_signal(self, item):
        """Surface this message's envelope-authentication verdict into the security screen payload. Runs
        `mail.js --auth` for the message (the SPF/DKIM/DMARC headers the receiving system stamped on
        arrival, from the same internetMessageHeaders --unsubscribe reads), then parse_email_auth turns
        the raw Authentication-Results / Received-SPF values into the compact summary the screen weighs.
        Returns None on any fetch/parse miss so a missing signal never blocks screening (the screen still
        judges the content)."""
        message_id = item.get("id")
        if not message_id:
            return None
        res = run_node([self.mailjs, f"--auth={message_id}"])
        if res.returncode != 0:
            return None
        try:
            data = json.loads(res.stdout or "{}")
        except ValueError:
            return None
        return parse_email_auth(data.get("fromAddress") or item.get("fromAddress"),
                                data.get("authenticationResults"), data.get("receivedSpf"))

    def triage_text(self, item):
        """The preview triage reads, headed by the message's `Attachments:` and `Inline images:` lines, so
        triage sees what a reader sees on opening the message. Each message takes its own `--show`: the
        listing flags file attachments alone, and says nothing about an image the body shows."""
        preview = item.get("preview") or ""
        # The content hash, triage, and the screen each ask within one cycle, so one read serves all three.
        if self._shows is None:
            self._shows = {}
        text = self._shows.get(item["id"])
        if text is None:
            show = run_node([self.mailjs, f"--show={item['id']}"])
            if show.returncode != 0:
                return preview
            text = self._shows[item["id"]] = show.stdout
        found = (("Attachments", parse_attachments(text)), ("Inline images", parse_inline_images(text)))
        lines = [f"{label}: {' | '.join(names)}" for label, names in found if names]
        return "\n".join(lines) + f"\n\n{preview}" if lines else preview

    def _fetch_body(self, item):
        """The message body, for relay-correspondent extraction when a relay's name isn't already in the
        subject/preview. Only reached for a recognized relay sender whose cheap fields missed, so this
        per-item Graph fetch stays rare."""
        show = run_node([self.mailjs, f"--show={item['id']}"])
        return show.stdout if show.returncode == 0 else ""

    def thread_state(self, item):
        """The conversation's messages across every folder (Russell's sent replies and any staged draft
        included), plus whether the item carries a List-Unsubscribe header, its RFC822 Message-ID, and
        whether another mailbox auto-forwarded it here (`forwarded`, from Gmail's X-Forwarded-For)."""
        res = run_node([self.mailjs, f"--thread={item.get('conversationId')}", "--json"])
        if res.returncode != 0:
            return None
        try:
            msgs = json.loads(res.stdout or "[]")
        except ValueError:
            return None
        headers = {}
        message_id = item.get("id") or item.get("messageId")
        if message_id:
            auth = run_node([self.mailjs, f"--auth={message_id}"])
            if auth.returncode != 0:
                return None
            try:
                headers = json.loads(auth.stdout or "{}")
            except ValueError:
                return None
        return {"messages": msgs, "hasDraft": any(m.get("isDraft") for m in msgs),
                "listUnsubscribe": bool(headers.get("listUnsubscribe")),
                "rfc822MessageId": headers.get("internetMessageId") or "",
                "forwarded": bool(headers.get("forwardedFor")),
                "link": item.get("webLink") or item.get("url") or ""}

    def stage_reply(self, item, body_file):
        """A reply-all draft in the thread."""
        message_id = item.get("id") or item.get("messageId")
        staged = run_node([self.mailjs, "--reply", f"--message-id={message_id}", f"--body-file={body_file}"])
        m = re.search(r"^draft-id: (\S+)", staged.stdout or "", re.MULTILINE)
        if staged.returncode != 0 or not m:
            raise ProviderError(f"outlook-graph reply draft failed: {(staged.stderr or staged.stdout).strip()[:300]}")
        return m.group(1)

    def send_draft(self, item, draft_id, body_file):
        sent = run_node([self.mailjs, "--send-draft", f"--message-id={draft_id}"])
        if sent.returncode != 0:
            raise ProviderError(f"outlook-graph reply send failed: {sent.stderr.strip()[:300]}")
        return {"draftId": draft_id, "conversationId": item.get("conversationId")}

    def delete_draft(self, draft_id):
        return run_node([self.mailjs, f"--delete-draft={draft_id}"]).returncode == 0

    def clear(self, item):
        """Archive a message (the provider CLEAR: `mail.js --delete` moves it to Archive, reversible and
        still searchable). Returns True on success, False on failure - see ProviderBase.clear for why the
        poller can call this without risk of losing the item."""
        res = run_node([self.mailjs, f"--delete={item['id']}"])
        return res.returncode == 0

    def conversation_key(self, item):
        conversation = item.get("conversationId")
        return f"{self.name}|{conversation}" if conversation else None

    def _readable_id(self, item):
        digits = "".join(c for c in (item.get("received") or "") if c.isdigit())
        recv = f"{digits[:8]}-{digits[8:14]}{digits[14:17]}"  # YYYYMMDD-HHMMSS(ms)
        return readable_id(self.name, recv, (item.get("fromAddress") or item.get("from") or "").split("@")[0],
                           "-".join((item.get("subject") or "").split()[:3]))

    def stable_id(self, item):
        # Tagged with the Graph message id: two messages can share sender, second and subject.
        return tagged_id(self._readable_id(item), item.get("id"))

    def legacy_ids(self, item):
        return (self._readable_id(item),)

    def capture(self, item, iid, runtime_dir):
        items_dir = os.path.join(runtime_dir, "items")
        os.makedirs(items_dir, exist_ok=True)
        email_file = os.path.join(items_dir, f"{iid}.email.md")
        show = run_node([self.mailjs, f"--show={item['id']}"])
        body = show.stdout if show.returncode == 0 else "(could not load body)"
        att_dir = os.path.join(items_dir, f"{iid}.attachments")
        images = parse_inline_images(body)
        if parse_attachments(body) or images:
            run_node([self.mailjs, f"--get-attachments={item['id']}", "--content-only", f"--out-dir={att_dir}"])
        body = drop_look_line(body)
        with open(email_file, "w", encoding="utf-8") as f:
            f.write(f"# {item.get('subject')}\n\nFrom: {item.get('from')}\nReceived: {item.get('received')}\n"
                    f"Link: {item.get('webLink')}\nMessageId: {item['id']}\n\n---\n\n{body}\n"
                    f"{attachments_section(att_dir, images)}")
        record = {
            "id": iid, "source": self.name, "triage": item["_bucket"], "kind": item.get("_kind"),
            "triageReason": item.get("_triageReason"),
            "from": item.get("from"), "subject": item.get("subject"), "received": item.get("received"),
            "snippet": item.get("preview"), "url": item.get("webLink"), "messageId": item["id"],
            "conversationId": item.get("conversationId"),
            "correspondent": item.get("_correspondent"), "emailFile": email_file,
            "ts": datetime.now(timezone.utc).isoformat(),
        }
        json_file = os.path.join(items_dir, f"{iid}.json")
        with open(json_file, "w", encoding="utf-8") as f:
            json.dump(record, f, indent=2)
        return json_file
