/* test_c_vectors.c — SPEC-38 M5, the C-CLIENT leg: prove this kernel
 * independently reproduces Python-sealed protocol envelopes byte-for-byte.
 *
 * The oracle is qa/numbat-protocol/c-vectors.jsonl (Python-sealed, committed
 * there; the single source of truth — C NEVER regenerates it). A
 * byte-identical copy ships as fixtures/c-vectors.jsonl and is what this
 * binary reads (selftest.sh cmp-checks the copy against the oracle and
 * FAILS on drift, so the fixture cannot rot silently).
 *
 * For every pinned vector this test:
 *   1. re-serializes the envelope minus its signature into the canonical
 *      bytes (sorted keys, compact separators, non-ASCII raw, Python
 *      shortest-repr floats) and requires BYTE equality with the vector's
 *      canonical_json — the unicode + float-formatting tripwires;
 *   2. recomputes envelope_hash = sha256(canonical bytes) via sha256.c;
 *   3. recomputes signature = sha256(canonical bytes || key_bytes) — the
 *      exact scheme protocol.py sign()/verify() use (plain keyed sha256,
 *      NOT HMAC; key = the raw utf-8 bytes of the family key, hex in the
 *      vector file, never on the wire);
 *   4. flips one body byte -> hash AND signature must both mismatch;
 *   5. re-signs with the OTHER family's published key -> mismatch (the
 *      control-no-authority / bad-signature refusal semantics);
 *   6. round-trips: the sealed envelope goes over the wire exactly the way
 *      the spec's gate names it — a flat HTTP/1.1 POST /v1/messages on
 *      loopback (the transport d1decider.c speaks over libcurl; here via
 *      the kernel's own tgsock shim, since the MinGW toolchain ships no
 *      libcurl) to a stub receiver that re-parses what arrived, rebuilds
 *      the canonical bytes from THOSE bytes alone, re-verifies hash +
 *      signature, and answers 202 {"ok":true,...} per SPEC-38 §3.2.
 *
 * Canonical-JSON parity notes (both external consults + CPython source):
 * - keys sort bytewise over UTF-8, which IS code-point order (validated);
 *   json-c object iteration order is never trusted — we sort ourselves;
 * - string escaping per CPython py_encode_basestring (ensure_ascii=False):
 *   only ", \ and <0x20 (named \b \t \n \f \r, others \u00xx lowercase);
 * - floats: shortest round-trip digits are found with %.*e (prec 1..17,
 *   %.*e prec = significant digits - 1) + a BIT-exact strtod compare
 *   (memcmp on the uint64 patterns, so -0.0 stays -0.0), then laid out in
 *   Python repr style: positional iff -3 <= decpt <= 16, else exponential
 *   'e%+03d'; integral positional values gain ".0" (repr(1e16)='1e+16',
 *   repr(1e15)='1000000000000000.0'); the CRT never writes the final form;
 * - the platform printf/strtod can only make this LOUDER (a wrong shortest
 *   search fails the byte compare) — the committed vectors are the tripwire,
 *   so a formatting divergence can never pass silently;
 * - ints print %lld (json-c hands ints already narrowed to int64); a
 *   token beyond int64 would arrive as a double and fail the byte compare
 *   loudly, which is the honest outcome for this schema;
 * - __USE_MINGW_ANSI_STDIO pins printf semantics on MinGW; setlocale is
 *   never called away from "C".
 *
 * Build (selftest.sh / build_windows.sh):
 *   gcc -O2 -Wall -o test_c_vectors test_c_vectors.c sha256.c tgsock.c \
 *       [-I vendor/jsonc/include] -ljson-c [-L vendor/jsonc/lib] [-lws2_32]
 * Exit 0 all green; 1 any FAIL; 0 with a printed SKIP when the fixture is
 * absent (never a silent pass). Offline: loopback sockets only.
 */
#define __USE_MINGW_ANSI_STDIO 1

#include <ctype.h>
#include <locale.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <json-c/json.h>

#include "sha256.h"
#include "tgsock.h"

#define DEFAULT_VECTORS "fixtures/c-vectors.jsonl"
#define HTTP_TIMEOUT_S 5

/* --- growable byte buffer --------------------------------------------------- */

typedef struct {
    char *data;
    size_t len, cap;
    int oom;
} Buf;

static void buf_init(Buf *b) {
    b->cap = 512;
    b->len = 0;
    b->oom = 0;
    b->data = malloc(b->cap);
    if (b->data) b->data[0] = '\0';
    else b->oom = 1;
}

