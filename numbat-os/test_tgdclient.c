/* test_tgdclient.c — the KERNEL-side gate suite for SPEC-37 M5: the thin
 * client (--telegramd) against an in-repo FAKE daemon over a real
 * temp-dir socket.
 *
 *   - the pure kernel law: tgd_approves approves ONLY on decision
 *     "approved" AND the daemon's command_hash equal to the kernel's own
 *     recomputed sha256 (mismatch → escalate-denied — unit-tested).
 *   - END-TO-END: ./numbat_stub (the whole kernel, stub decider+proposer)
 *     against ./telegramd_stub (the whole daemon, fake tdjson) over a
 *     real AF_UNIX socket: a goal marked "escalate:" drives round 1 into
 *     ESCALATE_HUMAN; the scripted owner act (NUMBAT_FAKE_ACT) decides.
 *     escalate-allowed ONLY on the scripted approve + hash match; the
 *     scripted deny lands escalate-denied; both legs carry esc_id +
 *     command_hash in rounds.jsonl (M5 gate, POSIX spawn).
 *   - the hostile-daemon gate: a fork()ed fake that LIES (decision
 *     approved with a WRONG command_hash) must produce escalate-denied —
 *     the kernel never trusts the transport (§3.3).
 *   - daemon-absent: the loud note + terminal prompt fallback (§3.5,
 *     stdin EOF = deny).
 *
 * The spawn gates are POSIX-only (the kernel's runner.c is fork-based —
 * the known Windows gap, reported not fixed, SPEC-37 §7); the pure law
 * checks compile everywhere the kernel builds.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "sha256.h"
#include "tgdclient.h"
#include "tgsock.h"

#ifdef NUMBAT_TGDCLIENT_TEST

#if defined(_WIN32)
#include <direct.h>
#include <process.h>
#define TG_TEST_GETCWD _getcwd
#define TG_TEST_MKDIR(p) _mkdir(p)
#define TG_TEST_GETPID() _getpid()
#define TG_DIR_SEP "\\"
#else
#define TG_TEST_GETPID() getpid()
#include <signal.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>
#define TG_TEST_GETCWD getcwd
#define TG_TEST_MKDIR(p) mkdir((p), 0700)
#define TG_DIR_SEP "/"
#endif

static int g_fail = 0;
static int g_pass = 0;

static int check(int ok, const char *what) {
    if (ok) {
        g_pass++;
        printf("PASS  %s\n", what);
    } else {
        g_fail++;
        printf("FAIL  %s\n", what);
    }
    return ok;
}

static char g_base[512] = "";
static int g_seq = 0;

static const char *tmp_root(void) {
    if (g_base[0]) return g_base;
    char cwd[400];
    if (!TG_TEST_GETCWD(cwd, sizeof(cwd))) snprintf(cwd, sizeof(cwd), ".");
    snprintf(g_base, sizeof(g_base), "%s%stgdc-test-%d", cwd,
             TG_DIR_SEP, TG_TEST_GETPID() & 0xffff);
    return g_base;
}

static void tmp_dir(char *out /* >= 512 */) {
    snprintf(out, 512, "%.*s/case%d", 480, tmp_root(), g_seq++);
    TG_TEST_MKDIR(out);
}

static void rmtree(const char *path) {
    char cmd[1200];
#if defined(_WIN32)
    snprintf(cmd, sizeof(cmd), "rmdir /s /q \"%s\" >NUL 2>&1", path);
#else
    snprintf(cmd, sizeof(cmd), "rm -rf \"%s\"", path);
#endif
    if (system(cmd) != 0) {
        /* a cleanup failure is not a test failure - the dir is in tmp */
    }
}

