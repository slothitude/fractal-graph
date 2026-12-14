/* tgdaemon.c — numbat-telegramd core (SPEC-37): one TDLib client for life,
 * NDJSON over a permissioned local socket, the kernel's own ledger.c as the
 * binding plane. See tgdaemon.h for the contract and the §3.5 startup law.
 *
 * Authority law carried unchanged (SPEC-37 §1, §3.2): a chat, an escalation
 * and an approval are only real if a hash-chained LEDGER RECORD says so —
 * never ambient state, never chat text as proof. Every act on a pending
 * escalation is verified server-side against the esc-open record: bound
 * owner_user_id, bound chat_id, before expires_at, single-use nonce,
 * unresolved esc_id. Anything else lands as esc-response rejected-<reason>
 * — still DENY.
 *
 * M4 — the full leg set (§3.4): esc-open → esc-response → esc-resolved
 * (written when the verdict is handed to a poller; the poll response's
 * ledger_head names it) → notify-sent (the reply leg: an outcome message
 * back to the chat, message_id recorded) → the kernel's rounds.jsonl.
 * Command text appears ONLY in the escalation message and the kernel's
 * ledger; every other record carries hashes + ids. Restart law: a pending
 * escalation replays from esc-open (expires_at included) and a resolved
 * esc_id stays addressable — a late tap resolves, no second message.
 *
 * M6 — the remaining deltas: send_digest (watchdog lane, text hashed in
 * the ledger, never the text), receive_proposal (owner free text queued at
 * the lowest trust, echoed with an ID, never executed — only its hash is
 * ledgered), per-chat rate limits, and optional per-request nonces that
 * make a replayed send_escalation line a refusal. Refusals that have no
 * esc_id to hang an esc-response on (rate-limited / replayed-nonce /
 * unbound-chat text) land as a `refused` record — refused AND ledgered
 * (§6), not silently dropped.
 */
#define _POSIX_C_SOURCE 200809L
#include "tgdaemon.h"

#include <errno.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include <json-c/json.h>

#if defined(_WIN32)
#include <windows.h> /* GetModuleHandleA/GetProcAddress (os_random) */
#endif

#include "ledger.h"
#include "sha256.h"
#include "tgproto.h"
#include "tgsock.h"

#if defined(_WIN32)
#include <direct.h>
#include <io.h>
#define TG_MKDIR(p) _mkdir(p)
#define TG_CHMOD0600(p) _chmod((p), 0600)
#else
#include <sys/stat.h>
#include <unistd.h>
#define TG_MKDIR(p) mkdir((p), 0700)
#define TG_CHMOD0600(p) chmod((p), 0600)
#endif

#define TG_AUTH_TIMEOUT 20 /* seconds for the bot token handshake (§3.5) */
#define TG_RECEIPT_TIMEOUT 10 /* wall-clock seconds to await the send receipt */
#define TG_RECEIPT_MAX_TICKS 200
#define TG_PUMP_MAX 32 /* td updates drained per event-loop step */
/* per-chat anti-flood (M6): at most TG_RATE_ACTS acts per chat per
 * TG_RATE_WINDOW seconds — taps, typed phrases, free text, escalations and
 * digests all count; the window lives in tgdaemon.h so tests can fill it */
#define TG_MAX_PROPOSALS 32
#define TG_MAX_NONCES 64
#define TG_PROPOSAL_TEXT 1024

/* exact shopping list printed on every fail-closed exit (telegram.c wording,
 * daemon-named) */
static const char *TG_NEED =
    "numbat-telegramd needs: the TDLib shared library (tdjson.dll / "
    "libtdjson.so — path overridable via NUMBAT_TDJSON; see "
    "core.telegram.org/tdlib/docs/building.html) plus env NUMBAT_TG_API_ID "
    "and NUMBAT_TG_API_HASH (my.telegram.org), NUMBAT_TG_TOKEN (BotFather) "
    "and NUMBAT_TG_CHAT_ID. Credentials never live in the repo. See "
    "TELEGRAM.md.";

struct tg_bind {
    long long chat_id;
    long long owner_user_id;
};

struct tg_esc {
    long long esc_id;
    long long chat_id;
    long long owner_user_id;
    long long message_id;
    long long expires_at;
    char command_hash[65];
    char hash8[9];
    int tier; /* 0=R0 1=R1 2=R2 (3=R3 never reaches here) */
    char nonce[40];
    int resolved;
    char decision[16];
    char how[40];
    int resolved_notified; /* the esc-resolved leg was already written */
    /* the single consumer of poll_approval */
    int poller;            /* client index or -1 */
    long long poller_gen;
    long long poll_deadline;
    char poll_id_json[80]; /* the poll request's id, echoed verbatim */
};

/* one queued owner free text (M6): the ledger carries only the hash —
 * the text itself lives here until a receive_proposal takes it */
struct tg_proposal {
    long long proposal_id;
    long long chat_id;
    long long ts;
    char text[TG_PROPOSAL_TEXT];
    char text_hash[65];
};

/* one chat's anti-flood ring (M6): timestamps of the recent acts */
struct tg_rate {
    long long chat_id;
    long long stamps[TG_RATE_ACTS];
    int n;
};

struct tg_client {
    tg_sock_t sock;
    long long gen;
    int authed;
    char *in;
    size_t in_len, in_cap;
    char *out;
    size_t out_len, out_cap;
};

struct tg_daemon {
    struct tg_daemon_config cfg;
    struct tg_ops ops;
    void *client;
    tg_sock_t listen_sock;
    int is_tcp;
    char sock_path[1048];
    struct tg_client clients[TG_MAX_CLIENTS];
    struct tg_bind binds[TG_MAX_BINDS];
    int n_binds;
    struct tg_esc escs[TG_MAX_ESCS];
    int n_escs;
    long long next_esc_id;
    struct tg_proposal proposals[TG_MAX_PROPOSALS];
    int n_proposals;
    long long next_proposal_id;
    int proposal_waiter;      /* client index or -1 (single consumer) */
    long long proposal_waiter_gen;
    long long proposal_wait_deadline;
    char proposal_wait_id_json[80];
    struct tg_rate rates[TG_MAX_BINDS];
    int n_rates;
    char nonces[TG_MAX_NONCES][64];
    int n_nonces;
    char ledger_path[1048];
    char head[65];
    char token_path[1048];
    char token[64];
    int token_required;
    char db_dir[1048];
    long long owner_chat;
    long long (*now)(void *ud);
    void *now_ud;
    unsigned long long rng;
    long long edited_ids[64];
    int n_edited;
};

/* ---------------------------------------------------------------- utils */

static FILE *errf(const struct tg_daemon *d) {
    return d && d->cfg.err ? d->cfg.err : stderr;
}

static void loud(const struct tg_daemon *d, const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    FILE *f = errf(d);
    fprintf(f, "numbat-telegramd: ");
    vfprintf(f, fmt, ap);
    fputc('\n', f);
    fflush(f);
    va_end(ap);
}

static void loud_need(const struct tg_daemon *d, const char *why) {
    FILE *f = errf(d);
    fprintf(f, "numbat-telegramd: refusing to start — %s\n", why ? why : "");
    fprintf(f, "  %s\n", TG_NEED);
    fflush(f);
}

static long long wall_now(void *ud) {
    (void)ud;
    return (long long)time(NULL);
}

static unsigned long long rng_next(struct tg_daemon *d) {
    /* xorshift64* — nonces need uniqueness, not cryptography */
    unsigned long long x = d->rng;
    x ^= x >> 12;
    x ^= x << 25;
    x ^= x >> 27;
    d->rng = x;
    return x * 0x2545F4914F6CDD1DULL;
}

static void rng_seed(struct tg_daemon *d) {
    d->rng = (unsigned long long)time(NULL) * 0x9E3779B97F4A7C15ULL ^
             (unsigned long long)(size_t)d ^ 0xBEEFCAFEF00DULL;
    if (!d->rng) d->rng = 88172645463325252ULL;
    for (int i = 0; i < 8; i++) rng_next(d);
}

static void gen_hex(struct tg_daemon *d, int nchars, char *out) {
    static const char hx[] = "0123456789abcdef";
    for (int i = 0; i < nchars; i++) out[i] = hx[rng_next(d) & 15];
    out[nchars] = '\0';
}

/* OS random where available (the token is an auth secret, not a counter) */
static int os_random(unsigned char *buf, int n) {
#if defined(_WIN32)
    typedef unsigned char BOOLEAN;
    typedef BOOLEAN(WINAPI * RtlGenRandomFn)(void *buf, unsigned long len);
    RtlGenRandomFn f = (RtlGenRandomFn)(void *)GetProcAddress(
        GetModuleHandleA("advapi32.dll"), "SystemFunction036");
    if (!f) return 0;
    return f(buf, (unsigned long)n) ? n : 0;
#else
    FILE *r = fopen("/dev/urandom", "rb");
    if (!r) return 0;
    int got = (int)fread(buf, 1, (size_t)n, r);
    fclose(r);
    return got == n ? n : 0;
#endif
}

static void gen_token(struct tg_daemon *d) {
    unsigned char raw[16];
    if (os_random(raw, (int)sizeof(raw)) != (int)sizeof(raw)) {
        rng_seed(d);
        for (size_t i = 0; i < sizeof(raw); i++)
            raw[i] = (unsigned char)rng_next(d);
        loud(d, "WARNING: OS random unavailable — token from a weak seed");
    }
    static const char hx[] = "0123456789abcdef";
    for (int i = 0; i < 32; i++)
        d->token[i] = hx[(raw[i / 2] >> ((i % 2) ? 0 : 4)) & 15];
    d->token[32] = '\0';
}

/* --------------------------------------------------------------- ledger */

/* Verify one ledger line's self-hash EXACTLY like ledger.c computed it:
 * sha256 over the record with `"record_hash":""` at the same spot. */
