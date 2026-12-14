/* main_telegramd.c — numbat-telegramd entry point (SPEC-37).
 *
 * ./numbat-telegramd [--socket PATH] [--tcp 127.0.0.1:PORT]
 *                    [--state-dir DIR] [--token-file PATH] [--token HEX]
 *                    [--require-token]
 *                    [--bind-chat CHAT_ID --owner USER_ID]
 *                    [--unbind-chat CHAT_ID]
 *
 * Startup is the §3.5 order — every refusal is LOUD with its exit code
 * (2 transport · 3 credentials · 4 ledger · 5 socket) and there is NO Bot
 * API fallback anywhere. bind_chat is a CONSOLE act (§3.1): it writes the
 * chat-bind record and exits — never a socket call, never a Telegram
 * message; a chat must not authorize itself by DMing the bot.
 *
 * Credentials (§3.6): NUMBAT_TG_API_ID / NUMBAT_TG_API_HASH /
 * NUMBAT_TG_TOKEN / NUMBAT_TG_CHAT_ID — env first; an optional ~/.env is
 * consulted for missing ones and NEVER overrides real env (the
 * telegram_organ.py law). Values are never printed, never ledgered.
 */
#define _POSIX_C_SOURCE 200809L
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "tgdaemon.h"
#include "tgsock.h"

#ifdef NUMBAT_STUB_TDJSON
/* the offline stub build (the numbat_stub precedent): the same daemon
 * against the fake_tdjson double — no tdjson, no network, runnable
 * anywhere; used by the tests and for owner-visible M0-M3 demos */
#include "fake_tdjson.h"
static struct tg_ops g_stub_ops;
#endif

static volatile sig_atomic_t g_stop = 0;

static void on_signal(int sig) {
    (void)sig;
    g_stop = 1;
}

/* ~/.env lookup that NEVER overrides the real environment (returns 1 and
 * fills `out` only when `name` is unset in env but present in ~/.env). */
static int envfile_get(const char *name, char *out, size_t cap) {
    if (getenv(name) && *getenv(name)) return 0; /* real env wins, always */
    const char *home = getenv("HOME");
#if defined(_WIN32)
    if (!home || !*home) home = getenv("USERPROFILE");
#endif
    if (!home || !*home) return 0;
    char path[1048];
    snprintf(path, sizeof(path), "%s/.env", home);
    FILE *f = fopen(path, "r");
    if (!f) return 0;
    char line[1024];
    int found = 0;
    while (!found && fgets(line, sizeof(line), f)) {
        char *p = line;
        while (*p == ' ' || *p == '\t') p++;
        if (*p == '#' || !*p || !strchr(p, '=')) continue;
        size_t n = strlen(p);
        while (n && (p[n - 1] == '\n' || p[n - 1] == '\r' || p[n - 1] == ' '))
            p[--n] = '\0';
        char *eq = strchr(p, '=');
        if (!eq) continue;
        *eq = '\0';
        char *key = p;
        char *val = eq + 1;
        while (*val == ' ' || *val == '\t') val++;
        size_t kn = strlen(key);
        while (kn && (key[kn - 1] == ' ' || key[kn - 1] == '\t'))
            key[--kn] = '\0';
        size_t vn = strlen(val);
        if (vn >= 2 && ((val[0] == '"' && val[vn - 1] == '"') ||
                        (val[0] == '\'' && val[vn - 1] == '\''))) {
            val[vn - 1] = '\0';
            val++;
        }
        if (!strcmp(key, name)) {
            snprintf(out, cap, "%s", val);
            found = 1;
        }
    }
    fclose(f);
    return found;
}

/* fills config credentials from env, falling back to ~/.env; returns the
 * four pointers into static storage (fine: read once at startup) */
static char g_api_id[128], g_api_hash[256], g_token[256], g_chat[64];

static void load_credentials(struct tg_daemon_config *cfg) {
    if (envfile_get("NUMBAT_TG_API_ID", g_api_id, sizeof(g_api_id)))
        cfg->api_id = g_api_id;
    if (envfile_get("NUMBAT_TG_API_HASH", g_api_hash, sizeof(g_api_hash)))
        cfg->api_hash = g_api_hash;
    if (envfile_get("NUMBAT_TG_TOKEN", g_token, sizeof(g_token)))
        cfg->bot_token = g_token;
    if (envfile_get("NUMBAT_TG_CHAT_ID", g_chat, sizeof(g_chat)))
        cfg->owner_chat = g_chat;
}

static void usage(const char *argv0) {
    fprintf(stderr,
            "Usage: %s [--socket PATH] [--tcp 127.0.0.1:PORT]\n"
            "                   [--state-dir DIR] [--token-file PATH]\n"
            "                   [--token HEX] [--require-token]\n"
            "                   [--bind-chat CHAT_ID --owner USER_ID]\n"
            "                   [--unbind-chat CHAT_ID]\n"
            "\n"
            "One always-on daemon owning the single TDLib client; kernels "
            "speak NDJSON over a permissioned local socket (SPEC-37).\n"
            "Startup refusals are loud: exit 2 transport · 3 credentials · "
            "4 ledger · 5 socket. No Bot API fallback, ever.\n",
            argv0);
}

