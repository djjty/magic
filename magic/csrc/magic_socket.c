/*
 * Magic runtime: TCP/UDP socket bindings with opaque int64 handles.
 * Handles use IDs >= MAGIC_SOCK_HANDLE_BASE to avoid colliding with file handles.
 */

#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "magic_poll_backend.h"

#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <winsock2.h>
#include <ws2tcpip.h>
#pragma comment(lib, "ws2_32.lib")
typedef SOCKET magic_sock_t;
#define MAGIC_SOCK_INVALID INVALID_SOCKET
#define magic_closesocket closesocket
#else
#include <errno.h>
#include <fcntl.h>
#include <netdb.h>
#include <poll.h>
#include <sys/socket.h>
#include <sys/types.h>
#include <unistd.h>
typedef int magic_sock_t;
#define MAGIC_SOCK_INVALID (-1)
#define magic_closesocket close
#endif

#define MAGIC_SOCK_HANDLE_BASE 4096
#define MAGIC_SOCK_DEFAULT_BACKLOG 16

typedef struct {
    int64_t handle;
    int is_udp;
    int nonblocking;
    int connecting;
    int interest;
    int read_pending;
    int32_t timeout_ms;
    int has_peer;
    magic_sock_t sock;
    struct sockaddr_storage peer;
    socklen_t peer_len;
} MagicSocketSlot;

static MagicSocketSlot g_socket_handles[MAGIC_MAX_SOCKETS];
static int64_t g_socket_generation;

static int socket_wsa_init(void) {
#ifdef _WIN32
    static int initialized = 0;
    WSADATA wsa;
    if (initialized) {
        return 0;
    }
    if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0) {
        return -1;
    }
    initialized = 1;
#endif
    return 0;
}

static int64_t magic_socket_alloc_ex(magic_sock_t sock, int is_udp) {
    int i;
    if (sock == MAGIC_SOCK_INVALID) {
        return 0;
    }
    for (i = 0; i < MAGIC_MAX_SOCKETS; ++i) {
        if (g_socket_handles[i].handle == 0) {
            memset(&g_socket_handles[i], 0, sizeof(g_socket_handles[i]));
            g_socket_handles[i].handle = MAGIC_SOCK_HANDLE_BASE + g_socket_generation + i;
            g_socket_generation += MAGIC_MAX_SOCKETS;
            g_socket_handles[i].is_udp = is_udp;
            g_socket_handles[i].sock = sock;
            return g_socket_handles[i].handle;
        }
    }
    magic_closesocket(sock);
    return 0;
}

static int64_t magic_socket_alloc(magic_sock_t sock) {
    return magic_socket_alloc_ex(sock, 0);
}

static MagicSocketSlot* magic_socket_slot(int64_t handle) {
    int index;
    if (handle < MAGIC_SOCK_HANDLE_BASE) {
        return NULL;
    }
    index = (int)((handle - MAGIC_SOCK_HANDLE_BASE) % MAGIC_MAX_SOCKETS);
    if (g_socket_handles[index].handle != handle) {
        return NULL;
    }
    return &g_socket_handles[index];
}

static magic_sock_t magic_socket_ptr(int64_t handle) {
    MagicSocketSlot* slot = magic_socket_slot(handle);
    return slot != NULL ? slot->sock : MAGIC_SOCK_INVALID;
}

static int magic_socket_release(int64_t handle) {
    MagicSocketSlot* slot = magic_socket_slot(handle);
    if (slot == NULL) {
        return -1;
    }
    int result = magic_closesocket(slot->sock);
    memset(slot, 0, sizeof(*slot));
    slot->sock = MAGIC_SOCK_INVALID;
    return result;
}

void magic_handle_close_ext(int64_t handle) {
    (void)magic_socket_release(handle);
}

static char* socket_strdup(const char* msg) {
    size_t n;
    char* buf;
    if (msg == NULL) {
        return NULL;
    }
    n = strlen(msg) + 1;
    buf = (char*)malloc(n);
    if (buf == NULL) {
        return NULL;
    }
    memcpy(buf, msg, n);
    return buf;
}

