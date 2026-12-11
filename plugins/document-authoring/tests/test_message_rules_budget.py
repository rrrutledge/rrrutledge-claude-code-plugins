"""Size budget and index check for the split message-rules rubric.

Sessions load the core plus matching situation files (see the core's Situation index),
so each file's size is a per-session cost.
Learning sessions add rules most days; a file over budget is the cue to compress it
or split the situation.
"""

import pathlib
import re

SKILL = pathlib.Path(__file__).resolve().parent.parent / "skills" / "message-rules"
CORE_BUDGET = 85_000
SITUATION_BUDGET = 20_000


def situation_files():
    return sorted((SKILL / "situations").glob("*.md"))


def test_core_within_budget():
    size = len((SKILL / "SKILL.md").read_text(encoding="utf-8"))
    assert size <= CORE_BUDGET, f"core message-rules is {size} characters, budget {CORE_BUDGET}"


def test_each_situation_within_budget():
    over = {
        p.name: n
        for p in situation_files()
        if (n := len(p.read_text(encoding="utf-8"))) > SITUATION_BUDGET
    }
    assert not over, f"situation files over {SITUATION_BUDGET} characters: {over}"


def test_index_matches_situations_folder():
    core = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    index = core.split("## Situation index", 1)[1]
    listed = set(re.findall(r"^\| `situations/([\w-]+\.md)` \|", index, re.M))
    on_disk = {p.name for p in situation_files()}
    assert listed == on_disk, f"index only: {listed - on_disk}; folder only: {on_disk - listed}"
