/* tdjson_smoke.c — the credential-free tdjson load smoke (SPEC-37).
 *
 * Proves the tg_ops dlopen seam works against the REAL tdjson shared
 * library WITHOUT any credentials and without creating a Telegram
 * session: fill the ops table (tg_ops_fill_dlopen — the same loader the
 * daemon and the kernel organ use), create a client, run the one
 * synchronous tdjson call that needs no authorization
 * (setLogVerbosityLevel via td_json_client_execute), and optionally ask
 * the library's version (td_execute getOption — answered by most builds
 * even pre-auth; honestly reported when it is not).
 *
 * No network, no auth, no env credentials read. Path resolution:
 * NUMBAT_TDJSON env first, then the platform default — or argv[1].
 * Any "@type":"error" is printed and fails the smoke; a NULL reply to
 * setLogVerbosityLevel is SUCCESS (tdjson answers void requests with
 * nothing) — the load + entry points + execute path are what is proven.
 *
 * Build: gcc -O2 -Wall -o tdjson_smoke tg_ops_dl.c tdjson_smoke.c [-ldl]
 * Run:   ./tdjson_smoke [path-to-tdjson]
 *        (on Windows put the DLL's directory on PATH first so its
 *         libssl/libcrypto/libz deps resolve)
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "tg_ops.h"

#if defined(_WIN32)
#define TG_SETENV(n, v) setenv_win(n, v)
/* _putenv takes "NAME=VALUE"; build the line (n and v need not be literals) */
static int setenv_win(const char *n, const char *v) {
    char spec[1200];
    snprintf(spec, sizeof(spec), "%s=%s", n, v);
    return _putenv(spec);
}
#else
#define TG_SETENV(n, v) setenv(n, v, 1)
#endif

int main(int argc, char **argv) {
    if (argc > 1) {
        /* explicit path wins: stage it as NUMBAT_TDJSON for the filler */
        if (TG_SETENV("NUMBAT_TDJSON", argv[1]) != 0) {
            printf("SMOKE FAIL: cannot stage NUMBAT_TDJSON=%s\n", argv[1]);
            return 1;
        }
    }
    struct tg_ops ops;
    char problem[512];
    if (!tg_ops_fill_dlopen(&ops, problem, sizeof(problem))) {
        printf("SMOKE FAIL: %s\n", problem);
        return 1;
    }
    printf("loaded: all five tdjson entry points resolved\n");

    void *client = ops.create(ops.ud);
    if (!client) {
        printf("SMOKE FAIL: td_json_client_create returned NULL\n");
        return 1;
    }
    printf("client created\n");

    int fails = 0;
    const char *r = ops.execute(
        ops.ud, client, "{\"@type\":\"setLogVerbosityLevel\",\"verbosity_level\":0}");
    if (r && strstr(r, "\"@type\":\"error\"")) {
        printf("SMOKE FAIL: setLogVerbosityLevel errored: %.200s\n", r);
        fails++;
    } else {
        printf("execute setLogVerbosityLevel: %s\n",
               r && *r ? r : "ok (void reply)");
    }

    /* most builds answer the version query synchronously; a refusal is
     * recorded, not failed — the seam is what this smoke proves */
    r = ops.execute(ops.ud, client, "{\"@type\":\"getOption\",\"name\":\"version\"}");
    if (r && *r)
        printf("execute getOption version: %.200s\n", r);
    else
        printf("execute getOption version: not answered pre-auth (recorded, "
               "not a failure)\n");

    ops.destroy(ops.ud, client);
    printf("client destroyed\n");
    if (fails) {
        printf("SMOKE FAILED\n");
        return 1;
    }
    printf("SMOKE OK — the real tdjson loads and answers through tg_ops\n");
    return 0;
}
