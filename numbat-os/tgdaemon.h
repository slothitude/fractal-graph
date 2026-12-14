/* tgdaemon.h — numbat-telegramd daemon core (SPEC-37).
 *
 * ONE always-on process owning ONE TDLib client for life; kernels speak
 * newline-delimited JSON over a permissioned local socket. The daemon
 * keeps NO authority state memory-only: tg-ledger.jsonl (written with the
 * kernel's own ledger.c) is the binding plane, replayed at startup —
 * memory is a cache, the ledger is the truth (§3.2).
 *
 * The core is portable: no fork, no /bin/sh, no POSIX-only syscalls in the
 * service path (runner.c's fork is a kernel issue, reported not fixed).
 * Single-threaded select() event loop — TDLib's single-receiver constraint
 * holds by construction (§3.1).
 *
 * Socket methods (the §e typed API): send_escalation, poll_approval (M2),
 * send_digest + receive_proposal (M6 — the watchdog lane and the owner
 * free-text queue, lowest trust, never executed). bind_chat stays
 * CONSOLE-ONLY. Every leg of §3.4 is a hash-chained ledger record
 * (M4); refusals that have no esc_id (rate-limited, replayed nonce,
 * unbound-chat text) land as a `refused` record — refused AND ledgered.
 * A per-chat anti-flood window (TG_RATE_ACTS / TG_RATE_WINDOW in
 * tgdaemon.c) and optional per-request nonces (burned on success) close
 * the replay/flood lane (M6).
 *
 * Startup is the §3.5 order; each step is a LOUD refusal with its exit
 * code, and tg_daemon_start RETURNS the code (main maps it to exit()):
 *   exit 2 — tdjson not loadable / transport unusable (+ NEED shopping list)
 *   exit 3 — credentials missing (named, never printed)
 *   exit 4 — ledger not writable / not replayable (a chain that cannot be
 *            re-verified must not serve approvals)
 *   exit 5 — socket bind / token file failed
 * There is NO Bot API fallback anywhere in this binary (§3.5).
 */
#ifndef NUMBAT_TGDAEMON_H
#define NUMBAT_TGDAEMON_H

#include <stddef.h>
#include <stdio.h>

#include "tg_ops.h"

/* Default escalation window: telegram.h:18's 300 s, single-sourced. */
#include "telegram.h"
#define TG_ESC_TIMEOUT_DEFAULT TG_ESCALATE_TIMEOUT_DEFAULT

#define TG_MAX_CLIENTS 16
#define TG_MAX_BINDS 8
#define TG_MAX_ESCS 256 /* resolved escs stay addressable (no slot reuse) */
#define TG_LINE_MAX 65536
/* per-chat anti-flood window (M6; deterministic under the injected clock) */
#define TG_RATE_ACTS 40
#define TG_RATE_WINDOW 60

struct tg_daemon_config {
    const char *socket_path;      /* AF_UNIX socket file */
    const char *tcp_host;         /* --tcp 127.0.0.1:PORT (wins over AF_UNIX) */
    int tcp_port;                 /* 0 allowed pre-bind; tests read it back */
    const char *state_dir;        /* tg-ledger.jsonl + tdlib-daemon/ live here */
    const char *token_file;       /* default: beside the socket / state dir */
    const char *token;            /* explicit token; else generated */
    int require_token;            /* force token auth even where peer creds
                                     exist (the Windows/--tcp law, testable
                                     on Linux too) */
    int skip_socket;              /* console-only act (--bind-chat): stop
                                     after step 3, no listener */
    long long esc_timeout_default;
    FILE *err;                    /* loud refusal/log sink; NULL = stderr */
    const struct tg_ops *ops_override; /* tests: the fake fills tg_ops */
    int force_loader_fail;        /* tests: pretend the dlopen filler failed */
    const char *api_id;           /* NULL = read env NUMBAT_TG_API_ID, etc. */
    const char *api_hash;
    const char *bot_token;
    const char *owner_chat;
};

struct tg_daemon;

/* Runs the §3.5 startup order. Returns 0, or the loud exit code 2-5 with
 * the reason + shopping list already printed to cfg->err. */
int tg_daemon_start(const struct tg_daemon_config *cfg, struct tg_daemon **out);
void tg_daemon_free(struct tg_daemon *d);

/* One event-loop step: sweep timers, pump TDLib updates, accept, read,
 * answer. Never blocks longer than timeout_ms. 0 ok, -1 fatal. */
int tg_daemon_poll(struct tg_daemon *d, int timeout_ms);

/* Console acts (§3.1: bind_chat is CONSOLE-ONLY — never a socket call,
 * never a Telegram message; a chat must not authorize itself by DMing the
 * bot). 0 ok, -1 refused with err filled. */
int tg_daemon_console_bind(struct tg_daemon *d, long long chat_id,
                           long long owner_user_id, char *err, size_t cap);
int tg_daemon_console_unbind(struct tg_daemon *d, long long chat_id,
                             char *err, size_t cap);

/* test/instrumentation accessors */
void tg_daemon_set_clock(struct tg_daemon *d, long long (*now)(void *ud),
                         void *ud);
const char *tg_daemon_token(const struct tg_daemon *d);
const char *tg_daemon_token_path(const struct tg_daemon *d);
const char *tg_daemon_socket_path(const struct tg_daemon *d);
int tg_daemon_tcp_port(const struct tg_daemon *d);
/* the single bound chat of single-chat v1 (1 + chat/owner, 0 none) */
int tg_daemon_bound_chat(const struct tg_daemon *d, long long *chat_id,
                         long long *owner_user_id);

#endif /* NUMBAT_TGDAEMON_H */
