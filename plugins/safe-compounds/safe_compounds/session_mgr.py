"""Finds a sibling plugin's scripts, above all session-mgr's, which start this plugin's background work.

safe-compounds works without session-mgr; the work that needs it (an
investigation session for a call that prompted, the rule proposer's background
run) is skipped when it is missing. The repo sibling wins, so a checkout uses
its own copy; otherwise the highest installed version.
"""
import glob
import importlib.util
import os
import re

PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SCRIPTS = os.path.join("skills", "resume-sessions", "scripts")


def script_path(name):
    """The path of session-mgr's `<name>`, or None when no session-mgr has it."""
    return plugin_file("session-mgr", os.path.join(_SCRIPTS, name))


def plugin_file(plugin, tail):
    """The path of `<tail>` in the sibling plugin `plugin`, or None when no copy has it."""
    root = glob.escape(PLUGIN_DIR)
    found = (glob.glob(os.path.join(root, "..", plugin, tail))
             or glob.glob(os.path.join(root, "..", "..", plugin, "*", tail)))
    if not found:
        return None
    return max(found, key=lambda p: [int(n) for n in re.findall(r"\d+", p[:-len(tail)])])


def load_module(name):
    """session-mgr's `<name>.py` loaded as a module, or None when it is missing."""
    path = script_path(f"{name}.py")
    if path is None:
        return None
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
