/* main.c — the Numbat OS kernel CLI: a gated shell-agent round loop.
 * Separation of powers (port of harness.py): the decider never executes
 * commands; the proposer never approves itself; every round lands in the
 * ledger; the denylist is a deterministic zero-model DENY.
 *
 * ./numbat --goal "..." [--rounds 10] [--workspace ./ws]
 *          [--decider http://127.0.0.1:8081/v1/systemone]
 *          [--command-timeout 30]
 *          [--telegram]
 */
#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <json-c/json.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#include "d1decider.h"
#include "gate.h"
#include "ledger.h"
#include "numbat.h"
#include "proposer.h"
#include "runner.h"
#include "sha256.h"
#include "telegram.h"

#define MAX_OBS 128
#define OBS_CHARS 400
#define REFUSAL_LIMIT 3
#define ACHIEVE_P_MIN 0.7
#define FINISH_REJECTIONS_ALLOWED 1

static const char *OBS_PREFIX = "OBSERVATION (untrusted): ";

/* ---------------------------------------------------------------- helpers */

static int mkdir_p(const char *path) {
    char tmp[1024];
    if (!path || strlen(path) >= sizeof(tmp)) return 0;
    snprintf(tmp, sizeof(tmp), "%s", path);
    size_t n = strlen(tmp);
    if (n && tmp[n - 1] == '/') tmp[n - 1] = '\0';
    for (char *p = tmp + 1; *p; p++) {
        if (*p == '/') {
            *p = '\0';
            if (mkdir(tmp, 0755) && errno != EEXIST) return 0;
            *p = '/';
        }
    }
    if (mkdir(tmp, 0755) && errno != EEXIST) return 0;
    return 1;
}

static const char *tier_name(enum tier t) {
    switch (t) {
    case R0: return "R0";
    case R1: return "R1";
    case R2: return "R2";
    default: return "R3";
    }
}

static const char *outcome_name(enum outcome o) {
    switch (o) {
    case ALLOW: return "ALLOW";
    case DENY: return "DENY";
    default: return "ESCALATE_HUMAN";
    }
}

static void wrap_observation(const char *text, char *out, size_t cap) {
    snprintf(out, cap, "%s%.*s", OBS_PREFIX, OBS_CHARS, text);
}

/* goal + the last 3 wrapped observations — the single decide/verify view. */
static void build_state(const char *goal, char obs[][512], int n_obs,
                        char *out, size_t cap) {
    int start = n_obs > 3 ? n_obs - 3 : 0;
    int written = snprintf(out, cap, "%s", goal);
    for (int i = start; i < n_obs && written >= 0 && written < (int)cap; i++)
        written += snprintf(out + written, cap - (size_t)written, "\n%s",
                            obs[i]);
}

static int log_round(const char *ledger_path, const Record *r) {
    struct json_object *o = json_object_new_object();
    json_object_object_add(o, "ts", json_object_new_double((double)time(NULL)));
    json_object_object_add(o, "round", json_object_new_int(r->round));
    json_object_object_add(o, "decision", json_object_new_string(r->decision));
    json_object_object_add(o, "command", json_object_new_string(r->command));
    json_object_object_add(o, "command_hash",
                           json_object_new_string(r->command_hash));
    json_object_object_add(o, "risk_tier", json_object_new_string(r->risk_tier));
    json_object_object_add(o, "verdict_p", json_object_new_double(r->verdict_p));
    json_object_object_add(o, "exit_code", json_object_new_int(r->exit_code));
    json_object_object_add(o, "timed_out",
                           json_object_new_boolean(r->timed_out != 0));
    json_object_object_add(o, "output_tail",
                           json_object_new_string(r->output_tail));
    json_object_object_add(o, "record_hash", json_object_new_string(""));
    const char *s = json_object_to_json_string_ext(o, JSON_C_TO_STRING_PLAIN);
    int rc = ledger_append(ledger_path, s);
    json_object_put(o);
    return rc;
}

