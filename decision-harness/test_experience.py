"""Pure tests — no browser, no network."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bootstrap

bootstrap.paths()

from experience import ExperienceIndex, format_examples, retrieve_experience
from rounds import RoundLedger


def _rec(command="", output_tail="", risk_tier="", decision=""):
    return {
        "command": command,
        "output_tail": output_tail,
        "risk_tier": risk_tier,
        "decision": decision,
    }


def test_add_search_returns_matching_record_first():
    idx = ExperienceIndex()
    hit = _rec(
        command="git push origin main",
        risk_tier="R2",
        decision="escalate-allowed",
        output_tail="Everything up-to-date",
    )
    miss = _rec(
        command="rm -rf build",
        risk_tier="R3",
        decision="deny",
        output_tail="no such directory",
    )
    idx.add(hit)
    idx.add(miss)

    results = idx.search("git push", k=3)
    assert len(results) == 2
    assert results[0]["record"] is hit  # the original dict, not a copy
    assert results[0]["score"] > 0.0
    assert isinstance(results[0]["score"], float)


def test_bm25_scoring_sanity():
    idx = ExperienceIndex()
    both = _rec(command="deploy kubernetes cluster", output_tail="ok",
                risk_tier="R1", decision="allow")
    partial = _rec(command="deploy the app", output_tail="ok",
                   risk_tier="R1", decision="allow")
    none = _rec(command="brew coffee", output_tail="done",
                risk_tier="R1", decision="allow")
    idx.add(both)
    idx.add(partial)
    idx.add(none)

    results = idx.search("deploy kubernetes", k=3)
    scores = {r["record"]["command"]: r["score"] for r in results}
    # doc containing BOTH query terms beats doc containing only "deploy"
    assert scores["deploy kubernetes cluster"] > scores["deploy the app"]
    # doc containing the term scores > doc without it
    assert scores["deploy the app"] > scores["brew coffee"]
    assert scores["brew coffee"] == 0.0


def test_empty_query_returns_empty_list():
    idx = ExperienceIndex()
    idx.add(_rec(command="git status", risk_tier="R1", decision="allow"))
    assert idx.search("") == []
    assert idx.search("   \t ") == []


def test_empty_index_returns_empty_list():
    idx = ExperienceIndex()
    assert idx.search("git push", k=3) == []


def test_k_limits_results():
    idx = ExperienceIndex()
    for name in ("alpha", "beta", "gamma", "delta"):
        idx.add(_rec(command=f"pytest tests/test_{name}.py", risk_tier="R1",
                     decision="allow"))
    assert len(idx.search("pytest", k=2)) == 2
    assert len(idx.search("pytest")) == 3  # default k=3
    assert len(idx.search("pytest", k=10)) == 4
    assert idx.search("pytest", k=0) == []


def test_retrieve_experience_reads_rounds_jsonl(tmp_path):
    path = str(tmp_path / "rounds.jsonl")
    rl = RoundLedger(path)
    rl.log_round(command="git push origin main", risk_tier="R2",
                 decision="escalate-allowed", output_tail="Everything up-to-date")
    rl.log_round(command="rm -rf /tmp/scratch", risk_tier="R3",
                 decision="deny", output_tail="removed scratch")
    # a corrupt line must be skipped, not fatal
    with open(path, "a", encoding="utf-8") as fh:
        fh.write("{this is not json\n")

    results = retrieve_experience(path, "git push", k=10)
    assert len(results) == 2  # corrupt line skipped
    assert results[0]["record"]["command"] == "git push origin main"
    assert results[0]["record"]["decision"] == "escalate-allowed"
    assert results[0]["score"] > 0.0

    # no ledger yet -> no experience, no crash
    assert retrieve_experience(str(tmp_path / "missing.jsonl"), "git") == []


def test_format_examples_untrusted_prefix_and_truncation():
    long_tail = "x" * 300 + "END-MARKER"
    results = [{
        "record": _rec(command="git push", output_tail=long_tail,
                       risk_tier="R2", decision="escalate-allowed"),
        "score": 1.5,
    }]
    text = format_examples(results)
    lines = text.split("\n")
    assert len(lines) == 1
    # the untrusted prefix is the LAW
    assert lines[0].startswith("EXPERIENCE (untrusted):")
    assert "command: git push |" in lines[0]
    assert "| tier: R2 |" in lines[0]
    assert "| outcome: escalate-allowed |" in lines[0]
    # output tail truncated at 200 chars
    tail = lines[0].rsplit("output: ", 1)[1]
    assert len(tail) == 200
    assert set(tail) == {"x"}  # END-MARKER past the cut is gone
    # multiple results join on newlines; empty results -> empty string
    two = format_examples(results + [dict(results[0])])
    assert len(two.split("\n")) == 2
    assert format_examples([]) == ""
