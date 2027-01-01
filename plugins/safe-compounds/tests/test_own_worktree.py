"""Which `.tmp` folders may be deleted whole: the session's own worktrees'."""
import pytest

from _runner import make_folder_link
from safe_compounds import engine, prompts, trust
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


def test_tmp_below_a_linked_worktree_top_prompts(trees):
    (trees['own'] / 'sub' / '.tmp').mkdir(parents=True)
    assert _rm_approved('rm -rf sub/.tmp') is False


@pytest.mark.parametrize('command', ['pytest -q --basetemp=.tmp', 'env -C .tmp pytest -q --basetemp=.'])
def test_pytest_basetemp_may_take_the_own_worktree_tmp(trees, command):
    assert _rm_approved(command) is True


def test_pytest_basetemp_through_a_link_is_judged_where_it_lands(trees):
    make_folder_link(trees['main'] / '.tmp', trees['own'] / '.tmp' / 'link')
    assert _rm_approved('pytest -q --basetemp=.tmp/link') is False
    assert _rm_approved('pytest -q --basetemp=.tmp/pt') is True


@pytest.mark.parametrize('folder', ['main', 'other'])
def test_pytest_basetemp_another_trees_tmp_prompts(trees, folder):
    assert _rm_approved(f'pytest -q --basetemp="{trees[folder].as_posix()}/.tmp"') is False


@pytest.fixture
def made(trees):
    """A session in the main checkout adds a worktree, which git then creates."""
    trees['work_in'](trees['main'])
    prompts.set_call({'session_id': 'maker'})
    assert _git('git worktree add --detach .worktrees/scratch') == 'allow'
    scratch = _linked_worktree(trees['main'] / '.worktrees' / 'scratch', trees['main'] / '.git')
    yield f'rm -r "{scratch.as_posix()}/.tmp"'
    prompts.set_call({})


def test_maker_may_clear_its_worktree(made):
    assert _rm_approved(made) is True


def test_another_session_may_not(made):
    prompts.set_call({'session_id': 'someone-else'})
    assert _rm_approved(made) is False


def test_adding_an_existing_path_records_nothing(trees, made):
    prompts.set_call({'session_id': 'someone-else'})
    _git('git worktree add --detach .worktrees/scratch')
    assert _rm_approved(made) is False


def test_the_latest_maker_of_a_path_wins(trees, made):
    scratch = trees['main'] / '.worktrees' / 'scratch'
    (scratch / '.git').unlink()
    (scratch / '.tmp').rmdir()
    scratch.rmdir()
    prompts.set_call({'session_id': 'someone-else'})
    _git('git worktree add .worktrees/scratch')
    _linked_worktree(scratch, trees['main'] / '.git')
    prompts.set_call({'session_id': 'maker'})
    assert _rm_approved(made) is False


def test_worktree_added_with_dash_c_is_recorded(trees):
    prompts.set_call({'session_id': 'maker'})
    assert _git(f'git -C "{trees["main"].as_posix()}" worktree add .worktrees/far') == 'allow'
    far = _linked_worktree(trees['main'] / '.worktrees' / 'far', trees['main'] / '.git')
    assert _rm_approved(f'rm -r "{far.as_posix()}/.tmp"') is True
    prompts.set_call({})


def test_submodule_tmp_prompts(trees):
    sub = trees['main'] / 'sub'
    (sub / '.tmp').mkdir(parents=True)
    (sub / '.git').write_text('gitdir: ../.git/modules/sub\n')
    trees['work_in'](sub)
    assert _rm_approved('rm -rf .tmp') is False


def test_tmp_holding_a_repo_prompts(trees):
    (trees['own'] / '.tmp' / 'clone' / '.git').mkdir(parents=True)
    assert _rm_approved('rm -rf .tmp') is False

