"""Search recent Claude sessions and every Trello board for an item's names, in one command.

A worker runs this from worker-core §2's "Search around before concluding".

Each `--term` is a name or identifier: a company, platform, person, order or document number.
A term matches whole words loosely: case is ignored, and spaces, underscores, hyphens, and CamelCase
joins are optional, so `AcmeCorp` also finds "Acme Corp" and "acme-corp", and "Dan" skips "Jordan".

Sessions: every top-level transcript under each ~/.claude*/projects (and
`CLAUDE_CONFIG_DIR`'s) modified in the last `DAYS`,
except this session's own (CLAUDE_CODE_SESSION_ID) and any session whose first prompt names
`--item`'s id (the drainer's own triage and worker runs for this same item).
Each hit prints the session's title, id, last-active time, the terms it matched, and one snippet per
matched term.

Sessions on the other computers: each one in the config's `computers:` block runs the same search on its own
transcripts (`run-poller.py --search`, asked over SSH by computers.py) and prints under its own name, with each
hit's transcript path there. One that gives no answer prints as "not searched".

Trello: Trello's own card search over all of Russell's boards for each term (it matches names,
descriptions, and comments), printing the card, its link, and its last activity, plus up to 3
matching comments on each of the top `CARDS_WITH_COMMENTS` cards.
A failed Trello request prints as "(failed: ...)" and the other searches still run.

Sessions and cards rank by how many terms they matched, then by recency; the top `MAX_SHOWN` of each
print.

Provider records: every provider enabled in `--repo`'s drainer-local/config.md whose adapter keeps records of
its own (a tracking sheet; see `ProviderBase.search_records`) is searched for the same terms, and each
matching record prints in full, so an item that arrives on one source finds its record on another.

Time limit: sessions, Trello, and each provider are searched at once, and each one's results print as
soon as it finishes.
A source still running after `SOURCE_LIMIT` seconds prints what it has found so far under a "timed
out" line, so the whole run ends inside the Bash tool's 120-second default.
Another computer's scan stops after `LIMIT_THERE` seconds, so that what it found arrives in time.
Transcripts are scanned newest first, so a timed-out session search has covered the most recent ones.

CLI:
    python search_around.py --repo <config repo> --term <name> [--term <name> ...] [--item <item.json>]
"""
import argparse
import json
import multiprocessing
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout, as_completed
from datetime import datetime
from functools import partial
from pathlib import Path

import computers
import drainer_config
from drainer_config import provider_search_dirs, read_config
from provider_base import ProviderBase, config_path, find_skill_script, load_providers

DAYS = 14
CARDS_WITH_COMMENTS = 5
MAX_SHOWN = 10
SNIPPET_RADIUS = 160
SOURCE_LIMIT = 90
# How long another computer's scan may run: short of SOURCE_LIMIT by the time it can take to log in and start there.
LIMIT_THERE = SOURCE_LIMIT - 35
SCAN_PROCESSES = 8
# Below this many transcripts, starting worker processes costs more than it saves.
PARALLEL_FROM = 64
# Stripped before matching: a seed's duplicate-check list ("- <title> (background, blocked)",
# "- <title> (paused, resume id ...)", "You were handed off from `<title>`") and a ListAgents listing
# ("<title> [9147b8] · bg · idle · ...") name every live session's title, so the item's own subject
# would otherwise match every session launched while that item's worker was live.
SESSION_LIST_LINE = re.compile(
    r"(?m)^(?:\s*\d+\t)?(?:- [^\n]{1,120} \((?:background|interactive|paused|idle|busy|working|blocked|done)"
    r"(?:, [^)\n]{1,60})?\)|[^\n]{1,120} \[[0-9a-f]{6,8}\]\s+·[^\n]*|You were handed off from `[^\n]*)\s*$")


