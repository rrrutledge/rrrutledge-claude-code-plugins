#!/usr/bin/env python3
"""Browser guard - keeps every browser tool off the domains Russell has ruled out.

LinkedIn suspended Russell's account for automation, so no browser tool Claude drives may
load linkedin.com, for any reason.
browser-chauffeur's own scripts are only told this in prose; Claude in Chrome runs in
Russell's real Chrome profile with his real LinkedIn login, so for the MCP browser tools
this hook is the enforcement.

Two hook events, one file:

  * PreToolUse (Claude in Chrome `mcp__claude-in-chrome__*`, Playwright `mcp__playwright__*`)
    denies a call that would load a blocked domain before the browser sees it:
      - any `url` field anywhere in the input (navigate, a new tab with a URL, Playwright's
        browser_navigate / browser_tabs);
      - any script field (Chrome's javascript_tool `text`, Playwright's browser_evaluate
        `function` / browser_run_code `code`) whose source names a blocked domain, which
        covers `location = ...`, `window.open(...)`, and a fetch to the domain.
    Chrome's browser_batch is unpacked, so each batched action is judged on its own.
    The match runs on the URL-decoded text, so a redirector carrying the domain in its query
    string (google.com/url?q=https%3A%2F%2Flinkedin.com...) is caught too.
    Typing text into a page (form_input `value`, computer `text`) is left alone: filling a
    job application's "LinkedIn profile URL" field types a LinkedIn URL without loading it.
    On an internal error the guard denies, because a wrong deny costs one retry and a wrong
    allow can cost the account.

  * PostToolUse (Claude in Chrome tools) catches the case no input can predict: a click that
    lands the tab on a blocked domain.
    When the result's "Navigated to" line or the acted-on tab's entry in its Tab Context
    block is on a blocked domain, the hook blocks and tells Claude to leave the page and do
    nothing on it. A LinkedIn link inside page content is not a landing and passes.

Blocked domains: linkedin.com and lnkd.in (and their subdomains), always.
More can be added, without a code change, as a "blocked_domains" list in
~/.claude/browser-guard.json (path override: BROWSER_GUARD_CONFIG).

The hook is a pure veto: it denies or stays silent, never approves, so it composes with
safe-compounds and with permission allow rules; a deny from any hook wins over an allow.
"""

import json
import os
import re
import sys
from urllib.parse import unquote

ALWAYS_BLOCKED = ("linkedin.com", "lnkd.in")
GUARDED_PREFIXES = ("mcp__claude-in-chrome__", "mcp__playwright__")
SCRIPT_KEYS = ("text", "function", "code", "script", "expression")
SCRIPT_OPS = ("javascript_tool", "browser_evaluate", "browser_run_code")
URL_KEYS = ("url",)


def blocked_domains():
    path = os.environ.get("BROWSER_GUARD_CONFIG") or os.path.join(
        os.path.expanduser("~"), ".claude", "browser-guard.json"
    )
    extra = []
    try:
        with open(path, encoding="utf-8") as f:
            extra = json.load(f).get("blocked_domains", [])
    except (OSError, ValueError, AttributeError):
        pass
    domains = [d.strip().lower().lstrip(".") for d in (*ALWAYS_BLOCKED, *extra) if isinstance(d, str)]
    return tuple(d for d in domains if d)


def decoded(text):
    out = text.lower()
    for _ in range(3):
        nxt = unquote(out)
        if nxt == out:
            break
        out = nxt
    return out.replace("\\/", "/")


def find_blocked(text, domains):
    """Return the blocked domain named in text, or None.

    A domain counts when it stands alone or as the tail of a host name
    (www.linkedin.com), not when it is part of a longer name (notlinkedin.com).
    """
    if not isinstance(text, str) or not text:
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


def pre_tool_use_verdict(tool_name, tool_input, domains):
    """Return a deny reason for a call that would load a blocked domain, else None.

    A `url` field counts in every operation; the script fields count only in the
    operations that run a script, so typing a LinkedIn URL into a form stays allowed.
    """
    for op, op_input in calls(tool_name, tool_input):
        for key, text in walk(op_input):
            k = (key or "").lower()
            if k in URL_KEYS:
                what = "a URL"
            elif k in SCRIPT_KEYS and op in SCRIPT_OPS:
                what = "a script"
            else:
                continue
            hit = find_blocked(text, domains)
            if hit:
                return (
                    f"Blocked: this {tool_name} call ({op}) carries {what} naming {hit}, and no "
                    f"browser tool may load {hit} (Russell's rule in ~/.claude/CLAUDE.md, "
                    "\"LinkedIn - no automation, ever\"). "
                    "Hand Russell a plain link to open himself, or use web search instead."
                )
    return None


TAB_LINE = re.compile(r"tabId (\d+): .*\(\"([^\"]*)\"\)\s*$", re.MULTILINE)
EXECUTED_ON = re.compile(r"Executed on tabId: (\d+)")
NAVIGATED_TO = re.compile(r"Navigated to (\S+)")


def landed_urls(tool_response):
    """URLs the result says the acted-on tab is at: a "Navigated to" line, and the
    executed tab's entry in the Tab Context block. Page content (links in read_page or
    get_page_text output) is not a landing and is ignored."""
    for _, text in walk(tool_response):
        yield from NAVIGATED_TO.findall(text)
        executed = set(EXECUTED_ON.findall(text))
        for tab_id, url in TAB_LINE.findall(text):
            if tab_id in executed:
                yield url


def post_tool_use_verdict(tool_response, domains):
    """Return a block reason when a Chrome tool's result shows its tab on a blocked domain."""
    for url in landed_urls(tool_response):
        host = re.sub(r"^[a-z]+://", "", decoded(url)).split("/", 1)[0].split(":", 1)[0]
        hit = find_blocked(host, domains)
        if hit:
            return (
                f"The tab this call acted on is now on {hit} ({url}). No browser tool may act "
                f"on {hit}. Take no further action on that page: close the tab or navigate it "
                "away, and tell Russell what led there."
            )
    return None


def emit(obj):
    print(json.dumps(obj))
    sys.exit(0)


def main():
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw)
    except ValueError:
        return
    tool = payload.get("tool_name") or ""
    if not tool.startswith(GUARDED_PREFIXES):
        return
    event = payload.get("hook_event_name") or "PreToolUse"
    try:
        domains = blocked_domains()
        if event == "PostToolUse":
            reason = post_tool_use_verdict(payload.get("tool_response"), domains)
            if reason:
                emit({"decision": "block", "reason": reason})
            return
        reason = pre_tool_use_verdict(tool, payload.get("tool_input"), domains)
    except Exception as exc:  # fail closed: a wrong allow can cost the account
        if event == "PostToolUse":
            return
        reason = f"Blocked: the browser guard hit an internal error ({exc!r}) and fails closed."
    if reason:
        emit({
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        })


if __name__ == "__main__":
    main()
