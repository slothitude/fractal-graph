/* runner.c — fork + /bin/sh -c in its own process group, non-blocking
 * output drain in the wait loop, group-kill on timeout (port of runner.py's
 * tree-kill to POSIX). */
#define _POSIX_C_SOURCE 200809L
#include "runner.h"

#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

typedef struct {
    char *data;
    size_t len;
    size_t cap;
} Buffer;

static int buf_reserve(Buffer *b, size_t extra) {
    if (extra > (size_t)-1 - b->len - 1) return 0;
    size_t need = b->len + extra + 1;
    if (need <= b->cap) return 1;
    size_t cap = b->cap ? b->cap : 1024;
    while (cap < need) {
        if (cap > (size_t)-1 / 2) return 0;
        cap *= 2;
    }
    char *p = realloc(b->data, cap);
    if (!p) return 0;
    b->data = p;
    b->cap = cap;
    return 1;
}

static int buf_append_n(Buffer *b, const char *s, size_t n) {
    if (!s || n == 0 || !buf_reserve(b, n)) return 0;
    memcpy(b->data + b->len, s, n);
    b->len += n;
    b->data[b->len] = '\0';
    return 1;
}

/* Drain whatever the pipe currently holds (non-blocking). Returns bytes read. */
static size_t drain(int fd, Buffer *b) {
    char chunk[4096];
    size_t total = 0;
    for (;;) {
        ssize_t n = read(fd, chunk, sizeof(chunk));
        if (n > 0) {
            buf_append_n(b, chunk, (size_t)n);
            total += (size_t)n;
            continue;
        }
        if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) break;
        if (n < 0 && errno == EINTR) continue;
        break; /* EOF (0) or real error */
    }
    return total;
}

static void msleep(long ms) {
    struct timespec ts = {ms / 1000, (ms % 1000) * 1000000L};
    nanosleep(&ts, NULL);
}

int run_command(const char *cmd, const char *workspace, int timeout_s,
                char *out_tail, int cap, int *timed_out) {
    if (timed_out) *timed_out = 0;
    if (out_tail && cap > 0) out_tail[0] = '\0';

    int fds[2];
    if (pipe(fds) != 0) return -1;

    pid_t pid = fork();
    if (pid < 0) {
        close(fds[0]);
        close(fds[1]);
        return -1;
    }
    if (pid == 0) {
        /* child */
        close(fds[0]);
        setpgid(0, 0); /* own group so a timeout can kill the whole tree */
        if (workspace && chdir(workspace) != 0) _exit(126);
        dup2(fds[1], STDOUT_FILENO);
        dup2(fds[1], STDERR_FILENO);
        close(fds[1]);
        execl("/bin/sh", "sh", "-c", cmd, (char *)NULL);
        _exit(127);
    }

    /* parent — also set the pgid to dodge the fork/exec race */
    setpgid(pid, pid);
    close(fds[1]);
    fcntl(fds[0], F_SETFL, fcntl(fds[0], F_GETFL, 0) | O_NONBLOCK);

    Buffer buf = {NULL, 0, 0};
    int exited = 0, timed_out_hit = 0, status = 0;
    long waited_ms = 0;

    while (!exited) {
        pid_t r = waitpid(pid, &status, WNOHANG);
        if (r == pid) {
            drain(fds[0], &buf); /* grab anything written just before exit */
            exited = 1;
            break;
        }
        if (r < 0 && errno == EINTR) continue;
        drain(fds[0], &buf);
        if (timeout_s > 0 && waited_ms >= (long)timeout_s * 1000L) {
            timed_out_hit = 1;
            kill(-pid, SIGKILL); /* the group, not just the shell */
            kill(pid, SIGKILL);
            while (waitpid(pid, &status, 0) < 0 && errno == EINTR) {
            }
            drain(fds[0], &buf);
            exited = 1;
            break;
        }
        msleep(100);
        waited_ms += 100;
    }
    drain(fds[0], &buf);
    close(fds[0]);

    /* keep only the last cap-1 bytes of the combined output */
    if (out_tail && cap > 0 && buf.len > 0 && buf.data) {
        const char *start = buf.data;
        if (buf.len >= (size_t)cap) start = buf.data + (buf.len - (size_t)cap + 1);
        snprintf(out_tail, (size_t)cap, "%s", start);
    }
    free(buf.data);

    if (timed_out_hit) {
        *timed_out = 1;
        return -1;
    }
    if (WIFEXITED(status)) return WEXITSTATUS(status);
    if (WIFSIGNALED(status)) return 128 + WTERMSIG(status);
    return -1;
}