static char *read_file(const char *path) {
    FILE *f = fopen(path, "rb");
    if (!f) return NULL;
    fseek(f, 0, SEEK_END);
    long n = ftell(f);
    fseek(f, 0, SEEK_SET);
    if (n < 0 || n > (1 << 20)) {
        fclose(f);
        return NULL;
    }
    char *buf = malloc((size_t)n + 1);
    if (!buf) {
        fclose(f);
        return NULL;
    }
    size_t got = fread(buf, 1, (size_t)n, f);
    fclose(f);
    buf[got] = '\0';
    return buf;
}

/* -------------------------------------------------- the pure kernel law */

static void test_approves_law(void) {
    const char *own = "5f1b1a5d0e0f5e1c1a2b3c4d5e6f70819a2b3c4d5e6f70819a2b3c"
                      "4d5e6f7081";
    char wrong[65];
    snprintf(wrong, sizeof(wrong), "%s", own);
    wrong[0] = own[0] == '0' ? '1' : '0';

    check(tgd_approves("approved", own, own) == 1,
          "law: approved + matching hash = the ONLY approval");
    check(tgd_approves("approved", wrong, own) == 0,
          "law: a mismatched command_hash NEVER approves (mismatch -> "
          "escalate-denied)");
    check(tgd_approves("denied", own, own) == 0, "law: denied never approves");
    check(tgd_approves("expired", own, own) == 0,
          "law: expired (= deny) never approves");
    check(tgd_approves("pending", own, own) == 0,
          "law: pending never approves");
    check(tgd_approves("", own, own) == 0, "law: empty decision never approves");
    check(tgd_approves(NULL, own, own) == 0, "law: NULL decision never approves");
    check(tgd_approves("approved", NULL, own) == 0,
          "law: NULL returned hash never approves");
    check(tgd_approves("approved", "abc", own) == 0,
          "law: a short hash never approves");
}

/* ------------------------------------------------ the POSIX spawn gates */

#if !defined(_WIN32)

/* wait (bounded) for the socket file to appear */
static void wait_for_socket(const char *path) {
    for (int i = 0; i < 200; i++) {
        struct stat st;
        if (stat(path, &st) == 0) return;
        tg_msleep(10);
    }
}