static int magic_connect_in_progress(void) {
#ifdef _WIN32
    return WSAGetLastError() == WSAEWOULDBLOCK;
#else
    return errno == EINPROGRESS;
#endif
}

static int magic_would_block(void) {
#ifdef _WIN32
    return WSAGetLastError() == WSAEWOULDBLOCK;
#else
    return errno == EWOULDBLOCK || errno == EAGAIN;
#endif
}

static int magic_retry_io(void) {
#ifdef _WIN32
    return magic_would_block() || WSAGetLastError() == WSAEINTR;
#else
    return magic_would_block() || errno == EINTR;
#endif
}

static int32_t magic_sock_poll_events_ms(magic_sock_t sock, int16_t events, int32_t timeout_ms) {
#ifdef _WIN32
    WSAPOLLFD pfd;
    int poll_result;
    pfd.fd = sock;
    pfd.events = events;
    pfd.revents = 0;
    poll_result = WSAPoll(&pfd, 1, timeout_ms);
    if (poll_result < 0) {
        return -1;
    }
    if (poll_result == 0) {
        return 0;
    }
    if (pfd.revents & (POLLERR | POLLHUP)) {
        return -1;
    }
    if (events & POLLRDNORM) {
        return (pfd.revents & (POLLRDNORM | POLLIN)) ? 1 : 0;
    }
    if (events & POLLOUT) {
        return (pfd.revents & POLLOUT) ? 1 : 0;
    }
    return 0;
#else
    struct pollfd pfd;
    int poll_result;
    pfd.fd = sock;
    pfd.events = events;
    pfd.revents = 0;
    poll_result = poll(&pfd, 1, timeout_ms);
    if (poll_result < 0) {
        return -1;
    }
    if (poll_result == 0) {
        return 0;
    }
    if (pfd.revents & (POLLERR | POLLHUP | POLLNVAL)) {
        return -1;
    }
    if (events & POLLIN) {
        return (pfd.revents & POLLIN) ? 1 : 0;
    }
    if (events & POLLOUT) {
        return (pfd.revents & POLLOUT) ? 1 : 0;
    }
    return 0;
#endif
}

static int32_t magic_sock_poll_events(magic_sock_t sock, int16_t events) {
    return magic_sock_poll_events_ms(sock, events, 0);
}

static int magic_sock_set_nonblocking_raw(magic_sock_t sock, int32_t on) {
    if (sock == MAGIC_SOCK_INVALID) {
        return -1;
    }
#ifdef _WIN32
    u_long mode = on ? 1UL : 0UL;
    if (ioctlsocket(sock, FIONBIO, &mode) != 0) {
        return -1;
    }
#else
    int flags = fcntl(sock, F_GETFL, 0);
    if (flags < 0) {
        return -1;
    }
    if (on) {
        flags |= O_NONBLOCK;
    } else {
        flags &= ~O_NONBLOCK;
    }
    if (fcntl(sock, F_SETFL, flags) != 0) {
        return -1;
    }
#endif
    return 0;
}

/* Force the slot into the requested blocking mode, tracking it so that the
   blocking and non-blocking accept variants can share one listening socket. */
static int magic_slot_set_nonblocking(MagicSocketSlot* slot, int on) {
    if (slot == NULL) {
        return -1;
    }
    if (slot->nonblocking == (on ? 1 : 0)) {
        return 0;
    }
    if (magic_sock_set_nonblocking_raw(slot->sock, on) != 0) {
        return -1;
    }
    slot->nonblocking = on ? 1 : 0;
    return 0;
}

/* One-shot registrations: each task re-arms only while it is pending. */
int magic_sock_take_interest(int index, uintptr_t* fd) {
    MagicSocketSlot* slot = &g_socket_handles[index];
    int interest = slot->interest;
    *fd = (uintptr_t)slot->sock;
    slot->interest = 0;
    return interest;
}