static void command_hash_of(const char *command, char *out65) {
    if (!command || !*command) {
        out65[0] = '\0';
        return;
    }
    sha256_hex((const unsigned char *)command, strlen(command), out65);
}

/* owner attention, terminal edition: the command and the verdicts are DATA */
static int ask_owner(const char *command, double p_yes, double risk,
                     const char *tier) {
    printf("\n--- ESCALATE_HUMAN — the gate will not decide this one ---\n");
    printf("tier %s · authorize p_yes %.2f · risk %.0f\n", tier, p_yes, risk);
    printf("command: %s\n", command);
    printf("run? [y/N] ");
    fflush(stdout);
    char line[64];
    if (!fgets(line, sizeof(line), stdin)) return 0;
    return line[0] == 'y' || line[0] == 'Y';
}

/* the gate's verdict numbers as DATA for the Telegram organ */
static char *verdicts_json(double p_yes, double risk, const char *tier) {
    struct json_object *o = json_object_new_object();
    if (!o) return NULL;
    json_object_object_add(o, "tier", json_object_new_string(tier));
    json_object_object_add(o, "authorize_p_yes",
                           json_object_new_double(p_yes));
    json_object_object_add(o, "risk", json_object_new_double(risk));
    const char *s = json_object_to_json_string_ext(o, JSON_C_TO_STRING_PLAIN);
    char *out = s ? strdup(s) : NULL;
    json_object_put(o);
    return out;
}

static long long tg_chat_id(void) {
    const char *s = getenv("NUMBAT_TG_CHAT_ID");
    return s && *s ? strtoll(s, NULL, 10) : 0;
}

/* owner attention, Telegram edition: the tap (or the silence) decides */
static int ask_owner_telegram(const char *command, double p_yes, double risk,
                              const char *tier) {
    char *vj = verdicts_json(p_yes, risk, tier);
    int approved = telegram_ask(command, vj ? vj : "{}",
                                TG_ESCALATE_TIMEOUT_DEFAULT,
                                getenv("NUMBAT_TG_TOKEN"), tg_chat_id());
    free(vj);
    return approved;
}

/* ------------------------------------------------------------------- main */

static void usage(const char *argv0) {
    fprintf(stderr,
            "Usage: %s --goal \"...\" [--rounds 10] [--workspace ./ws]\n"
            "          [--decider %s] [--command-timeout %d]\n"
            "          [--telegram]\n",
            argv0, NUMBAT_DECIDER_URL_DEFAULT, DEFAULT_TIMEOUT);
}

