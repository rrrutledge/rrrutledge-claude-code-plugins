#!/usr/bin/env python3
"""Browser guard - keeps every browser MCP tool off the domains Russell has ruled out.

LinkedIn suspended Russell's account for automation, so no browser tool Claude drives may
load or act on linkedin.com, for any reason.
Claude in Chrome runs in Russell's real Chrome profile with his real LinkedIn login, so for
the MCP browser tools this hook is the enforcement.
browser-chauffeur's own scripts run through Bash, where this hook does not look.

Two hook events, one file, covering Claude in Chrome (`mcp__claude-in-chrome__*`) and the
Playwright MCP (`mcp__playwright__*`):

  * PreToolUse denies a call before the browser sees it when
      - any `url` field anywhere in the input names a blocked domain (navigate, a new tab
        with a URL, Playwright's browser_navigate / browser_tabs);
      - a page script (Chrome's javascript_tool `text`, Playwright's browser_evaluate
        `function` / browser_run_code `code`) names one after its string escapes are
        decoded and adjacent string literals joined;
      - the call acts on a Chrome tab last seen on a blocked domain.
        Navigating that tab to an allowed URL, and closing it, still pass.
    Chrome's browser_batch is unpacked, so each batched action is judged on its own.
    Matching runs on URL-decoded, lowercased text, so a redirector carrying the domain in
    its query string is caught too.
    Typing text into a page (form_input `value`, computer `text`) passes: filling a job
    application's "LinkedIn profile URL" field types a LinkedIn URL without loading it.
    A malformed payload for a guarded tool, or an internal error, denies, because a wrong
    deny costs one retry and a wrong allow can cost the account.

  * PostToolUse reads where the call left the page.
    For Chrome that is the result's "Navigated to" line and the acted-on tab's entry in its
    Tab Context block; for Playwright it is the "Page URL:" line.
    Every Chrome tab URL the result lists is remembered in a small state file
    (~/.claude/browser-guard-tabs.json, override BROWSER_GUARD_TABS), which is what lets
    PreToolUse refuse a later call on a tab sitting on LinkedIn.
    When the acted-on page is on a blocked domain, the hook blocks with a message telling
    Claude to leave the page; the action that got it there has already run.
    A LinkedIn link inside page content is not a landing and passes.

Blocked domains: linkedin.com, linkedin.cn, and lnkd.in (and their subdomains), always.
More can be added, without a code change, as a "blocked_domains" list in
~/.claude/browser-guard.json (path override: BROWSER_GUARD_CONFIG).

The hook never approves a call, so it composes with safe-compounds and with permission
allow rules; a deny from any hook wins over an allow.
"""

import json
import os
import re
import sys
from urllib.parse import unquote

ALWAYS_BLOCKED = ("linkedin.com", "linkedin.cn", "lnkd.in")
GUARDED_PREFIXES = ("mcp__claude-in-chrome__", "mcp__playwright__")
SCRIPT_KEYS = ("text", "function", "code")
SCRIPT_OPS = ("javascript_tool", "browser_evaluate", "browser_run_code")
LEAVE_TAB_OPS = ("navigate", "tabs_close_mcp")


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
    out = text.lower()
    for _ in range(3):
        nxt = unquote(out)
        if nxt == out:
            break
        out = nxt
    return out.replace("\\/", "/")


def host_of(url):
    return re.sub(r"^[a-z]+://", "", decoded(url).strip()).split("/", 1)[0].split(":", 1)[0]


def script_text(source):
    """A script's source with \\uXXXX / \\xXX escapes decoded and 'a' + 'b' joined."""
    out = re.sub(r"\\u\{([0-9a-fA-F]{1,6})\}|\\u([0-9a-fA-F]{4})|\\x([0-9a-fA-F]{2})",
                 lambda m: chr(int(next(g for g in m.groups() if g), 16)), source)
    return re.sub(r"[\"'`]\s*\+\s*[\"'`]", "", out)


def find_blocked(text, domains):
    """Return the blocked domain named in text, or None.

    A domain counts when it stands alone or as the tail of a host name
    (www.linkedin.com), not when it is part of a longer name (notlinkedin.com).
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


def calls(tool_name, tool_input):
    """Yield (operation, input) for the call, unpacking Chrome's browser_batch actions."""
    op = tool_name.split("__")[-1]
    tool_input = tool_input if isinstance(tool_input, dict) else {}
    yield op, tool_input
    if op == "browser_batch":
        for action in tool_input.get("actions") or []:
            if isinstance(action, dict):
                yield from calls(str(action.get("name") or ""), action.get("input"))


