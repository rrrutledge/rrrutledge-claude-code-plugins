"""Tests for the self-directed (Russell-to-Russell) triage signal: provider_base.self_directed, the
ProviderBase.triage_signal default that surfaces it, and run-poller's payload merge that carries it to
the triage model. Pure functions of the enumerate fields - no network or credentials needed.

Run directly:
    python plugins/drainer/tests/test_self_directed_signal.py
"""
import importlib.util
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT = os.path.abspath(os.path.join(HERE, ".."))
SCRIPTS = os.path.join(PLUGIN_ROOT, "skills", "drainer", "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)  # run-poller imports its siblings by bare name

# Import provider_base normally (no hyphen in its name) so it registers in sys.modules and the adapters,
# which do `from provider_base import ...`, share this exact module - the identity check below relies on it.
import provider_base  # noqa: E402

poller_spec = importlib.util.spec_from_file_location("run_poller", os.path.join(SCRIPTS, "run-poller.py"))
poller = importlib.util.module_from_spec(poller_spec)
poller_spec.loader.exec_module(poller)

failures = []


def check(name, got, want):
    if got == want:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}\n         got:  {got!r}\n         want: {want!r}")
        failures.append(name)


# --- self_directed: the from-and-to-me shape -------------------------------------------------------
print("self_directed")
check("both fromMe and toMe -> self-directed", provider_base.self_directed({"fromMe": True, "toMe": True}), True)
check("own outbound reply (fromMe only) is not self-directed",
      provider_base.self_directed({"fromMe": True, "toMe": False}), False)
check("plain inbound (toMe only) is not self-directed",
      provider_base.self_directed({"fromMe": False, "toMe": True}), False)
check("neither field (a platform source) is not self-directed", provider_base.self_directed({}), False)

# --- ProviderBase.triage_signal default flags the self-note ----------------------------------------
print("\nProviderBase.triage_signal default")
base = provider_base.ProviderBase()
check("a self-note is flagged selfEmail", base.triage_signal({"fromMe": True, "toMe": True}), {"selfEmail": True})
check("his own mail to an unknown address says so and names it",
      base.triage_signal({"fromMe": True, "toMe": False, "ownMail": True, "recipients": ["new@example.com"]}),
      {"ownMail": True, "recipients": ["new@example.com"]})
check("a chat whose last message is his (Teams sets fromMe alone) carries no signal",
      base.triage_signal({"fromMe": True}), None)
check("ordinary inbound mail carries no signal", base.triage_signal({"fromMe": False, "toMe": True}), None)
check("a source without the fields carries no signal", base.triage_signal({"subject": "hi"}), None)

# The email adapters don't override triage_signal, so they inherit the flag straight from the base - the
# same fromMe/toMe fields their enumerate already carries. Assert the inheritance (class attribute, no
# instantiation) so an accidental override that drops it would fail here.
PROVIDERS = os.path.join(PLUGIN_ROOT, "skills", "drainer", "providers")


def _load_adapter(name):
    s = importlib.util.spec_from_file_location(f"{name}_adapter", os.path.join(PROVIDERS, f"{name}-adapter.py"))
    mod = importlib.util.module_from_spec(s)
    s.loader.exec_module(mod)
    return mod.Provider


for adapter in ("outlook-graph", "gmail"):
    check(f"{adapter} inherits the base triage_signal (no override)",
          _load_adapter(adapter).triage_signal is provider_base.ProviderBase.triage_signal, True)

# --- enumerate recognizes his own addresses --------------------------------------------------------
print("\nenumerate over a listing")
ME, FAMILY, OTHER = "me@example.com", "Me@Family.example", "pat@example.com"


def listed(sender, *to):
    return {"id": f"{sender}>{to}", "fromAddress": sender, "recipients": list(to), "fromMe": sender == ME,
            "toMe": ME in to}