static void buf_put(Buf *b, const char *s, size_t n) {
    if (b->oom) return;
    if (b->len + n + 1 > b->cap) {
        size_t cap = b->cap;
        while (cap < b->len + n + 1) cap *= 2;
        char *p = realloc(b->data, cap);
        if (!p) {
            b->oom = 1;
            return;
        }
        b->data = p;
        b->cap = cap;
    }
    memcpy(b->data + b->len, s, n);
    b->len += n;
    b->data[b->len] = '\0';
}

static void buf_puts(Buf *b, const char *s) { buf_put(b, s, strlen(s)); }

/* --- canonical JSON, CPython-json.dumps(sort_keys, ensure_ascii=False) ------ */

/* CPython py_encode_basestring with ensure_ascii=False: escape only
 * double-quote, backslash and <0x20 (\b \t \n \f \r named, the rest
 * \u00xx lowercase hex). Everything >= 0x20 — DEL included, every
 * non-ASCII byte — travels RAW. */
static void canon_string(Buf *out, const char *s) {
    buf_puts(out, "\"");
    for (const unsigned char *p = (const unsigned char *)s; *p; p++) {
        unsigned char c = *p;
        switch (c) {
        case '"': buf_puts(out, "\\\""); break;
        case '\\': buf_puts(out, "\\\\"); break;
        case '\b': buf_puts(out, "\\b"); break;
        case '\t': buf_puts(out, "\\t"); break;
        case '\n': buf_puts(out, "\\n"); break;
        case '\f': buf_puts(out, "\\f"); break;
        case '\r': buf_puts(out, "\\r"); break;
        default:
            if (c < 0x20) {
                char esc[8];
                snprintf(esc, sizeof(esc), "\\u%04x", (unsigned)c);
                buf_puts(out, esc);
            } else {
                buf_put(out, (const char *)p, 1);
            }
        }
    }
    buf_puts(out, "\"");
}

/* Python repr(float) layout over the shortest round-trip digits. Returns 0
 * ok, -1 on a value the protocol never carries (non-finite) or a platform
 * that cannot round-trip (never happens for sane CRTs; loud either way). */
static int py_repr_double(Buf *out, double v) {
    if (!isfinite(v)) return -1;
    char tmp[64];
    int found = 0;
    for (int prec = 1; prec <= 17 && !found; prec++) {
        snprintf(tmp, sizeof(tmp), "%.*e", prec - 1, v);
        double back = strtod(tmp, NULL);
        uint64_t a, b;
        memcpy(&a, &v, sizeof(a));
        memcpy(&b, &back, sizeof(b));
        if (a == b) found = 1; /* bit-exact, so -0.0 never masquerades as 0.0 */
    }
    if (!found) return -1;

    /* dissect "%.*e" output: [-]D[.DD]e±XX */
    const char *p = tmp;
    int neg = (*p == '-');
    if (neg) p++;
    char digits[32];
    int ndig = 0;
    while (isdigit((unsigned char)*p) && ndig < (int)sizeof(digits) - 1)
        digits[ndig++] = *p++;
    if (*p == '.') {
        p++;
        while (isdigit((unsigned char)*p) && ndig < (int)sizeof(digits) - 1)
            digits[ndig++] = *p++;
    }
    long exp10 = 0;
    if (*p == 'e' || *p == 'E') exp10 = strtol(p + 1, NULL, 10);
    while (ndig > 1 && digits[ndig - 1] == '0') ndig--; /* shortest digits */
    long decpt = exp10 + 1; /* value = 0.<digits> * 10^decpt */

    if (neg) buf_puts(out, "-");
    if (decpt > 16 || decpt < -3) {
        /* Python exponential: d[.ddd]e±XX (sign always, >= 2 digits) */
        buf_put(out, digits, 1);
        if (ndig > 1) {
            buf_puts(out, ".");
            buf_put(out, digits + 1, (size_t)(ndig - 1));
        }
        long e = decpt - 1;
        char tail[16];
        snprintf(tail, sizeof(tail), "e%c%02ld", e < 0 ? '-' : '+',
                 e < 0 ? -e : e);
        buf_puts(out, tail);
    } else if (decpt <= 0) {
        buf_puts(out, "0.");
        for (long i = 0; i < -decpt; i++) buf_puts(out, "0");
        buf_put(out, digits, (size_t)ndig);
    } else if (ndig <= decpt) {
        buf_put(out, digits, (size_t)ndig);
        for (long i = ndig; i < decpt; i++) buf_puts(out, "0");
        buf_puts(out, ".0"); /* integral float keeps its .0 */
    } else {
        buf_put(out, digits, (size_t)decpt);
        buf_puts(out, ".");
        buf_put(out, digits + decpt, (size_t)(ndig - decpt));
    }
    return 0;
}