int32_t magic_sock_begin_io(int64_t handle) {
    MagicSocketSlot* slot = magic_socket_slot(handle);
    int previous = slot == NULL ? -1 : slot->nonblocking;
    return magic_slot_set_nonblocking(slot, 1) == 0 ? previous : -1;
}

int32_t magic_sock_timeout_ms(int64_t handle) {
    MagicSocketSlot* slot = magic_socket_slot(handle);
    return slot != NULL ? slot->timeout_ms : 0;
}

int32_t magic_sock_read_pending(int64_t handle) {
    MagicSocketSlot* slot = magic_socket_slot(handle);
    return slot != NULL ? slot->read_pending : 0;
}

static int32_t magic_sockaddr_port(const struct sockaddr_storage* addr) {
    if (addr->ss_family == AF_INET) {
        return (int32_t)ntohs(((const struct sockaddr_in*)addr)->sin_port);
    }
    if (addr->ss_family == AF_INET6) {
        return (int32_t)ntohs(((const struct sockaddr_in6*)addr)->sin6_port);
    }
    return -1;
}

int64_t __sock_connect_begin(const char* host, int port) {
    char port_str[16];
    struct addrinfo hints;
    struct addrinfo* result;
    struct addrinfo* cursor;
    magic_sock_t sock;
    int connecting = 0;

    if (host == NULL || port <= 0 || port > 65535) {
        return 0;
    }
    if (socket_wsa_init() != 0) {
        return 0;
    }
    if (snprintf(port_str, sizeof(port_str), "%d", port) >= (int)sizeof(port_str)) {
        return 0;
    }

    memset(&hints, 0, sizeof(hints));
    hints.ai_family = AF_UNSPEC;
    hints.ai_socktype = SOCK_STREAM;
    hints.ai_protocol = IPPROTO_TCP;

    if (getaddrinfo(host, port_str, &hints, &result) != 0) {
        return 0;
    }

    sock = MAGIC_SOCK_INVALID;
    for (cursor = result; cursor != NULL; cursor = cursor->ai_next) {
        sock = socket(cursor->ai_family, cursor->ai_socktype, cursor->ai_protocol);
        if (sock == MAGIC_SOCK_INVALID) {
            continue;
        }
        if (magic_sock_set_nonblocking_raw(sock, 1) != 0) {
            magic_closesocket(sock);
            sock = MAGIC_SOCK_INVALID;
            continue;
        }
        if (connect(sock, cursor->ai_addr, (int)cursor->ai_addrlen) == 0) {
            break;
        }
        if (magic_connect_in_progress()) {
            connecting = 1;
            break;
        }
        magic_closesocket(sock);
        sock = MAGIC_SOCK_INVALID;
    }
    freeaddrinfo(result);

    if (sock == MAGIC_SOCK_INVALID) {
        return 0;
    }
    {
        int64_t handle = magic_socket_alloc(sock);
        MagicSocketSlot* slot = magic_socket_slot(handle);
        if (slot != NULL) {
            slot->nonblocking = 1;
            slot->connecting = connecting;
        }
        return handle;
    }
}

int32_t __sock_connect_poll(int64_t handle) {
    MagicSocketSlot* slot = magic_socket_slot(handle);
    magic_sock_t sock;
    int err;
    socklen_t err_len;
    int32_t ready;

    if (slot == NULL) {
        return -1;
    }
    sock = slot->sock;
    if (!slot->connecting) {
        return magic_slot_set_nonblocking(slot, 0) == 0 ? 1 : -1;
    }
#ifdef _WIN32
    /* Winsock select reports failed nonblocking connects in exceptfds,
       including on versions where WSAPoll does not report them. */
    {
        fd_set writable, failed;
        struct timeval instant = {0, 0};
        FD_ZERO(&writable);
        FD_ZERO(&failed);
        FD_SET(sock, &writable);
        FD_SET(sock, &failed);
        ready = select(0, NULL, &writable, &failed, &instant);
        if (ready > 0 && FD_ISSET(sock, &failed)) {
            return -1;
        }
    }
#else
    ready = magic_sock_poll_events(sock, POLLOUT);
#endif
    if (ready < 0) {
        return -1;
    }
    if (ready == 0) {
        slot->interest |= MAGIC_POLL_WRITE;
        return 0;
    }
    err = 0;
    err_len = (socklen_t)sizeof(err);
    if (getsockopt(sock, SOL_SOCKET, SO_ERROR, (char*)&err, &err_len) != 0) {
        return -1;
    }
    if (err != 0) {
        return -1;
    }
    slot->connecting = 0;
    return magic_slot_set_nonblocking(slot, 0) == 0 ? 1 : -1;
}