CASES = [("a note to a listed address", listed(ME, FAMILY), "note"),
         ("a note to the mailbox itself", listed(ME, ME), "note"),
         ("a note from a listed address", listed(FAMILY, ME), "note"),
         ("his mail to an unknown address", listed(ME, "new@example.com"), "own mail"),
         ("his mail to someone else and himself", listed(ME, OTHER, ME, FAMILY), "own mail"),
         ("his mail with no recipient shown", listed(ME), "own mail"),
         ("mail from someone else", listed(OTHER, ME), None)]


def kind(message):
    signal = base.triage_signal(message) or {}
    return "note" if signal.get("selfEmail") else "own mail" if signal.get("ownMail") else None


def enumerated(name, own):
    provider_class = _load_adapter(name)
    adapter = provider_class.__new__(provider_class)
    adapter.mailjs = adapter.gmailjs = "unused"
    adapter.own_addresses = own
    listing = json.dumps([message for _, message, _ in CASES])
    result = type("Result", (), {"returncode": 0, "stdout": listing, "stderr": ""})
    provider_class.enumerate.__globals__["run_node"] = lambda *a, **k: result
    return adapter.enumerate(50)


for name in ("outlook-graph", "gmail"):
    out = enumerated(name, [ME, FAMILY])
    check(f"{name}: no listed message is dropped", [m["id"] for m in out], [m["id"] for _, m, _ in CASES])
    for (label, _, want), message in zip(CASES, out):
        check(f"{name}: {label} -> {want}", kind(message), want)
    check(f"{name}: only the note from his other address is marked as such",
          [label for (label, _, _), m in zip(CASES, out) if m.get("fromOtherAddress")], ["a note from a listed address"])
    check(f"{name}: with no own_addresses a note to the mailbox itself is still a note",
          kind(enumerated(name, ())[1]), "note")
older = {"fromAddress": ME, "fromMe": True, "toMe": True}
check("a listing with no recipients keeps the script's own answer",
      kind(provider_base.ProviderBase().mark_own_mail([older])[0]), "note")
check("a Junk listing is left unmarked",
      [m for m in enumerated("outlook-graph-junk", [ME, FAMILY]) if "ownMail" in m or "fromOtherAddress" in m], [])

config_repo = tempfile.mkdtemp(prefix="own-addresses-")
os.makedirs(os.path.join(config_repo, ".claude"))
with open(os.path.join(config_repo, ".claude", "drainer.local.md"), "w", encoding="utf-8") as f:
    f.write(f"---\nproviders:\n  outlook-graph: {{}}\nown_addresses: [{ME}, {FAMILY}]  # mine\n---\n")
cfg = poller.read_config(config_repo)
check("own_addresses is read from drainer.local.md", cfg["own_addresses"], [ME, FAMILY])
loaded = provider_base.load_providers(["outlook-graph"], [PROVIDERS], cfg=cfg)
check("and reaches the adapter", [p.own_addresses for p in loaded], [[ME, FAMILY]])

# --- the payload merge carries the flag to the model ----------------------------------------------
print("\n_triage_payload_item merge")
self_note = {"_id": "outlook-graph-1", "_source": "outlook-graph", "from": "Russell <russell.rutledge@outlook.com>",
             "subject": "New jobs", "received": "2026-09-10T12:00:00Z", "isRead": False,
             "fromMe": True, "toMe": True}
signal = base.triage_signal(self_note)
merged = poller._triage_payload_item(self_note, "stop applying to lower-level jobs", signal)
check("selfEmail lands in the triage payload", merged.get("selfEmail"), True)
check("the body text is carried as preview", merged.get("preview"), "stop applying to lower-level jobs")
check("the envelope from is preserved", merged.get("from"), "Russell <russell.rutledge@outlook.com>")

ordinary = {"_id": "outlook-graph-2", "_source": "outlook-graph", "from": "Bob <bob@x.com>",
            "subject": "Lunch?", "received": "2026-09-10T12:00:00Z", "isRead": False}
plain = poller._triage_payload_item(ordinary, "want to grab lunch?", base.triage_signal(ordinary))
check("ordinary mail gets no selfEmail key", "selfEmail" in plain, False)

print(f"\n{'FAILED: ' + ', '.join(failures) if failures else 'all checks passed'}")
sys.exit(1 if failures else 0)