int main(int argc, char **argv) {
    struct tg_daemon_config cfg;
    memset(&cfg, 0, sizeof(cfg));
    cfg.esc_timeout_default = TG_ESC_TIMEOUT_DEFAULT;
    cfg.err = stderr;

    const char *bind_chat = NULL, *bind_owner = NULL, *unbind_chat = NULL;
    char tcp_spec[256] = "";

    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--socket") && i + 1 < argc)
            cfg.socket_path = argv[++i];
        else if (!strcmp(argv[i], "--tcp") && i + 1 < argc) {
            snprintf(tcp_spec, sizeof(tcp_spec), "%s", argv[++i]);
            char *colon = strrchr(tcp_spec, ':');
            if (!colon) {
                fprintf(stderr, "--tcp wants 127.0.0.1:PORT\n");
                return 2;
            }
            *colon = '\0';
            cfg.tcp_host = tcp_spec;
            cfg.tcp_port = atoi(colon + 1);
            if (cfg.tcp_port < 0 || cfg.tcp_port > 65535) {
                fprintf(stderr, "--tcp port out of range\n");
                return 2;
            }
        } else if (!strcmp(argv[i], "--state-dir") && i + 1 < argc)
            cfg.state_dir = argv[++i];
        else if (!strcmp(argv[i], "--token-file") && i + 1 < argc)
            cfg.token_file = argv[++i];
        else if (!strcmp(argv[i], "--token") && i + 1 < argc)
            cfg.token = argv[++i];
        else if (!strcmp(argv[i], "--require-token"))
            cfg.require_token = 1;
        else if (!strcmp(argv[i], "--bind-chat") && i + 1 < argc)
            bind_chat = argv[++i];
        else if (!strcmp(argv[i], "--owner") && i + 1 < argc)
            bind_owner = argv[++i];
        else if (!strcmp(argv[i], "--unbind-chat") && i + 1 < argc)
            unbind_chat = argv[++i];
        else if (!strcmp(argv[i], "--help") || !strcmp(argv[i], "-h")) {
            usage(argv[0]);
            return 0;
        } else {
            fprintf(stderr, "unknown/underfed flag: %s\n", argv[i]);
            usage(argv[0]);
            return 2;
        }
    }
    if ((bind_chat && !bind_owner) || (!bind_chat && bind_owner)) {
        fprintf(stderr, "--bind-chat needs --owner (and vice versa)\n");
        return 2;
    }
    if (bind_chat && unbind_chat) {
        fprintf(stderr, "--bind-chat and --unbind-chat are exclusive\n");
        return 2;
    }
    if (!cfg.state_dir || !*cfg.state_dir) cfg.state_dir = "tg-daemon-state";

    if (tgsock_init() != 0) {
        fprintf(stderr, "numbat-telegramd: socket subsystem init failed\n");
        return 5;
    }
    signal(SIGINT, on_signal);
#if defined(SIGTERM) && !defined(_WIN32)
    signal(SIGTERM, on_signal);
#endif

    load_credentials(&cfg);
    if (bind_chat || unbind_chat)
        cfg.skip_socket = 1; /* a console act is a ledger act: steps 1-3
                                only — no socket, no token file */

#ifdef NUMBAT_STUB_TDJSON
    /* the fake replaces the TRANSPORT only — the credential law (exit 3)
     * is unchanged, so the stub still refuses to start without env */
    tg_ops_fill_fake(&g_stub_ops);
    cfg.ops_override = &g_stub_ops;
#endif

    struct tg_daemon *d = NULL;
    int code = tg_daemon_start(&cfg, &d);
    if (code != 0) { /* the reason + shopping list are already printed */
        tgsock_done();
        return code;
    }

    int rc = 0;
    if (bind_chat || unbind_chat) {
        char err[256] = "";
        int r;
        if (bind_chat) {
            r = tg_daemon_console_bind(d, strtoll(bind_chat, NULL, 10),
                                       strtoll(bind_owner, NULL, 10), err,
                                       sizeof(err));
            if (r == 0)
                printf("numbat-telegramd: chat %s bound to owner %s "
                       "(chat-bind recorded in %s/tg-ledger.jsonl)\n",
                       bind_chat, bind_owner, cfg.state_dir);
        } else {
            r = tg_daemon_console_unbind(d, strtoll(unbind_chat, NULL, 10),
                                         err, sizeof(err));
            if (r == 0)
                printf("numbat-telegramd: chat %s unbound (chat-unbind "
                       "recorded)\n",
                       unbind_chat);
        }
        if (r != 0) {
            fprintf(stderr, "numbat-telegramd: %s\n", err);
            rc = 1;
        }
    } else {
        long long chat = 0, owner = 0;
        int bound = tg_daemon_bound_chat(d, &chat, &owner);
        if (cfg.tcp_host)
            printf("numbat-telegramd: serving tcp %s:%d — state %s — %s"
                   "bound chat %lld (Ctrl-C stops)\n",
                   cfg.tcp_host, tg_daemon_tcp_port(d), cfg.state_dir,
                   bound ? "" : "NO ", chat);
        else
            printf("numbat-telegramd: serving %s — token file %s — state %s "
                   "— %sbound chat %lld (Ctrl-C stops)\n",
                   tg_daemon_socket_path(d), tg_daemon_token_path(d),
                   cfg.state_dir, bound ? "" : "NO ", chat);
        fflush(stdout);
        while (!g_stop)
            tg_daemon_poll(d, 200);
        printf("numbat-telegramd: stopping\n");
    }

    tg_daemon_free(d);
    tgsock_done();
    return rc;
}
