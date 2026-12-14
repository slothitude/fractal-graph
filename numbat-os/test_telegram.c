/* test_telegram.c — honest offline checks for the Telegram escalation organ.
 *
 * The JSON payload builders are pure functions (json-c in, string out), so
 * they are unit-tested everywhere: valid JSON, correct @type fields, inline
 * keyboard structure, base64 callback data (tdjson encodes bytes as base64),
 * and malformed input (empty/NULL command, hostile escaping) still yielding
 * valid JSON.
 *
 * The LIVE path (tdjson client, bot auth, real buttons) is owner-gated: when
 * the library or the NUMBAT_TG_* env is absent the test prints
 * "SKIP: tdjson not present" instead of failing, and additionally asserts
 * that telegram_ask() fails closed (returns 0). When everything IS present
 * the live ask is still skipped — a selftest must not page the owner.
 *
 * The whole body compiles only under -DNUMBAT_TELEGRAM_TEST so the plain
 * `gcc -o numbat *.c -lcurl -ljson-c -ldl` build is untouched (two mains
 * would not link). selftest.sh builds it:
 *   gcc -DNUMBAT_TELEGRAM_TEST -o test_telegram telegram.c test_telegram.c
 *       -ljson-c -ldl
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <json-c/json.h>

#include "telegram.h"

#if defined(_WIN32)
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#else
#include <dlfcn.h>
#endif

#ifdef NUMBAT_TELEGRAM_TEST

static int lib_loadable(const char *path) {
#if defined(_WIN32)
    HMODULE h = LoadLibraryA(path);
    if (!h) return 0;
    FreeLibrary(h);
    return 1;
#else
    void *h = dlopen(path, RTLD_NOW | RTLD_LOCAL);
    if (!h) return 0;
    dlclose(h);
    return 1;
#endif
}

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

/* local mirrors of the json-c navigation helpers (telegram.c keeps its own) */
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

static struct json_object *jarr(struct json_object *o, const char *key) {
    struct json_object *v;
    if (!json_object_object_get_ex(o, key, &v)) return NULL;
    if (!json_object_is_type(v, json_type_array)) return NULL;
    return v;
}

static void test_auth_params(void) {
    char *s = tg_build_auth_params(963852LL, "deadbeefHASH");
    check(s != NULL, "auth: builder returns a string");
    if (!s) return;
    struct json_object *o = json_tokener_parse(s);
    check(o != NULL, "auth: valid JSON");
    if (!o) { free(s); return; }
    const char *t = jstr(o, "@type");
    check(t && !strcmp(t, "setTdlibParameters"), "auth: @type setTdlibParameters");
    const char *db = jstr(o, "database_directory");
    check(db && !strcmp(db, "tdlib"), "auth: database_directory tdlib");
    struct json_object *v;
    check(json_object_object_get_ex(o, "use_message_database", &v) &&
              !json_object_get_boolean(v),
          "auth: use_message_database false");
    check(json_object_object_get_ex(o, "use_secret_chats", &v) &&
              !json_object_get_boolean(v),
          "auth: use_secret_chats false");
    check(json_object_object_get_ex(o, "api_id", &v) &&
              json_object_get_int(v) == 963852,
          "auth: api_id numeric (int32 field -> JSON number)");
    const char *h = jstr(o, "api_hash");
    check(h && !strcmp(h, "deadbeefHASH"), "auth: api_hash round-trips");
    const char *dev = jstr(o, "device_model");
    check(dev && !strcmp(dev, "numbat"), "auth: device_model numbat");
    const char *lang = jstr(o, "system_language_code");
    check(lang && !strcmp(lang, "en"), "auth: system_language_code en");
    const char *ver = jstr(o, "application_version");
    check(ver && !strcmp(ver, "1.0"), "auth: application_version 1.0");
    json_object_put(o);
    free(s);

    /* edge input: absurd api_id still yields valid JSON */
    char *big = tg_build_auth_params(9999999999999LL, "");
    check(big != NULL && json_tokener_parse(big) != NULL,
          "auth: absurd api_id still valid JSON");
    free(big);
}

