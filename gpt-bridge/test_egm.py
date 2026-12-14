"""Pure tests for the EGM review organ — injected fakes only: NO browser,
NO network, NO real ask calls."""
import os
import re
import sys
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import egm


def _write(path, text):
    path.write_text(text, encoding="utf-8")
    return str(path)


# --- the ELEPHANT: brief assembly ---

def test_brief_doc_first_then_contexts_in_order(tmp_path):
    doc = _write(tmp_path / "design.md", "DOC BODY")
    ctx1 = _write(tmp_path / "src_a.py", "CONTEXT ONE")
    ctx2 = _write(tmp_path / "src_b.py", "CONTEXT TWO")
    brief = egm.build_brief(doc, [ctx1, ctx2])
    assert brief.index("[DOCUMENT]") < brief.index("DOC BODY") \
        < brief.index("[CONTEXT 1/2]") < brief.index("CONTEXT ONE") \
        < brief.index("[CONTEXT 2/2]") < brief.index("CONTEXT TWO")
    assert doc in brief and ctx1 in brief and ctx2 in brief
    assert "[truncated]" not in brief  # under the cap: no marker


def test_brief_truncation_marker_cuts_hard(tmp_path):
    doc = _write(tmp_path / "big.md", "A" * 500 + "TAIL-MUST-DIE")
    brief = egm.build_brief(doc, max_chars=100)
    assert brief.endswith("[truncated]")
    assert len(brief) == 100 + len("\n[truncated]")
    assert "TAIL-MUST-DIE" not in brief  # hard cut, no partial promise


def test_brief_context_missing_skips_with_note(tmp_path):
    doc = _write(tmp_path / "design.md", "DOC BODY")
    ghost = str(tmp_path / "vanished.py")
    brief = egm.build_brief(doc, [ghost])
    assert "DOC BODY" in brief  # fail-open: the stage still goes ahead
    assert "[CONTEXT SKIPPED]" in brief and ghost in brief
    assert "not found" in brief


def test_brief_missing_doc_raises_loud(tmp_path):
    with pytest.raises(FileNotFoundError):
        egm.build_brief(str(tmp_path / "no-such-doc.md"))


# --- the GOLDFISH: prompt purity + site order ---

def test_goldfish_prompt_purity(tmp_path):
    """The captured ask sees the brief + THIS stage's instructions and
    nothing else: no other stage's instructions, no prior findings."""
    doc = _write(tmp_path / "design.md", "THE-ONLY-MATERIAL")
    brief = egm.build_brief(doc)
    seen = []
    egm.review_stage(brief, "zoom_out",
                     ask_fn=lambda p, timeout=300, site_name="gpt":
                     (seen.append(p), "ok")[1],
                     sites=("gpt",))
    assert len(seen) == 1
    prompt = seen[0]
    assert "THE-ONLY-MATERIAL" in prompt          # brief is in
    assert "REVIEW STAGE: zoom_out" in prompt     # stage instructions in
    assert "UNSTATED ASSUMPTIONS" in prompt       # this stage's focus
    assert "blocker/major/minor" in prompt        # severity law
    assert "CONTRADICTIONS" not in prompt         # correctness's focus is NOT
    assert "UNANSWERED QUESTIONS" not in prompt   # completeness's focus is NOT
    assert "PRIOR STAGE FINDINGS" not in prompt   # no implicit memory


def test_prior_findings_only_when_caller_passes_them(tmp_path):
    brief = egm.build_brief(_write(tmp_path / "d.md", "x"))
    seen = []
    egm.review_stage(brief, "correctness",
                     ask_fn=lambda p, timeout=300, site_name="gpt":
                     (seen.append(p), "ok")[1],
                     sites=("gpt",), prior_findings="1. [major] earlier gap")
    assert "=== PRIOR STAGE FINDINGS" in seen[0] \
        and "1. [major] earlier gap" in seen[0]
    assert seen[0].index("BRIEF") < seen[0].index("PRIOR STAGE FINDINGS")


def test_sites_asked_sequentially_in_given_order(tmp_path):
    brief = egm.build_brief(_write(tmp_path / "d.md", "x"))
    calls = []

    def fake_ask(prompt, timeout=300, site_name="gpt"):
        calls.append(site_name)
        return "%s findings" % site_name

    out = egm.review_stage(brief, "completeness", ask_fn=fake_ask,
                           sites=("claude", "gpt", "deepseek"))
    assert calls == ["claude", "gpt", "deepseek"]      # order preserved
    assert out["sites"] == ["claude", "gpt", "deepseek"]
    assert out["findings"]["gpt"] == "gpt findings"    # text per site
    assert out["sites_ok"] == 3 and out["sites_failed"] == 0
    assert not out["unavailable"]


