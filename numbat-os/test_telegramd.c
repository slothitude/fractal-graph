/* test_telegramd.c — the OFFLINE gate suite for numbat-telegramd (SPEC-37
 * M0-M6 daemon side). No tdjson, no network, no credentials: the
 * fake_tdjson double fills the same tg_ops table the real dlopen filler
 * fills, every client conversation runs over a real local socket in a
 * temp state dir, and the clock is injectable so expiry and the rate
 * window are deterministic.
 *
 *   M0 — daemon skeleton + the test seam: the fake drives a full scripted
 *        auth to authorizationStateReady; a stubbed loader proves exit 2
 *        with the shopping list; missing credentials prove exit 3; the
 *        real binary proves exit 2 end-to-end (POSIX spawn).
 *   M1 — socket API + framing + the binding law: token required on
 *        Windows/--tcp (+ --require-token everywhere), bad token refused,
 *        unknown method refused, bind -> restart -> replay keeps the chat
 *        bound, unbind respected, duplicate bind idempotent, unbound-chat
 *        refusal, tampered ledger refuses to serve (exit 4).
 *   M2 — escalation flow, R0/R1 taps: approve, deny, silence-expiry,
 *        wrong-tapper, wrong-chat, expired, double-tap, edited,
 *        forwarded, second poller refused — plus hash-mismatch and R3
 *        refusals at the door.
 *   M3 — R2 typed-confirm: correct hash8 approves; wrong/stale/
 *        foreign-chat phrase rejects; a TAP on an R2 escalation NEVER
 *        approves (deny-only button).
 *   M4 — ledger legs + reply leg + restart law: the §3.4 leg set per
 *        round trip (esc-open, esc-response, esc-resolved on poll
 *        hand-off, notify-sent with its own receipt), the command-text
 *        law (command lives only in the escalation message), kill/
 *        restart between esc-open and the tap (the late tap resolves,
 *        NO second escalation message — test-named), one-byte ledger
 *        mutation detected at replay (exit 4).
 *   M6 — digest + receive_proposal + rate limits + nonces: free text
 *        queues a proposal (hash-only ledger) and NEVER executes,
 *        unbound-chat text refused AND ledgered, send_digest (text hashed,
 *        never ledgered, no secrets on the wire), per-chat anti-flood
 *        (refusals ledgered; taps over budget = rejected-rate-limited),
 *        replayed send_escalation nonces refused + ledgered.
 *
 * selftest.sh builds it:
 *   gcc -O2 -Wall -DNUMBAT_TELEGRAMD_TEST -o test_telegramd
 *       tg_ops_dl.c tgsock.c tgproto.c fake_tdjson.c tgdaemon.c
 *       test_telegramd.c sha256.c ledger.c -ljson-c [-ldl|-lws2_32]
 * (tg_ops_dl.c links in so tg_ops_fill_dlopen resolves; every test daemon
 * sets ops_override, so the real loader is never exercised except by the
 * deliberate NUMBAT_TDJSON probe.)
 *
 * The whole body compiles only under -DNUMBAT_TELEGRAMD_TEST so no other
 * build grows a second main.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <json-c/json.h>

#include "fake_tdjson.h"
#include "ledger.h"
#include "sha256.h"
#include "tgdaemon.h"
#include "tgproto.h"
#include "tgsock.h"

#ifdef NUMBAT_TELEGRAMD_TEST

#if defined(_WIN32)
#include <direct.h>
#include <io.h>
#include <process.h>
/* string-literal _putenv tricks cannot take a variable value — real fns */
static void tg_test_setenv(const char *n, const char *v) { _putenv_s(n, v); }
static void tg_test_unsetenv(const char *n) { _putenv_s(n, ""); }
#define TG_TEST_GETCWD _getcwd
#define TG_TEST_SETENV(n, v) tg_test_setenv(n, v)
#define TG_TEST_UNSETENV(n) tg_test_unsetenv(n)
#define TG_TEST_GETPID() _getpid()
#define TG_DIR_SEP "\\"
#else
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>
#define TG_TEST_GETCWD getcwd
#define TG_TEST_SETENV(n, v) setenv(n, v, 1)
#define TG_TEST_UNSETENV(n) unsetenv(n)
#define TG_TEST_GETPID() getpid()
#define TG_DIR_SEP "/"
#endif

static int g_fail = 0;
static int g_pass = 0;

static void check(int ok, const char *what) {
    if (ok) {
        g_pass++;
        printf("PASS  %s\n", what);
    } else {
        g_fail++;
        printf("FAIL  %s\n", what);
    }
}

static int check_true(int ok, const char *what) {
    check(ok, what);
    return ok;
}

/* ------------------------------------------------------------ helpers */

/* the test clock: advances only when a test moves it */
static long long g_fake_now = 1700000000;
static long long fake_now_fn(void *ud) {
    (void)ud;
    return g_fake_now;
}

/* a fresh temp state dir under the cwd (tests never write outside it) */
static char g_base[512] = "";
static int g_dir_seq = 0;

static const char *tmp_root(void) {
    if (g_base[0]) return g_base;
    char cwd[400];
    if (!TG_TEST_GETCWD(cwd, sizeof(cwd))) snprintf(cwd, sizeof(cwd), ".");
    snprintf(g_base, sizeof(g_base), "%s%stgtd-test-%d", cwd, TG_DIR_SEP,
             TG_TEST_GETPID() & 0xffff);
    return g_base;
}

static void tmp_dir(char *out /* >= 512 bytes */) {
    snprintf(out, 512, "%s/case%d", tmp_root(), g_dir_seq++);
#if defined(_WIN32)
    _mkdir(out);
#else
    mkdir(out, 0700);
#endif
}

static void rmtree(const char *path) {
    char cmd[1200];
#if defined(_WIN32)
    snprintf(cmd, sizeof(cmd), "rmdir /s /q \"%s\" >NUL 2>&1", path);
#else
    snprintf(cmd, sizeof(cmd), "rm -rf \"%s\"", path);
#endif
    if (system(cmd) != 0) {
        /* a cleanup failure is not a test failure — the dir is in tmp */
    }
}

static void shard_init(struct tg_daemon_config *cfg, const char *dir,
                       const char *sock) {
    static struct tg_ops fake_ops;
    memset(cfg, 0, sizeof(*cfg));
    tg_ops_fill_fake(&fake_ops); /* fresh scripting state per daemon */
    cfg->state_dir = dir;
    cfg->socket_path = sock;
    cfg->api_id = "963852";
    cfg->api_hash = "testhash";
    cfg->bot_token = "111111:TEST-TOKEN";
    cfg->owner_chat = "100";
    cfg->esc_timeout_default = TG_ESC_TIMEOUT_DEFAULT;
    cfg->err = tmpfile(); /* captured; the happy paths assert nothing */
    cfg->ops_override = &fake_ops;
}

/* config whose loud output lands in a readable temp file */
static void shard_init_capture(struct tg_daemon_config *cfg, const char *dir,
                               const char *sock, FILE *err) {
    shard_init(cfg, dir, sock);
    if (cfg->err) fclose(cfg->err);
    cfg->err = err;
}

static char *read_file(const char *path) {
    FILE *f = fopen(path, "rb");
    if (!f) return NULL;
    fseek(f, 0, SEEK_END);
    long n = ftell(f);
    fseek(f, 0, SEEK_SET);
    if (n < 0 || n > (1 << 20)) {
        fclose(f);
        return NULL;
    }
    char *buf = malloc((size_t)n + 1);
    if (!buf) {
        fclose(f);
        return NULL;
    }
    size_t got = fread(buf, 1, (size_t)n, f);
    fclose(f);
    buf[got] = '\0';
    return buf;
}

/* ------------------------------------------------- client conversation */

struct test_client {
    tg_sock_t sock;
    char buf[16384];
    size_t len;
    int alive;
    int authed; /* the {"auth":...} line was already sent for this daemon */
};

static int cli_connect(struct test_client *c, const char *path) {
    char err[256] = "";
    memset(c, 0, sizeof(*c));
    c->sock = tgsock_unix_connect(path, err, sizeof(err));
    c->alive = c->sock != TG_SOCK_INVALID;
    if (c->alive) tgsock_set_nonblock(c->sock); /* never block the daemon */
    return c->alive;
}

static int cli_connect_tcp(struct test_client *c, const char *host, int port) {
    char err[256] = "";
    memset(c, 0, sizeof(*c));
    c->sock = tgsock_tcp_connect(host, port, err, sizeof(err));
    c->alive = c->sock != TG_SOCK_INVALID;
    if (c->alive) tgsock_set_nonblock(c->sock);
    return c->alive;
}

static void cli_close(struct test_client *c) {
    if (c->alive) tgsock_close(c->sock);
    c->alive = 0;
}

static void cli_send(struct test_client *c, const char *line) {
    if (!c->alive) return;
    tgsock_send_all(c->sock, line, strlen(line));
    tgsock_send_all(c->sock, "\n", 1);
}

/* Windows AF_UNIX has no peer credentials — the daemon forces token auth
 * there (SPEC-37 §3.1), so the harness speaks the same law the kernel's
 * tgdclient does: send {"auth":token} once per connection before the first
 * RPC. On Linux the extra auth line is legal and answers auth-ok; the
 * raw-gate tests preset c->authed to keep manual control. */
static int cli_read_line_raw(struct tg_daemon *d, struct test_client *c,
                             char *out, size_t cap, int max_ms);
static int cli_auth_if_needed(struct tg_daemon *d, struct test_client *c) {
    if (!d || !c->alive || c->authed) return 1;
    char line[160];
    snprintf(line, sizeof(line), "{\"auth\":\"%s\"}", tg_daemon_token(d));
    cli_send(c, line);
    c->authed = 1;
    char resp[512];
    return cli_read_line_raw(d, c, resp, sizeof(resp), 3000);
}

/* step the daemon and collect one response line; 1 when one arrived */
static int cli_read_line_raw(struct tg_daemon *d, struct test_client *c,
                             char *out, size_t cap, int max_ms) {
    int waited = 0;
    while (waited < max_ms) {
        tg_daemon_poll(d, 5);
        waited += 5;
        char chunk[4096];
        for (;;) {
            int n = c->alive ? tgsock_recv_some(c->sock, chunk, sizeof(chunk))
                             : -2;
            if (n > 0 && c->len + (size_t)n < sizeof(c->buf)) {
                memcpy(c->buf + c->len, chunk, (size_t)n);
                c->len += (size_t)n;
                c->buf[c->len] = '\0';
            } else
                break;
        }
        char *nl = strchr(c->buf, '\n');
        if (nl) {
            *nl = '\0';
            size_t n = strlen(c->buf);
            if (n && c->buf[n - 1] == '\r') c->buf[n - 1] = '\0';
            snprintf(out, cap, "%s", c->buf);
            size_t consumed = (size_t)(nl - c->buf) + 1;
            memmove(c->buf, nl + 1, c->len - consumed);
            c->len -= consumed;
            c->buf[c->len] = '\0';
            return 1;
        }
        if (!c->alive && c->len == 0) return 0;
    }
    return 0;
}

/* auth law first, then collect one response line */
static int cli_read_line(struct tg_daemon *d, struct test_client *c,
                         char *out, size_t cap, int max_ms) {
    cli_auth_if_needed(d, c);
    return cli_read_line_raw(d, c, out, cap, max_ms);
}

/* a full round trip: send + wait for the answer */
static int cli_rpc(struct tg_daemon *d, struct test_client *c,
                   const char *request, char *out, size_t cap) {
    cli_auth_if_needed(d, c);
    cli_send(c, request);
    return cli_read_line_raw(d, c, out, cap, 3000);
}

/* extract a "key":"value" string field from a flat response JSON */
static int jget_str(const char *json, const char *key, char *out, size_t cap) {
    char pat[64];
    snprintf(pat, sizeof(pat), "\"%s\":\"", key);
    const char *p = strstr(json, pat);
    if (!p) return 0;
    p += strlen(pat);
    size_t o = 0;
    while (*p && *p != '"' && o + 1 < cap) out[o++] = *p++;
    out[o] = '\0';
    return 1;
}

