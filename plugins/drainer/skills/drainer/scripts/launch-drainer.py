#!/usr/bin/env python3
"""Stable launcher for the drainer scheduled tasks (version-independent).

The DrainerDigest / DrainerKeeper scheduled tasks point at a COPY of this file
at a fixed path (``~/.claude/drainer/launch-drainer.py``, placed there by the
install-*.ps1 scripts). At run time it resolves whichever drainer version is
currently installed and execs that version's ``run-digest.py`` /
``run-poller.py``. A ``claude plugin update`` is therefore picked up
automatically -- the tasks never need re-registering for a routine bump.

Resolution order:
  1. ``installed_plugins.json`` -- the active install recorded by the plugin CLI
     (authoritative; honors downgrades/pins). Prefer a user-scope entry.
  2. Fallback: highest semver folder under the drainer cache directory.

``--at-version <plugin>@<version>`` runs the installed versions when they are the named
ones or newer, and updates first when one is older, exiting with an error when that
doesn't bring it. Another computer's poller passes it over SSH (computers.py), so this
one has all that poller's code expects.
"""
import argparse
import ctypes
import json
import os
import re
import shutil
import subprocess
import sys

MARKETPLACE = "rrrutledge-claude-code-plugins"
PLUGIN_KEY = "drainer@" + MARKETPLACE
HOME = os.path.expanduser("~")
REGISTRY = os.path.join(HOME, ".claude", "plugins", "installed_plugins.json")
CACHE_DIR = os.path.join(
    HOME, ".claude", "plugins", "cache",
    "rrrutledge-claude-code-plugins", "drainer",
)


def _registered(plugin_key):
    """The registry's entry for a plugin, or None."""
    try:
        with open(REGISTRY, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    entries = data.get("plugins", {}).get(plugin_key)
    if not entries:
        return None
    # Prefer a user-scope install, then the most recently updated.
    entries = sorted(
        entries,
        key=lambda e: (e.get("scope") == "user", e.get("lastUpdated", "")),
        reverse=True,
    )
    return entries[0]


def _from_registry():
    path = (_registered(PLUGIN_KEY) or {}).get("installPath")
    return path if path and os.path.isdir(path) else None


def _from_cache_scan():
    try:
        names = os.listdir(CACHE_DIR)
    except OSError:
        return None
    versioned = [n for n in names if re.match(r"^\d+\.\d+", n)]
    if not versioned:
        return None
    best = max(versioned, key=_numbers)
    return os.path.join(CACHE_DIR, best)


def resolve_install_path():
    return _from_registry() or _from_cache_scan()


def _plugin_command(*args, timeout):
    claude = os.path.join(
        HOME, "AppData", "Local", "Programs", "claude", "claude.exe"
    )
    if not os.path.isfile(claude):
        claude = shutil.which("claude") or claude
    subprocess.run(
        [claude, "plugin", *args],
        timeout=timeout,
        stdin=subprocess.DEVNULL,  # an --at-version run's stdin is the poller's request
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        # claude.exe is a console app; under the windowless pythonw poller it would otherwise
        # pop a fresh "Claude" console window every cycle and steal focus. Suppress it.
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _auto_update():
    """Pull the latest published drainer version before resolving which one to run.

    Runs silently -- a failed update is not fatal; the launcher falls back to
    whatever is already installed.  Only updates the user scope (the one the
    scheduled tasks use); a local-scope pin is left alone.
    """
    try:
        _plugin_command("update", PLUGIN_KEY, "--scope", "user", timeout=30)
    except Exception:
        pass  # never block the poller/digest over a failed update check


def _numbers(version):
    return tuple(int(p) for p in re.findall(r"\d+", version or ""))


def _bring_to(versions):
    """Update until every plugin named in `["<plugin>@<version>", ...]` is installed at
    that version or a newer one. Returns those that still aren't."""
    wanted = dict(v.rsplit("@", 1) for v in versions)

    def missing():
        return ["%s@%s" % (plugin, version) for plugin, version in wanted.items()
                if _numbers((_registered("%s@%s" % (plugin, MARKETPLACE)) or {}).get("version")) < _numbers(version)]

    if missing():
        try:
            # The marketplace first: this file and the desktop launch task run from its checkout.
            _plugin_command("marketplace", "update", MARKETPLACE, timeout=120)
            for plugin in wanted:
                _plugin_command("update", "%s@%s" % (plugin, MARKETPLACE), "--scope", "user", timeout=120)
        except (OSError, subprocess.TimeoutExpired) as e:
            print("drainer launcher: plugin update failed: %s" % e, file=sys.stderr)
    return missing()


def main():
    ap = argparse.ArgumentParser(description="Version-independent drainer task launcher.")
    ap.add_argument("--mode", required=True, choices=["digest", "poller"])
    ap.add_argument("--repo", required=True)
    ap.add_argument("--print-target", action="store_true",
                    help="Print the resolved script path and exit (no launch).")
    ap.add_argument("--at-version", action="append", default=[], metavar="PLUGIN@VERSION",
                    help="Run with this version of the plugin, or a newer one, installed, or fail.")
    args, passthrough = ap.parse_known_args()

    if args.at_version:
        # This runs every minute on a computer someone else may be using, so it and all it starts give way to
        # them: BELOW_NORMAL_PRIORITY_CLASS, on this process (-1).
        ctypes.windll.kernel32.SetPriorityClass(ctypes.c_void_p(-1), 0x4000)
        # An SSH login's PATH lacks the folder claude installs to, and the poller runs claude by name.
        os.environ["PATH"] = os.path.join(HOME, ".local", "bin") + os.pathsep + os.environ.get("PATH", "")
        missing = _bring_to(args.at_version)
        if missing:
            print("drainer launcher: not installed here: %s" % ", ".join(missing), file=sys.stderr)
            return 4
    else:
        _auto_update()
    install_path = resolve_install_path()
    if not install_path:
        print("drainer launcher: could not resolve an installed drainer version", file=sys.stderr)
        return 2

    script = "run-digest.py" if args.mode == "digest" else "run-poller.py"
    target = os.path.join(install_path, "skills", "drainer", "scripts", script)
    if not os.path.isfile(target):
        print("drainer launcher: %s not found" % target, file=sys.stderr)
        return 3

    if args.print_target:
        print(target)
        return 0

    # Reuse the interpreter the task launched us with, so a run under pythonw (the
    # scheduled tasks) stays window-less and a run by hand under python prints.
    # The poller and everything it spawns - worker sessions and the digest - run under
    # Russell's main account, so a worker session he opens (and drives from his phone's
    # Remote Control) is on the same account his phone is signed into. Only the
    # headless triage call moves to a background account, and it does that itself
    # via the drainer.local.md `background_config_dir` knob (headless.py scopes
    # CLAUDE_CONFIG_DIR to just that one call), so nothing is set process-wide here.
    cmd = [sys.executable, target, "--repo", args.repo, *passthrough]
    return subprocess.run(cmd).returncode


if __name__ == "__main__":
    sys.exit(main())
