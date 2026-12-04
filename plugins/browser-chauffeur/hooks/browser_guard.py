#!/usr/bin/env python3
"""Browser guard - keeps every browser MCP tool off the domains Russell has ruled out.

LinkedIn suspended Russell's account for automation, so no browser tool Claude drives may
load or act on linkedin.com, for any reason.
Claude in Chrome runs in Russell's real Chrome profile with his real LinkedIn login, so for
the MCP browser tools this hook is the enforcement.
browser-chauffeur's own scripts run through Bash, where this hook does not look.

Two hook events, one file, covering Claude in Chrome and the Playwright MCP, whether the
server is configured directly (`mcp__claude-in-chrome__*`, `mcp__playwright__*`) or
provided by a plugin (`mcp__plugin_<plugin>_playwright__*`):

  * PreToolUse denies a call before the browser sees it when
      - any `url` field anywhere in the input names a blocked domain (navigate, a new tab
        with a URL, Playwright's browser_navigate / browser_tabs);
      - a page script (Chrome's javascript_tool `text`, Playwright's browser_evaluate
        `function` / browser_run_code `code`) names one after its string escapes are
        decoded and adjacent string literals joined; a domain the script computes at run
        time (fromCharCode, atob, text read off the page) is left to the PostToolUse check;
      - the call acts on a page last seen on a blocked domain: the Chrome tab it names
        (a batched action without its own tabId takes the batch's), or this session's
        Playwright page.
        Closing the tab or browser, opening a new Playwright tab, or navigating to an
        absolute URL on an allowed host passes; a history move ("back"), a relative URL,
        or switching Playwright tabs does not.
    Chrome's browser_batch is unpacked, so each batched action is judged on its own.
    Matching runs on URL-decoded, lowercased, NFKC-normalized text with ideographic and
    fullwidth dots read as '.', so a redirector carrying the domain in its query string,
    or a host spelled with lookalike dots, is caught too.
    Typing text into a page (form_input `value`, computer `text`) passes: filling a job
    application's "LinkedIn profile URL" field types a LinkedIn URL without loading it.
    A malformed payload for a guarded tool, or an internal error, denies, because a wrong
    deny costs one retry and a wrong allow can cost the account.

  * PostToolUse reads where the call left the page.
    For Chrome that is the result's "Navigated to" line, recorded against the navigated
    tab, and the Tab Context block's tab entries; for Playwright it is the "- Page URL:" line.
    Each pattern matches only at the start of a line, so the phrase inside page text passes.
    Those URLs are remembered in a small state file (~/.claude/browser-guard-tabs.json,
    override BROWSER_GUARD_TABS), keyed by Chrome tab ID or by session for Playwright, which
    is what lets PreToolUse refuse a later call on a page sitting on LinkedIn.
    Closing a Chrome tab or the Playwright browser forgets its page.
    Each write takes a sidecar lock file and merges into the current contents, so concurrent
    sessions keep each other's entries, and every entry on a blocked domain survives the
    trim to the most recent pages.
    When the acted-on page is on a blocked domain, the hook blocks with a message telling
    Claude to leave the page; the action that got it there has already run.

Blocked domains: linkedin.com, linkedin.cn, and lnkd.in (and their subdomains), always.
More can be added, without a code change, as a "blocked_domains" list in
~/.claude/browser-guard.json (path override: BROWSER_GUARD_CONFIG).

The hook is a pure veto - it denies, blocks after the fact, or stays silent - so it
composes with safe-compounds and with permission allow rules; a deny from any hook wins
over an allow.
"""

import json
import os
import re
import sys
import tempfile
import time
import unicodedata
from urllib.parse import unquote

ALWAYS_BLOCKED = ("linkedin.com", "linkedin.cn", "lnkd.in")
# Direct servers are mcp__<server>__<op>; plugin-provided ones are mcp__plugin_<plugin>_<server>__<op>.
GUARDED_TOOL = re.compile(r"^mcp__(?:plugin_.+_)?(claude-in-chrome|playwright)__(.+)$")
SCRIPT_KEYS = ("text", "function", "code")
SCRIPT_OPS = ("javascript_tool", "browser_evaluate", "browser_run_code")
NAVIGATE_OPS = ("navigate", "browser_navigate")
CLOSE_OPS = ("tabs_close_mcp", "browser_close")
MAX_REMEMBERED = 200
LOCK_WAIT_SECONDS = 2.0
STALE_LOCK_SECONDS = 10.0


def home_file(env, name):
    return os.environ.get(env) or os.path.join(os.path.expanduser("~"), ".claude", name)


def blocked_domains():
    extra = []
    try:
        with open(home_file("BROWSER_GUARD_CONFIG", "browser-guard.json"), encoding="utf-8") as f:
            extra = json.load(f).get("blocked_domains", [])
    except (OSError, ValueError, AttributeError):
        pass
    if isinstance(extra, str):
        extra = [extra]
    domains = [host_of(d) for d in (*ALWAYS_BLOCKED, *extra) if isinstance(d, str)]
    return tuple(d.lstrip(".") for d in domains if d.strip("."))


