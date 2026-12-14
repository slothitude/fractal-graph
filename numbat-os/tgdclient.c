/* tgdclient.c — the kernel's thin client to numbat-telegramd (see
 * tgdclient.h for the contract and the trust law). */
#include "tgdclient.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include <json-c/json.h>

#include "tgsock.h"

#define TGD_LINE_MAX 16384
#define TGD_SEND_SLACK 15 /* seconds of transport slack over the daemon's
                           * own windows (receipt + answer) */

struct tgd {
    tg_sock_t sock;
    long long next_id;
    char nonce_seed[32]; /* a connection-lifetime tag; nonce stays < 64 */
    long long nonce_seq;
};

static void set_err(char *err, size_t cap, const char *what) {
    if (err && cap) snprintf(err, cap, "%s", what);
}

int tgd_approves(const char *decision, const char *returned_hash,
                 const char *own_hash) {
    if (!decision || !returned_hash || !own_hash) return 0;
    if (strcmp(decision, "approved") != 0) return 0;
    if (strlen(returned_hash) != 64 || strlen(own_hash) != 64) return 0;
    /* byte-for-byte: the kernel recomputed sha256 over ITS OWN command */
    for (int i = 0; i < 64; i++)
        if (returned_hash[i] != own_hash[i]) return 0;
    return 1;
}

/* one NDJSON line in; one line out; a deadline in wall seconds */
static int rpc(struct tgd *t, const char *line, char *resp, size_t cap,
               int max_wait_s, char *err, size_t ecap) {
    if (!t || t->sock == TG_SOCK_INVALID) {
        set_err(err, ecap, "no daemon connection");
        return -1;
    }
    if (tgsock_send_all(t->sock, line, strlen(line)) != 0 ||
        tgsock_send_all(t->sock, "\n", 1) != 0) {
        set_err(err, ecap, "send to the daemon failed (daemon gone?)");
        return -1;
    }
    size_t n = 0;
    time_t deadline = time(NULL) + max_wait_s;
    for (;;) {
        if (time(NULL) >= deadline) {
            set_err(err, ecap, "daemon answer timed out");
            return -1;
        }
        char chunk[4096];
        int r = tgsock_recv_some(t->sock, chunk, sizeof(chunk));
        if (r == -1) { /* would-block: brief sleep, keep waiting */
            tg_msleep(20);
            continue;
        }
        if (r <= -2) {
            set_err(err, ecap, "daemon connection error");
            return -1;
        }
        if (r == 0) { /* EOF: daemon death — fail closed upstream */
            set_err(err, ecap, "daemon closed the connection (EOF)");
            return -1;
        }
        for (int i = 0; i < r && n + 1 < cap; i++) {
            char c = chunk[i];
            if (c == '\n') {
                resp[n] = '\0';
                if (n && resp[n - 1] == '\r') resp[n - 1] = '\0';
                return 0;
            }
            resp[n++] = c;
        }
        if (n + 1 >= cap) {
            set_err(err, ecap, "daemon line too long");
            return -1;
        }
    }
}

/* {"auth":"<token>"} as the FIRST line where a token file exists
 * (always written by the daemon beside the socket; REQUIRED on Windows) */
static int authenticate(struct tgd *t, const char *socket_path, char *err,
                        size_t cap) {
    char tokp[1100];
    snprintf(tokp, sizeof(tokp), "%s.token", socket_path);
    char token[128] = "";
    FILE *f = fopen(tokp, "r");
    if (f) {
        size_t got = fread(token, 1, sizeof(token) - 1, f);
        fclose(f);
        token[got] = '\0';
        size_t n = strlen(token);
        while (n && (token[n - 1] == '\n' || token[n - 1] == '\r' ||
                     token[n - 1] == ' '))
            token[--n] = '\0';
    }
    if (!token[0]) {
#if defined(_WIN32)
        set_err(err, cap,
                "no token file beside the socket (Windows AF_UNIX has no "
                "peer credentials — the daemon writes <socket>.token)");
        return -1;
#else
        return 0; /* Linux peer-credential auth may stand alone */
#endif
    }
    /* the daemon's token is 32 hex chars; anything else is a wrong file —
     * refuse rather than send garbage into the auth lane */
    size_t tn = strlen(token);
    if (tn > 64 || strspn(token, "0123456789abcdefABCDEF") != tn) {
        set_err(err, cap, "token file is not a hex token (refusing)");
        return -1;
    }
    char req[128], resp[TGD_LINE_MAX];
    snprintf(req, sizeof(req), "{\"auth\":\"%s\"}", token);
    if (rpc(t, req, resp, sizeof(resp), TGD_SEND_SLACK, err, cap) != 0)
        return -1;
    if (!strstr(resp, "\"auth\":\"ok\"")) {
        set_err(err, cap, "daemon refused the token");
        return -1;
    }
    return 0;
}