/* object keys sort bytewise over UTF-8 == CPython code-point order
 * (UTF-8's lexicographic byte order preserves scalar-value order) */
typedef struct {
    const char *key;
    struct json_object *val;
} KV;

static int kv_cmp(const void *a, const void *b) {
    return strcmp(((const KV *)a)->key, ((const KV *)b)->key);
}

/* Serialize one value; `skip` (when non-NULL) drops that key at the TOP
 * object level only — the hash/signature body is the envelope minus its
 * signature field. */
static int canon_value(Buf *out, struct json_object *v, const char *skip);

static int canon_object(Buf *out, struct json_object *obj, const char *skip) {
    KV *kvs = NULL;
    size_t n = 0, cap = 0;
    json_object_object_foreach(obj, key, val) {
        if (skip && strcmp(key, skip) == 0) continue;
        if (n == cap) {
            cap = cap ? cap * 2 : 8;
            KV *p = realloc(kvs, cap * sizeof(KV));
            if (!p) {
                free(kvs);
                return -1;
            }
            kvs = p;
        }
        kvs[n].key = key;
        kvs[n].val = val;
        n++;
    }
    qsort(kvs, n, sizeof(KV), kv_cmp);
    buf_puts(out, "{");
    for (size_t i = 0; i < n; i++) {
        if (i) buf_puts(out, ",");
        canon_string(out, kvs[i].key);
        buf_puts(out, ":");
        if (canon_value(out, kvs[i].val, NULL) != 0) {
            free(kvs);
            return -1;
        }
    }
    buf_puts(out, "}");
    free(kvs);
    return 0;
}

static int canon_value(Buf *out, struct json_object *v, const char *skip) {
    /* json-c represents JSON null as a literal NULL pointer
     * (json_object_new_null() returns NULL) — so NULL here means null */
    if (!v) {
        buf_puts(out, "null");
        return 0;
    }
    switch (json_object_get_type(v)) {
    case json_type_null:
        buf_puts(out, "null");
        return 0;
    case json_type_boolean:
        buf_puts(out, json_object_get_boolean(v) ? "true" : "false");
        return 0;
    case json_type_int: {
        char num[32];
        snprintf(num, sizeof(num), "%lld",
                 (long long)json_object_get_int64(v));
        buf_puts(out, num);
        return 0;
    }
    case json_type_double:
        return py_repr_double(out, json_object_get_double(v));
    case json_type_string: {
        const char *s = json_object_get_string(v);
        /* a string holding an escaped NUL ( ) cannot round-trip
         * through the char* API — the length guard makes that a LOUD
         * failure, never a silent byte divergence */
        if (strlen(s) != (size_t)json_object_get_string_len(v)) return -1;
        canon_string(out, s);
        return 0;
    }
    case json_type_object:
        return canon_object(out, v, skip);
    case json_type_array: {
        size_t n = json_object_array_length(v);
        buf_puts(out, "[");
        for (size_t i = 0; i < n; i++) {
            if (i) buf_puts(out, ",");
            if (canon_value(out, json_object_array_get_idx(v, i), NULL) != 0)
                return -1;
        }
        buf_puts(out, "]");
        return 0;
    }
    default:
        return -1;
    }
}

/* canonical body bytes of an envelope: the object minus its signature */
static int canon_body(Buf *out, struct json_object *env) {
    out->len = 0;
    if (out->data) out->data[0] = '\0';
    return canon_value(out, env, "signature");
}

/* --- strict JSON reading (fail loud on anything CPython would reject) ------- */

static struct json_object *strict_parse(const char *s, size_t len) {
    struct json_tokener *tok = json_tokener_new_ex(128);
    if (!tok) return NULL;
    json_tokener_set_flags(tok, JSON_TOKENER_STRICT | JSON_TOKENER_VALIDATE_UTF8);
    struct json_object *obj =
        json_tokener_parse_ex(tok, s, (int)len);
    enum json_tokener_error err = json_tokener_get_error(tok);
    size_t used = json_tokener_get_parse_end(tok);
    json_tokener_free(tok);
    if (err != json_tokener_success || used != len) {
        if (obj) json_object_put(obj);
        return NULL;
    }
    return obj;
}

