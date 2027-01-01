"""Consumer configuration.

The plugin ships with no organization-specific data. A consumer supplies their
own trusted domains, MCP servers, commands, and script directories via a
machine-local JSON file (default ~/.claude/safe-compounds-config.json, or the
path in SAFE_COMPOUNDS_CONFIG_JSON).

Example ~/.claude/safe-compounds-config.json:
    {
      "trusted_commands": ["mycli"],
      "curl_domains": ["atlassian.net", "mycorp.sharepoint.com"],
      "mcp_blanket_servers": ["plugin_product-management_atlassian"],
      "mcp_blanket_tools": ["mcp__claude_ai_Gmail__apply_sensitive_message_label"],
      "trusted_script_dirs": ["my-plugins/"],
      "learned_sync_exclude": ["my-internal-cli"],
      "workflow_blanket_names": ["code-review"],
      "trusted_destination_dirs": ["~/OneDrive/Deliverables"],
      "auto_explain_repo": "~/Dev/rrrutledge-claude-code-plugins"
    }

Every value here is a command *name* or path/domain string - a name-level
allowlist, not a safety verdict. (The hook decides "safe" per command at
runtime; this file just feeds the lists those decisions draw on.)

All keys are optional; defaults are empty, which means "trust nothing extra"
(curl is then limited to localhost and read-only GETs, no MCP server is
blanket-allowed, etc.).

`trusted_commands` is your private/company trust, and `learned_sync_exclude` names
more programs and subcommands to keep private; tools/sync_learned.py proposes no
rule for a name in either list.

`workflow_blanket_names` auto-allows Workflow tool calls by their saved
workflow name (`tool_input.name` - a built-in workflow or one saved under
`.claude/workflows/`). An inline/dynamic `script` payload is never
blanket-allowed via this list, however it names itself, since nothing in
that text is proof of what it does. Instead, an inline script is sent to
an AI safety check (`scripts.ask_ai_about_workflow_script`) that reads the
prompts it hands to `agent()` calls - the only thing such a script can
actually do - every time it runs, since the text differs run to run.

`mcp_blanket_tools` auto-allows individual MCP tool calls by their full
name (`mcp__<server>__<operation>`), regardless of what verb the operation
name starts with. Use this when one specific tool on a server is safe to
run unattended but the server as a whole isn't (e.g. a Gmail label/trash
tool whose effect is private and reversible, without blanket-trusting
every other Gmail tool too).

`trusted_destination_dirs` adds *extra* destination dirs outside the repo
(`paths.is_path_within_trusted_destination` says what may write there), on top of the built-in default (`~/Downloads` - see
`paths.TRUSTED_DESTINATION_DIRS`). Writing outside the repo is otherwise
treated as elevated risk (an out-of-repo write can silently overwrite an
existing file), so beyond the built-in default, only paths you list here are
trusted as destinations.

`recoverable_delete_dirs` names folders where a deleted file can be brought
back. An `rm` of the files and folders inside a listed folder is approved
(flags and exceptions: `program_forms._rm_ok`). List a folder only when you
accept the folder's recovery window.

`trusted_marketplaces` names plugin marketplaces whose installs and updates run
without a prompt (`program_forms.plugin_marketplace_call` gives the forms).
Either one puts on this machine whatever the marketplace holds now, hooks
included, from any outside repo or package it lists and any other marketplace
it lets a plugin depend on, so list one only when you trust everyone who can
change it or those sources.

`trusted_ssh_hosts` names your own computers, each by the host or `user@host`
your `ssh` calls use. A command sent to one gets the decision a session there would
get, under the config here (ssh_hosts.py says how), and `scp` may
copy files between that computer and this one (program_forms._scp_ok). List a
computer only when its ssh runs commands in bash (Git
Bash on Windows, whose own default is cmd), since the hook reads them as bash,
and when it keeps its repos at the same paths as this one.

`auto_explain_repo` is your local checkout of this repo. Setting it turns on
investigations of the calls the hook defers to a prompt (prompts.py says how)
and the sessions that carry out proposed rules (tools/sync_learned.py); both need
the session-mgr plugin.

`transcript_approval_general` is "off", "shadow", or "on": whether a call
about to prompt that no `transcript_approvable.json` entry covers may run
when your words in the current turn asked for it (transcript_approval.py,
"The general path").
"""
import json
import os

_DEFAULTS = {
    "trusted_commands": [],
    "curl_domains": [],
    "mcp_blanket_servers": [],
    "mcp_blanket_tools": [],
    "trusted_script_dirs": [],
    "learned_sync_exclude": [],
    "workflow_blanket_names": [],
    "trusted_destination_dirs": [],
    "recoverable_delete_dirs": [],
    "auto_explain_repo": "",
    "trusted_marketplaces": [],
    "trusted_ssh_hosts": [],
    "transcript_approval_general": "off",
}

_CONFIG = None


def _path():
    return os.environ.get(
        'SAFE_COMPOUNDS_CONFIG_JSON',
        os.path.expanduser('~/.claude/safe-compounds-config.json'),
    )


def get_config():
    """Return the merged config dict (cached for this process)."""
    global _CONFIG
    if _CONFIG is None:
        data = dict(_DEFAULTS)
        try:
            with open(_path(), encoding='utf-8') as f:
                loaded = json.load(f)
            for key in _DEFAULTS:
                if key in loaded:
                    data[key] = loaded[key]
        except Exception:
            pass
        _CONFIG = data
    return _CONFIG


def checkout():
    """The checkout `auto_explain_repo` names, as a full path, or None with none set."""
    repo = get_config().get('auto_explain_repo')
    return os.path.abspath(os.path.expanduser(repo)) if repo else None


def reset():
    """Clear the cached config (used by tests)."""
    global _CONFIG
    _CONFIG = None