def decoded(text):
    """Lowercased, URL-decoded, NFKC-normalized text, with the dots browsers accept in a
    host name (ideographic and fullwidth) read as '.'."""
    out = text.lower()
    for _ in range(3):
        nxt = unquote(out)
        if nxt == out:
            break
        out = nxt
    out = unicodedata.normalize("NFKC", out).replace("\u3002", ".")
    return out.replace("\\/", "/")


def host_of(url):
    rest = re.sub(r"^(?:view-source:|[a-z][a-z0-9+.-]*://)+", "", decoded(url).strip())
    return rest.split("/", 1)[0].split(":", 1)[0]


def script_text(source):
    """A script's source with \\uXXXX / \\xXX escapes decoded and adjacent string literals
    ('a' + 'b', ['a', 'b']) joined."""
    out = re.sub(r"\\u\{([0-9a-fA-F]{1,6})\}|\\u([0-9a-fA-F]{4})|\\x([0-9a-fA-F]{2})",
                 lambda m: chr(int(next(g for g in m.groups() if g), 16)), source)
    return re.sub(r"[\"'`]\s*[+,]\s*[\"'`]", "", out)


def find_blocked(text, domains):
    """Return the blocked domain named in text, or None.

    A domain counts when it stands alone or as the last whole labels of a host name
    (www.linkedin.com).
    """
    if not text:
        return None
    low = decoded(text)
    for d in domains:
        if re.search(r"(?<![a-z0-9-])(?:[a-z0-9-]+\.)*" + re.escape(d) + r"(?![a-z0-9-])", low):
            return d
    return None


def walk(value, key=None):
    """Yield (key, string) for every string in a nested input, with its nearest key."""
    if isinstance(value, dict):
        for k, v in value.items():
            yield from walk(v, k)
    elif isinstance(value, list):
        for v in value:
            yield from walk(v, key)
    elif isinstance(value, str):
        yield key, value


def calls(op, tool_input, tab_id=None):
    """Yield (operation, input, tabId) for the call, unpacking Chrome's browser_batch actions;
    a batched action without its own tabId takes the batch's."""
    tool_input = {} if tool_input is None else tool_input
    if not isinstance(tool_input, dict):
        raise ValueError(f"{op} input is not an object")
    tab_id = tool_input.get("tabId", tab_id)
    yield op, tool_input, tab_id
    if op == "browser_batch":
        actions = tool_input.get("actions") or []
        if isinstance(actions, str):
            actions = json.loads(actions)
        if not isinstance(actions, list):
            raise ValueError("browser_batch actions is not a list")
        for action in actions:
            if not isinstance(action, dict):
                raise ValueError("browser_batch action is not an object")
            yield from calls(str(action.get("name") or ""), action.get("input"), tab_id)


def tabs_path():
    return home_file("BROWSER_GUARD_TABS", "browser-guard-tabs.json")


def load_tabs():
    try:
        with open(tabs_path(), encoding="utf-8") as f:
            tabs = json.load(f)
        return tabs if isinstance(tabs, dict) else {}
    except (OSError, ValueError):
        return {}


def locked(path):
    """Take the state file's lock (a sidecar file created exclusively); return its path."""
    lock = path + ".lock"
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    while True:
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            return lock
        except FileExistsError:
            try:
                if time.time() - os.path.getmtime(lock) > STALE_LOCK_SECONDS:
                    os.remove(lock)
                    continue
            except OSError:
                continue
            if time.monotonic() > deadline:
                raise TimeoutError(f"browser guard state lock held: {lock}")
            time.sleep(0.02)


def save_tabs(updates, domains):
    """Apply this call's page updates (a URL, or None to forget the page) to the state file;
    the module docstring's PostToolUse section covers locking and trimming."""
    if not updates:
        return
    path = tabs_path()
    lock = locked(path)
    try:
        tabs = load_tabs()
        for key, url in updates.items():
            tabs.pop(key, None)
            if url:
                tabs[key] = url
        keep = [k for k, u in tabs.items() if find_blocked(host_of(u), domains)]
        rest = [k for k in tabs if k not in keep][-MAX_REMEMBERED:]
        tabs = {k: tabs[k] for k in tabs if k in keep or k in rest}
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(tabs, f)
        os.replace(tmp, path)
    finally:
        os.remove(lock)


def page_key(server, tab_id, session_id):
    """State-file key for the page an operation acts on: the Chrome tab it names, or this
    session's Playwright page. None when a Chrome operation names no tab."""
    if server == "playwright":
        return f"playwright:{session_id}"
    return str(tab_id) if tab_id is not None else None


def leaves_page(op, op_input, domains):
    """True for an operation that takes Claude off the page: closing a tab or the browser,
    opening a new Playwright tab, or navigating to an absolute URL on an allowed host."""
    if op in CLOSE_OPS or (op == "browser_tabs" and op_input.get("action") in ("close", "new")):
        return True
    url = op_input.get("url")
    return (op in NAVIGATE_OPS and isinstance(url, str)
            and bool(re.match(r"^https?://", decoded(url))) and not find_blocked(url, domains))


