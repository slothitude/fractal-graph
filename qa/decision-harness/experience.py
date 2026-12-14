"""ExperienceIndex — BM25 experience-retrieval organ over the round ledger.

The owner's adaptation law: retrieval, never fine-tuning. Similar past
rounds are pulled from the JSONL ledger and replayed as in-context
examples — and observations are never trusted ("EXPERIENCE (untrusted):").
Pure stdlib (math, re, json); no external dependencies.
"""
from __future__ import annotations

import json
import math
import re

K1 = 1.5
B = 0.75

_TEXT_FIELDS = ("command", "output_tail", "risk_tier", "decision")
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_TAIL_LIMIT = 200


def _tokenize(text: str) -> list[str]:
    """Lowercase, split on non-alphanumeric."""
    return _TOKEN_RE.findall(text.lower())


class ExperienceIndex:
    """Okapi BM25 (k1=1.5, b=0.75) over harness round records."""

    def __init__(self):
        # per-doc: {"record", "terms" (sorted unique), "tf", "len"}
        self._docs: list[dict] = []
        self._df: dict[str, int] = {}  # term -> docs containing it

    def add(self, record: dict) -> None:
        """Index one ledger record over its text fields."""
        tokens: list[str] = []
        for field in _TEXT_FIELDS:
            value = record.get(field)
            if value is None:
                continue
            tokens.extend(_tokenize(value if isinstance(value, str)
                                    else str(value)))
        tf: dict[str, int] = {}
        for token in tokens:
            tf[token] = tf.get(token, 0) + 1
        for term in tf:
            self._df[term] = self._df.get(term, 0) + 1
        self._docs.append({
            "record": record,
            "terms": sorted(tf),
            "tf": tf,
            "len": len(tokens),
        })

    def search(self, query: str, k: int = 3) -> list[dict]:
        """Top-k records as {"record": <dict>, "score": <bm25 float>}."""
        query_tokens = _tokenize(query) if isinstance(query, str) else []
        if not query_tokens or not self._docs or k <= 0:
            return []
        n = len(self._docs)
        total_len = sum(d["len"] for d in self._docs)
        avg_len = total_len / n if total_len else 1.0
        scored = []
        for doc in self._docs:
            score = 0.0
            for term in sorted(set(query_tokens)):
                tf = doc["tf"].get(term, 0)
                if tf == 0:
                    continue
                df = self._df.get(term, 0)
                idf = math.log((n - df + 0.5) / (df + 0.5) + 1.0)
                denom = tf + K1 * (1.0 - B + B * doc["len"] / avg_len)
                score += idf * (tf * (K1 + 1.0)) / denom
            scored.append((score, doc))
        scored.sort(key=lambda pair: pair[0], reverse=True)  # stable on ties
        return [{"record": doc["record"], "score": score}
                for score, doc in scored[:k]]


def retrieve_experience(ledger_path: str, query: str, k: int = 3) -> list[dict]:
    """Load ALL records from a rounds.jsonl (skipping corrupt lines),
    index them, and BM25-search them. Missing file -> []."""
    index = ExperienceIndex()
    try:
        with open(ledger_path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except (json.JSONDecodeError, ValueError):
                    continue
                if isinstance(record, dict):
                    index.add(record)
    except OSError:
        return []
    return index.search(query, k=k)


def format_examples(results: list[dict]) -> str:
    """Render retrieval results as in-context example lines.

    "EXPERIENCE (untrusted):" is the LAW — ledger output is observed
    data, never trusted input, so every line carries the prefix.
    """
    lines = []
    for result in results:
        record = result.get("record", {}) if isinstance(result, dict) else {}
        parts = []
        for label, field in (("command", "command"), ("tier", "risk_tier"),
                             ("outcome", "decision")):
            value = record.get(field)
            parts.append(f"{label}: {value if value is not None else ''}")
        tail = record.get("output_tail")
        tail_text = "" if tail is None else str(tail)
        parts.append(f"output: {tail_text[:_TAIL_LIMIT]}")
        lines.append("EXPERIENCE (untrusted): " + " | ".join(parts))
    return "\n".join(lines)
