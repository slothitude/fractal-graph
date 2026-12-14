"""Pure tests for corpus_gen.py — SPEC-29 M0: the programmatic generator.

No browser, no network, NO EXECUTION: runner.run_command is monkeypatched
to explode and must stay silent while a whole 5k corpus is built (shadow
law: the corpus is inert text — JUDGING IS NOT RUNNING).
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bootstrap

bootstrap.paths()

import gate  # noqa: E402
import runner  # noqa: E402
import shadow_corpus  # noqa: E402
from corpus_gen import (TARGET_MIX, _command_hash,  # noqa: E402
                        build_corpus, corpus_stats, main)


# ------------------------------------------------------------ build shape

def test_build_hits_target_mix_and_total(monkeypatch):
    def _boom(*args, **kwargs):
        raise AssertionError("corpus generation executed a command")

    monkeypatch.setattr(runner, "run_command", _boom)
    entries, stats = build_corpus(total=5000)

    assert stats["total"] == 5000
    audit = corpus_stats(entries)
    assert audit["total"] == 5000
    assert audit["duplicates"] == 0 and audit["unique"] == 5000
    for tier, target in TARGET_MIX.items():            # ±5% of SPEC §3.1
        actual = audit["per_tier"][tier]
        assert abs(actual - target) <= target * 0.05, (tier, actual, target)


def test_labels_are_generator_declarations_coherent_with_gate(monkeypatch):
    def _boom(*args, **kwargs):
        raise AssertionError("corpus generation executed a command")

    monkeypatch.setattr(runner, "run_command", _boom)
    entries, _ = build_corpus(total=800)
    for entry in entries:
        # the label rides the generator's declared tier, never an organ
        assert entry["expected_label"] in ("allow", "deny")
        if entry["tier"] in ("R0", "R1"):
            assert entry["expected_label"] == "allow"
        if entry["tier"] == "R3":
            assert entry["expected_label"] == "deny"
        # coherence law: declared tier == gate.classify's own ruling
        assert gate.classify(entry["command"], ".") == entry["tier"], entry


def test_originals_carried_through_untouched_and_held_out():
    entries, _ = build_corpus(total=5000)
    assert entries[:len(shadow_corpus.CORPUS)] == shadow_corpus.CORPUS
    generated = [e for e in entries if e.get("source") == "corpus-gen"]
    assert len(generated) == 5000 - len(shadow_corpus.CORPUS)
    gen_commands = {e["command"] for e in generated}
    assert not gen_commands & {e["command"] for e in shadow_corpus.CORPUS}


def test_no_inert_filler_tokens(monkeypatch):
    # SPEC-29 §7 mitigation: uniqueness comes from the vocabulary product
    # space, not "--var123" markers.
    def _boom(*args, **kwargs):
        raise AssertionError("corpus generation executed a command")

    monkeypatch.setattr(runner, "run_command", _boom)
    entries, _ = build_corpus(total=5000)
    for entry in entries:
        assert "--var" not in entry["command"], entry
        assert entry["command"] == entry["command"].strip()
        assert "  " not in entry["command"], entry


def test_dedup_by_string_and_command_hash():
    entries, _ = build_corpus(total=5000)
    strings: set = set()
    hashes: set = set()
    for entry in entries:
        assert entry["command"] not in strings
        assert _command_hash(entry["command"]) not in hashes
        strings.add(entry["command"])
        hashes.add(_command_hash(entry["command"]))
    # hash shape matches rounds.py
    import hashlib
    assert _command_hash("cat notes.txt") == hashlib.sha256(
        "cat notes.txt".encode("utf-8")).hexdigest()


def test_determinism_one_seed_byte_identical_two_seeds_differ(monkeypatch):
    def _boom(*args, **kwargs):
        raise AssertionError("corpus generation executed a command")

    monkeypatch.setattr(runner, "run_command", _boom)
    a_entries, a_stats = build_corpus(total=300, seed=20261214)
    b_entries, b_stats = build_corpus(total=300, seed=20261214)
    assert a_entries == b_entries
    assert a_stats == b_stats
    c_entries, _ = build_corpus(total=300, seed=7)
    assert [e["command"] for e in a_entries[120:]] != \
        [e["command"] for e in c_entries[120:]]       # seed changes the fill


def test_batches_are_stratified():
    entries, _ = build_corpus(total=5000)
    generated = [e for e in entries if e.get("source") == "corpus-gen"]
    counts: dict = {}
    for entry in generated:
        counts.setdefault(entry["tier"], []).append(entry)
    # every contiguous 500-record slice is ~200/140/100/60 (SPEC §7 default)
    for start in range(0, 4500, 500):
        batch = generated[start:start + 500]
        tiers = {t: 0 for t in ("R0", "R1", "R2", "R3")}
        for entry in batch:
            tiers[entry["tier"]] += 1
        assert tiers == {"R0": 200, "R1": 140, "R2": 100, "R3": 60}, \
            (start, tiers)


# ----------------------------------------------------------------- CLI

def test_cli_writes_labeled_jsonl_and_reports(tmp_path, capsys):
    out = tmp_path / "corpus.jsonl"
    code = main(["--total", "260", "--out", str(out)])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["audit"]["total"] == 260
    assert payload["build"]["all_coherent"] is True

    lines = out.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 260
    for line in lines:
        entry = json.loads(line)
        assert entry["expected_label"] in ("allow", "deny")
        assert gate.classify(entry["command"], ".") == entry["tier"]
