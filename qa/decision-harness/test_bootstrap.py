"""Pure tests — no browser, no network."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bootstrap


def test_paths_adds_sibling_dirs_once():
    qa_parent = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    bootstrap.paths()
    bootstrap.paths()  # idempotent
    joined = " ".join(sys.path)
    assert "jev_abi" in joined and "gpt-bridge" in joined
    assert sys.path.count(qa_parent) == 1
    import jev_abi  # must resolve now
    assert hasattr(jev_abi, "validate_questions")