static int verify_selfhash(const char *line, char *hex_out65) {
    static const char TAG[] = "\"record_hash\":\"";
    const char *slot = strstr(line, TAG);
    if (!slot) return -1;
    const char *h = slot + sizeof(TAG) - 1;
    if (strlen(h) < 64) return -1;
    for (int i = 0; i < 64; i++) {
        char c = h[i];
        if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return -1;
    }
    char buf[16384];
    size_t head = (size_t)(slot - line);
    size_t rest = strlen(h + 64);
    size_t tlen = sizeof(TAG) - 1; /* TAG ends with the value's opening quote */
    if (head + tlen + rest + 1 > sizeof(buf)) return -1;
    memcpy(buf, line, head);
    memcpy(buf + head, TAG, tlen);
    /* h + 64 starts with the value's CLOSING quote — the empty-hash form
     * is exactly prefix + TAG + `"}` */
    memcpy(buf + head + tlen, h + 64, rest + 1);

    char calc[65];
    sha256_hex((const unsigned char *)buf, strlen(buf), calc);
    if (strncmp(calc, h, 64) != 0) return -1;
    if (hex_out65) {
        memcpy(hex_out65, h, 64);
        hex_out65[64] = '\0';
    }
    return 0;
}

static int ledger_last_head(const char *path, char *hex_out65) {
    FILE *f = fopen(path, "rb");
    if (!f) return -1;
    char tail[16384];
    size_t got = 0;
    if (fseek(f, 0, SEEK_END) == 0) {
        long sz = ftell(f);
        long back = sz < (long)sizeof(tail) ? sz : (long)sizeof(tail);
        if (back > 0) {
            fseek(f, sz - back, SEEK_SET);
            got = (size_t)fread(tail, 1, (size_t)back, f);
        }
    }
    fclose(f);
    if (!got) return -1;
    tail[got] = '\0';
    char *last = NULL;
    for (char *p = tail;;) {
        char *nl = strchr(p, '\n');
        if (nl) *nl = '\0';
        size_t n = strlen(p);
        while (n && p[n - 1] == '\r') p[--n] = '\0';
        if (n) last = p;
        if (!nl) break;
        p = nl + 1;
    }
    if (!last) return -1;
    static const char TAG[] = "\"record_hash\":\"";
    const char *h = strstr(last, TAG);
    if (!h || strlen(h + sizeof(TAG) - 1) < 64) return -1;
    memcpy(hex_out65, h + sizeof(TAG) - 1, 64);
    hex_out65[64] = '\0';
    return 0;
}

static int write_record(struct tg_daemon *d, struct json_object *o) {
    json_object_object_add(o, "record_hash", json_object_new_string(""));
    const char *s = json_object_to_json_string_ext(o, JSON_C_TO_STRING_PLAIN);
    if (!s || ledger_append(d->ledger_path, s) != 0) {
        json_object_put(o);
        return -1;
    }
    char hex[65];
    if (ledger_last_head(d->ledger_path, hex) == 0)
        snprintf(d->head, sizeof(d->head), "%s", hex);
    json_object_put(o);
    return 0;
}

static void add_record_base(struct json_object *o, const char *kind) {
    json_object_object_add(o, "kind", json_object_new_string(kind));
    json_object_object_add(o, "ts",
                           json_object_new_int64((long long)time(NULL)));
}

static void handle_update(struct tg_daemon *d, const char *u);

/* a refusal that has no esc_id to hang an esc-response on (rate-limited
 * kernel sends, replayed nonces, unbound-chat text): refused AND ledgered
 * (§6) — the `refused` record, M6's audit leg for door refusals */
static void refused_record(struct tg_daemon *d, const char *reason,
                           long long chat_id) {
    struct json_object *o = json_object_new_object();
    if (!o) return;
    add_record_base(o, "refused");
    json_object_object_add(o, "reason", json_object_new_string(reason));
    if (chat_id > 0)
        json_object_object_add(o, "chat_id", json_object_new_int64(chat_id));
    if (write_record(d, o) != 0)
        loud(d, "refused-record write FAILED (%s)", reason);
}

/* ---- socket-lane anti-replay nonces (M6): a nonce is burned by a
 * SUCCESSFUL send_escalation, so a failed attempt may be retried with the
 * same nonce, but the same successful line can never run twice ---- */
static int nonce_seen(struct tg_daemon *d, const char *nonce) {
    for (int i = 0; i < d->n_nonces; i++)
        if (!strcmp(d->nonces[i], nonce)) return 1;
    return 0;
}

static void nonce_burn(struct tg_daemon *d, const char *nonce) {
    if (nonce_seen(d, nonce)) return;
    if (d->n_nonces == TG_MAX_NONCES) {
        /* drop the oldest — the ring keeps the most recent window */
        memmove(d->nonces, d->nonces + 1, sizeof(d->nonces) - sizeof(d->nonces[0]));
        d->n_nonces--;
    }
    snprintf(d->nonces[d->n_nonces++], sizeof(d->nonces[0]), "%s", nonce);
}

/* ---- per-chat anti-flood (M6): 1 = the act may proceed ---- */
static struct tg_rate *rate_slot(struct tg_daemon *d, long long chat_id) {
    for (int i = 0; i < d->n_rates; i++)
        if (d->rates[i].chat_id == chat_id) return &d->rates[i];
    if (d->n_rates >= TG_MAX_BINDS) return NULL;
    struct tg_rate *r = &d->rates[d->n_rates++];
    memset(r, 0, sizeof(*r));
    r->chat_id = chat_id;
    return r;
}

static int rate_allow(struct tg_daemon *d, long long chat_id) {
    struct tg_rate *r = rate_slot(d, chat_id);
    if (!r) return 1; /* no slot: refuse to fail closed on bookkeeping */
    long long now = d->now(d->now_ud);
    int keep = 0;
    for (int i = 0; i < r->n; i++)
        if (now - r->stamps[i] < TG_RATE_WINDOW) r->stamps[keep++] = r->stamps[i];
    r->n = keep;
    if (r->n >= TG_RATE_ACTS) return 0;
    r->stamps[r->n++] = now;
    return 1;
}

/* ---- M4 leg 3: esc-resolved, written ONCE, when the verdict is handed
 * to the kernel through poll_approval (§3.4); the poll response's
 * ledger_head then names this record. hash_match records the daemon-side
 * door law (esc-open only exists because sha256(command) matched). ---- */
static void note_esc_resolved(struct tg_daemon *d, struct tg_esc *e) {
    if (e->resolved_notified) return;
    e->resolved_notified = 1;
    struct json_object *o = json_object_new_object();
    if (!o) return;
    add_record_base(o, "esc-resolved");
    json_object_object_add(o, "esc_id", json_object_new_int64(e->esc_id));
    json_object_object_add(o, "decision", json_object_new_string(e->decision));
    json_object_object_add(o, "hash_match", json_object_new_boolean(1));
    if (write_record(d, o) != 0)
        loud(d, "esc-resolved write FAILED for esc %lld", e->esc_id);
}

/* ---- the shared send-receipt wait: drains TDLib until the
 * updateMessageSendSucceeded for the last send (or the timeout), handing
 * every other update to the event loop on the way. Returns the message id
 * or -1 (no receipt — every caller fails closed). */
static long long await_receipt(struct tg_daemon *d) {
    time_t deadline = time(NULL) + TG_RECEIPT_TIMEOUT;
    for (int i = 0; i < TG_RECEIPT_MAX_TICKS && time(NULL) < deadline; i++) {
        const char *u = d->ops.receive(d->ops.ud, d->client, 0.5);
        if (!u || !*u) {
            tg_msleep(5);
            continue;
        }
        long long cid = -1, mid = -1;
        (void)cid;
        if (tg_parse_send_receipt(u, &cid, &mid) == 0) return mid;
        handle_update(d, u);
    }
    return -1;
}

/* ---- M4 leg 4: the reply leg. Sends the outcome message back to the
 * chat, awaits its receipt, and ledgeres notify-sent with the message id
 * (or -1 when the send failed — loud, never silent). */
static void send_outcome(struct tg_daemon *d, struct tg_esc *e) {
    char *msg = tg_build_outcome_message(e->esc_id, e->chat_id, e->decision,
                                         e->how, e->hash8);
    if (!msg) return;
    d->ops.send(d->ops.ud, d->client, msg);
    free(msg);

    long long message_id = await_receipt(d);
    if (message_id < 0)
        loud(d, "esc %lld: the outcome message produced no receipt (reply "
                "leg failed loudly; the verdict stands)", e->esc_id);

    struct json_object *o = json_object_new_object();
    if (!o) return;
    add_record_base(o, "notify-sent");
    json_object_object_add(o, "esc_id", json_object_new_int64(e->esc_id));
    json_object_object_add(o, "chat_id", json_object_new_int64(e->chat_id));
    json_object_object_add(o, "message_id", json_object_new_int64(message_id));
    json_object_object_add(o, "decision", json_object_new_string(e->decision));
    if (write_record(d, o) != 0)
        loud(d, "notify-sent write FAILED for esc %lld", e->esc_id);
}

static struct tg_esc *find_esc(struct tg_daemon *d, long long esc_id) {
    for (int i = 0; i < d->n_escs; i++)
        if (d->escs[i].esc_id == esc_id) return &d->escs[i];
    return NULL;
}

static struct tg_bind *find_bind(struct tg_daemon *d, long long chat_id) {
    for (int i = 0; i < d->n_binds; i++)
        if (d->binds[i].chat_id == chat_id) return &d->binds[i];
    return NULL;
}