static int jget_num(const char *json, const char *key, long long *out) {
    char pat[64];
    snprintf(pat, sizeof(pat), "\"%s\":", key);
    const char *p = strstr(json, pat);
    if (!p) return 0;
    p += strlen(pat);
    *out = strtoll(p, NULL, 10);
    return 1;
}

static void sha_of(const char *cmd, char *out65) {
    sha256_hex((const unsigned char *)cmd, strlen(cmd), out65);
}

/* start a daemon in `dir` on `sock`; bind 100/200 only when asked */
static struct tg_daemon *std_start(struct tg_daemon_config *cfg,
                                   struct test_client *cli, const char *dir,
                                   const char *sock, int do_bind) {
    shard_init(cfg, dir, sock);
    struct tg_daemon *daemon = NULL;
    if (tg_daemon_start(cfg, &daemon) != 0) return NULL;
    tg_daemon_set_clock(daemon, fake_now_fn, NULL);
    if (do_bind && tg_daemon_console_bind(daemon, 100, 200, NULL, 0) != 0) {
        tg_daemon_free(daemon);
        return NULL;
    }
    if (cli && !cli_connect(cli, sock)) {
        tg_daemon_free(daemon);
        return NULL;
    }
    return daemon;
}

/* count records of a kind in the daemon ledger */
static int count_kind(const char *ledger, const char *kind) {
    char *txt = read_file(ledger);
    if (!txt) return 0;
    char pat[64];
    snprintf(pat, sizeof(pat), "\"kind\":\"%s\"", kind);
    int n = 0;
    for (char *p = txt; (p = strstr(p, pat)) != NULL; p += strlen(pat)) n++;
    free(txt);
    return n;
}

/* 1 when SOME record line of `kind` contains `needle` (payload/field law
 * checks: what must and must not appear in a ledgered record) */
static int kind_line_has(const char *ledger, const char *kind,
                         const char *needle) {
    char *txt = read_file(ledger);
    if (!txt) return 0;
    char kpat[64];
    snprintf(kpat, sizeof(kpat), "\"kind\":\"%s\"", kind);
    int found = 0;
    for (char *p = txt; !found && (p = strstr(p, kpat)) != NULL;
         p += strlen(kpat)) {
        char *line_end = strchr(p, '\n');
        size_t span = line_end ? (size_t)(line_end - p) : strlen(p);
        char *line = malloc(span + 1);
        if (!line) break;
        memcpy(line, p, span);
        line[span] = '\0';
        if (strstr(line, needle)) found = 1;
        free(line);
    }
    free(txt);
    return found;
}

/* the record_hash of the LAST line of `kind` (the head the daemon should
 * hand a poller) */
static int last_kind_hash(const char *ledger, const char *kind, char *hex65) {
    char *txt = read_file(ledger);
    if (!txt) return 0;
    char kpat[64];
    snprintf(kpat, sizeof(kpat), "\"kind\":\"%s\"", kind);
    hex65[0] = '\0';
    for (char *p = txt; (p = strstr(p, kpat)) != NULL; p += strlen(kpat)) {
        char *line_end = strchr(p, '\n');
        size_t span = line_end ? (size_t)(line_end - p) : strlen(p);
        char *line = malloc(span + 1);
        if (!line) break;
        memcpy(line, p, span);
        line[span] = '\0';
        const char *tag = strstr(line, "\"record_hash\":\"");
        if (tag) {
            tag += strlen("\"record_hash\":\"");
            for (int i = 0; i < 64 && tag[i]; i++) hex65[i] = tag[i];
            hex65[64] = '\0';
        }
        free(line);
    }
    free(txt);
    return hex65[0] != '\0';
}

/* find the how of the LAST esc-response for a given esc_id */
static int last_response_how(const char *ledger, long long esc_id, char *out,
                             size_t cap) {
    char *txt = read_file(ledger);
    if (!txt) return 0;
    out[0] = '\0';
    char idpat[64];
    snprintf(idpat, sizeof(idpat), "\"esc_id\":%lld,", esc_id);
    for (char *p = txt; (p = strstr(p, "\"kind\":\"esc-response\"")) != NULL;
         p += strlen("\"kind\":\"esc-response\"")) {
        char *line_end = strchr(p, '\n');
        size_t span = line_end ? (size_t)(line_end - p) : strlen(p);
        char *line = malloc(span + 1);
        if (!line) break;
        memcpy(line, p, span);
        line[span] = '\0';
        if (strstr(line, idpat)) {
            char *h = strstr(line, "\"how\":\"");
            if (h) {
                h += 7;
                size_t o = 0;
                while (*h && *h != '"' && o + 1 < cap) out[o++] = *h++;
                out[o] = '\0';
            }
        }
        free(line);
    }
    free(txt);
    return out[0] != '\0';
}

/* queue an esc-response line id check: esc_id is followed by other fields */
static void tap(struct tg_daemon *d, long long esc_id, long long msg_id,
                long long chat, long long user, const char *action) {
    char key[64];
    snprintf(key, sizeof(key), "esc:%lld:%s", esc_id, action);
    fake_td_queue_callback_query(msg_id, chat, user, key);
    tg_daemon_poll(d, 20);
}

/* open one escalation over the socket; fills esc_id + message_id */
static int esc_open(struct tg_daemon *d, struct test_client *cli,
                    const char *command, const char *tier, int timeout,
                    long long *esc_id, long long *msg_id, char *resp,
                    size_t cap) {
    char hash[65], cmd[2048];
    sha_of(command, hash);
    snprintf(cmd, sizeof(cmd),
             "{\"id\":42,\"method\":\"send_escalation\",\"command\":\"%s\","
             "\"command_hash\":\"%s\",\"tier\":\"%s\",\"verdicts\":\"{\\\"p\\"
             "\":0.62}\",\"timeout_s\":%d}",
             command, hash, tier, timeout);
    if (!cli_rpc(d, cli, cmd, resp, cap)) return 0;
    if (!strstr(resp, "\"ok\":true")) return 0;
    if (esc_id) jget_num(resp, "esc_id", esc_id);
    if (msg_id) jget_num(resp, "message_id", msg_id);
    return 1;
}

/* ============================================================ tests */

/* ---------- A. pure protocol functions ---------- */

static void test_builders(void) {
    char full[65];
    sha_of("cp a b", full);
    char *m = tg_build_escalation_message(7, 100, 0, "cp a b", "R1",
                                          "{\"risk\":1}", full, 1700000300,
                                          300);
    check(m != NULL, "proto: escalation message builds");
    if (!m) return;
    struct json_object *o = json_tokener_parse(m);
    check(o != NULL, "proto: escalation message valid JSON");
    if (o) {
        struct json_object *v, *tv;
        const char *t = NULL;
        if (json_object_object_get_ex(o, "@type", &tv) &&
            json_object_is_type(tv, json_type_string))
            t = json_object_get_string(tv);
        check(t && !strcmp(t, "sendMessage"), "proto: @type sendMessage");
        check(json_object_object_get_ex(o, "chat_id", &v) &&
                  json_object_get_int64(v) == 100,
              "proto: chat_id numeric");
        struct json_object *markup = NULL, *rows = NULL;
        json_object_object_get_ex(o, "reply_markup", &markup);
        if (markup) json_object_object_get_ex(markup, "rows", &rows);
        check(rows && json_object_array_length(rows) == 1,
              "proto: one keyboard row for R0/R1");
        struct json_object *btns =
            rows ? json_object_array_get_idx(rows, 0) : NULL;
        /* TDLib native: rows = vector<vector<button>> — rows[0] IS the
         * buttons array (the M7 live round-trip proved the old
         * keyboardButtonRow shape dead). */
        check(btns && json_object_is_type(btns, json_type_array) &&
                  json_object_array_length(btns) == 2,
              "proto: R0/R1 has APPROVE + DENY buttons");
        struct json_object *b0 =
            btns ? json_object_array_get_idx(btns, 0) : NULL;
        const char *data = NULL;
        if (b0) {
            struct json_object *dv = NULL, *bt = NULL;
            json_object_object_get_ex(b0, "type", &bt);
            if (bt) json_object_object_get_ex(bt, "data", &dv);
            data = json_object_get_string(dv);
        }
        char *want = tg_b64_encode("esc:7:approve");
        check(data && want && !strcmp(data, want),
              "proto: callback data is base64 of the lookup key only");
        free(want);
        struct json_object *content = NULL;
        const char *body = NULL;
        json_object_object_get_ex(o, "input_message_content", &content);
        if (content) {
            struct json_object *txtv;
            if (json_object_object_get_ex(content, "text", &txtv))
                body = json_object_get_string(txtv);
        }
        check(body && strstr(body, "cp a b") != NULL,
              "proto: body carries the command");
        check(body && strstr(body, full) != NULL,
              "proto: body carries the hash binding");
        check(body && strstr(body, "Silence = DENY") != NULL,
              "proto: body states Silence = DENY");
        json_object_put(o);
    }
    free(m);

    /* R2: the DENY-ONLY law */
    char *m2 = tg_build_escalation_message(8, 100, 1, "curl http://x", "R2",
                                           "{}", "abcd1234ff", 1700000300,
                                           300);
    check(m2 != NULL, "proto: R2 message builds");
    if (m2) {
        struct json_object *o = json_tokener_parse(m2);
        if (o) {
            struct json_object *markup = NULL, *rows = NULL;
            json_object_object_get_ex(o, "reply_markup", &markup);
            if (markup) json_object_object_get_ex(markup, "rows", &rows);
            struct json_object *btns =
                rows ? json_object_array_get_idx(rows, 0) : NULL;
            check(btns && json_object_is_type(btns, json_type_array) &&
                      json_object_array_length(btns) == 1,
                  "proto: R2 keyboard is DENY-ONLY (a tap can never approve)");
            struct json_object *b0 =
                btns ? json_object_array_get_idx(btns, 0) : NULL;
            if (b0) {
                struct json_object *dv = NULL, *bt = NULL;
                json_object_object_get_ex(b0, "type", &bt);
                if (bt) json_object_object_get_ex(bt, "data", &dv);
                char *want = tg_b64_encode("esc:8:deny");
                const char *got = json_object_get_string(dv);
                check(got && want && !strcmp(got, want),
                      "proto: R2's only button is DENY");
                free(want);
            }
            struct json_object *content = NULL;
            const char *body = NULL;
            json_object_object_get_ex(o, "input_message_content", &content);
            if (content) {
                struct json_object *txtv;
                if (json_object_object_get_ex(content, "text", &txtv))
                    body = json_object_get_string(txtv);
            }
            check(body && strstr(body, "approve abcd1234") != NULL,
                  "proto: R2 body carries the typed-phrase instruction");
            json_object_put(o);
        }
        free(m2);
    }

    char h[9];
    check(tg_parse_approve_phrase("approve deadbeef", h) &&
              !strcmp(h, "deadbeef"),
          "proto: approve phrase parses");
    check(tg_parse_approve_phrase("approve DEADBEEF", h) &&
              !strcmp(h, "deadbeef"),
          "proto: approve phrase is case-insensitive on the hex");
    check(tg_parse_approve_phrase("  approve  cafe1111 \n", h) &&
              !strcmp(h, "cafe1111"),
          "proto: approve phrase tolerates whitespace");
    check(!tg_parse_approve_phrase("approved deadbeef", h),
          "proto: 'approved ...' is not a confirm");
    check(!tg_parse_approve_phrase("approve", h),
          "proto: bare 'approve' is not a confirm");
    check(!tg_parse_approve_phrase("approve deadbee", h),
          "proto: 7 hex digits is not a confirm");
    check(!tg_parse_approve_phrase("approve deadbeef12", h),
          "proto: 10 hex digits is not a confirm");
    check(!tg_parse_approve_phrase("approve zzz12345", h),
          "proto: non-hex is not a confirm");
    check(!tg_parse_approve_phrase("I approve deadbeef", h),
          "proto: extra words before the phrase reject");
    check(!tg_parse_approve_phrase("approve deadbeef extra", h),
          "proto: extra words after the phrase reject");

    char dec[32];
    check(tg_b64_decode("ZXNjOjc6YXBwcm92ZQ==", dec, sizeof(dec)) == 0 &&
              !strcmp(dec, "esc:7:approve"),
          "proto: b64 decode round-trips");
    check(tg_b64_decode("!!!!", dec, sizeof(dec)) != 0,
          "proto: b64 decode rejects garbage");

    char *auth = tg_build_tdlib_params(963852, "hash", "/state/tdlib-daemon");
    check(auth && strstr(auth, "tdlib-daemon") != NULL,
          "proto: auth params put the session db under the state dir");
    free(auth);
}

