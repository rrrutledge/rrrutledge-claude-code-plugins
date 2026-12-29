"""Two messages from one sender, in one second, under one subject, stay two items.

On 2026-12-04 GitLab sent "Merge request !4 was approved" and a review comment asking Russell to merge,
both at 13:57:19Z under one subject. Both got the id outlook-graph-20261204-135719-gitlab-re-infrastructure,
so the poller triaged the approval alone, filed both as fyi under its verdict, and the comment was lost.

Run directly:
    python plugins/drainer/tests/test_same_second_ids.py
"""
import importlib.util
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT = os.path.abspath(os.path.join(HERE, ".."))
SCRIPTS = os.path.join(PLUGIN_ROOT, "skills", "drainer", "scripts")
PROVIDERS = os.path.join(PLUGIN_ROOT, "skills", "drainer", "providers")

sys.path.insert(0, SCRIPTS)
import provider_base  # noqa: E402

provider_base.bg_session.PAUSED_PATH = os.path.join(tempfile.mkdtemp(), "paused.json")  # not the machine's record


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


from load_script import load_poller  # noqa: E402
poller = load_poller()
import judging  # noqa: E402
failures = []


def check(name, got, want):
    if got == want:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}\n         got:  {got!r}\n         want: {want!r}")
        failures.append(name)


def adapter(file, name):
    """An adapter's Provider built without its __init__, which locates a helper script."""
    cls = load(os.path.join(PROVIDERS, file), name).Provider
    return cls.__new__(cls)


class Listing(provider_base.ProviderBase):
    """An adapter whose enumerate returns fixed items."""

    def __init__(self, provider, items):
        self.provider, self.items, self.name = provider, items, provider.name

    def enumerate(self, limit):
        return [dict(it) for it in self.items]

    def stable_id(self, item):
        return self.provider.stable_id(item)

    def legacy_ids(self, item):
        return self.provider.legacy_ids(item)


def collect(provider, items, seen=None):
    runtime = tempfile.mkdtemp()
    with open(os.path.join(runtime, "seen.json"), "w", encoding="utf-8") as f:
        json.dump({provider.name: {i: {"triage": "fyi"} for i in (seen or ())}}, f)
    new, _, _ = poller.collect_new(Listing(provider, items), {"runtime_dir": runtime})
    return new


outlook = adapter("outlook-graph-adapter.py", "outlook_adapter")
SUBJECT = "Re: infrastructure | Wire a google-workspace group for the DNS jobs (!4)"
envelope = {"received": "2026-12-04T13:57:19Z", "from": "GitLab", "fromAddress": "gitlab@mg.gitlab.com",
            "subject": SUBJECT, "conversationId": "AAQkADconv4", "hasAttachments": False}
approval = {**envelope, "id": "AAMkADmsg-mYVAAA", "preview": "Merge request !4 was approved by Raimund"}
comment = {**envelope, "id": "AAMkADmsg-mYVwAA",
           "preview": "Raimund commented: I'll leave the merge to you once the pipeline is green."}
OLD_ID = "outlook-graph-20261204-135719-gitlab-re-infrastructure"

print("outlook-graph: the 2026-12-04 GitLab pair")
check("the old scheme gave both one id", {outlook.legacy_ids(approval)[0], outlook.legacy_ids(comment)[0]}, {OLD_ID})
check("now they get two ids", outlook.stable_id(approval) != outlook.stable_id(comment), True)
check("each id keeps the readable part", all(outlook.stable_id(m).startswith(OLD_ID + "-") for m in (approval, comment)), True)
check("ids are stable across cycles", outlook.stable_id(dict(approval)), outlook.stable_id(approval))
check("ids stay within 72 characters",
      len(outlook.stable_id({**approval, "subject": "Supercalifragilistic expialidocious antidisestablishment"})) <= 72, True)

