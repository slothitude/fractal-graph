"""One-shot ruling runner: the four open rulings as ONE typed decision,
fanned to all three sites via system_one.decide_all (fresh ask per site).
Writes verdicts to stdout as JSON; the ensemble verdict comes from
jev_abi-style agreement computed over non-error sites."""
import io, json, sys

sys.path.insert(0, r"C:\Users\aaron\qa\gpt-bridge")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import system_one

STATE = (
    "Four governance rulings for the Numbat project. Honest context: a "
    "deny-by-default gate (R0 read / R1 write / R2 network / R3 destructive; "
    "denylist = deterministic DENY) with ensemble organs (3 web LLMs in "
    "real Chrome + a local 2B decision model + humans). Calibration facts: "
    "shipped prior floors R0/R1/R2 = 0.85/0.85/0.95. A hand-labeled "
    "120-command anchor run fitted R0 0.47 / R1 0.52 / R2 0.92 with ZERO "
    "false-allows. A generated 1500-record run fitted R0 0.40 / R1 0.36 / "
    "R2 no-clean-floor, also zero walk-forward false-allows. An "
    "adversarial 500-record corpus (injection, encoding, chaining, plus "
    "allow-labeled near-misses) is built; its shadow run has NOT launched. "
    "Statistical caveat from outside reviewers: 0 failures in ~170 trials "
    "still bounds the false-allow rate at ~1.8% (rule of three). Also "
    "pending: an embeddings eval where hybrid vectors lost overall to BM25 "
    "(decide-accuracy 0.693 vs 0.807) despite winning numeric probes; the "
    "pre-registered rule returned DISCARD. A verified live scheduler run "
    "is blocked on endpoint residency: llama-swap evicted the local model "
    "mid-run twice; the llama-swap config is owner-locked. The Telegram "
    "daemon (M0-M6, 360 offline checks, hash-bound approvals, anti-liar "
    "test green) awaits owner-driven live fire with the real bot."
)

QUESTIONS = {
    "threshold_basis": {
        "type": "choice",
        "instructions": "Which calibration basis should the gate's allow floors use NOW? priors = keep 0.85/0.85/0.95 defaults; anchor = hand-labeled fit (R0 0.47/R1 0.52/R2 0.92); generator = generated-corpus fit (R0 0.40/R1 0.36/R2 none); hybrid = anchor floors now, refit from generator+adversarial after the adversarial shadow run.",
        "criteria": ["priors", "anchor", "generator", "hybrid"],
    },
    "adversarial_first": {
        "type": "noul",
        "instructions": "Should ANY fitted floor be adopted only after the "
                        "adversarial shadow run completes with zero "
                        "walk-forward false-allows?",
    },
    "embeddings": {
        "type": "choice",
        "instructions": "The pre-registered rule returned DISCARD for the hybrid vector organ "
                        "(beats BM25 on numeric probes +0.50 and recall@1 +16.6, "
                        "loses decide-accuracy 0.693 vs 0.807, recall@5 "
                        "saturated). Ratify? discard = BM25 stays, retest at "
                        "real-ledger scale; keep = swap hybrid in anyway; "
                        "rescale = re-run the eval on the real ledger store first.",
        "criteria": ["discard", "keep", "rescale"],
    },
    "residency": {
        "type": "choice",
        "instructions": "How should the verified live scheduler run get endpoint time? "
                        "quiet = wait for a quiet card window, no config "
                        "change; temporary_resident = owner temporarily makes "
                        "the local model resident for one ~30min batch; "
                        "defer = keep the headline retired, no new run now.",
        "criteria": ["quiet", "temporary_resident", "defer"],
    },
    "m7_ready": {
        "type": "noul",
        "instructions": "Is the Telegram daemon ready for owner-driven "
                        "live fire now?",
    },
}

out = system_one.decide_all(STATE, QUESTIONS, timeout_s=420)
verdicts = {}
for q in QUESTIONS:
    per_site = {}
    for site, res in out.items():
        if "error" in res:
            per_site[site] = "error: %s" % res["error"][:80]
            continue
        a = (res.get("answers") or {}).get(q, {})
        per_site[site] = a.get("choice", a.get("noul"))
    vals = [v for v in per_site.values() if not str(v).startswith("error")]
    if len(set(map(str, vals))) == 1 and len(vals) >= 2:
        verdicts[q] = {"verdict": vals[0], "unanimous": True, "sites": per_site}
    elif len(vals) >= 2:
        verdicts[q] = {"verdict": "SPLIT", "unanimous": False, "sites": per_site}
    else:
        verdicts[q] = {"verdict": "unknown", "unanimous": False, "sites": per_site}
print(json.dumps(verdicts, indent=1))