static void test_request_parse(void) {
    struct tg_request r;
    check(tg_parse_request(
              "{\"id\":5,\"method\":\"send_escalation\",\"command\":\"cp a "
              "b\",\"command_hash\":\"aa\",\"tier\":\"R1\",\"timeout_s\":12}",
              &r) == 0,
          "proto: request parses (flat form)");
    check(!strcmp(r.method, "send_escalation") && r.id == 5 &&
              !strcmp(r.command, "cp a b") && !strcmp(r.tier, "R1") &&
              r.has_timeout && r.timeout_s == 12,
          "proto: request fields land");
    char idbuf[80];
    tg_id_json(&r, idbuf, sizeof(idbuf));
    check(!strcmp(idbuf, "5"), "proto: numeric id echoes verbatim");

    check(tg_parse_request(
              "{\"id\":\"abc\",\"method\":\"poll_approval\",\"esc_id\":3}",
              &r) == 0 &&
              r.id_is_string && r.has_esc_id && r.esc_id == 3,
          "proto: string id + esc_id parse");
    tg_id_json(&r, idbuf, sizeof(idbuf));
    check(!strcmp(idbuf, "\"abc\""), "proto: string id echoes as JSON string");

    check(tg_parse_request("{\"auth\":\"tok123\"}", &r) == 0 &&
              !strcmp(r.auth, "tok123"),
          "proto: auth line parses");
    check(tg_parse_request("not json at all", &r) == -1,
          "proto: malformed line errors");
    check(tg_parse_request("[1,2]", &r) == -2,
          "proto: non-object line errors");
    check(tg_parse_request("{\"id\":1}", &r) == -3,
          "proto: missing method errors");
    check(tg_parse_request("{\"id\":1,\"method\":\"wat\",\"chat_id\":77}",
                           &r) == 0 &&
              r.has_chat_id && r.chat_id == 77,
          "proto: unknown method still parses (daemon answers the error)");

    char *resp = tg_resp_error(&r, "unknown method");
    check(resp && strstr(resp, "\"ok\":false") != NULL &&
              strstr(resp, "unknown method") != NULL &&
              strstr(resp, "\"id\":1") != NULL,
          "proto: error response carries id + ok:false");
    free(resp);
    char *aok = tg_resp_auth_ok();
    check(aok && strstr(aok, "\"auth\":\"ok\"") != NULL,
          "proto: auth-ok response shape");
    free(aok);
}

/* ---------- B. M0: skeleton, seam, loud refusals ---------- */

static void test_m0_startup(void) {
    char dir[512], sock[600];
    tmp_dir(dir);
    snprintf(sock, sizeof(sock), "%s/td.sock", dir);

    struct tg_daemon_config cfg;
    struct tg_daemon *d = std_start(&cfg, NULL, dir, sock, 1);
    if (!check_true(d != NULL, "M0: daemon starts against the fake (exit 0)"))
        return;
    check(fake_td_auth_ready(),
          "M0: fake drove the full scripted auth to authorizationStateReady");
    check(fake_td_find_sent("setTdlibParameters") != NULL,
          "M0: setTdlibParameters sent");
    check(fake_td_find_sent("checkDatabaseEncryptionKey") != NULL,
          "M0: checkDatabaseEncryptionKey sent");
    check(fake_td_find_sent("checkAuthenticationBotToken") != NULL,
          "M0: checkAuthenticationBotToken sent");
    const char *sent = fake_td_find_sent("setTdlibParameters");
    check(sent && strstr(sent, "tdlib-daemon") != NULL,
          "M0: session db lives under the state dir");
    check(tg_daemon_bound_chat(d, NULL, NULL) == 1,
          "M0: console bind recorded");
    tg_daemon_free(d);
    rmtree(dir);
}

static void test_m0_refusals(void) {
    char dir[512], sock[600];
    tmp_dir(dir);
    snprintf(sock, sizeof(sock), "%s/td.sock", dir);

    /* exit 2: the stubbed loader */
    {
        char errp[600];
        snprintf(errp, sizeof(errp), "%s/err2.txt", dir);
        FILE *err = fopen(errp, "w+");
        struct tg_daemon_config cfg;
        shard_init_capture(&cfg, dir, sock, err);
        cfg.force_loader_fail = 1;
        struct tg_daemon *d = NULL;
        int code = tg_daemon_start(&cfg, &d);
        check(code == 2, "M0: stubbed loader refusal returns exit code 2");
        check(d == NULL, "M0: refused start yields no daemon");
        if (err) {
            fflush(err);
            fseek(err, 0, SEEK_SET);
        }
        char *txt = read_file(errp);
        check(txt && strstr(txt, "NUMBAT_TG_API_ID") != NULL &&
                  strstr(txt, "NUMBAT_TG_TOKEN") != NULL &&
                  strstr(txt, "NUMBAT_TDJSON") != NULL &&
                  strstr(txt, "my.telegram.org") != NULL,
              "M0: exit 2 prints the NEED shopping list");
        free(txt);
        if (err) fclose(err);
        cfg.err = NULL;
    }

    /* exit 2: the real dlopen filler with a bogus NUMBAT_TDJSON */
    {
        char old[512] = "";
        const char *prev = getenv("NUMBAT_TDJSON");
        if (prev) snprintf(old, sizeof(old), "%s", prev);
        TG_TEST_SETENV("NUMBAT_TDJSON", "/nonexistent/tdjson.so.bogus");
        char problem[512];
        struct tg_ops ops;
        int ok = tg_ops_fill_dlopen(&ops, problem, sizeof(problem));
        check(ok == 0 &&
                  strstr(problem, "/nonexistent/tdjson.so.bogus") != NULL,
              "M0: real filler fails with the tried path named");
        if (prev)
            TG_TEST_SETENV("NUMBAT_TDJSON", old);
        else
            TG_TEST_UNSETENV("NUMBAT_TDJSON");
    }

    /* exit 3: credentials absent */
    {
        char errp[600];
        snprintf(errp, sizeof(errp), "%s/err3.txt", dir);
        FILE *err = fopen(errp, "w+");
        struct tg_daemon_config cfg;
        shard_init_capture(&cfg, dir, sock, err);
        cfg.api_id = "";
        cfg.api_hash = "";
        cfg.bot_token = "";
        cfg.owner_chat = "";
        struct tg_daemon *d = NULL;
        int code = tg_daemon_start(&cfg, &d);
        check(code == 3,
              "M0: missing credentials refusal returns exit code 3");
        if (err) {
            fflush(err);
            fseek(err, 0, SEEK_SET);
        }
        char *txt = read_file(errp);
        check(txt && strstr(txt, "NUMBAT_TG_API_ID") != NULL &&
                  strstr(txt, "NUMBAT_TG_API_HASH") != NULL &&
                  strstr(txt, "NUMBAT_TG_TOKEN") != NULL &&
                  strstr(txt, "NUMBAT_TG_CHAT_ID") != NULL,
              "M0: exit 3 names every missing credential");
        free(txt);
        if (err) fclose(err);
        cfg.err = NULL;
    }

    /* exit 3 with PARTIAL credentials names only the missing ones */
    {
        char errp[600];
        snprintf(errp, sizeof(errp), "%s/err3b.txt", dir);
        FILE *err = fopen(errp, "w+");
        struct tg_daemon_config cfg;
        shard_init_capture(&cfg, dir, sock, err);
        cfg.bot_token = ""; /* only the token missing */
        struct tg_daemon *d = NULL;
        int code = tg_daemon_start(&cfg, &d);
        check(code == 3, "M0: one missing credential still refuses with 3");
        if (err) {
            fflush(err);
            fseek(err, 0, SEEK_SET);
        }
        char *txt = read_file(errp);
        /* the missing-names line must name ONLY the token; the NEED
         * shopping list below it names everything by design — so bound
         * the scan to the missing line itself */
        const char *mline = txt ? strstr(txt, "credentials missing:") : NULL;
        size_t mlen = 0;
        if (mline) {
            const char *nl = strchr(mline, '\n');
            mlen = nl ? (size_t)(nl - mline) : strlen(mline);
        }
        char mbuf[512];
        if (mline && mlen < sizeof(mbuf)) {
            snprintf(mbuf, sizeof(mbuf), "%.*s", (int)mlen, mline);
            check(strstr(mbuf, "NUMBAT_TG_TOKEN") != NULL &&
                      strstr(mbuf, "NUMBAT_TG_API_ID") == NULL,
                  "M0: exit 3 names only what is missing");
        } else {
            check(0, "M0: exit 3 names only what is missing");
        }
        free(txt);
        if (err) fclose(err);
        cfg.err = NULL;
    }

    /* exit 4: a tampered ledger must not serve approvals */
    {
        char dir4[512], sock4[600];
        tmp_dir(dir4);
        snprintf(sock4, sizeof(sock4), "%s/td.sock", dir4);
        struct tg_daemon_config cfg;
        struct tg_daemon *d1 = std_start(&cfg, NULL, dir4, sock4, 1);
        if (check_true(d1 != NULL, "M0: (exit-4 setup) first daemon up")) {
            tg_daemon_free(d1);
            char led[600];
            snprintf(led, sizeof(led), "%s/tg-ledger.jsonl", dir4);
            char *txt = read_file(led);
            if (check_true(txt != NULL, "M0: (exit-4 setup) ledger exists")) {
                for (char *p = txt; *p; p++)
                    if (*p == 'a') {
                        *p = 'b'; /* flip one byte inside a hash */
                        break;
                    }
                FILE *f = fopen(led, "w");
                if (f) {
                    fputs(txt, f);
                    fclose(f);
                }
                free(txt);
            }
            struct tg_daemon_config cfg2;
            char errp[600];
            snprintf(errp, sizeof(errp), "%s/err4.txt", dir4);
            FILE *err = fopen(errp, "w+");
            shard_init_capture(&cfg2, dir4, sock4, err);
            struct tg_daemon *d2 = NULL;
            int code = tg_daemon_start(&cfg2, &d2);
            check(code == 4,
                  "M0: tampered ledger refuses to serve (exit code 4)");
            if (err) {
                fflush(err);
                fseek(err, 0, SEEK_SET);
            }
            char *et = read_file(errp);
            check(et && strstr(et, "self-hash mismatch") != NULL,
                  "M0: exit 4 names the chain failure");
            free(et);
            if (err) fclose(err);
            cfg2.err = NULL;
        }
        rmtree(dir4);
    }

    /* exit 5: socket bind failure (socket path inside a missing dir) */
    {
        char errp[600];
        snprintf(errp, sizeof(errp), "%s/err5.txt", dir);
        FILE *err = fopen(errp, "w+");
        struct tg_daemon_config cfg;
        shard_init_capture(&cfg, dir, sock, err);
        char badsock[700];
        snprintf(badsock, sizeof(badsock), "%s/no-such-dir/td.sock", dir);
        cfg.socket_path = badsock;
        struct tg_daemon *d = NULL;
        int code = tg_daemon_start(&cfg, &d);
        check(code == 5, "M0: socket/token failure returns exit code 5");
        if (err) fclose(err);
        cfg.err = NULL;
    }

    rmtree(dir);
}

/* the REAL binary, spawned: exit 2 end-to-end (POSIX only — the Windows
 * build is not available on this machine) */
