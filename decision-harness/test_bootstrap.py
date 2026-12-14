"""Pure tests — no browser, no network."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bootstrap


def test_paths_adds_sibling_dirs_once():
    qa_parent = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    bootstrap.paths()
    mid = sys.path.count(qa_parent)
    bootstrap.paths()  # idempotent: a second call must not add qa again
    joined = " ".join(sys.path)
    assert "jev_abi" in joined and "gpt-bridge" in joined
    # count what bootstrap itself contributed — the ambient sys.path may
    # already hold qa (whole-tree pytest inserts the rootdir), so the old
    # absolute "== 1" held only for solo runs
    assert mid >= 1 and sys.path.count(qa_parent) == mid
    import jev_abi  # must resolve now
    assert hasattr(jev_abi, "validate_questions")