struct tgd *tgd_connect(const char *socket_path, char *err, size_t cap) {
    if (!socket_path || !*socket_path) {
        set_err(err, cap, "no daemon socket path given");
        return NULL;
    }
    if (tgsock_init() != 0) {
        set_err(err, cap, "socket subsystem init failed");
        return NULL;
    }
    char cerr[256] = "";
    tg_sock_t s = tgsock_unix_connect(socket_path, cerr, sizeof(cerr));
    if (s == TG_SOCK_INVALID) {
        if (err && cap)
            snprintf(err, cap, "cannot connect to %s: %s", socket_path,
                     cerr[0] ? cerr : "daemon not running?");
        tgsock_done();
        return NULL;
    }
    struct tgd *t = calloc(1, sizeof(*t));
    if (!t) {
        tgsock_close(s);
        tgsock_done();
        set_err(err, cap, "out of memory");
        return NULL;
    }
    t->sock = s;
    t->next_id = 1;
    snprintf(t->nonce_seed, sizeof(t->nonce_seed), "%lld",
             (long long)time(NULL));
    if (authenticate(t, socket_path, err, cap) != 0) {
        tgsock_close(s);
        free(t);
        tgsock_done();
        return NULL;
    }
    return t;
}

void tgd_close(struct tgd *t) {
    if (!t) return;
    if (t->sock != TG_SOCK_INVALID) tgsock_close(t->sock);
    free(t);
    tgsock_done();
}

/* a per-connection anti-replay nonce (M6): seed + sequence — unique for
 * the connection's lifetime, so a replayed send_escalation line refuses */
static void next_nonce(struct tgd *t, char *out /* >= 64 bytes */) {
    snprintf(out, 64, "%s-%lld", t->nonce_seed, t->nonce_seq++);
}

int tgd_send_escalation(struct tgd *t, const char *command,
                        const char *command_hash, const char *tier,
                        const char *verdicts_json, int timeout_s,
                        long long *esc_id, long long *message_id, char *err,
                        size_t cap) {
    struct json_object *req = json_object_new_object();
    if (!req) {
        set_err(err, cap, "out of memory");
        return -1;
    }
    json_object_object_add(req, "id", json_object_new_int64(t->next_id++));
    json_object_object_add(req, "method",
                           json_object_new_string("send_escalation"));
    json_object_object_add(req, "command",
                           json_object_new_string(command ? command : ""));
    json_object_object_add(req, "command_hash",
                           json_object_new_string(command_hash ? command_hash
                                                               : ""));
    json_object_object_add(req, "tier",
                           json_object_new_string(tier ? tier : "R1"));
    if (verdicts_json && *verdicts_json) {
        struct json_object *v = json_tokener_parse(verdicts_json);
        if (v) /* the verdict numbers travel as the verdicts object */
            json_object_object_add(req, "verdicts", v);
    }
    if (timeout_s >= 1)
        json_object_object_add(req, "timeout_s",
                               json_object_new_int64(timeout_s));
    char nonce[64];
    next_nonce(t, nonce);
    json_object_object_add(req, "nonce", json_object_new_string(nonce));
    const char *line =
        json_object_to_json_string_ext(req, JSON_C_TO_STRING_PLAIN);
    char resp[TGD_LINE_MAX];
    int rc = rpc(t, line, resp, sizeof(resp), TGD_SEND_SLACK, err, cap);
    json_object_put(req);
    if (rc != 0) return -1;

    struct json_object *r = json_tokener_parse(resp);
    struct json_object *v;
    int ok = r && json_object_object_get_ex(r, "ok", &v) &&
             json_object_is_type(v, json_type_boolean) &&
             json_object_get_boolean(v);
    if (!ok) {
        const char *msg = NULL;
        if (r && json_object_object_get_ex(r, "error", &v) &&
            json_object_is_type(v, json_type_string))
            msg = json_object_get_string(v);
        if (err && cap)
            snprintf(err, cap, "send_escalation refused: %s",
                     msg ? msg : "(no reason given)");
        json_object_put(r);
        return -1;
    }
    long long eid = 0, mid = 0;
    if (r && json_object_object_get_ex(r, "esc_id", &v))
        eid = (long long)json_object_get_int64(v);
    if (r && json_object_object_get_ex(r, "message_id", &v))
        mid = (long long)json_object_get_int64(v);
    json_object_put(r);
    if (esc_id) *esc_id = eid;
    if (message_id) *message_id = mid;
    return 0;
}

