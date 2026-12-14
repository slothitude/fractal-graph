/* tgsock.c — implementation of the portable socket shim (see tgsock.h). */
#if defined(_GNU_SOURCE) || defined(__linux__)
/* SO_PEERCRED + struct ucred are glibc __USE_MISC/__USE_GNU — the Linux
 * peer-credential law needs them; everything else here is plain POSIX. */
#define _GNU_SOURCE 1
#else
#define _POSIX_C_SOURCE 200809L
#endif
#include "tgsock.h"

#include <stdio.h>
#include <string.h>

#if defined(_WIN32)
#include <windows.h>
#else
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <time.h>
#endif

#if defined(_WIN32)
#define TG_WOULD_BLOCK(e) ((e) == WSAEWOULDBLOCK || (e) == WSAEINPROGRESS)
#else
#define TG_WOULD_BLOCK(e) ((e) == EAGAIN || (e) == EWOULDBLOCK)
#endif

int tgsock_init(void) {
#if defined(_WIN32)
    WSADATA wsa;
    return WSAStartup(MAKEWORD(2, 2), &wsa) == 0 ? 0 : -1;
#else
    /* a kernel disappearing mid-send must raise EPIPE, not kill the
     * process — daemon-dead = EOF = fail closed upstream (SPEC-37 §3.5) */
    signal(SIGPIPE, SIG_IGN);
    return 0;
#endif
}

void tgsock_done(void) {
#if defined(_WIN32)
    WSACleanup();
#endif
}

void tgsock_close(tg_sock_t s) {
    if (s == TG_SOCK_INVALID) return;
#if defined(_WIN32)
    closesocket(s);
#else
    close(s);
#endif
}

int tgsock_set_nonblock(tg_sock_t s) {
#if defined(_WIN32)
    u_long mode = 1;
    return ioctlsocket(s, FIONBIO, &mode) == 0 ? 0 : -1;
#else
    int flags = fcntl(s, F_GETFL, 0);
    if (flags < 0) return -1;
    return fcntl(s, F_SETFL, flags | O_NONBLOCK) == 0 ? 0 : -1;
#endif
}

void tg_msleep(long ms) {
#if defined(_WIN32)
    Sleep((DWORD)ms);
#else
    struct timespec ts = {ms / 1000, (ms % 1000) * 1000000L};
    nanosleep(&ts, NULL);
#endif
}

static void set_err(char *err, size_t cap, const char *what) {
    if (err && cap) snprintf(err, cap, "%s", what);
}

tg_sock_t tgsock_unix_listen(const char *path, char *err, size_t cap) {
    struct sockaddr_un addr;
    size_t plen = strlen(path);
    if (plen >= sizeof(addr.sun_path)) {
        set_err(err, cap, "AF_UNIX path too long (max 107 chars)");
        return TG_SOCK_INVALID;
    }
    remove(path); /* a stale socket file from a crashed run is not fatal */

    tg_sock_t s = socket(AF_UNIX, SOCK_STREAM, 0);
    if (s == TG_SOCK_INVALID) {
        set_err(err, cap, "socket(AF_UNIX) failed");
        return TG_SOCK_INVALID;
    }
    memset(&addr, 0, sizeof(addr));
    addr.sun_family = AF_UNIX;
    memcpy(addr.sun_path, path, plen + 1);
    if (bind(s, (struct sockaddr *)&addr, sizeof(addr)) != 0) {
        set_err(err, cap, "bind(AF_UNIX) failed (path in use or unwritable?)");
        tgsock_close(s);
        return TG_SOCK_INVALID;
    }
    if (listen(s, 8) != 0) {
        set_err(err, cap, "listen(AF_UNIX) failed");
        tgsock_close(s);
        return TG_SOCK_INVALID;
    }
    if (tgsock_set_nonblock(s) != 0) {
        set_err(err, cap, "cannot set the listener non-blocking");
        tgsock_close(s);
        return TG_SOCK_INVALID;
    }
    return s;
}

tg_sock_t tgsock_tcp_listen(const char *host, int port, char *err,
                            size_t cap) {
    tg_sock_t s = socket(AF_INET, SOCK_STREAM, 0);
    if (s == TG_SOCK_INVALID) {
        set_err(err, cap, "socket(AF_INET) failed");
        return TG_SOCK_INVALID;
    }
#if defined(_WIN32)
    const char optval = 1; /* winsock takes a char BOOL */
    setsockopt(s, SOL_SOCKET, SO_REUSEADDR, &optval, sizeof(optval));
#else
    int optval = 1;
    setsockopt(s, SOL_SOCKET, SO_REUSEADDR, &optval, sizeof(optval));
#endif
    struct sockaddr_in addr;
    memset(&addr, 0, sizeof(addr));
    addr.sin_family = AF_INET;
    addr.sin_port = htons((unsigned short)port);
    if (!host || !*host || !strcmp(host, "0.0.0.0"))
        addr.sin_addr.s_addr = htonl(INADDR_ANY);
    else if (inet_pton(AF_INET, host, &addr.sin_addr) != 1) {
        set_err(err, cap, "--tcp host is not a dotted IPv4 address");
        tgsock_close(s);
        return TG_SOCK_INVALID;
    }
    if (bind(s, (struct sockaddr *)&addr, sizeof(addr)) != 0) {
        set_err(err, cap, "bind(TCP) failed (port in use or denied)");
        tgsock_close(s);
        return TG_SOCK_INVALID;
    }
    if (listen(s, 8) != 0) {
        set_err(err, cap, "listen(TCP) failed");
        tgsock_close(s);
        return TG_SOCK_INVALID;
    }
    if (tgsock_set_nonblock(s) != 0) {
        set_err(err, cap, "cannot set the listener non-blocking");
        tgsock_close(s);
        return TG_SOCK_INVALID;
    }
    return s;
}