def transcripts():
    """Top-level transcripts under every Claude account's projects folder. A session's transcript is in the
    account it last ran on."""
    roots = {r for r in Path.home().glob(".claude*") if r.is_dir()}
    if os.environ.get("CLAUDE_CONFIG_DIR"):
        roots.add(Path(os.environ["CLAUDE_CONFIG_DIR"]))
    for root in roots:
        yield from (root / "projects").glob("*/*.jsonl")


def term_words(term):
    """A term's words, split on spaces, underscores, hyphens, and CamelCase joins:
    `AcmeCorp` -> ['Acme', 'Corp'], `acme-corp` -> ['acme', 'corp']."""
    spaced = re.sub(r"(?<=[a-z]{2})(?=[A-Z])|(?<=[0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", term)
    return [w for w in re.split(r"[\s_\-]+", spaced) if w]


def _strings(value):
    """Every string inside a tool call's input, so a term at a line start isn't glued to an escaped \\n."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    return []


def _text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if not isinstance(block, dict):
                continue
            if "text" in block:
                parts.append(str(block["text"]))
            elif "input" in block:
                parts.extend(_strings(block["input"]))
            elif "content" in block:
                parts.append(_text(block["content"]))
        return "\n".join(parts)
    return ""


def _window(text, m):
    return " ".join(text[max(0, m.start() - SNIPPET_RADIUS):m.end() + SNIPPET_RADIUS].split())


def scan_transcript(path, compiled, forms, exclude_id):
    """One transcript's hits, or None when it has none or is the item's own triage/worker run."""
    raw = path.read_bytes()
    low = raw.lower()
    # Each line is tested only for the forms this file holds at all.
    present = None if forms is None else [f for f in forms if f in low]
    if present == []:
        return None

    def has_form(chunk):
        return present is None or any(f in chunk for f in present)

    titles, first_prompt, snippets = {}, None, {}
    for line, low_line in zip(raw.split(b"\n"), low.split(b"\n")):
        is_title = b'"custom-title"' in line or b'"ai-title"' in line
        if first_prompt is not None and not is_title and not has_form(low_line):
            continue
        try:
            rec = json.loads(line.decode("utf-8", errors="replace"))
        except ValueError:
            continue
        if rec.get("type") in ("custom-title", "ai-title"):
            titles[rec["type"]] = rec.get("customTitle") or rec.get("aiTitle") or titles.get(rec["type"])
            continue
        if rec.get("type") not in ("user", "assistant"):
            continue
        text = SESSION_LIST_LINE.sub("", _text((rec.get("message") or {}).get("content")))
        if first_prompt is None and rec.get("type") == "user" and not rec.get("isMeta"):
            first_prompt = text
            if exclude_id and exclude_id in text:
                return None
        # A term's latest match wins its snippet: the work a session did comes after its opening prompt.
        for term, rx in compiled:
            m = rx.search(text)
            if m:
                snippets[term] = _window(text, m)
    if not snippets:
        return None
    return {"title": titles.get("custom-title") or titles.get("ai-title"), "matched": list(snippets),
            "snippets": list(dict.fromkeys(snippets.values()))}


def compile_terms(terms):
    """(term, pattern) for each term that has a word in it; a match starts and ends on a word edge."""
    return [(t, re.compile(r"(?<!\w)" + r"[\s_\-]*".join(map(re.escape, term_words(t))) + r"(?!\w)", re.I))
            for t in terms if term_words(t)]


def _local(iso):
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d %I:%M %p %Z")


def _scan_recent(entry, compiled, forms, exclude_id):
    """`scan_transcript` for one (mtime, path), runnable in a worker process."""
    mtime, path = entry
    try:
        hit = scan_transcript(path, compiled, forms, exclude_id)
    except OSError:
        return None
    if hit:
        hit.update(id=path.stem, mtime=mtime, path=str(path))
    return hit


def _rank_sessions(hits):
    return sorted(hits, key=lambda h: (len(h["matched"]), h["mtime"]), reverse=True)


def search_sessions(compiled, exclude_id, found):
    """Fill `found` as the scan goes: `hits`, and `done` of `total` transcripts, newest first."""
    hits = found.setdefault("hits", [])
    # The prefilter, run on the lowercased file and then on each line after the first prompt (title
    # lines excepted) before it is parsed: a plain
    # substring test for each term's words joined by nothing, a space, a hyphen, or an underscore. A
    # case-insensitive regex over ~2 GB of transcripts takes minutes. bytes.lower() folds ASCII only,
    # so a non-ASCII term turns the prefilter off.
    forms = {sep.join(term_words(t)).lower().encode("utf-8") for t, _ in compiled for sep in ("", " ", "-", "_")}
    if not all(f.isascii() for f in forms):
        forms = None
    own = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    cutoff = time.time() - DAYS * 86400
    recent = []
    for path in transcripts():
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        if mtime >= cutoff and path.stem != own:
            recent.append((mtime, path))
    recent.sort(reverse=True)
    found.update(done=0, total=len(recent))
    scan = partial(_scan_recent, compiled=compiled, forms=forms, exclude_id=exclude_id)

    def collect(results):
        for hit in results:
            found["done"] += 1
            if hit:
                hits.append(hit)

    # Gigabytes of transcripts take minutes on one core.
    if len(recent) < PARALLEL_FROM:
        collect(map(scan, recent))
    else:
        processes = min(SCAN_PROCESSES, os.cpu_count() or 1)
        with multiprocessing.get_context("spawn").Pool(processes) as pool:
            # In order, so the `done` count is always the newest `done` transcripts.
            collect(pool.imap(scan, recent))


def answer_search(request):
    """What `search_sessions_on` asked this computer for: `search_sessions`' findings, with the `problem` that cut the
    scan short, if any."""
    answer = {}

    def report(found, problem):
        answer.update(found, hits=list(found.get("hits", [])), problem=problem)

    run_sources([(partial(search_sessions, compile_terms(request["terms"]), request["exclude_id"]), report)],
                request["limit"])
    return answer


def search_sessions_on(computer, terms, exclude_id, found):
    """Fill `found` with what `search_sessions` finds on `computer`, a `computers:` entry."""
    answer = computers.ask(computer, ["--search"], {"terms": terms, "exclude_id": exclude_id, "limit": LIMIT_THERE},
                           timeout=SOURCE_LIMIT - 5)
    if answer is None:
        raise RuntimeError("it gave no answer")
    found.update(answer)


def _rank_cards(cards):
    return sorted(cards.values(), key=lambda h: (len(h["matched"]), h["card"]["dateLastActivity"]),
                  reverse=True)


def search_trello(compiled, found):
    """Fill `found["cards"]` (by card id) and `found["errors"]` as results arrive: one failed request is
    reported and the rest still run."""
    cards, errors = found.setdefault("cards", {}), found.setdefault("errors", [])
    path = find_skill_script(__file__, "trello", os.path.join("scripts", "trello_utils.py"))
    if not path:
        raise RuntimeError("the trello skill's trello_utils.py was not found")
    sys.path.insert(0, os.path.dirname(path))
    import trello_utils
    session = trello_utils.get_trello_session()
    for term, _ in compiled:
        # Trello reads a leading #, @, or - as a search operator, and a colon as a field filter.
        words = [w for w in (re.sub(r"^[#@\-]+|:", "", w) for w in term_words(term)) if w]
        # Trello matches whole words, so a CamelCase name is searched both split and joined.
        for query in dict.fromkeys([" ".join(words), "".join(words)]):
            try:
                res = trello_utils.trello_request("GET", "/search", session, params={
                    "query": query, "partial": "true", "modelTypes": "cards",
                    "cards_limit": 20, "card_fields": "name,shortUrl,dateLastActivity,closed",
                })
            except Exception as e:
                errors.append(f"search {query!r}: {e}")
                continue
            for c in res.get("cards", []):
                cards.setdefault(c["id"], {"card": c, "matched": set(), "comments": []})["matched"].add(term)
    # Trello's card search matches comment text but returns no comments, so the top cards'
    # comments are fetched and the matching ones kept.
    for h in _rank_cards(cards)[:CARDS_WITH_COMMENTS]:
        try:
            actions = trello_utils.trello_request("GET", f"/cards/{h['card']['id']}/actions", session,
                                                  params={"filter": "commentCard", "limit": 1000})
        except Exception as e:
            errors.append(f"comments of {h['card']['shortUrl']}: {e}")
            continue
        for a in actions:
            text = (a.get("data") or {}).get("text", "")
            m = next((m for _, rx in compiled for m in [rx.search(text)] if m), None)
            if m:
                h["comments"].append((a["date"], _window(text, m)))


def provider_config(repo, item=None):
    """`repo`'s drainer config, with the adapters' runtime dir (token caches, health) set to the one
    holding `item`, captured at `<runtime_dir>/items/<id>.json`; without an item it resolves against the
    cwd."""
    cfg = read_config(repo, runtime_root=os.getcwd())
    if item:
        cfg["runtime_dir"] = os.path.dirname(os.path.dirname(os.path.abspath(item)))
    return cfg


def search_provider(name, cfg, terms, found):
    """Search enabled provider `name`'s records into `found["hits"]`.
    `found` stays empty for a provider that keeps none (it leaves `ProviderBase.search_records` as is)
    or has no adapter; an adapter that fails to load sets `found["unloaded"]`, since whether it keeps
    records is unknown."""
    def on_error(_, message, kind):
        if kind != "missing":
            found["unloaded"] = message

    for prov in load_providers([name], provider_search_dirs(drainer_config.PROVIDERS_DIR, cfg["local_dir"]),
                               cfg=cfg, on_error=on_error):
        if type(prov).search_records is not ProviderBase.search_records:
            found["hits"] = prov.search_records(terms)


def _shown(count):
    return f", top {MAX_SHOWN} shown" if count > MAX_SHOWN else ""


def report_sessions(found, problem, name=None, host=None):
    """`name` and `host` are those of the computer searched, when it is another one."""
    where = f" on {name}" if name else ""
    if name and "hits" not in found:
        return [f"== Claude sessions{where}: not searched, {problem}"]
    problem = problem or found.get("problem")
    hits = _rank_sessions(list(found.get("hits", [])))
    lines = [f"== Claude sessions{where}, last {DAYS} days: {len(hits)} with a match{_shown(len(hits))}"]
    if problem:
        searched = (f"; searched the newest {found['done']} of {found['total']} transcripts"
                    if "total" in found else "")
        lines.append(f"   ({problem}{searched})")
    for h in hits[:MAX_SHOWN]:
        when = datetime.fromtimestamp(h["mtime"]).astimezone().strftime("%Y-%m-%d %I:%M %p %Z")
        lines.append(f"- {h['title'] or '(untitled)'} [{h['id'][:8]}], last active {when}, "
                     f"matched: {', '.join(sorted(h['matched']))}")
        if name:
            lines.append(f"    transcript on {host}: {h['path']}")
        lines.extend(f"    ...{s}..." for s in h["snippets"])
    return lines


def report_trello(found, problem):
    cards = _rank_cards(dict(found.get("cards", {})))
    lines = [f"== Trello cards: {len(cards)} with a match{_shown(len(cards))}"]
    lines.extend(f"   (failed: {err})" for err in list(found.get("errors", [])))
    if problem:
        lines.append(f"   ({problem})")
    for h in cards[:MAX_SHOWN]:
        c = h["card"]
        state = " (archived)" if c.get("closed") else ""
        lines.append(f"- {c['name']}{state} {c['shortUrl']}, last activity {_local(c['dateLastActivity'])}, "
                     f"matched: {', '.join(sorted(h['matched']))}")
        lines.extend(f"    {_local(date)}: ...{snippet}..." for date, snippet in h["comments"][:3])
    return lines


def report_provider(name, found, problem):
    """No lines for a provider with no records to report."""
    if "unloaded" in found:
        return [f"== {name} records: provider failed to load, so its records, if any, were not searched: "
                f"{found['unloaded']}"]
    if problem:
        return [f"== {name} records: not searched, {problem}"]
    if "hits" not in found:
        return []
    hits = found["hits"]
    lines = [f"== {name} records: {len(hits)} with a match{_shown(len(hits))}"]
    for h in hits[:MAX_SHOWN]:
        lines.append(f"- {h.get('title') or '(untitled)'} {h.get('url') or ''}")
        lines.extend(f"    {line}" for line in h.get("lines") or [])
    return lines


def run_sources(sources, limit):
    """Run every (search, report) source at once, each in its own thread, printing a source's report
    when its search finishes, or after `limit` seconds if it is still running.
    `search(found)` fills the dict `found` as it goes; `report(found, problem)` returns the lines to
    print, `problem` naming a failure or timeout (None on success).
    Returns, per source, whether its report printed anything.
    A timed-out search is left running in its thread."""
    pool = ThreadPoolExecutor(max_workers=len(sources))
    pending, printed = {}, [False] * len(sources)
    for index, (search, report) in enumerate(sources):
        found = {}
        pending[pool.submit(search, found)] = (index, found, report)

    def emit(future, problem):
        index, found, report = pending.pop(future)
        lines = report(found, problem)
        if lines:
            print("\n".join(lines) + "\n", flush=True)
            printed[index] = True

    try:
        for future in as_completed(list(pending), timeout=limit):
            error = future.exception()
            emit(future, f"failed: {error}" if error else None)
    except FuturesTimeout:
        for future in list(pending):
            emit(future, f"timed out after {limit}s, so the rest is unchecked")
    pool.shutdown(wait=False)
    return printed


def main(argv=None):
    p = argparse.ArgumentParser(prog="search_around.py")
    p.add_argument("--term", action="append", required=True)
    p.add_argument("--item", help="the captured item json; sessions about this same item are skipped")
    p.add_argument("--repo", required=True,
                   help="the merged-main config repo, whose drainer-local/config.md names the providers")
    args = p.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    exclude_id = None
    if args.item:
        with open(args.item, encoding="utf-8") as f:
            exclude_id = json.load(f).get("id")

    compiled = compile_terms(args.term)
    if not compiled:
        p.error("every --term is empty")
    sources = [
        (partial(search_sessions, compiled, exclude_id), report_sessions),
        (partial(search_trello, compiled), report_trello),
    ]
    config = config_path(args.repo)
    cfg, no_records = None, None
    try:
        if os.path.isfile(config):
            cfg = provider_config(args.repo, args.item)
        else:
            no_records = f"not searched, no drainer config at {config}"
    except Exception as e:
        no_records = f"(failed: {e})"
    if not cfg:
        print("== Claude sessions on other computers: not searched, since no drainer config was read to name them\n",
              flush=True)
    terms = [t for t, _ in compiled]
    for name, computer in (cfg["searched_computers"] if cfg else {}).items():
        sources.append((partial(search_sessions_on, computer, terms, exclude_id),
                        partial(report_sessions, name=name, host=computer["host"])))
    others = len(sources)
    for name in cfg["providers"] if cfg else []:
        sources.append((partial(search_provider, name, cfg, terms),
                        partial(report_provider, name)))

    printed = run_sources(sources, SOURCE_LIMIT)
    if not no_records and not any(printed[others:]):
        no_records = f"no provider enabled in {config} keeps records"
    if no_records:
        print(f"== Provider records: {no_records}", flush=True)


def leave():
    """End this process. A timed-out search is still running: end its scan processes and don't wait for it."""
    for child in multiprocessing.active_children():
        child.terminate()
    os._exit(0)


if __name__ == "__main__":
    main()
    leave()
