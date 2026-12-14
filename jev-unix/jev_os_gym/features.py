#!/usr/bin/env python3
"""#0 state decomposition: the decision-relevant feature layer for the JEV-OS gym.

The flagship_v01 post-mortem measured the aliasing failure directly: every
scheduler state hashed to >= 0.7 cosine similarity because the state text was
a flat dump (tick/resources/counts/history tail) with the discriminating
quantities nowhere in it. This module decomposes the snapshot into the numbers
a scheduling decision actually turns on — slack, wait, urgency, memory,
blocked-ness — in two shapes:

  * ``task_features`` / ``domain_matrix``  — numeric rows a linear probe or
    metric-learning model consumes (fixed-length, zero-padded/truncated).
  * ``state_digest`` — a compact state STRING whose per-task lines are SORTED
    by (slack, -priority) so the ordering itself is in the text; a hashed
    embedding of the digest therefore discriminates decisions by construction.

Pure stdlib, deterministic, no simulator import (it must stay importable from
both the gym and the flagship without circulars).

WIRE POINT (documented, deliberately NOT executed — the flagship's collected
``state_text`` must stay byte-comparable across runs, so jev_typed.py is
untouched): ``JevTypedController.choose()`` builds its state string at
``state_text = self._compact_state(s)`` (jev_typed.py, just before the
``/v1/systemone`` POST, ~line 187). The one-line swap is::

    state_text = state_digest(s, key)   # per non-empty domain key, not _compact_state

i.e. build one digest per non-empty domain (or a pooled digest over the union)
and POST that instead. Everything downstream (MAX_ASK, question sets, fallback)
is unchanged; only the state text — and with it the embedding's ability to
discriminate — moves.
"""
from __future__ import annotations

from typing import Any

# Kinds the one-hot carries explicitly; every other kind (link, tests, index,
# backup, ...) clips to the implicit "other" bucket: all four flags zero.
KNOWN_KINDS: tuple[str, ...] = ("interactive", "network", "compile", "maintenance")

DOMAIN_VIEWS: tuple[str, ...] = ("ready", "runnable", "disk_wait", "network_wait")

# Domain one-hot in admit/cpu/disk/network order (the decision domains).
DOMAIN_ONEHOT: dict[str, tuple[float, float, float, float]] = {
    "ready": (1.0, 0.0, 0.0, 0.0),         # admit
    "runnable": (0.0, 1.0, 0.0, 0.0),      # cpu
    "disk_wait": (0.0, 0.0, 1.0, 0.0),     # disk
    "network_wait": (0.0, 0.0, 0.0, 1.0),  # network
}

TICK_NORM = 500.0          # the simulator's default max_ticks horizon
DIGEST_MAX_CHARS = 1200    # the systemone endpoint's state budget (jev_typed law)

# Dim map for a domain_matrix row. 12 task features + 6 cross features = 18
# natural dims; D (default 16) truncates the tail. The domain one-hot is placed
# FIRST in the cross block so all four admit/cpu/disk/network dims survive the
# default D=16 cut; memory_free_frac and tick_norm (constant within any single
# domain_matrix call) then occupy dims 16/17 and survive only for D >= 18.
TASK_FEATURE_DIMS: tuple[str, ...] = (
    "slack", "slack_ratio", "age", "wait_ratio", "urgency", "mem_frac",
    "is_interactive", "is_network", "is_compile", "is_maintenance",
    "cpu_frac", "blocked")
CROSS_FEATURE_DIMS: tuple[str, ...] = (
    "d_admit", "d_cpu", "d_disk", "d_network", "memory_free_frac", "tick_norm")


