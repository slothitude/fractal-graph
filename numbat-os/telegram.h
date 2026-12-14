/* telegram.h — the Telegram escalation organ (TDLib tdjson C interface).
 *
 * When the gate escalates (ESCALATE_HUMAN), the owner's Telegram gets the
 * command + verdicts with inline ✅ APPROVE / ❌ DENY buttons; the tap (or
 * silence) decides. tdjson is TDLib's shared library exposing a C API over
 * JSON: https://core.telegram.org/tdlib
 *
 * Fail-closed law: if tdjson or the credentials are absent, the organ
 * reports unavailable and every ask returns 0 (DENY) with a clear message
 * listing exactly what is needed. Silence = DENY.
 */
#ifndef NUMBAT_TELEGRAM_H
#define NUMBAT_TELEGRAM_H

#include <stddef.h>

/* Default wall-clock wait for the owner's tap on an escalation. */
#define TG_ESCALATE_TIMEOUT_DEFAULT 300

/* 1 if tdjson loaded AND the NUMBAT_TG_* env credentials are present.
 * Purely local check — no network, no TDLib client created. */
int telegram_available(void);

/* Ask the owner via Telegram. Returns 1 on an ✅ APPROVE tap, 0 on DENY,
 * silence/timeout, or ANY failure (fail closed). bot_token is the BotFather
 * token; chat_id is the owner chat. Destroys the TDLib client before
 * returning in every path. */
int telegram_ask(const char *command, const char *verdicts_json,
                 int timeout_s, const char *bot_token, long long chat_id);

/* ---- pure JSON payload builders (unit-tested, no TDLib calls) ----
 * Each returns a malloc'd JSON string (free() it) or NULL on OOM.
 * All inputs are embedded with json-c escaping, so malformed/hostile
 * input still yields valid JSON. */

/* setTdlibParameters for a bot: database "tdlib", no message DB, no secret
 * chats, device "numbat". api_id is the my.telegram.org application id. */
char *tg_build_auth_params(long long api_id, const char *api_hash);

/* sendMessage: the escalation text (command + verdicts + "Silence = DENY")
 * plus a replyMarkupInlineKeyboard with one row:
 * ✅ APPROVE (callback data "approve") / ❌ DENY (data "deny"). */
char *tg_build_send_message(long long chat_id, const char *command,
                            const char *verdicts_json, int timeout_s);

/* answerCallbackQuery acknowledgement for a tap. */
char *tg_build_answer_callback(const char *query_id);

#endif /* NUMBAT_TELEGRAM_H */
