/* telegram.c — the Telegram escalation organ for the Numbat OS kernel.
 *
 * TDLib's official tdjson C interface (https://core.telegram.org/tdlib):
 *   td_json_client_create()  -> void*
 *   td_json_client_send(client, const char*)
 *   td_json_client_receive(client, double timeout) -> const char* (owned by
 *       TDLib, valid only until the next receive/execute — parse immediately)
 *   td_json_client_execute(client, const char*) -> const char* (unused here)
 *   td_json_client_destroy(client)
 *
 * Wire facts of the tdjson JSON serialization (per TDLib docs): int64 fields
 * are JSON strings (query_id), int53/int32 fields are JSON numbers (chat_id,
 * api_id, message ids), and bytes fields are base64-encoded strings
 * (keyboardButtonCallback data — hence the tiny b64 encoder below).
 *
 * Fail-closed law: missing library, missing credentials, auth error,
 * sendMessage error, or silence at timeout — every one of them returns 0
 * (DENY). The organ never approves by accident.
 */
#define _POSIX_C_SOURCE 200809L

#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include <json-c/json.h>

#if defined(_WIN32)
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
typedef HMODULE tg_lib_t;
static tg_lib_t tg_open(const char *path) {
    return LoadLibraryA(path);
}
static void *tg_sym(tg_lib_t h, const char *name) {
    return (void *)GetProcAddress(h, name);
}
static void tg_close(tg_lib_t h) {
    if (h) FreeLibrary(h);
}
static const char *tg_err(void) {
    return "LoadLibrary failed (is tdjson.dll — and its DLL deps — on PATH?)";
}
#else
#include <dlfcn.h>
typedef void *tg_lib_t;
static tg_lib_t tg_open(const char *path) {
    return dlopen(path, RTLD_NOW | RTLD_LOCAL);
}
static void *tg_sym(tg_lib_t h, const char *name) {
    return dlsym(h, name);
}
static void tg_close(tg_lib_t h) {
    if (h) dlclose(h);
}
static const char *tg_err(void) {
    return dlerror();
}
#endif

#include "telegram.h"

/* tdjson entry points — all five official functions resolved via dlsym;
 * td_json_client_execute is resolved for completeness but never called
 * (nothing in this organ needs a synchronous request). */
typedef void *(*td_create_t)(void);
typedef void (*td_send_t)(void *, const char *);
typedef const char *(*td_recv_t)(void *, double);
typedef const char *(*td_exec_t)(void *, const char *);
typedef void (*td_destroy_t)(void *);

static td_create_t p_create;
static td_send_t p_send;
static td_recv_t p_recv;
static td_exec_t p_exec;
static td_destroy_t p_destroy;

static tg_lib_t g_lib;
static int g_tried = 0;
static char g_lib_problem[512] = "";
static char g_env_problem[512] = "";

#define TG_AUTH_TIMEOUT 20 /* seconds for the bot token handshake */

/* exact shopping list printed on every fail-closed exit */
static const char *NEED =
    "numbat-telegram needs: the TDLib shared library (tdjson.dll / "
    "libtdjson.so — path overridable via NUMBAT_TDJSON; see "
    "core.telegram.org/tdlib/docs/building.html) plus env NUMBAT_TG_API_ID "
    "and NUMBAT_TG_API_HASH (my.telegram.org), NUMBAT_TG_TOKEN (BotFather) "
    "and NUMBAT_TG_CHAT_ID. Credentials never live in the repo. See "
    "TELEGRAM.md.";

/* ------------------------------------------------------------------ utils */

static char *xstrdup(const char *s) {
    size_t n = strlen(s) + 1;
    char *p = malloc(n);
    if (p) memcpy(p, s, n);
    return p;
}

/* standard base64 of an ASCII string — tdjson encodes bytes fields this way */
static char *tg_b64(const char *in) {
    static const char tbl[] =
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    size_t len = strlen(in);
    char *out = malloc(4 * ((len + 2) / 3) + 1);
    if (!out) return NULL;
    size_t i, o = 0;
    for (i = 0; i + 2 < len; i += 3) {
        unsigned v = ((unsigned char)in[i] << 16) |
                     ((unsigned char)in[i + 1] << 8) | (unsigned char)in[i + 2];
        out[o++] = tbl[(v >> 18) & 63];
        out[o++] = tbl[(v >> 12) & 63];
        out[o++] = tbl[(v >> 6) & 63];
        out[o++] = tbl[v & 63];
    }
    if (i < len) {
        unsigned v = (unsigned char)in[i] << 16;
        int mid = 0;
        if (i + 1 < len) {
            v |= (unsigned char)in[i + 1] << 8;
            mid = 1;
        }
        out[o++] = tbl[(v >> 18) & 63];
        out[o++] = tbl[(v >> 12) & 63];
        out[o++] = mid ? tbl[(v >> 6) & 63] : '=';
        out[o++] = '=';
    }
    out[o] = '\0';
    return out;
}