static int replay_ledger(struct tg_daemon *d, char *err, size_t cap) {
    FILE *f = fopen(d->ledger_path, "r");
    if (!f) return 0; /* fresh state dir — nothing to replay */
    char line[16384];
    int lineno = 0;
    while (fgets(line, sizeof(line), f)) {
        lineno++;
        size_t n = strlen(line);
        while (n && (line[n - 1] == '\n' || line[n - 1] == '\r'))
            line[--n] = '\0';
        if (!n) continue;
        char hex[65];
        if (verify_selfhash(line, hex) != 0) {
            char where[600];
            snprintf(where, sizeof(where), "%s line %d", d->ledger_path,
                     lineno);
            snprintf(err, cap,
                     "ledger self-hash mismatch at %s — a chain that "
                     "cannot be re-verified must not serve approvals",
                     where);
            fclose(f);
            return -1;
        }
        snprintf(d->head, sizeof(d->head), "%s", hex);

        struct json_object *o = json_tokener_parse(line);
        struct json_object *kv;
        if (!o || !json_object_object_get_ex(o, "kind", &kv) ||
            !json_object_is_type(kv, json_type_string)) {
            json_object_put(o);
            continue;
        }
        const char *kind = json_object_get_string(kv);
        struct json_object *v;
        if (!strcmp(kind, "chat-bind")) {
            long long chat = 0, owner = 0;
            if (json_object_object_get_ex(o, "chat_id", &v))
                chat = (long long)json_object_get_int64(v);
            if (json_object_object_get_ex(o, "owner_user_id", &v))
                owner = (long long)json_object_get_int64(v);
            struct tg_bind *b = find_bind(d, chat);
            if (b) b->owner_user_id = owner;
            else if (d->n_binds < TG_MAX_BINDS) {
                d->binds[d->n_binds].chat_id = chat;
                d->binds[d->n_binds].owner_user_id = owner;
                d->n_binds++;
            }
        } else if (!strcmp(kind, "chat-unbind")) {
            long long chat = 0;
            if (json_object_object_get_ex(o, "chat_id", &v))
                chat = (long long)json_object_get_int64(v);
            for (int i = 0; i < d->n_binds; i++)
                if (d->binds[i].chat_id == chat) {
                    d->binds[i] = d->binds[d->n_binds - 1];
                    d->n_binds--;
                    break;
                }
        } else if (!strcmp(kind, "esc-open")) {
            long long esc_id = 0;
            if (json_object_object_get_ex(o, "esc_id", &v))
                esc_id = (long long)json_object_get_int64(v);
            if (!find_esc(d, esc_id) && d->n_escs < TG_MAX_ESCS) {
                struct tg_esc *e = &d->escs[d->n_escs++];
                memset(e, 0, sizeof(*e));
                e->poller = -1;
                e->esc_id = esc_id;
                if (json_object_object_get_ex(o, "chat_id", &v))
                    e->chat_id = (long long)json_object_get_int64(v);
                if (json_object_object_get_ex(o, "owner_user_id", &v))
                    e->owner_user_id = (long long)json_object_get_int64(v);
                if (json_object_object_get_ex(o, "message_id", &v))
                    e->message_id = (long long)json_object_get_int64(v);
                if (json_object_object_get_ex(o, "expires_at", &v))
                    e->expires_at = (long long)json_object_get_int64(v);
                if (json_object_object_get_ex(o, "command_hash", &v) &&
                    json_object_is_type(v, json_type_string)) {
                    snprintf(e->command_hash, sizeof(e->command_hash), "%s",
                             json_object_get_string(v));
                    snprintf(e->hash8, sizeof(e->hash8), "%.8s",
                             e->command_hash);
                }
                if (json_object_object_get_ex(o, "tier", &v) &&
                    json_object_is_type(v, json_type_string)) {
                    const char *t = json_object_get_string(v);
                    e->tier = !strcmp(t, "R0")   ? 0
                              : !strcmp(t, "R1") ? 1
                              : !strcmp(t, "R2") ? 2
                                                 : 3;
                }
                if (json_object_object_get_ex(o, "nonce", &v) &&
                    json_object_is_type(v, json_type_string))
                    snprintf(e->nonce, sizeof(e->nonce), "%s",
                             json_object_get_string(v));
                if (esc_id + 1 > d->next_esc_id) d->next_esc_id = esc_id + 1;
            }
        } else if (!strcmp(kind, "esc-response")) {
            long long esc_id = 0;
            const char *how = NULL;
            if (json_object_object_get_ex(o, "esc_id", &v))
                esc_id = (long long)json_object_get_int64(v);
            if (json_object_object_get_ex(o, "how", &v) &&
                json_object_is_type(v, json_type_string))
                how = json_object_get_string(v);
            struct tg_esc *e = find_esc(d, esc_id);
            if (e && !e->resolved && how) {
                if (!strcmp(how, "tap-approve") ||
                    !strcmp(how, "typed-confirm")) {
                    e->resolved = 1;
                    snprintf(e->decision, sizeof(e->decision), "approved");
                    snprintf(e->how, sizeof(e->how), "%s", how);
                } else if (!strcmp(how, "tap-deny") ||
                           !strcmp(how, "silence-expiry")) {
                    e->resolved = 1;
                    snprintf(e->decision, sizeof(e->decision), "denied");
                    snprintf(e->how, sizeof(e->how), "%s", how);
                }
                /* rejected-* leaves the escalation pending — the nonce is
                 * still unspent, the RIGHT owner may still act */
            }
        } else if (!strcmp(kind, "esc-resolved")) {
            /* the verdict leg was already handed to a poller pre-restart:
             * the flag survives via the ledger, memory is only a cache */
            long long esc_id = 0;
            if (json_object_object_get_ex(o, "esc_id", &v))
                esc_id = (long long)json_object_get_int64(v);
            struct tg_esc *e = find_esc(d, esc_id);
            if (e) e->resolved_notified = 1;
        }
        json_object_put(o);
    }
    fclose(f);
    return 0;
}

/* ------------------------------------------------------ resolve / sweep */

static void enqueue_line(struct tg_daemon *d, int cidx, long long gen,
                         const char *line);
static char *build_proposal_response(const struct tg_daemon *d,
                                     const char *idj,
                                     const struct tg_proposal *p);

static char *build_poll_response(const struct tg_daemon *d,
                                 const struct tg_esc *e, const char *idj,
                                 const char *decision) {
    struct json_object *r = json_object_new_object();
    if (!r) return NULL;
    struct json_object *idv = json_tokener_parse(idj);
    if (idv) json_object_object_add(r, "id", idv);
    json_object_object_add(r, "ok", json_object_new_boolean(1));
    json_object_object_add(r, "esc_id", json_object_new_int64(e->esc_id));
    json_object_object_add(r, "decision", json_object_new_string(decision));
    json_object_object_add(r, "how", json_object_new_string(e->how));
    json_object_object_add(r, "command_hash",
                           json_object_new_string(e->command_hash));
    json_object_object_add(r, "ledger_head", json_object_new_string(d->head));
    const char *s = json_object_to_json_string_ext(r, JSON_C_TO_STRING_PLAIN);
    char *line = s ? strdup(s) : NULL;
    json_object_put(r);
    return line;
}

static void poller_respond(struct tg_daemon *d, struct tg_esc *e) {
    if (e->poller < 0) return;
    note_esc_resolved(d, e); /* leg 3 lands BEFORE the head is captured */
    char *line = build_poll_response(d, e, e->poll_id_json, e->decision);
    int pidx = e->poller;
    long long pgen = e->poller_gen;
    e->poller = -1;
    if (line) {
        enqueue_line(d, pidx, pgen, line);
        free(line);
    }
}

static void resolve_esc(struct tg_daemon *d, struct tg_esc *e,
                        const char *decision, const char *how) {
    if (e->resolved) return;
    e->resolved = 1;
    snprintf(e->decision, sizeof(e->decision), "%s", decision);
    snprintf(e->how, sizeof(e->how), "%s", how);
    /* every resolution burns the single-use nonce (§6) */
    struct json_object *o = json_object_new_object();
    if (o) {
        add_record_base(o, "esc-response");
        json_object_object_add(o, "esc_id", json_object_new_int64(e->esc_id));
        json_object_object_add(o, "how", json_object_new_string(how));
        json_object_object_add(o, "nonce_used",
                               json_object_new_string(e->nonce));
        if (write_record(d, o) != 0)
            loud(d, "esc-response write FAILED for esc %lld", e->esc_id);
    }
    send_outcome(d, e); /* leg 4: the reply leg (M4) */
    poller_respond(d, e);
}

static void reject_act(struct tg_daemon *d, struct tg_esc *e,
                       const char *reason) {
    /* one esc-response per inbound act INCLUDING rejections — still DENY:
     * the esc stays pending, the nonce stays unspent */
    struct json_object *o = json_object_new_object();
    if (o) {
        add_record_base(o, "esc-response");
        json_object_object_add(o, "esc_id", json_object_new_int64(e->esc_id));
        json_object_object_add(o, "how", json_object_new_string(reason));
        json_object_object_add(o, "nonce_used", json_object_new_string(""));
        if (write_record(d, o) != 0)
            loud(d, "esc-response write FAILED for esc %lld", e->esc_id);
    }
    loud(d, "esc %lld rejected (%s) — still DENY", e->esc_id, reason);
}

static void sweep(struct tg_daemon *d) {
    long long now = d->now(d->now_ud);
    for (int i = 0; i < d->n_escs; i++) {
        struct tg_esc *e = &d->escs[i];
        if (e->resolved) continue;
        if (now >= e->expires_at) {
            resolve_esc(d, e, "expired", "silence-expiry");
            continue;
        }
        if (e->poller >= 0 && now >= e->poll_deadline) {
            /* the poll window is over and the escalation is still open —
             * an honest "pending", never an assume-deny */
            int pidx = e->poller;
            long long pgen = e->poller_gen;
            char *line = build_poll_response(d, e, e->poll_id_json, "pending");
            e->poller = -1;
            if (line) {
                enqueue_line(d, pidx, pgen, line);
                free(line);
            }
        }
    }
    if (d->proposal_waiter >= 0 && now >= d->proposal_wait_deadline) {
        /* the proposal queue stayed empty for the whole wait — an honest
         * empty (proposal_id 0 + timeout:true), never a fabricated one */
        int widx = d->proposal_waiter;
        long long wgen = d->proposal_waiter_gen;
        char *line =
            build_proposal_response(d, d->proposal_wait_id_json, NULL);
        d->proposal_waiter = -1;
        if (line) {
            enqueue_line(d, widx, wgen, line);
            free(line);
        }
    }
}

