/* tgdclient.h — the KERNEL's thin client to numbat-telegramd (SPEC-37 M5).
 *
 * The winning shape of the spec's §3.1 argument: the kernel is a thin
 * client, the daemon is always-on, the boundary is NDJSON — the same law
 * as d1decider.c toward /v1/systemone, transported over tgsock (no fork,
 * no /bin/sh, portable where runner.c is not).
 *
 * Trust law (§3.3): the kernel NEVER trusts the transport. The client
 * returns what the daemon said; the DECISION is made by tgd_approves(),
 * which approves only when the daemon's decision is "approved" AND its
 * command_hash equals the kernel's own recomputed sha256 of its own
 * command. Anything else — denied, expired, pending, mismatched hash,
 * transport error, daemon death (EOF) — is NOT an approval.
 *
 * Token law: the daemon writes <socket>.token (0600) beside the socket.
 * If that file exists the client authenticates with it as the FIRST line;
 * on Windows the file is REQUIRED (AF_UNIX there has no peer
 * credentials); on Linux peer-credential auth may stand alone.
 *
 * Fail-closed: every error path returns -1 and fills `err` with the
 * reason (never credential material); the caller answers DENY.
 */
#ifndef NUMBAT_TGDCLIENT_H
#define NUMBAT_TGDCLIENT_H

#include <stddef.h>

#include "tgsock.h"

struct tgd;

/* Connect + authenticate. `socket_path` is the AF_UNIX socket file;
 * "<socket_path>.token" is read for the auth line when present (required
 * on Windows). Returns the connection or NULL with `err` filled. */
struct tgd *tgd_connect(const char *socket_path, char *err, size_t cap);
void tgd_close(struct tgd *t);

/* send_escalation: queue the ask with the daemon; fills esc_id (and
 * message_id when non-NULL). timeout_s is the ESCALATION window (the
 * daemon's expires_at), not the wait for this call. 0 ok; -1 with err. */
int tgd_send_escalation(struct tgd *t, const char *command,
                        const char *command_hash, const char *tier,
                        const char *verdicts_json, int timeout_s,
                        long long *esc_id, long long *message_id, char *err,
                        size_t cap);

/* poll_approval: blocks up to timeout_s (plus transport slack) for the
 * verdict. decision ∈ approved|denied|expired|pending; command_hash is
 * the daemon's 64-hex record of the escalated command — the caller
 * compares it against its OWN recomputed hash via tgd_approves(). 0 ok;
 * -1 transport error / EOF / timeout with err (daemon death mid-poll is
 * exactly this — escalate-denied, never a hang, never an assume-yes). */
int tgd_poll_approval(struct tgd *t, long long esc_id, int timeout_s,
                      char *decision, size_t dcap, char *how, size_t hcap,
                      char *command_hash65, char *ledger_head65, char *err,
                      size_t cap);

/* THE kernel law (§3.3), pure: 1 only when decision is "approved" AND
 * returned_hash equals own_hash byte for byte. Mismatch → 0 → the kernel
 * records escalate-denied against the esc_id. */
int tgd_approves(const char *decision, const char *returned_hash,
                 const char *own_hash);

#endif /* NUMBAT_TGDCLIENT_H */
