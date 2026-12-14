/* fake_tdjson.c — the scripted tdjson test double (see fake_tdjson.h). */
#include "fake_tdjson.h"

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <json-c/json.h>

#include "tgproto.h" /* tg_b64_decode for the M5 scripted owner act */

#define FAKE_QUEUE_MAX 128
#define FAKE_SENT_MAX 512

static char *g_queue[FAKE_QUEUE_MAX];
static int g_qn = 0;
static char *g_sent[FAKE_SENT_MAX];
static int g_sn = 0;
static char *g_live = NULL; /* the string returned by the last receive() */
static long long g_next_msg_id = 1000;
static int g_auth_ready = 0;

/* M5: the scripted owner act. When armed, every OUTBOUND ESCALATION
 * message (one with an inline keyboard) is answered at once by the
 * scripted owner — approve (tap on R0/R1, typed phrase on R2) or deny
 * (tap) — so the STUB daemon binary (telegramd_stub) is a complete
 * self-driving fake for the kernel's end-to-end gate over a real socket.
 * Defaults are the console-bind test pair (chat 100, user 200). */
static int g_auto_act = 0; /* 0 none · 1 approve · 2 deny */
static long long g_auto_chat = 100;
static long long g_auto_user = 200;

static char *xstrdup0(const char *s) {
    size_t n = strlen(s) + 1;
    char *p = malloc(n);
    if (p) memcpy(p, s, n);
    return p;
}

static void queue_push(const char *json) {
    if (g_qn >= FAKE_QUEUE_MAX) return;
    g_queue[g_qn++] = xstrdup0(json);
}

static void sent_push(const char *json) {
    if (g_sn >= FAKE_SENT_MAX) return;
    g_sent[g_sn++] = xstrdup0(json);
}

/* the scripted owner act for one outbound escalation (needs tgproto's b64
 * decode: every build that links fake_tdjson.c also links tgproto.c) */