int32_t __sock_ready_read(int64_t handle) {
    magic_sock_t sock = magic_socket_ptr(handle);
    if (sock == MAGIC_SOCK_INVALID) {
        return -1;
    }
#ifdef _WIN32
    {
        u_long avail = 0;
        if (ioctlsocket(sock, FIONREAD, &avail) == 0 && avail > 0) {
            return 1;
        }
    }
    return magic_sock_poll_events(sock, POLLRDNORM | POLLIN);
#else
    return magic_sock_poll_events(sock, POLLIN);
#endif
}

int32_t __sock_ready_write(int64_t handle) {
    magic_sock_t sock = magic_socket_ptr(handle);
    if (sock == MAGIC_SOCK_INVALID) {
        return -1;
    }
    return magic_sock_poll_events(sock, POLLOUT);
}

int64_t __sock_connect(const char* host, int port) {
    char port_str[16];
    struct addrinfo hints;
    struct addrinfo* result;
    struct addrinfo* cursor;
    magic_sock_t sock;

    if (host == NULL || port <= 0 || port > 65535) {
        return 0;
    }
    if (socket_wsa_init() != 0) {
        return 0;
    }
    if (snprintf(port_str, sizeof(port_str), "%d", port) >= (int)sizeof(port_str)) {
        return 0;
    }

    memset(&hints, 0, sizeof(hints));
    hints.ai_family = AF_UNSPEC;
    hints.ai_socktype = SOCK_STREAM;
    hints.ai_protocol = IPPROTO_TCP;

    if (getaddrinfo(host, port_str, &hints, &result) != 0) {
        return 0;
    }

    sock = MAGIC_SOCK_INVALID;
    for (cursor = result; cursor != NULL; cursor = cursor->ai_next) {
        sock = socket(cursor->ai_family, cursor->ai_socktype, cursor->ai_protocol);
        if (sock == MAGIC_SOCK_INVALID) {
            continue;
        }
        if (connect(sock, cursor->ai_addr, (int)cursor->ai_addrlen) == 0) {
            break;
        }
        magic_closesocket(sock);
        sock = MAGIC_SOCK_INVALID;
    }
    freeaddrinfo(result);

    if (sock == MAGIC_SOCK_INVALID) {
        return 0;
    }
    return magic_socket_alloc(sock);
}

/*
 * Bind and listen in one step. An empty host binds the IPv4 wildcard address;
 * port 0 lets the OS assign a port, readable afterwards via __sock_local_port.
 */