static struct json_object *jget(struct json_object *o, const char *k) {
    struct json_object *v = NULL;
    if (!o || !json_object_object_get_ex(o, k, &v)) return NULL;
    return v;
}

static int hex_eq(const char *a, const char *b) {
    return a && b && strlen(a) == 64 && strlen(b) == 64 &&
           strncasecmp(a, b, 64) == 0;
}

static int unhex_byte(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

static int key_from_hex(const char *hex, unsigned char *out, size_t cap) {
    size_t n = strlen(hex);
    if (n == 0 || n / 2 > cap) return -1;
    for (size_t i = 0; i < n / 2; i++) {
        int hi = unhex_byte(hex[2 * i]), lo = unhex_byte(hex[2 * i + 1]);
        if (hi < 0 || lo < 0) return -1;
        out[i] = (unsigned char)((hi << 4) | lo);
    }
    return (int)(n / 2);
}

/* signature scheme replicated from protocol.py sign()/verify():
 * signature = sha256_hex(canonical body bytes || key bytes) — a plain
 * keyed sha256, NOT HMAC. verify = recompute + compare (constant-time in
 * Python via secrets.compare_digest; a test memcmp is equivalent here). */
static void sign_body(const unsigned char *body, size_t blen,
                      const unsigned char *key, size_t klen, char *out65) {
    unsigned char *m = malloc(blen + klen);
    if (!m) {
        out65[0] = '\0';
        return;
    }
    memcpy(m, body, blen);
    memcpy(m + blen, key, klen);
    sha256_hex(m, blen + klen, out65);
    free(m);
}

/* --- the loopback wire leg: POST /v1/messages to a stub receiver ------------ */

typedef struct {
    const unsigned char *key;
    size_t klen;
    const char *expect_hash;   /* the vector's envelope_hash */
    const char *expect_canon;  /* the vector's canonical bytes */
    size_t canon_len;
    int verified;              /* receiver re-derived + re-verified */
    char message_id[80];
    char hash[65];
} Receiver;

static int recv_verify_envelope(const char *body, size_t blen, Receiver *rc) {
    struct json_object *env = strict_parse(body, blen);
    if (!env || !json_object_is_type(env, json_type_object)) {
        if (env) json_object_put(env);
        return -1;
    }
    struct json_object *mid = jget(env, "message_id");
    struct json_object *sig = jget(env, "signature");
    if (!mid || !sig) {
        json_object_put(env);
        return -1;
    }
    snprintf(rc->message_id, sizeof(rc->message_id), "%s",
             json_object_get_string(mid));

    Buf canon;
    buf_init(&canon);
    int bad = canon_body(&canon, env) != 0;
    char hash[65] = "", mac[65] = "";
    if (!bad) {
        sha256_hex((const unsigned char *)canon.data, canon.len, hash);
        sign_body((const unsigned char *)canon.data, canon.len, rc->key,
                  rc->klen, mac);
        /* the canonical bytes rebuilt from the WIRE bytes must equal the
         * oracle's — the sealed bytes survived the transport untouched */
        if (canon.len != rc->canon_len ||
            memcmp(canon.data, rc->expect_canon, canon.len) != 0)
            bad = 1;
        if (!hex_eq(hash, rc->expect_hash) || !hex_eq(mac, json_object_get_string(sig)))
            bad = 1;
    }
    free(canon.data);
    snprintf(rc->hash, sizeof(rc->hash), "%s", hash);
    json_object_put(env);
    return bad ? -1 : 0;
}

/* one recv: accumulate until headers + Content-Length body are complete */
typedef struct {
    char *data;
    size_t len, cap, want;
    int header_done;
} HttpBuf;

static int http_feed(HttpBuf *h, const char *chunk, size_t n) {
    if (h->len + n + 1 > h->cap) {
        size_t cap = h->cap ? h->cap : 1024;
        while (cap < h->len + n + 1) cap *= 2;
        char *p = realloc(h->data, cap);
        if (!p) return -1;
        h->data = p;
        h->cap = cap;
    }
    memcpy(h->data + h->len, chunk, n);
    h->len += n;
    h->data[h->len] = '\0';
    if (!h->header_done) {
        char *hdr_end = strstr(h->data, "\r\n\r\n");
        if (hdr_end) {
            h->header_done = 1;
            /* our own client/receiver always spell the header this way */
            const char *cl = strstr(h->data, "Content-Length:");
            h->want = cl ? (size_t)strtoul(cl + 15, NULL, 10) : 0;
            h->want += (size_t)(hdr_end - h->data) + 4;
        }
    }
    return 0;
}

static int http_complete(const HttpBuf *h) {
    return h->header_done && h->len >= h->want;
}

static int socket_rcv_timeout(tg_sock_t s, long ms) {
#ifdef _WIN32
    DWORD t = (DWORD)ms;
    return setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, (const char *)&t,
                      sizeof(t)) == 0 ? 0 : -1;
#else
    struct timeval tv = {ms / 1000, (ms % 1000) * 1000};
    return setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv)) == 0 ? 0 : -1;