/* -------------------------------------------------------------- clients */

static void drop_client(struct tg_daemon *d, int cidx) {
    struct tg_client *c = &d->clients[cidx];
    tgsock_close(c->sock);
    free(c->in);
    free(c->out);
    memset(c, 0, sizeof(*c));
    c->sock = TG_SOCK_INVALID;
    c->gen++; /* stale poller registrations die here */
    /* a dead waiter must not hold the proposal queue hostage */
    if (d->proposal_waiter == cidx) d->proposal_waiter = -1;
}

static void enqueue_line(struct tg_daemon *d, int cidx, long long gen,
                         const char *line) {
    struct tg_client *c = &d->clients[cidx];
    if (!line || c->gen != gen || c->sock == TG_SOCK_INVALID) return;
    size_t n = strlen(line);
    size_t need = c->out_len + n + 2;
    if (need > c->out_cap) {
        size_t cap = c->out_cap ? c->out_cap : 4096;
        while (cap < need) cap *= 2;
        char *p = realloc(c->out, cap);
        if (!p) return;
        c->out = p;
        c->out_cap = cap;
    }
    memcpy(c->out + c->out_len, line, n);
    c->out_len += n;
    c->out[c->out_len++] = '\n';
    c->out[c->out_len] = '\0';
}

static void flush_client(struct tg_daemon *d, int cidx) {
    struct tg_client *c = &d->clients[cidx];
    if (!c->out || !c->out_len) return;
    if (tgsock_send_all(c->sock, c->out, c->out_len) != 0) {
        drop_client(d, cidx);
        return;
    }
    c->out_len = 0;
    if (c->out_cap > 65536) {
        free(c->out);
        c->out = NULL;
        c->out_cap = 0;
    }
}

static void respond_line(struct tg_daemon *d, int cidx, long long gen,
                         const char *line) {
    enqueue_line(d, cidx, gen, line);
    flush_client(d, cidx);
}

static void respond_error(struct tg_daemon *d, int cidx, long long gen,
                          const struct tg_request *req, const char *msg) {
    char *line = tg_resp_error(req, msg);
    if (line) respond_line(d, cidx, gen, line);
    free(line);
}

/* ------------------------------------------------------ proposals (M6) */

/* The owner free-text queue: lowest trust, never executed (§3.1). Only the
 * hash reaches the ledger (bot chats are not E2E encrypted — §d); the text
 * lives in the queue until a receive_proposal takes it. */
static void wake_proposal_waiter(struct tg_daemon *d,
                                 const struct tg_proposal *p);

static void queue_proposal(struct tg_daemon *d, const struct tg_msg *m) {
    struct tg_proposal *p;
    if (d->n_proposals >= TG_MAX_PROPOSALS) {
        loud(d, "proposal queue full — free text dropped (loud, not queued)");
        refused_record(d, "proposal-queue-full", m->chat_id);
        return;
    }
    p = &d->proposals[d->n_proposals++];
    memset(p, 0, sizeof(*p));
    p->proposal_id = ++d->next_proposal_id;
    p->chat_id = m->chat_id;
    p->ts = d->now(d->now_ud);
    snprintf(p->text, sizeof(p->text), "%.*s", TG_PROPOSAL_TEXT - 1, m->text);
    sha256_hex((const unsigned char *)p->text, strlen(p->text), p->text_hash);

    struct json_object *o = json_object_new_object();
    if (o) {
        add_record_base(o, "proposal-in");
        json_object_object_add(o, "proposal_id",
                               json_object_new_int64(p->proposal_id));
        json_object_object_add(o, "chat_id", json_object_new_int64(p->chat_id));
        json_object_object_add(o, "text_hash",
                               json_object_new_string(p->text_hash));
        if (write_record(d, o) != 0)
            loud(d, "proposal-in write FAILED for %lld", p->proposal_id);
    }
    loud(d, "proposal %lld queued from chat %lld (never executed)",
         p->proposal_id, p->chat_id);
    wake_proposal_waiter(d, p);
}

/* deliver one queued proposal as a proposal_id response line */
static char *build_proposal_response(const struct tg_daemon *d,
                                     const char *idj,
                                     const struct tg_proposal *p) {
    (void)d;
    struct json_object *r = json_object_new_object();
    if (!r) return NULL;
    struct json_object *idv = json_tokener_parse(idj);
    if (idv) json_object_object_add(r, "id", idv);
    json_object_object_add(r, "ok", json_object_new_boolean(1));
    json_object_object_add(r, "proposal_id",
                           json_object_new_int64(p ? p->proposal_id : 0));
    if (p) {
        json_object_object_add(r, "chat_id",
                               json_object_new_int64(p->chat_id));
        json_object_object_add(r, "text", json_object_new_string(p->text));
        json_object_object_add(r, "text_hash",
                               json_object_new_string(p->text_hash));
        json_object_object_add(r, "ts", json_object_new_int64(p->ts));
    } else {
        json_object_object_add(r, "timeout", json_object_new_boolean(1));
    }
    const char *s = json_object_to_json_string_ext(r, JSON_C_TO_STRING_PLAIN);
    char *line = s ? strdup(s) : NULL;
    json_object_put(r);
    return line;
}

static void wake_proposal_waiter(struct tg_daemon *d,
                                 const struct tg_proposal *p) {
    (void)p; /* FIFO: the oldest proposal is the one delivered */
    if (d->proposal_waiter < 0) return;
    int widx = d->proposal_waiter;
    long long wgen = d->proposal_waiter_gen;
    struct tg_client *c = &d->clients[widx];
    if (c->gen != wgen) { /* stale registration — the client is long gone */
        d->proposal_waiter = -1;
        return;
    }
    /* pop the OLDEST proposal (FIFO) and answer the waiter */
    struct tg_proposal oldest = d->proposals[0];
    memmove(d->proposals, d->proposals + 1,
            sizeof(struct tg_proposal) * (size_t)(d->n_proposals - 1));
    d->n_proposals--;
    d->proposal_waiter = -1;
    char *line = build_proposal_response(d, d->proposal_wait_id_json, &oldest);
    if (line) {
        respond_line(d, widx, wgen, line);
        free(line);
    }
}

/* -------------------------------------------------------------- updates */

static void send_td(struct tg_daemon *d, char *json) {
    if (!json) return;
    d->ops.send(d->ops.ud, d->client, json);
    free(json);
}

static int is_edited(struct tg_daemon *d, long long message_id) {
    for (int i = 0; i < d->n_edited; i++)
        if (d->edited_ids[i] == message_id) return 1;
    return 0;
}

static void note_edited(struct tg_daemon *d, long long message_id) {
    if (is_edited(d, message_id)) return;
    if (d->n_edited < (int)(sizeof(d->edited_ids) / sizeof(d->edited_ids[0])))
        d->edited_ids[d->n_edited++] = message_id;
}

