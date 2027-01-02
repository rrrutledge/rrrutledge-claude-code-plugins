"""The checkout that holds the live Claude config stays on `main`."""
import pytest

from _runner import make_folder_link
from safe_compounds.enforce import enforce_bash
from test_units import set_config

HOLDS_CONFIG = 'holds the Claude config every session on this computer is running'


def _repo(folder):
    (folder / '.git').mkdir(parents=True)
    (folder / '.git' / 'HEAD').write_text('ref: refs/heads/main\n')
    return folder


@pytest.fixture
def places(tmp_path, monkeypatch):
    """A home whose `.claude` links into a repo's `global` folder, and a worktree and another repo beside it."""
    live = _repo(tmp_path / 'home' / 'Dev' / 'pod')
    (live / 'global').mkdir()
    (live / 'global' / 'settings.json').write_text('{}')
    worktree = live / '.claude' / 'worktrees' / 'own'
    worktree.mkdir(parents=True)
    (worktree / '.git').write_text(f'gitdir: {(live / ".git" / "worktrees" / "own").as_posix()}\n')
    other = _repo(tmp_path / 'home' / 'Dev' / 'other')
    make_folder_link(live / 'global', tmp_path / 'home' / '.claude')
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    monkeypatch.setenv('USERPROFILE', str(tmp_path / 'home'))
    set_config()

    def work_in(folder):
        monkeypatch.setenv('CLAUDE_CWD', str(folder))
        monkeypatch.chdir(folder)

    work_in(live)
    return {'live': live, 'worktree': worktree, 'other': other, 'work_in': work_in}


def _refused(command):
    return HOLDS_CONFIG in (enforce_bash(command) or '')


LEAVES_MAIN = [
    'git checkout -b feature',
    'git checkout -B main origin/old',
    'git checkout feature',
    'git checkout feature --',
    'git checkout global',
    'git checkout -t origin/feature',
    'git checkout origin/main',
    'git checkout --detach',
    'git checkout -',
    'git checkout -q feature',
    'git switch feature',
    'git switch -c feature',
    'git switch -C feature main',
    'git switch --detach main',
    'git switch --orphan empty',
    'git status && git checkout -b feature',
    'timeout 60 git switch feature',
    'gh pr checkout 12',
    'gh pr co 12',
    'gh co 12',
    'gh -R rrrutledge/pod pr checkout 12',
]

STAYS = [
    'git checkout main',
    'git switch main',
    'git checkout -q main',
    'git checkout -- gone.md',
    'git checkout HEAD~1 -- notes.md',
    'git checkout HEAD~1 notes.md',
    'git checkout -p origin/main',
    'git checkout --ours notes.md',
    'git status',
    'git fetch origin',
    'git branch feature',
    'git worktree add .claude/worktrees/x -b feature main',
    'gh pr checkout 12 --worktree .claude/worktrees/x',
    'gh pr view 12',
    'gh pr checkout --help',
]


@pytest.mark.parametrize('command', LEAVES_MAIN)
def test_leaving_main_is_refused(places, command):
    assert _refused(command)


@pytest.mark.parametrize('command', STAYS)
def test_staying_on_main_is_not(places, command):
    assert not _refused(command)


@pytest.mark.parametrize('command', LEAVES_MAIN)
@pytest.mark.parametrize('place', ['worktree', 'other'])
def test_any_other_work_tree_may_switch(places, place, command):
    places['work_in'](places[place])
    assert not _refused(command)


@pytest.mark.parametrize('command', [
    'git -C "{live}" switch feature',
    'git -C ~/Dev/pod switch feature',
    'git -C "$HOME/Dev/pod" switch feature',
    'git -C ~/Dev/pod/global switch feature',
    'env -C "{live}" gh pr checkout 12',
])
def test_the_folder_named_decides(places, command):
    places['work_in'](places['other'])
    assert _refused(command.format(live=places['live'].as_posix()))


def test_a_worktree_named_from_the_live_checkout_may_switch(places):
    assert not _refused('git -C .claude/worktrees/own switch feature')
    assert not _refused('git worktree add .claude/worktrees/x -b f main && git -C .claude/worktrees/x switch g')
    assert not _refused(f'env -C "{places["worktree"].as_posix()}" gh pr checkout 12')


@pytest.mark.parametrize('command', LEAVES_MAIN)
def test_config_outside_any_repo_refuses_nothing(places, monkeypatch, tmp_path, command):
    plain = tmp_path / 'plain-home'
    (plain / '.claude').mkdir(parents=True)
    monkeypatch.setenv('HOME', str(plain))
    monkeypatch.setenv('USERPROFILE', str(plain))
    assert not _refused(command)


def test_the_message_names_the_checkout(places):
    message = enforce_bash('git checkout -b feature')
    assert f'git -C "{places["live"].resolve().as_posix()}" worktree add' in message