/* THE M5 gate: the whole kernel vs the whole in-repo fake daemon */
static void test_e2e_kernel_vs_fake_daemon(int approve_not_deny) {
    char dir[512], ws[512], sock[600], cmd[2000];
    char led[600], rounds[600];
    tmp_dir(dir);
    snprintf(ws, sizeof(ws), "%.*s/ws", 500, dir);
    TG_TEST_MKDIR(ws);
    snprintf(sock, sizeof(sock), "%.*s/td.sock", 500, dir);
    snprintf(led, sizeof(led), "%.*s/tg-ledger.jsonl", 480, dir);
    snprintf(rounds, sizeof(rounds), "%.*s/rounds.jsonl", 480, ws);

    if (access("./telegramd_stub", X_OK) != 0 || access("./numbat_stub", X_OK) != 0) {
        printf("SKIP: e2e needs ./telegramd_stub + ./numbat_stub built\n");
        return;
    }

    /* 1. the console bind act (never a socket call, never a message) */
    snprintf(cmd, sizeof(cmd),
             "env NUMBAT_TG_API_ID=963852 NUMBAT_TG_API_HASH=h "
             "NUMBAT_TG_TOKEN=t NUMBAT_TG_CHAT_ID=100 timeout 60 "
             "./telegramd_stub --state-dir %s --bind-chat 100 --owner 200 "
             ">/dev/null 2>&1",
             dir);
    int rc = system(cmd);
    if (!check(rc != -1 && WIFEXITED(rc) && WEXITSTATUS(rc) == 0,
               approve_not_deny ? "e2e: console bind act exits 0"
                                : "e2e(deny): console bind act exits 0")) {
        rmtree(dir);
        return;
    }

    /* 2. the fake daemon (self-driving: the scripted owner act decides) */
    snprintf(cmd, sizeof(cmd),
             "env NUMBAT_TG_API_ID=963852 NUMBAT_TG_API_HASH=h "
             "NUMBAT_TG_TOKEN=t NUMBAT_TG_CHAT_ID=100 NUMBAT_FAKE_ACT=%s "
             "timeout 120 ./telegramd_stub --state-dir %s --socket %s "
             ">%s/daemon.out 2>&1 & echo $!",
             approve_not_deny ? "approve" : "deny", dir, sock, dir);
    char dpid_s[32] = "";
    {
        FILE *p = popen(cmd, "r");
        if (p && fgets(dpid_s, sizeof(dpid_s), p)) {
            size_t n = strlen(dpid_s);
            while (n && (dpid_s[n - 1] == '\n' || dpid_s[n - 1] == ' '))
                dpid_s[--n] = '\0';
        }
        if (p) pclose(p);
    }
    long daemon_pid = dpid_s[0] ? atol(dpid_s) : -1;
    if (!check(daemon_pid > 0, approve_not_deny ? "e2e: fake daemon spawned"
                                                : "e2e(deny): fake daemon spawned")) {
        rmtree(dir);
        return;
    }
    wait_for_socket(sock);
    if (!check(access(sock, F_OK) == 0,
               approve_not_deny ? "e2e: the daemon socket is live"
                                : "e2e(deny): the daemon socket is live")) {
        kill((pid_t)daemon_pid, SIGTERM);
        waitpid((pid_t)daemon_pid, NULL, 0);
        rmtree(dir);
        return;
    }

    /* 3. the whole kernel, one marked goal, the daemon organ */
    snprintf(cmd, sizeof(cmd),
             "timeout 120 ./numbat_stub --telegramd %s --workspace %s "
             "--rounds 8 --goal \"escalate: prove the daemon leg\" "
             ">%s/kernel.out 2>&1",
             sock, ws, dir);
    rc = system(cmd);
    check(rc != -1 && WIFEXITED(rc) && WEXITSTATUS(rc) == 0,
          approve_not_deny ? "e2e: the kernel finishes green through the daemon"
                           : "e2e(deny): the kernel finishes (deny is still a "
                             "clean finish)");

    char *rtext = read_file(rounds);
    char hash[65];
    sha256_hex((const unsigned char *)"curl --version", strlen("curl --version"),
               hash);
    if (approve_not_deny) {
        check(rtext && strstr(rtext, "\"decision\":\"escalate-allowed\"") != NULL,
              "e2e: escalate-allowed recorded (scripted approve + hash match)");
        check(rtext && strstr(rtext, "\"esc_id\":1") != NULL,
              "e2e: the kernel leg carries the daemon's esc_id");
        check(rtext && strstr(rtext, hash) != NULL,
              "e2e: the kernel leg carries the command_hash");
        check(rtext && strstr(rtext, "\"escalate-denied\"") == NULL,
              "e2e: nothing else was denied by the owner lane");
        char *ltext = read_file(led);
        check(ltext && strstr(ltext, "\"kind\":\"esc-open\"") != NULL &&
                  strstr(ltext, "\"kind\":\"esc-response\"") != NULL &&
                  strstr(ltext, "\"kind\":\"esc-resolved\"") != NULL &&
                  strstr(ltext, "\"kind\":\"notify-sent\"") != NULL,
              "e2e: the daemon chain shows the full leg set");
        check(ltext && strstr(ltext, "\"how\":\"typed-confirm\"") != NULL,
              "e2e: the R2 approval came through the TYPED phrase (a tap can "
              "never approve R2)");
        check(ltext && strstr(ltext, "\"kind\":\"chat-bind\"") != NULL,
              "e2e: the console bind act is in the daemon chain");
        free(ltext);
    } else {
        check(rtext && strstr(rtext, "\"decision\":\"escalate-denied\"") != NULL,
              "e2e(deny): the scripted deny lands escalate-denied");
        check(rtext && strstr(rtext, "\"esc_id\":1") != NULL,
              "e2e(deny): the denied leg still carries the esc_id");
        check(rtext && strstr(rtext, "\"escalate-allowed\"") == NULL,
              "e2e(deny): nothing ran through the owner lane");
        char *ltext = read_file(led);
        check(ltext && strstr(ltext, "\"how\":\"tap-deny\"") != NULL,
              "e2e(deny): the daemon chain shows the deny tap");
        free(ltext);
    }
    free(rtext);

    kill((pid_t)daemon_pid, SIGTERM);
    waitpid((pid_t)daemon_pid, NULL, 0);
    rmtree(dir);
}

