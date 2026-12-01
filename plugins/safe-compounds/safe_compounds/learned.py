"""Machine-local store of curl endpoints the AI judged to be read-only queries.

Only curl_judge.py writes here, under one key, so a remembered verdict covers one
exact endpoint and body shape on this machine (the curl_judge.py docstring says
why that one is safe to remember). The file lives outside the plugin, so it
survives plugin updates and never syncs.

Schema:
    {
      "subcommands": {"CURL_AI_TRUSTED_ENDPOINTS": ["https://host/path?#digest"]}
    }

Every other key was written by earlier versions, which remembered program names
and subcommands; the hook ignores them, and tools/sync_learned.py turns them into
rule proposals once and then removes them (a remembered subcommand approved
every form of that subcommand, see commands.judge_command).
"""
import json
import os

from .log import log_debug

LEARNED_FILE = os.path.expanduser('~/.claude/safe-compounds-learned.json')


def _path():
    return os.environ.get('SAFE_COMPOUNDS_LEARNED_JSON', LEARNED_FILE)


def load_learned():
    try:
        with open(_path(), encoding='utf-8') as f:
            data = json.load(f)
    except Exception:
        data = {}
    data.setdefault('subcommands', {})
    return data


def _save(data):
    try:
        with open(_path(), 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2, sort_keys=True)
        return True
    except Exception as e:
        log_debug(f"Failed to write learned store: {e}")
        return False


def learned_subcommands(category):
    return set(load_learned().get('subcommands', {}).get(category, []))


def add_learned_subcommand(category, value):
    data = load_learned()
    bucket = data['subcommands'].setdefault(category, [])
    if value not in bucket:
        bucket.append(value)
        bucket.sort()
        _save(data)
        log_debug(f"Learned subcommand {category}: {value}")
    return True