def test_every_site_gets_the_same_fresh_prompt(tmp_path):
    brief = egm.build_brief(_write(tmp_path / "d.md", "SHARED-MARKER"))
    prompts = []

    def fake_ask(prompt, timeout=300, site_name="gpt"):
        prompts.append((site_name, prompt))
        return "ok"

    egm.review_stage(brief, "zoom_out", ask_fn=fake_ask,
                     sites=("gpt", "claude", "deepseek"))
    assert all("SHARED-MARKER" in p for _, p in prompts)  # pure brief each time
    assert len({p for _, p in prompts}) == 1  # identical: no site saw output


def test_unknown_stage_is_loud(tmp_path):
    with pytest.raises(ValueError):
        egm.review_stage("brief", "vibes", ask_fn=lambda *a, **k: "ok")


# --- fail-open law ---

def test_one_site_failing_fails_open(tmp_path):
    brief = egm.build_brief(_write(tmp_path / "d.md", "x"))

    def flaky(prompt, timeout=300, site_name="gpt"):
        if site_name == "claude":
            raise RuntimeError("browser died")
        return "%s findings" % site_name

    out = egm.review_stage(brief, "zoom_out", ask_fn=flaky,
                           sites=("gpt", "claude", "deepseek"))
    assert out["sites_ok"] == 2 and out["sites_failed"] == 1
    assert out["findings"] == {"gpt": "gpt findings",
                               "deepseek": "deepseek findings"}
    assert out["errors"] == [{"site": "claude",
                              "error": "RuntimeError: browser died"}]
    assert not out["unavailable"]


def test_all_sites_failing_marks_unavailable(tmp_path):
    def down(prompt, timeout=300, site_name="gpt"):
        raise ConnectionError("refused")

    out = egm.review_stage("brief", "correctness", ask_fn=down,
                           sites=("gpt", "claude"))
    assert out["unavailable"] is True
    assert out["sites_ok"] == 0 and out["sites_failed"] == 2
    assert out["findings"] == {}


def test_all_sites_failing_still_writes_report(tmp_path):
    def down(prompt, timeout=300, site_name="gpt"):
        raise ConnectionError("refused")

    out = egm.run_stage(_write(tmp_path / "d.md", "x"), "zoom_out",
                        ask_fn=down, sites=("gpt",), out_dir=str(tmp_path))
    report = open(out["report_path"], encoding="utf-8").read()
    assert out["unavailable"] is True
    assert "(no findings — site failed)" in report
    assert "ConnectionError: refused" in report
    assert egm.GATE_FOOTER in report


# --- report shape ---

def _run_one_stage(tmp_path, **kw):
    return egm.run_stage(_write(tmp_path / "design.md", "THE-DOC"),
                         kw.pop("stage", "zoom_out"),
                         ask_fn=lambda p, timeout=300, site_name="gpt":
                         "%s numbered findings" % site_name,
                         sites=("gpt", "claude"),
                         out_dir=str(tmp_path / "egm_reports"), **kw)


def test_report_filename_shape_and_dir_creation(tmp_path, monkeypatch):
    monkeypatch.setattr(egm.time, "strftime",
                        lambda fmt, *a, **k: "2026-12-14")  # deterministic
    out = _run_one_stage(tmp_path)
    assert out["report_path"] == os.path.join(str(tmp_path / "egm_reports"),
                                              "2026-12-14_zoom_out_report.md")
    assert os.path.exists(out["report_path"])  # dir was created


def test_report_matches_general_shape(tmp_path):
    out = _run_one_stage(tmp_path)
    name = os.path.basename(out["report_path"])
    assert re.match(r"^\d{4}-\d{2}-\d{2}_[a-z_]+_report\.md$", name)


def test_report_content_header_findings_disclosure_gate(tmp_path):
    out = _run_one_stage(tmp_path)
    report = open(out["report_path"], encoding="utf-8").read()
    assert "# EGM review — zoom_out" in report
    assert "- date: " in report
    assert "- sites asked: gpt, claude" in report
    assert "- brief chars: %d" % out["brief_chars"] in report
    assert "gpt numbered findings" in report          # verbatim
    assert "claude numbered findings" in report       # verbatim
    assert egm.DISCLOSURE in report                   # freshness honesty
    assert "ChatGPT memory" in report                 # names the caveat
    assert egm.GATE_FOOTER in report
    assert "## Site errors" not in report             # nothing failed