static void test_m0_spawn(void) {
#if !defined(_WIN32)
    char dir[512], sock[600], errp[600];

    if (access("./numbat-telegramd", X_OK) == 0) {
        tmp_dir(dir);
        snprintf(sock, sizeof(sock), "%s/td.sock", dir);
        snprintf(errp, sizeof(errp), "%s/spawn.err", dir);
        char cmd[1600];
        snprintf(cmd, sizeof(cmd),
                 "NUMBAT_TDJSON=/nonexistent/tdjson.so.bogus timeout 60 "
                 "./numbat-telegramd --state-dir %s --socket %s 2>%s "
                 ">/dev/null",
                 dir, sock, errp);
        int rc = system(cmd);
        int exited = rc != -1 && WIFEXITED(rc);
        check(exited && WEXITSTATUS(rc) == 2,
              "M0: the real binary exits 2 with tdjson absent (spawned)");
        char *txt = read_file(errp);
        check(txt && strstr(txt, "NUMBAT_TG_API_ID") != NULL &&
                  strstr(txt, "my.telegram.org") != NULL,
              "M0: the real binary prints the shopping list on exit 2");
        free(txt);
        rmtree(dir);
    } else {
        printf("SKIP: ./numbat-telegramd not built — exit-2 spawn skipped\n");
    }

    if (access("./telegramd_stub", X_OK) == 0) {
        tmp_dir(dir);
        snprintf(sock, sizeof(sock), "%s/td.sock", dir);
        snprintf(errp, sizeof(errp), "%s/spawn3.err", dir);
        char cmd[1600];
        /* HOME is isolated too: env -u only clears the variables, but the
         * daemon's ~/.env fallback would legitimately find staged
         * credentials on the host — this gate wants "no credentials
         * visible anywhere", so the child gets an empty home */
        snprintf(cmd, sizeof(cmd),
                 "env -u NUMBAT_TG_API_ID -u NUMBAT_TG_API_HASH "
                 "-u NUMBAT_TG_TOKEN -u NUMBAT_TG_CHAT_ID "
                 "HOME=%s timeout 60 ./telegramd_stub --state-dir %s "
                 "--socket %s 2>%s >/dev/null",
                 dir, dir, sock, errp);
        int rc = system(cmd);
        int exited = rc != -1 && WIFEXITED(rc);
        check(exited && WEXITSTATUS(rc) == 3,
              "M0: the stub binary exits 3 with credentials absent "
              "(spawned, real process)");
        char *txt = read_file(errp);
        check(txt && strstr(txt, "credentials missing") != NULL &&
                  strstr(txt, "NUMBAT_TG_TOKEN") != NULL,
              "M0: the stub binary names the missing credentials");
        free(txt);
        rmtree(dir);
    } else {
        printf("SKIP: ./telegramd_stub not built — exit-3 spawn skipped\n");
    }
#else
    printf("SKIP: spawn checks are POSIX-only (no Windows build on this "
           "machine — recorded honestly)\n");
#endif
}

/* ---------- C. M1: socket, framing, binding law ---------- */

static void test_m1_token_and_methods(void) {
    char dir[512], sock[600];
    tmp_dir(dir);
    snprintf(sock, sizeof(sock), "%s/td.sock", dir);

    /* token law in --require-token mode (what Windows does unconditionally) */
    struct tg_daemon_config cfg;
    shard_init(&cfg, dir, sock);
    cfg.require_token = 1;
    struct tg_daemon *d = NULL;
    if (!check_true(tg_daemon_start(&cfg, &d) == 0 && d != NULL,
                    "M1: require-token daemon starts"))
        return;
    tg_daemon_set_clock(d, fake_now_fn, NULL);
    tg_daemon_console_bind(d, 100, 200, NULL, 0);
    const char *token = tg_daemon_token(d);
    check(strlen(token) == 32, "M1: generated token is 32 hex chars");
    char tokp[700];
    snprintf(tokp, sizeof(tokp), "%s.token", sock);
    char *toktxt = read_file(tokp);
    check(toktxt && strstr(toktxt, token) != NULL,
          "M1: token file written beside the socket");
    free(toktxt);

    struct test_client cli;
    check(cli_connect(&cli, sock), "M1: client connects");
    cli.authed = 1; /* raw-gate test: the harness must NOT auth for us */
    char resp[4096], bad[256];

    /* no-auth first line is refused and the connection is gone */
    check(cli_rpc(d, &cli, "{\"id\":1,\"method\":\"poll_approval\"}", resp,
                  sizeof(resp)) && strstr(resp, "\"ok\":false") != NULL,
          "M1: token required — a bare request is refused");
    cli_connect(&cli, sock);
    cli.authed = 1;
    snprintf(bad, sizeof(bad), "{\"auth\":\"%s\"}",
             "00000000000000000000000000000000");
    check(cli_rpc(d, &cli, bad, resp, sizeof(resp)) &&
              strstr(resp, "\"ok\":false") != NULL,
          "M1: a bad token is refused");
    cli_connect(&cli, sock);
    cli.authed = 1;
    snprintf(bad, sizeof(bad), "{\"auth\":\"%s\"}", token);
    check(cli_rpc(d, &cli, bad, resp, sizeof(resp)) &&
              strstr(resp, "\"auth\":\"ok\"") != NULL,
          "M1: the right token authenticates");
    check(cli_rpc(d, &cli, "{\"id\":2,\"method\":\"wat\"}", resp,
                  sizeof(resp)) && strstr(resp, "unknown method") != NULL,
          "M1: unknown method refused");
    check(cli_rpc(d, &cli, "{\"id\":3,\"method\":\"bind_chat\",\"chat_id\":9}",
                  resp, sizeof(resp)) && strstr(resp, "console-only") != NULL,
          "M1: bind over the socket is refused (console-only law)");
    check(cli_rpc(d, &cli, "garbage {{{", resp, sizeof(resp)) &&
              strstr(resp, "malformed") != NULL,
          "M1: malformed NDJSON line refused");
    tg_daemon_free(d);
    cli_close(&cli);
    rmtree(dir);

    /* --tcp: token required on every platform */
    tmp_dir(dir);
    shard_init(&cfg, dir, "");
    cfg.tcp_host = "127.0.0.1";
    cfg.tcp_port = 0; /* ephemeral */
    d = NULL;
    if (!check_true(tg_daemon_start(&cfg, &d) == 0 && d,
                    "M1: tcp daemon starts on an ephemeral port"))
        return;
    tg_daemon_set_clock(d, fake_now_fn, NULL);
    tg_daemon_console_bind(d, 100, 200, NULL, 0);
    int port = tg_daemon_tcp_port(d);
    check(port > 0, "M1: tcp port readable back");
    token = tg_daemon_token(d);
    check(cli_connect_tcp(&cli, "127.0.0.1", port),
          "M1: tcp client connects");
    cli.authed = 1; /* raw-gate test: no harness auth */
    check(cli_rpc(d, &cli, "{\"id\":1,\"method\":\"wat\"}", resp,
                  sizeof(resp)) && strstr(resp, "\"ok\":false") != NULL,
          "M1: --tcp requires the token first line");
    cli_connect_tcp(&cli, "127.0.0.1", port);
    cli.authed = 1;
    snprintf(bad, sizeof(bad), "{\"auth\":\"%s\"}", token);
    check(cli_rpc(d, &cli, bad, resp, sizeof(resp)) &&
              strstr(resp, "\"auth\":\"ok\"") != NULL,
          "M1: --tcp accepts the token");
    tg_daemon_free(d);
    cli_close(&cli);
    rmtree(dir);
}

static void test_m1_binding_law(void) {
    char dir[512], sock[600];
    tmp_dir(dir);
    snprintf(sock, sizeof(sock), "%s/td.sock", dir);

    struct tg_daemon_config cfg;
    struct tg_daemon *d = std_start(&cfg, NULL, dir, sock, 1);
    if (!check_true(d != NULL, "M1: daemon up for binding tests")) return;
    struct test_client cli;
    check(cli_connect(&cli, sock), "M1: client connects");
    char resp[4096];

    /* duplicate bind is idempotent */
    check(tg_daemon_console_bind(d, 100, 200, NULL, 0) == 0 &&
              tg_daemon_console_bind(d, 100, 200, NULL, 0) == 0,
          "M1: duplicate bind accepted");
    long long chat = 0, owner = 0;
    check(tg_daemon_bound_chat(d, &chat, &owner) == 1 && chat == 100 &&
              owner == 200,
          "M1: duplicate bind keeps exactly one bind");
    char led[600];
    snprintf(led, sizeof(led), "%s/tg-ledger.jsonl", dir);
    check(count_kind(led, "chat-bind") == 3,
          "M1: each bind act is a hash-chained record (append-only)");

    /* unbound chat refusal at the door */
    char cmd[2048], hash[65];
    sha_of("cp a b", hash);
    snprintf(cmd, sizeof(cmd),
             "{\"id\":10,\"method\":\"send_escalation\",\"command\":\"cp a "
             "b\",\"command_hash\":\"%s\",\"tier\":\"R1\",\"chat_id\":555}",
             hash);
    check(cli_rpc(d, &cli, cmd, resp, sizeof(resp)) &&
              strstr(resp, "chat not bound") != NULL,
          "M1: unbound chat refused at send_escalation");
    tg_daemon_free(d);
    cli_close(&cli);

    /* restart: replay keeps the chat bound */
    struct tg_daemon_config cfg2;
    struct tg_daemon *d2 = std_start(&cfg2, NULL, dir, sock, 0);
    if (!check_true(d2 != NULL, "M1: daemon restarts on the same state dir")) {
        rmtree(dir);
        return;
    }
    tg_daemon_set_clock(d2, fake_now_fn, NULL);
    struct test_client cli2;
    check(cli_connect(&cli2, sock), "M1: client reconnects after restart");
    snprintf(cmd, sizeof(cmd),
             "{\"id\":11,\"method\":\"send_escalation\",\"command\":\"cp a "
             "b\",\"command_hash\":\"%s\",\"tier\":\"R1\",\"timeout_s\":30}",
             hash);
    check(cli_rpc(d2, &cli2, cmd, resp, sizeof(resp)) &&
              strstr(resp, "\"ok\":true") != NULL &&
              strstr(resp, "\"esc_id\"") != NULL,
          "M1: bind survives restart — replay keeps the chat bound");
    tg_daemon_free(d2);
    cli_close(&cli2);

    /* unbind, restart, refusal */
    struct tg_daemon_config cfg3;
    struct tg_daemon *d3 = std_start(&cfg3, NULL, dir, sock, 0);
    if (check_true(d3 != NULL, "M1: daemon up for unbind")) {
        tg_daemon_set_clock(d3, fake_now_fn, NULL);
        check(tg_daemon_console_unbind(d3, 100, NULL, 0) == 0,
              "M1: console unbind accepted");
        tg_daemon_free(d3);
        struct tg_daemon_config cfg4;
        struct tg_daemon *d4 = std_start(&cfg4, NULL, dir, sock, 0);
        if (check_true(d4 != NULL, "M1: daemon restarts after unbind")) {
            tg_daemon_set_clock(d4, fake_now_fn, NULL);
            struct test_client cli4;
            cli_connect(&cli4, sock);
            snprintf(cmd, sizeof(cmd),
                     "{\"id\":12,\"method\":\"send_escalation\",\"command\":"
                     "\"cp a b\",\"command_hash\":\"%s\",\"tier\":\"R1\"}",
                     hash);
            check(cli_rpc(d4, &cli4, cmd, resp, sizeof(resp)) &&
                      strstr(resp, "no bound chat") != NULL,
                  "M1: unbind respected across restart");
            tg_daemon_free(d4);
            cli_close(&cli4);
        }
    }
    rmtree(dir);
}

/* ---------- D. M2: escalation outcomes ---------- */