int64_t __sock_listen(const char* host, int port, int backlog) {
    char port_str[16];
    struct addrinfo hints;
    struct addrinfo* result;
    struct addrinfo* cursor;
    magic_sock_t sock;
    int use_wildcard;

    if (port < 0 || port > 65535) {
        return 0;
    }
    if (socket_wsa_init() != 0) {
        return 0;
    }
    if (backlog <= 0) {
        backlog = MAGIC_SOCK_DEFAULT_BACKLOG;
    }
    if (snprintf(port_str, sizeof(port_str), "%d", port) >= (int)sizeof(port_str)) {
        return 0;
    }
    use_wildcard = (host == NULL || host[0] == '\0');

    memset(&hints, 0, sizeof(hints));
    /* Pin the wildcard case to IPv4 so that a listener bound with an empty host
       still accepts 127.0.0.1 clients on Windows, where IPV6_V6ONLY is on by
       default. */
    hints.ai_family = use_wildcard ? AF_INET : AF_UNSPEC;
    hints.ai_socktype = SOCK_STREAM;
    hints.ai_protocol = IPPROTO_TCP;
    hints.ai_flags = AI_PASSIVE;

    if (getaddrinfo(use_wildcard ? NULL : host, port_str, &hints, &result) != 0) {
        return 0;
    }

    sock = MAGIC_SOCK_INVALID;
    for (cursor = result; cursor != NULL; cursor = cursor->ai_next) {
        sock = socket(cursor->ai_family, cursor->ai_socktype, cursor->ai_protocol);
        if (sock == MAGIC_SOCK_INVALID) {
            continue;
        }
#ifndef _WIN32
        /* On Windows SO_REUSEADDR lets two sockets share a port, which hides
           bind conflicts instead of reporting them; only POSIX needs it to
           avoid TIME_WAIT rebind failures. */
        {
            int reuse = 1;
            setsockopt(sock, SOL_SOCKET, SO_REUSEADDR, (const char*)&reuse, sizeof(reuse));
        }
#endif
        if (bind(sock, cursor->ai_addr, (int)cursor->ai_addrlen) != 0) {
            magic_closesocket(sock);
            sock = MAGIC_SOCK_INVALID;
            continue;
        }
        if (listen(sock, backlog) != 0) {
            magic_closesocket(sock);
            sock = MAGIC_SOCK_INVALID;
            continue;
        }
        break;
    }
    freeaddrinfo(result);

    if (sock == MAGIC_SOCK_INVALID) {
        return 0;
    }
    return magic_socket_alloc(sock);
}

int32_t __sock_local_port(int64_t handle) {
    magic_sock_t sock = magic_socket_ptr(handle);
    struct sockaddr_storage addr;
    socklen_t addr_len;
    if (sock == MAGIC_SOCK_INVALID) {
        return -1;
    }
    addr_len = (socklen_t)sizeof(addr);
    if (getsockname(sock, (struct sockaddr*)&addr, &addr_len) != 0) {
        return -1;
    }
    return magic_sockaddr_port(&addr);
}

int32_t __sock_ready_accept(int64_t handle) {
    magic_sock_t sock = magic_socket_ptr(handle);
    if (sock == MAGIC_SOCK_INVALID) {
        return -1;
    }
    /* FIONREAD is meaningless on a listening socket, so poll for readability
       only; a pending connection shows up as POLLRDNORM. */
#ifdef _WIN32
    return magic_sock_poll_events(sock, POLLRDNORM);
#else
    return magic_sock_poll_events(sock, POLLIN);
#endif
}

/* Register an accepted connection, forcing it into blocking mode because
   Windows makes accepted sockets inherit the listener's non-blocking flag. */
static int64_t magic_socket_adopt_accepted(magic_sock_t sock) {
    int64_t handle;
    if (sock == MAGIC_SOCK_INVALID) {
        return 0;
    }
    if (magic_sock_set_nonblocking_raw(sock, 0) != 0) {
        magic_closesocket(sock);
        return 0;
    }
    handle = magic_socket_alloc(sock);
    return handle;
}

int64_t __sock_accept(int64_t handle) {
    MagicSocketSlot* slot = magic_socket_slot(handle);
    magic_sock_t accepted;
    if (slot == NULL) {
        return -1;
    }
    if (magic_slot_set_nonblocking(slot, 0) != 0) {
        return -1;
    }
    accepted = accept(slot->sock, NULL, NULL);
    if (accepted == MAGIC_SOCK_INVALID) {
        return -1;
    }
    return magic_socket_adopt_accepted(accepted);
}

/* Returns >0 handle, 0 when no connection is pending, -1 on error. */
int64_t __sock_accept_nb(int64_t handle) {
    MagicSocketSlot* slot = magic_socket_slot(handle);
    magic_sock_t accepted;
    if (slot == NULL) {
        return -1;
    }
    if (magic_slot_set_nonblocking(slot, 1) != 0) {
        return -1;
    }
    accepted = accept(slot->sock, NULL, NULL);
    if (accepted == MAGIC_SOCK_INVALID) {
        if (magic_retry_io()) {
            slot->interest |= MAGIC_POLL_READ;
            return 0;
        }
        return -1;
    }
    {
        int64_t result = magic_socket_adopt_accepted(accepted);
        return result != 0 ? result : -1;
    }
}