static void auto_act(struct json_object *msg, long long message_id) {
    if (!g_auto_act) return;
    struct json_object *markup = NULL;
    if (!json_object_object_get_ex(msg, "reply_markup", &markup)) return;
    struct json_object *rows = NULL;
    if (!json_object_object_get_ex(markup, "rows", &rows)) return;
    const char *deny_b64 = NULL, *approve_b64 = NULL;
    size_t n_rows = json_object_array_length(rows);
    for (size_t i = 0; i < n_rows && !(approve_b64 && deny_b64); i++) {
        struct json_object *row = json_object_array_get_idx(rows, i);
        struct json_object *btns = NULL;
        /* TDLib native rows = vector<vector<button>> — each row IS the
         * buttons array (the M7 live round-trip killed the old
         * keyboardButtonRow {buttons} shape; tgproto.c builds the new one) */
        if (!row) continue;
        if (json_object_is_type(row, json_type_array)) {
            btns = row;
        } else if (!json_object_object_get_ex(row, "buttons", &btns)) {
            continue;
        }
        size_t n_btns = json_object_array_length(btns);
        for (size_t b = 0; b < n_btns; b++) {
            struct json_object *btn = json_object_array_get_idx(btns, b);
            struct json_object *dv = NULL, *bt = NULL;
            if (!btn) continue;
            /* inlineKeyboardButton carries data under type.data now */
            if (json_object_object_get_ex(btn, "type", &bt) && bt)
                json_object_object_get_ex(bt, "data", &dv);
            if (!dv) json_object_object_get_ex(btn, "data", &dv);
            if (!dv) continue;
            const char *data = json_object_get_string(dv);
            char raw[128];
            if (!data || tg_b64_decode(data, raw, sizeof(raw)) != 0) continue;
            if (strstr(raw, ":approve")) approve_b64 = data;
            if (strstr(raw, ":deny")) deny_b64 = data;
        }
    }
    struct json_object *textv = NULL, *txt = NULL;
    const char *body = NULL;
    if (json_object_object_get_ex(msg, "input_message_content", &textv) &&
        textv && json_object_object_get_ex(textv, "text", &txt)) {
        /* TDLib 1.8.71 wants a formattedText object here — read ITS text */
        struct json_object *inner = NULL;
        if (json_object_is_type(txt, json_type_object) &&
            json_object_object_get_ex(txt, "text", &inner))
            body = json_object_get_string(inner);
        else
            body = json_object_get_string(txt);
    }

    if (g_auto_act == 2 && deny_b64) { /* the deny tap works on every tier */
        char buf[512];
        snprintf(buf, sizeof(buf),
                 "{\"@type\":\"updateCallbackQuery\",\"id\":\"QAUTO%lld\","
                 "\"sender_id\":{\"@type\":\"messageSenderUser\","
                 "\"user_id\":%lld},\"chat_id\":%lld,\"message_id\":%lld,"
                 "\"data\":\"%s\"}",
                 message_id, g_auto_user, g_auto_chat, message_id, deny_b64);
        queue_push(buf);
        return;
    }
    if (g_auto_act == 1 && approve_b64) { /* R0/R1: the approve tap */
        char buf[512];
        snprintf(buf, sizeof(buf),
                 "{\"@type\":\"updateCallbackQuery\",\"id\":\"QAUTO%lld\","
                 "\"sender_id\":{\"@type\":\"messageSenderUser\","
                 "\"user_id\":%lld},\"chat_id\":%lld,\"message_id\":%lld,"
                 "\"data\":\"%s\"}",
                 message_id, g_auto_user, g_auto_chat, message_id, approve_b64);
        queue_push(buf);
        return;
    }
    if (g_auto_act == 1 && body) { /* R2: a tap can NEVER approve — the
                                    * scripted owner TYPES the phrase */
        const char *p = body;
        while ((p = strstr(p, "approve ")) != NULL) {
            const char *h = p + 8;
            int hex = 1;
            for (int i = 0; i < 8; i++)
                if (!((h[i] >= '0' && h[i] <= '9') ||
                      (h[i] >= 'a' && h[i] <= 'f') ||
                      (h[i] >= 'A' && h[i] <= 'F')))
                    hex = 0;
            if (hex) {
                char cmd[32];
                snprintf(cmd, sizeof(cmd), "approve %.8s", h);
                fake_td_queue_text(g_auto_chat, g_auto_user, -1,
                                   message_id + 1, cmd, 0);
                return;
            }
            p += 8;
        }
    }
}