static void test_m2_taps(void) {
    char dir[512], sock[600];
    tmp_dir(dir);
    snprintf(sock, sizeof(sock), "%s/td.sock", dir);
    struct tg_daemon_config cfg;
    struct tg_daemon *d = std_start(&cfg, NULL, dir, sock, 1);
    if (!check_true(d != NULL, "M2: daemon up")) return;
    struct test_client cli;
    cli_connect(&cli, sock);
    char resp[4096], how[64], pollreq[256];
    char led[600];
    snprintf(led, sizeof(led), "%s/tg-ledger.jsonl", dir);
    long long esc_id = 0, msg_id = 0;

    check(esc_open(d, &cli, "cp a b", "R1", 30, &esc_id, &msg_id, resp,
                   sizeof(resp)),
          "M2: send_escalation ok");
    check(esc_id > 0 && msg_id > 0, "M2: response carries esc_id + message_id");
    check(count_kind(led, "esc-open") == 1, "M2: esc-open ledgered");

    tap(d, esc_id, msg_id, 100, 200, "approve");
    snprintf(pollreq, sizeof(pollreq),
             "{\"id\":43,\"method\":\"poll_approval\",\"esc_id\":%lld,"
             "\"timeout_s\":30}",
             esc_id);
    check(cli_rpc(d, &cli, pollreq, resp, sizeof(resp)) &&
              strstr(resp, "\"decision\":\"approved\"") != NULL,
          "M2: approve tap resolves the poll");
    check(jget_str(resp, "how", how, sizeof(how)) &&
              !strcmp(how, "tap-approve"),
          "M2: how = tap-approve");
    check(strstr(resp, "\"command_hash\"") != NULL,
          "M2: poll response carries command_hash");
    check(strstr(resp, "\"ledger_head\"") != NULL,
          "M2: poll response carries the daemon's ledger head");
    check(fake_td_find_sent("answerCallbackQuery") != NULL,
          "M2: the tap is acknowledged");
    check(count_kind(led, "esc-response") == 1,
          "M2: esc-response ledgered");
    check(last_response_how(led, esc_id, how, sizeof(how)) &&
              !strcmp(how, "tap-approve"),
          "M2: ledgered how matches");

    /* double-tap after resolution: duplicate-ignore, still DENY */
    tap(d, esc_id, msg_id, 100, 200, "approve");
    check(last_response_how(led, esc_id, how, sizeof(how)) &&
              !strcmp(how, "rejected-duplicate"),
          "M2: second tap is rejected-duplicate (duplicate-ignore)");
    snprintf(pollreq, sizeof(pollreq),
             "{\"id\":44,\"method\":\"poll_approval\",\"esc_id\":%lld,"
             "\"timeout_s\":1}",
             esc_id);
    check(cli_rpc(d, &cli, pollreq, resp, sizeof(resp)) &&
              strstr(resp, "\"decision\":\"approved\"") != NULL,
          "M2: a resolved escalation answers from its record");
    check(count_kind(led, "esc-open") == 1,
          "M2: a resolved esc_id opens no second escalation");
    tg_daemon_free(d);
    cli_close(&cli);
    rmtree(dir);
}

/* esc_open writes esc_id/message_id through its out params */

static void test_m2_deny_and_expiry(void) {
    char dir[512], sock[600];
    tmp_dir(dir);
    snprintf(sock, sizeof(sock), "%s/td.sock", dir);
    struct tg_daemon_config cfg;
    struct tg_daemon *d = std_start(&cfg, NULL, dir, sock, 1);
    if (!check_true(d != NULL, "M2: daemon up (deny/expiry)")) return;
    struct test_client cli;
    cli_connect(&cli, sock);
    char resp[4096], how[64], pollreq[256];
    char led[600];
    snprintf(led, sizeof(led), "%s/tg-ledger.jsonl", dir);
    long long esc_id = 0, msg_id = 0;

    /* deny tap */
    check(esc_open(d, &cli, "cp a b", "R1", 30, &esc_id, &msg_id, resp,
                   sizeof(resp)),
          "M2: escalation opens (deny case)");
    tap(d, esc_id, msg_id, 100, 200, "deny");
    snprintf(pollreq, sizeof(pollreq),
             "{\"id\":52,\"method\":\"poll_approval\",\"esc_id\":%lld,"
             "\"timeout_s\":30}",
             esc_id);
    check(cli_rpc(d, &cli, pollreq, resp, sizeof(resp)) &&
              strstr(resp, "\"decision\":\"denied\"") != NULL,
          "M2: deny tap resolves denied");
    check(jget_str(resp, "how", how, sizeof(how)) &&
              !strcmp(how, "tap-deny"),
          "M2: how = tap-deny");

    /* silence-expiry: advance the fake clock past expiry */
    check(esc_open(d, &cli, "mkdir d", "R1", 5, &esc_id, &msg_id, resp,
                   sizeof(resp)),
          "M2: escalation opens (silence case)");
    snprintf(pollreq, sizeof(pollreq),
             "{\"id\":53,\"method\":\"poll_approval\",\"esc_id\":%lld,"
             "\"timeout_s\":60}",
             esc_id);
    cli_send(&cli, pollreq);
    g_fake_now += 10; /* past the 5 s expiry, inside the poll window */
    check(cli_read_line(d, &cli, resp, sizeof(resp), 3000) &&
              strstr(resp, "\"decision\":\"expired\"") != NULL,
          "M2: silence resolves expired at expiry");
    check(jget_str(resp, "how", how, sizeof(how)) &&
              !strcmp(how, "silence-expiry"),
          "M2: how = silence-expiry");
    check(last_response_how(led, esc_id, how, sizeof(how)) &&
              !strcmp(how, "silence-expiry"),
          "M2: silence-expiry ledgered");

    /* pending poll: window shorter than expiry, nothing happens */
    check(esc_open(d, &cli, "touch f", "R1", 300, &esc_id, &msg_id, resp,
                   sizeof(resp)),
          "M2: escalation opens (pending case)");
    snprintf(pollreq, sizeof(pollreq),
             "{\"id\":54,\"method\":\"poll_approval\",\"esc_id\":%lld,"
             "\"timeout_s\":2}",
             esc_id);
    cli_send(&cli, pollreq);
    tg_daemon_poll(d, 20); /* the poll registers (no reply yet) */
    g_fake_now += 3;       /* past the poll window, inside the esc window */
    check(cli_read_line(d, &cli, resp, sizeof(resp), 3000) &&
              strstr(resp, "\"decision\":\"pending\"") != NULL,
          "M2: poll timeout returns an honest pending");
    snprintf(pollreq, sizeof(pollreq),
             "{\"id\":55,\"method\":\"poll_approval\",\"esc_id\":%lld,"
             "\"timeout_s\":2}",
             esc_id);
    cli_send(&cli, pollreq);
    tg_daemon_poll(d, 20); /* re-poll accepted (no single-consumer error) */
    g_fake_now += 3;
    check(cli_read_line(d, &cli, resp, sizeof(resp), 3000) &&
              strstr(resp, "\"decision\":\"pending\"") != NULL &&
              strstr(resp, "\"id\":55") != NULL,
          "M2: the same client may re-poll");
    tg_daemon_free(d);
    cli_close(&cli);
    rmtree(dir);
}

static void test_m2_rejections(void) {
    char dir[512], sock[600];
    tmp_dir(dir);
    snprintf(sock, sizeof(sock), "%s/td.sock", dir);
    struct tg_daemon_config cfg;
    struct tg_daemon *d = std_start(&cfg, NULL, dir, sock, 1);
    if (!check_true(d != NULL, "M2: daemon up (rejections)")) return;
    struct test_client cli;
    cli_connect(&cli, sock);
    char resp[4096], how[64], cmd[512], pollreq[256];
    char led[600];
    snprintf(led, sizeof(led), "%s/tg-ledger.jsonl", dir);
    long long esc_id = 0, msg_id = 0;

    /* wrong-tapper: the right tapper can still act afterwards */
    check(esc_open(d, &cli, "cp a b", "R1", 60, &esc_id, &msg_id, resp,
                   sizeof(resp)),
          "M2: escalation opens (wrong-tapper case)");
    tap(d, esc_id, msg_id, 100, 999, "approve");
    check(last_response_how(led, esc_id, how, sizeof(how)) &&
              !strcmp(how, "rejected-wrong-tapper"),
          "M2: a foreign tapper is rejected-wrong-tapper");
    tap(d, esc_id, msg_id, 100, 200, "approve");
    snprintf(pollreq, sizeof(pollreq),
             "{\"id\":61,\"method\":\"poll_approval\",\"esc_id\":%lld,"
             "\"timeout_s\":30}",
             esc_id);
    check(cli_rpc(d, &cli, pollreq, resp, sizeof(resp)) &&
              strstr(resp, "\"decision\":\"approved\"") != NULL,
          "M2: the RIGHT owner still approves after a rejected tap");

    /* wrong-chat tap; the esc stays pending → silence resolves expired */
    check(esc_open(d, &cli, "mkdir d2", "R1", 1, &esc_id, &msg_id, resp,
                   sizeof(resp)),
          "M2: escalation opens (wrong-chat case)");
    tap(d, esc_id, msg_id, 555, 200, "approve");
    check(last_response_how(led, esc_id, how, sizeof(how)) &&
              !strcmp(how, "rejected-wrong-chat"),
          "M2: a tap from another chat is rejected-wrong-chat");
    g_fake_now += 10;
    tg_daemon_poll(d, 20); /* sweep resolves it expired */
    check(last_response_how(led, esc_id, how, sizeof(how)) &&
              !strcmp(how, "silence-expiry"),
          "M2: rejected acts leave the esc pending → expired = DENY");

    /* expired-then-tap */
    check(esc_open(d, &cli, "touch f2", "R1", 1, &esc_id, &msg_id, resp,
                   sizeof(resp)),
          "M2: escalation opens (expired case)");
    g_fake_now += 5; /* past expiry before any tap */
    tap(d, esc_id, msg_id, 100, 200, "approve");
    check(last_response_how(led, esc_id, how, sizeof(how)) &&
              !strcmp(how, "rejected-expired"),
          "M2: a late tap is rejected-expired (still DENY)");

    /* edited message: typed text from an edited id never counts */
    check(esc_open(d, &cli, "mv a b", "R1", 300, &esc_id, &msg_id, resp,
                   sizeof(resp)),
          "M2: escalation opens (edited case)");
    {
        char hash[65];
        sha_of("mv a b", hash);
        fake_td_queue_edited(100, 4040);
        tg_daemon_poll(d, 20);
        snprintf(cmd, sizeof(cmd), "approve %.8s", hash);
        fake_td_queue_text(100, 200, -1, 4040, cmd, 0);
        tg_daemon_poll(d, 20);
    }
    check(last_response_how(led, esc_id, how, sizeof(how)) &&
              !strcmp(how, "rejected-edited"),
          "M2: typed text from an edited message is rejected-edited");

    /* forwarded message: never counts */
    check(esc_open(d, &cli, "mkdir d3", "R1", 300, &esc_id, &msg_id, resp,
                   sizeof(resp)),
          "M2: escalation opens (forwarded case)");
    {
        char hash[65];
        sha_of("mkdir d3", hash);
        snprintf(cmd, sizeof(cmd), "approve %.8s", hash);
        fake_td_queue_text(100, 200, -1, 4041, cmd, 1);
        tg_daemon_poll(d, 20);
    }
    check(last_response_how(led, esc_id, how, sizeof(how)) &&
              !strcmp(how, "rejected-forwarded"),
          "M2: typed text from a forwarded message is rejected-forwarded");
    tg_daemon_free(d);
    cli_close(&cli);
    rmtree(dir);
}

