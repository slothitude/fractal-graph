/* numbat.h — shared contracts for the Numbat OS kernel.
 *
 * C port of the decision-harness (qa/decision-harness): a deny-by-default,
 * ensemble-gated shell agent. Porting the contract to C proves the decision
 * vocabulary is implementation-independent, not tied to Python.
 */
#ifndef NUMBAT_H
#define NUMBAT_H

#include <stdbool.h>
#include <stddef.h>

/* Policy thresholds (SPEC §4) — single-organ numbers. */
#define THRESH_ALLOW 0.85   /* R0/R1 allow floor */
#define THRESH_R2    0.95   /* R2 allow floor (unreachable single-organ) */
#define DENY_P       0.20   /* p_yes <= this is a hard DENY */
#define RISK_MAX     3      /* risk < 3 to allow R0/R1 */
#define SPREAD_MAX   0.25   /* ensemble spread cap (kept for parity) */
#define DEFAULT_TIMEOUT 30  /* command timeout seconds */

/* Risk vocabulary: R0 read-only · R1 workspace-write · R2 network/outside/unknown
 * · R3 destructive (denylisted). */
enum tier { R0 = 0, R1 = 1, R2 = 2, R3 = 3 };

/* Gate outcomes: single-organ build has no ESCALATE_FANOUT. */
enum outcome { ALLOW = 0, DENY = 1, ESCALATE_HUMAN = 2 };

/* One typed decision question (d1 systemone vocabulary: noul|choice|score). */
typedef struct {
    char id[64];
    char type[16];            /* "noul" | "choice" | "score" */
    char instructions[512];
    char criteria[10][64];    /* score: levels; choice: options */
    int n_criteria;
} Question;

/* One typed answer back from the decider. */
typedef struct {
    char id[64];
    double p_yes;             /* noul */
    double score;             /* score: the chosen level index */
    double probabilities[10]; /* score/choice: per-criterion probability */
    char criteria[10][64];    /* resolved criterion names (legend) */
    int n_criteria;
} Answer;

/* One proposer proposal (the JSON contract). */
typedef struct {
    char command[1024];
    char rationale[256];
    bool finish;
    char summary[256];
} Proposal;

/* One ledger round record. */
typedef struct {
    int round;
    char decision[24];        /* allow|deny|escalate-allowed|escalate-denied|refused|error */
    char command[1024];
    char command_hash[65];    /* sha256 hex of command; "" when none */
    char risk_tier[4];        /* "R0".."R3" or "" */
    double verdict_p;         /* authorize p_yes (0 when undecided) */
    int exit_code;            /* -1 when not run */
    int timed_out;            /* 0/1 */
    char output_tail[512];
    long long esc_id;         /* SPEC-37 M5: the telegramd escalation this
                                 leg cross-references (0 = no daemon leg);
                                 the two chains meet on esc_id + command_hash */
} Record;

#endif /* NUMBAT_H */
