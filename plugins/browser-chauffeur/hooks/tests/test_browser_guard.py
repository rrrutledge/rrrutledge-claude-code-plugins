"""Tests for the browser guard (browser_guard.py).

Drive the script exactly as the harness does: a hook payload on stdin, the decision on
stdout. BROWSER_GUARD_CONFIG points at a per-test file so the real ~/.claude config is
never read.
"""
import json
import os
import subprocess
import sys

import pytest

HOOK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "browser_guard.py")
CHROME = "mcp__claude-in-chrome__"


@pytest.fixture(autouse=True)
def _config(tmp_path, monkeypatch):
    cfg = tmp_path / "browser-guard.json"
    monkeypatch.setenv("BROWSER_GUARD_CONFIG", str(cfg))
    monkeypatch.setenv("BROWSER_GUARD_TABS", str(tmp_path / "browser-guard-tabs.json"))
    return cfg


def run(payload):
    out = subprocess.run(
        [sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True
    )
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout) if out.stdout.strip() else None


def pre(tool, tool_input):
    return run({"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tool_input})


def post(tool, response):
    return run({"hook_event_name": "PostToolUse", "tool_name": tool, "tool_input": {},
                "tool_response": response})


def denied(result):
    return bool(result) and result["hookSpecificOutput"]["permissionDecision"] == "deny"


@pytest.mark.parametrize("url", [
    "https://www.linkedin.com/feed/",
    "https://linkedin.com",
    "linkedin.com/in/someone",
    "HTTPS://WWW.LINKEDIN.COM/jobs",
    "https://lnkd.in/abc123",
    "https://www.google.com/url?q=https%3A%2F%2Fwww.linkedin.com%2Fin%2Fx",
    "https://www.google.com/url?q=https%253A%252F%252Flinkedin.com",
    "https://linkedin.com:443/messaging",
])
def test_navigate_to_linkedin_denied(url):
    assert denied(pre(CHROME + "navigate", {"url": url, "tabId": 1}))


@pytest.mark.parametrize("url", [
    "https://example.com/",
    "https://httpbin.org/forms/post",
    "https://notlinkedin.com/",
    "https://linkedin.community.example.org/",
    "https://example.com/?ref=linkedinish",
])
def test_navigate_elsewhere_passes(url):
    assert pre(CHROME + "navigate", {"url": url, "tabId": 1}) is None


def test_batched_navigate_to_linkedin_denied():
    batch = {"actions": [
        {"name": "navigate", "input": {"url": "https://example.com", "tabId": 1}},
        {"name": "navigate", "input": {"url": "https://www.linkedin.com/", "tabId": 1}},
    ]}
    assert denied(pre(CHROME + "browser_batch", batch))


def test_batched_harmless_passes():
    batch = {"actions": [
        {"name": "navigate", "input": {"url": "https://httpbin.org/forms/post", "tabId": 1}},
        {"name": "read_page", "input": {"tabId": 1, "filter": "interactive"}},
    ]}
    assert pre(CHROME + "browser_batch", batch) is None


def test_new_tab_with_url_denied():
    assert denied(pre(CHROME + "tabs_create_mcp", {"url": "https://www.linkedin.com/"}))


@pytest.mark.parametrize("js", [
    "location.href = 'https://www.linkedin.com/feed'",
    "window.location='//linkedin.com'",
    "window.open('https://lnkd.in/x')",
    "fetch('https:\\/\\/www.linkedin.com\\/voyager')",
])
def test_script_naming_linkedin_denied(js):
    assert denied(pre(CHROME + "javascript_tool",
                      {"action": "javascript_exec", "tabId": 1, "text": js}))


def test_batched_script_naming_linkedin_denied():
    batch = {"actions": [{"name": "javascript_tool", "input": {
        "action": "javascript_exec", "tabId": 1, "text": "location.assign('https://linkedin.com')"}}]}
    assert denied(pre(CHROME + "browser_batch", batch))


def test_harmless_script_passes():
    assert pre(CHROME + "javascript_tool",
               {"action": "javascript_exec", "tabId": 1, "text": "document.title"}) is None


def test_typing_linkedin_url_into_a_form_passes():
    assert pre(CHROME + "form_input",
               {"ref": "ref_3", "value": "https://www.linkedin.com/in/someone", "tabId": 1}) is None
    assert pre(CHROME + "computer",
               {"action": "type", "text": "https://www.linkedin.com/in/someone", "tabId": 1}) is None
    batch = {"actions": [{"name": "computer", "input": {
        "action": "type", "text": "linkedin.com/in/someone", "tabId": 1}}]}
    assert pre(CHROME + "browser_batch", batch) is None


def test_playwright_navigate_and_evaluate_denied():
    assert denied(pre("mcp__playwright__browser_navigate", {"url": "https://www.linkedin.com"}))
    assert denied(pre("mcp__playwright__browser_tabs",
                      {"action": "new", "url": "https://linkedin.com"}))
    assert denied(pre("mcp__playwright__browser_evaluate",
                      {"function": "() => { location.href = 'https://linkedin.com' }"}))


def test_other_tools_ignored():
    assert pre("mcp__claude_ai_Gmail__search_threads", {"url": "https://linkedin.com"}) is None
    assert pre("Bash", {"command": "echo https://linkedin.com"}) is None


def test_extra_blocked_domain_from_config(_config):
    _config.write_text(json.dumps({"blocked_domains": ["examplebank.com"]}))
    assert denied(pre(CHROME + "navigate", {"url": "https://secure.examplebank.com/login"}))
    assert denied(pre(CHROME + "navigate", {"url": "https://linkedin.com"}))
    assert pre(CHROME + "navigate", {"url": "https://example.com"}) is None


def test_broken_config_still_blocks_linkedin(_config):
    _config.write_text("{not json")
    assert denied(pre(CHROME + "navigate", {"url": "https://linkedin.com"}))
    assert pre(CHROME + "navigate", {"url": "https://example.com"}) is None


def test_garbage_stdin_is_silent():
    out = subprocess.run([sys.executable, HOOK], input="not json", capture_output=True, text=True)
    assert out.returncode == 0 and out.stdout == ""


def tab_context(executed, tabs):
    lines = "\n".join(f"  • tabId {t}: \"{u}\" (\"{u}\")" for t, u in tabs)
    return f"\n\nTab Context:\n- Executed on tabId: {executed}\n- Available tabs:\n{lines}"


def test_click_landing_on_linkedin_blocks():
    response = ["Clicked at (100, 200)",
                tab_context(7, [(6, "https://example.com/"), (7, "https://www.linkedin.com/in/x")])]
    result = post(CHROME + "computer", response)
    assert result and result["decision"] == "block" and "linkedin.com" in result["reason"]


def test_navigated_to_line_blocks():
    result = post(CHROME + "browser_batch", ["[navigate] Navigated to https://lnkd.in/abc"])
    assert result and result["decision"] == "block"


def test_linkedin_link_in_page_content_passes():
    response = ['[read_page] link "Follow us on LinkedIn" href="https://www.linkedin.com/company/x"',
                tab_context(7, [(7, "https://example.com/")])]
    assert post(CHROME + "browser_batch", response) is None


def test_other_tab_on_linkedin_passes():
    response = ["ok", tab_context(7, [(6, "https://www.linkedin.com/feed/"), (7, "https://example.com/")])]
    assert post(CHROME + "computer", response) is None


def test_tab_context_split_across_blocks_and_unquoted_url_blocks():
    response = [{"type": "text", "text": "- Executed on tabId: 7"},
                {"type": "text", "text": "  • tabId 7: \"Feed\" (https://www.linkedin.com/feed/)"}]
    result = post(CHROME + "computer", response)
    assert result and result["decision"] == "block"


def test_playwright_landing_on_linkedin_blocks():
    response = [{"type": "text", "text": "### Page state\n- Page URL: https://www.linkedin.com/in/x\n- Page Title: X"}]
    result = post("mcp__playwright__browser_click", response)
    assert result and result["decision"] == "block"


def test_action_on_tab_known_to_be_on_linkedin_denied():
    post(CHROME + "tabs_context_mcp",
         ["ok", tab_context(0, [(5, "https://www.linkedin.com/messaging/"), (6, "https://example.com/")])])
    assert denied(pre(CHROME + "computer", {"action": "left_click", "coordinate": [1, 2], "tabId": 5}))
    assert denied(pre(CHROME + "get_page_text", {"tabId": 5}))
    batch = {"actions": [{"name": "form_input", "input": {"ref": "r", "value": "hi", "tabId": 5}}]}
    assert denied(pre(CHROME + "browser_batch", batch))
    assert pre(CHROME + "computer", {"action": "left_click", "coordinate": [1, 2], "tabId": 6}) is None


def test_leaving_a_linkedin_tab_passes_and_clears_it():
    post(CHROME + "tabs_context_mcp", ["ok", tab_context(0, [(5, "https://www.linkedin.com/feed/")])])
    assert pre(CHROME + "navigate", {"url": "https://example.com/", "tabId": 5}) is None
    assert denied(pre(CHROME + "navigate", {"url": "https://linkedin.com/", "tabId": 5}))
    post(CHROME + "navigate", ["Navigated to https://example.com/", tab_context(5, [(5, "https://example.com/")])])
    assert pre(CHROME + "get_page_text", {"tabId": 5}) is None


@pytest.mark.parametrize("js", [
    "location.href = 'https://linked' + 'in.com/feed'",
    "location.href = 'https://linkedin\\u002ecom/feed'",
    "location.href = 'https://linkedin\\x2ecom/feed'",
])
def test_obfuscated_script_denied(js):
    assert denied(pre(CHROME + "javascript_tool",
                      {"action": "javascript_exec", "tabId": 1, "text": js}))


def test_string_config_is_one_domain(_config):
    _config.write_text(json.dumps({"blocked_domains": "https://examplebank.com/"}))
    assert denied(pre(CHROME + "navigate", {"url": "https://www.examplebank.com/"}))
    assert pre(CHROME + "navigate", {"url": "https://example.com/o"}) is None


def test_history_move_on_linkedin_tab_denied():
    post(CHROME + "tabs_context_mcp", ["ok", tab_context(0, [(5, "https://www.linkedin.com/feed/")])])
    assert denied(pre(CHROME + "navigate", {"url": "back", "tabId": 5}))
    assert denied(pre(CHROME + "navigate", {"url": "/in/someone", "tabId": 5}))
    assert pre(CHROME + "tabs_close_mcp", {"tabId": 5}) is None


def test_lookalike_dot_and_view_source_caught():
    assert denied(pre(CHROME + "navigate", {"url": "https://www.linkedin。com/", "tabId": 1}))
    assert denied(pre(CHROME + "navigate", {"url": "https://www.linkedin．com/", "tabId": 1}))
    result = post(CHROME + "computer", ["ok", tab_context(7, [(7, "view-source:https://www.linkedin.com/")])])
    assert result and result["decision"] == "block"


def test_string_batch_actions_checked():
    actions = json.dumps([{"name": "navigate", "input": {"url": "https://linkedin.com"}}])
    assert denied(pre(CHROME + "browser_batch", {"actions": actions}))
    assert denied(pre(CHROME + "browser_batch", {"actions": 42}))


def test_joined_array_script_denied():
    assert denied(pre(CHROME + "javascript_tool",
                      {"tabId": 1, "text": "location.href=['https://linked','in.com'].join('')"}))


def test_url_with_parentheses_recorded():
    post(CHROME + "tabs_context_mcp",
         ["ok", tab_context(0, [(5, "https://www.linkedin.com/search?q=(x)")])])
    assert denied(pre(CHROME + "get_page_text", {"tabId": 5}))


def test_phrases_inside_page_text_pass():
    response = ["Page text: see Page URL: https://linkedin.com/x and Navigated to https://lnkd.in/y",
                tab_context(7, [(7, "https://example.com/")])]
    assert post(CHROME + "get_page_text", response) is None


def test_playwright_page_on_linkedin_blocks_further_actions():
    post("mcp__playwright__browser_click", [{"type": "text", "text": "- Page URL: https://www.linkedin.com/in/x"}])
    assert denied(pre("mcp__playwright__browser_type", {"ref": "e1", "text": "hello"}))
    assert pre("mcp__playwright__browser_navigate", {"url": "https://example.com/"}) is None
    post("mcp__playwright__browser_navigate", [{"type": "text", "text": "- Page URL: https://example.com/"}])
    assert pre("mcp__playwright__browser_type", {"ref": "e1", "text": "hello"}) is None


def test_linkedin_tab_survives_trim():
    post(CHROME + "tabs_context_mcp", ["ok", tab_context(0, [(1, "https://www.linkedin.com/feed/")])])
    many = [(i, "https://example.com/") for i in range(2, 260)]
    post(CHROME + "tabs_context_mcp", ["ok", tab_context(0, many)])
    assert denied(pre(CHROME + "get_page_text", {"tabId": 1}))


def test_plugin_provided_servers_guarded():
    assert denied(pre("mcp__plugin_playwright_playwright__browser_navigate",
                      {"url": "https://www.linkedin.com/"}))
    assert denied(pre("mcp__plugin_x_claude-in-chrome__navigate", {"url": "https://linkedin.com", "tabId": 1}))
    assert pre("mcp__plugin_playwright_playwright__browser_navigate", {"url": "https://example.com/"}) is None


def test_closing_a_linkedin_tab_forgets_it():
    post(CHROME + "tabs_context_mcp", ["ok", tab_context(0, [(5, "https://www.linkedin.com/feed/")])])
    run({"hook_event_name": "PostToolUse", "tool_name": CHROME + "tabs_close_mcp",
         "tool_input": {"tabId": 5}, "tool_response": ["Closed tab 5"]})
    assert pre(CHROME + "get_page_text", {"tabId": 5}) is None


def test_batch_level_tab_id_applies_to_actions():
    post(CHROME + "tabs_context_mcp", ["ok", tab_context(0, [(5, "https://www.linkedin.com/messaging/")])])
    batch = {"tabId": 5, "actions": [{"name": "form_input", "input": {"ref": "r", "value": "hi"}}]}
    assert denied(pre(CHROME + "browser_batch", batch))


def test_navigated_line_alone_records_the_tab():
    run({"hook_event_name": "PostToolUse", "tool_name": CHROME + "navigate",
         "tool_input": {"url": "https://bit.ly/x", "tabId": 8},
         "tool_response": ["Navigated to https://www.linkedin.com/in/x"]})
    assert denied(pre(CHROME + "computer", {"action": "left_click", "coordinate": [1, 2], "tabId": 8}))


def test_playwright_page_is_per_session():
    run({"hook_event_name": "PostToolUse", "tool_name": "mcp__playwright__browser_click", "session_id": "A",
         "tool_input": {}, "tool_response": [{"type": "text", "text": "- Page URL: https://www.linkedin.com/in/x"}]})
    a = {"hook_event_name": "PreToolUse", "tool_name": "mcp__playwright__browser_snapshot", "tool_input": {}}
    assert denied(run({**a, "session_id": "A"}))
    assert run({**a, "session_id": "B"}) is None
    assert denied(run({**a, "session_id": "A", "tool_name": "mcp__playwright__browser_tabs",
                       "tool_input": {"action": "select", "index": 1}}))
    run({"hook_event_name": "PostToolUse", "tool_name": "mcp__playwright__browser_close", "session_id": "A",
         "tool_input": {}, "tool_response": [{"type": "text", "text": "Browser closed"}]})
    assert run({**a, "session_id": "A"}) is None


def test_malformed_guarded_payload_denied():
    out = subprocess.run([sys.executable, HOOK], input='{"tool_name": ["mcp__claude-in-chrome__navigate"]}',
                         capture_output=True, text=True)
    assert out.returncode == 0
    assert json.loads(out.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"
