"""Test for search_around.py's session search: a loose term match (case, spacing, CamelCase), the
title and snippets of a hit, and the three things it skips - this session's own transcript, a session
about the same captured item, and a live-session listing that merely names the item's subject - and
its provider-records search: only an enabled provider that keeps records is searched; its time limits:
a source that stalls or fails is named, with what it found; the multi-process session scan; and the search of
another computer's sessions, answered by run-poller.py --search.

Run directly:
    python plugins/drainer/tests/test_search_around.py
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "skills", "drainer", "scripts"))
import search_around  # noqa: E402

failures = []


def check(name, got, want):
    if got == want:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}\n         got:  {got!r}\n         want: {want!r}")
        failures.append(name)


def write_session(projects, sid, title, messages):
    d = projects / "C--repo"
    d.mkdir(parents=True, exist_ok=True)
    lines = [{"type": "custom-title", "customTitle": title, "sessionId": sid}]
    for role, text in messages:
        lines.append({"type": role, "message": {"role": role, "content": text}})
    (d / f"{sid}.jsonl").write_text("\n".join(json.dumps(x) for x in lines), encoding="utf-8")


check("CamelCase splits", search_around.term_words("AcmeCorp"), ["Acme", "Corp"])
check("hyphen splits", search_around.term_words("acme-corp"), ["acme", "corp"])
check("lowercase-led brand stays whole", search_around.term_words("eBay"), ["eBay"])
check("acronym run splits", search_around.term_words("HSABank"), ["HSA", "Bank"])
check("term matches whole words only",
      bool(search_around.compile_terms(["Dan"])[0][1].search("Jordan danced")), False)
check("empty terms dropped", [t for t, _ in search_around.compile_terms(["", "-", "Acme"])], ["Acme"])

def sessions(terms, exclude_id=None):
    found = {}
    search_around.search_sessions(search_around.compile_terms(terms), exclude_id, found)
    return search_around._rank_sessions(found["hits"])


with tempfile.TemporaryDirectory() as tmp:
    projects = Path(tmp)
    search_around.transcripts = lambda: projects.glob("*/*.jsonl")
    write_session(projects, "aaaa1111", "Find short-term coverage for the kids", [
        ("user", "Find the kids short-term coverage"),
        ("assistant", "Submitted the Acme Corp Basic policy for Jordan; the eSignature goes to Outlook."),
    ])
    write_session(projects, "eeee5555", "Background check", [
        ("user", "Start the background check"),
        ("assistant", "- Sent the AcmeCorp form (background check pending)"),
    ])
    write_session(projects, "bbbb2222", "Outlook: AcmeCorp has sent you an invite", [
        ("user", "Handle the item outlook-graph-20261124-mail-acmecorp"),
        ("assistant", "AcmeCorp invite for Jordan"),
    ])
    write_session(projects, "cccc3333", "Gmail: unrelated sponsor reply", [
        ("user", "Handle the sponsor email.\nLive sessions:\n- Outlook: AcmeCorp has sent you an invite to sig (background, blocked)\n"),
        ("user", "Peer sessions (3):\n  Outlook: AcmeCorp has sent you an invite to sig [2173ea]  ·  bg  ·  idle  ·  started 5m ago\n"),
    ])
    write_session(projects, "gggg7777", "Paused peer listing", [
        ("user", "Other work.\n- Outlook: AcmeCorp has sent you an invite (paused, resume id 1234)\n"
                 "You were handed off from `Outlook: AcmeCorp invite`; it is not a duplicate"),
    ])
    write_session(projects, "dddd4444", "this worker", [("user", "acmecorp")])
    os.environ["CLAUDE_CODE_SESSION_ID"] = "dddd4444"

    hits = sessions(["AcmeCorp", "Jordan"], "outlook-graph-20261124-mail-acmecorp")
    check("the sign-up sessions match", [h["id"] for h in hits], ["aaaa1111", "eeee5555"])
    check("title carried", hits[0]["title"], "Find short-term coverage for the kids")
    check("both terms matched", sorted(hits[0]["matched"]), ["AcmeCorp", "Jordan"])
    check("snippet shows the spaced form", "Acme Corp Basic" in hits[0]["snippets"][0], True)

    hits = sessions(["AcmeCorp"])
    check("without --item the same-item session shows", sorted(h["id"] for h in hits),
          ["aaaa1111", "bbbb2222", "eeee5555"])

    write_session(projects, "ffff6666", "Accent case", [("user", "x"), ("assistant", "met with ÉLAN today")])
    hits = sessions(["élan"])
    check("non-ASCII term found across case", [h["id"] for h in hits], ["ffff6666"])

ADAPTER = '''from provider_base import ProviderBase, ProviderError
class Provider(ProviderBase):
    name = "{name}"
{body}
'''
with tempfile.TemporaryDirectory() as tmp:
    repo = Path(tmp)
    (repo / "drainer-local").mkdir()
    (repo / "drainer-local" / "config.md").write_text(
        "---\nproviders:\n  sheet: {}\n  plain: {}\n  broken: {}\n  gone: {}\nlocal_dir: local\n---\n", encoding="utf-8")
    adapters = repo / "local" / "providers"
    adapters.mkdir(parents=True)
    (adapters / "sheet-adapter.py").write_text(ADAPTER.format(name="sheet", body=(
        "    def search_records(self, terms):\n"
        "        return [{'title': 'Acme row', 'url': 'u', 'lines': list(terms)}]")), encoding="utf-8")
    (adapters / "plain-adapter.py").write_text(ADAPTER.format(name="plain", body="    pass"), encoding="utf-8")
    (adapters / "broken-adapter.py").write_text(ADAPTER.format(name="broken", body=(
        "    def __init__(self):\n        raise ProviderError('no token', kind='auth')")), encoding="utf-8")
    cfg = search_around.provider_config(str(repo))
    found = {name: {} for name in cfg["providers"]}
    for name in found:
        search_around.search_provider(name, cfg, ["Acme", "jo@acme.com"], found[name])
    check("a record-keeping provider is searched; one that keeps none and a missing one are skipped; an unloaded one is named",
          found,
          {"sheet": {"hits": [{"title": "Acme row", "url": "u", "lines": ["Acme", "jo@acme.com"]}]},
           "plain": {}, "broken": {"unloaded": "no token"}, "gone": {}})

release = threading.Event()


def quick(found):
    found["items"] = ["quick result"]


def stuck(found):
    found["items"] = ["found before the stall"]
    release.wait()


def broken(found):
    raise RuntimeError("boom")


def report(found, problem):
    return found.get("items", []) + ([problem] if problem else [])


out = io.StringIO()
with contextlib.redirect_stdout(out):
    printed = search_around.run_sources([(stuck, report), (quick, report), (broken, report)], 0.5)
release.set()
text = out.getvalue()
check("every source printed", printed, [True, True, True])
check("a finished source prints before a stuck one's limit",
      text.index("quick result") < text.index("found before the stall"), True)
check("a stuck source prints what it found, then that it timed out",
      "found before the stall\ntimed out after 0.5s, so the rest is unchecked" in text, True)
check("a failed source is reported", "failed: boom" in text, True)

PARALLEL_RUN = '''import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import search_around

if __name__ == "__main__":
    search_around.PARALLEL_FROM = 1
    search_around.transcripts = lambda: Path(sys.argv[2]).glob("*/*.jsonl")
    found = {}
    search_around.search_sessions(search_around.compile_terms(["AcmeCorp"]), None, found)
    print(sorted(h["id"] for h in found["hits"]), found["done"], found["total"])
'''
with tempfile.TemporaryDirectory() as tmp:
    projects = Path(tmp) / "projects"
    for i in range(20):
        write_session(projects, f"s{i:02}", "t", [("user", "AcmeCorp" if i in (3, 17) else "other")])
    runner = Path(tmp) / "run.py"
    runner.write_text(PARALLEL_RUN, encoding="utf-8")
    run = subprocess.run([sys.executable, str(runner), os.path.dirname(search_around.__file__), str(projects)],
                         capture_output=True, text=True, timeout=60)
    check("worker processes scan every transcript", (run.stdout.strip(), run.stderr), ("['s03', 's17'] 20 20", ""))

    for i in range(2):
        write_session(projects / "home" / ".claude" / "projects", f"far{i}", f"Far {i}",
                      [("user", "the item far-item-1" if i else "x"), ("assistant", "sent the AcmeCorp form")])
    poller = os.path.join(os.path.dirname(search_around.__file__), "run-poller.py")
    env = {**os.environ, "USERPROFILE": str(projects / "home"), "HOME": str(projects / "home")}
    env.pop("CLAUDE_CONFIG_DIR", None)

    def ask(computer, flags, request, timeout):
        """What `computer` answers: run-poller.py run here with a home folder of its own."""
        out = subprocess.run([sys.executable, poller, "--repo", str(projects), *flags], input=json.dumps(request),
                             env=env, capture_output=True, text=True, timeout=60)
        return search_around.computers.read_answer(out.stdout) or print(out.stdout, out.stderr)

    def far_report(ask):
        search_around.computers.ask = ask
        found, problem = {}, None
        try:
            search_around.search_sessions_on({"host": "far"}, ["AcmeCorp"], "far-item-1", found)
        except RuntimeError as e:
            problem = f"failed: {e}"
        return search_around.report_sessions(found, problem, name="FAR", host="far")

    lines = far_report(ask)
    check("another computer's sessions are searched, less the item's own", lines[0],
          "== Claude sessions on FAR, last 14 days: 1 with a match")
    check("a hit names its transcript there",
          [lines[1].startswith("- Far 0 [far0]"), lines[2].startswith("    transcript on far: "),
           lines[2].endswith("far0.jsonl")] if len(lines) > 2 else lines, [True, True, True])
    check("no answer: not searched", far_report(lambda *a, **kw: None),
          ["== Claude sessions on FAR: not searched, failed: it gave no answer"])


def slow_search(compiled, exclude_id, found):
    found.update(done=3, total=9, hits=[{"title": "T", "id": "i", "mtime": 1.8e9, "path": "p", "matched": ["b", "a"],
                                         "snippets": []}])
    release.wait()


release = threading.Event()
search_around.search_sessions = slow_search
search_around.computers.ask = lambda computer, flags, request, timeout: json.loads(json.dumps(
    search_around.answer_search({**request, "limit": 0.2})))
found = {}
search_around.search_sessions_on({"host": "far"}, ["a"], None, found)
release.set()
check("a scan there that runs out of time reports what it found and how far it got",
      search_around.report_sessions(found, None, name="FAR", host="far")[:2],
      ["== Claude sessions on FAR, last 14 days: 1 with a match",
       "   (timed out after 0.2s, so the rest is unchecked; searched the newest 3 of 9 transcripts)"])

if failures:
    print(f"\n{len(failures)} failure(s)")
    sys.exit(1)
print("\nall passed")