/* does the (possibly base64) callback data equal `raw`? */
static int cb_data_is(const char *data, const char *raw) {
    if (!data) return 0;
    if (!strcmp(data, raw)) return 1;
    char *enc = tg_b64(raw);
    if (!enc) return 0;
    int ok = !strcmp(data, enc);
    free(enc);
    return ok;
}

/* serialize a json_object to a malloc'd string (and drop the object) */
static char *emit_json(struct json_object *o) {
    if (!o) return NULL;
    const char *s = json_object_to_json_string_ext(o, JSON_C_TO_STRING_PLAIN);
    char *out = s ? xstrdup(s) : NULL;
    json_object_put(o);
    return out;
}

static const char *jstr(struct json_object *o, const char *key) {
    struct json_object *v;
    if (!json_object_object_get_ex(o, key, &v)) return NULL;
    if (!json_object_is_type(v, json_type_string)) return NULL;
    return json_object_get_string(v);
}

static struct json_object *jobj(struct json_object *o, const char *key) {
    struct json_object *v;
    if (!json_object_object_get_ex(o, key, &v)) return NULL;
    if (!json_object_is_type(v, json_type_object)) return NULL;
    return v;
}

static long long jint(struct json_object *o, const char *key) {
    struct json_object *v;
    if (!json_object_object_get_ex(o, key, &v)) return -1;
    return (long long)json_object_get_int64(v);
}

/* ------------------------------------------------- pure payload builders */

char *tg_build_auth_params(long long api_id, const char *api_hash) {
    struct json_object *o = json_object_new_object();
    if (!o) return NULL;
    json_object_object_add(o, "@type",
                           json_object_new_string("setTdlibParameters"));
    json_object_object_add(o, "database_directory",
                           json_object_new_string("tdlib"));
    json_object_object_add(o, "use_message_database",
                           json_object_new_boolean(0));
    json_object_object_add(o, "use_secret_chats", json_object_new_boolean(0));
    json_object_object_add(o, "api_id",
                           json_object_new_int(api_id > INT_MAX ? INT_MAX :
                                               api_id < 0 ? 0 : (int)api_id));
    json_object_object_add(o, "api_hash",
                           json_object_new_string(api_hash ? api_hash : ""));
    json_object_object_add(o, "device_model", json_object_new_string("numbat"));
    json_object_object_add(o, "system_language_code",
                           json_object_new_string("en"));
    json_object_object_add(o, "application_version",
                           json_object_new_string("1.0"));
    return emit_json(o);
}

static struct json_object *build_keyboard(void) {
    char *approve_b64 = tg_b64("approve");
    char *deny_b64 = tg_b64("deny");
    if (!approve_b64 || !deny_b64) {
        free(approve_b64);
        free(deny_b64);
        return NULL;
    }
    /* TDLib shape: rows:[{"@type":"keyboardButtonRow","buttons":[...]}] */
    struct json_object *buttons = json_object_new_array();
    struct json_object *row = json_object_new_object();
    struct json_object *markup = json_object_new_object();
    if (!buttons || !row || !markup) {
        json_object_put(buttons);
        json_object_put(row);
        json_object_put(markup);
        free(approve_b64);
        free(deny_b64);
        return NULL;
    }
    struct json_object *ok = json_object_new_object();
    if (ok) {
        json_object_object_add(ok, "@type",
                               json_object_new_string("keyboardButtonCallback"));
        json_object_object_add(ok, "text", json_object_new_string("✅ APPROVE"));
        json_object_object_add(ok, "data",
                               json_object_new_string(approve_b64));
        json_object_array_add(buttons, ok);
    }
    struct json_object *no = json_object_new_object();
    if (no) {
        json_object_object_add(no, "@type",
                               json_object_new_string("keyboardButtonCallback"));
        json_object_object_add(no, "text", json_object_new_string("❌ DENY"));
        json_object_object_add(no, "data", json_object_new_string(deny_b64));
        json_object_array_add(buttons, no);
    }
    free(approve_b64);
    free(deny_b64);

