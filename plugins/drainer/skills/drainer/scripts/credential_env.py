"""Read a credential from its one home, the User environment in the registry, at call time.

Vendored: the canonical copy is scripts/credential-env/credential_env.py in
rrrutledge-claude-code-plugins, and every other copy is byte-identical to it (a repo test checks).
Change the canonical copy, then copy it over each vendored one.

A process inherits its environment when it starts, so a session launched before a credential rotated
holds the old value. The registry (HKCU\\Environment) always holds the current one, so a read goes there
first and falls back to the inherited value when there is no registry (off Windows) or no non-empty
value in it. Nothing is cached: each call sees a value rotated a moment ago.

    from credential_env import credential
    token = credential("TRELLO_TOKEN")
"""
import os


def credential(name):
    """The current value of credential `name`, or None when neither the registry nor the inherited
    environment holds one."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value = winreg.QueryValueEx(key, name)[0]
        if isinstance(value, str) and value:
            return value
    except (ImportError, OSError):
        pass
    return os.environ.get(name) or None