def load_tabs():
    try:
        with open(home_file("BROWSER_GUARD_TABS", "browser-guard-tabs.json"), encoding="utf-8") as f:
            tabs = json.load(f)
        return tabs if isinstance(tabs, dict) else {}
    except (OSError, ValueError):
        return {}


def save_tabs(tabs):
    path = home_file("BROWSER_GUARD_TABS", "browser-guard-tabs.json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(dict(list(tabs.items())[-200:]), f)
    os.replace(tmp, path)


def deny_reason(tool_name, op, what, hit):
    return (
        f"Blocked: this {tool_name} call ({op}) {what} {hit}, and no browser tool may load "
        f"or act on {hit} (Russell's rule in ~/.claude/CLAUDE.md, \"LinkedIn - no automation, "
        "ever\"). Hand Russell a plain link to open himself, or use web search instead."
    )


def pre_tool_use_verdict(tool_name, tool_input, domains, tabs):
    """Return a deny reason for a call that would load or act on a blocked domain, else None.

    A `url` field counts in every operation; the script fields count only in the
    operations that run a script, so typing a LinkedIn URL into a form stays allowed.
    """
    for op, op_input in calls(tool_name, tool_input):
        tab_id = op_input.get("tabId")
        if tab_id is not None and op not in LEAVE_TAB_OPS:
            hit = find_blocked(host_of(tabs.get(str(tab_id), "")), domains)
            if hit:
                return deny_reason(tool_name, op, f"acts on tab {tab_id}, which is on", hit)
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


TAB_LINE = re.compile(r"tabId (\d+): .*\(\"?([^\"()\s]+)\"?\)\s*$", re.MULTILINE)
EXECUTED_ON = re.compile(r"Executed on tabId: (\d+)")
NAVIGATED_TO = re.compile(r"Navigated to (\S+)")
PAGE_URL = re.compile(r"Page URL: (\S+)")


def read_result(tool_response):
    """Return (landed URLs, {tabId: url}) from a tool result.

    Landed URLs are the pages the call left behind: Chrome's "Navigated to" lines and the
    executed tab's Tab Context entry, and Playwright's "Page URL:" line.
    """
    text = "\n".join(t for _, t in walk(tool_response))
    tab_urls = dict(TAB_LINE.findall(text))
    landed = NAVIGATED_TO.findall(text) + PAGE_URL.findall(text)
    landed += [tab_urls[t] for t in EXECUTED_ON.findall(text) if t in tab_urls]
    return landed, tab_urls


def post_tool_use_verdict(tool_response, domains, tabs):
    """Remember the result's tab URLs in tabs; return a block reason for a landing on a
    blocked domain."""
    landed, tab_urls = read_result(tool_response)
    tabs.update(tab_urls)
    for url in landed:
        hit = find_blocked(host_of(url), domains)
        if hit:
            return (
                f"The page this call acted on is now on {hit} ({url}). No browser tool may act "
                f"on {hit}. Take no further action on that page: close the tab or navigate it "
                "away, and tell Russell what led there."
            )
    return None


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
    guarded = any(p in raw for p in GUARDED_PREFIXES)
    try:
        payload = json.loads(raw)
        tool = payload.get("tool_name")
        event = payload.get("hook_event_name")
        if not isinstance(tool, str):
            raise ValueError("payload has no tool_name")
    except (ValueError, AttributeError) as exc:
        if guarded:
            deny(f"Blocked: the browser guard could not read this call's payload ({exc!r}) and fails closed.")
        return
    if not tool.startswith(GUARDED_PREFIXES):
        return
    try:
        domains = blocked_domains()
        tabs = load_tabs()
        if event == "PostToolUse":
            reason = post_tool_use_verdict(payload.get("tool_response"), domains, tabs)
            if reason:
                print(json.dumps({"decision": "block", "reason": reason}))
            save_tabs(tabs)
            return
        reason = pre_tool_use_verdict(tool, payload.get("tool_input"), domains, tabs)
    except Exception as exc:  # fail closed: a wrong allow can cost the account
        if event == "PostToolUse":
            return
        reason = f"Blocked: the browser guard hit an internal error ({exc!r}) and fails closed."
    if reason:
        deny(reason)


if __name__ == "__main__":
    main()
