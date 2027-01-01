"""Index check for the split message-rules rubric.

Sessions load the core plus the situation files its Situation index matches,
so the index lists every file in the situations folder and nothing else.
"""

import pathlib
import re

SKILL = pathlib.Path(__file__).resolve().parent.parent / "skills" / "message-rules"


def test_index_matches_situations_folder():
    core = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    index = core.split("## Situation index", 1)[1]
    listed = set(re.findall(r"^\| `situations/([\w-]+\.md)` \|", index, re.M))
    on_disk = {p.name for p in (SKILL / "situations").glob("*.md")}
    assert listed == on_disk, f"index only: {listed - on_disk}; folder only: {on_disk - listed}"