def _finite(x: Any) -> float:
    """Coerce to a finite float; NaN/inf/None/garbage collapse to 0.0."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return 0.0
    return v if v == v and v not in (float("inf"), float("-inf")) else 0.0


def task_features(view: dict[str, Any], tick: int, resources: dict[str, Any],
                  priority_norm: float = 1.0) -> dict[str, float]:
    """Decision-relevant numeric features for one task view.

    ``priority_norm`` is urgency pre-normalised by the CALLER (priority divided
    by the max priority in the candidate domain — domain_matrix computes it per
    domain; a standalone caller passes whatever normalisation it wants).

    Every denominator is floored with max(1, .) and every value forced finite,
    so degenerate views (cpu_left 0, deadline == release, capacity 0) cannot
    produce NaN/inf.
    """
    release = _finite(view.get("release"))
    deadline = _finite(view.get("deadline"))
    cpu_left = max(0.0, _finite(view.get("cpu_left")))
    io_left = max(0.0, _finite(view.get("io_left")))
    # Views carry age already clamped by the simulator; re-clamp so a hand-made
    # view with a future release cannot push wait_ratio negative.
    age = max(0.0, _finite(tick) - release)

    work = max(1.0, cpu_left + io_left)                 # the gym's slack floor
    slack = deadline - _finite(tick) - work
    slack_ratio = slack / max(1.0, deadline - release)  # floor also catches deadline<release
    wait_ratio = age / max(1.0, age + cpu_left + io_left)
    urgency = _finite(priority_norm)
    mem_frac = max(0.0, _finite(view.get("memory"))) / max(1.0, _finite(resources.get("memory_capacity")))
    cpu_frac = cpu_left / max(1.0, cpu_left + io_left)
    blocked = 1.0 if str(view.get("state", "")).endswith("_wait") else 0.0

    kind = str(view.get("kind", ""))
    onehot = {f"is_{k}": (1.0 if kind == k else 0.0) for k in KNOWN_KINDS}

    return {
        "slack": slack,
        "slack_ratio": slack_ratio,
        "age": age,
        "wait_ratio": wait_ratio,
        "urgency": urgency,
        "mem_frac": mem_frac,
        **onehot,
        "cpu_frac": cpu_frac,
        "blocked": blocked,
    }


def domain_matrix(snapshot: dict[str, Any], domain: str, D: int = 16) -> list[list[float]]:
    """Fixed-length feature matrix over one domain's task views.

    Row order = the snapshot's list order (the gym's canonical (release, id)
    sort). Each row is task_features(view, tick, resources, priority_norm)
    followed by the cross features: the 4-way admit/cpu/disk/network one-hot
    for ``domain``, then memory_free_frac, then tick/TICK_NORM — 18 natural
    dims, zero-padded or truncated to exactly D. An empty or unknown-domain
    snapshot yields no rows ([]); an unknown domain name raises ValueError so
    a silent wrong-key typo cannot poison a probe.
    """
    if domain not in DOMAIN_VIEWS:
        raise ValueError(f"unknown domain {domain!r}; expected one of {DOMAIN_VIEWS}")
    res = snapshot.get("resources") or {}
    tick = _finite(snapshot.get("tick"))
    views = list(snapshot.get(domain) or [])

    priorities = [_finite(v.get("priority")) for v in views]
    max_pri = max(priorities) if priorities else 0.0
    mem_free_frac = max(0.0, _finite(res.get("memory_free"))) / max(1.0, _finite(res.get("memory_capacity")))
    onehot = DOMAIN_ONEHOT[domain]
    tick_norm = tick / TICK_NORM

    rows: list[list[float]] = []
    for v, pri in zip(views, priorities):
        feats = task_features(v, tick, res, priority_norm=pri / max(1.0, max_pri))
        row = [feats[d] for d in TASK_FEATURE_DIMS] + list(onehot) + [mem_free_frac, tick_norm]
        rows.append((row + [0.0] * max(0, D))[:max(0, D)])
    return rows


def _num(x: Any) -> str:
    """Compact numeric text: integral floats print without a decimal tail."""
    v = _finite(x)
    return str(int(v)) if v == int(v) else f"{v:g}"


def state_digest(snapshot: dict[str, Any], domain: str) -> str:
    """Compact decision-relevant state string for one domain.

    Header line carries tick / memory_free / domain / candidate count; then one
    line per task view, SORTED by (slack ascending, priority descending, id) —
    the most urgent, highest-priority task is the FIRST body line. Leading with
    the discriminating quantities is the aliasing fix: two states that differ
    in which task is overdue now differ at byte 0 of their task block, so even
    a bag-of-tokens embedding separates them.

    Lines are dropped from the LEAST urgent tail until the text fits
    DIGEST_MAX_CHARS (the systemone endpoint budget), with a final hard clamp
    as the guarantee.
    """
    if domain not in DOMAIN_VIEWS:
        raise ValueError(f"unknown domain {domain!r}; expected one of {DOMAIN_VIEWS}")
    res = snapshot.get("resources") or {}
    tick = _finite(snapshot.get("tick"))
    views = list(snapshot.get(domain) or [])

    scored = []
    for v in views:
        cpu_left = max(0.0, _finite(v.get("cpu_left")))
        io_left = max(0.0, _finite(v.get("io_left")))
        slack = _finite(v.get("deadline")) - tick - max(1.0, cpu_left + io_left)
        scored.append((slack, _finite(v.get("priority")), str(v.get("id", "")), v))
    scored.sort(key=lambda s: (s[0], -s[1], s[2]))

    header = (f"domain={domain} tick={_num(tick)} "
              f"mem_free={_num(res.get('memory_free'))} n={len(views)}")
    lines = [
        f"{tid} {v.get('kind', '')} slack={_num(slack)} age={_num(v.get('age'))} "
        f"cpu_left={_num(v.get('cpu_left'))} mem={_num(v.get('memory'))} "
        f"pri={_finite(pri):.1f}"
        for slack, pri, tid, v in scored
    ]
    text = header + ("\n" + "\n".join(lines) if lines else "")
    while lines and len(text) > DIGEST_MAX_CHARS:
        lines.pop()  # tail = least urgent under the sort order
        text = header + "\n" + "\n".join(lines)
    return text[:DIGEST_MAX_CHARS]
