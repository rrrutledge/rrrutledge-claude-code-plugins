"""Classify MCP tool calls (mcp__<server>__<operation>) as auto-allowable.

Whole servers and single tools can be allowed by name, built in or by config.
Claude in Chrome is built in: every tool is approved, including those that can
act irreversibly on a site (running JavaScript, clicking, typing, uploading a
file). This is a deliberate exception to the README Philosophy. Browser scripts
in `.tmp/` already run unread, so the user's instructions to Claude are the
guard for browser actions by either route.

Otherwise the
operation's verb (leading, trailing, or anywhere in the name) decides:
read-only and reversible-write verbs allow, while a destructive or
irreversible word anywhere, or no recognized verb, falls through to a manual
prompt. A tool in MCP_INPUT_RULES is judged by its input instead of its name.
"""
import re

from . import config
from .log import log_debug

MCP_READONLY_VERBS = (
    'get', 'list', 'search', 'fetch', 'read', 'view', 'describe', 'query',
    'lookup', 'find', 'show', 'check', 'browse', 'preview', 'inspect',
    'count', 'download', 'status',
)
MCP_REVERSIBLE_WRITE_VERBS = (
    'create', 'add', 'update', 'edit', 'comment', 'transition', 'link',
    'set', 'put', 'post', 'append', 'rename', 'move', 'assign', 'label',
    'tag', 'upsert', 'write', 'attach', 'star', 'watch', 'subscribe', 'copy',
)
MCP_DESTRUCTIVE_VERBS = (
    'delete', 'remove', 'purge', 'drop', 'destroy', 'trash', 'erase',
    'wipe', 'revoke', 'deactivate', 'disable', 'uninstall', 'unlink',
    'unassign', 'clear', 'reset', 'authenticate', 'authorize',
)
MCP_IRREVERSIBLE_VERBS = (
    'send', 'publish', 'submit', 'pay', 'book', 'transfer', 'execute', 'run',
    'trigger', 'deploy', 'merge',
)
# Servers whose every tool is approved (the module docstring says why).
MCP_TRUSTED_SERVERS = ('claude-in-chrome',)
# Read-only tools whose names carry no listed verb.
MCP_READONLY_TOOLS = ('mcp__claude_ai_Google_Calendar__suggest_time',)


def _is_plain_accept(tool_input):
    """An RSVP that accepts an invite and carries no comment.

    Declining prompts, and so does tentative, so the user makes that call.
    A comment is a message to other people, so it prompts too.
    Any notificationLevel passes: the user accepts the notice an acceptance sends.
    """
    return (tool_input.get('responseStatus') == 'accepted'
            and not tool_input.get('responseComment'))


MCP_INPUT_RULES = {
    'mcp__claude_ai_Google_Calendar__respond_to_event': _is_plain_accept,
}


def classify_mcp_tool(tool_name, tool_input=None):
    """Return True to auto-allow an MCP tool call, False to prompt."""
    parts = tool_name.split('__')
    server = parts[1] if len(parts) > 1 else ''
    operation = parts[-1] if len(parts) > 2 else ''

    if tool_name in config.get_config().get('mcp_blanket_tools', []):
        log_debug(f"MCP {tool_name}: tool blanket-approved (configured)")
        return True

    if server in config.get_config().get('mcp_blanket_servers', []):
        log_debug(f"MCP {tool_name}: server blanket-approved (configured)")
        return True

    if server in MCP_TRUSTED_SERVERS:
        log_debug(f"MCP {tool_name}: trusted server, approving")
        return True

    if tool_name in MCP_READONLY_TOOLS:
        log_debug(f"MCP {tool_name}: known read-only tool, approving")
        return True

    if tool_name in MCP_INPUT_RULES:
        approved = MCP_INPUT_RULES[tool_name](tool_input or {})
        log_debug(f"MCP {tool_name}: input rule, {'approving' if approved else 'prompting'}")
        return approved

    name = operation.lower()
    verb_match = re.match(r'[a-z]+', name)
    verb = verb_match.group(0) if verb_match else name

    words = [w for w in re.split(r'[_-]', name) if w]
    risky = next((w for w in words
                  if w in MCP_DESTRUCTIVE_VERBS or w in MCP_IRREVERSIBLE_VERBS), None)
    if risky:
        log_debug(f"MCP {tool_name}: destructive/irreversible word '{risky}', prompting")
        return False

    kind = _verb_kind(name, verb)
    if kind is None:
        # Noun-first names (recordings_list, meetings_get) carry the verb last.
        trailing = words[-1] if words else name
        if trailing != verb:
            verb = trailing
            kind = _verb_kind(trailing, trailing)
    if kind is None:
        # Verb in the middle (hub_get_file_content): any recognized word counts.
        for w in words:
            kind = _verb_kind(w, w)
            if kind:
                verb = w
                break

    if kind == 'destructive':
        log_debug(f"MCP {tool_name}: destructive verb '{verb}', prompting")
        return False
    if kind == 'readonly':
        log_debug(f"MCP {tool_name}: read-only verb '{verb}', approving")
        return True
    if kind == 'write':
        log_debug(f"MCP {tool_name}: reversible-write verb '{verb}', approving")
        return True

    log_debug(f"MCP {tool_name}: unrecognized verb '{verb}', prompting")
    return False


def _verb_kind(name, verb):
    """Classify a name by its verb; destructive wins, None when unrecognized."""
    for kind, verbs in (
        ('destructive', MCP_DESTRUCTIVE_VERBS),
        ('readonly', MCP_READONLY_VERBS),
        ('write', MCP_REVERSIBLE_WRITE_VERBS),
    ):
        if verb in verbs or any(name.startswith(v) for v in verbs):
            return kind
    return None