static void handle_update(struct tg_daemon *d, const char *u) {
    char type[64];
    if (tg_update_type(u, type, sizeof(type)) != 0) return;

    if (!strcmp(type, "updateCallbackQuery")) {
        struct tg_cbq q;
        if (tg_parse_cbq(u, &q) != 0) return;
        send_td(d, tg_build_answer_callback(q.query_id)); /* ack the tap */

        long long esc_id = -1;
        char action[16] = "";
        if (sscanf(q.data, "esc:%lld:%15s", &esc_id, action) != 2) {
            loud(d, "callback query with a foreign key ignored");
            return;
        }
        struct tg_esc *e = find_esc(d, esc_id);
        if (!rate_allow(d, q.chat_id)) { /* anti-flood (M6) — still DENY */
            loud(d, "act flood from chat %lld rate-limited", q.chat_id);
            if (e)
                reject_act(d, e, "rejected-rate-limited");
            else
                refused_record(d, "rate-limited", q.chat_id);
            return;
        }
        if (!e) {
            loud(d, "tap for unknown esc_id %lld ignored", esc_id);
            return;
        }
        long long now = d->now(d->now_ud);
        if (now >= e->expires_at) {
            /* the expired law fires before the duplicate law: a tap past
             * expiry is an EXPIRED act even if the sweep already resolved */
            reject_act(d, e, "rejected-expired");
            return;
        }
        if (e->resolved) {
            reject_act(d, e, "rejected-duplicate"); /* duplicate-ignore law */
            return;
        }
        if (q.chat_id != e->chat_id) {
            reject_act(d, e, "rejected-wrong-chat");
            return;
        }
        if (q.message_id != e->message_id) {
            reject_act(d, e, "rejected-wrong-message");
            return;
        }
        if (q.user_id != e->owner_user_id) {
            reject_act(d, e, "rejected-wrong-tapper");
            return;
        }
        if (!strcmp(action, "deny")) {
            resolve_esc(d, e, "denied", "tap-deny");
            loud(d, "esc %lld resolved: tap-deny", e->esc_id);
            return;
        }
        if (!strcmp(action, "approve")) {
            if (e->tier == 2) { /* R2 law: a tap can NEVER approve */
                reject_act(d, e, "rejected-r2-tap");
                return;
            }
            resolve_esc(d, e, "approved", "tap-approve");
            loud(d, "esc %lld resolved: tap-approve", e->esc_id);
            return;
        }
        reject_act(d, e, "rejected-unknown-action");
        return;
    }

    if (!strcmp(type, "updateNewMessage")) {
        struct tg_msg m;
        if (tg_parse_message(u, &m) != 0) return;
        char hash8[9];
        if (!tg_parse_approve_phrase(m.text, hash8)) {
            /* not a confirm — free text is M6's proposal queue, lowest
             * trust, never executed; an unbound chat is refused AND
             * ledgered (§6) */
            if (!find_bind(d, m.chat_id)) {
                loud(d, "text from unbound chat %lld refused", m.chat_id);
                refused_record(d, "unbound-chat-text", m.chat_id);
                return;
            }
            if (!rate_allow(d, m.chat_id)) {
                loud(d, "text flood from chat %lld rate-limited", m.chat_id);
                refused_record(d, "rate-limited", m.chat_id);
                return;
            }
            queue_proposal(d, &m);
            return;
        }
        /* a typed `approve <hash8>` names a specific escalation — it is
         * matched (and, when wrong, ledgered rejected) even from a chat
         * that is not bound: the esc's own chat law rejects it */
        if (!rate_allow(d, m.chat_id)) { /* anti-flood (M6) — still DENY */
            loud(d, "phrase flood from chat %lld rate-limited", m.chat_id);
            struct tg_esc *re = NULL;
            int n_pending = 0;
            for (int i = 0; i < d->n_escs; i++)
                if (!strcmp(d->escs[i].hash8, hash8) && !d->escs[i].resolved) {
                    n_pending++;
                    re = &d->escs[i];
                }
            if (n_pending == 1)
                reject_act(d, re, "rejected-rate-limited");
            else
                refused_record(d, "rate-limited", m.chat_id);
            return;
        }

        /* match the phrase against the pending record's hash8 (§3.3) */
        struct tg_esc *match = NULL;
        int n_pending = 0;
        for (int i = 0; i < d->n_escs; i++)
            if (!strcmp(d->escs[i].hash8, hash8)) {
                if (!d->escs[i].resolved) {
                    n_pending++;
                    match = &d->escs[i];
                } else if (!match) {
                    match = &d->escs[i]; /* resolved: for the stale case */
                }
            }
        if (n_pending == 0) {
            if (match) {
                /* a stale phrase names a resolved escalation — expired
                 * law first, then the duplicate law (same as taps) */
                if (d->now(d->now_ud) >= match->expires_at)
                    reject_act(d, match, "rejected-expired");
                else
                    reject_act(d, match, "rejected-duplicate");
            } else {
                loud(d,
                     "approve phrase (hash8 %s) matched no escalation — "
                     "ignored",
                     hash8);
            }
            return;
        }
        if (n_pending > 1) { /* an ambiguous hash8 approves nothing */
            for (int i = 0; i < d->n_escs; i++)
                if (!strcmp(d->escs[i].hash8, hash8) && !d->escs[i].resolved)
                    reject_act(d, &d->escs[i], "rejected-ambiguous");
            return;
        }
        long long now = d->now(d->now_ud);
        if (now >= match->expires_at) {
            reject_act(d, match, "rejected-expired");
            return;
        }
        if (m.chat_id != match->chat_id) {
            reject_act(d, match, "rejected-wrong-chat");
            return;
        }
        if (m.user_id != match->owner_user_id) {
            reject_act(d, match, "rejected-wrong-tapper");
            return;
        }
        if (m.forwarded) { /* only a fresh, UNFORWARDED message counts */
            reject_act(d, match, "rejected-forwarded");
            return;
        }
        if (is_edited(d, m.id)) { /* and UNEDITED (the recorded delta) */
            reject_act(d, match, "rejected-edited");
            return;
        }
        resolve_esc(d, match, "approved", "typed-confirm");
        loud(d, "esc %lld resolved: typed-confirm", match->esc_id);
        return;
    }

    if (!strcmp(type, "updateMessageEdited") ||
        !strcmp(type, "updateMessageEditStarted")) {
        long long chat_id = -1, message_id = -1;
        if (tg_parse_edited(u, &chat_id, &message_id) == 0)
            note_edited(d, message_id);
        return;
    }

    if (!strcmp(type, "error")) {
        loud(d, "TDLib error update: %.200s", u);
        return;
    }
    /* updateMessageSendSucceeded outside the send wait, chat/status
     * updates, etc. — nothing to do */
}

/* ------------------------------------------------------------- requests */

static void handle_send_escalation(struct tg_daemon *d, int cidx,
                                   long long gen,
                                   const struct tg_request *req) {
    long long chat_id = -1, owner_id = -1;

    if (!req->command[0])
        return respond_error(d, cidx, gen, req, "send_escalation needs command");
    if (strlen(req->command_hash) != 64)
        return respond_error(
            d, cidx, gen, req, "send_escalation needs command_hash (64 hex)");
    for (int i = 0; i < 64; i++) {
        char ch = req->command_hash[i];
        if (!((ch >= '0' && ch <= '9') || (ch >= 'a' && ch <= 'f')))
            return respond_error(d, cidx, gen, req,
                                 "send_escalation needs command_hash (64 hex)");
    }
    /* hash-bound law, server-side: the escalation is recorded only when
     * the hash really is the sha256 of the command shown to the owner */
    char calc[65];
    sha256_hex((const unsigned char *)req->command, strlen(req->command), calc);
    if (strcmp(calc, req->command_hash) != 0)
        return respond_error(d, cidx, gen, req,
                             "command_hash does not match sha256(command)");

    int tier = -1;
    if (!strcmp(req->tier, "R0")) tier = 0;
    else if (!strcmp(req->tier, "R1")) tier = 1;
    else if (!strcmp(req->tier, "R2")) tier = 2;
    else if (!strcmp(req->tier, "R3"))
        return respond_error(d, cidx, gen, req,
                             "tier R3 never reaches a dialog (the denylist "
                             "is a deterministic zero-model DENY)");
    else
        return respond_error(d, cidx, gen, req, "unknown tier (R0|R1|R2)");

    if (req->has_chat_id) {
        struct tg_bind *b = find_bind(d, req->chat_id);
        if (!b)
            return respond_error(d, cidx, gen, req,
                                 "chat not bound (bind with --bind-chat; a "
                                 "chat cannot authorize itself)");
        chat_id = b->chat_id;
        owner_id = b->owner_user_id;
    } else {
        if (d->n_binds < 1)
            return respond_error(d, cidx, gen, req,
                                 "no bound chat (bind with --bind-chat first)");
        chat_id = d->binds[0].chat_id;
        owner_id = d->binds[0].owner_user_id;
    }

    /* socket-lane anti-replay (M6): a burned nonce can never open a
     * second escalation, whatever replays it */
    if (req->has_nonce && nonce_seen(d, req->nonce)) {
        refused_record(d, "replayed-nonce", chat_id);
        return respond_error(d, cidx, gen, req,
                             "replayed nonce (anti-replay: this escalation "
                             "line already ran)");
    }
    if (!rate_allow(d, chat_id)) { /* per-chat anti-flood (M6) */
        refused_record(d, "rate-limited", chat_id);
        return respond_error(d, cidx, gen, req,
                             "rate limited (per-chat anti-flood window)");
    }

    /* NO slot reuse: a resolved escalation must stay addressable so
     * duplicate updates for a resolved esc_id stay ignored (§3.2). The
     * ledger is the durable plane; this table is the live index. */
    struct tg_esc *e = NULL;
    if (d->n_escs >= TG_MAX_ESCS)
        return respond_error(d, cidx, gen, req, "too many escalations");
    long long esc_id = d->next_esc_id++;
    long long timeout = req->has_timeout && req->timeout_s >= 1
                            ? req->timeout_s
                            : d->cfg.esc_timeout_default;
    long long now = d->now(d->now_ud);
    long long expires = now + timeout;
    char nonce[40];
    gen_hex(d, 16, nonce);

    char hash8[9];
    snprintf(hash8, sizeof(hash8), "%.8s", req->command_hash);
    char *msg = tg_build_escalation_message(
        esc_id, chat_id, tier == 2, req->command, req->tier,
        req->has_verdicts ? req->verdicts : "{}", req->command_hash, expires,
        timeout);
    if (!msg) return respond_error(d, cidx, gen, req, "out of memory");
    d->ops.send(d->ops.ud, d->client, msg);
    free(msg);

    /* await the message receipt — the esc-open record binds message_id */
    long long message_id = await_receipt(d);
    if (message_id < 0) {
        loud(d,
             "escalation %lld: sendMessage produced no receipt — fail "
             "closed, nothing ledgered",
             esc_id);
        return respond_error(d, cidx, gen, req,
                             "escalation message send failed (no receipt)");
    }

    if (!e) e = &d->escs[d->n_escs++];
    memset(e, 0, sizeof(*e));
    e->poller = -1;
    e->esc_id = esc_id;
    e->chat_id = chat_id;
    e->owner_user_id = owner_id;
    e->message_id = message_id;
    e->expires_at = expires;
    snprintf(e->command_hash, sizeof(e->command_hash), "%s", req->command_hash);
    snprintf(e->hash8, sizeof(e->hash8), "%s", hash8);
    e->tier = tier;
    snprintf(e->nonce, sizeof(e->nonce), "%s", nonce);

    struct json_object *o = json_object_new_object();
    if (!o) return respond_error(d, cidx, gen, req, "out of memory");
    add_record_base(o, "esc-open");
    json_object_object_add(o, "esc_id", json_object_new_int64(esc_id));
    json_object_object_add(o, "chat_id", json_object_new_int64(chat_id));
    json_object_object_add(o, "owner_user_id",
                           json_object_new_int64(owner_id));
    json_object_object_add(o, "message_id", json_object_new_int64(message_id));
    json_object_object_add(o, "command_hash",
                           json_object_new_string(req->command_hash));
    json_object_object_add(o, "hash8", json_object_new_string(hash8));
    json_object_object_add(o, "tier", json_object_new_string(req->tier));
    json_object_object_add(o, "nonce", json_object_new_string(nonce));
    json_object_object_add(o, "expires_at", json_object_new_int64(expires));
    if (req->has_nonce) nonce_burn(d, req->nonce); /* anti-replay (M6) */
    if (write_record(d, o) != 0) {
        loud(d, "esc-open write FAILED for esc %lld — fail closed", esc_id);
        return respond_error(d, cidx, gen, req, "ledger write failed");
    }
    char idj[80];
    tg_id_json(req, idj, sizeof(idj));
    char line[512];
    snprintf(line, sizeof(line),
             "{\"id\":%s,\"ok\":true,\"esc_id\":%lld,\"message_id\":%lld,"
             "\"hash8\":\"%s\",\"command_hash\":\"%s\",\"tier\":\"%s\","
             "\"expires_at\":%lld}",
             idj, esc_id, message_id, hash8, req->command_hash, req->tier,
             expires);
    respond_line(d, cidx, gen, line);
}

