# jev_abi — Numbat: the provider-neutral decision ABI (noul/choice/score)

**Numbat** (owner-named) is the training-free wrapper that turns ANY model —
web LLM ensembles, local decision models like d1-2B, algorithmic baselines,
eventually humans — into a typed decision organ answering noul/choice/score
questions. No training: the prompt contract, tolerant parsing, normalization,
agreement verdicts and hashed ledger do the conversion.

`jev_abi` is that typed decision contract, shared by consumers that need a
model's judgment but must not depend on any particular model or vendor. A
caller hands it a `state` plus a dict of typed questions and gets back a
`DecisionResult`: per-site typed `Answer`s, per-question agreement verdicts,
and full provider isolation (a failed site is an error field, never an
exception).

## The four surfaces

**types / validation** (`types.py`) — question types are `noul` (yes/no
lean, with `p_yes`), `choice` (pick one of >=2 named criteria), `score`
(weighted median over 2-10 ordered criteria). `validate_questions` raises
`ABIError` on malformed requests: empty dict, unknown type, missing/duplicate
criteria. Core dataclasses: `Answer`, `SiteAnswers`, `DecisionResult`.

**agreement** (`agreement.py`) — `compute_agreement` reduces the sites'
answers to one verdict per question: `unanimous`, `split`, or `unknown`.
A site with an `error` or missing answer never votes; fewer than two usable
sites means `unknown` (a single voice is not a decision). `p_min`/`p_max`
and `spread` carry the vote spread. Single-site runs answer with
usable_sites == 1 and verdict `unknown` by design — gate on
`p_min`/`p_max`, not the verdict, when one voice is all you asked for.

**deciders** (`decider.py`, `web.py`) — `Decider` is a Protocol:
`decide(state, questions, timeout_s=300) -> DecisionResult`. `FakeDecider`
runs a caller-supplied script and normalizes raw answers through exactly the
same shape as the real path, so tests exercise true answer structures.
`WebEnsembleDecider` adapts the gpt-bridge web ensemble (ask-per-site,
JSON answer envelopes). It is model-independent per PWDH: swap the sites or
the model behind them and the ABI contract does not change.

**ledger** (`ledger.py`) — append-only JSONL with per-record integrity:
`record_hash = sha256` over canonical JSON of the record minus the hash
field. `append` never rewrites; `iter_records` yields parsed dicts (skipping
corrupt lines); `verify()` re-reads the raw file and is True only when every
line is a valid JSON object whose hash matches. Corrections are new records,
never edits.

## Running tests

```
cd C:/Users/aaron/qa && C:/Users/aaron/qa/gpt-bridge/.venv/Scripts/python.exe -m pytest jev_abi -v -p no:cacheprovider
```

## THE TESTING LAW

Tests never open a browser and never touch the network. Tests stay offline
because they use `FakeDecider` or inject an `ask` callable (a plain function
returning a JSON answer string); the live browser path exists only behind
`WebEnsembleDecider.decide()` — reached by calling it, not by constructing
it. A green suite therefore proves the logic alone.

## Consumers

- **decision-harness** — shell gating: asks the ensemble typed questions
  before running risky commands, uses agreement verdicts to allow/block.
- **jev-unix gym** — scheduler experiments: uses `Decider` as the judgment
  oracle so scheduling policies can be tested without a live model.
- **PWDH vision** — the model-independence rule: any provider behind the
  `ask` seam must satisfy the same contract, so decisions are portable
  across ensembles.