    json_object_object_add(row, "@type",
                           json_object_new_string("keyboardButtonRow"));
    json_object_object_add(row, "buttons", buttons);

    struct json_object *rows = json_object_new_array();
    if (!rows) {
        json_object_put(row);
        json_object_put(markup);
        return NULL;
    }
    json_object_array_add(rows, row); /* one row, two buttons */
    json_object_object_add(markup, "@type",
                           json_object_new_string("replyMarkupInlineKeyboard"));
    json_object_object_add(markup, "rows", rows);
    return markup;
}

char *tg_build_send_message(long long chat_id, const char *command,
                            const char *verdicts_json, int timeout_s) {
    struct json_object *markup = build_keyboard();
    if (!markup) return NULL;

    char body[2048];
    snprintf(body, sizeof(body),
             "NUMBAT ESCALATE_HUMAN — the gate will not decide this one\n"
             "command: %s\nverdicts: %s\nSilence = DENY (auto-deny in %d s).",
             command ? command : "", verdicts_json ? verdicts_json : "{}",
             timeout_s < 1 ? TG_ESCALATE_TIMEOUT_DEFAULT : timeout_s);

    struct json_object *text = json_object_new_object();
    if (!text) {
        json_object_put(markup);
        return NULL;
    }
    json_object_object_add(text, "@type",
                           json_object_new_string("inputMessageText"));
    json_object_object_add(text, "text", json_object_new_string(body));

    struct json_object *content = json_object_new_object();
    if (!content) {
        json_object_put(markup);
        json_object_put(text);
        return NULL;
    }
    json_object_object_add(content, "chat_id", json_object_new_int64(chat_id));
    json_object_object_add(content, "@type",
                           json_object_new_string("sendMessage"));
    json_object_object_add(content, "input_message_content", text);
    json_object_object_add(content, "reply_markup", markup);
    return emit_json(content);
}

char *tg_build_answer_callback(const char *query_id) {
    struct json_object *o = json_object_new_object();
    if (!o) return NULL;
    json_object_object_add(o, "@type",
                           json_object_new_string("answerCallbackQuery"));
    /* query_id is an int64 in TDLib -> a JSON string in tdjson */
    json_object_object_add(o, "query_id",
                           json_object_new_string(query_id ? query_id : ""));
    return emit_json(o);
}

/* ------------------------------------------------------------ availability */

static int ensure_loaded(void) {
    if (g_tried) return p_create && p_send && p_recv && p_destroy;
    g_tried = 1;

    const char *env = getenv("NUMBAT_TDJSON");
    const char *cand[3];
    int n = 0;
    if (env && *env) cand[n++] = env;
#if defined(_WIN32)
    cand[n++] = "tdjson.dll";
#else
    cand[n++] = "libtdjson.so";
    cand[n++] = "libtdjson.so.1"; /* versioned soname of distro builds */
#endif

    tg_lib_t h = NULL;
    char tried[256] = "";
    for (int i = 0; i < n; i++) {
        strncat(tried, cand[i], sizeof(tried) - strlen(tried) - 1);
        if (i + 1 < n)
            strncat(tried, ", ", sizeof(tried) - strlen(tried) - 1);
        h = tg_open(cand[i]);
        if (h) break;
    }
    if (!h) {
        snprintf(g_lib_problem, sizeof(g_lib_problem),
                 "tdjson not loadable (tried: %s): %s", tried, tg_err());
        return 0;
    }

    static const char *names[] = {"td_json_client_create",
                                  "td_json_client_send",
                                  "td_json_client_receive",
                                  "td_json_client_execute",
                                  "td_json_client_destroy"};
    void **slots[] = {(void **)&p_create, (void **)&p_send,
                      (void **)&p_recv, (void **)&p_exec,
                      (void **)&p_destroy};
    for (int i = 0; i < 5; i++) {
        *slots[i] = tg_sym(h, names[i]);
        if (!*slots[i]) {
            snprintf(g_lib_problem, sizeof(g_lib_problem),
                     "symbol %s not found in the loaded tdjson", names[i]);
            tg_close(h);
            return 0;
        }
    }
    g_lib = h;
    return 1;
}