static void test_send_message(void) {
    char *s = tg_build_send_message(12345678901LL, "ls -la",
                                    "{\"authorize\":0.62,\"risk\":3}", 120);
    check(s != NULL, "send: builder returns a string");
    if (!s) return;
    struct json_object *o = json_tokener_parse(s);
    check(o != NULL, "send: valid JSON");
    if (!o) { free(s); return; }

    const char *t = jstr(o, "@type");
    check(t && !strcmp(t, "sendMessage"), "send: @type sendMessage");
    struct json_object *v;
    check(json_object_object_get_ex(o, "chat_id", &v) &&
              json_object_get_int64(v) == 12345678901LL,
          "send: chat_id numeric (int53 field -> JSON number)");

    struct json_object *content = jobj(o, "input_message_content");
    check(content != NULL, "send: input_message_content present");
    const char *ct = content ? jstr(content, "@type") : NULL;
    check(ct && !strcmp(ct, "inputMessageText"),
          "send: input_message_content @type inputMessageText");
    const char *body = content ? jstr(content, "text") : NULL;
    check(body && strstr(body, "command: ls -la") != NULL,
          "send: text carries the command");
    check(body && strstr(body, "{\"authorize\":0.62,\"risk\":3}") != NULL,
          "send: text carries the verdicts");
    check(body && strstr(body, "Silence = DENY") != NULL,
          "send: text states Silence = DENY");

    struct json_object *markup = jobj(o, "reply_markup");
    check(markup != NULL, "send: reply_markup present");
    const char *mt = markup ? jstr(markup, "@type") : NULL;
    check(mt && !strcmp(mt, "replyMarkupInlineKeyboard"),
          "send: reply_markup @type replyMarkupInlineKeyboard");
    struct json_object *rows = markup ? jarr(markup, "rows") : NULL;
    check(rows && json_object_array_length(rows) == 1,
          "send: exactly one keyboard row");
    struct json_object *row =
        rows ? json_object_array_get_idx(rows, 0) : NULL;
    check(row != NULL, "send: row present");
    struct json_object *btns = row ? jarr(row, "buttons") : NULL;
    check(btns && json_object_array_length(btns) == 2,
          "send: row has two buttons");

    struct json_object *b_ok =
        btns ? json_object_array_get_idx(btns, 0) : NULL;
    struct json_object *b_no =
        btns ? json_object_array_get_idx(btns, 1) : NULL;
    const char *ok_t = b_ok ? jstr(b_ok, "@type") : NULL;
    check(ok_t && !strcmp(ok_t, "keyboardButtonCallback"),
          "send: approve button is keyboardButtonCallback");
    const char *ok_text = b_ok ? jstr(b_ok, "text") : NULL;
    check(ok_text && strstr(ok_text, "APPROVE") != NULL,
          "send: approve button text");
    const char *ok_data = b_ok ? jstr(b_ok, "data") : NULL;
    check(ok_data && !strcmp(ok_data, "YXBwcm92ZQ=="),
          "send: approve callback data base64(\"approve\")");
    const char *no_t = b_no ? jstr(b_no, "@type") : NULL;
    check(no_t && !strcmp(no_t, "keyboardButtonCallback"),
          "send: deny button is keyboardButtonCallback");
    const char *no_text = b_no ? jstr(b_no, "text") : NULL;
    check(no_text && strstr(no_text, "DENY") != NULL,
          "send: deny button text");
    const char *no_data = b_no ? jstr(b_no, "data") : NULL;
    check(no_data && !strcmp(no_data, "ZGVueQ=="),
          "send: deny callback data base64(\"deny\")");

    json_object_put(o);
    free(s);
}