def deny_reason(tool_name, op, what, hit):
    return (
        f"Blocked: this {tool_name} call ({op}) {what} {hit}, and no browser tool may load "
        f"or act on {hit} (Russell's rule in ~/.claude/CLAUDE.md, \"LinkedIn - no automation, "
        "ever\"). Hand Russell a plain link to open himself, or use web search instead."
    )


def pre_tool_use_verdict(tool_name, tool_input, domains, tabs, session_id):
    """Return a deny reason for a call that would load or act on a blocked domain, else None;
    the module docstring lists what counts."""
    server, top_op = GUARDED_TOOL.match(tool_name).groups()
    for op, op_input, tab_id in calls(top_op, tool_input):
        page = tabs.get(page_key(server, tab_id, session_id), "")
        hit = find_blocked(host_of(page), domains)
        if hit and not leaves_page(op, op_input, domains):
            return deny_reason(tool_name, op, f"acts on a page at {page}, which is on", hit)
        for key, text in walk(op_input):
            k = (key or "").lower()
            if k == "url":
                hit, what = find_blocked(text, domains), "carries a URL naming"
            elif k in SCRIPT_KEYS and op in SCRIPT_OPS:
                hit, what = find_blocked(script_text(text), domains), "runs a script naming"
            else:
                continue
            if hit:
                return deny_reason(tool_name, op, what, hit)
    return None


TAB_LINE = re.compile(r"^\s*•?\s*tabId (\d+): .*?\((?:\"([^\"]+)\"|([^\"\s]+))\)\s*$",
                      re.MULTILINE)
EXECUTED_ON = re.compile(r"^- Executed on tabId: (\d+)", re.MULTILINE)
NAVIGATED_TO = re.compile(r"^(?:\[navigate\] )?Navigated to (\S+)", re.MULTILINE)
PAGE_URL = re.compile(r"^- Page URL: (\S+)", re.MULTILINE)


def read_result(tool_name, tool_input, tool_response, session_id):
    """Return (landed URLs, {page key: url or None}) from a finished call, as the module
    docstring's PostToolUse section describes."""
    server, top_op = GUARDED_TOOL.match(tool_name).groups()
    text = "\n".join(t for _, t in walk(tool_response))
    ops = list(calls(top_op, tool_input))
    if server == "playwright":
        key = page_key(server, None, session_id)
        landed = PAGE_URL.findall(text)
        if landed:
            return landed, {key: landed[-1]}
        return [], ({key: None} if any(op == "browser_close" for op, _, _ in ops) else {})
    pages = {}
    navigated = NAVIGATED_TO.findall(text)
    navigate_tabs = [t for op, _, t in ops if op in NAVIGATE_OPS and t is not None]
    if navigated and navigate_tabs:
        pages[str(navigate_tabs[-1])] = navigated[-1]
    pages.update({t: quoted or bare for t, quoted, bare in TAB_LINE.findall(text)})
    for op, _, t in ops:
        if op == "tabs_close_mcp" and t is not None:
            pages[str(t)] = None
    landed = navigated + [pages[t] for t in EXECUTED_ON.findall(text) if pages.get(t)]
    return landed, pages


def post_tool_use_verdict(tool_name, tool_input, tool_response, domains, session_id):
    """Return (block reason or None, page updates to remember) for a finished call."""
    landed, pages = read_result(tool_name, tool_input, tool_response, session_id)
    for url in landed:
        hit = find_blocked(host_of(url), domains)
        if hit:
            return (
                f"The page this call acted on is now on {hit} ({url}). No browser tool may act "
                f"on {hit}. Take no further action on that page: close the tab or navigate it "
                "away, and tell Russell what led there."
            ), pages
    return None, pages


def deny(reason):
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }))


def main():
    raw = sys.stdin.read()
    guarded = bool(re.search(r"mcp__(?:plugin_[^\"]*_)?(?:claude-in-chrome|playwright)__", raw))
    try:
        payload = json.loads(raw)
        tool = payload.get("tool_name")
        event = payload.get("hook_event_name")
        session_id = payload.get("session_id")
        if not isinstance(tool, str):
            raise ValueError("payload has no tool_name")
    except (ValueError, AttributeError) as exc:
        if guarded:
            deny(f"Blocked: the browser guard could not read this call's payload ({exc!r}) and fails closed.")
        return
    if not GUARDED_TOOL.match(tool):
        return
    try:
        domains = blocked_domains()
        if event == "PostToolUse":
            reason, pages = post_tool_use_verdict(
                tool, payload.get("tool_input"), payload.get("tool_response"), domains, session_id)
            if reason:
                print(json.dumps({"decision": "block", "reason": reason}))
            save_tabs(pages, domains)
            return
        reason = pre_tool_use_verdict(tool, payload.get("tool_input"), domains, load_tabs(), session_id)
    except Exception as exc:  # fail closed: a wrong allow can cost the account
        if event == "PostToolUse":
            return
        reason = f"Blocked: the browser guard hit an internal error ({exc!r}) and fails closed."
    if reason:
        deny(reason)


if __name__ == "__main__":
    main()
