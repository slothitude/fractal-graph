/* fake_tdjson.h — the scripted tdjson test double for numbat-telegramd
 * (SPEC-37 M0). Fills the same tg_ops table the real dlopen filler fills,
 * so the daemon runs offline: no tdjson library, no network, no Telegram.
 *
 * Scripting model:
 *   - A QUEUE of updates the daemon sees, one per receive() call. By
 *     default the queue is seeded with the full bot authorization stream
 *     ending at authorizationStateReady; a test may re-seed or fail it.
 *   - Every request the daemon SENDS is recorded (fake_td_sent) for
 *     assertions; a sendMessage automatically scripts its
 *     updateMessageSendSucceeded receipt (next message id from a counter).
 *   - Tests push inbound acts (callback queries, owner text, edits) with
 *     proper TDLib shapes — callback data base64-encoded, exactly like the
 *     real wire — then step the daemon's event loop.
 */
#ifndef NUMBAT_FAKE_TDJSON_H
#define NUMBAT_FAKE_TDJSON_H

#include "tg_ops.h"

/* Fill ops with the fake and reset all scripting state (auth stream seeded
 * and ready to drive to authorizationStateReady). */
void tg_ops_fill_fake(struct tg_ops *ops);

/* ---- scripting ---- */
void fake_td_reset(void);                          /* clear + reseed auth */
void fake_td_set_auth_error(const char *message);  /* error update instead */
void fake_td_set_no_ready(void);                   /* stream never reaches Ready */
void fake_td_queue_raw(const char *update_json);   /* front of nothing — tail */
void fake_td_set_silent_ticks(int n);              /* n receive()s return NULL */

void fake_td_queue_callback_query(long long message_id, long long chat_id,
                                  long long user_id, const char *data_raw);
void fake_td_queue_text(long long chat_id, long long user_id,
                        long long reply_to, long long message_id,
                        const char *text, int forwarded);
void fake_td_queue_edited(long long chat_id, long long message_id);
void fake_td_set_next_message_id(long long id);

/* M5: arm the scripted owner act — every outbound escalation message is
 * answered at once ("approve" = tap on R0/R1, typed phrase on R2;
 * "deny" = the deny tap; NULL/"none" = disarmed). tg_ops_fill_fake also
 * reads it from env NUMBAT_FAKE_ACT (+ NUMBAT_FAKE_CHAT /
 * NUMBAT_FAKE_USER, defaults 100/200) so a SPAWNED stub daemon can be
 * scripted from the test; an explicit call always wins for in-process
 * tests. */
void fake_td_set_auto_act(const char *mode, long long chat_id,
                          long long user_id);

/* ---- assertions ---- */
int fake_td_sent_count(void);
const char *fake_td_sent(int i);            /* i-th request the daemon sent */
const char *fake_td_find_sent(const char *substring); /* last match or NULL */
int fake_td_auth_ready(void);               /* the Ready update was delivered */

#endif /* NUMBAT_FAKE_TDJSON_H */