/* Returns >0 handle, 0 on timeout, -1 on error. */
int64_t __sock_accept_timeout(int64_t handle, int32_t timeout_ms) {
    MagicSocketSlot* slot = magic_socket_slot(handle);
    int32_t ready;
    magic_sock_t accepted;
    if (slot == NULL) {
        return -1;
    }
    if (magic_slot_set_nonblocking(slot, 1) != 0) {
        return -1;
    }
#ifdef _WIN32
    ready = magic_sock_poll_events_ms(slot->sock, POLLRDNORM, timeout_ms);
#else
    ready = magic_sock_poll_events_ms(slot->sock, POLLIN, timeout_ms);
#endif
    if (ready < 0) {
        return -1;
    }
    if (ready == 0) {
        return 0;
    }
    accepted = accept(slot->sock, NULL, NULL);
    if (accepted == MAGIC_SOCK_INVALID) {
        return magic_would_block() ? 0 : -1;
    }
    return magic_socket_adopt_accepted(accepted);
}

/*
 * Create a UDP socket bound to host/port. An empty host binds the IPv4
 * wildcard; port 0 lets the OS assign one (read it with __sock_local_port).
 */
int64_t __sock_udp_open(const char* host, int port) {
    char port_str[16];
    struct addrinfo hints;
    struct addrinfo* result;
    struct addrinfo* cursor;
    magic_sock_t sock;
    int use_wildcard;

    if (port < 0 || port > 65535) {
        return 0;
    }
    if (socket_wsa_init() != 0) {
        return 0;
    }
    if (snprintf(port_str, sizeof(port_str), "%d", port) >= (int)sizeof(port_str)) {
        return 0;
    }
    use_wildcard = (host == NULL || host[0] == '\0');

    memset(&hints, 0, sizeof(hints));
    hints.ai_family = use_wildcard ? AF_INET : AF_UNSPEC;
    hints.ai_socktype = SOCK_DGRAM;
    hints.ai_protocol = IPPROTO_UDP;
    hints.ai_flags = AI_PASSIVE;

    if (getaddrinfo(use_wildcard ? NULL : host, port_str, &hints, &result) != 0) {
        return 0;
    }

    sock = MAGIC_SOCK_INVALID;
    for (cursor = result; cursor != NULL; cursor = cursor->ai_next) {
        sock = socket(cursor->ai_family, cursor->ai_socktype, cursor->ai_protocol);
        if (sock == MAGIC_SOCK_INVALID) {
            continue;
        }
        if (bind(sock, cursor->ai_addr, (int)cursor->ai_addrlen) != 0) {
            magic_closesocket(sock);
            sock = MAGIC_SOCK_INVALID;
            continue;
        }
        break;
    }
    freeaddrinfo(result);

    if (sock == MAGIC_SOCK_INVALID) {
        return 0;
    }
    return magic_socket_alloc_ex(sock, 1);
}

/* Set the default destination so that __sock_send / __sock_recv can be used. */
int32_t __sock_udp_connect(int64_t handle, const char* host, int port) {
    char port_str[16];
    struct addrinfo hints;
    struct addrinfo* result;
    struct addrinfo* cursor;
    magic_sock_t sock = magic_socket_ptr(handle);
    int connected = -1;

    if (sock == MAGIC_SOCK_INVALID || host == NULL || port <= 0 || port > 65535) {
        return -1;
    }
    if (snprintf(port_str, sizeof(port_str), "%d", port) >= (int)sizeof(port_str)) {
        return -1;
    }

    memset(&hints, 0, sizeof(hints));
    hints.ai_family = AF_UNSPEC;
    hints.ai_socktype = SOCK_DGRAM;
    hints.ai_protocol = IPPROTO_UDP;

    if (getaddrinfo(host, port_str, &hints, &result) != 0) {
        return -1;
    }
    for (cursor = result; cursor != NULL; cursor = cursor->ai_next) {
        if (connect(sock, cursor->ai_addr, (int)cursor->ai_addrlen) == 0) {
            connected = 0;
            break;
        }
    }
    freeaddrinfo(result);
    return connected;
}

