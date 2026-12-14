/* tgproto.h — the pure protocol layer of numbat-telegramd (SPEC-37 M1).
 *
 * Everything here is a pure function: JSON in, JSON out, no sockets, no
 * clocks, no state — the same law as telegram.c's pure payload builders
 * that test_telegram.c unit-tests. Three groups:
 *   1. TDLib request builders (auth handshake, escalation message with the
 *      inline keyboard, callback ack) — tdjson wire facts: int64 fields
 *      that identify objects are JSON strings (query_id), other int53/32
 *      fields are JSON numbers (chat_id, message ids), bytes fields are
 *      base64 strings (callback data).
 *   2. TDLib update parsers (callback queries, new messages, edit
 *      notifications, send receipts).
 *   3. The socket NDJSON contract: request parse + response encode.
 */
#ifndef NUMBAT_TGPROTO_H
#define NUMBAT_TGPROTO_H

#include <stddef.h>

/* ---- base64 (tdjson encodes bytes fields this way) ---- */
char *tg_b64_encode(const char *raw);                        /* malloc'd */
int tg_b64_decode(const char *b64, char *out, size_t cap);   /* 0 ok, -1 bad */

/* ---- TDLib request builders (malloc'd JSON strings, free() them) ---- */

/* setTdlibParameters for a bot; database_directory moves to the daemon's
 * state dir (SPEC-37 §3.6) — no message database, no secret chats.
 * (Not the kernel organ's tg_build_auth_params: same wire shape, daemon
 * naming, no header collision.) */
char *tg_build_tdlib_params(long long api_id, const char *api_hash,
                            const char *db_dir);
char *tg_build_token_request(const char *bot_token); /* checkAuthenticationBotToken */
char *tg_build_db_key_request(void);                 /* checkDatabaseEncryptionKey */
char *tg_build_close_request(void);                  /* graceful close */
char *tg_build_answer_callback(const char *query_id);

/* The escalation message (leg 1 of §3.4). Body carries command + tier +
 * verdicts + hash8 + expiry (the human-readable binding); callback_data
 * carries ONLY a server-side lookup key, never a payload (TDLIB-DESIGN §d):
 * base64("esc:<id>:approve") / base64("esc:<id>:deny").
 * R0/R1 -> one row, ✅ APPROVE + ❌ DENY.
 * R2    -> DENY-only keyboard: a tap can NEVER approve; the message tells
 *          the owner to type `approve <hash8>` instead (SPEC-37 §3.3). */
char *tg_build_escalation_message(long long esc_id, long long chat_id,
                                  int tier_r2, const char *command,
                                  const char *tier_name,
                                  const char *verdicts_json,
                                  const char *command_hash,
                                  long long expires_at, long long timeout_s);

/* The outcome message (leg 4 of §3.4, M4) — the reply leg sent back to
 * the chat after the escalation resolves. NO command text: the command
 * lives only in the escalation message and the kernel's rounds.jsonl
 * (§3.2); the reply names esc_id + decision + how + hash8. No keyboard. */
char *tg_build_outcome_message(long long esc_id, long long chat_id,
                               const char *decision, const char *how,
                               const char *hash8);

/* The watchdog digest (M6) — plain text, no keyboard, no daemon-added
 * material: what arrives is exactly what the caller asked to send. */
char *tg_build_digest_message(long long chat_id, const char *text);

/* ---- TDLib update parsers (0 ok, -1 shape wrong / not that update) ---- */

struct tg_cbq {
    char query_id[64];
    long long user_id;    /* -1 when absent */
    long long chat_id;
    long long message_id; /* the escalation message the button sits on */
    char data[128];       /* callback_data, DECODED from base64 */
};
int tg_parse_cbq(const char *update_json, struct tg_cbq *out);

struct tg_msg {
    long long id;
    long long chat_id;
    long long user_id;    /* -1 when absent */
    long long reply_to;   /* -1 when not a reply */
    char text[2048];
    int forwarded;        /* forward_info present */
};
int tg_parse_message(const char *update_json, struct tg_msg *out);

int tg_parse_edited(const char *update_json, long long *chat_id,
                    long long *message_id);
int tg_parse_send_receipt(const char *update_json, long long *chat_id,
                          long long *message_id);
int tg_update_type(const char *update_json, char *out, size_t cap);

/* The R2 second factor: `approve <hash8>` — exactly the phrase, optional
 * leading/trailing whitespace, 8 hex digits (case-insensitive; written out
 * lowercase). Anything else is not a confirm. 1 ok and fills hash8. */
int tg_parse_approve_phrase(const char *text, char *hash8 /* >= 9 bytes */);

/* ---- the socket NDJSON contract ---- */

struct tg_request {
    char method[32];        /* "" for a pure auth line */
    char auth[128];         /* {"auth":"..."} */
    long long id;
    int id_is_string;
    char id_str[64];
    /* send_escalation params */
    char command[2048];
    char command_hash[65];
    char tier[8];
    char verdicts[1024];    /* string form (object form is re-serialized) */
    int has_verdicts;
    long long chat_id;
    int has_chat_id;
    long long timeout_s;
    int has_timeout;
    char nonce[64];         /* optional anti-replay id (M6); burned on use */
    int has_nonce;
    /* poll_approval params */
    long long esc_id;
    int has_esc_id;
    /* send_digest params (M6) */
    char text[2048];
    int has_text;
};
/* Parse one NDJSON line. 0 ok; -1 malformed JSON; -2 not a JSON object;
 * -3 missing/ill-typed "method". Unknown methods still parse (the daemon
 * answers them with an error — SPEC-37 M1 gate). */
int tg_parse_request(const char *line, struct tg_request *out);

/* The id value verbatim, as JSON text ("5" or "\"abc\""). */
void tg_id_json(const struct tg_request *req, char *buf, size_t cap);

/* Response builders (malloc'd NDJSON lines without the trailing newline). */
char *tg_resp_error(const struct tg_request *req, const char *msg);
char *tg_resp_auth_ok(void);
char *tg_resp_auth_bad(const char *why);

#endif /* NUMBAT_TGPROTO_H */
