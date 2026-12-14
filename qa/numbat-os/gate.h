/* gate.h — static denylist, risk-tier classifier, single-organ gate policy.
 * C port of decision-harness gate.py. Pure: strings in, plain data out. */
#ifndef NUMBAT_GATE_H
#define NUMBAT_GATE_H

#include "numbat.h"

/* Return the denylist reason for `cmd`, or NULL when clean
 * (case-insensitive substring scan, first hit wins). */
const char *deny_hit(const char *cmd);

/* 1 when the command is a single command (no top-level chaining or
 * substitution), 0 otherwise. Fail-closed: any ; && || | ` $( \n \r. */
int valid_shape(const char *cmd);

/* Risk tier R0|R1|R2|R3 — ordered, first match wins; unknowns default R2. */
enum tier classify(const char *cmd);

/* Single-organ gate policy. R3 → DENY (deterministic, zero-model);
 * p_yes <= DENY_P → DENY; R0/R1 allow at p_yes >= THRESH_ALLOW and
 * risk < RISK_MAX; a single organ may never ALLOW R2. */
enum outcome apply_policy(enum tier t, double p_yes, double risk_score);

#endif