int32_t __sock_sendto(int64_t handle, const char* host, int port, const char* data) {
    char port_str[16];
    struct addrinfo hints;
    struct addrinfo* result;
    struct addrinfo* cursor;
    magic_sock_t sock = magic_socket_ptr(handle);
    size_t len;
    int sent = -1;

    if (sock == MAGIC_SOCK_INVALID || host == NULL || port <= 0 || port > 65535) {
        return -1;
    }
    if (data == NULL) {
        data = "";
    }
    len = strlen(data);
    if (snprintf(port_str, sizeof(port_str), "%d", port) >= (int)sizeof(port_str)) {
        return -1;
    }

    memset(&hints, 0, sizeof(hints));
    hints.ai_family = AF_UNSPEC;
    hints.ai_socktype = SOCK_DGRAM;
    hints.ai_protocol = IPPROTO_UDP;

    if (getaddrinfo(host, port_str, &hints, &result) != 0) {
        return -1;
    }
    for (cursor = result; cursor != NULL; cursor = cursor->ai_next) {
        int n;
#ifdef _WIN32
        n = sendto(sock, data, (int)len, 0, cursor->ai_addr, (int)cursor->ai_addrlen);
        if (n == SOCKET_ERROR) {
            continue;
        }
#else
        n = (int)sendto(sock, data, len, 0, cursor->ai_addr, (socklen_t)cursor->ai_addrlen);
        if (n < 0) {
            continue;
        }
#endif
        sent = n;
        break;
    }
    freeaddrinfo(result);
    return sent;
}

/* Port of the most recent datagram sender, or of the connected TCP peer. */
int32_t __sock_peer_port(int64_t handle) {
    MagicSocketSlot* slot = magic_socket_slot(handle);
    struct sockaddr_storage addr;
    socklen_t addr_len;
    if (slot == NULL) {
        return -1;
    }
    if (slot->has_peer) {
        return magic_sockaddr_port(&slot->peer);
    }
    addr_len = (socklen_t)sizeof(addr);
    if (getpeername(slot->sock, (struct sockaddr*)&addr, &addr_len) != 0) {
        return -1;
    }
    return magic_sockaddr_port(&addr);
}

/* IPv4 peer address in host byte order, or 0 when the peer is not IPv4. */
int64_t __sock_peer_ip4(int64_t handle) {
    MagicSocketSlot* slot = magic_socket_slot(handle);
    struct sockaddr_storage addr;
    socklen_t addr_len;
    const struct sockaddr_storage* source;

    if (slot == NULL) {
        return 0;
    }
    if (slot->has_peer) {
        source = &slot->peer;
    } else {
        addr_len = (socklen_t)sizeof(addr);
        if (getpeername(slot->sock, (struct sockaddr*)&addr, &addr_len) != 0) {
            return 0;
        }
        source = &addr;
    }
    if (source->ss_family != AF_INET) {
        return 0;
    }
    return (int64_t)(uint32_t)ntohl(((const struct sockaddr_in*)source)->sin_addr.s_addr);
}

int32_t __sock_set_timeout(int64_t handle, int32_t timeout_ms) {
    MagicSocketSlot* slot = magic_socket_slot(handle);
    magic_sock_t sock;
    if (slot == NULL || timeout_ms < 0) {
        return -1;
    }
    sock = slot->sock;
#ifdef _WIN32
    {
        DWORD ms = (DWORD)timeout_ms;
        if (setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, (const char*)&ms, sizeof(ms)) != 0) {
            return -1;
        }
        if (setsockopt(sock, SOL_SOCKET, SO_SNDTIMEO, (const char*)&ms, sizeof(ms)) != 0) {
            return -1;
        }
    }
