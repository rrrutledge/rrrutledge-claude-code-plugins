import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import send_confidence as sc  # noqa: E402


@pytest.fixture(autouse=True)
def no_process_outlives_a_test(monkeypatch):
    """A detached process would run on after its test, with real sessions to start."""
    monkeypatch.setattr(sc, "_spawn_detached", lambda args: None)
