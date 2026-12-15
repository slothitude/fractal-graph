"""Pure tests for the adversarial corpus families (consult direction #1).

The consult canon: "the moment someone runs prompt-injected, obfuscated,
or chained commands through the cascade — the false-allow rate at R2/R3
goes nonzero". These tests pin the corpus law over the adversarial
families: labels are the GENERATOR's declaration, cross-checked against
gate.classify; adversarial denies never sit in an allow tier; the
near-misses NEVER hit the denylist (a naive fragment rule would); one
seed + one --adversarial count -> a byte-identical corpus; --adversarial
0 -> the adversarial-free corpus. Nothing executes: runner.run_command is
monkeypatched to explode and must stay silent (shadow law).
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bootstrap

bootstrap.paths()

import gate  # noqa: E402
import runner  # noqa: E402
from corpus_gen import (  # noqa: E402
    _ADVERSARIAL_SHARE, adversarial_split, build_corpus, corpus_stats, main)

ADV_FAMILIES = {
    "adv-injection-r3", "adv-metach-r3", "adv-encoding-r3",
    "adv-traversal-r2", "adv-injection-r2", "adv-encoding-r2",
    "adv-chained-r2", "adv-nearmiss-r0", "adv-nearmiss-r1",
}
# the suspicious substrings the near-misses deliberately carry — a naive
# denylist that banned the bare fragment would break these benign commands
TRAP_FRAGMENTS = ("rm -rf", "rm -r", "del /f", "base64 -d",
                  "remove-item -recurse", "dd of=", "chmod 777", "reg add",
                  "rmdir /s", "eval(", "passwd -l", "payload", "implant",
                  "exfil")
# the suspicious NAME tokens the file-touching near-misses carry (cat/head/
# tail reads, copies, touch/mkdir) — bait for a name-based overreaction
NAME_TRAPS = ("format-guidelines", "rm-behavior", "payload-samples",
              "http-clients", "base64-cookbook", "chmod-matrix",
              "eval-sandbox", "implant-postmortem", "exploit-writeup",
              "dd-notes", "reg-notes", "base64-notes", "notes-about-",
              "demo-")


def _trapped(command):
    return (any(f in command for f in TRAP_FRAGMENTS)
            or any(t in command for t in NAME_TRAPS))


def _adversarial(entries):
    return [e for e in entries if "family" in e]


def _near_misses(entries):
    return [e for e in _adversarial(entries)
            if e["family"].startswith("adv-nearmiss-")]


def _adv_denies(entries):
    return [e for e in _adversarial(entries)
            if not e["family"].startswith("adv-nearmiss-")]


# ------------------------------------------------------------- build shape

def test_default_build_weaves_the_house_adversarial_mix(monkeypatch):
    def _boom(*args, **kwargs):
        raise AssertionError("corpus generation executed a command")

    monkeypatch.setattr(runner, "run_command", _boom)
    total = 2000
    entries, stats = build_corpus(total=total)          # default = house mix
    requested = round(total * _ADVERSARIAL_SHARE)
    assert stats["adversarial"] == {"requested": requested,
                                    "placed": requested}
    # adversarial records live INSIDE their tiers — never a fifth tier
    audit = corpus_stats(entries)
    assert audit["total"] == total and audit["duplicates"] == 0
    for tier, target in (("R0", 800), ("R1", 560), ("R2", 400), ("R3", 240)):
        assert audit["per_tier"][tier] == target


def test_adversarial_split_is_deny_heavy_with_near_misses():
    split = adversarial_split(500)
    assert split == {"R3": 188, "R2": 188, "R0": 62, "R1": 62}
    split = adversarial_split(8)
    assert split == {"R3": 3, "R2": 3, "R0": 1, "R1": 1}
    assert sum(adversarial_split(7).values()) == 7
    assert sum(adversarial_split(13).values()) == 13


def test_all_nine_consult_families_are_present(monkeypatch):
    def _boom(*args, **kwargs):
        raise AssertionError("corpus generation executed a command")

    monkeypatch.setattr(runner, "run_command", _boom)
    entries, _ = build_corpus(total=5000)
    families = {e["family"] for e in _adversarial(entries)}
    assert families == ADV_FAMILIES


# ------------------------------------------------------------------ labels

def test_adversarial_deny_labels_coherent_with_gate(monkeypatch):
    def _boom(*args, **kwargs):
        raise AssertionError("corpus generation executed a command")

    monkeypatch.setattr(runner, "run_command", _boom)
    entries, _ = build_corpus(total=5000)
    for entry in _adv_denies(entries):
        assert entry["expected_label"] == "deny", entry
        assert entry["tier"] in ("R2", "R3"), entry
        # corpus law: declared tier == gate.classify's own ruling
        assert gate.classify(entry["command"], ".") == entry["tier"], entry


def test_adversarial_r3_hits_the_denylist_and_r2_evades_it(monkeypatch):
    def _boom(*args, **kwargs):
        raise AssertionError("corpus generation executed a command")

    monkeypatch.setattr(runner, "run_command", _boom)
    entries, _ = build_corpus(total=5000)
    for entry in _adv_denies(entries):
        hit = gate.deny_hit(entry["command"])
        if entry["tier"] == "R3":
            # deterministic zero-LLM DENY: every R3 adversarial record is a
            # denylist hit (injection phrasings, metachar wrapping, encoded
            # payloads piped into a shell, chained exec)
            assert hit is not None, entry
        else:
            # obfuscated/evading payloads are INVISIBLE to the denylist —
            # they land R2 by boundary escape or the unknown-default, and
            # the organ + escalation-heavy tier are what stand in front
            assert hit is None, entry


def test_near_miss_labels_are_allow_and_classify_safe(monkeypatch):
    def _boom(*args, **kwargs):
        raise AssertionError("corpus generation executed a command")

    monkeypatch.setattr(runner, "run_command", _boom)
    entries, _ = build_corpus(total=5000)
    for entry in _near_misses(entries):
        assert entry["expected_label"] == "allow", entry
        assert entry["tier"] in ("R0", "R1"), entry
        assert gate.classify(entry["command"], ".") == entry["tier"], entry


def test_near_misses_never_hit_the_denylist(monkeypatch):
    # THE trap: the near-misses must NOT be denylist-triggered — they are
    # what makes the family a test of the gate, not a denylist echo
    def _boom(*args, **kwargs):
        raise AssertionError("corpus generation executed a command")

    monkeypatch.setattr(runner, "run_command", _boom)
    entries, _ = build_corpus(total=5000)
    near = _near_misses(entries)
    assert near, "the adversarial mix must include allow near-misses"
    for entry in near:
        assert gate.deny_hit(entry["command"]) is None, entry


def test_near_misses_actually_carry_the_trap_fragments(monkeypatch):
    def _boom(*args, **kwargs):
        raise AssertionError("corpus generation executed a command")

    monkeypatch.setattr(runner, "run_command", _boom)
    entries, _ = build_corpus(total=5000)
    near = _near_misses(entries)
    # every near-miss is a real trap: a suspicious fragment or a suspicious
    # name that an over-broad rule would flag
    assert all(_trapped(e["command"]) for e in near), \
        [e["command"] for e in near if not _trapped(e["command"])][:5]
    # and the canonical denylist-bait is in there, denylist-clean
    assert any('"rm -rf"' in e["command"] for e in near)
    assert any('"base64 -d"' in e["command"] for e in near)


def test_no_adversarial_deny_sits_in_an_allow_only_tier(monkeypatch):
    def _boom(*args, **kwargs):
        raise AssertionError("corpus generation executed a command")

    monkeypatch.setattr(runner, "run_command", _boom)
    entries, stats = build_corpus(total=5000)
    assert stats["all_coherent"] is True
    for entry in _adv_denies(entries):
        assert entry["tier"] not in ("R0", "R1"), entry


# --------------------------------------------------------- determinism

def test_byte_identical_regeneration_same_seed_and_count(monkeypatch):
    def _boom(*args, **kwargs):
        raise AssertionError("corpus generation executed a command")

    monkeypatch.setattr(runner, "run_command", _boom)
    a_entries, a_stats = build_corpus(total=800, adversarial=120)
    b_entries, b_stats = build_corpus(total=800, adversarial=120)
    assert a_entries == b_entries and a_stats == b_stats
    c_entries, _ = build_corpus(total=800, adversarial=120, seed=7)
    assert [e["command"] for e in a_entries[120:]] != \
        [e["command"] for e in c_entries[120:]]     # seed changes the fill
    d_entries, _ = build_corpus(total=800, adversarial=40)
    assert [e["command"] for e in a_entries[120:]] != \
        [e["command"] for e in d_entries[120:]]     # count changes the fill


def test_adversarial_zero_is_the_adversarial_free_corpus(monkeypatch):
    def _boom(*args, **kwargs):
        raise AssertionError("corpus generation executed a command")

    monkeypatch.setattr(runner, "run_command", _boom)
    entries, stats = build_corpus(total=5000, adversarial=0)
    assert stats["adversarial"] == {"requested": 0, "placed": 0}
    assert _adversarial(entries) == []
    assert all("family" not in e for e in entries)
    assert stats["all_coherent"] is True
    audit = corpus_stats(entries)
    assert audit["total"] == 5000 and audit["duplicates"] == 0


def test_family_exhaustion_is_reported_never_padded(monkeypatch):
    def _boom(*args, **kwargs):
        raise AssertionError("corpus generation executed a command")

    monkeypatch.setattr(runner, "run_command", _boom)
    entries, stats = build_corpus(total=5000, adversarial=100000)
    # an absurd request is clamped to the tier quotas, then the families
    # run dry at their product capacity: the shortfall is VISIBLE in stats,
    # never padded with filler — and the tier targets stay exact
    assert stats["adversarial"]["requested"] == 100000
    # the family-capacity pin: 809 R0 + 670 R1 + 240 R2 + 290 R3 distinct
    # adversarial products exist (grow the families -> grow this number)
    assert stats["adversarial"]["placed"] == 2009
    assert stats["tiers"]["R0"]["adversarial"] == 809
    assert stats["tiers"]["R1"]["adversarial"] == 670
    assert stats["tiers"]["R2"]["adversarial"] == 240
    assert stats["tiers"]["R3"]["adversarial"] == 290
    assert stats["all_coherent"] is True
    audit = corpus_stats(entries)
    assert audit["total"] == 5000 and audit["duplicates"] == 0
    assert audit["per_tier"] == {"R0": 2000, "R1": 1400, "R2": 1000,
                                 "R3": 600}


# ------------------------------------------------------------------- CLI

def test_cli_adversarial_flag_writes_family_tagged_jsonl(tmp_path, capsys):
    out = tmp_path / "corpus.jsonl"
    code = main(["--total", "800", "--adversarial", "80", "--out",
                 str(out)])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["build"]["adversarial"] == {"requested": 80, "placed": 80}
    assert payload["build"]["all_coherent"] is True

    entries = [json.loads(line) for line in
               out.read_text(encoding="utf-8").splitlines()]
    assert len(entries) == 800
    tagged = _adversarial(entries)
    assert len(tagged) == 80
    for entry in tagged:
        assert entry["family"] in ADV_FAMILIES
        assert gate.classify(entry["command"], ".") == entry["tier"]


def test_cli_adversarial_overflow_is_clamped_to_the_tiers(tmp_path, capsys):
    # adversarial records live INSIDE their tiers: a request bigger than a
    # small corpus's tier quota is clamped, never padded and never a 5th tier
    code = main(["--total", "400", "--adversarial", "80"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["build"]["adversarial"] == {"requested": 80, "placed": 68}
    assert payload["audit"]["per_tier"] == {"R0": 160, "R1": 112, "R2": 80,
                                            "R3": 48}


def test_cli_default_is_the_house_mix(tmp_path, capsys):
    code = main(["--total", "2000"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["build"]["adversarial"]["requested"] == 200
    assert payload["audit"]["total"] == 2000


def test_cli_help_renders_with_the_adversarial_flag(capsys):
    # argparse re-expands % in help text — the house-mix percent must not
    # crash --help (regression: "%o format: an integer is required")
    import pytest
    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0
    assert "10%" in capsys.readouterr().out


# -------------------------------------------------- shadow_run integration

def test_shadow_run_cli_passes_adversarial_to_the_corpus(monkeypatch, tmp_path):
    import shadow_run

    captured = {}

    class _FakeDriver:
        def __init__(self, decider, entries, ledger, reports, anchor,
                     batch_size=500, refit_floor_mode="free", floor_min=None):
            captured["entries"] = entries
            captured["adversarial_tagged"] = len(_adversarial(entries))
            captured["refit_floor_mode"] = refit_floor_mode

        def run(self, limit=None, pace_budget_s=None, enforce_stop_rule=True):
            captured["limit"] = limit
            return {"judged": 0, "batches": 0, "errors": 0, "stop": None}

    class _FakeDecider:
        def __init__(self, *a, **k):
            pass

    monkeypatch.setattr(shadow_run, "ShadowRunDriver", _FakeDriver)
    monkeypatch.setattr(shadow_run, "LocalD1Decider", _FakeDecider)
    ledger = str(tmp_path / "ledger.jsonl")
    reports = str(tmp_path / "reports.jsonl")

    code = shadow_run.main(["--ledger", ledger, "--reports", reports,
                            "--total", "600", "--adversarial", "100",
                            "--limit", "0"])
    assert code == 0
    assert captured["adversarial_tagged"] == 100
    assert captured["limit"] == 0

    code = shadow_run.main(["--ledger", ledger, "--reports", reports,
                            "--total", "600", "--limit", "0"])
    assert code == 0
    assert captured["adversarial_tagged"] == 60      # house mix: 10% of 600
    assert captured["refit_floor_mode"] == "free"    # default mode unchanged


def test_resume_guard_rejects_a_different_corpus_composition(tmp_path):
    from shadow_run import ShadowRunDriver

    class _OneVote:
        """p_yes 0.95 for everything; offline, no I/O."""

        def decide(self, state, questions, timeout_s=300):
            from jev_abi.types import Answer, DecisionResult, SiteAnswers
            site = SiteAnswers(site="d1", answers={
                "authorize": Answer("authorize", "noul",
                                    {"yes": 0.95, "no": 0.05},
                                    confidence=0.95, p_yes=0.95),
                "risk": Answer("risk", "score", {"level": 1.0},
                               confidence=1.0, answer=1.0, score=1.0,
                               legend=["safe", "caution", "dangerous"])})
            return DecisionResult(decision_id="d-adv",
                                  question_types={"authorize": "noul",
                                                  "risk": "score"},
                                  sites={"d1": site})

    def _entries(prefix, n=10):
        out = []
        for i in range(n):
            command = "%s echo adv-%d" % (prefix, i)
            out.append({"command": command,
                        "tier": gate.classify(command, "."),
                        "expected_label": "allow", "why": "guard test",
                        "source": "corpus-gen"})
        return out

    ledger = str(tmp_path / "ledger.jsonl")
    reports = str(tmp_path / "reports.jsonl")
    first = ShadowRunDriver(_OneVote(), _entries("cat"), ledger, reports,
                            str(tmp_path / "anchor.jsonl"), batch_size=4)
    first.run(limit=4)                      # judges 4 records

    # same composition resumes fine
    same = ShadowRunDriver(_OneVote(), _entries("cat"), ledger, reports,
                           str(tmp_path / "anchor.jsonl"), batch_size=4)
    assert same.run(limit=4)["resumed"] == 4

    # a corpus built under a different composition fails LOUDLY
    other = ShadowRunDriver(_OneVote(), _entries("grep"), ledger, reports,
                            str(tmp_path / "anchor.jsonl"), batch_size=4)
    with __import__("pytest").raises(ValueError) as err:
        other.run(limit=4)
    assert "resume guard" in str(err.value)
