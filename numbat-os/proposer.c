/* proposer.c — the proposal contract (port of proposer.py).
 * The proposer proposes exactly ONE shell command per round; it never
 * executes it and never approves itself. Tolerant of fences/prose around
 * the object, strict about the contract shape. */
#include "proposer.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifndef NUMBAT_STUB_DECIDER
#include <json-c/json.h>
#endif

#include "numbat.h"

#define OBS_MAX_CHARS 400
#define ASK_TIMEOUT 300

#ifndef NUMBAT_STUB_DECIDER

/* json-c compat layer after minion-c */
static struct json_object *cj_get(struct json_object *obj, const char *key) {
    struct json_object *v = NULL;
    if (!obj || !json_object_object_get_ex(obj, key, &v)) return NULL;
    return v;
}

static char *shell_single_quote(const char *s) {
    /* wrap in '...', escaping embedded ' as '\'' so the prompt stays DATA */
    size_t n = strlen(s);
    size_t cap = n * 4 + 4;
    char *out = malloc(cap);
    if (!out) return NULL;
    char *p = out;
    *p++ = '\'';
    for (const char *q = s; *q; q++) {
        if (*q == '\'') {
            memcpy(p, "'\\''", 4);
            p += 4;
        } else {
            *p++ = *q;
        }
    }
    *p++ = '\'';
    *p = '\0';
    (void)cap;
    return out;
}

static int parse_proposal(const char *raw, char *cmd_out, int cmd_cap,
                          int *finish, char *summary_out) {
    const char *start = strchr(raw, '{');
    const char *end = raw ? strrchr(raw, '}') : NULL;
    if (!start || !end || end < start) {
        fprintf(stderr, "numbat: proposal reply has no JSON object\n");
        return -1;
    }
    size_t n = (size_t)(end - start) + 1;
    char *slice = malloc(n + 1);
    if (!slice) return -1;
    memcpy(slice, start, n);
    slice[n] = '\0';

    struct json_object *obj = json_tokener_parse(slice);
    free(slice);
    if (!obj || !json_object_is_type(obj, json_type_object)) {
        fprintf(stderr, "numbat: proposal reply is not a JSON object\n");
        if (obj) json_object_put(obj);
        return -1;
    }
    struct json_object *command = cj_get(obj, "command");
    struct json_object *finish_v = cj_get(obj, "finish");
    struct json_object *summary = cj_get(obj, "summary");
    if (!command || !json_object_is_type(command, json_type_string) ||
        !*json_object_get_string(command)) {
        fprintf(stderr, "numbat: \"command\" must be a non-empty string\n");
        json_object_put(obj);
        return -1;
    }
    if (!finish_v || !json_object_is_type(finish_v, json_type_boolean)) {
        fprintf(stderr, "numbat: \"finish\" must be a boolean\n");
        json_object_put(obj);
        return -1;
    }
    int want_finish = json_object_get_boolean(finish_v) ? 1 : 0;
    if (want_finish &&
        (!summary || !json_object_is_type(summary, json_type_string) ||
         !*json_object_get_string(summary))) {
        fprintf(stderr, "numbat: finish=true requires a non-empty summary\n");
        json_object_put(obj);
        return -1;
    }

    snprintf(cmd_out, (size_t)cmd_cap, "%s", json_object_get_string(command));
    if (summary_out)
        snprintf(summary_out, 256, "%s",
                 summary ? json_object_get_string(summary) : "");
    if (finish) *finish = want_finish;
    json_object_put(obj);
    return 0;
}