static void note_missing(const char *name) {
    strncat(g_env_problem, name, sizeof(g_env_problem) - strlen(g_env_problem) - 1);
    strncat(g_env_problem, " ", sizeof(g_env_problem) - strlen(g_env_problem) - 1);
}

int telegram_available(void) {
    if (!ensure_loaded()) return 0;
    (void)p_exec; /* resolved at load; unused by this organ */
    g_env_problem[0] = '\0';
    const char *api_id = getenv("NUMBAT_TG_API_ID");
    const char *api_hash = getenv("NUMBAT_TG_API_HASH");
    const char *token = getenv("NUMBAT_TG_TOKEN");
    const char *chat = getenv("NUMBAT_TG_CHAT_ID");
    int missing = 0;
    if (!api_id || !*api_id) { note_missing("NUMBAT_TG_API_ID"); missing = 1; }
    if (!api_hash || !*api_hash) { note_missing("NUMBAT_TG_API_HASH"); missing = 1; }
    if (!token || !*token) { note_missing("NUMBAT_TG_TOKEN"); missing = 1; }
    if (!chat || !*chat) { note_missing("NUMBAT_TG_CHAT_ID"); missing = 1; }
    return !missing;
}

/* ------------------------------------------------------------------- ask */

static int fail_closed(void *client, const char *why) {
    fprintf(stderr, "numbat-telegram: fail closed (DENY) — %s\n",
            why ? why : "authorization failed (see the reason above)");
    fprintf(stderr, "  %s\n", NEED);
    if (client && p_destroy) p_destroy(client);
    return 0;
}

/* {"@type":"checkAuthenticationBotToken","token":...} */
static char *build_token_request(const char *token) {
    struct json_object *o = json_object_new_object();
    if (!o) return NULL;
    json_object_object_add(o, "@type",
                           json_object_new_string("checkAuthenticationBotToken"));
    json_object_object_add(o, "token", json_object_new_string(token));
    return emit_json(o);
}

/* drive the bot authorization handshake; fills `why` on failure */
static int wait_authorization_ready(void *client, const char *token,
                                    char *why, size_t cap) {
    time_t deadline = time(NULL) + TG_AUTH_TIMEOUT;
    int token_sent = 0, key_sent = 0;
    while (time(NULL) < deadline) {
        const char *raw = p_recv(client, 1.0);
        if (!raw) continue;
        struct json_object *r = json_tokener_parse(raw);
        if (!r) continue;
        const char *type = jstr(r, "@type");
        if (!type) {
            json_object_put(r);
            continue;
        }

        if (!strcmp(type, "updateAuthorizationState")) {
            struct json_object *st = jobj(r, "authorization_state");
            const char *s = st ? jstr(st, "@type") : NULL;
            if (s && !strcmp(s, "authorizationStateReady")) {
                json_object_put(r);
                return 1;
            }
            if (s && !strcmp(s, "authorizationStateWaitEncryptionKey") &&
                !key_sent) {
                p_send(client, "{\"@type\":\"checkDatabaseEncryptionKey\"}");
                key_sent = 1;
            } else if (s && (!strcmp(s, "authorizationStateWaitPhoneNumber") ||
                             !strcmp(s, "authorizationStateWaitCode")) &&
                       !token_sent) {
                char *req = build_token_request(token);
                if (req) {
                    p_send(client, req);
                    free(req);
                    token_sent = 1;
                }
            } else if (s && (!strcmp(s, "authorizationStateLogOut") ||
                             !strcmp(s, "authorizationStateClosed") ||
                             !strcmp(s, "authorizationStateClosing"))) {
                snprintf(why, cap, "authorization ended early: %s", s);
                json_object_put(r);
                return -1;
            }
        } else if (!strcmp(type, "error")) {
            const char *msg = jstr(r, "message");
            snprintf(why, cap, "TDLib error during auth: %s",
                     msg ? msg : "(no message)");
            json_object_put(r);
            return -1;
        }
        json_object_put(r);
    }
    snprintf(why, cap,
             "authorization timeout after %d s "
             "(check NUMBAT_TG_API_ID / API_HASH / TOKEN)",
             TG_AUTH_TIMEOUT);
    return -1;
}

