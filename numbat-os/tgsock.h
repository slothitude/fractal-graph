/* tgsock.h — tiny portable socket shim for numbat-telegramd (SPEC-37).
 *
 * AF_UNIX stream by default; --tcp for kernels on other hosts. No fork, no
 * threads — the daemon is a single-threaded select() event loop (§3.1),
 * which keeps TDLib's single-receiver constraint by construction.
 *
 * Windows: AF_UNIX via afunix.h (MinGW-w64 ships it); sockets are winsock
 * SOCKETs, so WSAStartup happens in tgsock_init(). Windows AF_UNIX has no
 * peer credentials — token-file auth is the law there (SPEC-37 §3.1).
 */
#ifndef NUMBAT_TGSOCK_H
#define NUMBAT_TGSOCK_H

#include <stddef.h>

#if defined(_WIN32)
#define WIN32_LEAN_AND_MEAN
#include <winsock2.h>
#include <ws2tcpip.h>
#include <afunix.h>
typedef SOCKET tg_sock_t;
#define TG_SOCK_INVALID INVALID_SOCKET
#else
#include <arpa/inet.h>
#include <netinet/in.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <sys/un.h>
#include <unistd.h>
typedef int tg_sock_t;
#define TG_SOCK_INVALID (-1)
#endif

int tgsock_init(void); /* WSAStartup on Windows; 0 ok */
void tgsock_done(void);
void tgsock_close(tg_sock_t s);
int tgsock_set_nonblock(tg_sock_t s);
void tg_msleep(long ms);

/* AF_UNIX listener at `path` (a stale socket file is removed first), or a
 * TCP listener on host:port (port 0 = ephemeral; read it back with
 * tgsock_local_port). Returns TG_SOCK_INVALID with `err` filled on failure. */
tg_sock_t tgsock_unix_listen(const char *path, char *err, size_t cap);
tg_sock_t tgsock_tcp_listen(const char *host, int port, char *err, size_t cap);
int tgsock_local_port(tg_sock_t s); /* bound TCP port; 0 when unknown */

/* client-side connectors (tests + thin kernels) */
tg_sock_t tgsock_unix_connect(const char *path, char *err, size_t cap);
tg_sock_t tgsock_tcp_connect(const char *host, int port, char *err,
                             size_t cap);

int tgsock_send_all(tg_sock_t s, const char *buf, size_t n); /* 0 ok */
/* one recv: n>0 bytes, 0 clean EOF, -1 would-block, -2 error */
int tgsock_recv_some(tg_sock_t s, char *buf, size_t cap);

/* Linux peer credentials: 1 with *uid filled; 0 unsupported (Windows). */
int tgsock_peer_uid(tg_sock_t s, long long *uid);

#endif /* NUMBAT_TGSOCK_H */