def test_result_dict_carries_the_contract_keys(tmp_path):
    out = _run_one_stage(tmp_path)
    for key in ("stage", "brief_chars", "sites_ok", "sites_failed",
                "report_path", "findings"):
        assert key in out
    assert out["stage"] == "zoom_out"
    assert out["findings"]["gpt"] == "gpt numbered findings"


def test_run_stage_passes_prior_findings_into_the_prompt(tmp_path):
    seen = []
    egm.run_stage(_write(tmp_path / "d.md", "x"), "correctness",
                  ask_fn=lambda p, timeout=300, site_name="gpt":
                  (seen.append(p), "ok")[1],
                  sites=("gpt",), out_dir=str(tmp_path),
                  prior_findings="1. [blocker] prior hole")
    assert "PRIOR STAGE FINDINGS" in seen[0] \
        and "1. [blocker] prior hole" in seen[0]


# --- the lazy default ask (real seam, still browser-free) ---

def test_default_ask_lazy_imports_bridge_subprocess(tmp_path, monkeypatch):
    """With no ask_fn, review_stage lazily imports gpt_bridge.ask_subprocess
    — faked here via sys.modules, so no browser ever spawns."""
    calls = []

    def fake_subproc(prompt, timeout=300, site_name="gpt"):
        calls.append(site_name)
        return "real-path answer"

    monkeypatch.setitem(sys.modules, "gpt_bridge",
                        types.SimpleNamespace(ask_subprocess=fake_subproc))
    out = egm.review_stage("brief", "completeness", sites=("gpt", "claude"))
    assert calls == ["gpt", "claude"]
    assert out["findings"]["claude"] == "real-path answer"


# --- CLI wiring (monkeypatched ask — never the real bridge) ---

def test_cli_bad_stage_exits_1(tmp_path):
    doc = _write(tmp_path / "d.md", "x")
    assert egm.main(["--doc", doc, "--stage", "vibes"]) == 1


def test_cli_bad_site_exits_1(tmp_path):
    doc = _write(tmp_path / "d.md", "x")
    assert egm.main(["--doc", doc, "--sites", "gpt,bogus"]) == 1
    assert egm.main(["--doc", doc, "--sites", "  "]) == 1


def test_cli_missing_doc_exits_1(tmp_path):
    assert egm.main(["--doc", str(tmp_path / "gone.md")]) == 1


def test_cli_one_stage_happy_path(tmp_path, monkeypatch):
    doc = _write(tmp_path / "design.md", "REAL DOC")
    calls = []

    def fake_subproc(prompt, timeout=300, site_name="gpt"):
        calls.append({"site": site_name, "timeout": timeout, "prompt": prompt})
        return "%s findings" % site_name

    monkeypatch.setitem(sys.modules, "gpt_bridge",
                        types.SimpleNamespace(ask_subprocess=fake_subproc))
    out_dir = str(tmp_path / "reports")
    rc = egm.main(["--doc", doc, "--context", _write(tmp_path / "c.py", "CTX"),
                   "--stage", "zoom_out", "--sites", "gpt,claude",
                   "--out", out_dir, "--timeout", "99"])
    assert rc == 0
    assert [c["site"] for c in calls] == ["gpt", "claude"]  # one stage, in order
    assert all(c["timeout"] == 99 for c in calls)
    assert all("UNSTATED ASSUMPTIONS" in c["prompt"] for c in calls)
    names = [f for f in os.listdir(out_dir) if f.endswith("_report.md")]
    assert len(names) == 1  # exactly one stage ran -> exactly one report
    assert re.match(r"^\d{4}-\d{2}-\d{2}_[a-z_]+_report\.md$", names[0])
    report = open(os.path.join(out_dir, names[0]), encoding="utf-8").read()
    assert egm.GATE_FOOTER in report
    # the BRIEF (doc + context) went into every prompt, not the report body
    assert all("REAL DOC" in c["prompt"] and "CTX" in c["prompt"]
               for c in calls)


def test_cli_sites_fail_still_exit_0(tmp_path, monkeypatch):
    doc = _write(tmp_path / "d.md", "x")

    def down(prompt, timeout=300, site_name="gpt"):
        raise ConnectionError("refused")

    monkeypatch.setitem(sys.modules, "gpt_bridge",
                        types.SimpleNamespace(ask_subprocess=down))
    rc = egm.main(["--doc", doc, "--sites", "gpt",
                   "--out", str(tmp_path / "reports")])
    assert rc == 0  # fail-open: report written, exit stays 0
    reports = os.listdir(str(tmp_path / "reports"))
    assert len(reports) == 1 and reports[0].endswith("_zoom_out_report.md")