int tgsock_local_port(tg_sock_t s) {
    struct sockaddr_in addr;
#if defined(_WIN32)
    int len = (int)sizeof(addr);
#else
    socklen_t len = (socklen_t)sizeof(addr);
#endif
    if (getsockname(s, (struct sockaddr *)&addr, &len) != 0) return 0;
    return ntohs(addr.sin_port);
}

tg_sock_t tgsock_unix_connect(const char *path, char *err, size_t cap) {
    struct sockaddr_un addr;
    size_t plen = strlen(path);
    if (plen >= sizeof(addr.sun_path)) {
        set_err(err, cap, "AF_UNIX path too long (max 107 chars)");
        return TG_SOCK_INVALID;
    }
    tg_sock_t s = socket(AF_UNIX, SOCK_STREAM, 0);
    if (s == TG_SOCK_INVALID) {
        set_err(err, cap, "socket(AF_UNIX) failed");
        return TG_SOCK_INVALID;
    }
    memset(&addr, 0, sizeof(addr));
    addr.sun_family = AF_UNIX;
    memcpy(addr.sun_path, path, plen + 1);
    if (connect(s, (struct sockaddr *)&addr, sizeof(addr)) != 0) {
        set_err(err, cap, "connect(AF_UNIX) failed (daemon not running?)");
        tgsock_close(s);
        return TG_SOCK_INVALID;
    }
    return s;
}

tg_sock_t tgsock_tcp_connect(const char *host, int port, char *err,
                             size_t cap) {
    tg_sock_t s = socket(AF_INET, SOCK_STREAM, 0);
    if (s == TG_SOCK_INVALID) {
        set_err(err, cap, "socket(AF_INET) failed");
        return TG_SOCK_INVALID;
    }
    struct sockaddr_in addr;
    memset(&addr, 0, sizeof(addr));
    addr.sin_family = AF_INET;
    addr.sin_port = htons((unsigned short)port);
    if (inet_pton(AF_INET, host ? host : "127.0.0.1", &addr.sin_addr) != 1) {
        set_err(err, cap, "--tcp host is not a dotted IPv4 address");
        tgsock_close(s);
        return TG_SOCK_INVALID;
    }
    if (connect(s, (struct sockaddr *)&addr, sizeof(addr)) != 0) {
        set_err(err, cap, "connect(TCP) failed (daemon not running?)");
        tgsock_close(s);
        return TG_SOCK_INVALID;
    }
    return s;
}

int tgsock_send_all(tg_sock_t s, const char *buf, size_t n) {
    size_t off = 0;
    while (off < n) {
#if defined(_WIN32)
        int w = send(s, buf + off, (int)(n - off), 0);
#else
        ssize_t w = send(s, buf + off, n - off, 0);
#endif
        if (w < 0) {
            if (TG_WOULD_BLOCK(
#if defined(_WIN32)
                    WSAGetLastError()
#else
                    errno
#endif
                    )) {
                tg_msleep(2);
                continue;
            }
            return -1;
        }
        if (w == 0) return -1;
        off += (size_t)w;
    }
    return 0;
}

int tgsock_recv_some(tg_sock_t s, char *buf, size_t cap) {
#if defined(_WIN32)
    int r = recv(s, buf, (int)cap, 0);
#else
    ssize_t r = recv(s, buf, cap, 0);
#endif
    if (r > 0) return (int)r;
    if (r == 0) return 0; /* clean EOF */
    return TG_WOULD_BLOCK(
#if defined(_WIN32)
               WSAGetLastError()
#else
               errno
#endif
               )
               ? -1
               : -2;
}

int tgsock_peer_uid(tg_sock_t s, long long *uid) {
#if defined(SO_PEERCRED)
#if defined(_WIN32)
    (void)s;
    (void)uid;
    return 0;
#else
    struct ucred cred;
    socklen_t len = sizeof(cred);
    if (getsockopt(s, SOL_SOCKET, SO_PEERCRED, &cred, &len) != 0) return 0;
    if (len != sizeof(cred)) return 0;
    *uid = (long long)cred.uid;
    return 1;
#endif
#else
    (void)s;
    (void)uid;
    return 0;
#endif
}
