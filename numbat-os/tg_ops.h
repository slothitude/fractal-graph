/* tg_ops.h — the injectable tdjson seam for numbat-telegramd (SPEC-37 M0).
 *
 * The five official tdjson entry points sit behind this table; dlopen is
 * ONE FILLER of it (tg_ops_dl.c) — the same seam shape as the kernel's
 * NUMBAT_STUB_DECIDER (d1decider.c:241-275). Tests fill it with
 * fake_tdjson.c so the whole daemon runs offline: no tdjson, no network.
 *
 * Semantics are tdjson's own (https://core.telegram.org/tdlib):
 *   create()            -> opaque client handle
 *   send(client, req)   -> queue a JSON request (async)
 *   receive(client, t)  -> next update or NULL; the returned string is
 *                          owned by tdjson and valid only until the NEXT
 *                          receive call — parse immediately
 *   execute(client,req) -> synchronous helper (resolved for completeness)
 *   destroy(client)
 */
#ifndef NUMBAT_TG_OPS_H
#define NUMBAT_TG_OPS_H

#include <stddef.h>

struct tg_ops {
    void *(*create)(void *ud);
    void (*send)(void *ud, void *client, const char *request);
    const char *(*receive)(void *ud, void *client, double timeout);
    const char *(*execute)(void *ud, void *client, const char *request);
    void (*destroy)(void *ud, void *client);
    void *ud; /* filler's context (dlopen handle / fake state) */
};

/* Fill `ops` from the real tdjson shared library: NUMBAT_TDJSON env first,
 * then the platform default names (tdjson.dll / libtdjson.so / .so.1) —
 * the loader telegram.c:307-356 uses, moved out of the kernel so the
 * daemon and the kernel share one law. Returns 1 on success; 0 on failure
 * with `problem` filled (the exact tried list + loader error). */
int tg_ops_fill_dlopen(struct tg_ops *ops, char *problem, size_t cap);

#endif /* NUMBAT_TG_OPS_H */
