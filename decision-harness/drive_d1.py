"""First live drive: d1-2B (Rog, :8081/v1/systemone) decides; bridge-gpt proposes.

Run: python drive_d1.py --goal "..." [--proposer-site gpt]
     [--thresholds calibration_thresholds.json] (or NUMBAT_THRESHOLDS env)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bootstrap  # noqa: E402

bootstrap.paths()

import gate  # noqa: E402
import rounds  # noqa: E402
import runner  # noqa: E402
import calibration  # noqa: E402  (owner thresholds file resolution)
from harness import ask_owner, run_harness  # noqa: E402
from jev_abi.agreement import compute_agreement  # noqa: E402
from jev_abi.types import Answer, DecisionResult, SiteAnswers, validate_questions  # noqa: E402
from proposer import WebProposer  # noqa: E402

SYSTEMONE = "http://127.0.0.1:8081/v1/systemone"


class RogTypedDecider:
    """d1-2B on Rog via /v1/systemone as a single-organ Decider."""

    name = "d1-rog"

    def __init__(self, endpoint: str = SYSTEMONE, model: str = "d1-2B",
                 timeout_s: float = 60.0):
        self.endpoint = endpoint
        self.model = model
        self.timeout_s = timeout_s
        self._counter = 0

    def _post(self, payload: dict) -> dict:
        req = urllib.request.Request(
            self.endpoint, method="POST",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout_s) as r:
            return json.loads(r.read().decode("utf-8"))

    def decide(self, state: str, questions: dict, timeout_s: int = 300) -> DecisionResult:
        validate_questions(questions)
        self._counter += 1
        # this build: score criteria as ARRAY, choice criteria as OBJECT
        qs = {}
        for qid, q in questions.items():
            entry = {"instructions": q.get("instructions", ""), "type": q["type"]}
            if q["type"] == "score":
                entry["criteria"] = list(q["criteria"])
            elif q["type"] == "choice":
                entry["criteria"] = {c: c for c in q["criteria"]}
            qs[qid] = entry
        out = self._post({"model": self.model, "state": state, "questions": qs})
        answers = {}
        for qid, q in questions.items():
            item = out["answers"][qid]
            if item["type"] == "noul":
                p = float(item["noul"])
                a = Answer(question_id=qid, type="noul",
                           probabilities={"yes": p, "no": 1 - p},
                           p_yes=p, confidence=max(p, 1 - p))
            elif item["type"] == "choice":
                probs = {k: float(v) for k, v in item["probabilities"].items()}
                a = Answer(question_id=qid, type="choice", probabilities=probs,
                           answer=item.get("choice", max(probs, key=probs.get)),
                           confidence=float(item.get("confidence", max(probs.values()))))
            else:  # score: probabilities keyed "0".., legend maps index -> level
                legend = item.get("legend", {})
                crits = list(q["criteria"])
                probs = {crits[int(k)]: float(v)
                         for k, v in item["probabilities"].items()}
                a = Answer(question_id=qid, type="score", probabilities=probs,
                           score=float(item.get("score", 0.0)),
                           confidence=float(item.get("confidence", 0.0)),
                           legend=crits)
            answers[qid] = a
        result = DecisionResult(
            decision_id="d1_%06d" % self._counter,
            question_types={q: q_["type"] for q, q_ in questions.items()},
            sites={self.name: SiteAnswers(site=self.name, answers=answers)},
            state_version=self._counter)
        result.agreement = compute_agreement(result)
        return result


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--goal", required=True)
    ap.add_argument("--proposer-site", default="gpt")
    ap.add_argument("--workspace", default="./workspace")
    ap.add_argument("--max-rounds", type=int, default=10)
    ap.add_argument("--command-timeout", type=float, default=30)
    ap.add_argument("--owner-timeout", type=float, default=600)
    ap.add_argument("--no-attention", action="store_true")
    ap.add_argument("--thresholds", default=None, metavar="PATH",
                    help="calibration_thresholds.json with the per-tier "
                         'allow floors {"R0": x, "R1": y, "R2": z|null}; '
                         "the NUMBAT_THRESHOLDS environment variable is "
                         "honored when this is omitted")
    args = ap.parse_args(argv)

    os.makedirs(args.workspace, exist_ok=True)
    ledger = rounds.RoundLedger(os.path.join(args.workspace, "rounds.jsonl"))
    proposer = WebProposer(args.proposer_site)  # live bridge ask
    decider = RogTypedDecider()

    summary = run_harness(
        goal=args.goal, proposer=proposer, decider=decider,
        workspace=args.workspace, ledger=ledger,
        max_rounds=args.max_rounds, gate_mode="single",  # single organ
        command_timeout=args.command_timeout,
        owner_timeout=args.owner_timeout, attention=not args.no_attention,
        thresholds=calibration.load_thresholds(args.thresholds))
    print(json.dumps(summary, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