static void handle_poll_approval(struct tg_daemon *d, int cidx, long long gen,
                                 const struct tg_request *req) {
    if (!req->has_esc_id)
        return respond_error(d, cidx, gen, req, "poll_approval needs esc_id");
    struct tg_esc *e = find_esc(d, req->esc_id);
    if (!e) return respond_error(d, cidx, gen, req, "unknown esc_id");
    char idj[80];
    tg_id_json(req, idj, sizeof(idj));

    if (e->resolved) {
        /* a resolved escalation answers from its recorded decision */
        note_esc_resolved(d, e); /* leg 3 lands BEFORE the head is captured */
        char *line = build_poll_response(d, e, idj, e->decision);
        if (line) respond_line(d, cidx, gen, line);
        free(line);
        return;
    }
    if (e->poller >= 0 && !(e->poller == cidx && e->poller_gen == gen))
        return respond_error(d, cidx, gen, req,
                             "esc already being polled (single consumer)");

    long long timeout = req->has_timeout && req->timeout_s >= 1
                            ? req->timeout_s
                            : d->cfg.esc_timeout_default;
    e->poller = cidx;
    e->poller_gen = gen;
    e->poll_deadline = d->now(d->now_ud) + timeout;
    snprintf(e->poll_id_json, sizeof(e->poll_id_json), "%s", idj);
}

/* send_digest (M6): the watchdog lane. Plain text to the bound chat, no
 * keyboard, no daemon-added material; the ledger carries the text HASH and
 * the message id — never the text (hashes only, payloads out, §3.2). */
static void handle_send_digest(struct tg_daemon *d, int cidx, long long gen,
                               const struct tg_request *req) {
    if (!req->has_text || !req->text[0])
        return respond_error(d, cidx, gen, req, "send_digest needs text");
    if (d->n_binds < 1)
        return respond_error(d, cidx, gen, req,
                             "no bound chat (bind with --bind-chat first)");
    long long chat_id = d->binds[0].chat_id;
    if (!rate_allow(d, chat_id)) {
        refused_record(d, "rate-limited", chat_id);
        return respond_error(d, cidx, gen, req,
                             "rate limited (per-chat anti-flood window)");
    }
    char *msg = tg_build_digest_message(chat_id, req->text);
    if (!msg) return respond_error(d, cidx, gen, req, "out of memory");
    d->ops.send(d->ops.ud, d->client, msg);
    free(msg);

    long long message_id = await_receipt(d);
    if (message_id < 0)
        return respond_error(d, cidx, gen, req,
                             "digest send failed (no receipt)");
    char text_hash[65];
    sha256_hex((const unsigned char *)req->text, strlen(req->text), text_hash);
    struct json_object *o = json_object_new_object();
    if (!o) return respond_error(d, cidx, gen, req, "out of memory");
    add_record_base(o, "digest-sent");
    json_object_object_add(o, "chat_id", json_object_new_int64(chat_id));
    json_object_object_add(o, "message_id", json_object_new_int64(message_id));
    json_object_object_add(o, "text_hash", json_object_new_string(text_hash));
    if (write_record(d, o) != 0)
        return respond_error(d, cidx, gen, req, "ledger write failed");
    char idj[80];
    tg_id_json(req, idj, sizeof(idj));
    char line[512];
    snprintf(line, sizeof(line),
             "{\"id\":%s,\"ok\":true,\"message_id\":%lld,\"chat_id\":%lld,"
             "\"text_hash\":\"%s\"}",
             idj, message_id, chat_id, text_hash);
    respond_line(d, cidx, gen, line);
}

/* receive_proposal (M6): the owner free-text queue, lowest trust. FIFO;
 * blocks up to timeout_s for the next proposal; a second waiter of the
 * same queue is refused (single consumer, the poll law). The proposal is
 * echoed with its ID — never executed by anything in this binary. */
static void handle_receive_proposal(struct tg_daemon *d, int cidx,
                                    long long gen,
                                    const struct tg_request *req) {
    char idj[80];
    tg_id_json(req, idj, sizeof(idj));
    if (d->n_proposals > 0) {
        struct tg_proposal oldest = d->proposals[0];
        memmove(d->proposals, d->proposals + 1,
                sizeof(struct tg_proposal) * (size_t)(d->n_proposals - 1));
        d->n_proposals--;
        char *line = build_proposal_response(d, idj, &oldest);
        if (line) respond_line(d, cidx, gen, line);
        free(line);
        return;
    }
    long long timeout =
        req->has_timeout && req->timeout_s >= 1 ? req->timeout_s : 0;
    if (timeout < 1) { /* an honest empty: proposal_id 0 + timeout:true */
        char *line = build_proposal_response(d, idj, NULL);
        if (line) respond_line(d, cidx, gen, line);
        free(line);
        return;
    }
    if (d->proposal_waiter >= 0 &&
        !(d->proposal_waiter == cidx && d->proposal_waiter_gen == gen))
        return respond_error(d, cidx, gen, req,
                             "receive_proposal already waiting "
                             "(single consumer)");
    d->proposal_waiter = cidx;
    d->proposal_waiter_gen = gen;
    d->proposal_wait_deadline = d->now(d->now_ud) + timeout;
    snprintf(d->proposal_wait_id_json, sizeof(d->proposal_wait_id_json), "%s",
             idj);
}

static void client_line(struct tg_daemon *d, int cidx, const char *line) {
    struct tg_client *c = &d->clients[cidx];
    struct tg_request req;
    int prc = tg_parse_request(line, &req);
    if (prc != 0) {
        struct tg_request zero;
        memset(&zero, 0, sizeof(zero));
        respond_error(d, cidx, c->gen, &zero, "malformed request line");
        return;
    }

    if (d->token_required && !c->authed) {
        /* the FIRST line of every connection must be {"auth":"<token>"} */
        if (req.auth[0] && !strcmp(req.auth, d->token)) {
            c->authed = 1;
            char *ok = tg_resp_auth_ok();
            if (ok) respond_line(d, cidx, c->gen, ok);
            free(ok);
        } else {
            char *bad = tg_resp_auth_bad(
                "auth required: first line must be {\"auth\":\"<token>\"}");
            if (bad) respond_line(d, cidx, c->gen, bad);
            free(bad);
            loud(d, "connection refused: bad/absent token");
            drop_client(d, cidx); /* fail closed: the socket goes away */
        }
        return;
    }
    if (req.auth[0]) {
        char *ok = tg_resp_auth_ok();
        if (ok) respond_line(d, cidx, c->gen, ok);
        free(ok);
        return;
    }
    if (!req.method[0])
        return respond_error(d, cidx, c->gen, &req, "missing method");

    if (!strcmp(req.method, "send_escalation"))
        return handle_send_escalation(d, cidx, c->gen, &req);
    if (!strcmp(req.method, "poll_approval"))
        return handle_poll_approval(d, cidx, c->gen, &req);
    if (!strcmp(req.method, "send_digest"))
        return handle_send_digest(d, cidx, c->gen, &req);
    if (!strcmp(req.method, "receive_proposal"))
        return handle_receive_proposal(d, cidx, c->gen, &req);
    if (!strcmp(req.method, "bind_chat"))
        return respond_error(
            d, cidx, c->gen, &req,
            "bind_chat is console-only: numbat-telegramd --bind-chat "
            "<chat_id> --owner <user_id> (never a socket call, never a "
            "Telegram message)");
    respond_error(d, cidx, c->gen, &req, "unknown method");
}

static void process_lines(struct tg_daemon *d, int cidx) {
    struct tg_client *c = &d->clients[cidx];
    if (!c->in) return;
    char *start = c->in;
    for (;;) {
        char *nl = strchr(start, '\n');
        if (!nl) break;
        *nl = '\0';
        size_t n = strlen(start);
        if (n && start[n - 1] == '\r') start[n - 1] = '\0';
        if (*start) client_line(d, cidx, start);
        if (d->clients[cidx].sock == TG_SOCK_INVALID) return; /* dropped */
        start = nl + 1;
    }
    size_t rest = strlen(start);
    memmove(c->in, start, rest + 1);
    c->in_len = rest;
}

static void read_client(struct tg_daemon *d, int cidx) {
    struct tg_client *c = &d->clients[cidx];
    char chunk[4096];
    for (int iter = 0; iter < 32; iter++) {
        int n = tgsock_recv_some(c->sock, chunk, sizeof(chunk));
        if (n == -1) break; /* would block — done for now */
        if (n <= -2 || n == 0) {
            drop_client(d, cidx);
            return;
        }
        size_t need = c->in_len + (size_t)n + 1;
        if (need > c->in_cap) {
            size_t cap = c->in_cap ? c->in_cap : 4096;
            while (cap < need) cap *= 2;
            if (cap > TG_LINE_MAX * 2) {
                struct tg_request zero;
                memset(&zero, 0, sizeof(zero));
                char *errline = tg_resp_error(&zero, "line too long");
                if (errline) {
                    enqueue_line(d, cidx, c->gen, errline);
                    free(errline);
                }
                flush_client(d, cidx);
                drop_client(d, cidx);
                return;
            }
            char *p = realloc(c->in, cap);
            if (!p) {
                drop_client(d, cidx);
                return;
            }
            c->in = p;
            c->in_cap = cap;
        }
        memcpy(c->in + c->in_len, chunk, (size_t)n);
        c->in_len += (size_t)n;
        c->in[c->in_len] = '\0';
        process_lines(d, cidx);
        if (d->clients[cidx].sock == TG_SOCK_INVALID) return;
    }
}

