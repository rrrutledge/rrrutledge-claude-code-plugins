"""The parts of the `.claude/worktrees` redirect the example commands can't reach."""
from safe_compounds import engine
from safe_compounds.paths import is_under_claude_worktrees
from test_units import set_config


def test_prompts_for_a_repo_on_another_computer(monkeypatch):
    monkeypatch.setenv('SAFE_COMPOUNDS_REMOTE', '1')
    set_config()
    verdict = engine.judge(engine.segment_words('git worktree add ~/Documents/trial HEAD'))
    assert verdict.decision == 'prompt'


def test_a_relative_claude_worktrees_path_is_under_it():
    assert is_under_claude_worktrees('.claude/worktrees/trial') is True
