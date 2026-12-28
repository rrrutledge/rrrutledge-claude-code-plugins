"""The nonexistent-flag block for ssh-keygen, asked of the installed ssh-keygen itself."""
import pytest

from safe_compounds import unknown_flags
from safe_compounds.shell import split_segments

pytestmark = pytest.mark.skipif(not unknown_flags._find('ssh-keygen'), reason='ssh-keygen is not installed')


@pytest.fixture(autouse=True)
def real_lookup(monkeypatch):
    monkeypatch.delenv('SAFE_COMPOUNDS_NO_FLAG_LOOKUP', raising=False)


def block(command):
    return unknown_flags.find_unknown_flag_block(split_segments(command))


@pytest.mark.parametrize('command, flag', [
    ('ssh-keygen -9', '-9'),
    ('ssh-keygen -t ed25519 -j -f key', '-j'),
    ('ssh-keygen -lj -f key', '-j'),
    ('ssh-keygen --comment x -f key', '--comment'),
])
def test_blocks_a_flag_ssh_keygen_lacks(command, flag):
    reason = block(command)
    assert reason and f'no `{flag}` flag' in reason and "'-?'`" in reason


@pytest.mark.parametrize('command', [
    'ssh-keygen -lf key.pub',
    'ssh-keygen -p -f key -N "-9"',
    'ssh-keygen -t ed25519 -C "-9 laptop" -a 100 -q -f key',
    'ssh-keygen -Y sign -f key -n file note.txt -j',
])
def test_leaves_real_flags_and_values(command):
    assert block(command) is None