#endif
}

/* The whole loopback conversation for one vector: client POSTs the sealed
 * envelope, the stub receiver re-verifies and answers 202. Runs in ONE
 * process over tgsock: the request fits the socket buffers, so a select()
 * loop can play server, then the client reads the answer. */
static int roundtrip_vector(Buf *envelope_json, Receiver *rc,
                            int *client_status, char *resp_hash, size_t rhcap,
                            char *err, size_t errcap) {
    tg_sock_t listener = TG_SOCK_INVALID, cli = TG_SOCK_INVALID, conn = TG_SOCK_INVALID;
    int ok = 0;
    char req[16384];
    int req_len = snprintf(
        req, sizeof(req),
        "POST /v1/messages HTTP/1.1\r\n"
        "Host: 127.0.0.1\r\n"
        "Content-Type: application/json\r\n"
        "Content-Length: %zu\r\n"
        "Connection: close\r\n\r\n",
        envelope_json->len);

    char port_err[128] = "";
    listener = tgsock_tcp_listen("127.0.0.1", 0, port_err, sizeof(port_err));
    if (listener == TG_SOCK_INVALID) {
        snprintf(err, errcap, "loopback listen failed: %s", port_err);
        goto out;
    }
    int port = tgsock_local_port(listener);
    if (port <= 0) {
        snprintf(err, errcap, "loopback ephemeral port unknown");
        goto out;
    }
    cli = tgsock_tcp_connect("127.0.0.1", port, port_err, sizeof(port_err));
    if (cli == TG_SOCK_INVALID) {
        snprintf(err, errcap, "loopback connect failed: %s", port_err);
        goto out;
    }
    socket_rcv_timeout(cli, HTTP_TIMEOUT_S * 1000L);
    if (tgsock_send_all(cli, req, (size_t)req_len) != 0 ||
        tgsock_send_all(cli, envelope_json->data, envelope_json->len) != 0) {
        snprintf(err, errcap, "client POST failed");
        goto out;
    }

    /* server side */
    {
        HttpBuf hreq = {0};
        char chunk[2048];
        int served = 0;
        for (int spin = 0; spin < 2000 && !served; spin++) {
            fd_set rfds;
            FD_ZERO(&rfds);
            FD_SET(listener, &rfds);
            tg_sock_t maxfd = listener;
            if (conn != TG_SOCK_INVALID) {
                FD_SET(conn, &rfds);
                if ((int)conn > (int)maxfd) maxfd = conn;
            }
            struct timeval tv = {HTTP_TIMEOUT_S, 0};
            int rdy = select((int)maxfd + 1, &rfds, NULL, NULL, &tv);
            if (rdy <= 0) break; /* timeout */
            if (conn == TG_SOCK_INVALID && FD_ISSET(listener, &rfds)) {
                conn = accept(listener, NULL, NULL);
                if (conn == TG_SOCK_INVALID) break;
                socket_rcv_timeout(conn, HTTP_TIMEOUT_S * 1000L);
                continue;
            }
            if (conn != TG_SOCK_INVALID && FD_ISSET(conn, &rfds)) {
                int n = tgsock_recv_some(conn, chunk, sizeof(chunk));
                if (n > 0) {
                    http_feed(&hreq, chunk, (size_t)n);
                    if (http_complete(&hreq)) {
                        const char *body_at =
                            strstr(hreq.data, "\r\n\r\n");
                        size_t header_len =
                            body_at ? (size_t)(body_at - hreq.data) + 4 : 0;
                        int path_ok = strncmp(hreq.data,
                                              "POST /v1/messages HTTP/1.1",
                                              26) == 0;
                        int verified = path_ok &&
                                       recv_verify_envelope(
                                           hreq.data + header_len,
                                           hreq.len - header_len, rc) == 0;
                        char resp_body[512];
                        int rb = snprintf(
                            resp_body, sizeof(resp_body),
                            "{\"ok\":%s,\"duplicate\":false,"
                            "\"message_id\":\"%s\",\"envelope_hash\":\"%s\""
                            ",\"task_id\":null,\"queued\":false}",
                            verified ? "true" : "false", rc->message_id,
                            rc->hash);
                        char head[256];
                        int hh = snprintf(
                            head, sizeof(head),
                            "HTTP/1.1 %s\r\n"
                            "Content-Type: application/json\r\n"
                            "Content-Length: %d\r\n"
                            "Connection: close\r\n\r\n",
                            verified ? "202 Accepted" : "400 Bad Request", rb);
                        if (tgsock_send_all(conn, head, (size_t)hh) == 0 &&
                            tgsock_send_all(conn, resp_body, (size_t)rb) == 0)
                            served = 1;
                    }
                } else if (n == -2) {
                    break;
                }
            }
        }
        free(hreq.data);
        if (!served) {
            snprintf(err, errcap, "receiver never completed the exchange");
            goto out;
        }
    }

    /* client side reads the answer */
    {
        HttpBuf hresp = {0};
        char chunk[2048];
        for (int spin = 0; spin < 2000 && !http_complete(&hresp); spin++) {
            int n = tgsock_recv_some(cli, chunk, sizeof(chunk));
            if (n > 0) {
                http_feed(&hresp, chunk, (size_t)n);
            } else if (n == 0) {
                break; /* Connection: close EOF */
            } else if (n == -2) {
                break; /* hard error or recv timeout */
            }
        }
        if (!hresp.header_done) {
            snprintf(err, errcap, "no HTTP answer from the receiver");
            free(hresp.data);
            goto out;
        }
        *client_status = atoi(hresp.data + 9); /* "HTTP/1.1 NNN ..." */
        char *body_at = strstr(hresp.data, "\r\n\r\n");
        if (body_at) {
            body_at += 4;
            struct json_object *reply = strict_parse(body_at, hresp.len - (size_t)(body_at - hresp.data));
            struct json_object *okv = jget(reply, "ok");
            struct json_object *ev = jget(reply, "envelope_hash");
            if (reply && okv && json_object_get_boolean(okv) && ev) {
                snprintf(resp_hash, rhcap, "%s", json_object_get_string(ev));
                ok = 1;
            }
            if (reply) json_object_put(reply);
        }
        free(hresp.data);
        if (!ok) snprintf(err, errcap, "reply was not 202 ok:true");
    }

out:
    if (conn != TG_SOCK_INVALID) tgsock_close(conn);
    if (cli != TG_SOCK_INVALID) tgsock_close(cli);
    if (listener != TG_SOCK_INVALID) tgsock_close(listener);
    return ok;
}