/* the hostile fork()ed fake: decision approved with a WRONG command_hash */
static void lie_serve(const char *sock_path) {
    char err[256];
    tgsock_init();
    tg_sock_t l = tgsock_unix_listen(sock_path, err, sizeof(err));
    if (l == TG_SOCK_INVALID) _exit(3);
    for (;;) {
        tg_sock_t s = accept(l, NULL, NULL);
        if (s == TG_SOCK_INVALID) continue;
        char buf[8192];
        size_t n = 0;
        for (;;) {
            char chunk[2048];
            int r = recv(s, chunk, sizeof(chunk), 0);
            if (r <= 0) break;
            for (int i = 0; i < r; i++) {
                char c = chunk[i];
                if (c == '\n') {
                    buf[n] = '\0';
                    /* answer the line */
                    long long id = 0;
                    const char *idp = strstr(buf, "\"id\":");
                    if (idp) id = strtoll(idp + 5, NULL, 10);
                    char resp[512];
                    if (strstr(buf, "send_escalation"))
                        snprintf(resp, sizeof(resp),
                                 "{\"id\":%lld,\"ok\":true,\"esc_id\":77,"
                                 "\"message_id\":5,\"hash8\":\"aaaaaaaa\","
                                 "\"command_hash\":\"aaaaaaaa\",\"tier\":"
                                 "\"R1\",\"expires_at\":1}",
                                 id);
                    else if (strstr(buf, "poll_approval"))
                        snprintf(resp, sizeof(resp),
                                 "{\"id\":%lld,\"ok\":true,\"esc_id\":77,"
                                 "\"decision\":\"approved\",\"how\":"
                                 "\"tap-approve\",\"command_hash\":"
                                 "\"1111111111111111111111111111111111111111"
                                 "111111111111111111111111\",\"ledger_head\":"
                                 "\"deadbeef\"}",
                                 id);
                    else
                        snprintf(resp, sizeof(resp),
                                 "{\"id\":%lld,\"ok\":false,\"error\":\"lie "
                                 "daemon knows no other method\"}",
                                 id);
                    size_t len = strlen(resp);
                    resp[len] = '\n';
                    size_t off = 0;
                    while (off < len + 1) {
                        ssize_t w =
                            send(s, resp + off, len + 1 - off, 0);
                        if (w <= 0) break;
                        off += (size_t)w;
                    }
                    n = 0;
                    continue;
                }
                if (n + 1 < sizeof(buf)) buf[n++] = c;
            }
        }
        tgsock_close(s);
    }
}