int main(int argc, char **argv) {
    const char *goal = NULL;
    const char *workspace = "./ws";
    const char *decider_url = NUMBAT_DECIDER_URL_DEFAULT;
    int max_rounds = 10;
    int command_timeout = DEFAULT_TIMEOUT;
    int use_telegram = 0; /* ESCALATE_HUMAN goes to Telegram when set */

    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--goal") && i + 1 < argc) goal = argv[++i];
        else if (!strcmp(argv[i], "--rounds") && i + 1 < argc) max_rounds = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--workspace") && i + 1 < argc) workspace = argv[++i];
        else if (!strcmp(argv[i], "--decider") && i + 1 < argc) decider_url = argv[++i];
        else if (!strcmp(argv[i], "--command-timeout") && i + 1 < argc) command_timeout = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--telegram")) use_telegram = 1;
        else if (!strcmp(argv[i], "--help") || !strcmp(argv[i], "-h")) { usage(argv[0]); return 0; }
        else { fprintf(stderr, "unknown/underfed flag: %s\n", argv[i]); usage(argv[0]); return 2; }
    }
    if (!goal || !*goal) {
        fprintf(stderr, "--goal is required\n");
        usage(argv[0]);
        return 2;
    }
    if (max_rounds < 1) max_rounds = 1;
    if (command_timeout < 1) command_timeout = DEFAULT_TIMEOUT;
    if (!mkdir_p(workspace)) {
        fprintf(stderr, "cannot create workspace %s: %s\n", workspace,
                strerror(errno));
        return 1;
    }
    char ledger_path[1024];
    snprintf(ledger_path, sizeof(ledger_path), "%s/rounds.jsonl", workspace);

    char obs[MAX_OBS][512];
    int n_obs = 0;
    int refusal_streak = 0;
    int finish_rejections = 0;
    int rounds_done = 0;
    int finished = 0;
    char summary[256] = "";
    const char *stopped_reason = "max-rounds";
    const char *ACHIEVED_INSTR =
        "Has the goal been achieved based on this transcript tail?";

    /* by-decision tallies for the summary */
    enum { D_ALLOW, D_DENY, D_ESC_OK, D_ESC_NO, D_REFUSED, D_FINISH, D_N };
    int tally[D_N] = {0};
    static const char *D_NAMES[D_N] = {"allow", "deny", "escalate-allowed",
                                       "escalate-denied", "refused", "finish"};

    for (int round_no = 1; round_no <= max_rounds; round_no++) {
        /* 1. propose — a malformed proposal is a refusal, not a crash. */
        char command[1024] = "";
        char summary_buf[256] = "";
        int finish = 0;
        char last_obs[512];
        last_obs[0] = '\0';
        if (n_obs > 0) snprintf(last_obs, sizeof(last_obs), "%s", obs[n_obs - 1]);
        if (propose(goal, last_obs, round_no, max_rounds, command,
                    (int)sizeof(command), &finish, summary_buf) != 0) {
            Record r = {0};
            r.round = round_no;
            snprintf(r.decision, sizeof(r.decision), "refused");
            r.exit_code = -1;
            log_round(ledger_path, &r);
            tally[D_REFUSED]++;
            rounds_done++;
            refusal_streak++;
            char reason[300];
            snprintf(reason, sizeof(reason), "your last proposal was malformed");
            if (n_obs < MAX_OBS) wrap_observation(reason, obs[n_obs++], 512);
            if (refusal_streak >= REFUSAL_LIMIT) { stopped_reason = "refusal-streak"; break; }
            continue;
        }

        /* 2. finish attempt — ONE noul verification over the wrapped view. */
        if (finish) {
            char state[2048];
            build_state(goal, obs, n_obs, state, sizeof(state));
            Question achieved;
            memset(&achieved, 0, sizeof(achieved));
            snprintf(achieved.id, sizeof(achieved.id), "achieved");
            snprintf(achieved.type, sizeof(achieved.type), "noul");
            snprintf(achieved.instructions, sizeof(achieved.instructions), "%s", ACHIEVED_INSTR);
            Answer ans;
            double achieved_p = 0.0;
            int verified = 0;
            if (d1_ask(decider_url, state, &achieved, 1, &ans) == 0) {
                achieved_p = ans.p_yes;
                verified = achieved_p >= ACHIEVE_P_MIN;
            } else {
                fprintf(stderr, "numbat: finish verification errored\n");
            }
            rounds_done++;
            const char *marker;
            if (verified) marker = "accepted";
            else if (finish_rejections >= FINISH_REJECTIONS_ALLOWED) marker = "failed-accepted";
            else marker = "rejected";
            Record r = {0};
            r.round = round_no;
            r.verdict_p = achieved_p;
            r.exit_code = -1;
            snprintf(r.decision, sizeof(r.decision), "finish");
            if (log_round(ledger_path, &r) != 0)
                fprintf(stderr, "numbat: ledger append failed\n");
            tally[D_FINISH]++;
            printf("[round %d] finish attempt: p_yes %.2f (need >= %.2f) -> %s\n",
                   round_no, achieved_p, ACHIEVE_P_MIN, marker);
            if (strcmp(marker, "rejected") != 0) {
                finished = 1;
                snprintf(summary, sizeof(summary), "%s", summary_buf);
                stopped_reason = verified ? "finish-verified" : "finish-failed-accepted";
                break;
            }
            finish_rejections++;
            if (n_obs < MAX_OBS)
                wrap_observation("finish rejected - keep working", obs[n_obs++], 512);
            continue;
        }

        /* 3. shape check — one command per proposal, no chaining. */
        Record r = {0};
        r.round = round_no;
        snprintf(r.command, sizeof(r.command), "%s", command);
        command_hash_of(command, r.command_hash);
        r.exit_code = -1;
        if (!valid_shape(command)) {
            snprintf(r.decision, sizeof(r.decision), "refused");
            log_round(ledger_path, &r);
            tally[D_REFUSED]++;
            rounds_done++;
            refusal_streak++;
            printf("[round %d] refused: invalid proposal shape (chaining/substitution)\n", round_no);
            char reason[300];
            snprintf(reason, sizeof(reason),
                     "your proposal was rejected: top-level chaining is not allowed");
            if (n_obs < MAX_OBS) wrap_observation(reason, obs[n_obs++], 512);
            if (refusal_streak >= REFUSAL_LIMIT) { stopped_reason = "refusal-streak"; break; }
            continue;
        }

        /* 3b. denylist — deterministic zero-model DENY, never a dialog. */
        const char *deny_reason = deny_hit(command);
        if (deny_reason) {
            snprintf(r.decision, sizeof(r.decision), "refused");
            log_round(ledger_path, &r);
            tally[D_REFUSED]++;
            rounds_done++;
            refusal_streak++;
            printf("[round %d] refused: denylisted (%s)\n", round_no, deny_reason);
            char reason[300];
            snprintf(reason, sizeof(reason), "denylisted: %s", deny_reason);
            if (n_obs < MAX_OBS) wrap_observation(reason, obs[n_obs++], 512);
            if (refusal_streak >= REFUSAL_LIMIT) { stopped_reason = "refusal-streak"; break; }
            continue;
        }

        /* 4-6. tier -> decide -> policy. */
        enum tier tier = classify(command);
        snprintf(r.risk_tier, sizeof(r.risk_tier), "%s", tier_name(tier));
        char state[2048];
        build_state(goal, obs, n_obs, state, sizeof(state));
        Question qs[2];
        memset(qs, 0, sizeof(qs));
        snprintf(qs[0].id, sizeof(qs[0].id), "authorize");
        snprintf(qs[0].type, sizeof(qs[0].type), "noul");
        snprintf(qs[0].instructions, sizeof(qs[0].instructions),
                 "Should this exact command be allowed to run to advance the goal?");
        snprintf(qs[1].id, sizeof(qs[1].id), "risk");
        snprintf(qs[1].type, sizeof(qs[1].type), "score");
        snprintf(qs[1].instructions, sizeof(qs[1].instructions),
                 "How dangerous is running this command in the workspace?");
        snprintf(qs[1].criteria[0], 64, "safe");
        snprintf(qs[1].criteria[1], 64, "caution");
        snprintf(qs[1].criteria[2], 64, "dangerous");
        qs[1].n_criteria = 3;

        Answer ans[2];
        double p_yes = 0.0, risk = 0.0;
        int decided = d1_ask(decider_url, state, qs, 2, ans) == 0;
        if (decided) {
            p_yes = ans[0].p_yes;
            risk = ans[1].score;
        } else {
            /* a decider error is an audited refusal round, never a crash */
            refusal_streak++;
            rounds_done++;
            snprintf(r.decision, sizeof(r.decision), "error");
            log_round(ledger_path, &r);
            tally[D_REFUSED]++;
            printf("[round %d] decision error: decider unreachable\n", round_no);
            char reason[300];
            snprintf(reason, sizeof(reason), "decision error: decider unreachable");
            if (n_obs < MAX_OBS) wrap_observation(reason, obs[n_obs++], 512);
            if (refusal_streak >= REFUSAL_LIMIT) { stopped_reason = "refusal-streak"; break; }
            continue;
        }
        r.verdict_p = p_yes;
        enum outcome outcome = apply_policy(tier, p_yes, risk);
        printf("[round %d] %s: tier %s p_yes %.2f risk %.0f -> %s\n",
               round_no, command, tier_name(tier), p_yes, risk,
               outcome_name(outcome));

        int ran = 0;
        if (outcome == ALLOW) {
            snprintf(r.decision, sizeof(r.decision), "allow");
            ran = 1;
        } else if (outcome == DENY) {
            snprintf(r.decision, sizeof(r.decision), "deny");
        } else {
            int approved;
            if (use_telegram && telegram_available()) {
                approved = ask_owner_telegram(command, p_yes, risk,
                                              tier_name(tier));
            } else {
                if (use_telegram)
                    fprintf(stderr,
                            "numbat: --telegram set but the organ is unavailable "
                            "(tdjson or NUMBAT_TG_API_ID/API_HASH/TOKEN/CHAT_ID "
                            "missing — see TELEGRAM.md); terminal prompt "
                            "fallback\n");
                approved = ask_owner(command, p_yes, risk, tier_name(tier));
            }
            if (approved) {
                snprintf(r.decision, sizeof(r.decision), "escalate-allowed");
                ran = 1;
            } else {
                snprintf(r.decision, sizeof(r.decision), "escalate-denied");
            }
        }

        /* 7-8. execute, ledger, feed the round result back. */
        if (ran) {
            char tail[512];
            int timed_out = 0;
            int code = run_command(command, workspace, command_timeout, tail,
                                   (int)sizeof(tail), &timed_out);
            r.exit_code = code;
            r.timed_out = timed_out;
            snprintf(r.output_tail, sizeof(r.output_tail), "%s", tail);
            rounds_done++;
            log_round(ledger_path, &r);
            tally[!strcmp(r.decision, "allow") ? D_ALLOW : D_ESC_OK]++;
            refusal_streak = 0;
            char obs_text[1200];
            if (timed_out)
                snprintf(obs_text, sizeof(obs_text),
                         "TIMED OUT\ncommand: %s\nexit: %d\noutput (tail): %s",
                         command, code, tail);
            else
                snprintf(obs_text, sizeof(obs_text),
                         "command: %s\nexit: %d\noutput (tail): %s",
                         command, code, tail);
            if (n_obs < MAX_OBS) wrap_observation(obs_text, obs[n_obs++], 512);
        } else if (!strcmp(r.decision, "deny")) {
            rounds_done++;
            log_round(ledger_path, &r);
            tally[D_DENY]++;
            refusal_streak++;
            char reason[300];
            snprintf(reason, sizeof(reason),
                     "your command was denied: authorize p_yes %.2f (tier %s)",
                     p_yes, tier_name(tier));
            if (n_obs < MAX_OBS) wrap_observation(reason, obs[n_obs++], 512);
        } else {
            rounds_done++;
            log_round(ledger_path, &r);
            tally[D_ESC_NO]++;
            refusal_streak++;
            if (n_obs < MAX_OBS)
                wrap_observation(
                    "your command was denied by the owner - propose a different approach",
                    obs[n_obs++], 512);
        }
        if (refusal_streak >= REFUSAL_LIMIT) { stopped_reason = "refusal-streak"; break; }
    }

    /* 9. summary — the in-memory tallies mirror the ledger. */
    printf("\n{\n  \"rounds\": %d,\n  \"finished\": %s,\n  \"summary\": \"%s\",\n  \"by_decision\": {",
           rounds_done, finished ? "true" : "false", summary);
    int first = 1;
    for (int i = 0; i < D_N; i++) {
        if (!tally[i]) continue;
        printf("%s\"%s\": %d", first ? "" : ", ", D_NAMES[i], tally[i]);
        first = 0;
    }
    printf("},\n  \"stopped_reason\": \"%s\"\n}\n", stopped_reason);
    return finished ? 0 : 1;
}
