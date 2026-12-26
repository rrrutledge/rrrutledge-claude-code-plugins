"""Tests for files posted in Slack as part of the message: slack-adapter.py's triage_text naming each file
the unread span carries (the `Attachments:` line engine/triage.md reads), and capture
saving each message's files with `slack.js --save-files` and pointing the body at the saved copies.
run_node is stubbed (the stub "downloads" by writing a file into --out-dir), so no network or credentials
are needed.

Run directly:
    python plugins/drainer/tests/test_slack_files.py
"""
import importlib.util
import json
import os
import sys
import tempfile
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT = os.path.abspath(os.path.join(HERE, ".."))
SCRIPTS = os.path.join(PLUGIN_ROOT, "skills", "drainer", "scripts")
PROVIDERS = os.path.join(PLUGIN_ROOT, "skills", "drainer", "providers")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

spec = importlib.util.spec_from_file_location("slack_adapter", os.path.join(PROVIDERS, "slack-adapter.py"))
slack_adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(slack_adapter)

failures = []


def check(name, got, want):
    if got == want:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}\n         got:  {got!r}\n         want: {want!r}")
        failures.append(name)


SHOT = {"name": "image.png", "mimetype": "image/png", "permalink": "https://x.slack.com/files/U1/F1/image.png"}
PDF = {"name": "agenda.pdf", "mimetype": "application/pdf", "permalink": "https://x.slack.com/files/U1/F2/agenda.pdf"}


def provider():
    p = slack_adapter.Provider.__new__(slack_adapter.Provider)
    p.slackjs = "slack.js"
    return p


def stub_node(calls, fail_ts=(), crash_ts=()):
    """--show returns a message carrying SHOT; --save-files writes each file it is asked about, except for a
    message whose ts is in fail_ts, where the download fails, or in crash_ts, where the run dies with no
    output."""
    def run(cmd):
        calls.append(cmd)
        opts = dict(a[2:].split("=", 1) for a in cmd[1:] if "=" in a)
        if "--show" in cmd:
            return SimpleNamespace(returncode=0, stdout=json.dumps(
                {"text": "Yes.", "permalink": "https://x.slack.com/p1", "files": [SHOT]}), stderr="")
        if "--save-files" in cmd and opts["ts"] in crash_ts:
            return SimpleNamespace(returncode=1, stdout="", stderr="Error: conversations.replies failed: invalid_auth")
        if "--save-files" in cmd:
            if opts["ts"] in fail_ts:
                out = [{"name": "image.png", "mimetype": "image/png", "error": "download failed: HTTP 403"}]
                return SimpleNamespace(returncode=1, stdout=json.dumps(out), stderr="")
            os.makedirs(opts["out-dir"], exist_ok=True)
            saved = os.path.join(opts["out-dir"], f"shot-{opts['ts']}.png")
            with open(saved, "wb") as f:
                f.write(b"\x89PNG\r\n")
            return SimpleNamespace(returncode=0, stdout=json.dumps(
                [{"name": "image.png", "mimetype": "image/png", "saved": saved}]), stderr="")
        return SimpleNamespace(returncode=1, stdout="", stderr="unexpected")
    return run


def item(**kw):
    base = {"channel": "D1", "ts": "200.0", "threadTs": "", "_bucket": "needs-you", "from": "Pat",
            "subject": "DM from Pat", "preview": "Yes.", "unreadCount": 1, "channelName": "@Pat"}
    base.update(kw)
    return base


print("triage_text - names each file in the unread span")
p = provider()
check("an image becomes an Attachments: line under the preview",
      p.triage_text(item(unread=[{"text": "Yes.", "files": [SHOT]}])),
      "Yes.\nAttachments: image.png (image/png)")
check("every file in the span shares the one line, in order",
      p.triage_text(item(unread=[{"files": [SHOT]}, {"files": [PDF]}])),
      "Yes.\nAttachments: image.png (image/png) | agenda.pdf (application/pdf)")
check("a span with no files is the preview alone",
      p.triage_text(item(unread=[{"text": "Yes."}])), "Yes.")

print("\ncapture - a single message's image is saved and the body points at it")
with tempfile.TemporaryDirectory() as tmp:
    calls = []
    slack_adapter.run_node = stub_node(calls)
    p.capture(item(unread=[{"ts": "200.0", "text": "Yes.", "files": [SHOT]}]), "slack-D1-200", tmp)
    body = open(os.path.join(tmp, "items", "slack-D1-200.slack.md"), encoding="utf-8").read()
    saved = os.path.join(tmp, "items", "slack-D1-200.attachments", "shot-200.0.png")
    check("the inline line names the saved copy", f"[Attachment: image.png (image/png)] saved: {saved}" in body, True)
    check("the body ends with an ## Attachments entry for it", "## Attachments\n\n### shot-200.0.png" in body, True)
    check("the entry says to look at the image", "open the saved file and look at it" in body, True)

print("\ncapture - a span saves each message's files, and a failed save says how to retry")
with tempfile.TemporaryDirectory() as tmp:
    calls = []
    slack_adapter.run_node = stub_node(calls, fail_ts=("101.0",), crash_ts=("102.0",))
    span = [{"ts": "100.0", "from": "Pat", "text": "here", "files": [SHOT]},
            {"ts": "101.0", "from": "Pat", "text": "and", "files": [SHOT]},
            {"ts": "102.0", "from": "Pat", "text": "?", "files": [SHOT, PDF]}]
    p.capture(item(ts="102.0", threadTs="90.0", unread=span, unreadCount=3), "slack-D1-102", tmp)
    body = open(os.path.join(tmp, "items", "slack-D1-102.slack.md"), encoding="utf-8").read()
    saves = [c for c in calls if "--save-files" in c]
    check("one save per message that carries files, in the thread",
          [(c[3], c[5]) for c in saves],
          [("--ts=100.0", "--thread-ts=90.0"), ("--ts=101.0", "--thread-ts=90.0"), ("--ts=102.0", "--thread-ts=90.0")])
    retry_cmds = [line.split("`")[1] for line in body.splitlines() if "save it with `" in line]
    check("each retry command is runnable in Git Bash (no backslashes)",
          (len(retry_cmds), any("\\" in c for c in retry_cmds)), (3, False))
    check("a run that dies with no output names its error on every file it carried",
          body.count("saving failed: Error: conversations.replies failed: invalid_auth"), 2)
    check("the saved one points at its copy", "saved: " in body and "shot-100.0.png" in body, True)
    check("the failed one names why and the command to save it",
          "not saved (download failed: HTTP 403) - save it with `node slack.js --save-files --channel=D1 --ts=101.0"
          in body, True)

print("\n_attachment_lines - save results are matched to files by id")
a, b = dict(SHOT, id="F1", name="a.png"), dict(SHOT, id="F2", name="b.png")
lines = slack_adapter._attachment_lines([a, b], [{"id": "F2", "saved": "/x/b.png"}], "cmd").splitlines()[1:]
check("a file gone from the message by save time is named so, and the other keeps its own copy",
      (lines[0].endswith(f"not saved (no longer on the message) - open {SHOT['permalink']}"),
       lines[1].endswith("saved: /x/b.png")), (True, True))

print(f"\n{'FAILED: ' + ', '.join(failures) if failures else 'all checks passed'}")
sys.exit(1 if failures else 0)