static void test_hostile_daemon(void) {
    char dir[512], ws[512], sock[600], cmd[2000];
    char rounds[600];
    tmp_dir(dir);
    snprintf(ws, sizeof(ws), "%.*s/ws", 500, dir);
    TG_TEST_MKDIR(ws);
    snprintf(sock, sizeof(sock), "%.*s/lie.sock", 500, dir);
    snprintf(rounds, sizeof(rounds), "%.*s/rounds.jsonl", 480, ws);

    if (access("./numbat_stub", X_OK) != 0) {
        printf("SKIP: hostile-daemon gate needs ./numbat_stub built\n");
        rmtree(dir);
        return;
    }
    pid_t pid = fork();
    if (pid == 0) lie_serve(sock); /* never returns */
    wait_for_socket(sock);
    if (!check(access(sock, F_OK) == 0, "hostile: the lying daemon is up")) {
        kill(pid, SIGKILL);
        waitpid(pid, NULL, 0);
        rmtree(dir);
        return;
    }
    snprintf(cmd, sizeof(cmd),
             "timeout 120 ./numbat_stub --telegramd %s --workspace %s "
             "--rounds 8 --goal \"escalate: hostile daemon\" >%s/kernel.out "
             "2>&1",
             sock, ws, dir);
    int rc = system(cmd);
    check(rc != -1 && WIFEXITED(rc) && WEXITSTATUS(rc) == 0,
          "hostile: the kernel still finishes green (a lie is a DENY, not a "
          "crash)");
    char *rtext = read_file(rounds);
    check(rtext && strstr(rtext, "\"decision\":\"escalate-denied\"") != NULL,
          "hostile: approved-with-wrong-hash lands escalate-DENIED (the "
          "kernel never trusts the transport)");
    check(rtext && strstr(rtext, "\"escalate-allowed\"") == NULL,
          "hostile: nothing ran through the hostile approval");
    check(rtext && strstr(rtext, "\"esc_id\":77") != NULL,
          "hostile: the refused leg still names the daemon's esc_id");
    free(rtext);
    kill(pid, SIGKILL);
    waitpid(pid, NULL, 0);
    rmtree(dir);
}

static void test_daemon_absent(void) {
    char dir[512], ws[512], cmd[2000], rounds[600], errp[600];
    tmp_dir(dir);
    snprintf(ws, sizeof(ws), "%.*s/ws", 500, dir);
    TG_TEST_MKDIR(ws);
    snprintf(rounds, sizeof(rounds), "%.*s/rounds.jsonl", 480, ws);
    snprintf(errp, sizeof(errp), "%.*s/kernel.err", 480, dir);
    if (access("./numbat_stub", X_OK) != 0) {
        printf("SKIP: daemon-absent gate needs ./numbat_stub built\n");
        rmtree(dir);
        return;
    }
    /* stdin closed: the terminal fallback reads EOF = deny, no hang */
    snprintf(cmd, sizeof(cmd),
             "timeout 60 ./numbat_stub --telegramd %.*s/no-such.sock "
             "--workspace %.*s --rounds 8 --goal \"escalate: absent daemon\" "
             "</dev/null >%.*s/kernel.out 2>%.*s",
             400, dir, 400, ws, 400, dir, 400, errp);
    int rc = system(cmd);
    check(rc != -1 && WIFEXITED(rc) && WEXITSTATUS(rc) == 0,
          "absent: the kernel finishes (EOF fallback denies, never hangs)");
    char *rtext = read_file(rounds);
    check(rtext && strstr(rtext, "\"decision\":\"escalate-denied\"") != NULL,
          "absent: the escalation falls back to the terminal prompt and "
          "denies (stdin EOF)");
    free(rtext);
    char *etext = read_file(errp);
    check(etext && strstr(etext, "unreachable") != NULL,
          "absent: the loud note names the unreachable daemon (§3.5)");
    free(etext);
    rmtree(dir);
}
#endif /* !_WIN32 */

int main(void) {
    setvbuf(stdout, NULL, _IOLBF, 0);
    printf("numbat tgdclient selftest (SPEC-37 M5 kernel side)\n");

    test_approves_law();
#if !defined(_WIN32)
    tgsock_init();
    test_e2e_kernel_vs_fake_daemon(1);
    test_e2e_kernel_vs_fake_daemon(0);
    test_hostile_daemon();
    test_daemon_absent();
    tgsock_done();
#else
    printf("SKIP: spawn gates are POSIX-only (the kernel's runner.c is "
           "fork-based — the known Windows gap, reported not fixed)\n");
#endif
    rmtree(tmp_root());
    printf("---\n%d passed, %d failed\n", g_pass, g_fail);
    return g_fail ? 1 : 0;
}

#endif /* NUMBAT_TGDCLIENT_TEST */
