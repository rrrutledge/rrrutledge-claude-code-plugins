"""Judge one command for a hook on another computer, which runs this file here
over ssh (ssh_hosts.py says when) and will send the command the same way.

stdin holds a JSON object: `version`, the asking plugin's version; `ai`, whether
the AI may be asked; `config`, that computer's safe-compounds config; and
`call`, the hook input. The hook's decision is printed as the hook prints it. A
plugin older than the asking one prints no decision, since its rules may lack a
fix the asking one has.

Two things differ from a session's own hook run:

- the config is the one sent
- an ssh login on Windows can lack the user's half of PATH, so it is added from
  the registry, and the programs found are the ones a session here finds
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from safe_compounds.credential_env import credential  # noqa: E402
from safe_compounds.ssh_hosts import plugin_version  # noqa: E402


def main():
    request = json.load(sys.stdin)
    version = plugin_version()
    if version < request['version']:
        sys.exit(f'safe-compounds here is {".".join(map(str, version))}, older than the one asking')
    # credential() reads any value of the user's environment in the registry.
    user_path = os.path.expandvars(credential('Path') or '') if os.name == 'nt' else ''
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as scratch:
        config = os.path.join(scratch, 'config.json')
        with open(config, 'w', encoding='utf-8') as f:
            json.dump(request['config'], f)
        os.environ.update(
            CLAUDE_CWD=os.path.expanduser('~'), SAFE_COMPOUNDS_CONFIG_JSON=config, SAFE_COMPOUNDS_OVER_SSH='1',
            SAFE_COMPOUNDS_NO_LAUNCH='1', PATH=os.pathsep.join(filter(None, [os.environ.get('PATH'), user_path])))
        if not request['ai']:
            os.environ['SAFE_COMPOUNDS_DISABLE_AI'] = '1'
        import hook
        hook.decide(request['call'])


if __name__ == '__main__':
    main()