static void test_answer_callback(void) {
    char *s = tg_build_answer_callback("4839204839204839");
    check(s != NULL, "answer: builder returns a string");
    if (!s) return;
    struct json_object *o = json_tokener_parse(s);
    check(o != NULL, "answer: valid JSON");
    if (!o) { free(s); return; }
    const char *t = jstr(o, "@type");
    check(t && !strcmp(t, "answerCallbackQuery"),
          "answer: @type answerCallbackQuery");
    /* query_id is an int64 in TDLib -> a JSON STRING in tdjson */
    struct json_object *v;
    check(json_object_object_get_ex(o, "query_id", &v) &&
              json_object_is_type(v, json_type_string) &&
              !strcmp(json_object_get_string(v), "4839204839204839"),
          "answer: query_id is the JSON string TDLib expects");
    json_object_put(o);
    free(s);
}

static void test_malformed_input(void) {
    /* empty command and NULL fields must still produce valid JSON */
    char *s = tg_build_send_message(1LL, "", NULL, 0);
    check(s != NULL, "malformed: empty command builds");
    if (s) {
        struct json_object *o = json_tokener_parse(s);
        check(o != NULL, "malformed: empty command still valid JSON");
        if (o) {
            struct json_object *c = jobj(o, "input_message_content");
            const char *body = c ? jstr(c, "text") : NULL;
            check(body && strstr(body, "Silence = DENY") != NULL,
                  "malformed: empty command keeps the DENY-on-silence line");
            json_object_put(o);
        }
        free(s);
    }
    /* hostile payload: quotes, backslashes, newline, braces, unicode */
    const char *nasty = "echo \"a;b\" 'x' $(id) \\ `t` \n {\n} ✔ dispose";
    char *h = tg_build_send_message(2LL, nasty, "{\"p\":0.5}", 30);
    check(h != NULL, "malformed: hostile command builds");
    if (h) {
        struct json_object *o = json_tokener_parse(h);
        check(o != NULL, "malformed: hostile command still valid JSON");
        if (o) {
            struct json_object *c = jobj(o, "input_message_content");
            const char *body = c ? jstr(c, "text") : NULL;
            check(body && strstr(body, nasty) != NULL,
                  "malformed: hostile command round-trips unharmed");
            json_object_put(o);
        }
        free(h);
    }
}

static void test_live_path(void) {
    /* Which skip notice is honest here? Probe for the library the same way
     * telegram.c does (NUMBAT_TDJSON override first, then the platform name). */
    const char *env = getenv("NUMBAT_TDJSON");
    int lib_ok = 0;
    if (env && *env) lib_ok = lib_loadable(env);
    if (!lib_ok)
#if defined(_WIN32)
        lib_ok = lib_loadable("tdjson.dll");
#else
        lib_ok = lib_loadable("libtdjson.so") || lib_loadable("libtdjson.so.1");
#endif

    int avail = telegram_available();
    if (!lib_ok) {
        printf("SKIP: tdjson not present — live telegram path untested\n");
        check(avail == 0, "live: unavailable when tdjson absent");
    } else if (!avail) {
        printf("SKIP: tdjson present but NUMBAT_TG_* env unset — live path "
               "untested\n");
        check(avail == 0, "live: unavailable when credentials absent");
    } else {
        printf("SKIP: tdjson + credentials present — live ask NOT exercised "
               "by the selftest (it would page the owner)\n");
    }
    if (!avail)
        check(telegram_ask("ls -la", "{}", 1, NULL, 0) == 0,
              "live: telegram_ask fails closed (returns 0) when unavailable");
}

int main(void) {
    printf("numbat telegram selftest (offline)\n");
    test_auth_params();
    test_send_message();
    test_answer_callback();
    test_malformed_input();
    test_live_path();
    printf("---\n%d passed, %d failed\n", g_pass, g_fail);
    return g_fail ? 1 : 0;
}
#endif /* NUMBAT_TELEGRAM_TEST */