static void accept_new(struct tg_daemon *d) {
    for (;;) {
        tg_sock_t s = accept(d->listen_sock, NULL, NULL);
        if (s == TG_SOCK_INVALID) return;
        int ok = 1;
        if (!d->is_tcp) {
            /* peer-credential law (Linux AF_UNIX): the peer uid must equal
             * the daemon's uid. Where peer creds are unavailable (Windows
             * AF_UNIX) the connection is ACCEPTED and token auth is the
             * law instead — tg_daemon_start forces token_required there
             * (SPEC-37 §3.1); refusing here would lock every Windows
             * client out of the daemon. */
            long long uid = -1;
            if (tgsock_peer_uid(s, &uid)) {
#if !defined(_WIN32)
                if (uid != (long long)getuid()) {
                    loud(d, "connection refused: peer uid %lld != daemon uid",
                         uid);
                    ok = 0;
                }
#endif
#if !defined(_WIN32)
            } else {
                /* POSIX with no creds: refuse (fail closed) */
                loud(d, "connection refused: no peer credentials available");
                ok = 0;
            }
#else
            }
#endif
        }
        if (!ok) {
            tgsock_close(s);
            continue;
        }
        int slot = -1;
        for (int i = 0; i < TG_MAX_CLIENTS; i++)
            if (d->clients[i].sock == TG_SOCK_INVALID) {
                slot = i;
                break;
            }
        if (slot < 0) {
            loud(d, "connection refused: client table full");
            tgsock_close(s);
            continue;
        }
        tgsock_set_nonblock(s);
        struct tg_client *c = &d->clients[slot];
        if (c->sock != TG_SOCK_INVALID) drop_client(d, slot);
        memset(c, 0, sizeof(*c));
        c->sock = s;
        c->gen++;
        c->authed = !d->token_required;
    }
}

static void pump_td(struct tg_daemon *d) {
    for (int i = 0; i < TG_PUMP_MAX; i++) {
        const char *u = d->ops.receive(d->ops.ud, d->client, 0.0);
        if (!u || !*u) break;
        handle_update(d, u);
    }
}

/* --------------------------------------------------------------- start */

static int mkdir_p(const char *path) {
    char tmp[1024];
    if (!path || strlen(path) >= sizeof(tmp)) return 0;
    snprintf(tmp, sizeof(tmp), "%s", path);
    size_t n = strlen(tmp);
    if (n && (tmp[n - 1] == '/' || tmp[n - 1] == '\\')) tmp[n - 1] = '\0';
    for (char *p = tmp + 1; *p; p++) {
        if (*p == '/' || *p == '\\') {
            char saved = *p;
            *p = '\0';
            if (TG_MKDIR(tmp) != 0 && errno != EEXIST) {
                *p = saved;
                return 0;
            }
            *p = saved;
        }
    }
    if (TG_MKDIR(tmp) != 0 && errno != EEXIST) return 0;
#if defined(_WIN32)
    DWORD attr = GetFileAttributesA(tmp);
    return attr != INVALID_FILE_ATTRIBUTES && (attr & FILE_ATTRIBUTE_DIRECTORY);
#else
    struct stat st;
    return stat(tmp, &st) == 0 && S_ISDIR(st.st_mode);
#endif
}

static const char *cred_or_env(const char *field, const char *name) {
    return field ? field : getenv(name);
}

int tg_daemon_start(const struct tg_daemon_config *cfg,
                    struct tg_daemon **out) {
    *out = NULL;
    if (!cfg) return 2;
    struct tg_daemon *d = calloc(1, sizeof(*d));
    if (!d) return 2;
    d->cfg = *cfg;
    d->listen_sock = TG_SOCK_INVALID;
    d->now = wall_now;
    d->now_ud = NULL;
    d->next_esc_id = 1; /* esc ids are correlation handles: 1-based */
    d->proposal_waiter = -1; /* calloc zero is a VALID client index */
    rng_seed(d);
    for (int i = 0; i < TG_MAX_CLIENTS; i++)
        d->clients[i].sock = TG_SOCK_INVALID;

    /* ---- §3.5 step 1: tdjson loadable → else exit 2 + shopping list ---- */
    char problem[512];
    if (cfg->force_loader_fail) {
        loud_need(d, "tdjson not loadable (stubbed loader failure)");
        free(d);
        return 2;
    }
    if (cfg->ops_override) {
        d->ops = *cfg->ops_override;
    } else if (!tg_ops_fill_dlopen(&d->ops, problem, sizeof(problem))) {
        char why[640];
        snprintf(why, sizeof(why), "%.480s", problem);
        loud_need(d, why);
        free(d);
        return 2;
    }

    /* ---- §3.5 step 2: credentials present → else exit 3, named ---- */
    const char *api_id = cred_or_env(cfg->api_id, "NUMBAT_TG_API_ID");
    const char *api_hash = cred_or_env(cfg->api_hash, "NUMBAT_TG_API_HASH");
    const char *token = cred_or_env(cfg->bot_token, "NUMBAT_TG_TOKEN");
    const char *chat = cred_or_env(cfg->owner_chat, "NUMBAT_TG_CHAT_ID");
    char missing[256] = "";
    if (!api_id || !*api_id)
        strncat(missing, "NUMBAT_TG_API_ID ",
                sizeof(missing) - strlen(missing) - 1);
    if (!api_hash || !*api_hash)
        strncat(missing, "NUMBAT_TG_API_HASH ",
                sizeof(missing) - strlen(missing) - 1);
    if (!token || !*token)
        strncat(missing, "NUMBAT_TG_TOKEN ",
                sizeof(missing) - strlen(missing) - 1);
    if (!chat || !*chat)
        strncat(missing, "NUMBAT_TG_CHAT_ID ",
                sizeof(missing) - strlen(missing) - 1);
    if (missing[0]) {
        char why[512];
        snprintf(why, sizeof(why),
                 "credentials missing: %s(never printed, never ledgered)",
                 missing);
        loud_need(d, why);
        free(d);
        return 3;
    }
    long long api_id_n = strtoll(api_id, NULL, 10);
    if (api_id_n <= 0) {
        loud_need(d, "NUMBAT_TG_API_ID is not a positive integer");
        free(d);
        return 3;
    }
    d->owner_chat = strtoll(chat, NULL, 10);

    const char *sdir =
        cfg->state_dir && *cfg->state_dir ? cfg->state_dir : ".";
    snprintf(d->db_dir, sizeof(d->db_dir), "%s/tdlib-daemon", sdir);
    snprintf(d->ledger_path, sizeof(d->ledger_path), "%s/tg-ledger.jsonl",
             sdir);

    /* ---- transport usable: ONE client for life, driven to Ready ---- */
    d->client = d->ops.create(d->ops.ud);
    if (!d->client) {
        loud_need(d, "td_json_client_create failed");
        free(d);
        return 2;
    }
    send_td(d, tg_build_tdlib_params(api_id_n, api_hash, d->db_dir));
    {
        int key_sent = 0, token_sent = 0, ready = 0;
        time_t deadline = time(NULL) + TG_AUTH_TIMEOUT;
        char why[256] = "";
        while (time(NULL) < deadline) {
            const char *u = d->ops.receive(d->ops.ud, d->client, 1.0);
            if (!u || !*u) continue;
            char type[64];
            if (tg_update_type(u, type, sizeof(type)) != 0) continue;
            if (!strcmp(type, "updateAuthorizationState")) {
                struct json_object *o = json_tokener_parse(u);
                struct json_object *st = NULL;
                const char *s = NULL;
                if (o &&
                    json_object_object_get_ex(o, "authorization_state", &st) &&
                    json_object_is_type(st, json_type_object)) {
                    struct json_object *tv;
                    if (json_object_object_get_ex(st, "@type", &tv) &&
                        json_object_is_type(tv, json_type_string))
                        s = json_object_get_string(tv);
                }
                if (s && !strcmp(s, "authorizationStateReady")) {
                    ready = 1;
                    json_object_put(o);
                    break;
                }
                if (s && !strcmp(s, "authorizationStateWaitEncryptionKey") &&
                    !key_sent) {
                    send_td(d, tg_build_db_key_request());
                    key_sent = 1;
                } else if (s &&
                           (!strcmp(s, "authorizationStateWaitPhoneNumber") ||
                            !strcmp(s, "authorizationStateWaitCode")) &&
                           !token_sent) {
                    send_td(d, tg_build_token_request(token));
                    token_sent = 1;
                } else if (s && (!strcmp(s, "authorizationStateLogOut") ||
                                 !strcmp(s, "authorizationStateClosed") ||
                                 !strcmp(s, "authorizationStateClosing"))) {
                    snprintf(why, sizeof(why), "authorization ended early: %s",
                             s);
                }
                json_object_put(o);
            } else if (!strcmp(type, "error")) {
                struct json_object *o = json_tokener_parse(u);
                struct json_object *v;
                const char *m = NULL;
                if (o && json_object_object_get_ex(o, "message", &v) &&
                    json_object_is_type(v, json_type_string))
                    m = json_object_get_string(v);
                snprintf(why, sizeof(why), "TDLib error during auth: %s",
                         m ? m : "(no message)");
                json_object_put(o);
                break;
            }
        }
        if (!ready) {
            if (!why[0])
                snprintf(why, sizeof(why),
                         "authorization timeout after %d s (check "
                         "NUMBAT_TG_API_ID / API_HASH / TOKEN)",
                         TG_AUTH_TIMEOUT);
            loud_need(d, why);
            d->ops.destroy(d->ops.ud, d->client);
            free(d);
            return 2;
        }
    }

    /* ---- §3.5 step 3: ledger writable + replayable → else exit 4 ---- */
    if (!mkdir_p(sdir)) {
        loud_need(d, "state dir cannot be created (ledger not writable)");
        d->ops.destroy(d->ops.ud, d->client);
        free(d);
        return 4;
    }
    {
        char rerr[512];
        if (replay_ledger(d, rerr, sizeof(rerr)) != 0) {
            loud_need(d, rerr);
            d->ops.destroy(d->ops.ud, d->client);
            free(d);
            return 4;
        }
        FILE *probe = fopen(d->ledger_path, "a");
        if (!probe) {
            char why[512];
            snprintf(why, sizeof(why), "ledger %s not writable",
                     d->ledger_path);
            loud_need(d, why);
            d->ops.destroy(d->ops.ud, d->client);
            free(d);
            return 4;
        }
        fclose(probe);
    }

    if (cfg->skip_socket) {
        *out = d;
        return 0;
    }

    /* ---- §3.5 step 4: socket bind + token file → else exit 5 ---- */
    d->is_tcp = cfg->tcp_host && *cfg->tcp_host && cfg->tcp_port >= 0;
    d->token_required = d->is_tcp || cfg->require_token;
#if defined(_WIN32)
    d->token_required = 1; /* Windows AF_UNIX has no peer credentials */
#endif

    if (!d->is_tcp) {
        if (!cfg->socket_path || !*cfg->socket_path)
            snprintf(d->sock_path, sizeof(d->sock_path), "%s/telegramd.sock",
                     sdir);
        else
            snprintf(d->sock_path, sizeof(d->sock_path), "%s",
                     cfg->socket_path);
    }
    if (cfg->token_file && *cfg->token_file)
        snprintf(d->token_path, sizeof(d->token_path), "%s", cfg->token_file);
    else if (!d->is_tcp)
        snprintf(d->token_path, sizeof(d->token_path), "%s.token",
                 d->sock_path);
    else
        snprintf(d->token_path, sizeof(d->token_path), "%s/telegramd.token",
                 sdir);

    if (cfg->token && *cfg->token)
        snprintf(d->token, sizeof(d->token), "%s", cfg->token);
    else
        gen_token(d);
    {
        FILE *tf = fopen(d->token_path, "w");
        if (!tf) {
            char why[512];
            snprintf(why, sizeof(why), "token file %s not writable",
                     d->token_path);
            loud_need(d, why);
            d->ops.destroy(d->ops.ud, d->client);
            free(d);
            return 5;
        }
        fputs(d->token, tf);
        fputc('\n', tf);
        fclose(tf);
        TG_CHMOD0600(d->token_path);
    }

    char serr[256] = "";
    if (d->is_tcp) {
        d->listen_sock =
            tgsock_tcp_listen(cfg->tcp_host, cfg->tcp_port, serr, sizeof(serr));
        if (d->listen_sock == TG_SOCK_INVALID) {
            char why[512];
            snprintf(why, sizeof(why), "tcp bind failed: %.200s", serr);
            loud_need(d, why);
            d->ops.destroy(d->ops.ud, d->client);
            free(d);
            return 5;
        }
    } else {
        d->listen_sock =
            tgsock_unix_listen(d->sock_path, serr, sizeof(serr));
        if (d->listen_sock == TG_SOCK_INVALID) {
            char why[512];
            snprintf(why, sizeof(why), "socket bind failed: %.200s", serr);
            loud_need(d, why);
            d->ops.destroy(d->ops.ud, d->client);
            free(d);
            return 5;
        }
    }
    *out = d;
    return 0;
}