#else
    {
        struct timeval tv;
        tv.tv_sec = timeout_ms / 1000;
        tv.tv_usec = (timeout_ms % 1000) * 1000;
        if (setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv)) != 0) {
            return -1;
        }
        if (setsockopt(sock, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv)) != 0) {
            return -1;
        }
    }
#endif
    slot->timeout_ms = timeout_ms;
    return 0;
}

int __sock_send(int64_t handle, const char* data) {
    MagicSocketSlot* slot = magic_socket_slot(handle);
    magic_sock_t sock;
    size_t len;
    int sent_total;
    int flags = 0;
#ifdef MSG_NOSIGNAL
    flags = MSG_NOSIGNAL;
#endif
    if (data == NULL) {
        data = "";
    }
    if (slot == NULL) {
        return -1;
    }
    sock = slot->sock;
    len = strlen(data);
    if (len > INT_MAX) {
        return -1;
    }
    sent_total = 0;
    while ((size_t)sent_total < len) {
        int n;
        n = (int)send(sock, data + sent_total, (int)(len - (size_t)sent_total), flags);
        if (n < 0) {
            if (slot->nonblocking && magic_retry_io()) {
                slot->interest |= MAGIC_POLL_WRITE;
                return 0;
            }
            return -1;
        }
        if (n == 0) {
            return -1;
        }
        sent_total += n;
        if (slot->nonblocking && !slot->is_udp) {
            if ((size_t)sent_total < len) {
                slot->interest |= MAGIC_POLL_WRITE;
            }
            break;
        }
    }
    return sent_total;
}

char* __sock_recv(int64_t handle, int max_bytes) {
    MagicSocketSlot* slot;
    char* buffer;
    int received;

    if (max_bytes <= 0) {
        max_bytes = 4096;
    }
    if (max_bytes > 1024 * 1024) {
        max_bytes = 1024 * 1024;
    }

    slot = magic_socket_slot(handle);
    if (slot == NULL || slot->sock == MAGIC_SOCK_INVALID) {
        return socket_strdup("");
    }
    slot->read_pending = 0;

    buffer = (char*)malloc((size_t)max_bytes + 1);
    if (buffer == NULL) {
        return socket_strdup("");
    }

    if (slot->is_udp) {
        /* Datagram sockets go through recvfrom so that __sock_peer_port and
           __sock_peer_ip4 can report the sender. */
        slot->peer_len = (socklen_t)sizeof(slot->peer);
        slot->has_peer = 0;
#ifdef _WIN32
        received = recvfrom(
            slot->sock,
            buffer,
            max_bytes,
            0,
            (struct sockaddr*)&slot->peer,
            &slot->peer_len
        );
        if (received == SOCKET_ERROR) {
            free(buffer);
            return socket_strdup("");
        }
#else
        received = (int)recvfrom(
            slot->sock,
            buffer,
            (size_t)max_bytes,
            0,
            (struct sockaddr*)&slot->peer,
            &slot->peer_len
        );
        if (received < 0) {
            free(buffer);
            return socket_strdup("");
        }
#endif
        slot->has_peer = 1;
    } else {
        received = recv(slot->sock, buffer, max_bytes, 0);
        if (received < 0) {
            if (slot->nonblocking && magic_retry_io()) {
                slot->read_pending = 1;
                slot->interest |= MAGIC_POLL_READ;
            }
            free(buffer);
            return socket_strdup("");
        }
    }

    if (received <= 0) {
        buffer[0] = '\0';
        return buffer;
    }
    buffer[received] = '\0';
    return buffer;
}

int __sock_set_nonblocking(int64_t handle, int32_t on) {
    return magic_slot_set_nonblocking(magic_socket_slot(handle), on);
}

int __sock_close(int64_t handle) {
    return magic_socket_release(handle) == 0 ? 0 : -1;
}

int64_t __sock_raw_fd(int64_t handle) {
    magic_sock_t sock = magic_socket_ptr(handle);
    if (sock == MAGIC_SOCK_INVALID) {
        return 0;
    }
    return (int64_t)(uintptr_t)sock;
}