int telegram_ask(const char *command, const char *verdicts_json,
                 int timeout_s, const char *bot_token, long long chat_id) {
    char why[512];
    if (!ensure_loaded()) return fail_closed(NULL, g_lib_problem);
    if (!bot_token || !*bot_token)
        return fail_closed(NULL,
                           "no bot token (env NUMBAT_TG_TOKEN, from @BotFather)");
    if (chat_id <= 0)
        return fail_closed(NULL, "no target chat (env NUMBAT_TG_CHAT_ID)");
    const char *api_id_s = getenv("NUMBAT_TG_API_ID");
    const char *api_hash = getenv("NUMBAT_TG_API_HASH");
    if (!api_id_s || !*api_id_s || !api_hash || !*api_hash) {
        snprintf(why, sizeof(why),
                 "missing NUMBAT_TG_API_ID / NUMBAT_TG_API_HASH "
                 "(my.telegram.org) — unset: %.280s",
                 g_env_problem[0] ? g_env_problem : "(both)");
        return fail_closed(NULL, why);
    }
    long long api_id = strtoll(api_id_s, NULL, 10);
    if (api_id <= 0)
        return fail_closed(NULL, "NUMBAT_TG_API_ID is not a positive integer");
    if (timeout_s < 1) timeout_s = TG_ESCALATE_TIMEOUT_DEFAULT;

    void *client = p_create();
    if (!client) return fail_closed(NULL, "td_json_client_create failed");

    /* 1. bot authorization: setTdlibParameters, then the handshake */
    char *params = tg_build_auth_params(api_id, api_hash);
    if (!params) return fail_closed(client, "out of memory building auth params");
    p_send(client, params);
    free(params);
    if (wait_authorization_ready(client, bot_token, why, sizeof(why)) != 1)
        return fail_closed(client, why);

    /* 2. send the escalation */
    char *msg = tg_build_send_message(chat_id, command, verdicts_json,
                                      timeout_s);
    if (!msg) return fail_closed(client, "out of memory building the message");
    p_send(client, msg);
    free(msg);
    printf("[telegram] escalation sent to chat %lld — waiting up to %d s for "
           "the tap (silence = DENY)\n", chat_id, timeout_s);

    /* 3. wait: message receipt, then the tap */
    int approved = 0, decided = 0;
    long long our_msg_id = -1;
    time_t deadline = time(NULL) + timeout_s;
    while (time(NULL) < deadline) {
        const char *raw = p_recv(client, 1.0);
        if (!raw) continue;
        struct json_object *r = json_tokener_parse(raw);
        if (!r) continue;
        const char *type = jstr(r, "@type");
        if (!type) {
            json_object_put(r);
            continue;
        }

        if (!strcmp(type, "updateMessageSendSucceeded")) {
            struct json_object *m = jobj(r, "message");
            long long id = m ? jint(m, "id") : -1;
            if (id > 0) our_msg_id = id;
            printf("[telegram] message id %lld delivered — APPROVE/DENY "
                   "buttons are live\n", id);
        } else if (!strcmp(type, "error")) {
            const char *m = jstr(r, "message");
            snprintf(why, sizeof(why), "TDLib error after send: %s",
                     m ? m : "(no message)");
            json_object_put(r);
            return fail_closed(client, why);
        } else if (!strcmp(type, "updateCallbackQuery")) {
            /* a stray button from another chat/message must not decide */
            struct json_object *qm = jobj(r, "message");
            long long qmid = qm ? jint(qm, "id") : -1;
            if (our_msg_id > 0 && qmid > 0 && qmid != our_msg_id) {
                json_object_put(r);
                continue;
            }
            const char *data = jstr(r, "data");
            int is_approve = cb_data_is(data, "approve");
            int is_deny = cb_data_is(data, "deny");
            if (is_approve || is_deny) {
                const char *qid = jstr(r, "id");
                if (qid) {
                    char *ans = tg_build_answer_callback(qid);
                    if (ans) {
                        p_send(client, ans);
                        free(ans);
                    }
                }
                approved = is_approve;
                decided = 1;
                printf("[telegram] owner tapped %s\n",
                       approved ? "APPROVE" : "DENY");
                json_object_put(r);
                break;
            }
            /* unknown button data — ignore */
        }
        json_object_put(r);
    }
    if (!decided)
        printf("[telegram] silence/timeout — auto-DENY\n");

    /* 4. graceful close: ask TDLib to close, drain briefly, destroy */
    p_send(client, "{\"@type\":\"close\"}");
    for (int i = 0; i < 4; i++) {
        const char *raw = p_recv(client, 0.5);
        if (raw && strstr(raw, "authorizationStateClosed")) break;
    }
    p_destroy(client);
    return approved;
}
