# Numbat Embedding Decision Organ — Design Synthesis

*Three-way consult synthesis (ChatGPT + Claude + DeepSeek, 2026-12-14). Canon
input for the exemplar-organ build. Sources: /tmp/consult5 replies.*

## Classification (three-way convergent)

**Confidence-gated, episodic decision system with an outcome-grounded,
non-parametric learning layer** = case-based reasoning (Aamodt & Plaza 1994)
+ selective prediction (Chow 1957) + learning-to-defer + drift-aware
continual learning, on a modern embedding substrate. Not RAG: RAG informs a
generator; Numbat retrieves *outcome-labelled experiences* and computes the
decision directly. Closest named prior art: **Neural Episodic Control**
(Pritzel et al. 2017), Model-Free Episodic Control, kNN-LM/RETRO,
Nosofsky's GCM, RA-DT/REGENT, CBR-RAG, clinical/legal CBR.

**What is not old** (the candidate novelty): the integrated lifecycle —
attach → bootstrap → accumulate outcomes → learn locally → measure
independence → re-escalate on drift — with the append-only hash-chained
ledger as the single source of truth and "% decided locally" as a
first-class metric. Claude's verdict: "good engineering, not new science"
— which is the correct standard to hold.

## The one essential correction

**Similarity is NOT confidence.** Confidence must incorporate: neighbour
distance · count of independent supporting observations · neighbour
agreement · variance of observed outcomes · calibration error on held-out
outcomes · distribution-shift indicators. A close match with contradictory
outcomes = LOW confidence. Generic text embeddings measure surface
resemblance, not decision equivalence — the embedding must be structured so
distance reflects outcome-relevance.

## Self-pruning design (three-way merged rules)

Two layers: the **Ledger never prunes** (immutable, rebuild-able source of
truth); only the derived **exemplar organ** is maintained.

| Op | Rule |
|---|---|
| KEEP | decision-boundary exemplars · rare-but-high-cost tail events · sparse-region coverage (preserves the abstention signal) · failures |
| MERGE | near-duplicates (cos > 0.95) with CONSISTENT outcomes → centroid carrying count + outcome mean/variance + ledger provenance pointers |
| SPLIT/FLAG | same-state divergent outcomes → test hidden variable; flag the state representation as deficient rather than silently splitting |
| DECAY | weight, not existence — rate driven by detected drift signal, not raw age |
| DELETE | only from the index, only derived exemplars with no measurable contribution; reversible by ledger rebuild |

**The catastrophe** (named by all three): premature compression — merging
close embeddings whose outcomes differed destroys the distinction that made
the experience valuable → confidently wrong. Its cousins: tail-event pruning
(removes exactly the protection for tail latency), merge-induced boundary
blur, abstention erosion (pruning sparse regions stops escalation),
feedback collapse (pruned store → narrower decisions → narrower data → more
pruning), drift mistaken for contradiction.

**Safeguards**: protected anomaly tier · outcome-disagreement detection ·
shadow-evaluate every prune against the full ledger before committing · cap
per-epoch prune fraction · validate weaning on a held-out, never-pruned
ledger slice · pruning is GOVERNED, not automatic.

## The cascade this completes

```
embeddings organ (µs, ledger-fed, abstains on low similarity)
  ↳ d1-2B (forward pass, abstains on low confidence)
    ↳ 3-site ensemble (unanimous + fitted thresholds)
      ↳ human (hash-bound, in-editor)
```

Each rung abstains upward. Similarity feeds the decision; confidence comes
from the corrections above.

## The flagship experiment (ChatGPT's proposal, endorsed)

Four policies on identical workloads: permanent ensemble · fixed trained
decision model · embeddings-without-abstention · **Numbat with adaptive
abstention + pruning**. Measure decision quality, calibration (ECE),
escalation rate, operating cost, recovery after deliberate distribution
shifts, and the effect of pruning cycles. Also required by Claude:
ablations (kNN-only vs model-only vs ensemble), off-policy evaluation
(logged outcomes reflect the old policy — exploration or IPS/doubly-robust
or you entrench past behavior), and held-out workload mixes.

**Measure safe autonomy, not just % decided locally.**