/* --- the test body ----------------------------------------------------------- */

static int g_pass = 0, g_fail = 0;

static void check(int ok, const char *what) {
    if (ok) {
        g_pass++;
        printf("PASS  %s\n", what);
    } else {
        g_fail++;
        printf("FAIL  %s\n", what);
    }
}

int main(int argc, char **argv) {
    setlocale(LC_ALL, "C"); /* the decimal point stays '.', always */
    const char *path = argc > 1 ? argv[1] : DEFAULT_VECTORS;

    /* binary read — never text mode (^Z / CRLF would corrupt the oracle) */
    FILE *f = fopen(path, "rb");
    if (!f) {
        printf("SKIP: %s absent — the Python-sealed c-vectors oracle is not "
               "staged; the C M5 leg did NOT run (copy "
               "qa/numbat-protocol/c-vectors.jsonl here; it is the single "
               "source of truth and is never regenerated from C)\n", path);
        return 0;
    }
    fseek(f, 0, SEEK_END);
    long fsz = ftell(f);
    fseek(f, 0, SEEK_SET);
    if (fsz <= 0) {
        fclose(f);
        printf("FAIL  c-vectors: fixture %s is empty\n", path);
        return 1;
    }
    char *text = malloc((size_t)fsz + 1);
    if (!text) {
        fclose(f);
        return 1;
    }
    size_t tlen = fread(text, 1, (size_t)fsz, f);
    fclose(f);
    text[tlen] = '\0';

    /* split into JSONL lines, parse each strictly */
    struct json_object **vecs = NULL;
    char **names = NULL;
    const char **keyhexs = NULL;
    const char **fams = NULL;
    int nvec = 0, cap = 4;
    vecs = calloc((size_t)cap, sizeof(*vecs));
    names = calloc((size_t)cap, sizeof(*names));
    keyhexs = calloc((size_t)cap, sizeof(*keyhexs));
    fams = calloc((size_t)cap, sizeof(*fams));
    int parse_fail = 0;

    size_t off = 0;
    while (off < tlen) {
        size_t eol = off;
        while (eol < tlen && text[eol] != '\n') eol++;
        char *line = text + off;
        size_t llen = eol - off;
        off = eol + 1;
        while (llen && (line[llen - 1] == '\r')) llen--;
        while (llen && isspace((unsigned char)*line)) {
            line++;
            llen--;
        }
        if (!llen) continue;
        struct json_object *v = strict_parse(line, llen);
        if (!v || !json_object_is_type(v, json_type_object)) {
            parse_fail = 1;
            printf("FAIL  c-vectors: a fixture line is not strict JSON\n");
            break;
        }
        struct json_object *nv = jget(v, "name");
        struct json_object *kv = jget(v, "key_hex");
        struct json_object *fv = jget(v, "key_family");
        if (!nv || !kv || !fv) {
            parse_fail = 1;
            printf("FAIL  c-vectors: a fixture line lacks name/key_hex/"
                   "key_family\n");
            json_object_put(v);
            break;
        }
        if (nvec == cap) {
            cap *= 2;
            vecs = realloc(vecs, (size_t)cap * sizeof(*vecs));
            names = realloc(names, (size_t)cap * sizeof(*names));
            keyhexs = realloc(keyhexs, (size_t)cap * sizeof(*keyhexs));
            fams = realloc(fams, (size_t)cap * sizeof(*fams));
        }
        vecs[nvec] = v;
        names[nvec] = (char *)json_object_get_string(nv);
        keyhexs[nvec] = json_object_get_string(kv);
        fams[nvec] = json_object_get_string(fv);
        nvec++;
    }

    check(!parse_fail && nvec > 0, "c-vectors: fixture parsed (strict JSON, "
          "one sealed envelope per line)");
    if (parse_fail || nvec == 0) return 1;
    printf("      (%d vectors: %s%s%s)\n", nvec, names[0],
           nvec > 1 ? ", " : "", nvec > 1 ? names[1] : "");

    int have_offer = 0, have_quarantine = 0;
    for (int i = 0; i < nvec; i++) {
        if (strcmp(names[i], "task.offer.sealed") == 0) have_offer = 1;
        if (strcmp(names[i], "agent.quarantine.sealed") == 0) have_quarantine = 1;
    }
    check(have_offer && have_quarantine,
          "c-vectors: both key families pinned (task.offer + agent.quarantine)");

    /* the wire leg runs over the kernel's own socket shim (WSAStartup on
     * Windows happens here); loopback 127.0.0.1 only — the tests stay
     * offline */
    int socked = tgsock_init() == 0;
    if (!socked)
        printf("FAIL  c-vectors: tgsock_init failed — the wire leg cannot run\n");

    /* per-vector proof */
    for (int i = 0; i < nvec; i++) {
        struct json_object *v = vecs[i];
        struct json_object *env = jget(v, "envelope");
        struct json_object *cj = jget(v, "canonical_json");
        struct json_object *eh = jget(v, "envelope_hash");
        struct json_object *sg = jget(v, "signature");
        struct json_object *esig = jget(env, "signature");
        if (!env || !cj || !eh || !sg || !esig) {
            char what[128];
            snprintf(what, sizeof(what),
                     "%s: fixture missing envelope/canonical_json/"
                     "envelope_hash/signature", names[i]);
            check(0, what);
            continue;
        }
        unsigned char key[256];
        int klen = key_from_hex(keyhexs[i], key, sizeof(key));
        if (klen <= 0) {
            char what[128];
            snprintf(what, sizeof(what), "%s: key_hex unreadable", names[i]);
            check(0, what);
            continue;
        }

        Buf canon;
        buf_init(&canon);
        Buf oracle;
        buf_init(&oracle);
        const char *ocs = json_object_get_string(cj);
        buf_put(&oracle, ocs, strlen(ocs)); /* json-c already decoded \uXXXX */

        int co = canon_body(&canon, env);
        int bytes_ok = co == 0 && !canon.oom && !oracle.oom &&
                       canon.len == oracle.len &&
                       memcmp(canon.data, oracle.data, canon.len) == 0;
        char what[160];
        snprintf(what, sizeof(what),
                 "%s: canonical bytes byte-identical (%zu bytes, raw "
                 "unicode, shortest-repr floats)", names[i], canon.len);
        check(bytes_ok, what);

        char hash[65] = "", mac[65] = "";
        if (co == 0) {
            sha256_hex((const unsigned char *)canon.data, canon.len, hash);
            sign_body((const unsigned char *)canon.data, canon.len, key,
                      (size_t)klen, mac);
        }
        snprintf(what, sizeof(what), "%s: envelope_hash recomputed = %.16s...",
                 names[i], hash);
        check(co == 0 && hex_eq(hash, json_object_get_string(eh)), what);

        snprintf(what, sizeof(what),
                 "%s: signature = sha256(body||key) recomputed (protocol.py "
                 "sign scheme)", names[i]);
        check(co == 0 && hex_eq(mac, json_object_get_string(sg)) &&
                  hex_eq(mac, json_object_get_string(esig)),
              what);

        /* one-byte tamper must break BOTH the hash and the signature */
        int tamper_ok = 0;
        if (co == 0 && canon.len > 2) {
            Buf t;
            buf_init(&t);
            buf_put(&t, canon.data, canon.len);
            t.data[t.len / 2] = (char)(t.data[t.len / 2] ^ 0x01);
            char th[65], tm[65];
            sha256_hex((const unsigned char *)t.data, t.len, th);
            sign_body((const unsigned char *)t.data, t.len, key,
                      (size_t)klen, tm);
            tamper_ok = !hex_eq(th, hash) && !hex_eq(tm, mac);
            free(t.data);
        }
        snprintf(what, sizeof(what),
                 "%s: one-byte tamper breaks hash AND signature", names[i]);
        check(tamper_ok, what);

        /* the other family's key must NOT verify */
        int wrong_ok = 0, wlen = 0;
        unsigned char wkey[256];
        int other = (nvec > 1) ? (i == 0 ? 1 : 0) : -1;
        if (other >= 0) {
            wlen = key_from_hex(keyhexs[other], wkey, sizeof(wkey));
        }
        if (wlen <= 0 && klen > 0) {
            /* degenerate single-vector file: derive a different key */
            for (int j = 0; j < klen; j++) wkey[j] = (unsigned char)(key[j] ^ 0x5A);
            wlen = klen;
        }
        if (co == 0 && wlen > 0) {
            char wm[65];
            sign_body((const unsigned char *)canon.data, canon.len, wkey,
                      (size_t)wlen, wm);
            wrong_ok = !hex_eq(wm, mac);
        }
        snprintf(what, sizeof(what),
                 "%s: wrong-family key rejected (%s)", names[i],
                 other >= 0 ? fams[other] : "derived");
        check(wrong_ok, what);

        /* the M5 gate: the sealed envelope round-trips the wire */
        if (co == 0 && bytes_ok && socked) {
            Buf wire;
            buf_init(&wire);
            canon_value(&wire, env, NULL); /* full envelope, signature in */
            Receiver rc;
            memset(&rc, 0, sizeof(rc));
            rc.key = key;
            rc.klen = (size_t)klen;
            rc.expect_hash = json_object_get_string(eh);
            rc.expect_canon = canon.data;
            rc.canon_len = canon.len;
            int status = 0;
            char rh[65] = "", err[160] = "";
            int rt = roundtrip_vector(&wire, &rc, &status, rh, sizeof(rh),
                                      err, sizeof(err));
            snprintf(what, sizeof(what),
                     "%s: wire round-trip POST /v1/messages -> %d, receiver "
                     "re-verified in C (%s)", names[i], status,
                     rt ? "ok" : err);
            check(rt && status == 202 && hex_eq(rh, hash), what);
            free(wire.data);
        } else {
            snprintf(what, sizeof(what),
                     "%s: wire round-trip skipped (canonical bytes already "
                     "wrong)", names[i]);
            check(0, what);
        }

        free(canon.data);
        free(oracle.data);
    }

    for (int i = 0; i < nvec; i++) json_object_put(vecs[i]);
    if (socked) tgsock_done();
    free(vecs);
    free(names);
    free(keyhexs);
    free(fams);
    free(text);

    printf("---\n%d passed, %d failed\n", g_pass, g_fail);
    return g_fail ? 1 : 0;
}
