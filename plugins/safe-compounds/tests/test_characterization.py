"""Characterization test: run the hook exactly as the harness does - a fresh
`python hook.py` subprocess fed the tool payload on stdin (`_runner.run_hook`) - and assert it
produces the decision the corpus specifies.
"""
import os

import pytest

from _runner import run_hook, setup_case
from corpus_def import CASES


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_decision(case, tmp_path):
    cwd_path, payload = setup_case(str(tmp_path), case)
    learned = os.path.join(str(tmp_path), "learned.json")
    home_path = os.path.join(str(tmp_path), "home")
    decision = run_hook(payload, cwd_path, learned, home_path)
    assert decision == case["expect"], f"{case['id']}: got {decision}, expected {case['expect']}"


def test_case_ids_unique():
    ids = [c["id"] for c in CASES]
    assert len(ids) == len(set(ids))
