/* tgproto.c — pure protocol functions for numbat-telegramd (see tgproto.h). */
#include "tgproto.h"

#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <json-c/json.h>

/* ------------------------------------------------------------- helpers */

static char *emit_json(struct json_object *o) {
    if (!o) return NULL;
    const char *s = json_object_to_json_string_ext(o, JSON_C_TO_STRING_PLAIN);
    char *out = NULL;
    if (s) {
        out = malloc(strlen(s) + 1);
        if (out) strcpy(out, s);
    }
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
    if (!json_object_object_get_ex(o, key, &v)) return 0;
    if (json_object_is_type(v, json_type_string))
        return strtoll(json_object_get_string(v), NULL, 10);
    return (long long)json_object_get_int64(v);
}

static int jhas_int(struct json_object *o, const char *key, long long *out) {
    struct json_object *v;
    if (!json_object_object_get_ex(o, key, &v)) return 0;
    *out = jint(o, key);
    return 1;
}

/* ------------------------------------------------------------------ b64 */

static const char B64TBL[] =
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

char *tg_b64_encode(const char *raw) {
    if (!raw) return NULL;
    size_t len = strlen(raw);
    char *out = malloc(4 * ((len + 2) / 3) + 1);
    if (!out) return NULL;
    size_t i, o = 0;
    for (i = 0; i + 2 < len; i += 3) {
        unsigned v = ((unsigned char)raw[i] << 16) |
                     ((unsigned char)raw[i + 1] << 8) |
                     (unsigned char)raw[i + 2];
        out[o++] = B64TBL[(v >> 18) & 63];
        out[o++] = B64TBL[(v >> 12) & 63];
        out[o++] = B64TBL[(v >> 6) & 63];
        out[o++] = B64TBL[v & 63];
    }
    if (i < len) {
        unsigned v = (unsigned char)raw[i] << 16;
        int mid = 0;
        if (i + 1 < len) {
            v |= (unsigned char)raw[i + 1] << 8;
            mid = 1;
        }
        out[o++] = B64TBL[(v >> 18) & 63];
        out[o++] = B64TBL[(v >> 12) & 63];
        out[o++] = mid ? B64TBL[(v >> 6) & 63] : '=';
        out[o++] = '=';
    }
    out[o] = '\0';
    return out;
}

int tg_b64_decode(const char *b64, char *out, size_t cap) {
    if (!b64 || !out || !cap) return -1;
    static signed char rev[256];
    static int init = 0;
    if (!init) {
        memset(rev, -1, sizeof(rev));
        for (int i = 0; i < 64; i++) rev[(unsigned char)B64TBL[i]] = (char)i;
        init = 1;
    }
    size_t o = 0;
    unsigned acc = 0;
    int bits = 0;
    for (const char *p = b64; *p; p++) {
        if (*p == '=' ) break;
        if (*p == '\n' || *p == '\r') continue;
        signed char v = rev[(unsigned char)*p];
        if (v < 0) return -1;
        acc = (acc << 6) | (unsigned)v;
        bits += 6;
        if (bits >= 8) {
            bits -= 8;
            if (o + 1 >= cap) return -1;
            out[o++] = (char)((acc >> bits) & 0xff);
        }
    }
    out[o] = '\0';
    return 0;
}

/* ------------------------------------------------- TDLib request builders */

char *tg_build_tdlib_params(long long api_id, const char *api_hash,
                            const char *db_dir) {
    struct json_object *o = json_object_new_object();
    if (!o) return NULL;
    json_object_object_add(o, "@type",
                           json_object_new_string("setTdlibParameters"));
    json_object_object_add(o, "database_directory",
                           json_object_new_string(db_dir ? db_dir : ""));
    json_object_object_add(o, "use_message_database",
                           json_object_new_boolean(0));
    json_object_object_add(o, "use_secret_chats", json_object_new_boolean(0));
    json_object_object_add(o, "files_directory", json_object_new_string(""));
    json_object_object_add(o, "database_encryption_key",
                           json_object_new_string(""));
    json_object_object_add(o, "api_id",
                           json_object_new_int((int)api_id));
    json_object_object_add(o, "api_hash",
                           json_object_new_string(api_hash ? api_hash : ""));
    json_object_object_add(o, "device_model", json_object_new_string("numbat-telegramd"));
    json_object_object_add(o, "system_language_code",
                           json_object_new_string("en"));
    json_object_object_add(o, "application_version",
                           json_object_new_string("1.0"));
    return emit_json(o);
}