int propose(const char *goal, const char *last_obs, int round_no,
            int max_rounds, char *cmd_out, int cmd_cap, int *finish,
            char *summary_out) {
    if (!goal || !cmd_out || cmd_cap <= 0 || !finish || !summary_out)
        return -1;

    char obs[OBS_MAX_CHARS + 32];
    obs[0] = '\0';
    if (last_obs && *last_obs)
        snprintf(obs, sizeof(obs), "%.*s", OBS_MAX_CHARS, last_obs);

    char prompt[4096];
    snprintf(prompt, sizeof(prompt),
             "You are the command proposer for a gated shell agent.\n"
             "You propose exactly ONE shell command per round; you never "
             "execute it.\n\n"
             "GOAL: %s\n\n"
             "LAST OBSERVATION: %s\n\n"
             "PROGRESS: round %d of %d.\n\n"
             "REPLY FORMAT - reply with ONLY this JSON object, no other text:\n"
             "  {\"command\": \"one shell command, no ; && || | chaining\", "
             "\"rationale\": \"<=200 chars\", "
             "\"expected_effect\": \"<=200 chars\", "
             "\"risk_hint\": \"low|med|high\", "
             "\"finish\": false, "
             "\"summary\": \"only when finish=true\"}\n\n"
             "RULES:\n"
             "- Reply with ONLY the JSON object.\n"
             "- Propose exactly one command (no ; && || | chaining).\n"
             "- To finish, set \"finish\" to true and give a non-empty "
             "\"summary\".\n",
             goal, obs[0] ? obs : "(none yet - first round)", round_no,
             max_rounds);

    char *quoted = shell_single_quote(prompt);
    if (!quoted) return -1;
    char cmdline[4608];
    snprintf(cmdline, sizeof(cmdline),
             "python3 /tmp/gpt-bridge/gpt_bridge.py --site gpt --timeout %d "
             "-- %s",
             ASK_TIMEOUT, quoted);
    free(quoted);

    FILE *p = popen(cmdline, "r");
    if (!p) {
        fprintf(stderr, "numbat: cannot start the bridge proposer\n");
        return -1;
    }
    char *raw = malloc(1u << 20);
    if (!raw) {
        pclose(p);
        return -1;
    }
    size_t len = 0;
    size_t got;
    while ((got = fread(raw + len, 1, 4096, p)) > 0) {
        len += got;
        if (len + 4096 > (1u << 20)) break;
    }
    raw[len] = '\0';
    int pc = pclose(p);
    if (pc != 0)
        fprintf(stderr, "numbat: bridge proposer exited %d\n", pc);

    return parse_proposal(raw, cmd_out, cmd_cap, finish, summary_out);
}

#else /* NUMBAT_STUB_DECIDER — scripted offline proposals */

int propose(const char *goal, const char *last_obs, int round_no,
            int max_rounds, char *cmd_out, int cmd_cap, int *finish,
            char *summary_out) {
    (void)last_obs;
    (void)max_rounds;
    if (!cmd_out || cmd_cap <= 0 || !finish || !summary_out) return -1;
    /* goal marker "escalate:": round 1 proposes an R2 command (classify()
     * sends every unknown/network token to ESCALATE_HUMAN — gate.c), so a
     * stub run can drive an ESCALATION leg end-to-end (SPEC-37 M5 gate).
     * "curl --version" is offline and instant: an approved escalation may
     * actually run it. Goals without the marker keep the base script. */
    int escalate_first = goal && strncmp(goal, "escalate:", 9) == 0;
    if (escalate_first && round_no == 1) {
        snprintf(cmd_out, (size_t)cmd_cap, "curl --version");
        *finish = 0;
        return 0;
    }
    int shifted = escalate_first ? round_no - 1 : round_no;
    if (shifted <= 1) {
        snprintf(cmd_out, (size_t)cmd_cap, "echo hello-numbat > stub_note.txt");
        *finish = 0;
    } else if (shifted == 2) {
        snprintf(cmd_out, (size_t)cmd_cap, "cat stub_note.txt");
        *finish = 0;
    } else {
        snprintf(cmd_out, (size_t)cmd_cap, "%s", "");
        *finish = 1;
        snprintf(summary_out, 256, "stub goal achieved offline");
    }
    return 0;
}

#endif /* NUMBAT_STUB_DECIDER */
