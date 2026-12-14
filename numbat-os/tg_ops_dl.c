/* tg_ops_dl.c — the REAL filler of tg_ops: dlopen/LoadLibrary tdjson.
 *
 * Loader logic reused from telegram.c:307-356 (NUMBAT_TDJSON env override
 * first, then platform defaults; all five entry points must resolve or the
 * load fails). The daemon never links tdjson — it either finds it at
 * runtime (owner-gated, TELEGRAM.md §1) or refuses to start loudly
 * (SPEC-37 §3.5 step 1, exit 2).
 */
#include "tg_ops.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stddef.h>

#if defined(_WIN32)
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
typedef HMODULE tg_lib_t;
static tg_lib_t tg_open(const char *path) { return LoadLibraryA(path); }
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
static void *tg_sym(tg_lib_t h, const char *name) { return dlsym(h, name); }
static void tg_close(tg_lib_t h) {
    if (h) dlclose(h);
}
static const char *tg_err(void) { return dlerror(); }
#endif

typedef void *(*td_create_t)(void);
typedef void (*td_send_t)(void *, const char *);
typedef const char *(*td_recv_t)(void *, double);
typedef const char *(*td_exec_t)(void *, const char *);
typedef void (*td_destroy_t)(void *);

struct tg_dl {
    tg_lib_t lib;
    td_create_t create;
    td_send_t send;
    td_recv_t receive;
    td_exec_t execute;
    td_destroy_t destroy;
};

static void *dl_create(void *ud) {
    return ((struct tg_dl *)ud)->create();
}
static void dl_send(void *ud, void *client, const char *request) {
    ((struct tg_dl *)ud)->send(client, request);
}
static const char *dl_receive(void *ud, void *client, double timeout) {
    return ((struct tg_dl *)ud)->receive(client, timeout);
}
static const char *dl_execute(void *ud, void *client, const char *request) {
    return ((struct tg_dl *)ud)->execute(client, request);
}
static void dl_destroy(void *ud, void *client) {
    ((struct tg_dl *)ud)->destroy(client);
}

int tg_ops_fill_dlopen(struct tg_ops *ops, char *problem, size_t cap) {
    if (problem && cap) problem[0] = '\0';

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
        if (problem)
            snprintf(problem, cap, "tdjson not loadable (tried: %s): %s",
                     tried, tg_err());
        return 0;
    }

    static const char *names[] = {"td_json_client_create",
                                  "td_json_client_send",
                                  "td_json_client_receive",
                                  "td_json_client_execute",
                                  "td_json_client_destroy"};
    static const size_t offs[] = {
        offsetof(struct tg_dl, create), offsetof(struct tg_dl, send),
        offsetof(struct tg_dl, receive), offsetof(struct tg_dl, execute),
        offsetof(struct tg_dl, destroy)};

    struct tg_dl *d = calloc(1, sizeof(*d));
    if (!d) {
        tg_close(h);
        if (problem)
            snprintf(problem, cap, "out of memory loading tdjson");
        return 0;
    }
    d->lib = h;
    for (int i = 0; i < 5; i++) {
        void *fn = tg_sym(h, names[i]);
        if (!fn) {
            if (problem)
                snprintf(problem, cap,
                         "symbol %s not found in the loaded tdjson", names[i]);
            tg_close(h);
            free(d);
            return 0;
        }
        memcpy((char *)d + offs[i], &fn, sizeof(void *));
    }

    ops->create = dl_create;
    ops->send = dl_send;
    ops->receive = dl_receive;
    ops->execute = dl_execute;
    ops->destroy = dl_destroy;
    ops->ud = d;
    return 1;
}
