"""What a session may delete only in its own linked worktree."""
import pytest

from safe_compounds import engine, trust
from safe_compounds.approve import is_segment_trusted
from test_units import set_config


def _linked_worktree(folder, main_git):
    folder.mkdir(parents=True)
    (folder / '.git').write_text(f'gitdir: {(main_git / "worktrees" / folder.name).as_posix()}\n')
    (folder / '.tmp').mkdir()
    return folder


@pytest.fixture
def trees(tmp_path, monkeypatch):
    main = tmp_path / 'main'
    (main / '.git').mkdir(parents=True)
    (main / '.git' / 'HEAD').write_text('ref: refs/heads/main\n')
    (main / '.tmp').mkdir()
    own = _linked_worktree(main / '.claude' / 'worktrees' / 'own', main / '.git')
    other = _linked_worktree(main / '.claude' / 'worktrees' / 'other', main / '.git')
    monkeypatch.setenv('SAFE_COMPOUNDS_DISABLE_AI', '1')
    set_config()

    def work_in(folder):
        monkeypatch.setenv('CLAUDE_CWD', str(folder))
        monkeypatch.chdir(folder)

    work_in(own)
    return {'main': main, 'own': own, 'other': other, 'work_in': work_in}


def _rm_approved(command):
    return is_segment_trusted(command, trust.get_trusted())


def _git(command):
    return engine.judge(engine.segment_words(command)).decision


@pytest.mark.parametrize('command', ['rm -rf .tmp', 'rm -rf .tmp/', 'rm -rf .tmp/*', 'rm -rf "{own}/.tmp"'])
def test_own_worktree_tmp_may_go(trees, command):
    (trees['own'] / '.tmp' / 'note.md').write_text('x')
    assert _rm_approved(command.format(own=trees['own'].as_posix())) is True


@pytest.mark.parametrize('folder', ['main', 'other'])
def test_another_trees_tmp_prompts(trees, folder):
    assert _rm_approved(f'rm -rf "{trees[folder].as_posix()}/.tmp"') is False


def test_main_checkout_tmp_prompts_from_the_main_checkout(trees):
    trees['work_in'](trees['main'])
    assert _rm_approved('rm -rf .tmp') is False


def test_submodule_tmp_prompts(trees):
    sub = trees['main'] / 'sub'
    (sub / '.tmp').mkdir(parents=True)
    (sub / '.git').write_text('gitdir: ../.git/modules/sub\n')
    trees['work_in'](sub)
    assert _rm_approved('rm -rf .tmp') is False


def test_tmp_holding_a_repo_prompts(trees):
    (trees['own'] / '.tmp' / 'clone' / '.git').mkdir(parents=True)
    assert _rm_approved('rm -rf .tmp') is False


@pytest.mark.parametrize('command', ['git clean -f', 'git clean -fd', 'git clean -fdx', 'git clean --force -d'])
def test_own_worktree_may_be_cleaned(trees, command):
    assert _git(command) == 'allow'


@pytest.mark.parametrize('command', [
    'git clean -ffd', 'git clean -f --force', 'git clean -fi', 'git clean -n --no-dry-run -f',
    'git -C "{main}" clean -fd', 'git -C "{other}" clean -fd', 'git --work-tree="{main}" clean -fd',
])
def test_other_cleans_are_refused(trees, command):
    assert _git(command.format(main=trees['main'].as_posix(), other=trees['other'].as_posix())) != 'allow'


def test_main_checkout_clean_is_refused_but_its_dry_run_passes(trees):
    trees['work_in'](trees['main'])
    assert _git('git clean -fd') != 'allow'
    assert _git('git clean -nfd') == 'allow'