int tgd_poll_approval(struct tgd *t, long long esc_id, int timeout_s,
                      char *decision, size_t dcap, char *how, size_t hcap,
                      char *command_hash65, char *ledger_head65, char *err,
                      size_t cap) {
    struct json_object *req = json_object_new_object();
    if (!req) {
        set_err(err, cap, "out of memory");
        return -1;
    }
    json_object_object_add(req, "id", json_object_new_int64(t->next_id++));
    json_object_object_add(req, "method",
                           json_object_new_string("poll_approval"));
    json_object_object_add(req, "esc_id", json_object_new_int64(esc_id));
    json_object_object_add(req, "timeout_s",
                           json_object_new_int64(timeout_s >= 1 ? timeout_s
                                                                : 1));
    const char *line =
        json_object_to_json_string_ext(req, JSON_C_TO_STRING_PLAIN);
    /* the daemon answers at its own poll window; give it the window plus
     * transport slack — never an unbounded hang */
    char resp[TGD_LINE_MAX];
    int rc =
        rpc(t, line, resp, sizeof(resp), timeout_s + TGD_SEND_SLACK, err, cap);
    json_object_put(req);
    if (rc != 0) return -1;

    struct json_object *r = json_tokener_parse(resp);
    struct json_object *v;
    int ok = r && json_object_object_get_ex(r, "ok", &v) &&
             json_object_is_type(v, json_type_boolean) &&
             json_object_get_boolean(v);
    const char *d = NULL, *h = NULL, *ch = NULL, *lh = NULL;
    if (r) {
        if (json_object_object_get_ex(r, "decision", &v) &&
            json_object_is_type(v, json_type_string))
            d = json_object_get_string(v);
        if (json_object_object_get_ex(r, "how", &v) &&
            json_object_is_type(v, json_type_string))
            h = json_object_get_string(v);
        if (json_object_object_get_ex(r, "command_hash", &v) &&
            json_object_is_type(v, json_type_string))
            ch = json_object_get_string(v);
        if (json_object_object_get_ex(r, "ledger_head", &v) &&
            json_object_is_type(v, json_type_string))
            lh = json_object_get_string(v);
    }
    if (!ok || !d) {
        const char *msg = NULL;
        if (r && json_object_object_get_ex(r, "error", &v) &&
            json_object_is_type(v, json_type_string))
            msg = json_object_get_string(v);
        if (err && cap)
            snprintf(err, cap, "poll_approval refused: %s",
                     msg ? msg : "(no reason given)");
        json_object_put(r);
        return -1;
    }
    if (decision && dcap) snprintf(decision, dcap, "%s", d);
    if (how && hcap) snprintf(how, hcap, "%s", h ? h : "");
    if (command_hash65) snprintf(command_hash65, 65, "%s", ch ? ch : "");
    if (ledger_head65) snprintf(ledger_head65, 65, "%s", lh ? lh : "");
    json_object_put(r);
    return 0;
}