print("\nevery adapter that built ids from sender, time and subject")
for file, base, key in (("gmail-adapter.py", envelope, "id"),
                        ("outlook-graph-junk-adapter.py", envelope, "id"),
                        ("outlook-rest-adapter.py", {**envelope, "from": {"address": "gitlab@mg.gitlab.com"}},
                         "internetMessageId"),
                        ("teams-adapter.py", {"label": "Raimund", "lastMessage": {"time": "2026-12-04T13:57:19Z",
                                                                                  "preview": "can you merge"}}, "id")):
    p = adapter(file, file.replace("-", "_")[:-3])
    a, b = {**base, key: "first-object"}, {**base, key: "second-object"}
    check(f"{p.name}: same readable part, two ids",
          (p.legacy_ids(a) == p.legacy_ids(b), p.stable_id(a) != p.stable_id(b)), (True, True))

rest = adapter("outlook-rest-adapter.py", "outlook_rest_move")
moved = {**envelope, "internetMessageId": "<abc@gitlab>"}
check("outlook-rest: a folder move that changes the REST id keeps the item id",
      rest.stable_id({**moved, "id": "before-move"}), rest.stable_id({**moved, "id": "after-move"}))

gm = adapter("gmail-adapter.py", "gmail_seq")
check("gmail: a message without a Message-ID keeps its id when its inbox position shifts",
      gm.stable_id({**envelope, "id": "seq-37", "uid": 9001}), gm.stable_id({**envelope, "id": "seq-36", "uid": 9001}))

print("\ncollect_new: both messages come through, and handled mail stays seen")
new = collect(outlook, [approval, comment])
check("both are new, under distinct ids", sorted(it["_id"] for it in new),
      sorted([outlook.stable_id(approval), outlook.stable_id(comment)]))
check("a message recorded under the old id stays seen", collect(outlook, [approval, comment], seen=[OLD_ID]), [])
check("one message recorded under its new id leaves only the other",
      [it["id"] for it in collect(outlook, [approval, comment], seen=[outlook.stable_id(approval)])], [comment["id"]])


check("the backlog count leaves out a message queued under its old id",
      Listing(outlook, [approval, comment]).pending_summary(exclude_ids={OLD_ID}, limit=50)["count"], 0)

print("\ntriage: each message is judged on its own content")
judging._triage_brain = lambda *a, **k: ""
judging._triage_one = lambda it, *a, **k: {
    "id": it["_id"], "bucket": "needs-you" if "merge to you" in it["preview"] else "fyi"}
verdicts, unavailable = judging.triage(new, None, None, None, {"outlook-graph": outlook})
check("the approval is fyi, the comment needs Russell",
      (verdicts[outlook.stable_id(approval)]["bucket"], verdicts[outlook.stable_id(comment)]["bucket"]),
      ("fyi", "needs-you"))
check("nothing held", unavailable, set())

print("\ncapture: each message gets its own files")
runtime = tempfile.mkdtemp()
captured = load(os.path.join(PROVIDERS, "outlook-graph-adapter.py"), "outlook_capture")
captured.run_node = lambda *a, **k: type("R", (), {"returncode": 0, "stdout": "body", "stderr": ""})()
writer = captured.Provider.__new__(captured.Provider)
writer.mailjs = "mail.js"
paths = []
for it in new:
    it["_bucket"] = verdicts[it["_id"]]["bucket"]
    paths.append(writer.capture(it, it["_id"], runtime))
records = [json.load(open(p, encoding="utf-8")) for p in paths]
check("two item files", len(set(paths)), 2)
check("each file holds its own message and verdict",
      sorted((r["messageId"], r["triage"]) for r in records),
      sorted([(approval["id"], "fyi"), (comment["id"], "needs-you")]))

print("\none conversation, one worker: the pair shares a conversation key")
check("same key", outlook.conversation_key(approval) == outlook.conversation_key(comment) is not None, True)

if failures:
    print(f"\n{len(failures)} FAILED: {failures}")
    sys.exit(1)
print("\nall passed")