/* a small local b64 (tdjson encodes bytes fields this way) */
static char *fake_b64(const char *raw) {
    static const char tbl[] =
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    size_t len = strlen(raw);
    char *out = malloc(4 * ((len + 2) / 3) + 1);
    if (!out) return NULL;
    size_t i, o = 0;
    for (i = 0; i + 2 < len; i += 3) {
        unsigned v = ((unsigned char)raw[i] << 16) |
                     ((unsigned char)raw[i + 1] << 8) |
                     (unsigned char)raw[i + 2];
        out[o++] = tbl[(v >> 18) & 63];
        out[o++] = tbl[(v >> 12) & 63];
        out[o++] = tbl[(v >> 6) & 63];
        out[o++] = tbl[v & 63];
    }
    if (i < len) {
        unsigned v = (unsigned char)raw[i] << 16;
        int mid = 0;
        if (i + 1 < len) {
            v |= (unsigned char)raw[i + 1] << 8;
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

/* --------------------------------------------------------- fake ops fns */

static void *fake_create(void *ud) {
    (void)ud;
    return (void *)(uintptr_t)0xFACE; /* a stable non-NULL handle */
}

static void fake_send(void *ud, void *client, const char *request) {
    (void)ud;
    (void)client;
    sent_push(request);

    /* a sendMessage scripts its own receipt — the daemon's esc-open needs
     * the message id exactly like the real wire gives it */
    struct json_object *o = json_tokener_parse(request);
    if (o) {
        struct json_object *v;
        const char *type = NULL;
        struct json_object *t;
        if (json_object_object_get_ex(o, "@type", &t) &&
            json_object_is_type(t, json_type_string))
            type = json_object_get_string(t);
        if (type && !strcmp(type, "sendMessage") &&
            json_object_object_get_ex(o, "chat_id", &v)) {
            long long chat = (long long)json_object_get_int64(v);
            long long mid = g_next_msg_id++;
            char buf[256];
            snprintf(buf, sizeof(buf),
                     "{\"@type\":\"updateMessageSendSucceeded\",\"message\":"
                     "{\"@type\":\"message\",\"id\":%lld,\"chat_id\":%lld,"
                     "\"content\":{\"@type\":\"messageText\"}}}",
                     mid, chat);
            queue_push(buf);
            auto_act(o, mid); /* the scripted owner answers the escalation */
        }
        json_object_put(o);
    }
}

static const char *fake_receive(void *ud, void *client, double timeout) {
    (void)ud;
    (void)client;
    (void)timeout;
    if (g_live) {
        free(g_live);
        g_live = NULL;
    }
    if (g_qn == 0) return NULL;
    /* shift one off the head; the tail keeps order */
    g_live = g_queue[0];
    for (int i = 1; i < g_qn; i++) g_queue[i - 1] = g_queue[i];
    g_qn--;
    if (strstr(g_live, "authorizationStateReady")) g_auth_ready = 1;
    return g_live;
}

static const char *fake_execute(void *ud, void *client, const char *request) {
    (void)ud;
    (void)client;
    (void)request;
    return NULL;
}

static void fake_destroy(void *ud, void *client) {
    (void)ud;
    (void)client;
}

/* ------------------------------------------------------------ scripting */

static void seed_auth(void) {
    queue_push("{\"@type\":\"updateAuthorizationState\",\"authorization_"
               "state\":{\"@type\":\"authorizationStateWaitEncryptionKey\"}}");
    queue_push("{\"@type\":\"updateAuthorizationState\",\"authorization_"
               "state\":{\"@type\":\"authorizationStateWaitPhoneNumber\"}}");
    queue_push("{\"@type\":\"updateAuthorizationState\",\"authorization_"
               "state\":{\"@type\":\"authorizationStateReady\"}}");
}

void fake_td_reset(void) {
    for (int i = 0; i < g_qn; i++) free(g_queue[i]);
    g_qn = 0;
    for (int i = 0; i < g_sn; i++) free(g_sent[i]);
    g_sn = 0;
    free(g_live);
    g_live = NULL;
    g_next_msg_id = 1000;
    g_auth_ready = 0;
    seed_auth();
}

void tg_ops_fill_fake(struct tg_ops *ops) {
    fake_td_reset();
    ops->create = fake_create;
    ops->send = fake_send;
    ops->receive = fake_receive;
    ops->execute = fake_execute;
    ops->destroy = fake_destroy;
    ops->ud = NULL;
    /* M5: a spawned stub daemon cannot have a test push updates into its
     * address space, so the scripted owner act can arrive via env —
     * NUMBAT_FAKE_ACT=approve|deny (NUMBAT_FAKE_CHAT / NUMBAT_FAKE_USER
     * override the bind pair). An explicit fake_td_set_auto_act always
     * wins for in-process tests. */
    const char *act = getenv("NUMBAT_FAKE_ACT");
    g_auto_act = act && !strcmp(act, "approve") ? 1
                 : act && !strcmp(act, "deny")  ? 2
                                                : 0;
    const char *chat = getenv("NUMBAT_FAKE_CHAT");
    if (chat && *chat) g_auto_chat = strtoll(chat, NULL, 10);
    const char *user = getenv("NUMBAT_FAKE_USER");
    if (user && *user) g_auto_user = strtoll(user, NULL, 10);
}

void fake_td_set_auto_act(const char *mode, long long chat_id,
                          long long user_id) {
    g_auto_act = mode && !strcmp(mode, "approve") ? 1
                 : mode && !strcmp(mode, "deny")  ? 2
                                                  : 0;
    if (chat_id > 0) g_auto_chat = chat_id;
    if (user_id > 0) g_auto_user = user_id;
}

void fake_td_set_auth_error(const char *message) {
    for (int i = 0; i < g_qn; i++) free(g_queue[i]);
    g_qn = 0;
    char buf[512];
    snprintf(buf, sizeof(buf),
             "{\"@type\":\"error\",\"code\":400,\"message\":\"%s\"}",
             message ? message : "ACCESS_TOKEN_INVALID");
    queue_push(buf);
    queue_push("{\"@type\":\"updateAuthorizationState\",\"authorization_"
               "state\":{\"@type\":\"authorizationStateClosed\"}}");
}

void fake_td_set_no_ready(void) {
    for (int i = 0; i < g_qn; i++) free(g_queue[i]);
    g_qn = 0;
    queue_push("{\"@type\":\"updateAuthorizationState\",\"authorization_"
               "state\":{\"@type\":\"authorizationStateWaitEncryptionKey\"}}");
}

void fake_td_queue_raw(const char *update_json) { queue_push(update_json); }

void fake_td_set_silent_ticks(int n) {
    for (int i = 0; i < n && g_qn < FAKE_QUEUE_MAX; i++) queue_push("");
}

void fake_td_queue_callback_query(long long message_id, long long chat_id,
                                  long long user_id, const char *data_raw) {
    char *b64 = fake_b64(data_raw ? data_raw : "");
    if (!b64) return;
    char buf[512];
    snprintf(buf, sizeof(buf),
             "{\"@type\":\"updateCallbackQuery\",\"id\":\"Q%lld\","
             "\"sender_id\":{\"@type\":\"messageSenderUser\",\"user_id\":%lld},"
             "\"chat_id\":%lld,\"message_id\":%lld,\"data\":\"%s\"}",
             message_id, user_id, chat_id, message_id, b64);
    free(b64);
    queue_push(buf);
}

void fake_td_queue_text(long long chat_id, long long user_id,
                        long long reply_to, long long message_id,
                        const char *text, int forwarded) {
    char esc[4096];
    size_t o = 0;
    for (const char *p = text ? text : ""; *p && o + 8 < sizeof(esc); p++) {
        if (*p == '"' || *p == '\\') esc[o++] = '\\';
        esc[o++] = *p;
    }
    esc[o] = '\0';
    char buf[4608];
    snprintf(buf, sizeof(buf),
             "{\"@type\":\"updateNewMessage\",\"message\":{\"@type\":"
             "\"message\",\"id\":%lld,\"chat_id\":%lld,\"sender_id\":{"
             "\"@type\":\"messageSenderUser\",\"user_id\":%lld},"
             "\"reply_to_message_id\":%lld,%s\"content\":{\"@type\":"
             "\"messageText\",\"text\":{\"@type\":\"formattedText\","
             "\"text\":\"%s\"}}}}",
             message_id, chat_id, user_id, reply_to,
             forwarded ? "\"forward_info\":{\"@type\":\"messageForwardInfo\","
                        "\"origin\":{\"@type\":\"messageForwardOriginUser\"}},"
                       : "",
             esc);
    queue_push(buf);
}

void fake_td_queue_edited(long long chat_id, long long message_id) {
    char buf[256];
    snprintf(buf, sizeof(buf),
             "{\"@type\":\"updateMessageEdited\",\"chat_id\":%lld,"
             "\"message_id\":%lld,\"edit_date\":1}",
             chat_id, message_id);
    queue_push(buf);
}

void fake_td_set_next_message_id(long long id) { g_next_msg_id = id; }

int fake_td_sent_count(void) { return g_sn; }

const char *fake_td_sent(int i) {
    if (i < 0 || i >= g_sn) return NULL;
    return g_sent[i];
}

const char *fake_td_find_sent(const char *substring) {
    if (!substring) return NULL;
    for (int i = g_sn - 1; i >= 0; i--)
        if (strstr(g_sent[i], substring)) return g_sent[i];
    return NULL;
}

int fake_td_auth_ready(void) { return g_auth_ready; }