char *tg_build_token_request(const char *bot_token) {
    struct json_object *o = json_object_new_object();
    if (!o) return NULL;
    json_object_object_add(o, "@type",
                           json_object_new_string("checkAuthenticationBotToken"));
    json_object_object_add(o, "token",
                           json_object_new_string(bot_token ? bot_token : ""));
    return emit_json(o);
}

char *tg_build_db_key_request(void) {
    struct json_object *o = json_object_new_object();
    if (!o) return NULL;
    json_object_object_add(o, "@type",
                           json_object_new_string("checkDatabaseEncryptionKey"));
    return emit_json(o);
}

char *tg_build_close_request(void) {
    struct json_object *o = json_object_new_object();
    if (!o) return NULL;
    json_object_object_add(o, "@type", json_object_new_string("close"));
    return emit_json(o);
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

static int add_button(struct json_object *buttons, const char *text,
                      const char *raw_data) {
    char *b64 = tg_b64_encode(raw_data);
    if (!b64) return -1;
    /* TDLib native schema: inlineKeyboardButton { text, type:
     * inlineKeyboardButtonTypeCallback { data: base64 } } — the live M7
     * round-trip rejected the old keyboardButtonCallback shape ("Expected
     * Array/Object" cascades). */
    struct json_object *b = json_object_new_object();
    struct json_object *btype = json_object_new_object();
    if (!b || !btype) {
        json_object_put(b);
        json_object_put(btype);
        free(b64);
        return -1;
    }
    json_object_object_add(b, "@type",
                           json_object_new_string("inlineKeyboardButton"));
    json_object_object_add(b, "text", json_object_new_string(text));
    json_object_object_add(btype, "@type",
                           json_object_new_string(
                               "inlineKeyboardButtonTypeCallback"));
    json_object_object_add(btype, "data", json_object_new_string(b64));
    json_object_object_add(b, "type", btype);
    free(b64);
    json_object_array_add(buttons, b);
    return 0;
}

char *tg_build_escalation_message(long long esc_id, long long chat_id,
                                  int tier_r2, const char *command,
                                  const char *tier_name,
                                  const char *verdicts_json,
                                  const char *command_hash,
                                  long long expires_at, long long timeout_s) {
    char hash8[9] = "????????";
    if (command_hash && strlen(command_hash) >= 8)
        snprintf(hash8, sizeof(hash8), "%.8s", command_hash);

    struct json_object *buttons = json_object_new_array();
    if (!buttons) return NULL;
    char key[64];
    if (!tier_r2) {
        snprintf(key, sizeof(key), "esc:%lld:approve", esc_id);
        if (add_button(buttons, "✅ APPROVE", key) != 0) {
            json_object_put(buttons);
            return NULL;
        }
    }
    snprintf(key, sizeof(key), "esc:%lld:deny", esc_id);
    if (add_button(buttons, "❌ DENY", key) != 0) {
        json_object_put(buttons);
        return NULL;
    }

    struct json_object *markup = json_object_new_object();
    struct json_object *rows = json_object_new_array();
    struct json_object *text = json_object_new_object();
    struct json_object *content = json_object_new_object();
    struct json_object *msg = json_object_new_object();
    if (!markup || !rows || !text || !content || !msg) {
        json_object_put(buttons);
        json_object_put(markup);
        json_object_put(rows);
        json_object_put(text);
        json_object_put(content);
        json_object_put(msg);
        return NULL;
    }
    /* TDLib native schema: rows is vector<vector<button>> — rows = [buttons],
     * i.e. ONE row whose element IS the buttons array. The first live attempt
     * sent a keyboardButtonRow object; the second over-nested to [[[button]]].
     * Both caught by the M7 round-trip, both fail-closed. */
    json_object_array_add(rows, buttons);
    json_object_object_add(markup, "@type",
                           json_object_new_string("replyMarkupInlineKeyboard"));
    json_object_object_add(markup, "rows", rows);

    char body[2560];
    if (tier_r2)
        snprintf(body, sizeof(body),
                 "NUMBAT ESCALATE_HUMAN — the gate will not decide this one\n"
                 "command: %s\ntier: %s · verdicts: %s\n"
                 "binding: %s (hash8 %s)\n"
                 "A TAP CAN NEVER APPROVE THIS TIER. To approve, type in "
                 "chat: approve %s\n"
                 "❌ DENY button works. Silence = DENY (auto-deny in %lld s, "
                 "at %lld).",
                 command ? command : "", tier_name ? tier_name : "R?",
                 verdicts_json ? verdicts_json : "{}",
                 command_hash ? command_hash : "", hash8, hash8,
                 timeout_s, expires_at);
    else
        snprintf(body, sizeof(body),
                 "NUMBAT ESCALATE_HUMAN — the gate will not decide this one\n"
                 "command: %s\ntier: %s · verdicts: %s\n"
                 "binding: %s (hash8 %s)\n"
                 "✅ approves · ❌ denies · Silence = DENY (auto-deny in "
                 "%lld s, at %lld).",
                 command ? command : "", tier_name ? tier_name : "R?",
                 verdicts_json ? verdicts_json : "{}",
                 command_hash ? command_hash : "", hash8,
                 timeout_s, expires_at);

    json_object_object_add(text, "@type",
                           json_object_new_string("inputMessageText"));
    /* TDLib 1.8.71 JSON wants a real formattedText object here — the bare
     * string shorthand parses as "Expected Object, but receive String"
     * (caught by the M7 live round-trip, third shape fix). */
    struct json_object *ftext = json_object_new_object();
    if (!ftext) {
        json_object_put(text);
        return NULL;
    }
    json_object_object_add(ftext, "@type",
                           json_object_new_string("formattedText"));
    json_object_object_add(ftext, "text", json_object_new_string(body));
    json_object_object_add(text, "text", ftext);
    json_object_object_add(content, "@type",
                           json_object_new_string("sendMessage"));
    json_object_object_add(content, "chat_id", json_object_new_int64(chat_id));
    json_object_object_add(content, "input_message_content", text);
    json_object_object_add(content, "reply_markup", markup);
    json_object_object_add(msg, "@type",
                           json_object_new_string("sendMessage"));
    (void)msg;
    return emit_json(content);
}

/* a plain text sendMessage (no keyboard) — the reply leg (M4) and the
 * watchdog digest (M6) share this shape */
static char *build_plain_message(long long chat_id, const char *body) {
    struct json_object *text = json_object_new_object();
    struct json_object *content = json_object_new_object();
    if (!text || !content) {
        json_object_put(text);
        json_object_put(content);
        return NULL;
    }
    json_object_object_add(text, "@type",
                           json_object_new_string("inputMessageText"));
    /* TDLib 1.8.71 JSON wants a real formattedText object here — the bare
     * string shorthand parses as "Expected Object, but receive String"
     * (caught by the M7 live round-trip, third shape fix). */
    struct json_object *ftext = json_object_new_object();
    if (!ftext) {
        json_object_put(text);
        return NULL;
    }
    json_object_object_add(ftext, "@type",
                           json_object_new_string("formattedText"));
    json_object_object_add(ftext, "text", json_object_new_string(body));
    json_object_object_add(text, "text", ftext);
    json_object_object_add(content, "@type",
                           json_object_new_string("sendMessage"));
    json_object_object_add(content, "chat_id", json_object_new_int64(chat_id));
    json_object_object_add(content, "input_message_content", text);
    return emit_json(content);
}

char *tg_build_outcome_message(long long esc_id, long long chat_id,
                               const char *decision, const char *how,
                               const char *hash8) {
    char body[512];
    const char *verdict;
    if (decision && !strcmp(decision, "approved"))
        verdict = "APPROVED — the kernel re-verifies the command hash before "
                  "it runs anything";
    else if (decision && !strcmp(decision, "expired"))
        verdict = "DENIED (expired) — silence denied the command";
    else
        verdict = "DENIED — the command did not run";
    snprintf(body, sizeof(body),
             "NUMBAT ESCALATION %lld: %s\n"
             "how: %s · binding hash8 %s\n"
             "(command text is not repeated here — it lives in the "
             "escalation message and the kernel ledger)",
             esc_id, verdict, how ? how : "-", hash8 ? hash8 : "????????");
    return build_plain_message(chat_id, body);
}

char *tg_build_digest_message(long long chat_id, const char *text) {
    return build_plain_message(chat_id, text ? text : "");
}

/* ------------------------------------------------ TDLib update parsers */

int tg_update_type(const char *update_json, char *out, size_t cap) {
    out[0] = '\0';
    struct json_object *o = json_tokener_parse(update_json);
    if (!o) return -1;
    const char *t = jstr(o, "@type");
    if (t) snprintf(out, cap, "%s", t);
    json_object_put(o);
    return t ? 0 : -1;
}

int tg_parse_cbq(const char *update_json, struct tg_cbq *out) {
    struct json_object *o = json_tokener_parse(update_json);
    if (!o) return -1;
    int rc = -1;
    memset(out, 0, sizeof(*out));
    out->user_id = -1;
    out->message_id = -1;
    out->chat_id = -1;
    const char *type = jstr(o, "@type");
    const char *qid = jstr(o, "id");
    const char *data_b64 = jstr(o, "data");
    struct json_object *sender = jobj(o, "sender_id");
    struct json_object *payload = jobj(o, "payload");
    struct json_object *v;
    long long uid = -1;
    int is_live = type && !strcmp(type, "updateBotCallbackQuery");
    int is_fake = type && !strcmp(type, "updateCallbackQuery");
    /* LIVE TDLib shape: updateBotCallbackQuery { id, sender_user_id,
     * chat_id, message_id, payload { callbackQueryPayloadData { data } } }
     * (the M7 live round-trip showed the fake's invented shape differs in
     * all three: type name, data nesting, sender nesting). Offline fake:
     * updateCallbackQuery { id, sender_id { user_id }, chat_id, data }. */
    if (is_live && payload)
        data_b64 = jstr(payload, "data");
    if (!is_live && !is_fake)
        goto out;
    if (is_live) {
        if (json_object_object_get_ex(o, "sender_user_id", &v))
            uid = (long long)json_object_get_int64(v);
    } else if (sender && json_object_object_get_ex(sender, "user_id", &v)) {
        uid = (long long)json_object_get_int64(v);
    }
    if (!qid || !data_b64 ||
        tg_b64_decode(data_b64, out->data, sizeof(out->data)) != 0)
        goto out;
    if (json_object_object_get_ex(o, "chat_id", &v)) {
        out->chat_id = (long long)json_object_get_int64(v);
    } else if (uid > 0) {
        out->chat_id = uid; /* private chat: chat_id == user_id */
    } else {
        goto out;
    }
    snprintf(out->query_id, sizeof(out->query_id), "%s", qid);
    out->user_id = uid;
    out->message_id = jint(o, "message_id");
    rc = 0;
out:
    json_object_put(o);
    return rc;
}

int tg_parse_message(const char *update_json, struct tg_msg *out) {
    struct json_object *o = json_tokener_parse(update_json);
    if (!o) return -1;
    int rc = -1;
    memset(out, 0, sizeof(*out));
    out->user_id = -1;
    out->reply_to = -1;
    out->chat_id = -1;
    const char *type = jstr(o, "@type");
    struct json_object *m = jobj(o, "message");
    struct json_object *v;
    struct json_object *vid;
    if (type && !strcmp(type, "updateNewMessage") && m &&
        json_object_object_get_ex(m, "id", &vid) &&
        json_object_object_get_ex(m, "chat_id", &v)) {
        out->id = (long long)json_object_get_int64(vid);
        out->chat_id = (long long)json_object_get_int64(v);
        struct json_object *sender = jobj(m, "sender_id");
        if (sender && json_object_object_get_ex(sender, "user_id", &v))
            out->user_id = (long long)json_object_get_int64(v);
        /* TDLib legacy numeric field, or the newer reply_to object */
        if (json_object_object_get_ex(m, "reply_to_message_id", &v) &&
            !json_object_is_type(v, json_type_null))
            out->reply_to = (long long)json_object_get_int64(v);
        struct json_object *rt = jobj(m, "reply_to");
        if (rt && json_object_object_get_ex(rt, "message_id", &v))
            out->reply_to = (long long)json_object_get_int64(v);
        out->forwarded = jobj(m, "forward_info") ? 1 : 0;
        struct json_object *content = jobj(m, "content");
        if (content) {
            const char *ct = jstr(content, "@type");
            if (ct && !strcmp(ct, "messageText")) {
                struct json_object *txt = jobj(content, "text");
                const char *s = txt ? jstr(txt, "text") : NULL;
                if (s) snprintf(out->text, sizeof(out->text), "%s", s);
            }
        }
        rc = 0;
    }
    json_object_put(o);
    return rc;
}

int tg_parse_edited(const char *update_json, long long *chat_id,
                    long long *message_id) {
    struct json_object *o = json_tokener_parse(update_json);
    if (!o) return -1;
    int rc = -1;
    const char *type = jstr(o, "@type");
    struct json_object *v;
    if (type && (!strcmp(type, "updateMessageEdited") ||
                 !strcmp(type, "updateMessageEditStarted")) &&
        json_object_object_get_ex(o, "message_id", &v)) {
        *message_id = (long long)json_object_get_int64(v);
        *chat_id = jint(o, "chat_id");
        rc = 0;
    }
    json_object_put(o);
    return rc;
}

int tg_parse_send_receipt(const char *update_json, long long *chat_id,
                          long long *message_id) {
    struct json_object *o = json_tokener_parse(update_json);
    if (!o) return -1;
    int rc = -1;
    const char *type = jstr(o, "@type");
    struct json_object *m = jobj(o, "message");
    struct json_object *v;
    if (type && !strcmp(type, "updateMessageSendSucceeded") && m &&
        json_object_object_get_ex(m, "id", &v)) {
        *message_id = (long long)json_object_get_int64(v);
        *chat_id = jint(m, "chat_id");
        rc = 0;
    } else if (type && !strcmp(type, "message")) {
        /* a request WITHOUT @extra gets its result delivered DIRECTLY as a
         * @type "message" response in the same receive queue — that IS the
         * send receipt (the M7 live round-trip: the succeeded update never
         * fires, the direct response does). */
        struct json_object *content = jobj(o, "content");
        if (json_object_object_get_ex(o, "id", &v) && content) {
            *message_id = (long long)json_object_get_int64(v);
            *chat_id = jint(o, "chat_id");
            rc = 0;
        }
    }
    json_object_put(o);
    return rc;
}

int tg_parse_approve_phrase(const char *text, char *hash8) {
    hash8[0] = '\0';
    if (!text) return 0;
    const char *p = text;
    while (*p == ' ' || *p == '\t') p++;
    if (strncmp(p, "approve", 7) != 0) return 0;
    p += 7;
    if (*p != ' ' && *p != '\t') return 0;
    while (*p == ' ' || *p == '\t') p++;
    for (int i = 0; i < 8; i++, p++) {
        char c = *p;
        int ok = (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') ||
                 (c >= 'A' && c <= 'F');
        if (!ok) return 0;
        hash8[i] = (char)tolower((unsigned char)c);
    }
    hash8[8] = '\0';
    while (*p == ' ' || *p == '\t' || *p == '\r' || *p == '\n') p++;
    return *p == '\0';
}

/* ------------------------------------------------- NDJSON socket contract */

int tg_parse_request(const char *line, struct tg_request *out) {
    memset(out, 0, sizeof(*out));
    out->chat_id = -1;
    out->esc_id = -1;
    out->timeout_s = -1;

    struct json_object *o = json_tokener_parse(line);
    if (!o) return -1;
    if (!json_object_is_type(o, json_type_object)) {
        json_object_put(o);
        return -2;
    }
    struct json_object *v;
    const char *auth = jstr(o, "auth");
    if (auth) {
        snprintf(out->auth, sizeof(out->auth), "%s", auth);
        json_object_put(o);
        return 0;
    }
    if (!json_object_object_get_ex(o, "method", &v) ||
        !json_object_is_type(v, json_type_string)) {
        json_object_put(o);
        return -3;
    }
    snprintf(out->method, sizeof(out->method), "%s", json_object_get_string(v));

    if (json_object_object_get_ex(o, "id", &v)) {
        if (json_object_is_type(v, json_type_string)) {
            out->id_is_string = 1;
            snprintf(out->id_str, sizeof(out->id_str), "%s",
                     json_object_get_string(v));
        } else {
            out->id = (long long)json_object_get_int64(v);
        }
    }
    struct json_object *p = jobj(o, "params");
    if (!p) p = o; /* flat form: fields beside "method" */

    const char *s;
    if ((s = jstr(p, "command"))) snprintf(out->command, sizeof(out->command), "%s", s);
    if ((s = jstr(p, "command_hash")))
        snprintf(out->command_hash, sizeof(out->command_hash), "%s", s);
    if ((s = jstr(p, "tier"))) snprintf(out->tier, sizeof(out->tier), "%s", s);
    if ((s = jstr(p, "verdicts"))) {
        snprintf(out->verdicts, sizeof(out->verdicts), "%s", s);
        out->has_verdicts = 1;
    } else {
        struct json_object *vo;
        if (json_object_object_get_ex(p, "verdicts", &vo) &&
            json_object_is_type(vo, json_type_object)) {
            const char *vs =
                json_object_to_json_string_ext(vo, JSON_C_TO_STRING_PLAIN);
            snprintf(out->verdicts, sizeof(out->verdicts), "%s", vs);
            out->has_verdicts = 1;
        }
    }
    out->has_chat_id = jhas_int(p, "chat_id", &out->chat_id);
    out->has_timeout = jhas_int(p, "timeout_s", &out->timeout_s);
    out->has_esc_id = jhas_int(p, "esc_id", &out->esc_id);
    if ((s = jstr(p, "nonce"))) {
        snprintf(out->nonce, sizeof(out->nonce), "%s", s);
        out->has_nonce = 1;
    }
    if ((s = jstr(p, "text"))) {
        snprintf(out->text, sizeof(out->text), "%s", s);
        out->has_text = 1;
    }
    json_object_put(o);
    return 0;
}

void tg_id_json(const struct tg_request *req, char *buf, size_t cap) {
    if (req->id_is_string)
        snprintf(buf, cap, "\"%s\"", req->id_str);
    else
        snprintf(buf, cap, "%lld", req->id);
}

char *tg_resp_error(const struct tg_request *req, const char *msg) {
    char idbuf[80];
    tg_id_json(req, idbuf, sizeof(idbuf));
    char *emsg = NULL;
    {
        struct json_object *s = json_object_new_string(msg ? msg : "error");
        const char *es = json_object_to_json_string_ext(s, JSON_C_TO_STRING_PLAIN);
        emsg = malloc(strlen(es) + 1);
        if (emsg) strcpy(emsg, es);
        json_object_put(s);
    }
    if (!emsg) return NULL;
    size_t n = strlen(idbuf) + strlen(emsg) + 32;
    char *out = malloc(n);
    if (out) snprintf(out, n, "{\"id\":%s,\"ok\":false,\"error\":%s}", idbuf, emsg);
    free(emsg);
    return out;
}

char *tg_resp_auth_ok(void) {
    struct json_object *o = json_object_new_object();
    if (!o) return NULL;
    json_object_object_add(o, "ok", json_object_new_boolean(1));
    json_object_object_add(o, "auth", json_object_new_string("ok"));
    json_object_object_add(o, "daemon",
                           json_object_new_string("numbat-telegramd"));
    return emit_json(o);
}

char *tg_resp_auth_bad(const char *why) {
    struct json_object *o = json_object_new_object();
    if (!o) return NULL;
    json_object_object_add(o, "ok", json_object_new_boolean(0));
    json_object_object_add(o, "error",
                           json_object_new_string(why ? why : "auth required"));
    return emit_json(o);
}