static void test_m2_hash_and_r3_door(void) {
    char dir[512], sock[600];
    tmp_dir(dir);
    snprintf(sock, sizeof(sock), "%s/td.sock", dir);
    struct tg_daemon_config cfg;
    struct tg_daemon *d = std_start(&cfg, NULL, dir, sock, 1);
    if (!check_true(d != NULL, "M2: daemon up (door laws)")) return;
    struct test_client cli;
    cli_connect(&cli, sock);
    char resp[4096], cmd[2048], hash[65];
    char led[600];
    snprintf(led, sizeof(led), "%s/tg-ledger.jsonl", dir);

    /* hash mismatch refused at the door, nothing ledgered */
    sha_of("cp a b", hash);
    hash[0] = '0';
    hash[1] = '0';
    snprintf(cmd, sizeof(cmd),
             "{\"id\":71,\"method\":\"send_escalation\",\"command\":\"cp a "
             "b\",\"command_hash\":\"%s\",\"tier\":\"R1\"}",
             hash);
    check(cli_rpc(d, &cli, cmd, resp, sizeof(resp)) &&
              strstr(resp, "does not match sha256") != NULL,
          "M2: command_hash mismatch refused server-side");
    check(count_kind(led, "esc-open") == 0,
          "M2: a refused escalation ledgered nothing");

    /* R3 never reaches a dialog */
    sha_of("format c:", hash);
    snprintf(cmd, sizeof(cmd),
             "{\"id\":72,\"method\":\"send_escalation\",\"command\":\"format "
             "c:\",\"command_hash\":\"%s\",\"tier\":\"R3\"}",
             hash);
    check(cli_rpc(d, &cli, cmd, resp, sizeof(resp)) &&
              strstr(resp, "never reaches a dialog") != NULL,
          "M2: R3 refused — nothing denylisted reaches a button");
    check(count_kind(led, "esc-open") == 0,
          "M2: R3 refused with no esc-open record");

    /* bad hex in command_hash */
    sha_of("cp a b", hash);
    hash[3] = 'g';
    snprintf(cmd, sizeof(cmd),
             "{\"id\":73,\"method\":\"send_escalation\",\"command\":\"cp a "
             "b\",\"command_hash\":\"%s\",\"tier\":\"R1\"}",
             hash);
    check(cli_rpc(d, &cli, cmd, resp, sizeof(resp)) &&
              strstr(resp, "64 hex") != NULL,
          "M2: non-hex command_hash refused");
    tg_daemon_free(d);
    cli_close(&cli);
    rmtree(dir);
}

static void test_m2_second_poller(void) {
    char dir[512], sock[600];
    tmp_dir(dir);
    snprintf(sock, sizeof(sock), "%s/td.sock", dir);
    struct tg_daemon_config cfg;
    struct tg_daemon *d = std_start(&cfg, NULL, dir, sock, 1);
    if (!check_true(d != NULL, "M2: daemon up (pollers)")) return;
    struct test_client a, b;
    cli_connect(&a, sock);
    cli_connect(&b, sock);
    char resp[4096], pollreq[256];
    long long esc_id = 0, msg_id = 0;

    check(esc_open(d, &a, "cp a b", "R1", 60, &esc_id, &msg_id, resp,
                   sizeof(resp)),
          "M2: escalation opens (poller case)");

    snprintf(pollreq, sizeof(pollreq),
             "{\"id\":81,\"method\":\"poll_approval\",\"esc_id\":%lld,"
             "\"timeout_s\":30}",
             esc_id);
    cli_send(&a, pollreq);
    tg_daemon_poll(d, 20); /* a's poll registers (no reply yet) */

    snprintf(pollreq, sizeof(pollreq),
             "{\"id\":82,\"method\":\"poll_approval\",\"esc_id\":%lld,"
             "\"timeout_s\":30}",
             esc_id);
    check(cli_rpc(d, &b, pollreq, resp, sizeof(resp)) &&
              strstr(resp, "already being polled") != NULL,
          "M2: a second poller of the same esc_id is refused");

    /* the tap wakes the FIRST consumer */
    tap(d, esc_id, msg_id, 100, 200, "approve");
    check(cli_read_line(d, &a, resp, sizeof(resp), 3000) &&
              strstr(resp, "\"decision\":\"approved\"") != NULL,
          "M2: the tap resolves the first consumer's poll");
    tg_daemon_free(d);
    cli_close(&a);
    cli_close(&b);
    rmtree(dir);
}

/* ---------- E. M3: the R2 typed-confirm second factor ---------- */

static void test_m3_typed_confirm(void) {
    char dir[512], sock[600];
    tmp_dir(dir);
    snprintf(sock, sizeof(sock), "%s/td.sock", dir);
    struct tg_daemon_config cfg;
    struct tg_daemon *d = std_start(&cfg, NULL, dir, sock, 1);
    if (!check_true(d != NULL, "M3: daemon up")) return;
    struct test_client cli;
    cli_connect(&cli, sock);
    char resp[4096], how[64], cmd[256], pollreq[256];
    char led[600];
    snprintf(led, sizeof(led), "%s/tg-ledger.jsonl", dir);
    long long esc_id = 0, msg_id = 0;
    long long first_esc_id = 0;

    /* correct hash8 approves */
    check(esc_open(d, &cli, "curl http://example.com", "R2", 60, &esc_id,
                   &msg_id, resp, sizeof(resp)),
          "M3: R2 escalation opens");
    first_esc_id = esc_id;
    const char *sent = fake_td_find_sent("sendMessage");
    check(sent && strstr(sent, "approve ") != NULL,
          "M3: the R2 message teaches the typed phrase");
    char hash8[9];
    {
        char full[65];
        sha_of("curl http://example.com", full);
        snprintf(hash8, sizeof(hash8), "%.8s", full);
    }
    check(jget_str(resp, "hash8", how, sizeof(how)) && !strcmp(how, hash8),
          "M3: response hash8 matches the command hash prefix");
    snprintf(cmd, sizeof(cmd), "approve %s", hash8);
    fake_td_queue_text(100, 200, -1, 5001, cmd, 0);
    snprintf(pollreq, sizeof(pollreq),
             "{\"id\":91,\"method\":\"poll_approval\",\"esc_id\":%lld,"
             "\"timeout_s\":30}",
             esc_id);
    check(cli_rpc(d, &cli, pollreq, resp, sizeof(resp)) &&
              strstr(resp, "\"decision\":\"approved\"") != NULL,
          "M3: the correct typed hash8 approves an R2 escalation");
    check(jget_str(resp, "how", how, sizeof(how)) &&
              !strcmp(how, "typed-confirm"),
          "M3: how = typed-confirm");

    /* wrong hash8: ignored — never approves anything */
    check(esc_open(d, &cli, "wget http://x", "R2", 5, &esc_id, &msg_id, resp,
                   sizeof(resp)),
          "M3: second R2 escalation opens");
    fake_td_queue_text(100, 200, -1, 5002, "approve 11111111", 0);
    tg_daemon_poll(d, 20);
    snprintf(pollreq, sizeof(pollreq),
             "{\"id\":92,\"method\":\"poll_approval\",\"esc_id\":%lld,"
             "\"timeout_s\":60}",
             esc_id);
    cli_send(&cli, pollreq);
    g_fake_now += 10; /* past its expiry: the wrong phrase approved nothing */
    check(cli_read_line(d, &cli, resp, sizeof(resp), 3000) &&
              strstr(resp, "\"decision\":\"expired\"") != NULL,
          "M3: a wrong hash8 never approves (esc expires DENY)");

    /* stale phrase: the hash8 of the RESOLVED first escalation */
    snprintf(cmd, sizeof(cmd), "approve %s", hash8);
    fake_td_queue_text(100, 200, -1, 5003, cmd, 0);
    tg_daemon_poll(d, 20);
    check(last_response_how(led, first_esc_id, how, sizeof(how)) &&
              !strcmp(how, "rejected-duplicate"),
          "M3: a stale phrase on a resolved esc is rejected-duplicate");

    /* foreign-chat phrase */
    check(esc_open(d, &cli, "ssh host", "R2", 300, &esc_id, &msg_id, resp,
                   sizeof(resp)),
          "M3: third R2 escalation opens");
    {
        char full[65];
        sha_of("ssh host", full);
        snprintf(cmd, sizeof(cmd), "approve %.8s", full);
    }
    fake_td_queue_text(555, 200, -1, 5004, cmd, 0); /* right text, wrong chat */
    tg_daemon_poll(d, 20);
    check(last_response_how(led, esc_id, how, sizeof(how)) &&
              !strcmp(how, "rejected-wrong-chat"),
          "M3: a phrase from a foreign chat is rejected-wrong-chat");

    /* non-owner phrase */
    fake_td_queue_text(100, 999, -1, 5005, cmd, 0);
    tg_daemon_poll(d, 20);
    check(last_response_how(led, esc_id, how, sizeof(how)) &&
              !strcmp(how, "rejected-wrong-tapper"),
          "M3: a phrase from a non-owner is rejected-wrong-tapper");

    /* THE TEST-NAMED LAW: a tap on an R2 escalation NEVER approves */
    tap(d, esc_id, msg_id, 100, 200, "approve");
    check(last_response_how(led, esc_id, how, sizeof(how)) &&
              !strcmp(how, "rejected-r2-tap"),
          "M3: an APPROVE tap on R2 is rejected-r2-tap — never approves");
    snprintf(pollreq, sizeof(pollreq),
             "{\"id\":93,\"method\":\"poll_approval\",\"esc_id\":%lld,"
             "\"timeout_s\":60}",
             esc_id);
    cli_send(&cli, pollreq);
    g_fake_now += 400;
    check(cli_read_line(d, &cli, resp, sizeof(resp), 3000) &&
              strstr(resp, "\"decision\":\"expired\"") != NULL,
          "M3: after the rejected tap the R2 esc still never approves");

    /* the R2 DENY button still works */
    check(esc_open(d, &cli, "scp a host:b", "R2", 60, &esc_id, &msg_id, resp,
                   sizeof(resp)),
          "M3: fourth R2 escalation opens");
    tap(d, esc_id, msg_id, 100, 200, "deny");
    snprintf(pollreq, sizeof(pollreq),
             "{\"id\":94,\"method\":\"poll_approval\",\"esc_id\":%lld,"
             "\"timeout_s\":30}",
             esc_id);
    check(cli_rpc(d, &cli, pollreq, resp, sizeof(resp)) &&
              strstr(resp, "\"decision\":\"denied\"") != NULL,
          "M3: the R2 DENY button works");
    tg_daemon_free(d);
    cli_close(&cli);
    rmtree(dir);
}

/* ---------- F. M4: ledger legs + reply leg + restart law ---------- */