/* ------------------------------------------------- run / console / free */

int tg_daemon_poll(struct tg_daemon *d, int timeout_ms) {
    if (!d) return -1;
    sweep(d);
    pump_td(d);

    fd_set rd, wr;
    FD_ZERO(&rd);
    FD_ZERO(&wr);
    tg_sock_t maxsock = TG_SOCK_INVALID;
    long long maxn = 0;
    if (d->listen_sock != TG_SOCK_INVALID) {
        FD_SET(d->listen_sock, &rd);
        maxsock = d->listen_sock;
        maxn = (long long)d->listen_sock + 1;
    }
    for (int i = 0; i < TG_MAX_CLIENTS; i++) {
        tg_sock_t s = d->clients[i].sock;
        if (s == TG_SOCK_INVALID) continue;
        FD_SET(s, &rd);
        if (s > maxsock) maxsock = s;
        if ((long long)s + 1 > maxn) maxn = (long long)s + 1;
        if (d->clients[i].out && d->clients[i].out_len) FD_SET(s, &wr);
    }
    struct timeval tv = {timeout_ms / 1000, (timeout_ms % 1000) * 1000};
    int rc = select((int)maxn, &rd, &wr, NULL, &tv);
    if (rc < 0) {
#if !defined(_WIN32)
        if (errno == EINTR) return 0;
#endif
        return 0; /* a transient select error is not fatal to the daemon */
    }
    if (d->listen_sock != TG_SOCK_INVALID &&
        FD_ISSET(d->listen_sock, &rd))
        accept_new(d);
    for (int i = 0; i < TG_MAX_CLIENTS; i++) {
        tg_sock_t s = d->clients[i].sock;
        if (s == TG_SOCK_INVALID) continue;
        if (FD_ISSET(s, &rd)) read_client(d, i);
        if (d->clients[i].sock != TG_SOCK_INVALID && d->clients[i].out_len &&
            FD_ISSET(s, &wr))
            flush_client(d, i);
    }
    return 0;
}

int tg_daemon_console_bind(struct tg_daemon *d, long long chat_id,
                           long long owner_user_id, char *err, size_t cap) {
    if (!d || chat_id <= 0 || owner_user_id <= 0) {
        if (err && cap)
            snprintf(err, cap, "bind needs --bind-chat <chat_id> --owner <user_id>");
        return -1;
    }
    struct tg_bind *b = find_bind(d, chat_id);
    if (!b) {
        if (d->n_binds >= TG_MAX_BINDS) {
            if (err && cap) snprintf(err, cap, "bind table full");
            return -1;
        }
        b = &d->binds[d->n_binds++];
        b->chat_id = chat_id;
    }
    b->owner_user_id = owner_user_id;
    struct json_object *o = json_object_new_object();
    if (o) {
        add_record_base(o, "chat-bind");
        json_object_object_add(o, "chat_id", json_object_new_int64(chat_id));
        json_object_object_add(o, "owner_user_id",
                               json_object_new_int64(owner_user_id));
        json_object_object_add(o, "bound_at",
                               json_object_new_int64((long long)time(NULL)));
        json_object_object_add(o, "bound_by",
                               json_object_new_string("console"));
        if (write_record(d, o) != 0) {
            if (err && cap) snprintf(err, cap, "ledger write failed");
            return -1;
        }
    }
    return 0;
}

int tg_daemon_console_unbind(struct tg_daemon *d, long long chat_id,
                             char *err, size_t cap) {
    if (!d) return -1;
    struct tg_bind *b = find_bind(d, chat_id);
    if (!b) {
        if (err && cap) snprintf(err, cap, "chat %lld is not bound", chat_id);
        return -1;
    }
    *b = d->binds[d->n_binds - 1];
    d->n_binds--;
    struct json_object *o = json_object_new_object();
    if (o) {
        add_record_base(o, "chat-unbind");
        json_object_object_add(o, "chat_id", json_object_new_int64(chat_id));
        json_object_object_add(o, "bound_by",
                               json_object_new_string("console"));
        if (write_record(d, o) != 0 && err && cap)
            snprintf(err, cap, "ledger write failed");
    }
    return 0;
}

void tg_daemon_set_clock(struct tg_daemon *d, long long (*now)(void *ud),
                         void *ud) {
    if (!d) return;
    d->now = now ? now : wall_now;
    d->now_ud = ud;
}

const char *tg_daemon_token(const struct tg_daemon *d) {
    return d ? d->token : "";
}

const char *tg_daemon_token_path(const struct tg_daemon *d) {
    return d ? d->token_path : "";
}

const char *tg_daemon_socket_path(const struct tg_daemon *d) {
    return d ? d->sock_path : "";
}

int tg_daemon_tcp_port(const struct tg_daemon *d) {
    if (!d || !d->is_tcp || d->listen_sock == TG_SOCK_INVALID) return 0;
    return tgsock_local_port(d->listen_sock);
}

int tg_daemon_bound_chat(const struct tg_daemon *d, long long *chat_id,
                         long long *owner_user_id) {
    if (!d || d->n_binds < 1) return 0;
    if (chat_id) *chat_id = d->binds[0].chat_id;
    if (owner_user_id) *owner_user_id = d->binds[0].owner_user_id;
    return 1;
}

void tg_daemon_free(struct tg_daemon *d) {
    if (!d) return;
    for (int i = 0; i < TG_MAX_CLIENTS; i++)
        if (d->clients[i].sock != TG_SOCK_INVALID) drop_client(d, i);
    if (d->listen_sock != TG_SOCK_INVALID) {
        tgsock_close(d->listen_sock);
        if (!d->is_tcp && d->sock_path[0]) remove(d->sock_path);
    }
    if (d->client) {
        send_td(d, tg_build_close_request()); /* graceful close, then drain */
        for (int i = 0; i < 4; i++) {
            const char *u = d->ops.receive(d->ops.ud, d->client, 0.2);
            if (u && strstr(u, "authorizationStateClosed")) break;
        }
        d->ops.destroy(d->ops.ud, d->client);
    }
    free(d);
}
