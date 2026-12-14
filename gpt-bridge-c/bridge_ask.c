/*
 * bridge-c: one ask per invocation. The C twin of ask.cmd — a thin C entry
 * point that shells out to the gpt-bridge Python CLI, which does the actual
 * browser (playwright + Chrome) work.
 *
 *   ./bridge-c [--site gpt|claude|deepseek] [--timeout 300] "prompt"
 *
 * C11, libc only. Each invocation is a fresh process BY DESIGN: the Python
 * bridge's in-process ask is single-shot per interpreter (playwright loop
 * state cannot be reused), so there is nothing to keep warm across calls.
 */
#define _POSIX_C_SOURCE 200809L
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>

#define DEFAULT_SITE    "gpt"
#define DEFAULT_BRIDGE  "/tmp/gpt-bridge/gpt_bridge.py"
#define DEFAULT_TIMEOUT 300

/* --- growing buffer (compact version of minion.c's Buffer pattern) --- */
typedef struct {
    char *data;
    size_t len;
    size_t cap;
} Buffer;

static void buf_init(Buffer *b) {
    b->cap = 1024;
    b->len = 0;
    b->data = malloc(b->cap);
    if (b->data) b->data[0] = '\0';
}

static int buf_append_n(Buffer *b, const char *s, size_t n) {
    if (!b->data) return 0;
    if (n > SIZE_MAX - b->len - 1) return 0;
    size_t need = b->len + n + 1;
    if (need > b->cap) {
        size_t cap = b->cap;
        while (cap < need) {
            if (cap > SIZE_MAX / 2) return 0;
            cap *= 2;
        }
        char *p = realloc(b->data, cap);
        if (!p) return 0;
        b->data = p;
        b->cap = cap;
    }
    memcpy(b->data + b->len, s, n);
    b->len += n;
    b->data[b->len] = '\0';
    return 1;
}

static int buf_append(Buffer *b, const char *s) {
    return s ? buf_append_n(b, s, strlen(s)) : 1;
}

static void buf_free(Buffer *b) {
    free(b->data);
    b->data = NULL;
    b->len = b->cap = 0;
}

static void usage(const char *argv0) {
    fprintf(stderr,
        "Usage: %s [--site gpt|claude|deepseek] [--timeout SECONDS] \"prompt\"\n"
        "  prompt      the question to ask (single positional arg, required)\n"
        "  --site      web LLM to ask (default: gpt)\n"
        "  --timeout   seconds to wait for the answer (default: %d)\n"
        "Env: GPT_BRIDGE_PY  path to gpt_bridge.py (default: %s)\n",
        argv0, DEFAULT_TIMEOUT, DEFAULT_BRIDGE);
}

int main(int argc, char **argv) {
    const char *site = DEFAULT_SITE;
    long timeout = DEFAULT_TIMEOUT;
    const char *prompt = NULL;

    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--help") || !strcmp(argv[i], "-h")) {
            usage(argv[0]);
            return 0;
        } else if (!strcmp(argv[i], "--site") && i + 1 < argc) {
            site = argv[++i];
            if (strcmp(site, "gpt") && strcmp(site, "claude") && strcmp(site, "deepseek")) {
                fprintf(stderr, "bridge-c: unknown site '%s' (want gpt|claude|deepseek)\n", site);
                usage(argv[0]);
                return 2;
            }
        } else if (!strcmp(argv[i], "--timeout") && i + 1 < argc) {
            char *end = NULL;
            timeout = strtol(argv[++i], &end, 10);
            if (!end || *end != '\0' || timeout <= 0 || timeout > 86400) {
                fprintf(stderr, "bridge-c: --timeout wants seconds in 1..86400\n");
                return 2;
            }
        } else if (argv[i][0] == '-' && argv[i][1] != '\0') {
            fprintf(stderr, "bridge-c: unknown option '%s'\n", argv[i]);
            usage(argv[0]);
            return 2;
        } else if (!prompt) {
            prompt = argv[i];
        } else {
            fprintf(stderr, "bridge-c: only one prompt allowed ('%s' after '%s')\n",
                    argv[i], prompt);
            return 2;
        }
    }

    if (!prompt || !*prompt) {
        fprintf(stderr, "bridge-c: a prompt is required\n");
        usage(argv[0]);
        return 2;
    }

    const char *bridge_py = getenv("GPT_BRIDGE_PY");
    if (!bridge_py || !*bridge_py) bridge_py = DEFAULT_BRIDGE;

    /* python3 BRIDGE_PY --site SITE --timeout N -- 'ESCAPED'
     * POSIX single-quote dance: every ' in the prompt becomes '\'' so the
     * shell sees one literal argument. */
    Buffer cmd;
    buf_init(&cmd);
    int ok = buf_append(&cmd, "python3 ") && buf_append(&cmd, bridge_py) &&
             buf_append(&cmd, " --site ") && buf_append(&cmd, site) &&
             buf_append(&cmd, " --timeout ");
    if (ok) {
        char num[32];
        snprintf(num, sizeof(num), "%ld", timeout);
        ok = buf_append(&cmd, num);
    }
    ok = ok && buf_append(&cmd, " -- '");
    for (const char *p = prompt; ok && *p; p++) {
        if (*p == '\'') ok = buf_append(&cmd, "'\\''");
        else ok = buf_append_n(&cmd, p, 1);
    }
    ok = ok && buf_append(&cmd, "'");
    if (!ok) {
        fprintf(stderr, "bridge-c: out of memory\n");
        buf_free(&cmd);
        return 1;
    }

    FILE *pipe = popen(cmd.data, "r");
    buf_free(&cmd);
    if (!pipe) {
        fprintf(stderr, "bridge-c: could not start python3\n");
        return 1;
    }

    Buffer out;
    buf_init(&out);
    char chunk[4096];
    size_t n;
    while ((n = fread(chunk, 1, sizeof(chunk), pipe)) > 0)
        buf_append_n(&out, chunk, n);

    int status = pclose(pipe);
    int code = (status == -1) ? -1
             : (WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status));
    if (code != 0) {
        fprintf(stderr, "bridge-c: python bridge exited %d\n", code);
        if (out.len) fwrite(out.data, 1, out.len, stderr);
        else fprintf(stderr, "(no output captured)\n");
        buf_free(&out);
        return 1;
    }

    if (out.len) fwrite(out.data, 1, out.len, stdout);
    if (out.len == 0 || out.data[out.len - 1] != '\n') putchar('\n');
    buf_free(&out);
    return 0;
}