static void test_m4_ledger_legs(void) {
    char dir[512], sock[600];
    tmp_dir(dir);
    snprintf(sock, sizeof(sock), "%s/td.sock", dir);
    struct tg_daemon_config cfg;
    struct tg_daemon *d = std_start(&cfg, NULL, dir, sock, 1);
    if (!check_true(d != NULL, "M4: daemon up")) return;
    struct test_client cli;
    cli_connect(&cli, sock);
    char resp[4096], pollreq[256];
    char led[600];
    snprintf(led, sizeof(led), "%s/tg-ledger.jsonl", dir);
    long long esc_id = 0, msg_id = 0;
    const char *cmd = "cp a b";
    char hash[65], head[65], want[128];
    sha_of(cmd, hash);

    /* happy path: tap-approve */
    check(esc_open(d, &cli, cmd, "R1", 60, &esc_id, &msg_id, resp,
                   sizeof(resp)),
          "M4: escalation opens (leg set)");
    tap(d, esc_id, msg_id, 100, 200, "approve");
    snprintf(pollreq, sizeof(pollreq),
             "{\"id\":141,\"method\":\"poll_approval\",\"esc_id\":%lld,"
             "\"timeout_s\":30}",
             esc_id);
    check(cli_rpc(d, &cli, pollreq, resp, sizeof(resp)) &&
              strstr(resp, "\"decision\":\"approved\"") != NULL,
          "M4: the poll hands the verdict to the kernel");
    check(count_kind(led, "esc-open") == 1, "M4: leg 1 — esc-open");
    check(count_kind(led, "esc-response") == 1, "M4: leg 2 — esc-response");
    check(count_kind(led, "esc-resolved") == 1,
          "M4: leg 3 — esc-resolved written when the verdict is handed off");
    check(count_kind(led, "notify-sent") == 1,
          "M4: leg 4 — notify-sent (the reply leg)");
    snprintf(want, sizeof(want), "\"esc_id\":%lld", esc_id);
    check(kind_line_has(led, "esc-resolved", want) &&
              kind_line_has(led, "esc-resolved", "\"decision\":\"approved\"") &&
              kind_line_has(led, "esc-resolved", "\"hash_match\":true"),
          "M4: esc-resolved carries esc_id + decision + hash_match");
    check(kind_line_has(led, "notify-sent", want) &&
              kind_line_has(led, "notify-sent", "\"decision\":\"approved\""),
          "M4: notify-sent cross-references the esc");
    snprintf(want, sizeof(want), "\"message_id\":%lld", msg_id);
    check(!kind_line_has(led, "notify-sent", "\"message_id\":-1"),
          "M4: notify-sent binds the reply's OWN receipt message_id (a "
          "receipt arrived, never -1)");

    /* the head the poll response names is exactly the esc-resolved record */
    {
        char lhead[80];
        check(last_kind_hash(led, "esc-resolved", head) &&
                  jget_str(resp, "ledger_head", lhead, sizeof(lhead)) &&
                  !strcmp(head, lhead),
              "M4: poll ledger_head names the esc-resolved record");
    }

    /* the command-text law (§3.2): the command lives ONLY in the
     * escalation message; ledger records + the reply carry hashes */
    check(!kind_line_has(led, "esc-open", cmd),
          "M4: esc-open carries hashes only (no command text)");
    check(!kind_line_has(led, "notify-sent", cmd),
          "M4: the reply leg carries NO command text");
    const char *outcome = fake_td_find_sent("NUMBAT ESCALATION");
    check(outcome && strstr(outcome, "APPROVED") != NULL &&
              strstr(outcome, "reply_markup") == NULL &&
              strstr(outcome, cmd) == NULL,
          "M4: the outcome message is plain text — verdict, no command, "
          "no keyboard");

    /* silence path: expiry = denied reply leg too */
    check(esc_open(d, &cli, "mkdir d4", "R1", 1, &esc_id, &msg_id, resp,
                   sizeof(resp)),
          "M4: second escalation opens (silence case)");
    snprintf(pollreq, sizeof(pollreq),
             "{\"id\":142,\"method\":\"poll_approval\",\"esc_id\":%lld,"
             "\"timeout_s\":60}",
             esc_id);
    cli_send(&cli, pollreq);
    g_fake_now += 10;
    check(cli_read_line(d, &cli, resp, sizeof(resp), 3000) &&
              strstr(resp, "\"decision\":\"expired\"") != NULL,
          "M4: silence resolves expired at the sweep");
    check(count_kind(led, "notify-sent") == 2,
          "M4: the expired verdict also lands the reply leg");
    check(kind_line_has(led, "notify-sent", "\"decision\":\"expired\""),
          "M4: the expired notify-sent records the expired decision");
    check(count_kind(led, "esc-resolved") == 2,
          "M4: the expired verdict is handed off as esc-resolved too");
    tg_daemon_free(d);
    cli_close(&cli);
    rmtree(dir);
}

static void test_m4_restart_mid_escalation(void) {
    char dir[512], sock[600];
    tmp_dir(dir);
    snprintf(sock, sizeof(sock), "%s/td.sock", dir);
    struct tg_daemon_config cfg;
    struct tg_daemon *d = std_start(&cfg, NULL, dir, sock, 1);
    if (!check_true(d != NULL, "M4(restart): daemon up")) return;
    struct test_client cli;
    cli_connect(&cli, sock);
    char resp[4096], how[64], pollreq[256];
    char led[600];
    snprintf(led, sizeof(led), "%s/tg-ledger.jsonl", dir);
    long long esc_id = 0, msg_id = 0;

    check(esc_open(d, &cli, "mv a b", "R1", 300, &esc_id, &msg_id, resp,
                   sizeof(resp)),
          "M4(restart): escalation opens");
    check(count_kind(led, "esc-open") == 1, "M4(restart): esc-open ledgered");
    tg_daemon_free(d); /* KILL between esc-open and the tap */
    cli_close(&cli);

    struct tg_daemon_config cfg2;
    struct tg_daemon *d2 = std_start(&cfg2, NULL, dir, sock, 0);
    if (!check_true(d2 != NULL,
                    "M4(restart): the daemon restarts on the same ledger")) {
        rmtree(dir);
        return;
    }
    check(fake_td_find_sent("sendMessage") == NULL,
          "M4(restart): replay reconstructs the pending record and sends NO "
          "second escalation message for the same esc_id (test-named)");

    /* the LATE tap on the REPLAYED record still resolves it */
    struct test_client cli2;
    check(cli_connect(&cli2, sock), "M4(restart): client reconnects");
    tap(d2, esc_id, msg_id, 100, 200, "approve"); /* the replayed message id */
    snprintf(pollreq, sizeof(pollreq),
             "{\"id\":151,\"method\":\"poll_approval\",\"esc_id\":%lld,"
             "\"timeout_s\":30}",
             esc_id);
    check(cli_rpc(d2, &cli2, pollreq, resp, sizeof(resp)) &&
              strstr(resp, "\"decision\":\"approved\"") != NULL &&
              strstr(resp, "\"how\":\"tap-approve\"") != NULL,
          "M4(restart): the late tap resolves the replayed escalation");
    check(count_kind(led, "esc-open") == 1,
          "M4(restart): still exactly one esc-open — no duplicate execution "
          "path (VISION-7 §14.1)");
    check(count_kind(led, "notify-sent") == 1 && count_kind(led, "esc-resolved") == 1,
          "M4(restart): the post-restart round trip still makes its legs");
    const char *outcome = fake_td_find_sent("NUMBAT ESCALATION");
    check(outcome != NULL &&
              strstr(outcome, "reply_markup") == NULL,
          "M4(restart): the only post-restart message is the outcome reply, "
          "not a second escalation");
    last_response_how(led, esc_id, how, sizeof(how));
    check(!strcmp(how, "tap-approve"), "M4(restart): ledgered how matches");
    tg_daemon_free(d2);
    cli_close(&cli2);
    rmtree(dir);
}

static void test_m4_tamper_detected_at_replay(void) {
    char dir[512], sock[600];
    tmp_dir(dir);
    snprintf(sock, sizeof(sock), "%s/td.sock", dir);
    struct tg_daemon_config cfg;
    struct tg_daemon *d = std_start(&cfg, NULL, dir, sock, 1);
    if (!check_true(d != NULL, "M4(tamper): daemon up")) return;
    struct test_client cli;
    cli_connect(&cli, sock);
    long long esc_id = 0, msg_id = 0;
    char resp[4096];
    check(esc_open(d, &cli, "touch t", "R1", 60, &esc_id, &msg_id, resp,
                   sizeof(resp)),
          "M4(tamper): escalation opens");
    tg_daemon_free(d);
    cli_close(&cli);

    /* ONE byte inside a record_hash — the chain must refuse to replay */
    char led[600];
    snprintf(led, sizeof(led), "%s/tg-ledger.jsonl", dir);
    char *txt = read_file(led);
    if (check_true(txt != NULL, "M4(tamper): ledger read")) {
        char *tag = strstr(txt, "\"record_hash\":\"");
        if (check_true(tag != NULL, "M4(tamper): a record_hash found")) {
            char *hex = tag + strlen("\"record_hash\":\"");
            if (check_true((*hex >= '0' && *hex <= '9') ||
                               (*hex >= 'a' && *hex <= 'f'),
                           "M4(tamper): hash byte located")) {
                if (*hex == '0')
                    *hex = '1';
                else
                    *hex = '0';
                FILE *f = fopen(led, "w");
                if (f) {
                    fputs(txt, f);
                    fclose(f);
                }
            }
        }
        free(txt);
    }
    char errp[600];
    snprintf(errp, sizeof(errp), "%s/err4.txt", dir);
    FILE *err = fopen(errp, "w+");
    struct tg_daemon_config cfg2;
    shard_init_capture(&cfg2, dir, sock, err);
    struct tg_daemon *d2 = NULL;
    int code = tg_daemon_start(&cfg2, &d2);
    check(code == 4,
          "M4(tamper): a one-byte ledger mutation is detected at replay "
          "(exit 4, no service)");
    if (err) {
        fflush(err);
        fseek(err, 0, SEEK_SET);
    }
    char *et = read_file(errp);
    check(et && strstr(et, "self-hash mismatch") != NULL,
          "M4(tamper): the replay names the chain failure");
    free(et);
    if (err) fclose(err);
    cfg2.err = NULL;
    rmtree(dir);
}

/* ---------- G. M6: digest + proposals + rate limits + nonces ---------- */

static void test_m6_proposals(void) {
    char dir[512], sock[600];
    tmp_dir(dir);
    snprintf(sock, sizeof(sock), "%s/td.sock", dir);
    struct tg_daemon_config cfg;
    struct tg_daemon *d = std_start(&cfg, NULL, dir, sock, 1);
    if (!check_true(d != NULL, "M6: daemon up (proposals)")) return;
    struct test_client cli, b;
    cli_connect(&cli, sock);
    char resp[4096], hash[65];
    char led[600];
    snprintf(led, sizeof(led), "%s/tg-ledger.jsonl", dir);
    int baseline = fake_td_sent_count();

    /* THE gate text: a free-text "restart X" produces a queued proposal
     * and NEVER executes */
    fake_td_queue_text(100, 200, -1, 6001, "restart the watcher service", 0);
    tg_daemon_poll(d, 20);
    check(count_kind(led, "proposal-in") == 1,
          "M6: the free text queued as a proposal-in");
    check(kind_line_has(led, "proposal-in", "restart the watcher") == 0,
          "M6: free text is NEVER ledgered — only its hash (§3.2)");
    sha_of("restart the watcher service", hash);
    char want[128];
    snprintf(want, sizeof(want), "\"text_hash\":\"%s\"", hash);
    check(kind_line_has(led, "proposal-in", want),
          "M6: proposal-in carries the text hash");
    check(fake_td_sent_count() == baseline &&
              count_kind(led, "esc-open") == 0,
          "M6: the proposal executed NOTHING (no send, no escalation)");

    /* receive_proposal echoes it with an ID */
    check(cli_rpc(d, &cli,
                  "{\"id\":161,\"method\":\"receive_proposal\",\"timeout_s\":5}",
                  resp, sizeof(resp)) &&
              strstr(resp, "\"ok\":true") != NULL &&
              strstr(resp, "\"proposal_id\":1") != NULL &&
              strstr(resp, "restart the watcher service") != NULL,
          "M6: receive_proposal delivers the queued text with its ID");

    /* empty queue, no wait: an honest empty */
    check(cli_rpc(d, &cli, "{\"id\":162,\"method\":\"receive_proposal\"}",
                  resp, sizeof(resp)) &&
              strstr(resp, "\"proposal_id\":0") != NULL &&
              strstr(resp, "\"timeout\":true") != NULL,
          "M6: an empty queue answers an honest empty");

    /* the waiter law: register, then the text arrives */
    cli_send(&cli, "{\"id\":163,\"method\":\"receive_proposal\",\"timeout_s\":30}");
    tg_daemon_poll(d, 20); /* the wait registers (no reply yet) */
    fake_td_queue_text(100, 200, -1, 6002, "deploy the flag", 0);
    tg_daemon_poll(d, 20);
    check(cli_read_line(d, &cli, resp, sizeof(resp), 3000) &&
              strstr(resp, "\"proposal_id\":2") != NULL &&
              strstr(resp, "deploy the flag") != NULL,
          "M6: a waiting receive_proposal wakes on the next free text");

    /* single consumer: b may not wait while a waits */
    cli_connect(&b, sock);
    cli_send(&cli, "{\"id\":164,\"method\":\"receive_proposal\",\"timeout_s\":30}");
    tg_daemon_poll(d, 20);
    check(cli_rpc(d, &b,
                  "{\"id\":165,\"method\":\"receive_proposal\",\"timeout_s\":30}",
                  resp, sizeof(resp)) &&
              strstr(resp, "already waiting") != NULL,
          "M6: a second receiver of the queue is refused");
    g_fake_now += 40;
    tg_daemon_poll(d, 20); /* a's wait times out honestly */
    check(cli_read_line(d, &cli, resp, sizeof(resp), 3000) &&
              strstr(resp, "\"proposal_id\":0") != NULL &&
              strstr(resp, "\"timeout\":true") != NULL,
          "M6: an expired wait answers an honest empty");
    cli_close(&b);

    /* a DISCONNECTED waiter frees the queue for everyone else */
    struct test_client c;
    cli_connect(&c, sock);
    cli_send(&c, "{\"id\":166,\"method\":\"receive_proposal\",\"timeout_s\":30}");
    tg_daemon_poll(d, 20); /* c's wait registers */
    cli_close(&c);         /* c dies mid-wait */
    tg_daemon_poll(d, 20);
    cli_connect(&b, sock);
    check(cli_rpc(d, &b, "{\"id\":167,\"method\":\"receive_proposal\"}", resp,
                  sizeof(resp)) &&
              strstr(resp, "\"timeout\":true") != NULL,
          "M6: a dropped waiter frees the queue (no hostage law)");
    cli_close(&b);

    /* unbound chat text: refused AND ledgered (§6) */
    fake_td_queue_text(555, 999, -1, 6003, "restart everything", 0);
    tg_daemon_poll(d, 20);
    check(count_kind(led, "proposal-in") == 2,
          "M6: unbound-chat text queued nothing");
    check(kind_line_has(led, "refused", "\"reason\":\"unbound-chat-text\"") &&
              kind_line_has(led, "refused", "\"chat_id\":555"),
          "M6: the unbound-chat refusal is ledgered");
    tg_daemon_free(d);
    cli_close(&cli);
    rmtree(dir);
}

