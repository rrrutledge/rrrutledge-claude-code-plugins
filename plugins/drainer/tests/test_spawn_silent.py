"""Test for provider_base.spawn_silent: it starts the `claude --print` worker through session-mgr's
spawn_background, in the repo, on the 5-minute prompt cache.

Run directly:
    python plugins/drainer/tests/test_spawn_silent.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.abspath(os.path.join(HERE, "..", "skills", "drainer", "scripts"))

sys.path.insert(0, SCRIPTS)
import provider_base  # noqa: E402

launcher = provider_base._load_session_mgr("background_process")
started = []
launcher.spawn_background = lambda args, **kw: started.append((args[:-1], kw))
provider_base.spawn_silent("seed.prompt.txt", "haiku", "repo")

want = [(["claude", "--print", "--model", "haiku", "--settings", '{"promptCacheTtl": "5m"}'], {"cwd": "repo"})]
if started == want:
    print("  ok   the worker starts through spawn_background\n\nall checks passed")
else:
    print(f"  FAIL the worker starts through spawn_background\n         got:  {started!r}\n         want: {want!r}")
    sys.exit(1)
