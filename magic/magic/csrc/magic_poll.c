/*
 * Magic runtime: event-loop poll wait (epoll / WSAPoll) and socket registration.
 */

#include <stdint.h>
#include "magic_poll_backend.h"

#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <winsock2.h>
#include <ws2tcpip.h>
#else
#include <errno.h>
#include <poll.h>
#include <unistd.h>
#endif

extern int __sleep_ms(int32_t ms);
extern int __sock_set_nonblocking(int64_t handle, int32_t on);
extern int64_t __sock_raw_fd(int64_t handle);

#define MAGIC_MAX_POLL_FDS 64

static int64_t g_poll_handles[MAGIC_MAX_POLL_FDS];
static int32_t g_poll_count = 0;

MagicPollBackendKind magic_poll_backend_kind(void) {
#ifdef _WIN32
    return MAGIC_POLL_BACKEND_WSAPOLL;
#else
    return MAGIC_POLL_BACKEND_POLL;
#endif
}

const char* magic_poll_backend_name(void) {
#ifdef _WIN32
    return "WSAPoll";
#else
    return "poll";
#endif
}

int32_t __poll_register_sock(int64_t handle) {
    int32_t i;
    if (handle == 0) {
        return -1;
    }
    for (i = 0; i < g_poll_count; ++i) {
        if (g_poll_handles[i] == handle) {
            return 0;
        }
    }
    if (g_poll_count >= MAGIC_MAX_POLL_FDS) {
        return -1;
    }
    if (__sock_set_nonblocking(handle, 1) != 0) {
        return -1;
    }
    g_poll_handles[g_poll_count++] = handle;
    return 0;
}

int32_t __poll_wait_ms(int32_t ms) {
    if (g_poll_count <= 0) {
        return __sleep_ms(ms);
    }
#ifdef _WIN32
    {
        WSAPOLLFD fds[MAGIC_MAX_POLL_FDS];
        int32_t i;
        for (i = 0; i < g_poll_count; ++i) {
            fds[i].fd = (SOCKET)__sock_raw_fd(g_poll_handles[i]);
            fds[i].events = POLLRDNORM | POLLIN | POLLOUT;
            fds[i].revents = 0;
        }
        if (WSAPoll(fds, (ULONG)g_poll_count, ms) > 0) {
            return 1;
        }
        return 0;
    }
#else
    {
        struct pollfd fds[MAGIC_MAX_POLL_FDS];
        int32_t i;
        for (i = 0; i < g_poll_count; ++i) {
            fds[i].fd = (int)__sock_raw_fd(g_poll_handles[i]);
            fds[i].events = POLLIN | POLLOUT;
            fds[i].revents = 0;
        }
        if (poll(fds, (nfds_t)g_poll_count, ms) > 0) {
            return 1;
        }
        return 0;
    }
#endif
}