static void test_m6_digest(void) {
    char dir[512], sock[600];
    tmp_dir(dir);
    snprintf(sock, sizeof(sock), "%s/td.sock", dir);
    struct tg_daemon_config cfg;
    struct tg_daemon *d = std_start(&cfg, NULL, dir, sock, 1);
    if (!check_true(d != NULL, "M6: daemon up (digest)")) return;
    struct test_client cli;
    cli_connect(&cli, sock);
    char resp[4096], hash[65], want[128];
    char led[600];
    snprintf(led, sizeof(led), "%s/tg-ledger.jsonl", dir);

    check(cli_rpc(d, &cli,
                  "{\"id\":171,\"method\":\"send_digest\",\"text\":\"watchdog "
                  "tick 7\"}",
                  resp, sizeof(resp)) &&
              strstr(resp, "\"ok\":true") != NULL &&
              strstr(resp, "\"message_id\":") != NULL,
          "M6: send_digest serves the watchdog");
    check(fake_td_find_sent("watchdog tick 7") != NULL,
          "M6: the digest reached the wire verbatim");
    sha_of("watchdog tick 7", hash);
    snprintf(want, sizeof(want), "\"text_hash\":\"%s\"", hash);
    check(count_kind(led, "digest-sent") == 1 &&
              kind_line_has(led, "digest-sent", want),
          "M6: digest-sent ledgered with the text hash");
    check(kind_line_has(led, "digest-sent", "watchdog tick") == 0,
          "M6: the LEDGER never carries the digest text (hashes only)");
    const char *token = tg_daemon_token(d);
    const char *sent = fake_td_find_sent("watchdog tick 7");
    check(sent && token[0] && strstr(sent, token) == NULL &&
              strstr(sent, cfg.api_hash ? cfg.api_hash : "") == NULL,
          "M6: the digest wire message carries no daemon token/api_hash "
          "(digest never carries secrets)");
    check(sent && strstr(sent, "reply_markup") == NULL,
          "M6: the digest is plain text — no keyboard, nothing to tap");
    check(cli_rpc(d, &cli, "{\"id\":172,\"method\":\"send_digest\"}", resp,
                  sizeof(resp)) &&
              strstr(resp, "needs text") != NULL,
          "M6: a textless digest is refused");
    tg_daemon_free(d);
    cli_close(&cli);

    /* unbound daemon: no watchdog lane (a FRESH dir — replay would
     * otherwise resurrect the bind above; memory is a cache) */
    char dir2[512], sock2[600];
    tmp_dir(dir2);
    snprintf(sock2, sizeof(sock2), "%s/td.sock", dir2);
    struct tg_daemon_config cfg2;
    struct tg_daemon *d2 = std_start(&cfg2, NULL, dir2, sock2, 0);
    if (check_true(d2 != NULL, "M6: daemon up (digest, unbound)")) {
        tg_daemon_set_clock(d2, fake_now_fn, NULL);
        struct test_client cli2;
        cli_connect(&cli2, sock2);
        check(cli_rpc(d2, &cli2,
                      "{\"id\":173,\"method\":\"send_digest\",\"text\":\"x\"}",
                      resp, sizeof(resp)) &&
                  strstr(resp, "no bound chat") != NULL,
              "M6: no watchdog lane without a bound chat");
        tg_daemon_free(d2);
        cli_close(&cli2);
    }
    rmtree(dir2);
    rmtree(dir);
}

static void test_m6_rate_limit(void) {
    char dir[512], sock[600];
    tmp_dir(dir);
    snprintf(sock, sizeof(sock), "%s/td.sock", dir);
    struct tg_daemon_config cfg;
    struct tg_daemon *d = std_start(&cfg, NULL, dir, sock, 1);
    if (!check_true(d != NULL, "M6: daemon up (rate)")) return;
    struct test_client cli;
    cli_connect(&cli, sock);
    char resp[4096], req[256], how[64];
    char led[600];
    snprintf(led, sizeof(led), "%s/tg-ledger.jsonl", dir);
    long long esc_id = 0, msg_id = 0;

    /* fill the window with digests (one act each) */
    int filled = 0;
    for (int i = 0; i < TG_RATE_ACTS; i++) {
        snprintf(req, sizeof(req),
                 "{\"id\":%d,\"method\":\"send_digest\",\"text\":\"n%d\"}",
                 180 + i, i);
        if (cli_rpc(d, &cli, req, resp, sizeof(resp)) &&
            strstr(resp, "\"ok\":true") != NULL)
            filled++;
    }
    check(filled == TG_RATE_ACTS,
          "M6: the window admits exactly the anti-flood budget");
    check(cli_rpc(d, &cli,
                  "{\"id\":290,\"method\":\"send_digest\",\"text\":\"over\"}",
                  resp, sizeof(resp)) &&
              strstr(resp, "rate limited") != NULL,
          "M6: the act over budget refuses");
    check(kind_line_has(led, "refused", "\"reason\":\"rate-limited\""),
          "M6: the rate-limit refusal is LEDGERED (gate law)");
    check(count_kind(led, "refused") == 1, "M6: exactly one refusal record");

    /* the kernel lane refuses too — and ledgers nothing but the refusal */
    check(!esc_open(d, &cli, "cp a b", "R1", 60, &esc_id, &msg_id, resp,
                    sizeof(resp)) &&
              strstr(resp, "rate limited") != NULL,
          "M6: send_escalation refuses when the chat is over budget");
    check(count_kind(led, "esc-open") == 0,
          "M6: a rate-limited escalation opens nothing");
    check(count_kind(led, "refused") == 2, "M6: both refusals ledgered");

    /* the window slides: past it everything works again */
    g_fake_now += TG_RATE_WINDOW + 1;
    check(esc_open(d, &cli, "cp a b", "R1", 300, &esc_id, &msg_id, resp,
                   sizeof(resp)),
          "M6: past the window the chat serves again");

    /* the inbound lane: taps over budget land as esc-response
     * rejected-rate-limited — still DENY */
    for (int i = 0; i < TG_RATE_ACTS - 1; i++)
        tap(d, esc_id, msg_id, 100, 999, "approve"); /* wrong user: no burn */
    check(last_response_how(led, esc_id, how, sizeof(how)) &&
              !strcmp(how, "rejected-wrong-tapper"),
          "M6: wrong-tapper taps still ledger their own rejection");
    tap(d, esc_id, msg_id, 100, 200, "approve"); /* one act over budget */
    check(last_response_how(led, esc_id, how, sizeof(how)) &&
              !strcmp(how, "rejected-rate-limited"),
          "M6: a tap over budget is rejected-rate-limited (still DENY)");
    check(count_kind(led, "esc-open") == 1,
          "M6: the flood resolved nothing on its own");
    tg_daemon_free(d);
    cli_close(&cli);
    rmtree(dir);
}

static void test_m6_nonce(void) {
    char dir[512], sock[600];
    tmp_dir(dir);
    snprintf(sock, sizeof(sock), "%s/td.sock", dir);
    struct tg_daemon_config cfg;
    struct tg_daemon *d = std_start(&cfg, NULL, dir, sock, 1);
    if (!check_true(d != NULL, "M6: daemon up (nonce)")) return;
    struct test_client cli;
    cli_connect(&cli, sock);
    char resp[4096], req[2048], hash[65];
    char led[600];
    snprintf(led, sizeof(led), "%s/tg-ledger.jsonl", dir);
    sha_of("cp a b", hash);

    /* with a nonce: ok once, replayed NEVER */
    snprintf(req, sizeof(req),
             "{\"id\":301,\"method\":\"send_escalation\",\"command\":\"cp a "
             "b\",\"command_hash\":\"%s\",\"tier\":\"R1\",\"nonce\":\"n-1\"}",
             hash);
    check(cli_rpc(d, &cli, req, resp, sizeof(resp)) &&
              strstr(resp, "\"ok\":true") != NULL,
          "M6: a nonced send_escalation opens");
    long long first_esc = 0;
    jget_num(resp, "esc_id", &first_esc);
    check(cli_rpc(d, &cli, req, resp, sizeof(resp)) &&
              strstr(resp, "replayed nonce") != NULL,
          "M6: the SAME line replays into a refusal (anti-replay)");
    check(count_kind(led, "esc-open") == 1,
          "M6: the replay opened no second escalation");
    check(kind_line_has(led, "refused", "\"reason\":\"replayed-nonce\""),
          "M6: the replay refusal is ledgered");

    /* a fresh nonce and a nonce-less line still serve */
    snprintf(req, sizeof(req),
             "{\"id\":302,\"method\":\"send_escalation\",\"command\":\"cp a "
             "b\",\"command_hash\":\"%s\",\"tier\":\"R1\",\"nonce\":\"n-2\"}",
             hash);
    check(cli_rpc(d, &cli, req, resp, sizeof(resp)) &&
              strstr(resp, "\"ok\":true") != NULL,
          "M6: a fresh nonce serves");
    snprintf(req, sizeof(req),
             "{\"id\":303,\"method\":\"send_escalation\",\"command\":\"cp a "
             "b\",\"command_hash\":\"%s\",\"tier\":\"R1\"}",
             hash);
    check(cli_rpc(d, &cli, req, resp, sizeof(resp)) &&
              strstr(resp, "\"ok\":true") != NULL,
          "M6: a nonce-less line still serves (nonce is optional)");
    (void)first_esc;
    tg_daemon_free(d);
    cli_close(&cli);
    rmtree(dir);
}

int main(void) {
#if defined(_WIN32)
    /* MSVCRT ignores _IOLBF on pipes — unbuffered keeps progress honest */
    setvbuf(stdout, NULL, _IONBF, 0);
#else
    setvbuf(stdout, NULL, _IOLBF, 0); /* progress survives a crash */
#endif
    printf("numbat-telegramd selftest (offline — fake_tdjson, real local "
           "sockets, injected clock)\n");
    tgsock_init();

    test_builders();
    test_request_parse();
    test_m0_startup();
    test_m0_refusals();
    test_m0_spawn();
    test_m1_token_and_methods();
    test_m1_binding_law();
    test_m2_taps();
    test_m2_deny_and_expiry();
    test_m2_rejections();
    test_m2_hash_and_r3_door();
    test_m2_second_poller();
    test_m3_typed_confirm();
    test_m4_ledger_legs();
    test_m4_restart_mid_escalation();
    test_m4_tamper_detected_at_replay();
    test_m6_proposals();
    test_m6_digest();
    test_m6_rate_limit();
    test_m6_nonce();

    tgsock_done();
    rmtree(tmp_root());
    printf("---\n%d passed, %d failed\n", g_pass, g_fail);
    return g_fail ? 1 : 0;
}
#endif /* NUMBAT_TELEGRAMD_TEST */
